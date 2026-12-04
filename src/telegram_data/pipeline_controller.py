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
from telegram_data.backfill import run_backfill_pipeline
from telegram_data.jobs import JobError
from telegram_data.review import ReviewRepository
from telegram_data.settings import Settings

ALLOWED_BATCH_SIZES = {0, 25, 50, 100, 250}
MAX_LOG_ENTRIES = 500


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
        self._stop_requested = False
        self._worker: threading.Thread | None = None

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
                      count(*) FILTER (WHERE status IN ('SUCCEEDED', 'FAILED', 'DEAD_LETTER')) AS done_extract,
                      count(*) FILTER (WHERE status IN ('FAILED', 'DEAD_LETTER')) AS failed_extract
                    FROM pipeline.processing_jobs
                    WHERE stage = 'EXTRACT'
                    """
                )
                done_extract, failed_extract = cur.fetchone()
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
        corpus, db_ok, db_latency_ms = self._query_corpus_and_db_health()
        cpu_pct, ram_used_gb, ram_total_gb = _read_system_telemetry()
        ollama_url = f"{self.settings.ollama_base_url.rstrip('/')}/api/version"
        ollama_ok = _probe_http(ollama_url, timeout=1.0)
        web_ok = _probe_http(self.web_health_url, timeout=1.0)

        with self._lock:
            elapsed = self._elapsed_frozen
            if self.state == "RUNNING" and self._started_mono is not None:
                elapsed = max(0.0, time.monotonic() - self._started_mono)
            target = self.batch_size
            processed = self._processed
            remaining = max(0, target - processed) if target > 0 else 0
            percent = round(min(100.0, (processed / target) * 100.0), 1) if target > 0 else (100.0 if self.state == "COMPLETED" else 0.0)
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
        self._reset_batch_counters()
        self.run_id = uuid.uuid4().hex[:8]
        self.state = "RUNNING"
        self.current_stage = "EXTRACT"
        self.started_at = _now_utc()
        self._started_mono = time.monotonic()
        self._elapsed_frozen = 0.0
        self._stop_requested = False
        self._pause_event.set()
        self._log(
            "INFO",
            "SYSTEM",
            f"batch_started run=#{self.run_id} target={self.batch_size or 'continuous'} auto_publish={str(self.auto_publish).lower()}",
        )
        self._worker = threading.Thread(target=self._run_loop, name=f"pipeline-{self.run_id}", daemon=True)
        self._worker.start()

    def _requeue_failed_jobs(self, *, job_id: int | None = None, message_id: int | None = None) -> int:
        with self._connect() as conn:
            with conn.cursor() as cur:
                if job_id is not None:
                    cur.execute(
                        "UPDATE pipeline.processing_jobs SET status = 'PENDING', attempts = 0, available_at = NOW(), last_error_code = NULL, last_error = NULL, updated_at = NOW() WHERE job_id = %s AND status IN ('FAILED', 'DEAD_LETTER')",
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
                          AND pj.status IN ('FAILED', 'DEAD_LETTER')
                        """,
                        (message_id,),
                    )
                else:
                    cur.execute(
                        "UPDATE pipeline.processing_jobs SET status = 'PENDING', attempts = 0, available_at = NOW(), last_error_code = NULL, last_error = NULL, updated_at = NOW() WHERE stage = 'EXTRACT' AND status IN ('FAILED', 'DEAD_LETTER')"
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
                self._stop_requested = True
                self.state = "STOPPING"
                self._pause_event.set()
                self._log("WARN", "SYSTEM", f"batch_stop_requested run=#{self.run_id}")
            elif action == "renew":
                if self.state in {"RUNNING", "PAUSED"}:
                    self._stop_requested = True
                    self._pause_event.set()
                    worker = self._worker
                else:
                    worker = None
                if worker and worker.is_alive():
                    self._lock.release()
                    try:
                        worker.join(timeout=2.0)
                    finally:
                        self._lock.acquire()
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

    def _peek_next_extract_job(self) -> tuple[int, int] | None:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT pj.job_id, sm.message_id
                FROM pipeline.processing_jobs pj
                JOIN raw.source_messages sm ON sm.source_message_id = pj.source_message_id
                WHERE pj.stage = 'EXTRACT' AND pj.status = 'PENDING'
                ORDER BY pj.job_id ASC
                LIMIT 1
                """
            )
            row = cur.fetchone()
            return (int(row[0]), int(row[1])) if row else None

    def _inspect_extract_outcome(self, job_id: int) -> tuple[str, str | None, int]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT status, last_error_code, source_message_id FROM pipeline.processing_jobs WHERE job_id = %s",
                (job_id,),
            )
            row = cur.fetchone()
            if not row:
                return "UNKNOWN", None, 0
            status, error_code, src_id = row
            cur.execute("SELECT count(*) FROM staging.event_candidates WHERE source_message_id = %s", (src_id,))
            cand_count = int(cur.fetchone()[0])
            return str(status), (str(error_code) if error_code else None), cand_count

    def _auto_publish_open_match_cases(self) -> int:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT review_case_id, case_version
                FROM staging.review_cases
                WHERE status = 'OPEN' AND stage_origin = 'MATCH'
                ORDER BY review_case_id ASC
                LIMIT 100
                """
            )
            ready = cur.fetchall()
        if not ready:
            return 0
        repo = ReviewRepository(self.settings)
        operator = self.settings.operator_id or "diiblo"
        applied = 0
        for cid, ver in ready:
            try:
                res = repo.decide_case(
                    review_case_id=int(cid),
                    action="CREATE_EVENT",
                    operator_id=operator,
                    reason="Publication automatique via contrôleur Admin",
                    expected_case_version=int(ver),
                )
                ev_id = res.get("event_id")
                applied += 1
                self._log("OK", "MATCH", f"auto_publish case=#{cid} decision=CREATE_EVENT event=#{ev_id}")
            except Exception as err:
                self._log("WARN", "MATCH", f"auto_publish_skip case=#{cid} error={type(err).__name__}")
        return applied

    def _run_loop(self) -> None:
        try:
            while True:
                self._pause_event.wait()
                with self._lock:
                    if self._stop_requested:
                        self.state = "IDLE"
                        self.current_stage = "IDLE"
                        self.active_message_id = None
                        self._elapsed_frozen = max(0.0, time.monotonic() - (self._started_mono or time.monotonic()))
                        self._log("INFO", "SYSTEM", f"batch_stopped run=#{self.run_id} processed={self._processed}")
                        return
                    if self.batch_size > 0 and self._processed >= self.batch_size:
                        self.state = "COMPLETED"
                        self.current_stage = "IDLE"
                        self.active_message_id = None
                        self._elapsed_frozen = max(0.0, time.monotonic() - (self._started_mono or time.monotonic()))
                        self._log("OK", "SYSTEM", f"batch_completed run=#{self.run_id} processed={self._processed} published={self._published} failed={self._failed}")
                        return

                nxt = self._peek_next_extract_job()
                if nxt is None:
                    with self._lock:
                        self.state = "COMPLETED"
                        self.current_stage = "IDLE"
                        self.active_message_id = None
                    self._log("OK", "SYSTEM", "queue_empty no_pending_extract_jobs")
                    return

                job_id, msg_id = nxt
                with self._lock:
                    self.current_stage = "EXTRACT"
                    self.active_message_id = msg_id
                self._log("INFO", "EXTRACT", f"msg=#{msg_id} ollama_call model={self.settings.extraction_model} prompt=extract-v3", message_id=msg_id, job_id=job_id)

                t0 = time.monotonic()
                try:
                    run_backfill_pipeline(
                        self.settings,
                        gate_attestation_path=self.attestation_path,
                        max_jobs=1,
                        stages=("EXTRACT",),
                        worker_id=f"admin-pipeline-{self.run_id}",
                        llm_timeout=180.0,
                    )
                except JobError as job_err:
                    ext_s = round(time.monotonic() - t0, 2)
                    with self._lock:
                        self._processed += 1
                        self._failed += 1
                    self._log(
                        "ERROR",
                        "EXTRACT",
                        f"msg=#{msg_id} code=JOB_LEASE_OR_QUEUE_ERROR latency={ext_s}s detail={str(job_err)[:100]} retryable=true",
                        message_id=msg_id,
                        job_id=job_id,
                        retryable=True,
                    )
                    continue
                ext_s = round(time.monotonic() - t0, 2)
                status, err_code, cand_count = self._inspect_extract_outcome(job_id)

                with self._lock:
                    self._processed += 1
                    self._extract_done += 1
                    self._extract_times.append(ext_s)

                if status == "FAILED":
                    with self._lock:
                        self._failed += 1
                    self._log(
                        "ERROR",
                        "OLLAMA" if err_code and "OLLAMA" in err_code else "EXTRACT",
                        f"msg=#{msg_id} code={err_code or 'EXTRACT_FAILED'} latency={ext_s}s retryable=true",
                        message_id=msg_id,
                        job_id=job_id,
                        retryable=True,
                    )
                    continue

                if cand_count == 0:
                    with self._lock:
                        self._ignored += 1
                    self._log("INFO", "EXTRACT", f"msg=#{msg_id} relevant=false latency={ext_s}s", message_id=msg_id, job_id=job_id)
                    continue

                # Enchaîner VALIDATE -> EMBED -> MATCH pour le(s) candidat(s) créé(s)
                for stg, bucket_times, attr in (
                    ("VALIDATE", self._validate_times, "_validate_done"),
                    ("EMBED", self._embed_times, "_embed_done"),
                    ("MATCH", self._match_times, "_match_done"),
                ):
                    with self._lock:
                        self.current_stage = stg
                    ts = time.monotonic()
                    run_backfill_pipeline(
                        self.settings,
                        gate_attestation_path=self.attestation_path,
                        max_jobs=10,
                        stages=(stg,),
                        worker_id=f"admin-pipeline-{self.run_id}",
                        llm_timeout=120.0,
                    )
                    dur = round(time.monotonic() - ts, 2)
                    with self._lock:
                        setattr(self, attr, getattr(self, attr) + 1)
                        bucket_times.append(dur)
                    self._log("OK", stg, f"msg=#{msg_id} candidates={cand_count} latency={dur}s", message_id=msg_id, job_id=job_id)

                if self.auto_publish:
                    published_now = self._auto_publish_open_match_cases()
                    if published_now > 0:
                        with self._lock:
                            self.current_stage = "EXPORT"
                            self._published += published_now
                        te = time.monotonic()
                        report = AnalyticsRepository(self.settings).export_all(self.export_dir)
                        rec = report["reconciliation"]
                        with self._lock:
                            self._export_delta = int(rec["reconciliation_delta"])
                        self._log(
                            "OK",
                            "EXPORT",
                            f"web_snapshot.json active={rec['active_events_count']} geo={rec['geolocated_events_count']} delta={rec['reconciliation_delta']} duration={round(time.monotonic() - te, 2)}s",
                            message_id=msg_id,
                        )
        except Exception as exc:
            with self._lock:
                self.state = "ERROR"
                self.current_stage = "IDLE"
                self.last_error = str(exc)
            self._log("ERROR", "SYSTEM", f"worker_crashed error={type(exc).__name__} detail={str(exc)[:140]}")
