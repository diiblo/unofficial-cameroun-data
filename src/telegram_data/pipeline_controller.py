"""Contrôleur de pipeline IA (Play/Pause/Continue/Stop/Renew) et journal structuré.

Exécute les étapes EXTRACT -> VALIDATE -> EMBED -> MATCH -> EXPORT message par
message dans un thread dédié pour offrir une barre de progression en direct et
des logs structurés sans jamais exposer `clean_text` ni de PII.
"""

from __future__ import annotations

from collections import deque
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import statistics
import threading
import time
from typing import Any
from urllib.error import URLError
from urllib.request import urlopen
import uuid

import psycopg

from telegram_data.analytics import AnalyticsRepository
from telegram_data.backfill import check_backfill_prerequisites
from telegram_data.embeddings import EmbeddingRepository, OllamaEmbeddingProvider, process_next_embed_job
from telegram_data.extraction import OllamaExtractionProvider, process_next_extract_job
from telegram_data.jobs import JobError, JobQueue, ProcessingRunSpec
from telegram_data.matching import process_next_match_job
from telegram_data.review import ReviewRepository
from telegram_data.settings import Settings
from telegram_data.validation import process_next_validate_job

ALLOWED_BATCH_SIZES = {0, 25, 50, 100, 250}
MAX_LOG_ENTRIES = 500
NON_RETRYABLE_EXTRACT_ERRORS = (
    "FABRICATED_EVIDENCE_QUOTE",
    "UNSUPPORTED_CRITICAL_FIELDS",
    "INCOMPATIBLE_EVENT_SUBTYPE",
    "SOURCE_MESSAGE_NOT_FOUND",
)
EXPORT_BATCH_INTERVAL = 5
HEALTH_CACHE_TTL_SECONDS = 5.0


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _median_or_none(values: list[float]) -> float | None:
    if not values:
        return None
    return round(float(statistics.median(values)), 2)


def _read_system_telemetry() -> tuple[float | None, float | None, float | None]:
    """Lit CPU (charge 1 min normalisée) et RAM depuis /proc sans dépendance externe."""
    cpu_pct: float | None = None
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    try:
        load1 = os.getloadavg()[0]
        cpus = os.cpu_count() or 1
        cpu_pct = round(min(100.0, (load1 / cpus) * 100.0), 1)
    except OSError:
        pass
    try:
        info: dict[str, int] = {}
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            parts = line.split()
            if len(parts) >= 2:
                info[parts[0].rstrip(":")] = int(parts[1])
        total_kb = info.get("MemTotal")
        avail_kb = info.get("MemAvailable", info.get("MemFree"))
        if total_kb and avail_kb is not None:
            ram_total_gb = round(total_kb / (1024 * 1024), 1)
            ram_used_gb = round((total_kb - avail_kb) / (1024 * 1024), 1)
    except OSError:
        pass
    return cpu_pct, ram_used_gb, ram_total_gb


def _probe_http(url: str, timeout: float = 1.5) -> bool:
    try:
        with urlopen(url, timeout=timeout) as resp:
            return 200 <= int(resp.status) < 400
    except (OSError, URLError, ValueError):
        return False


def _is_auto_publishable_match(decision: str | None, proposal_json: Any) -> bool:
    if decision == "NEW_EVENT":
        return True
    if decision != "REVIEW_REQUIRED":
        return False
    neighbors = proposal_json.get("neighbors") if isinstance(proposal_json, dict) else None
    if isinstance(neighbors, list):
        for n in neighbors:
            if not isinstance(n, dict):
                continue
            sim = n.get("cosine_similarity")
            if sim is None and n.get("cosine_distance") is not None:
                sim = 1.0 - float(n["cosine_distance"])
            if sim is not None and float(sim) >= 0.88:
                return False
    return True


