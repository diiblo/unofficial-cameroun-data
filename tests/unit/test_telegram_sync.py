"""Tests unitaires pour la synchronisation MTProto Telegram (telegram_sync)."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from telegram_data.ingestion import parse_message_record
from telegram_data.settings import ConfigurationError, Settings
from telegram_data.telegram_sync import (
    FetchedChannelBatch,
    TelegramSyncConfig,
    TelegramSyncError,
    TelegramSyncService,
    build_export_envelope,
    telethon_message_to_export_dict,
)


class FakeFetcher:
    def __init__(self, batch: FetchedChannelBatch) -> None:
        self.batch = batch
        self.calls: list[tuple[int, int]] = []

    def fetch_since(self, *, min_id: int, limit: int) -> FetchedChannelBatch:
        self.calls.append((min_id, limit))
        return self.batch


class TelegramSyncTests(unittest.TestCase):
    def test_config_validates_env_and_hides_api_hash_in_repr(self) -> None:
        cfg = TelegramSyncConfig.from_env({
            "TELEGRAM_API_ID": "123456",
            "TELEGRAM_API_HASH": "0123456789abcdef0123456789abcdef",
            "TELEGRAM_SYNC_CHANNEL": "@mon_canal_public",
        })
        self.assertEqual(cfg.api_id, 123456)
        self.assertEqual(cfg.channel, "mon_canal_public")
        self.assertNotIn("0123456789abcdef", repr(cfg))

        with self.assertRaises(ConfigurationError):
            TelegramSyncConfig.from_env({"TELEGRAM_API_ID": "abc", "TELEGRAM_API_HASH": "0123456789abcdef", "TELEGRAM_SYNC_CHANNEL": "mon_canal"})
        with self.assertRaises(ConfigurationError):
            TelegramSyncConfig.from_env({"TELEGRAM_API_ID": "123", "TELEGRAM_API_HASH": "not-hex!", "TELEGRAM_SYNC_CHANNEL": "mon_canal"})

    def test_telethon_message_converts_cleanly_for_historical_adapter(self) -> None:
        msg = SimpleNamespace(
            id=42600,
            date=datetime(2026, 12, 22, 18, 30, 0, tzinfo=timezone.utc),
            edit_date=datetime(2026, 12, 22, 18, 45, 0, tzinfo=timezone.utc),
            message="Incendie signalé à Douala Akwa.",
            media=SimpleNamespace(),
            action=None,
        )
        converted = telethon_message_to_export_dict(msg)
        self.assertEqual(converted["id"], 42600)
        self.assertEqual(converted["type"], "message")
        self.assertIn("edited_unixtime", converted)
        self.assertIn("media_type", converted)

        # Doit être accepté sans erreur par parse_message_record() de ingestion.py
        parsed = parse_message_record(0, converted, set())
        self.assertEqual(parsed.message_id, 42600)
        self.assertEqual(parsed.clean_text, "Incendie signalé à Douala Akwa.")
        self.assertTrue(parsed.has_media)

        # Message de service
        svc = SimpleNamespace(id=42601, date=datetime(2026, 12, 22, 19, 0, 0, tzinfo=timezone.utc), action=SimpleNamespace())
        svc_dict = telethon_message_to_export_dict(svc)
        self.assertEqual(svc_dict["type"], "service")
        env = build_export_envelope("Canal Test", 1942777860, [converted, svc_dict])
        self.assertEqual(env["id"], 1942777860)
        self.assertEqual(len(env["messages"]), 2)

    def test_sync_service_dry_run_up_to_date_and_channel_mismatch(self) -> None:
        settings = Settings.from_env({"DATABASE_URL": "postgresql://u:p@localhost:5432/db"})
        cfg = TelegramSyncConfig(
            api_id=123456,
            api_hash="0123456789abcdef0123456789abcdef",
            channel="canal_test",
            session_path=Path("/tmp/test_sync.session"),
        )
        msg_dict = {
            "id": 42600,
            "type": "message",
            "date": "2026-12-22T18:30:00",
            "date_unixtime": "1797964200",
            "text": "Fait de test à Yaoundé.",
        }

        # 1. Dry-run avec 1 nouveau message
        fetcher = FakeFetcher(FetchedChannelBatch("1942777860", "Canal", (msg_dict,)))
        svc = TelegramSyncService(settings, cfg, fetcher=fetcher)
        with patch.object(svc, "_read_cursor", return_value=("1942777860", 42599)):
            res = svc.sync(limit=50, dry_run=True)
        self.assertEqual(fetcher.calls, [(42599, 50)])
        self.assertEqual(res["status"], "DRY_RUN")
        self.assertEqual(res["fetched"], 1)
        self.assertEqual(res["latest_id"], 42600)

        # 2. Aucun nouveau message -> UP_TO_DATE
        empty_fetcher = FakeFetcher(FetchedChannelBatch("1942777860", "Canal", ()))
        svc_empty = TelegramSyncService(settings, cfg, fetcher=empty_fetcher)
        with patch.object(svc_empty, "_read_cursor", return_value=("1942777860", 42599)):
            res_empty = svc_empty.sync()
        self.assertEqual(res_empty["status"], "UP_TO_DATE")
        self.assertEqual(res_empty["fetched"], 0)

        # 3. Mauvais canal -> refusé
        wrong_fetcher = FakeFetcher(FetchedChannelBatch("999999", "Autre", (msg_dict,)))
        svc_wrong = TelegramSyncService(settings, cfg, fetcher=wrong_fetcher)
        with patch.object(svc_wrong, "_read_cursor", return_value=("1942777860", 42599)):
            with self.assertRaises(TelegramSyncError):
                svc_wrong.sync()

        # 4. Sync complet avec HistoricalAdapter + JobQueue mockés
        svc_full = TelegramSyncService(settings, cfg, fetcher=fetcher)
        with (
            patch.object(svc_full, "_read_cursor", return_value=("1942777860", 42599)),
            patch("telegram_data.telegram_sync.HistoricalAdapter.ingest_file", return_value={"inserted_versions": 1, "reused_versions": 0}) as mock_ingest,
            patch("telegram_data.telegram_sync.JobQueue.enqueue_extract_jobs", return_value={"enqueued": 1}) as mock_enqueue,
        ):
            res_full = svc_full.sync(limit=100, dry_run=False)
        mock_ingest.assert_called_once()
        mock_enqueue.assert_called_once()
        self.assertEqual(res_full["status"], "SYNCED")
        self.assertEqual(res_full["inserted"], 1)
        self.assertEqual(res_full["enqueued_extract"], 1)


if __name__ == "__main__":
    unittest.main()
