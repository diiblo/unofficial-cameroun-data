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
    smoke = commands.add_parser("models-smoke", help="Tester les deux modèles sur des exemples synthétiques et vérifier pgvector.")
    smoke.add_argument("--json", action="store_true", help="Afficher les résultats techniques et digests en JSON.")
    smoke.add_argument("--timeout", type=float, default=120.0, help="Délai réseau par appel, au plus 300 secondes.")
    args = parser.parse_args(argv)
    max_timeout = 30 if args.command == "doctor" else 300
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= max_timeout:
        parser.error(f"--timeout doit être supérieur à 0 et inférieur ou égal à {max_timeout}.")
    try:
        settings = Settings.from_env()
    except ConfigurationError as error:
        print(f"Configuration invalide : {error}", file=sys.stderr)
        return 2
    if args.command == "models-smoke":
        from telegram_data.model_smoke import SmokeError, run_model_smoke
        try:
            report = run_model_smoke(settings, args.timeout)
        except SmokeError as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Contrôle des modèles échoué : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(f"Modèles et pgvector : OK ; embeddings de {report['embedding']['dimension']} dimensions.")
            print("Essais synthétiques uniquement ; qualité métier non validée.")
        return 0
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
