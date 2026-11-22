"""Diagnostic de configuration et contrôles explicites des services."""

from __future__ import annotations

import argparse
import json
import platform
import sys
import math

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
    doctor = commands.add_parser("doctor", help="Vérifier la configuration ; contrôler les services avec --check-services.")
    doctor.add_argument("--json", action="store_true", help="Afficher un rapport JSON sans secret de connexion.")
    doctor.add_argument("--check-services", action="store_true", help="Tester PostgreSQL, ses extensions et les modèles disponibles dans Ollama.")
    doctor.add_argument("--timeout", type=float, default=3.0, help="Délai de connexion par service, entre 0 et 30 secondes.")
    args = parser.parse_args(argv)
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= 30:
        parser.error("--timeout doit être supérieur à 0 et inférieur ou égal à 30.")
    try:
        settings = Settings.from_env()
    except ConfigurationError as error:
        print(f"Configuration invalide : {error}", file=sys.stderr)
        return 2
    report = doctor_report(settings)
    if args.check_services:
        from telegram_data.diagnostics import check_services
        checks = check_services(settings, args.timeout)
        report.update(services_checked=True, checks=checks, database_status=checks["database"]["status"],
                      ollama_status=checks["ollama"]["status"])
    if args.json:
        print(json.dumps(report, ensure_ascii=False, sort_keys=True))
    else:
        print(f"Telegram Data {__version__} — Python {report['python_version']}")
        print("Configuration locale valide.")
        print("Base de données : " + ("configurée" if report["database_configured"] else "non configurée"))
        if args.check_services:
            print(f"PostgreSQL : {report['database_status']} ; Ollama : {report['ollama_status']}")
        else:
            print("Services PostgreSQL et Ollama : non vérifiés (diagnostic local uniquement).")
    return 1 if args.check_services and any(check["status"] != "OK" for check in report["checks"].values()) else 0
