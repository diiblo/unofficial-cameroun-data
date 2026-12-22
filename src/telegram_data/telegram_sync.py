"""Synchronisation incrémentale lecture seule depuis l’API MTProto Telegram (Telethon)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Protocol

from telegram_data.ingestion import HistoricalAdapter, IngestionError
from telegram_data.jobs import JobQueue, ProcessingRunSpec
from telegram_data.settings import ConfigurationError, Settings


class TelegramSyncError(RuntimeError):
    """Erreur métier/réseau de synchronisation Telegram sans fuite de secrets."""


@dataclass(frozen=True)
class TelegramSyncConfig:
    api_id: int
    api_hash: str = field(repr=False)
    channel: str
    session_path: Path
    source_name: str = "telegram_export"

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        settings: Settings | None = None,
    ) -> TelegramSyncConfig:
        env = os.environ if environ is None else environ
        raw_id = env.get("TELEGRAM_API_ID", "").strip()
        try:
            api_id = int(raw_id)
            if api_id <= 0:
                raise ValueError
        except ValueError:
            raise ConfigurationError("TELEGRAM_API_ID : entier strictement positif requis.") from None

        api_hash = env.get("TELEGRAM_API_HASH", "").strip()
        if not re.fullmatch(r"[A-Fa-f0-9]{16,64}", api_hash):
            raise ConfigurationError("TELEGRAM_API_HASH : empreinte hexadécimale invalide ou absente.")

        raw_channel = (
            env.get("TELEGRAM_SYNC_CHANNEL", "").strip()
            or env.get("TELEGRAM_PUBLIC_CHANNEL_USERNAME", "").strip()
        ).lstrip("@")
        if not raw_channel or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", raw_channel):
            raise ConfigurationError(
                "TELEGRAM_SYNC_CHANNEL : nom d’utilisateur de chaîne publique Telegram invalide."
            )

        private_root = settings.private_dir if settings is not None else Path("data/private")
        raw_session = env.get("TELEGRAM_SESSION_PATH", "").strip()
        session_path = Path(raw_session) if raw_session else private_root / "telegram" / "sync.session"

        source_name = env.get("TELEGRAM_SYNC_SOURCE_NAME", "telegram_export").strip() or "telegram_export"
        return cls(
            api_id=api_id,
            api_hash=api_hash,
            channel=raw_channel,
            session_path=session_path,
            source_name=source_name,
        )


def _format_utc_iso_local(dt: datetime) -> tuple[str, str]:
    utc_dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%S"), str(int(utc_dt.timestamp()))


def telethon_message_to_export_dict(msg: Any) -> dict[str, Any]:
    """Convertit un message Telethon en dictionnaire compatible avec HistoricalAdapter."""
    msg_id = int(getattr(msg, "id"))
    msg_date = getattr(msg, "date", None)
    if not isinstance(msg_date, datetime):
        raise TelegramSyncError(f"Message #{msg_id} sans horodatage valide.")
    date_iso, date_unix = _format_utc_iso_local(msg_date)

    action = getattr(msg, "action", None)
    if action is not None:
        return {
            "id": msg_id,
            "type": "service",
            "date": date_iso,
            "date_unixtime": date_unix,
            "action": type(action).__name__,
            "text": "",
        }

    text = getattr(msg, "message", None)
    if text is None:
        text = getattr(msg, "raw_text", "") or ""

    item: dict[str, Any] = {
        "id": msg_id,
        "type": "message",
        "date": date_iso,
        "date_unixtime": date_unix,
        "text": str(text),
    }

    edit_date = getattr(msg, "edit_date", None)
    if isinstance(edit_date, datetime):
        edit_iso, edit_unix = _format_utc_iso_local(edit_date)
        item["edited"] = edit_iso
        item["edited_unixtime"] = edit_unix

    if getattr(msg, "media", None) is not None:
        item["media_type"] = type(getattr(msg, "media")).__name__

    return item


def build_export_envelope(
    channel_name: str,
    channel_id: int | str,
    messages: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Construit une enveloppe JSON identique à l’export officiel Telegram Desktop."""
    return {
        "name": channel_name,
        "type": "public_channel",
        "id": int(channel_id),
        "messages": list(messages),
    }


@dataclass(frozen=True)
class FetchedChannelBatch:
    channel_id: str
    channel_name: str
    messages: tuple[dict[str, Any], ...]


class ChannelFetcher(Protocol):
    def fetch_since(self, *, min_id: int, limit: int) -> FetchedChannelBatch: ...


class TelethonReadOnlyFetcher:
    """Connecteur MTProto Telethon strictement en lecture seule (texte + métadonnées uniquement)."""

    def __init__(self, config: TelegramSyncConfig) -> None:
        self.config = config

    def fetch_since(self, *, min_id: int, limit: int) -> FetchedChannelBatch:
        return asyncio.run(self._fetch_async(min_id=min_id, limit=limit))

    async def _fetch_async(self, *, min_id: int, limit: int) -> FetchedChannelBatch:
        try:
            from telethon import TelegramClient
        except ImportError as exc:
            raise TelegramSyncError(
                "Dépendance 'telethon' absente. Installez-la (ex. pip install 'telethon>=1.38,<2')."
            ) from exc

        session_str = str(self.config.session_path)
        self.config.session_path.parent.mkdir(parents=True, exist_ok=True)
        client = TelegramClient(session_str, self.config.api_id, self.config.api_hash)
        await client.connect()
        try:
            if not await client.is_user_authorized():
                raise TelegramSyncError(
                    "Session Telegram non authentifiée. Exécutez d’abord `telegram-data sync-telegram --login`."
                )
            entity = await client.get_entity(self.config.channel)
            channel_id = str(getattr(entity, "id"))
            channel_name = str(getattr(entity, "title", None) or self.config.channel)
            items: list[dict[str, Any]] = []
            async for msg in client.iter_messages(entity, min_id=min_id, limit=limit, reverse=True):
                if getattr(msg, "id", 0) <= min_id:
                    continue
                items.append(telethon_message_to_export_dict(msg))
            return FetchedChannelBatch(
                channel_id=channel_id,
                channel_name=channel_name,
                messages=tuple(items),
            )
        finally:
            await client.disconnect()


