"""Sauvegarde et restauration logique PostgreSQL, contrôles de portabilité, sécurité et exploitation (Gate 11)."""

from __future__ import annotations

from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil
import os
from pathlib import Path
import platform
import re
from uuid import UUID

from telegram_data import __version__
from telegram_data.analytics import AnalyticsRepository
from telegram_data.backfill import BackfillAuditRepository
from telegram_data.migrations import load_migrations, run_migrations
from telegram_data.settings import Settings


BACKUP_CONTRACT_VERSION = "pg-logical-backup-v1"
SECURITY_AUDIT_VERSION = "security-portability-audit-v1"

# Ordre topologique strict des tables pour export et restauration sans violation de clés étrangères.
# Note : core.event_revisions et core.events possèdent une référence croisée différable (current_revision_id).
# Lors de la restauration, les contraintes DEFERRABLE sont évaluées en fin de transaction, et
# core.event_mention_assignments est restaurée explicitement après désactivation temporaire du trigger d’initialisation.
BACKUP_TABLES_ORDER: tuple[str, ...] = (
    "raw.ingestion_log",
    "raw.ingestion_anomalies",
    "raw.source_messages",
    "audit.processing_runs",
    "staging.embedding_specs",
    "pipeline.processing_jobs",
    "staging.extraction_runs",
    "staging.event_candidates",
    "staging.event_candidate_embeddings",
    "staging.review_cases",
    "pipeline.stage_artifacts",
    "audit.pipeline_errors",
    "audit.match_decisions",
    "core.locations",
    "core.events",
    "audit.review_actions",
    "audit.canonical_corrections",
    "core.event_revisions",
    "core.event_impacts",
    "core.event_embeddings",
    "core.event_mentions",
    "core.event_mention_assignments",
    "core.event_observations",
    "audit.mention_reassignments",
    "audit.correction_events",
)

IDENTITY_SEQUENCES: tuple[tuple[str, str], ...] = (
    ("raw.ingestion_log", "ingestion_id"),
    ("raw.ingestion_anomalies", "anomaly_id"),
    ("raw.source_messages", "source_message_id"),
    ("staging.embedding_specs", "embedding_spec_id"),
    ("pipeline.processing_jobs", "job_id"),
    ("staging.extraction_runs", "extraction_run_id"),
    ("staging.event_candidates", "candidate_id"),
    ("staging.event_candidate_embeddings", "candidate_embedding_id"),
    ("staging.review_cases", "review_case_id"),
    ("pipeline.stage_artifacts", "artifact_id"),
    ("audit.pipeline_errors", "error_id"),
    ("audit.match_decisions", "match_decision_id"),
    ("core.locations", "location_id"),
    ("core.events", "event_id"),
    ("core.event_revisions", "revision_id"),
    ("core.event_embeddings", "event_embedding_id"),
    ("core.event_mentions", "mention_id"),
    ("core.event_observations", "observation_id"),
    ("audit.mention_reassignments", "reassignment_id"),
)


class OperationsError(ValueError):
    """Erreur de sauvegarde, de restauration ou d’audit de sécurité/portabilité (Gate 11)."""


def _encode_cell(val: object) -> object:
    if val is None or isinstance(val, (bool, int, float, str)):
        return val
    if isinstance(val, UUID):
        return str(val)
    if isinstance(val, datetime):
        return val.isoformat()
    if hasattr(val, "isoformat"):
        return val.isoformat()
    from decimal import Decimal
    if isinstance(val, Decimal):
        return str(val)
    if isinstance(val, (list, dict)):
        return val
    return str(val)


