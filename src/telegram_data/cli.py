"""Première CLI : diagnostic local de configuration, sans connexion aux services."""

from __future__ import annotations

import argparse
import json
import platform
import sys

from telegram_data import __version__
from telegram_data.settings import ConfigurationError, Settings


def doctor_report(settings: Settings) -> dict:
    return {"application_version": __version__, "python_version": platform.python_version(),
            "configuration_valid": True, "database_configured": settings.database_url is not None,
            "ollama_base_url": settings.ollama_base_url,
            "extraction_model": settings.extraction_model, "embedding_model": settings.embedding_model,
            "batch_size": settings.batch_size, "llm_concurrency": settings.llm_concurrency,
            "operator_configured": settings.operator_id is not None,
            "services_checked": False, "database_status": "NOT_CHECKED", "ollama_status": "NOT_CHECKED"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="telegram-data", description="Telegram Data — diagnostic du socle applicatif.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="Vérifier la configuration locale, sans appeler les services.")
    doctor.add_argument("--json", action="store_true", help="Afficher un rapport JSON sans secret de connexion.")
    args = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
    except ConfigurationError as error:
        print(f"Configuration invalide : {error}", file=sys.stderr)
        return 2
    report = doctor_report(settings)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(f"Telegram Data {__version__} — Python {report['python_version']}")
        print("Configuration locale valide.")
        print("Base de données : " + ("configurée" if report["database_configured"] else "non configurée"))
        print("Services PostgreSQL et Ollama : non vérifiés (diagnostic local uniquement).")
    return 0