def login_telegram_session(config: TelegramSyncConfig) -> dict[str, Any]:
    """Authentifie interactivement la session Telethon locale (une seule fois, chmod 600)."""
    try:
        from telethon import TelegramClient
    except ImportError as exc:
        raise TelegramSyncError(
            "Dépendance 'telethon' absente. Installez-la (ex. pip install 'telethon>=1.38,<2')."
        ) from exc

    config.session_path.parent.mkdir(parents=True, exist_ok=True)

    async def _auth() -> dict[str, Any]:
        client = TelegramClient(str(config.session_path), config.api_id, config.api_hash)
        await client.start()
        try:
            entity = await client.get_entity(config.channel)
            return {
                "status": "AUTHORIZED",
                "channel": config.channel,
                "channel_id": str(getattr(entity, "id")),
                "channel_title": str(getattr(entity, "title", config.channel)),
                "session_path": str(config.session_path),
            }
        finally:
            await client.disconnect()

    result = asyncio.run(_auth())
    if config.session_path.exists():
        os.chmod(config.session_path, 0o600)
    return result


class TelegramSyncService:
    """Orchestre le curseur PostgreSQL, la lecture MTProto, l’ingestion RAW et la mise en file EXTRACT."""

    def __init__(
        self,
        settings: Settings,
        config: TelegramSyncConfig,
        *,
        fetcher: ChannelFetcher | None = None,
        timeout: float = 10.0,
    ) -> None:
        if settings.database_url is None:
            raise TelegramSyncError("DATABASE_URL requis pour la synchronisation Telegram.")
        self.settings = settings
        self.config = config
        self.fetcher = fetcher or TelethonReadOnlyFetcher(config)
        self.timeout = timeout

    def _read_cursor(self) -> tuple[str | None, int]:
        import psycopg

        with psycopg.connect(self.settings.database_url, connect_timeout=max(1, int(self.timeout))) as conn:
            row = conn.execute(
                "SELECT channel_id, COALESCE(MAX(message_id), 0) "
                "FROM raw.source_messages "
                "WHERE source_name = %s "
                "GROUP BY channel_id "
                "ORDER BY MAX(message_id) DESC LIMIT 1",
                (self.config.source_name,),
            ).fetchone()
        if not row:
            return None, 0
        return str(row[0]), int(row[1])

    def sync(self, *, limit: int = 200, dry_run: bool = False) -> dict[str, Any]:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise TelegramSyncError("limit doit être un entier compris entre 1 et 1000.")

        existing_channel_id, min_id = self._read_cursor()
        batch = self.fetcher.fetch_since(min_id=min_id, limit=limit)

        if existing_channel_id is not None and batch.channel_id != existing_channel_id:
            raise TelegramSyncError(
                f"Incohérence de canal : base={existing_channel_id} vs Telegram={batch.channel_id}."
            )

        fetched_count = len(batch.messages)
        latest_id = max((int(m["id"]) for m in batch.messages), default=min_id)

        if fetched_count == 0 or dry_run:
            return {
                "status": "DRY_RUN" if dry_run else "UP_TO_DATE",
                "channel_id": batch.channel_id,
                "previous_max_id": min_id,
                "latest_id": latest_id,
                "fetched": fetched_count,
                "inserted": 0,
                "enqueued_extract": 0,
            }

        envelope = build_export_envelope(batch.channel_name, batch.channel_id, batch.messages)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                prefix="tg_sync_",
                suffix=".json",
                delete=False,
            ) as tmp:
                json.dump(envelope, tmp, ensure_ascii=False)
                tmp_path = Path(tmp.name)
            os.chmod(tmp_path, 0o600)

            adapter = HistoricalAdapter(
                self.settings,
                source_name=self.config.source_name,
                timeout=self.timeout,
            )
            ingest_report = adapter.ingest_file(tmp_path)
        except IngestionError as exc:
            raise TelegramSyncError(f"Échec d’ingestion RAW : {exc}") from exc
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        queue = JobQueue(self.settings, timeout=self.timeout)
        spec = ProcessingRunSpec.from_settings(self.settings)
        enqueue_report = queue.enqueue_extract_jobs(spec, source_name=self.config.source_name)

        return {
            "status": "SYNCED",
            "channel_id": batch.channel_id,
            "previous_max_id": min_id,
            "latest_id": latest_id,
            "fetched": fetched_count,
            "inserted": int(ingest_report.get("inserted_versions", 0)),
            "reused": int(ingest_report.get("reused_versions", 0)),
            "enqueued_extract": int(enqueue_report.get("enqueued", 0)),
        }
