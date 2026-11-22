"""Adaptateur historique Telegram, hash sémantique et ingestion RAW par lots."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil
from pathlib import Path
import re
from typing import Iterator, TextIO
import unicodedata

from telegram_data.settings import Settings


ALLOWED_MESSAGE_KEYS = frozenset({
    "id", "type", "date", "date_unixtime", "edited", "edited_unixtime",
    "actor", "actor_id", "action", "title", "from", "from_id", "author",
    "forwarded_from", "forwarded_from_id", "text", "text_entities",
    "photo", "photo_file_size", "width", "height",
    "file", "file_name", "file_size", "media_type", "mime_type",
    "thumbnail", "thumbnail_file_size", "duration", "duration_seconds",
    "message_id", "reply_to_message_id",
    "reactions", "price_stars", "is_broadcast_messages_allowed",
})

ALLOWED_ENTITY_TYPES = frozenset({
    "plain", "email", "link", "mention", "phone", "hashtag",
    "bot_command", "bold", "text_link", "code", "italic", "pre",
})

STRING_METADATA_KEYS = frozenset({
    "actor", "actor_id", "title", "from", "from_id", "author",
    "forwarded_from", "forwarded_from_id", "photo", "file", "file_name",
    "media_type", "mime_type", "thumbnail",
})

NON_NEGATIVE_INT_KEYS = frozenset({
    "photo_file_size", "width", "height", "file_size",
    "thumbnail_file_size", "duration", "duration_seconds", "price_stars",
})

POSITIVE_INT_KEYS = frozenset({"message_id", "reply_to_message_id"})

MEDIA_INDICATOR_KEYS = frozenset({"photo", "file", "media_type", "mime_type", "thumbnail"})

SEMANTIC_SCALAR_KEYS = (
    "id", "type", "action", "date_unixtime",
    "actor", "actor_id", "title", "from", "from_id", "author",
    "forwarded_from", "forwarded_from_id",
    "message_id", "reply_to_message_id",
    "photo", "photo_file_size", "width", "height",
    "file", "file_name", "file_size", "media_type", "mime_type",
    "thumbnail", "thumbnail_file_size", "duration", "duration_seconds",
)


class IngestionError(ValueError):
    """Erreur d’ingestion affichable sans secret SQL ni texte personnel."""


@dataclass(frozen=True)
class AnomalyRecord:
    record_index: int
    message_id: int | None
    anomaly_code: str
    detail: str
    raw_payload: object


@dataclass(frozen=True)
class NormalizedSourceMessage:
    record_index: int
    message_id: int
    message_type: str
    service_action: str | None
    published_at: datetime
    published_date_raw: str
    edited_at: datetime | None
    edited_date_raw: str | None
    text_format: str
    has_media: bool
    raw_payload: dict
    payload_sha256: str
    raw_text: str
    clean_text: str
    clean_text_hash: str
    source_revision_hash: str


def unique_object(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Clé JSON dupliquée : {key}")
        result[key] = value
    return result


class JsonStream:
    """Lecture JSON progressive bornée par la taille d’un élément."""

    def __init__(self, stream: TextIO, chunk_size: int = 65536, max_value_chars: int = 8_000_000):
        self.stream = stream
        self.chunk_size = chunk_size
        self.max_value_chars = max_value_chars
        self.buffer = ""
        self.position = 0
        self.eof = False
        self.decoder = json.JSONDecoder(object_pairs_hook=unique_object, parse_constant=self.reject_constant)

    @staticmethod
    def reject_constant(value: str):
        raise ValueError(f"Constante JSON invalide : {value}")

    def fill(self) -> None:
        self.buffer = self.buffer[self.position:]
        self.position = 0
        chunk = self.stream.read(self.chunk_size)
        self.eof = not chunk
        self.buffer += chunk

    def peek(self) -> str:
        while True:
            while self.position < len(self.buffer) and self.buffer[self.position] in " \t\r\n":
                self.position += 1
            if self.position < len(self.buffer):
                return self.buffer[self.position]
            if self.eof:
                return ""
            self.fill()

    def expect(self, token: str) -> None:
        if self.peek() != token:
            raise ValueError(f"Structure JSON invalide : {token!r} attendu")
        self.position += 1

    def value(self) -> object:
        self.peek()
        while True:
            try:
                value, end = self.decoder.raw_decode(self.buffer, self.position)
                if end == len(self.buffer) and not self.eof:
                    self.fill()
                    continue
                if end - self.position > self.max_value_chars:
                    raise ValueError("Élément JSON trop volumineux")
                self.position = end
                return value
            except json.JSONDecodeError as error:
                if self.eof:
                    raise ValueError("JSON incomplet ou invalide") from error
                if len(self.buffer) - self.position > self.max_value_chars:
                    raise ValueError("Élément JSON trop volumineux ou invalide") from error
                self.fill()


def stream_export_items(stream: TextIO, *, chunk_size: int = 65536,
                        allow_non_object_messages: bool = False) -> Iterator[tuple[str, object]]:
    """Émet ('metadata', (clé, valeur)) ou ('message', élément) en lecture progressive."""
    reader = JsonStream(stream, chunk_size=chunk_size)
    reader.expect("{")
    seen = set()
    if reader.peek() != "}":
        while True:
            key = reader.value()
            if not isinstance(key, str) or key in seen:
                raise ValueError("Clé racine non textuelle ou dupliquée")
            seen.add(key)
            reader.expect(":")
            if key == "messages":
                reader.expect("[")
                if reader.peek() != "]":
                    while True:
                        message = reader.value()
                        if not allow_non_object_messages and not isinstance(message, dict):
                            raise ValueError("Entrée messages[] non objet")
                        yield "message", message
                        if reader.peek() != ",":
                            break
                        reader.expect(",")
                reader.expect("]")
            else:
                yield "metadata", (key, reader.value())
            if reader.peek() != ",":
                break
            reader.expect(",")
    reader.expect("}")
    if "messages" not in seen:
        raise ValueError("Liste messages absente")
    if reader.peek():
        raise ValueError("Données après la fin de l’objet JSON")


def sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFC", value.replace("\r\n", "\n").replace("\r", "\n"))


def canonical_json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def parse_unix_timestamp(raw_unix: object, raw_date: object, label: str) -> tuple[datetime, str]:
    if not isinstance(raw_date, str) or not raw_date.strip():
        raise ValueError(f"Champ {label} absent ou non textuel.")
    try:
        datetime.fromisoformat(raw_date)
    except ValueError:
        raise ValueError(f"Format ISO invalide pour {label}.") from None
    if isinstance(raw_unix, bool) or not isinstance(raw_unix, (str, int)):
        raise ValueError(f"Horodatage Unix {label}_unixtime invalide.")
    if isinstance(raw_unix, str) and not re.fullmatch(r"[0-9]+", raw_unix):
        raise ValueError(f"Horodatage Unix {label}_unixtime non entier.")
    seconds = int(raw_unix)
    if seconds <= 0:
        raise ValueError(f"Horodatage Unix {label}_unixtime non positif.")
    return datetime.fromtimestamp(seconds, tz=timezone.utc), raw_date


def validate_entity_dict(entity: object, location: str) -> dict[str, str]:
    if not isinstance(entity, dict):
        raise ValueError(f"Entité non objet dans {location}.")
    unknown = set(entity) - {"type", "text", "href", "language"}
    if unknown:
        raise ValueError(f"Champs d’entité non reconnus dans {location} : {', '.join(sorted(unknown))}.")
    entity_type = entity.get("type")
    text = entity.get("text")
    if not isinstance(entity_type, str) or entity_type not in ALLOWED_ENTITY_TYPES:
        raise ValueError(f"Type d’entité non reconnu dans {location}.")
    if not isinstance(text, str):
        raise ValueError(f"Texte d’entité absent ou non textuel dans {location}.")
    normalized = {"type": entity_type, "text": normalize_text(text)}
    for optional_key in ("href", "language"):
        if optional_key in entity:
            val = entity[optional_key]
            if not isinstance(val, str):
                raise ValueError(f"Attribut {optional_key} non textuel dans {location}.")
            normalized[optional_key] = normalize_text(val)
    return normalized


def extract_and_validate_text(message: dict) -> tuple[str, str, list[dict[str, str]]]:
    if "text" not in message:
        raise ValueError("Champ text absent du message.")
    value = message["text"]
    rich_entities: list[dict[str, str]] = []
    if isinstance(value, str):
        raw_text = value
        text_format = "string"
    elif isinstance(value, list):
        parts: list[str] = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict):
                normalized_entity = validate_entity_dict(item, "text[]")
                parts.append(item["text"])
                if normalized_entity["type"] != "plain":
                    rich_entities.append(normalized_entity)
            else:
                raise ValueError("Élément de text[] ni chaîne ni objet d’entité.")
        raw_text = "".join(parts)
        text_format = "list"
    else:
        raise ValueError("Format du champ text non pris en charge.")

    if "text_entities" in message:
        entities_field = message["text_entities"]
        if not isinstance(entities_field, list):
            raise ValueError("Champ text_entities non liste.")
        explicit_rich = []
        for item in entities_field:
            normalized_entity = validate_entity_dict(item, "text_entities[]")
            if normalized_entity["type"] != "plain":
                explicit_rich.append(normalized_entity)
        if not rich_entities and explicit_rich:
            rich_entities = explicit_rich
        elif rich_entities and explicit_rich and rich_entities != explicit_rich:
            raise ValueError("Incohérence entre les entités de text[] et text_entities[].")

    return raw_text, text_format, rich_entities


def compute_semantic_revision_hash(message: dict, clean_text: str,
                                   rich_entities: list[dict[str, str]]) -> str:
    """Calcule le SHA-256 du payload sémantique canonisé.

    Exclut les métadonnées volatiles ou d’export (reactions, edited, edited_unixtime,
    date locale sans fuseau, price_stars, is_broadcast_messages_allowed) tout en
    incluant l’identité du message, l’instant Unix UTC, le texte normalisé NFC,
    les entités enrichies (dont href), les acteurs, références et descripteurs média.
    """
    scalars: dict[str, object] = {}
    for key in SEMANTIC_SCALAR_KEYS:
        if key in message:
            val = message[key]
            scalars[key] = normalize_text(val) if isinstance(val, str) else val
    canonical = {
        "schema": "telegram-raw-semantic-v1",
        "scalars": scalars,
        "clean_text": clean_text,
        "rich_entities": rich_entities,
    }
    return sha256(canonical_json_bytes(canonical)).hexdigest()


def parse_message_record(record_index: int, raw_item: object,
                         seen_ids_in_export: set[int]) -> NormalizedSourceMessage | AnomalyRecord:
    if not isinstance(raw_item, dict):
        return AnomalyRecord(
            record_index=record_index,
            message_id=None,
            anomaly_code="NON_OBJECT_MESSAGE",
            detail="L’élément de messages[] n’est pas un objet JSON.",
            raw_payload={"invalid_item": raw_item},
        )

    raw_id = raw_item.get("id")
    message_id = raw_id if type(raw_id) is int and raw_id > 0 else None
    if message_id is None:
        return AnomalyRecord(
            record_index=record_index,
            message_id=None,
            anomaly_code="INVALID_MESSAGE_ID",
            detail="Identifiant messages[].id absent ou non entier strictement positif.",
            raw_payload=raw_item,
        )

    if message_id in seen_ids_in_export:
        return AnomalyRecord(
            record_index=record_index,
            message_id=message_id,
            anomaly_code="DUPLICATE_MESSAGE_ID_IN_EXPORT",
            detail="Identifiant messages[].id dupliqué dans le même fichier d’export.",
            raw_payload=raw_item,
        )

    unknown_keys = set(raw_item) - ALLOWED_MESSAGE_KEYS
    if unknown_keys:
        return AnomalyRecord(
            record_index=record_index,
            message_id=message_id,
            anomaly_code="UNKNOWN_MESSAGE_FIELDS",
            detail="Champs non reconnus : " + ", ".join(sorted(unknown_keys)) + ".",
            raw_payload=raw_item,
        )

    message_type = raw_item.get("type")
    if message_type not in {"message", "service"}:
        return AnomalyRecord(
            record_index=record_index,
            message_id=message_id,
            anomaly_code="INVALID_MESSAGE_TYPE",
            detail="Type de message absent ou non pris en charge.",
            raw_payload=raw_item,
        )

    service_action = raw_item.get("action")
    if message_type == "service":
        if not isinstance(service_action, str) or not service_action.strip():
            return AnomalyRecord(
                record_index=record_index,
                message_id=message_id,
                anomaly_code="INVALID_SERVICE_ACTION",
                detail="Un message de service doit comporter une action textuelle non vide.",
                raw_payload=raw_item,
            )
    elif "action" in raw_item:
        return AnomalyRecord(
            record_index=record_index,
            message_id=message_id,
            anomaly_code="INVALID_SERVICE_ACTION",
            detail="Un message de publication ne doit pas comporter de champ action.",
            raw_payload=raw_item,
        )

    try:
        published_at, published_date_raw = parse_unix_timestamp(
            raw_item.get("date_unixtime"), raw_item.get("date"), "date"
        )
        edited_at = None
        edited_date_raw = None
        if "edited" in raw_item or "edited_unixtime" in raw_item:
            if "edited" not in raw_item or "edited_unixtime" not in raw_item:
                raise ValueError("Champs edited et edited_unixtime indissociables.")
            edited_at, edited_date_raw = parse_unix_timestamp(
                raw_item.get("edited_unixtime"), raw_item.get("edited"), "edited"
            )
    except ValueError as error:
        return AnomalyRecord(
            record_index=record_index,
            message_id=message_id,
            anomaly_code="INVALID_TIMESTAMP",
            detail=str(error),
            raw_payload=raw_item,
        )

    try:
        raw_text, text_format, rich_entities = extract_and_validate_text(raw_item)
    except ValueError as error:
        return AnomalyRecord(
            record_index=record_index,
            message_id=message_id,
            anomaly_code="UNSUPPORTED_TEXT_FORMAT",
            detail=str(error),
            raw_payload=raw_item,
        )

    try:
        for key in STRING_METADATA_KEYS:
            if key in raw_item and not isinstance(raw_item[key], str):
                raise ValueError(f"Champ {key} non textuel.")
        for key in NON_NEGATIVE_INT_KEYS:
            if key in raw_item and (type(raw_item[key]) is not int or raw_item[key] < 0):
                raise ValueError(f"Champ {key} doit être un entier positif ou nul.")
        for key in POSITIVE_INT_KEYS:
            if key in raw_item and (type(raw_item[key]) is not int or raw_item[key] <= 0):
                raise ValueError(f"Champ {key} doit être un entier strictement positif.")
        if ("is_broadcast_messages_allowed" in raw_item
                and type(raw_item["is_broadcast_messages_allowed"]) is not bool):
            raise ValueError("Champ is_broadcast_messages_allowed non booléen.")
        if "reactions" in raw_item:
            reactions = raw_item["reactions"]
            if not isinstance(reactions, list):
                raise ValueError("Champ reactions non liste.")
            for reaction in reactions:
                if not isinstance(reaction, dict) or not set(reaction) <= {"type", "emoji", "count"}:
                    raise ValueError("Structure d’élément reactions invalide.")
                if (not isinstance(reaction.get("type"), str)
                        or type(reaction.get("count")) is not int
                        or reaction["count"] < 0):
                    raise ValueError("Type ou compteur de réaction invalide.")
                if "emoji" in reaction and not isinstance(reaction["emoji"], str):
                    raise ValueError("Emoji de réaction non textuel.")
    except ValueError as error:
        return AnomalyRecord(
            record_index=record_index,
            message_id=message_id,
            anomaly_code="INVALID_METADATA_TYPES",
            detail=str(error),
            raw_payload=raw_item,
        )

    seen_ids_in_export.add(message_id)
    clean_text = normalize_text(raw_text)
    clean_text_hash = sha256(clean_text.encode("utf-8")).hexdigest()
    payload_sha256 = sha256(canonical_json_bytes(raw_item)).hexdigest()
    source_revision_hash = compute_semantic_revision_hash(raw_item, clean_text, rich_entities)
    has_media = any(key in raw_item for key in MEDIA_INDICATOR_KEYS)

    return NormalizedSourceMessage(
        record_index=record_index,
        message_id=message_id,
        message_type=message_type,
        service_action=service_action,
        published_at=published_at,
        published_date_raw=published_date_raw,
        edited_at=edited_at,
        edited_date_raw=edited_date_raw,
        text_format=text_format,
        has_media=has_media,
        raw_payload=raw_item,
        payload_sha256=payload_sha256,
        raw_text=raw_text,
        clean_text=clean_text,
        clean_text_hash=clean_text_hash,
        source_revision_hash=source_revision_hash,
    )


def message_advisory_lock_key(source_name: str, channel_id: str, message_id: int) -> int:
    digest = sha256(f"TGRAMRAW:{source_name}:{channel_id}:{message_id}".encode("utf-8")).digest()[:8]
    return int.from_bytes(digest, "big", signed=True)


def validate_root_metadata(metadata: dict[str, object]) -> tuple[str, str | None, str | None]:
    raw_channel_id = metadata.get("id")
    if type(raw_channel_id) is not int or raw_channel_id <= 0:
        raise IngestionError("Identifiant racine du canal (id) absent ou non entier strictement positif.")
    channel_name = metadata.get("name")
    if channel_name is not None and not isinstance(channel_name, str):
        raise IngestionError("Nom racine du canal (name) non textuel.")
    channel_type = metadata.get("type")
    if channel_type is not None and not isinstance(channel_type, str):
        raise IngestionError("Type racine du canal (type) non textuel.")
    return str(raw_channel_id), channel_name, channel_type


def read_root_metadata_fallback(path: Path, chunk_size: int = 65536) -> dict[str, object]:
    metadata: dict[str, object] = {}
    with path.open("r", encoding="utf-8-sig") as stream:
        for kind, payload in stream_export_items(stream, chunk_size=chunk_size, allow_non_object_messages=True):
            if kind == "metadata":
                key, value = payload
                metadata[key] = value
    return metadata


class HistoricalAdapter:
    """Import progressif et idempotent d’un export Telegram vers raw.source_messages."""

    def __init__(self, settings: Settings, *, source_name: str = "telegram_export",
                 batch_size: int | None = None, timeout: float = 5.0,
                 max_batches: int | None = None):
        if settings.database_url is None:
            raise IngestionError("DATABASE_URL nécessaire à l’ingestion RAW.")
        cleaned_source = source_name.strip()
        if not cleaned_source:
            raise IngestionError("source_name ne peut pas être vide.")
        effective_batch = settings.batch_size if batch_size is None else batch_size
        if type(effective_batch) is not int or effective_batch <= 0:
            raise IngestionError("batch_size doit être un entier strictement positif.")
        if max_batches is not None and (type(max_batches) is not int or max_batches <= 0):
            raise IngestionError("max_batches doit être un entier strictement positif.")
        self.settings = settings
        self.source_name = cleaned_source
        self.batch_size = effective_batch
        self.timeout = timeout
        self.max_batches = max_batches

    def ingest_file(self, path: Path) -> dict:
        if not path.is_file():
            raise IngestionError("Fichier d’export introuvable ou inaccessible.")
        try:
            file_sha256 = sha256_file(path)
        except OSError:
            raise IngestionError("Lecture du fichier d’export impossible.") from None

        import psycopg

        try:
            with psycopg.connect(
                self.settings.database_url,
                connect_timeout=ceil(self.timeout),
                autocommit=True,
            ) as connection:
                self._require_raw_tables(connection)
                ingestion_id = self._start_ingestion_run(connection, path.name, file_sha256)
                return self._stream_and_persist(connection, path, ingestion_id, file_sha256)
        except psycopg.Error as error:
            code = error.sqlstate if error.sqlstate and re.fullmatch(r"[A-Z0-9]{5}", error.sqlstate) else "inconnu"
            raise IngestionError(f"Échec PostgreSQL pendant l’ingestion RAW (SQLSTATE {code}).") from None

    @staticmethod
    def _require_raw_tables(connection) -> None:
        row = connection.execute(
            "SELECT to_regclass('raw.source_messages'), to_regclass('raw.ingestion_log'), "
            "to_regclass('raw.ingestion_anomalies')"
        ).fetchone()
        if not row or any(item is None for item in row):
            raise IngestionError("Tables RAW absentes ; appliquer d’abord les migrations (telegram-data migrate apply).")

    def _start_ingestion_run(self, connection, file_name: str, file_sha256: str) -> int:
        with connection.transaction():
            row = connection.execute(
                "INSERT INTO raw.ingestion_log (source_name, source_file_name, source_file_sha256, status) "
                "VALUES (%s, %s, %s, 'RUNNING') RETURNING ingestion_id",
                (self.source_name, file_name, file_sha256),
            ).fetchone()
            return int(row[0])

    def _stream_and_persist(self, connection, path: Path, ingestion_id: int, file_sha256: str) -> dict:
        metadata: dict[str, object] = {}
        channel_info: tuple[str, str | None, str | None] | None = None
        seen_ids: set[int] = set()
        pending_batch: list[NormalizedSourceMessage | AnomalyRecord] = []
        counts = {"total": 0, "inserted": 0, "reused": 0, "anomalies": 0, "batches": 0}
        last_message_id: int | None = None
        record_index = 0

        try:
            with path.open("r", encoding="utf-8-sig") as stream:
                for kind, item in stream_export_items(stream, allow_non_object_messages=True):
                    if kind == "metadata":
                        key, value = item
                        metadata[key] = value
                        continue

                    if channel_info is None:
                        if "id" not in metadata:
                            metadata.update(read_root_metadata_fallback(path))
                        channel_info = validate_root_metadata(metadata)
                        self._update_channel_metadata(connection, ingestion_id, channel_info, metadata)

                    parsed = parse_message_record(record_index, item, seen_ids)
                    record_index += 1
                    pending_batch.append(parsed)

                    if len(pending_batch) >= self.batch_size:
                        last_message_id = self._flush_batch(
                            connection, ingestion_id, channel_info[0], pending_batch, counts, last_message_id
                        )
                        pending_batch.clear()
                        if self.max_batches is not None and counts["batches"] >= self.max_batches:
                            raise IngestionError("Interruption demandée après la limite de lots configurée.")

            if channel_info is None:
                channel_info = validate_root_metadata(metadata)
            self._update_channel_metadata(connection, ingestion_id, channel_info, metadata)

            if pending_batch:
                last_message_id = self._flush_batch(
                    connection, ingestion_id, channel_info[0], pending_batch, counts, last_message_id
                )
                pending_batch.clear()

            final_status = "COMPLETED_WITH_ANOMALIES" if counts["anomalies"] > 0 else "COMPLETED"
            with connection.transaction():
                connection.execute(
                    "UPDATE raw.ingestion_log "
                    "SET status = %s, updated_at = clock_timestamp(), finished_at = clock_timestamp() "
                    "WHERE ingestion_id = %s",
                    (final_status, ingestion_id),
                )
            return {
                "status": final_status,
                "ingestion_id": ingestion_id,
                "source_name": self.source_name,
                "source_file_name": path.name,
                "source_file_sha256": file_sha256,
                "channel_id": channel_info[0],
                "channel_type": channel_info[2],
                "total_records": counts["total"],
                "inserted_versions": counts["inserted"],
                "reused_versions": counts["reused"],
                "anomaly_count": counts["anomalies"],
                "batches_committed": counts["batches"],
                "last_message_id": last_message_id,
            }
        except Exception as error:
            summary = str(error) if isinstance(error, (IngestionError, ValueError)) else "Erreur technique d’ingestion."
            try:
                with connection.transaction():
                    connection.execute(
                        "UPDATE raw.ingestion_log "
                        "SET status = 'FAILED', error_summary = %s, "
                        "updated_at = clock_timestamp(), finished_at = clock_timestamp() "
                        "WHERE ingestion_id = %s",
                        (summary[:500], ingestion_id),
                    )
            except Exception:
                pass
            if isinstance(error, IngestionError):
                raise
            if isinstance(error, ValueError):
                raise IngestionError(f"Format JSON d’export invalide : {error}") from None
            raise

    @staticmethod
    def _update_channel_metadata(connection, ingestion_id: int,
                                 channel_info: tuple[str, str | None, str | None],
                                 metadata: dict[str, object]) -> None:
        channel_id, channel_name, channel_type = channel_info
        with connection.transaction():
            connection.execute(
                "UPDATE raw.ingestion_log "
                "SET channel_id = %s, channel_name = %s, channel_type = %s, "
                "root_metadata = %s::jsonb, updated_at = clock_timestamp() "
                "WHERE ingestion_id = %s",
                (channel_id, channel_name, channel_type,
                 json.dumps(metadata, ensure_ascii=False), ingestion_id),
            )

    def _flush_batch(self, connection, ingestion_id: int, channel_id: str,
                     batch: list[NormalizedSourceMessage | AnomalyRecord],
                     counts: dict[str, int], last_message_id: int | None) -> int | None:
        inserted = 0
        reused = 0
        anomalies = 0
        batch_last_id = last_message_id

        with connection.transaction():
            connection.execute("SET LOCAL lock_timeout = '5000ms'")
            connection.execute("SET LOCAL statement_timeout = '30000ms'")
            for item in batch:
                if isinstance(item, AnomalyRecord):
                    connection.execute(
                        "INSERT INTO raw.ingestion_anomalies "
                        "(ingestion_id, record_index, message_id, anomaly_code, detail, raw_payload) "
                        "VALUES (%s, %s, %s, %s, %s, %s::jsonb)",
                        (
                            ingestion_id,
                            item.record_index,
                            item.message_id,
                            item.anomaly_code,
                            item.detail,
                            json.dumps(item.raw_payload, ensure_ascii=False),
                        ),
                    )
                    anomalies += 1
                    continue

                lock_key = message_advisory_lock_key(self.source_name, channel_id, item.message_id)
                connection.execute("SELECT pg_advisory_xact_lock(%s)", (lock_key,))

                existing = connection.execute(
                    "SELECT source_message_id, source_version FROM raw.source_messages "
                    "WHERE source_name = %s AND channel_id = %s "
                    "AND message_id = %s AND source_revision_hash = %s",
                    (self.source_name, channel_id, item.message_id, item.source_revision_hash),
                ).fetchone()

                payload_json = json.dumps(item.raw_payload, ensure_ascii=False)
                if existing is not None:
                    connection.execute(
                        "UPDATE raw.source_messages "
                        "SET latest_payload = %s::jsonb, last_seen_ingestion_id = %s, "
                        "last_seen_at = clock_timestamp() "
                        "WHERE source_message_id = %s",
                        (payload_json, ingestion_id, existing[0]),
                    )
                    reused += 1
                else:
                    next_version_row = connection.execute(
                        "SELECT COALESCE(MAX(source_version), 0) + 1 FROM raw.source_messages "
                        "WHERE source_name = %s AND channel_id = %s AND message_id = %s",
                        (self.source_name, channel_id, item.message_id),
                    ).fetchone()
                    next_version = int(next_version_row[0])
                    connection.execute(
                        "INSERT INTO raw.source_messages ("
                        "source_name, channel_id, message_id, source_version, "
                        "source_revision_hash, payload_sha256, message_type, service_action, "
                        "published_at, published_date_raw, edited_at, edited_date_raw, "
                        "text_format, has_media, raw_payload, latest_payload, "
                        "raw_text, clean_text, clean_text_hash, "
                        "first_ingestion_id, last_seen_ingestion_id"
                        ") VALUES ("
                        "%s, %s, %s, %s, "
                        "%s, %s, %s, %s, "
                        "%s, %s, %s, %s, "
                        "%s, %s, %s::jsonb, %s::jsonb, "
                        "%s, %s, %s, "
                        "%s, %s"
                        ")",
                        (
                            self.source_name,
                            channel_id,
                            item.message_id,
                            next_version,
                            item.source_revision_hash,
                            item.payload_sha256,
                            item.message_type,
                            item.service_action,
                            item.published_at,
                            item.published_date_raw,
                            item.edited_at,
                            item.edited_date_raw,
                            item.text_format,
                            item.has_media,
                            payload_json,
                            payload_json,
                            item.raw_text,
                            item.clean_text,
                            item.clean_text_hash,
                            ingestion_id,
                            ingestion_id,
                        ),
                    )
                    inserted += 1
                batch_last_id = item.message_id

            counts["total"] += inserted + reused + anomalies
            counts["inserted"] += inserted
            counts["reused"] += reused
            counts["anomalies"] += anomalies
            counts["batches"] += 1

            connection.execute(
                "UPDATE raw.ingestion_log "
                "SET total_records = %s, inserted_versions = %s, reused_versions = %s, "
                "anomaly_count = %s, last_message_id = %s, updated_at = clock_timestamp() "
                "WHERE ingestion_id = %s",
                (
                    counts["total"],
                    counts["inserted"],
                    counts["reused"],
                    counts["anomalies"],
                    batch_last_id,
                    ingestion_id,
                ),
            )
        return batch_last_id