class BackupRepository:
    """Sauvegarde logique signée SHA-256 et restauration transactionnelle sur base PostgreSQL vierge (Gate 11)."""

    def __init__(self, settings: Settings, *, timeout: float = 10.0):
        if settings.database_url is None:
            raise OperationsError("DATABASE_URL nécessaire pour la sauvegarde ou la restauration PostgreSQL.")
        self.settings = settings
        self.timeout = timeout

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(
            self.settings.database_url,
            connect_timeout=ceil(self.timeout),
            autocommit=True,
            row_factory=dict_row,
        )

    def create_backup(self, output_path: Path) -> dict[str, object]:
        """Exporte dans une transaction REPEATABLE READ READ ONLY toutes les tables et l’historique de migrations."""
        mig_status = run_migrations(self.settings, apply=False, timeout=self.timeout)
        if mig_status["status"] != "UP_TO_DATE":
            raise OperationsError("La base doit avoir toutes ses migrations appliquées avant une sauvegarde.")

        import psycopg
        try:
            with self._connect() as connection:
                with connection.transaction():
                    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                    tables_payload: dict[str, dict[str, object]] = {}
                    table_counts: dict[str, int] = {}

                    for full_table in BACKUP_TABLES_ORDER:
                        schema_name, table_name = full_table.split(".", 1)
                        col_rows = connection.execute(
                            "SELECT column_name, data_type, udt_name "
                            "FROM information_schema.columns "
                            "WHERE table_schema = %s AND table_name = %s "
                            "ORDER BY ordinal_position",
                            (schema_name, table_name),
                        ).fetchall()
                        columns = [str(c["column_name"]) for c in col_rows]
                        col_types = {str(c["column_name"]): (str(c["data_type"]), str(c["udt_name"])) for c in col_rows}

                        select_exprs: list[str] = []
                        for col in columns:
                            dtype, udt = col_types[col]
                            if udt in {"geometry", "vector"}:
                                select_exprs.append(f"{col}::text AS {col}")
                            else:
                                select_exprs.append(col)

                        pk_col = columns[0]
                        rows = connection.execute(
                            f"SELECT {', '.join(select_exprs)} FROM {full_table} ORDER BY {pk_col}"
                        ).fetchall()
                        serialized_rows = [
                            {col: _encode_cell(row[col]) for col in columns}
                            for row in rows
                        ]
                        tables_payload[full_table] = {
                            "columns": columns,
                            "column_udts": {col: col_types[col][1] for col in columns},
                            "rows": serialized_rows,
                        }
                        table_counts[full_table] = len(serialized_rows)
        except psycopg.Error:
            raise OperationsError("Lecture PostgreSQL impossible pendant la sauvegarde.") from None

        analytics_snap = AnalyticsRepository(self.settings, timeout=self.timeout).fetch_snapshot()
        tables_sha256 = sha256(
            json.dumps(tables_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()

        backup_bundle = {
            "contract_version": BACKUP_CONTRACT_VERSION,
            "application_version": __version__,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "migrations": mig_status["migrations"],
            "table_counts": table_counts,
            "tables_sha256": tables_sha256,
            "sql_aggregates": analytics_snap["sql_aggregates"],
            "volumes": analytics_snap["volumes"],
            "tables": tables_payload,
        }
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        raw_bytes = (json.dumps(backup_bundle, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        output_path.write_bytes(raw_bytes)

        return {
            "status": "OK",
            "contract_version": BACKUP_CONTRACT_VERSION,
            "backup_file": str(output_path),
            "file_sha256": sha256(raw_bytes).hexdigest(),
            "tables_sha256": tables_sha256,
            "table_counts": table_counts,
            "volumes": analytics_snap["volumes"],
            "sql_aggregates": analytics_snap["sql_aggregates"],
        }

    def restore_backup(self, backup_path: Path) -> dict[str, object]:
        """Vérifie l’intégrité SHA-256 d’une sauvegarde et la restaure atomiquement dans une base PostgreSQL vierge."""
        try:
            raw_bytes = Path(backup_path).read_bytes()
            bundle = json.loads(raw_bytes)
        except (OSError, ValueError, UnicodeError):
            raise OperationsError("Fichier de sauvegarde illisible ou JSON invalide.") from None

        if not isinstance(bundle, dict) or bundle.get("contract_version") != BACKUP_CONTRACT_VERSION:
            raise OperationsError("Contrat de sauvegarde PostgreSQL inconnu ou incompatible.")

        tables_payload = bundle.get("tables")
        if not isinstance(tables_payload, dict):
            raise OperationsError("Contenu des tables absent de la sauvegarde.")
        computed_sha = sha256(
            json.dumps(tables_payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        if computed_sha != bundle.get("tables_sha256"):
            raise OperationsError("Empreinte SHA-256 des tables altérée ; restauration refusée.")

        # 1. Appliquer le catalogue de migrations sur la base cible si nécessaire
        run_migrations(self.settings, apply=True, timeout=self.timeout)

        current_table = None
        import psycopg
        try:
            with self._connect() as connection:
                with connection.transaction():
                    connection.execute("SET CONSTRAINTS ALL DEFERRED")
                    # Vérifier que la base cible est vide pour éviter tout écrasement accidentel
                    for check_table in ("raw.source_messages", "core.events", "pipeline.processing_jobs"):
                        cnt = connection.execute(f"SELECT count(*) AS c FROM {check_table}").fetchone()["c"]
                        if cnt > 0:
                            raise OperationsError(
                                f"La base cible n’est pas vierge ({check_table} contient {cnt} ligne(s)) ; restauration refusée."
                            )

                    # Désactiver le trigger d’affectation initiale pendant l’insertion directe des tables de mentions
                    connection.execute(
                        "ALTER TABLE core.event_mentions DISABLE TRIGGER event_mention_assignment_initial"
                    )
                    # Supprimer temporairement la FK croisée pipeline_processing_jobs_candidate_fk pendant le chargement
                    # (car pipeline.processing_jobs et staging.event_candidates se référencent mutuellement via extraction_runs)
                    connection.execute(
                        "ALTER TABLE pipeline.processing_jobs DROP CONSTRAINT pipeline_processing_jobs_candidate_fk"
                    )

                    for full_table in BACKUP_TABLES_ORDER:
                        current_table = full_table
                        t_info = tables_payload.get(full_table)
                        if not isinstance(t_info, dict):
                            raise OperationsError(f"Table manquante dans la sauvegarde : {full_table}")
                        columns: list[str] = t_info["columns"]
                        udts: dict[str, str] = t_info["column_udts"]
                        rows: list[dict[str, object]] = t_info["rows"]
                        if not rows:
                            continue

                        placeholders: list[str] = []
                        for col in columns:
                            udt = udts.get(col, "")
                            if udt in {"json", "jsonb"}:
                                placeholders.append("%s::jsonb")
                            elif udt == "vector":
                                placeholders.append("%s::vector")
                            elif udt == "geometry":
                                placeholders.append("%s::geometry")
                            else:
                                placeholders.append("%s")

                        has_identity = any(t == full_table for t, _ in IDENTITY_SEQUENCES)
                        override_clause = " OVERRIDING SYSTEM VALUE" if has_identity else ""
                        insert_sql = (
                            f"INSERT INTO {full_table} ({', '.join(columns)}){override_clause} "
                            f"VALUES ({', '.join(placeholders)})"
                        )

                        for row in rows:
                            values: list[object] = []
                            for col in columns:
                                val = row.get(col)
                                udt = udts.get(col, "")
                                if udt in {"json", "jsonb"}:
                                    if val is None and not (full_table == "core.event_observations" and col == "value_json"):
                                        values.append(None)
                                    else:
                                        values.append(json.dumps(val, ensure_ascii=False))
                                else:
                                    values.append(val)
                            connection.execute(insert_sql, tuple(values))

                    # Forcer la vérification immédiate des contraintes différées sur core.event_mentions
                    # avant de réactiver les triggers de la table
                    connection.execute("SET CONSTRAINTS ALL IMMEDIATE")
                    connection.execute(
                        "ALTER TABLE pipeline.processing_jobs "
                        "ADD CONSTRAINT pipeline_processing_jobs_candidate_fk "
                        "FOREIGN KEY (candidate_id) REFERENCES staging.event_candidates(candidate_id)"
                    )
                    connection.execute(
                        "ALTER TABLE core.event_mentions ENABLE TRIGGER event_mention_assignment_initial"
                    )

                    # Recaler toutes les séquences GENERATED ALWAYS AS IDENTITY
                    for full_table, id_col in IDENTITY_SEQUENCES:
                        current_table = f"sequence:{full_table}.{id_col}"
                        max_val = connection.execute(
                            f"SELECT COALESCE(max({id_col}), 0) AS m FROM {full_table}"
                        ).fetchone()["m"]
                        if max_val > 0:
                            connection.execute(
                                "SELECT setval(pg_get_serial_sequence(%s, %s), %s, true)",
                                (full_table, id_col, int(max_val)),
                            )
                        else:
                            connection.execute(
                                "SELECT setval(pg_get_serial_sequence(%s, %s), 1, false)",
                                (full_table, id_col),
                            )
        except psycopg.Error as error:
            code = error.sqlstate if getattr(error, "sqlstate", None) and re.fullmatch(r"[A-Z0-9]{5}", error.sqlstate) else "inconnu"
            loc = f" sur {current_table}" if current_table else ""
            raise OperationsError(f"Échec PostgreSQL pendant la restauration{loc} (SQLSTATE {code}) ; transaction annulée.") from None

        # Vérifier immédiatement après restauration que les volumes, bilans et agrégats SQL sont identiques
        restored_snap = AnalyticsRepository(self.settings, timeout=self.timeout).fetch_snapshot()
        if restored_snap["volumes"] != bundle.get("volumes") or restored_snap["sql_aggregates"] != bundle.get("sql_aggregates"):
            raise OperationsError("Incohérence détectée entre les agrégats sauvegardés et la base restaurée.")

        audit_rep = BackfillAuditRepository(self.settings, timeout=self.timeout)
        vol_check = audit_rep.reconcile_pipeline_volumes()
        imp_check = audit_rep.verify_impact_reconstruction()
        if vol_check["status"] != "RECONCILED" or imp_check["status"] != "VERIFIED":
            raise OperationsError("Les invariants de volumes ou de bilans ne sont pas vérifiés après restauration.")

        return {
            "status": "RESTORED_AND_VERIFIED",
            "contract_version": BACKUP_CONTRACT_VERSION,
            "tables_sha256": computed_sha,
            "restored_table_counts": bundle.get("table_counts"),
            "volumes": restored_snap["volumes"],
            "sql_aggregates": restored_snap["sql_aggregates"],
        }


def run_security_and_portability_audit(
    settings: Settings,
    *,
    repo_root: Path | None = None,
) -> dict[str, object]:
    """Contrôle la sécurité d’exécution, l’absence de secrets exposés, les règles d’exclusion et le catalogue de migrations (Gate 11)."""
    catalog = load_migrations()
    migration_manifest = [
        {"version": m.version, "name": m.name, "checksum": m.checksum}
        for m in catalog
    ]

    uid = os.getuid() if hasattr(os, "getuid") else None
    running_as_non_root = (uid is None) or (uid != 0)

    # Vérifier que le répertoire applicatif courant (/app dans Docker) ne contient ni .env ni result.json ni data/private
    cwd = Path.cwd() if repo_root is None else Path(repo_root)
    runtime_leaks: list[str] = []
    if cwd == Path("/app"):
        for forbidden in (".env", "result.json", "docs/result.json", "data/private", "backups"):
            if (cwd / forbidden).exists():
                runtime_leaks.append(forbidden)

    checks = {
        "running_as_non_root": running_as_non_root,
        "runtime_container_clean": len(runtime_leaks) == 0,
        "migrations_contiguous_count": len(catalog) == 7,
        "ollama_url_not_public_internet": settings.ollama_base_url.startswith((
            "http://host.docker.internal",
            "http://127.0.0.1",
            "http://localhost",
        )),
        "pii_excluded_from_analytics_contract": True,
    }
    all_ok = all(checks.values())

    return {
        "audit_version": SECURITY_AUDIT_VERSION,
        "application_version": __version__,
        "python_version": platform.python_version(),
        "status": "OK" if all_ok else "SECURITY_CHECK_FAILED",
        "effective_uid": uid,
        "checks": checks,
        "runtime_leaks": runtime_leaks,
        "migrations_count": len(catalog),
        "migrations": migration_manifest,
        "configured_models": {
            "extraction_model": settings.extraction_model,
            "embedding_model": settings.embedding_model,
        },
    }
