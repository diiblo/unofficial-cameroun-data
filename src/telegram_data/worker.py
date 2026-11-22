"""Contrôle préalable du futur worker, sans réservation ni traitement de travaux."""

from telegram_data.diagnostics import check_services
from telegram_data.migrations import MigrationError, run_migrations
from telegram_data.settings import Settings


def worker_check(settings: Settings, timeout: float) -> dict:
    checks = check_services(settings, timeout)
    try:
        migrations = run_migrations(settings, apply=False, timeout=timeout)
    except MigrationError as error:
        migrations = {"status": "FAILED", "error": str(error)}
    ready = all(check["status"] == "OK" for check in checks.values()) and migrations["status"] == "UP_TO_DATE"
    return {"status": "READY" if ready else "NOT_READY", "mode": "PREFLIGHT_ONLY",
            "processing_enabled": False, "checks": checks, "migrations": migrations}
