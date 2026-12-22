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
    migrate = commands.add_parser("migrate", help="Consulter ou appliquer les migrations SQL embarquées.")
    migrate.add_argument("action", choices=("status", "apply"))
    migrate.add_argument("--json", action="store_true", help="Afficher l’historique et les migrations en attente en JSON.")
    migrate.add_argument("--timeout", type=float, default=5.0, help="Délai de connexion PostgreSQL, au plus 30 secondes.")
    from pathlib import Path
    worker = commands.add_parser("worker-check", help="Vérifier les prérequis du futur worker sans traiter de message.")
    worker.add_argument("--json", action="store_true", help="Afficher les services et l’état des migrations en JSON.")
    worker.add_argument("--timeout", type=float, default=3.0, help="Délai de connexion par contrôle, au plus 30 secondes.")
    ingest = commands.add_parser("ingest", help="Importer progressivement un export Telegram JSON dans raw.source_messages.")
    ingest.add_argument("--file", type=Path, required=True, help="Chemin du fichier d’export JSON Telegram.")
    ingest.add_argument("--source-name", default="telegram_export", help="Identifiant logique de la source (défaut : telegram_export).")
    ingest.add_argument("--batch-size", type=int, default=None, help="Taille de lot transactionnel (défaut : TELEGRAM_DATA_BATCH_SIZE).")
    ingest.add_argument("--json", action="store_true", help="Afficher le bilan d’ingestion en JSON.")
    ingest.add_argument("--timeout", type=float, default=5.0, help="Délai de connexion PostgreSQL, au plus 30 secondes.")
    jobs_cmd = commands.add_parser("jobs", help="Consulter l’état de la file durable PostgreSQL (lecture seule).")
    jobs_cmd.add_argument("action", choices=("status",))
    jobs_cmd.add_argument("--json", action="store_true", help="Afficher les compteurs de jobs, candidats et revues en JSON.")
    jobs_cmd.add_argument("--timeout", type=float, default=5.0, help="Délai de connexion PostgreSQL, au plus 30 secondes.")
    ext_smoke = commands.add_parser("extract-smoke", help="Tester le contrat complet d’extraction IA (0, 1 et 2 faits avec preuves) sur cas synthétiques.")
    ext_smoke.add_argument("--json", action="store_true", help="Afficher le résultat du contrat d’extraction en JSON.")
    ext_smoke.add_argument("--timeout", type=float, default=180.0, help="Délai réseau par appel Ollama, au plus 300 secondes.")
    emb_smoke = commands.add_parser("embed-smoke", help="Tester les signatures versionnées et la discrimination cosinus sur cas synthétiques.")
    emb_smoke.add_argument("--json", action="store_true", help="Afficher le résultat des signatures et embeddings en JSON.")
    emb_smoke.add_argument("--timeout", type=float, default=180.0, help="Délai réseau par appel Ollama, au plus 300 secondes.")
    matching = commands.add_parser("match", help="Calculer une proposition et ouvrir sa revue humaine.")
    matching.add_argument("action", choices=("next","evaluate"))
    matching.add_argument("--benchmark", type=Path, help="Références privées et groupes d’évaluation.")
    matching.add_argument("--predictions", type=Path, help="Prédictions indépendantes à mesurer.")
    matching.add_argument("--worker-id", default="match-worker-1")
    matching.add_argument("--json", action="store_true")
    matching.add_argument("--timeout", type=float, default=5.0)
    review = commands.add_parser("review", help="Lister, inspecter ou décider un dossier de revue.")
    review.add_argument("action", choices=("list","show","event","decide","correct"))
    review.add_argument("id", type=int, nargs="?")
    review.add_argument("--action", dest="decision", choices=("CREATE_EVENT","LINK_EXISTING","ACCEPT_UPDATE","REJECT_CANDIDATE","DEFER"))
    review.add_argument("--operator", help="Identité explicite ; sinon TELEGRAM_DATA_OPERATOR_ID.")
    review.add_argument("--reason")
    review.add_argument("--expected-version", type=int)
    review.add_argument("--event-id", type=int)
    review.add_argument("--expected-event-revision", type=int)
    review.add_argument("--plan", type=Path, help="Plan JSON de correction canonique, aperçu par défaut.")
    review.add_argument("--apply", action="store_true", help="Appliquer explicitement le plan de correction.")
    review.add_argument("--limit", type=int, default=50)
    review.add_argument("--json", action="store_true")
    review.add_argument("--timeout", type=float, default=5.0)
    export_cmd = commands.add_parser("export", help="Exporter les vues analytiques (CSV, XLSX, Parquet, GeoJSON) ou vérifier leur réconciliation SQL.")
    export_cmd.add_argument("action", choices=("all", "reconcile"))
    export_cmd.add_argument("--output-dir", type=Path, required=True, help="Répertoire de destination des exports analytiques.")
    export_cmd.add_argument("--json", action="store_true", help="Afficher le manifeste ou le rapport de réconciliation en JSON.")
    export_cmd.add_argument("--timeout", type=float, default=5.0, help="Délai de connexion PostgreSQL, au plus 30 secondes.")
    backfill_cmd = commands.add_parser("backfill", help="Contrôler les prérequis, exécuter le pipeline de backfill, détecter les quasi-doublons ou publier le rapport qualité (Gate 10).")
    backfill_cmd.add_argument("action", choices=("preflight", "run", "report", "near-duplicates"))
    backfill_cmd.add_argument("--attestation", type=Path, default=None, help="Manifeste JSON optionnel d’attestation de passage des Gates 1, 5, 7 et 8.")
    backfill_cmd.add_argument("--source-name", default=None, help="Filtrer l’enregistrement EXTRACT par source_name lors de backfill run.")
    backfill_cmd.add_argument("--max-jobs", type=int, default=None, help="Nombre maximal de jobs à traiter lors de backfill run.")
    backfill_cmd.add_argument("--stages", default=None, help="Étapes séparées par virgule à exécuter lors de backfill run (ex. VALIDATE,EMBED,MATCH).")
    backfill_cmd.add_argument("--worker-id", default="backfill-worker-1", help="Identifiant du worker pour backfill run.")
    backfill_cmd.add_argument("--llm-timeout", type=float, default=180.0, help="Délai réseau par appel Ollama lors de backfill run (au plus 300 secondes).")
    backfill_cmd.add_argument("--similarity-threshold", type=float, default=0.88, help="Seuil cosinus de détection des quasi-doublons résiduels (défaut : 0.88).")
    backfill_cmd.add_argument("--output", type=Path, default=None, help="Chemin optionnel d’enregistrement du rapport JSON.")
    backfill_cmd.add_argument("--json", action="store_true", help="Afficher le rapport en JSON.")
    backfill_cmd.add_argument("--timeout", type=float, default=5.0, help="Délai de connexion par service, au plus 30 secondes.")
    ops_cmd = commands.add_parser("ops", help="Sauvegarder ou restaurer PostgreSQL et contrôler la sécurité/portabilité du socle (Gate 11).")
    ops_cmd.add_argument("action", choices=("backup", "restore", "security-check"))
    ops_cmd.add_argument("--file", type=Path, default=None, help="Fichier JSON de sauvegarde (obligatoire pour backup et restore).")
    ops_cmd.add_argument("--json", action="store_true", help="Afficher le résultat en JSON.")
    ops_cmd.add_argument("--timeout", type=float, default=10.0, help="Délai de connexion PostgreSQL, au plus 30 secondes.")
    admin_cmd = commands.add_parser("admin-serve", help="Démarrer le serveur privé local de fact-checking (127.0.0.1:8081).")
    admin_cmd.add_argument("--host", default="0.0.0.0", help="Adresse d'écoute interne au conteneur (défaut : 0.0.0.0).")
    admin_cmd.add_argument("--port", type=int, default=8081, help="Port d'écoute (défaut : 8081).")
    admin_cmd.add_argument("--static-dir", type=Path, default=Path("/app/admin_dist"), help="Répertoire du frontend admin compilé.")
    admin_cmd.add_argument("--export-dir", type=Path, default=Path("/app/data/output/web"), help="Répertoire de publication de web_snapshot.json.")
    admin_cmd.add_argument("--timeout", type=float, default=5.0, help="Délai de connexion PostgreSQL, au plus 30 secondes.")
    sync_cmd = commands.add_parser("sync-telegram", help="Synchroniser incrémentalement une chaîne publique Telegram (MTProto lecture seule).")
    sync_cmd.add_argument("--login", action="store_true", help="Authentifier interactivement la session Telethon locale (1re fois).")
    sync_cmd.add_argument("--limit", type=int, default=200, help="Nombre maximal de nouveaux messages par passe (1..1000, défaut : 200).")
    sync_cmd.add_argument("--dry-run", action="store_true", help="Récupérer et compter sans écrire en base.")
    sync_cmd.add_argument("--json", action="store_true", help="Afficher le résultat en JSON.")
    sync_cmd.add_argument("--timeout", type=float, default=10.0, help="Délai de connexion PostgreSQL, au plus 30 secondes.")
    args = parser.parse_args(argv)
    max_timeout = 300 if args.command in {"models-smoke", "extract-smoke", "embed-smoke"} else 30
    if not math.isfinite(args.timeout) or not 0 < args.timeout <= max_timeout:
        parser.error(f"--timeout doit être supérieur à 0 et inférieur ou égal à {max_timeout}.")
    if args.command == "ops" and args.action in {"backup", "restore"} and args.file is None:
        parser.error(f"ops {args.action} exige --file.")
    if args.command == "ops" and args.action == "security-check" and args.file is not None:
        parser.error("--file est réservé à ops backup et ops restore.")
    if args.command == "match":
        if args.action == "evaluate" and (args.benchmark is None or args.predictions is None):
            parser.error("match evaluate exige --benchmark et --predictions.")
        if args.action == "next" and (args.benchmark is not None or args.predictions is not None):
            parser.error("Les fichiers d’évaluation sont réservés à match evaluate.")
    if args.command == "review":
        if args.action == "correct" and (args.plan is None or args.id is not None):
            parser.error("review correct exige --plan et ne prend pas d’identifiant positionnel.")
        if args.action == "correct" and any(value is not None for value in (
                args.decision,args.expected_version,args.event_id,args.expected_event_revision)):
            parser.error("Les cibles et versions de review correct doivent être dans le plan.")
        if args.action != "correct" and (args.plan is not None or args.apply):
            parser.error("--plan et --apply sont réservés à review correct.")
    if args.command == "ingest":
        if not args.source_name or not args.source_name.strip():
            parser.error("--source-name ne peut pas être vide.")
        if args.batch_size is not None and args.batch_size <= 0:
            parser.error("--batch-size doit être un entier strictement positif.")
    if args.command == "backfill":
        if args.action != "run" and (args.source_name is not None or args.max_jobs is not None or args.stages is not None):
            parser.error("--source-name, --max-jobs et --stages sont réservés à backfill run.")
        if args.max_jobs is not None and args.max_jobs <= 0:
            parser.error("--max-jobs doit être un entier strictement positif.")
        if not math.isfinite(args.llm_timeout) or not 0 < args.llm_timeout <= 300:
            parser.error("--llm-timeout doit être supérieur à 0 et inférieur ou égal à 300.")
    try:
        settings = Settings.from_env()
        needs_database = (
            args.command in {"migrate", "ingest", "jobs", "review", "export", "backfill", "admin-serve"}
            or (args.command == "sync-telegram" and not args.login)
            or (args.command == "match" and args.action == "next")
            or (args.command == "ops" and args.action in {"backup", "restore"})
        )
        if needs_database and settings.database_url is None:
            raise ConfigurationError(f"DATABASE_URL : nécessaire pour {args.command}.")
    except ConfigurationError as error:
        print(f"Configuration invalide : {error}", file=sys.stderr)
        return 2
    if args.command == "admin-serve":
        from telegram_data.admin_server import run_admin_server
        run_admin_server(
            settings,
            host=args.host,
            port=args.port,
            static_dir=args.static_dir,
            export_dir=args.export_dir,
        )
        return 0
    if args.command == "ops":
        from telegram_data.operations import BackupRepository, OperationsError, run_security_and_portability_audit
        try:
            if args.action == "security-check":
                report = run_security_and_portability_audit(settings)
                exit_code = 0 if report["status"] == "OK" else 1
            elif args.action == "backup":
                report = BackupRepository(settings, timeout=args.timeout).create_backup(args.file)
                exit_code = 0
            else:
                report = BackupRepository(settings, timeout=args.timeout).restore_backup(args.file)
                exit_code = 0
        except (OperationsError, OSError, ValueError) as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Opération Gate 11 échouée : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(f"Gate 11 ({args.action}) : {report['status']}.")
        return exit_code
    if args.command == "backfill":
        from telegram_data.backfill import (
            BackfillAuditRepository,
            BackfillError,
            check_backfill_prerequisites,
            run_backfill_pipeline,
        )
        from telegram_data.jobs import JobError
        try:
            if args.action == "preflight":
                report = check_backfill_prerequisites(
                    settings,
                    gate_attestation_path=args.attestation,
                    timeout=args.timeout,
                )
                exit_code = 0 if report["full_backfill_authorized"] else 1
            elif args.action == "run":
                parsed_stages = (
                    tuple(s.strip() for s in args.stages.split(",") if s.strip())
                    if args.stages is not None
                    else None
                )
                report = run_backfill_pipeline(
                    settings,
                    gate_attestation_path=args.attestation,
                    source_name=args.source_name,
                    max_jobs=args.max_jobs,
                    stages=parsed_stages,
                    worker_id=args.worker_id,
                    timeout=args.timeout,
                    llm_timeout=args.llm_timeout,
                )
                exit_code = 0 if report["status"] in {"COMPLETED", "PARTIAL_MAX_JOBS_REACHED"} else 1
            elif args.action == "near-duplicates":
                pairs = [
                    p.to_dict()
                    for p in BackfillAuditRepository(settings, timeout=args.timeout).detect_residual_near_duplicates(
                        similarity_threshold=args.similarity_threshold
                    )
                ]
                report = {
                    "status": "OK",
                    "similarity_threshold": args.similarity_threshold,
                    "count": len(pairs),
                    "pairs": pairs,
                }
                exit_code = 0
            else:
                report = BackfillAuditRepository(settings, timeout=args.timeout).build_quality_report(
                    similarity_threshold=args.similarity_threshold,
                    gate_attestation_path=args.attestation,
                )
                exit_code = 0 if report["status"] == "OK" else 1
            if args.output is not None:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(
                    json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                    encoding="utf-8",
                )
        except (BackfillError, JobError, OSError, ValueError) as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Contrôle Gate 10 échoué : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(f"Gate 10 ({args.action}) : {report['status']}.")
        return exit_code
    if args.command == "export":
        from telegram_data.analytics import AnalyticsError, AnalyticsRepository
        try:
            repo = AnalyticsRepository(settings, timeout=args.timeout)
            if args.action == "all":
                report = repo.export_all(args.output_dir)
            else:
                report = repo.reconcile_exports(args.output_dir)
        except (AnalyticsError, OSError, ValueError) as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Export analytique échoué : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            rec = report.get("reconciliation", report)
            print(
                f"Analytique ({args.action}) : {report['status']} ; "
                f"événements actifs={rec['active_events_count']}, "
                f"delta={rec['reconciliation_delta']}."
            )
        return 0
    if args.command == "match" and args.action == "evaluate":
        from telegram_data.matching_evaluation import MatchingEvaluationError, evaluate_matching_predictions, read_json
        try:
            report = evaluate_matching_predictions(read_json(args.benchmark),read_json(args.predictions))
        except MatchingEvaluationError as error:
            print(json.dumps({"status":"FAILED","error":str(error)},ensure_ascii=False))
            return 1
        print(json.dumps(report,ensure_ascii=False,sort_keys=True,indent=None if args.json else 2))
        return 0
    if args.command in {"match","review"}:
        from telegram_data.jobs import JobError, JobQueue, ProcessingRunSpec
        from telegram_data.matching import MatchingError, process_next_match_job
        from telegram_data.review import ReviewConflict, ReviewError, ReviewRepository
        try:
            if args.command == "match":
                report = process_next_match_job(settings,JobQueue(settings,timeout=args.timeout),
                    ProcessingRunSpec.from_settings(settings),worker_id=args.worker_id) or {"status":"IDLE"}
            else:
                repository = ReviewRepository(settings,timeout=args.timeout)
                if args.action not in {"list","correct"} and (args.id is None or args.id <= 0):
                    raise ReviewError("Identifiant positif obligatoire.")
                if args.action == "list":
                    report = {"cases":repository.list_cases(limit=args.limit)}
                elif args.action == "show":
                    report = repository.show_case(args.id)
                elif args.action == "event":
                    report = repository.show_event(args.id)
                elif args.action == "correct":
                    from telegram_data.corrections import CorrectionRepository, read_correction_plan
                    report = CorrectionRepository(settings,timeout=args.timeout).correct(read_correction_plan(args.plan),
                        operator_id=args.operator or settings.operator_id,reason=args.reason,apply=args.apply)
                else:
                    report = repository.decide(args.id,action=args.decision,operator_id=args.operator or settings.operator_id,
                        reason=args.reason,expected_version=args.expected_version,event_id=args.event_id,
                        expected_event_revision=args.expected_event_revision)
        except (ReviewError,MatchingError,JobError) as error:
            print(json.dumps({"status":"CONFLICT" if isinstance(error,ReviewConflict) else "FAILED", "error":str(error)},ensure_ascii=False))
            return 3 if isinstance(error,ReviewConflict) else 1
        print(json.dumps(report,ensure_ascii=False,sort_keys=True,default=str,indent=None if args.json else 2))
        return 0 if report.get("status") != "FAILED" else 1
    if args.command == "embed-smoke":
        from telegram_data.embeddings import EmbeddingError, run_embedding_search_smoke
        try:
            report = run_embedding_search_smoke(settings, timeout=args.timeout)
        except EmbeddingError as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error), "error_code": error.error_code}, ensure_ascii=False))
            else:
                print(f"Contrôle des signatures et embeddings échoué : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(
                f"Signatures ({report['signature_version']}) et embeddings ({report['dimensions']} dim) : "
                f"OK (cosinus mise à jour={report['same_event_update_cosine']}, distinct={report['distinct_event_cosine']})."
            )
        return 0
    if args.command == "extract-smoke":
        from telegram_data.extraction import ExtractionError, run_extraction_contract_smoke
        try:
            report = run_extraction_contract_smoke(settings, timeout=args.timeout)
        except ExtractionError as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error), "error_code": error.error_code}, ensure_ascii=False))
            else:
                print(f"Contrôle du contrat d’extraction échoué : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(f"Contrat d’extraction ({report['schema_version']}) : OK sur 0, 1 et 2 faits synthétiques.")
        return 0
    if args.command == "jobs":
        from telegram_data.jobs import JobError, JobQueue
        try:
            report = JobQueue(settings, timeout=args.timeout).queue_status()
        except JobError as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Consultation des jobs échouée : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(
                f"File durable : {report['processing_runs']} exécution(s), "
                f"baux expirés={report['stale_lease_count']}, erreurs={report['pipeline_error_count']}."
            )
        return 0
    if args.command == "ingest":
        from telegram_data.ingestion import HistoricalAdapter, IngestionError
        try:
            adapter = HistoricalAdapter(
                settings,
                source_name=args.source_name,
                batch_size=args.batch_size,
                timeout=args.timeout,
            )
            report = adapter.ingest_file(args.file)
        except IngestionError as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Ingestion RAW échouée : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(
                f"Ingestion RAW : {report['status']} ; "
                f"total={report['total_records']}, nouvelles versions={report['inserted_versions']}, "
                f"réutilisées={report['reused_versions']}, anomalies={report['anomaly_count']}."
            )
        return 0 if report["status"] == "COMPLETED" else 1
    if args.command == "worker-check":
        from telegram_data.worker import worker_check
        report = worker_check(settings, args.timeout)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(f"Prérequis du worker : {report['status']}.")
            print("Contrôle préalable uniquement ; aucun traitement de message activé.")
        return 0 if report["status"] == "READY" else 1
    if args.command == "migrate":
        from telegram_data.migrations import MigrationError, run_migrations
        try:
            report = run_migrations(settings, apply=args.action == "apply", timeout=args.timeout)
        except MigrationError as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Migrations échouées : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        else:
            print(f"Migrations : {report['status']} ; {len(report['applied'])} appliquée(s), {len(report['pending'])} en attente.")
            for migration in report["migrations"]:
                print(f"{migration['name']} : {migration['state']}")
        return 0
    if args.command == "sync-telegram":
        from telegram_data.telegram_sync import (
            TelegramSyncConfig,
            TelegramSyncError,
            TelegramSyncService,
            login_telegram_session,
        )
        try:
            sync_config = TelegramSyncConfig.from_env(settings=settings)
            if args.login:
                report = login_telegram_session(sync_config)
            else:
                report = TelegramSyncService(settings, sync_config, timeout=args.timeout).sync(
                    limit=args.limit,
                    dry_run=args.dry_run,
                )
        except (ConfigurationError, TelegramSyncError) as error:
            if args.json:
                print(json.dumps({"status": "FAILED", "error": str(error)}, ensure_ascii=False))
            else:
                print(f"Synchronisation Telegram échouée : {error}", file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(report, ensure_ascii=False, sort_keys=True))
        elif args.login:
            print(f"Session Telegram autorisée pour @{report['channel']} (id={report['channel_id']}) -> {report['session_path']}")
        else:
            print(
                f"Sync Telegram : {report['status']} | canal={report['channel_id']} | "
                f"curseur {report['previous_max_id']} -> {report['latest_id']} | "
                f"récupérés={report['fetched']}, insérés={report['inserted']}, en_file={report['enqueued_extract']}."
            )
        return 0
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