class PipelineController:
    """Pilote un lot borné ou continu avec pause/reprise propre et journal structuré."""

    def __init__(
        self,
        settings: Settings,
        *,
        export_dir: Path | None = None,
        attestation_path: Path | None = None,
        log_file: Path | None = None,
        web_health_url: str | None = None,
    ) -> None:
        self.settings = settings
        self.export_dir = export_dir or Path("/app/data/output/web")
        default_att = Path(os.environ.get("TELEGRAM_DATA_ATTESTATION_PATH", "/run/attestation.json"))
        self.attestation_path = attestation_path or default_att
        default_log = Path(os.environ.get("TELEGRAM_DATA_PIPELINE_LOG", "/app/data/private/logs/pipeline.jsonl"))
        self.log_file = log_file or default_log
        self.web_health_url = web_health_url or os.environ.get("TELEGRAM_DATA_WEB_HEALTH_URL", "http://127.0.0.1:8080/healthz")

        self._lock = threading.RLock()
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stop_event: threading.Event | None = None
        self._worker: threading.Thread | None = None

        self._health_cache_at: float | None = None
        self._health_cache_value: tuple[dict[str, Any], bool, float | None, bool, bool] | None = None

        self.state: str = "IDLE"
        self.run_id: str | None = None
        self.batch_size: int = 50
        self.auto_publish: bool = True
        self.current_stage: str = "IDLE"
        self.active_message_id: int | None = None
        self.started_at: datetime | None = None
        self._started_mono: float | None = None
        self._elapsed_frozen: float = 0.0
        self.last_error: str | None = None

        self._processed = 0
        self._published = 0
        self._ignored = 0
        self._failed = 0

        self._extract_done = 0
        self._validate_done = 0
        self._embed_done = 0
        self._match_done = 0
        self._export_delta: int | None = None
        self._extract_times: list[float] = []
        self._validate_times: list[float] = []
        self._embed_times: list[float] = []
        self._match_times: list[float] = []

        self._log_seq = 0
        self._logs: deque[dict[str, Any]] = deque(maxlen=MAX_LOG_ENTRIES)
        self._log("INFO", "SYSTEM", "controller_ready mode=idle batch_size=50 auto_publish=true")

    def _connect(self) -> psycopg.Connection:
        if not self.settings.database_url:
            raise RuntimeError("DATABASE_URL est requis.")
        return psycopg.connect(self.settings.database_url, connect_timeout=5)

    def _log(
        self,
        level: str,
        stage: str,
        text: str,
        *,
        message_id: int | None = None,
        job_id: int | None = None,
        retryable: bool = False,
    ) -> dict[str, Any]:
        now = _now_utc()
        with self._lock:
            self._log_seq += 1
            entry = {
                "id": self._log_seq,
                "ts": now.strftime("%H:%M:%S.") + f"{now.microsecond // 1000:03d}",
                "iso": now.isoformat(),
                "level": level,
                "stage": stage,
                "message_id": message_id,
                "job_id": job_id,
                "text": text,
                "retryable": retryable,
            }
            self._logs.append(entry)
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                with self.log_file.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                pass
        return entry

    def get_logs(
        self,
        *,
        level: str = "ALL",
        stage: str = "ALL",
        query: str = "",
        limit: int = 200,
    ) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), MAX_LOG_ENTRIES))
        lvl = level.strip().upper() or "ALL"
        stg = stage.strip().upper() or "ALL"
        q = query.strip().lower()
        with self._lock:
            all_entries = list(self._logs)
        counts = {
            "all": len(all_entries),
            "info": sum(1 for e in all_entries if e["level"] == "INFO"),
            "ok": sum(1 for e in all_entries if e["level"] == "OK"),
            "warn": sum(1 for e in all_entries if e["level"] == "WARN"),
            "error": sum(1 for e in all_entries if e["level"] == "ERROR"),
        }
        filtered = [
            e for e in all_entries
            if (lvl == "ALL" or e["level"] == lvl)
            and (stg == "ALL" or e["stage"] == stg)
            and (
                not q
                or q in e["text"].lower()
                or q in e["stage"].lower()
                or (e["message_id"] is not None and q in f"#{e['message_id']}")
            )
        ][-safe_limit:]
        return {
            "logs": filtered,
            "counts": counts,
            "retention_note": f"{len(all_entries)} lignes en mémoire · JSONL structuré (aucune PII / clean_text masqué)",
        }

    def export_logs_jsonl(self) -> bytes:
        with self._lock:
            lines = [json.dumps(entry, ensure_ascii=False) for entry in self._logs]
        return ("\n".join(lines) + ("\n" if lines else "")).encode("utf-8")

    def clear_logs(self) -> dict[str, Any]:
        with self._lock:
            self._logs.clear()
        self._log("INFO", "SYSTEM", "logs_cleared")
        return {"status": "OK"}

    def _query_corpus_and_db_health(self) -> tuple[dict[str, Any], bool, float | None]:
        default_corpus = {
            "total_messages": 0,
            "processed_messages": 0,
            "pending_messages": 0,
            "percent": 0.0,
            "published_events": 0,
            "geolocated_events": 0,
            "sans_gps_events": 0,
            "failed_jobs": 0,
        }
        t0 = time.monotonic()
        try:
            with self._connect() as conn, conn.cursor() as cur:
                cur.execute("SELECT count(*) FROM raw.source_messages")
                total_messages = int(cur.fetchone()[0])
                cur.execute(
                    """
                    SELECT
                      count(*) FILTER (WHERE status IN ('SUCCEEDED', 'FAILED')) AS done_extract,
                      count(*) FILTER (WHERE status IN ('PENDING', 'RETRY_WAIT', 'RUNNING')) AS pending_extract,
                      count(*) FILTER (
                        WHERE status = 'FAILED'
                          AND coalesce(last_error_code, '') <> ALL(%s)
                      ) AS failed_extract
                    FROM pipeline.processing_jobs
                    WHERE stage = 'EXTRACT'
                    """,
                    (list(NON_RETRYABLE_EXTRACT_ERRORS),),
                )
                done_extract, pending_extract, failed_extract = cur.fetchone()
                cur.execute(
                    """
                    SELECT
                      count(*) AS total_active,
                      count(*) FILTER (
                        WHERE l.latitude IS NOT NULL AND l.longitude IS NOT NULL
                          AND e.location_precision IN ('CITY', 'NEIGHBORHOOD', 'EXACT')
                      ) AS geo_active
                    FROM core.events e
                    LEFT JOIN core.locations l ON l.location_id = e.location_id
                    WHERE e.status = 'ACTIVE'
                    """
                )
                total_active, geo_active = cur.fetchone()
            latency_ms = round((time.monotonic() - t0) * 1000.0, 1)
            processed_messages = int(done_extract or 0)
            pct = round((processed_messages / total_messages) * 100.0, 1) if total_messages > 0 else 0.0
            total_active_i = int(total_active or 0)
            geo_active_i = int(geo_active or 0)
            return (
                {
                    "total_messages": total_messages,
                    "processed_messages": processed_messages,
                    "pending_messages": int(pending_extract or 0),
                    "percent": pct,
                    "published_events": total_active_i,
                    "geolocated_events": geo_active_i,
                    "sans_gps_events": max(0, total_active_i - geo_active_i),
                    "failed_jobs": int(failed_extract or 0),
                },
                True,
                latency_ms,
            )
        except Exception:
            return default_corpus, False, None

    def get_status(self) -> dict[str, Any]:
        now_mono = time.monotonic()
        cached = None
        with self._lock:
            if (
                self._health_cache_value is not None
                and self._health_cache_at is not None
                and (now_mono - self._health_cache_at) < HEALTH_CACHE_TTL_SECONDS
            ):
                cached = self._health_cache_value
        if cached is None:
            corpus, db_ok, db_latency_ms = self._query_corpus_and_db_health()
            ollama_url = f"{self.settings.ollama_base_url.rstrip('/')}/api/version"
            ollama_ok = _probe_http(ollama_url, timeout=1.0)
            web_ok = _probe_http(self.web_health_url, timeout=1.0)
            with self._lock:
                self._health_cache_value = (corpus, db_ok, db_latency_ms, ollama_ok, web_ok)
                self._health_cache_at = time.monotonic()
        else:
            corpus, db_ok, db_latency_ms, ollama_ok, web_ok = cached
        cpu_pct, ram_used_gb, ram_total_gb = _read_system_telemetry()

        with self._lock:
            elapsed = self._elapsed_frozen
            if self.state == "RUNNING" and self._started_mono is not None:
                elapsed = max(0.0, time.monotonic() - self._started_mono)
            target = self.batch_size
            processed = self._processed
            if target > 0:
                remaining = max(0, target - processed)
                percent = round(min(100.0, (processed / target) * 100.0), 1)
            else:
                remaining = 0 if self.state == "COMPLETED" else int(corpus.get("pending_messages", 0))
                effective_total = processed + remaining
                percent = (
                    100.0
                    if self.state == "COMPLETED"
                    else (round(min(100.0, (processed / effective_total) * 100.0), 1) if effective_total > 0 else 0.0)
                )
            rate_per_min = round((processed / elapsed) * 60.0, 1) if elapsed >= 5.0 and processed > 0 else None
            eta_seconds = round((remaining / rate_per_min) * 60.0) if rate_per_min and rate_per_min > 0 and remaining > 0 else None
            return {
                "state": self.state,
                "run_id": self.run_id,
                "model_id": self.settings.extraction_model,
                "prompt_version": "extract-v3",
                "batch_size": self.batch_size,
                "auto_publish": self.auto_publish,
                "current_stage": self.current_stage,
                "active_message_id": self.active_message_id,
                "started_at": self.started_at.isoformat() if self.started_at else None,
                "elapsed_seconds": int(elapsed),
                "eta_seconds": int(eta_seconds) if eta_seconds is not None else None,
                "rate_per_min": rate_per_min,
                "batch": {
                    "target": target,
                    "processed": processed,
                    "published": self._published,
                    "ignored": self._ignored,
                    "failed": self._failed,
                    "remaining": remaining,
                    "percent": percent,
                },
                "stages": {
                    "extract": {"done": self._extract_done, "p50_s": _median_or_none(self._extract_times)},
                    "validate": {"done": self._validate_done, "p50_s": _median_or_none(self._validate_times)},
                    "embed": {"done": self._embed_done, "p50_s": _median_or_none(self._embed_times)},
                    "match": {"done": self._match_done, "p50_s": _median_or_none(self._match_times)},
                    "export": {"published": self._published, "delta": self._export_delta},
                },
                "corpus": corpus,
                "system": {
                    "cpu_percent": cpu_pct,
                    "ram_used_gb": ram_used_gb,
                    "ram_total_gb": ram_total_gb,
                    "db_ok": db_ok,
                    "db_latency_ms": db_latency_ms,
                    "ollama_ok": ollama_ok,
                    "web_ok": web_ok,
                },
                "last_error": self.last_error,
            }

    def _reset_batch_counters(self) -> None:
        self._processed = 0
        self._published = 0
        self._ignored = 0
        self._failed = 0
        self._extract_done = 0
        self._validate_done = 0
        self._embed_done = 0
        self._match_done = 0
        self._export_delta = None
        self._extract_times.clear()
        self._validate_times.clear()
        self._embed_times.clear()
        self._match_times.clear()
        self.last_error = None
        self.active_message_id = None

    def _start_worker_locked(self) -> None:
        if self._worker is not None and self._worker.is_alive():
            raise ValueError("Un worker précédent est encore actif ; attendez son arrêt complet.")
        self._reset_batch_counters()
        run_id = uuid.uuid4().hex[:8]
        stop_event = threading.Event()
        self.run_id = run_id
        self.state = "RUNNING"
        self.current_stage = "EXTRACT"
        self.started_at = _now_utc()
        self._started_mono = time.monotonic()
        self._elapsed_frozen = 0.0
        self._stop_event = stop_event
        self._pause_event.set()
        self._log(
            "INFO",
            "SYSTEM",
            f"batch_started run=#{run_id} target={self.batch_size or 'continuous'} auto_publish={str(self.auto_publish).lower()}",
        )
        self._worker = threading.Thread(
            target=self._run_loop,
            args=(run_id, stop_event),
            name=f"pipeline-{run_id}",
            daemon=True,
        )
        self._worker.start()

    def _requeue_failed_jobs(self, *, job_id: int | None = None, message_id: int | None = None) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if job_id is not None:
                    cur.execute(
                        "UPDATE pipeline.processing_jobs SET status = 'PENDING', attempts = 0, available_at = NOW(), last_error_code = NULL, last_error = NULL, updated_at = NOW() WHERE job_id = %s AND status IN ('FAILED', 'RETRY_WAIT')",
                        (job_id,),
                    )
                elif message_id is not None:
                    cur.execute(
                        """
                        UPDATE pipeline.processing_jobs pj
                        SET status = 'PENDING', attempts = 0, available_at = NOW(), last_error_code = NULL, last_error = NULL, updated_at = NOW()
                        FROM raw.source_messages sm
                        WHERE pj.source_message_id = sm.source_message_id
                          AND sm.message_id = %s
                          AND pj.status IN ('FAILED', 'RETRY_WAIT')
                        """,
                        (message_id,),
                    )
                else:
                    cur.execute(
                        """
                        UPDATE pipeline.processing_jobs
                        SET status = 'PENDING', attempts = 0, available_at = NOW(), last_error_code = NULL, last_error = NULL, updated_at = NOW()
                        WHERE stage = 'EXTRACT'
                          AND status = 'FAILED'
                          AND coalesce(last_error_code, '') <> ALL(%s)
                        """,
                        (list(NON_RETRYABLE_EXTRACT_ERRORS),),
                    )
                requeued = int(cur.rowcount or 0)
            conn.commit()
        return requeued

    def handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        action = str(payload.get("action") or "").strip().lower()
        if "batch_size" in payload and payload["batch_size"] is not None:
            size = int(payload["batch_size"])
            if size not in ALLOWED_BATCH_SIZES:
                raise ValueError(f"Taille de lot invalide : {size}")
            with self._lock:
                self.batch_size = size
        if "auto_publish" in payload and payload["auto_publish"] is not None:
            with self._lock:
                self.auto_publish = bool(payload["auto_publish"])

        with self._lock:
            if action == "config":
                self._log("INFO", "SYSTEM", f"config_updated batch_size={self.batch_size or 'continuous'} auto_publish={str(self.auto_publish).lower()}")
                return {"status": "OK", "pipeline": self.get_status()}

            if action == "play":
                if self.state in {"RUNNING", "PAUSED", "STOPPING"}:
                    raise ValueError("Un traitement est déjà actif.")
                self._start_worker_locked()
            elif action == "pause":
                if self.state != "RUNNING":
                    raise ValueError("Aucun traitement en cours à mettre en pause.")
                self.state = "PAUSED"
                if self._started_mono is not None:
                    self._elapsed_frozen = max(0.0, time.monotonic() - self._started_mono)
                self._pause_event.clear()
                self._log("WARN", "SYSTEM", f"batch_paused run=#{self.run_id} processed={self._processed}/{self.batch_size or 'inf'}")
            elif action == "continue":
                if self.state != "PAUSED":
                    raise ValueError("Le traitement n'est pas en pause.")
                self.state = "RUNNING"
                self._started_mono = time.monotonic() - self._elapsed_frozen
                self._pause_event.set()
                self._log("INFO", "SYSTEM", f"batch_resumed run=#{self.run_id} processed={self._processed}/{self.batch_size or 'inf'}")
            elif action == "stop":
                if self.state not in {"RUNNING", "PAUSED"}:
                    raise ValueError("Aucun traitement actif à arrêter.")
                if self._stop_event is not None:
                    self._stop_event.set()
                self.state = "STOPPING"
                self._pause_event.set()
                self._log("WARN", "SYSTEM", f"batch_stop_requested run=#{self.run_id}")
            elif action == "renew":
                worker = self._worker if self._worker is not None and self._worker.is_alive() else None
                if worker is not None:
                    if self._stop_event is not None:
                        self._stop_event.set()
                    self.state = "STOPPING"
                    self._pause_event.set()
                    self._lock.release()
                    try:
                        worker.join(timeout=2.0)
                    finally:
                        self._lock.acquire()
                    if worker.is_alive():
                        raise ValueError("Le worker précédent est encore en cours d'arrêt ; réessayez dans un instant.")
                self._start_worker_locked()
            elif action == "retry_failed":
                count = self._requeue_failed_jobs()
                self._log("INFO", "SYSTEM", f"requeued_failed_jobs count={count}")
                if count > 0 and self.state not in {"RUNNING", "PAUSED", "STOPPING"}:
                    self._start_worker_locked()
            elif action == "retry_job":
                jid = int(payload["job_id"]) if payload.get("job_id") is not None else None
                mid = int(payload["message_id"]) if payload.get("message_id") is not None else None
                if jid is None and mid is None:
                    raise ValueError("job_id ou message_id requis.")
                count = self._requeue_failed_jobs(job_id=jid, message_id=mid)
                self._log("INFO", "SYSTEM", f"requeued_single_job count={count} job_id={jid} msg=#{mid}", message_id=mid, job_id=jid)
                if count > 0 and self.state not in {"RUNNING", "PAUSED", "STOPPING"}:
                    self._start_worker_locked()
            else:
                raise ValueError(f"Action inconnue : {action}")

        return {"status": "OK", "pipeline": self.get_status()}

    def _auto_publish_open_match_cases(self) -> int:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT rc.review_case_id, rc.case_version, md.decision, md.proposal_json
                FROM staging.review_cases rc
                JOIN LATERAL (
                    SELECT d.decision, d.proposal_json
                    FROM audit.match_decisions d
                    WHERE d.candidate_id = rc.candidate_id
                      AND d.processing_run_id = rc.processing_run_id
                    ORDER BY d.match_decision_id DESC
                    LIMIT 1
                ) md ON true
                WHERE rc.status = 'OPEN'
                  AND rc.stage_origin = 'MATCH'
                  AND (
                    md.decision = 'NEW_EVENT'
                    OR (
                      md.decision = 'REVIEW_REQUIRED'
                      AND NOT EXISTS (
                        SELECT 1
                        FROM jsonb_array_elements(coalesce(md.proposal_json->'neighbors', '[]'::jsonb)) n
                        WHERE coalesce(
                          (n->>'cosine_similarity')::double precision,
                          1.0 - (n->>'cosine_distance')::double precision,
                          0.0
                        ) >= 0.88
                      )
                    )
                  )
                ORDER BY rc.review_case_id ASC
                LIMIT 100
                """
            )
            ready = cur.fetchall()
        if not ready:
            return 0
        repo = ReviewRepository(self.settings)
        operator = self.settings.operator_id or "diiblo"
        applied = 0
        for cid, ver, md_decision, proposal_json in ready:
            if not _is_auto_publishable_match(md_decision, proposal_json):
                continue
            try:
                res = repo.decide(
                    int(cid),
                    action="CREATE_EVENT",
                    operator_id=operator,
                    reason="Publication automatique via contrôleur Admin",
                    expected_version=int(ver),
                )
                ev_id = res.get("event_id")
                applied += 1
                self._log("OK", "MATCH", f"auto_publish case=#{cid} decision=CREATE_EVENT event=#{ev_id}")
            except Exception as err:
                self._log("WARN", "MATCH", f"auto_publish_skip case=#{cid} error={type(err).__name__}")
        return applied

    def _export_snapshot(self, *, job_id: int | None = None) -> None:
        with self._lock:
            self.current_stage = "EXPORT"
        te = time.monotonic()
        report = AnalyticsRepository(self.settings).export_all(self.export_dir)
        rec = report["reconciliation"]
        with self._lock:
            self._export_delta = int(rec["reconciliation_delta"])
        self._log(
            "OK",
            "EXPORT",
            f"web_snapshot.json active={rec['active_events_count']} geo={rec['geolocated_events_count']} delta={rec['reconciliation_delta']} duration={round(time.monotonic() - te, 2)}s",
            job_id=job_id,
        )

    def _run_loop(self, run_id: str, stop_event: threading.Event) -> None:
        pending_export = 0
        try:
            prereqs = check_backfill_prerequisites(
                self.settings,
                gate_attestation_path=self.attestation_path,
                timeout=5.0,
            )
            if not prereqs.get("full_backfill_authorized"):
                reasons = ",".join(str(r) for r in prereqs.get("blocking_reasons") or [])
                raise RuntimeError(f"Prérequis backfill non satisfaits : {reasons or prereqs.get('status')}")

            queue = JobQueue(self.settings, timeout=5.0)
            run_spec = ProcessingRunSpec.from_settings(self.settings)
            queue.enqueue_extract_jobs(run_spec)

            extraction_provider = OllamaExtractionProvider(self.settings, timeout=180.0)
            embedding_provider = OllamaEmbeddingProvider(self.settings, timeout=120.0)
            embedding_repo = EmbeddingRepository(self.settings, timeout=5.0)
            worker_id = f"admin-pipeline-{run_id}"

            while True:
                if not self._pause_event.is_set() and pending_export > 0:
                    self._export_snapshot()
                    pending_export = 0
                self._pause_event.wait()

                if stop_event.is_set():
                    if pending_export > 0:
                        self._export_snapshot()
                        pending_export = 0
                    with self._lock:
                        if self.run_id == run_id:
                            self.state = "IDLE"
                            self.current_stage = "IDLE"
                            self.active_message_id = None
                            self._elapsed_frozen = max(0.0, time.monotonic() - (self._started_mono or time.monotonic()))
                    self._log("INFO", "SYSTEM", f"batch_stopped run=#{run_id} processed={self._processed}")
                    return

                with self._lock:
                    reached_target = self.batch_size > 0 and self._processed >= self.batch_size
                if reached_target:
                    if pending_export > 0:
                        self._export_snapshot()
                        pending_export = 0
                    with self._lock:
                        if self.run_id == run_id:
                            self.state = "COMPLETED"
                            self.current_stage = "IDLE"
                            self.active_message_id = None
                            self._elapsed_frozen = max(0.0, time.monotonic() - (self._started_mono or time.monotonic()))
                    self._log("OK", "SYSTEM", f"batch_completed run=#{run_id} processed={self._processed} published={self._published} failed={self._failed}")
                    return

                with self._lock:
                    self.current_stage = "EXTRACT"
                    self.active_message_id = None

                t0 = time.monotonic()
                try:
                    ext_res = process_next_extract_job(
                        self.settings,
                        queue,
                        run_spec,
                        extraction_provider,
                        worker_id=worker_id,
                        lease_seconds=300.0,
                    )
                except JobError as job_err:
                    ext_s = round(time.monotonic() - t0, 2)
                    with self._lock:
                        self._processed += 1
                        self._failed += 1
                    self._log(
                        "ERROR",
                        "EXTRACT",
                        f"code=JOB_LEASE_OR_QUEUE_ERROR latency={ext_s}s detail={str(job_err)[:100]} retryable=true",
                        retryable=True,
                    )
                    continue

                if ext_res is None:
                    if pending_export > 0:
                        self._export_snapshot()
                        pending_export = 0
                    with self._lock:
                        if self.run_id == run_id:
                            self.state = "COMPLETED"
                            self.current_stage = "IDLE"
                            self.active_message_id = None
                            self._elapsed_frozen = max(0.0, time.monotonic() - (self._started_mono or time.monotonic()))
                    self._log("OK", "SYSTEM", "queue_empty no_pending_extract_jobs")
                    return

                ext_s = round(time.monotonic() - t0, 2)
                job_id = int(ext_res["job_id"]) if ext_res.get("job_id") is not None else None
                status = str(ext_res.get("status") or "UNKNOWN")

                with self._lock:
                    self._processed += 1
                    self._extract_done += 1
                    self._extract_times.append(ext_s)

                if status in {"RETRY_WAIT", "FAILED", "DEAD_LETTER"}:
                    is_retryable = status == "RETRY_WAIT"
                    err_code = str(ext_res.get("error_code") or "")
                    if not err_code and job_id is not None:
                        try:
                            with self._connect() as conn, conn.cursor() as cur:
                                cur.execute("SELECT last_error_code FROM pipeline.processing_jobs WHERE job_id = %s", (job_id,))
                                row = cur.fetchone()
                                if row and row[0]:
                                    err_code = str(row[0])
                        except Exception:
                            pass
                    with self._lock:
                        self._failed += 1
                    code_part = f" code={err_code}" if err_code else ""
                    stage_tag = "OLLAMA" if "OLLAMA" in err_code else "EXTRACT"
                    self._log(
                        "ERROR",
                        stage_tag,
                        f"job=#{job_id}{code_part} status={status} latency={ext_s}s retryable={str(is_retryable).lower()}",
                        job_id=job_id,
                        retryable=is_retryable,
                    )
                    continue

                cand_ids = ext_res.get("candidate_ids") or []
                cand_count = len(cand_ids)
                if cand_count == 0:
                    with self._lock:
                        self._ignored += 1
                    self._log("INFO", "EXTRACT", f"job=#{job_id} relevant=false latency={ext_s}s", job_id=job_id)
                    continue

                # Enchaîner VALIDATE -> EMBED -> MATCH pour le(s) candidat(s) créé(s)
                stage_steps = (
                    (
                        "VALIDATE",
                        lambda: process_next_validate_job(self.settings, queue, run_spec, worker_id=worker_id),
                        self._validate_times,
                        "_validate_done",
                    ),
                    (
                        "EMBED",
                        lambda: process_next_embed_job(
                            self.settings,
                            queue,
                            embedding_provider,
                            embedding_repo,
                            run_spec,
                            worker_id=worker_id,
                            lease_seconds=300.0,
                        ),
                        self._embed_times,
                        "_embed_done",
                    ),
                    (
                        "MATCH",
                        lambda: process_next_match_job(self.settings, queue, run_spec, worker_id=worker_id),
                        self._match_times,
                        "_match_done",
                    ),
                )
                for stg, step_fn, bucket_times, attr in stage_steps:
                    if stop_event.is_set():
                        break
                    with self._lock:
                        self.current_stage = stg
                    ts = time.monotonic()
                    ran = 0
                    for _ in range(max(10, cand_count * 2)):
                        if stop_event.is_set():
                            break
                        try:
                            step_res = step_fn()
                        except JobError as job_err:
                            dur = round(time.monotonic() - ts, 2)
                            self._log(
                                "ERROR",
                                stg,
                                f"job=#{job_id} code=JOB_LEASE_OR_QUEUE_ERROR latency={dur}s detail={str(job_err)[:100]} retryable=true",
                                job_id=job_id,
                                retryable=True,
                            )
                            break
                        if step_res is None:
                            break
                        ran += 1
                    if ran > 0:
                        dur = round(time.monotonic() - ts, 2)
                        with self._lock:
                            setattr(self, attr, getattr(self, attr) + ran)
                            bucket_times.append(dur)
                        self._log("OK", stg, f"job=#{job_id} candidates={cand_count} processed={ran} latency={dur}s", job_id=job_id)

                if self.auto_publish:
                    published_now = self._auto_publish_open_match_cases()
                    if published_now > 0:
                        with self._lock:
                            self._published += published_now
                        pending_export += published_now
                        if pending_export >= EXPORT_BATCH_INTERVAL:
                            self._export_snapshot(job_id=job_id)
                            pending_export = 0
        except Exception as exc:
            if pending_export > 0:
                try:
                    self._export_snapshot()
                except Exception:
                    pass
            with self._lock:
                if self.run_id == run_id:
                    self.state = "ERROR"
                    self.current_stage = "IDLE"
                    self.last_error = str(exc)
            self._log("ERROR", "SYSTEM", f"worker_crashed error={type(exc).__name__} detail={str(exc)[:140]}")
