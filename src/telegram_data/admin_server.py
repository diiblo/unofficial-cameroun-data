"""Serveur web privé d'administration et de fact-checking (127.0.0.1:8081).

Strictement réservé à l'usage local : expose clean_text et l'édition PostgreSQL
dans un conteneur distinct du portail public (web_only).
"""

from __future__ import annotations

from copy import deepcopy
from datetime import date, time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import psycopg

from telegram_data.analytics import AnalyticsRepository
from telegram_data.cloudflare_deploy import PUBLIC_WEB_URL, deploy_directory
from telegram_data.extraction import load_taxonomy
from telegram_data.jobs import canonical_sha256
from telegram_data.pipeline_controller import PipelineController
from telegram_data.settings import Settings
from telegram_data.validation import load_geo_reference, normalize_event_location

IMPACT_FIELDS = (
    "death_count",
    "injured_count",
    "kidnapped_count",
    "missing_count",
    "displaced_count",
    "arrested_count",
    "rescued_count",
)


def parse_nullable_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError("Les bilans humains doivent être des entiers positifs ou vides.")
    parsed = int(value)
    if parsed < 0:
        raise ValueError("Les bilans humains ne peuvent pas être négatifs.")
    return parsed


def _iso(val: Any) -> str | None:
    if val is None:
        return None
    if isinstance(val, (date, time)):
        return val.isoformat()
    return str(val)


def _location_payload(res: Any, department: str | None = None) -> dict[str, Any]:
    return {
        "city": res.city,
        "country": res.country,
        "department": res.department if department is None else department,
        "district": res.district,
        "geo_ref_version": res.geo_ref_version,
        "latitude": res.latitude,
        "location_precision": res.location_precision,
        "locality": res.locality,
        "longitude": res.longitude,
        "neighborhood": res.neighborhood,
        "region": res.region,
    }


def _location_key(res: Any, department: str | None = None) -> str:
    return canonical_sha256(_location_payload(res, department))


def _extract_evidence_quotes(*sources: Any) -> list[str]:
    for src in sources:
        if not isinstance(src, dict):
            continue
        ev = src.get("evidence")
        if isinstance(ev, list):
            quotes = [str(e["quote"]) for e in ev if isinstance(e, dict) and e.get("quote")]
            if quotes:
                return quotes
        eq = src.get("evidence_quotes")
        if isinstance(eq, str) and eq:
            return [eq]
        if isinstance(eq, list):
            quotes = [str(q) for q in eq if q]
            if quotes:
                return quotes
    return []


class AdminStore:
    """Accès PostgreSQL borné et transactionnel pour le dashboard admin privé."""

    def __init__(self, settings: Settings, *, export_dir: Path | None = None) -> None:
        self.settings = settings
        self.export_dir = export_dir or Path("/app/data/output/web")
        self.taxonomy = load_taxonomy()
        self.geo_ref = load_geo_reference()

    def _connect(self) -> psycopg.Connection:
        if not self.settings.database_url:
            raise RuntimeError("DATABASE_URL est requis pour l'administration.")
        return psycopg.connect(self.settings.database_url, connect_timeout=5)

    def get_counts(self, cur: psycopg.Cursor) -> dict[str, int]:
        cur.execute("SELECT count(*) FROM staging.review_cases WHERE status = 'OPEN'")
        pending = int(cur.fetchone()[0])
        cur.execute("SELECT count(*) FROM core.events WHERE status = 'ACTIVE'")
        published = int(cur.fetchone()[0])
        cur.execute("SELECT count(*) FROM core.events WHERE status = 'SPLIT_ARCHIVED'")
        archived = int(cur.fetchone()[0])
        cur.execute(
            """
            SELECT count(*)
            FROM staging.review_cases rc
            JOIN audit.review_actions ra ON ra.review_case_id = rc.review_case_id
            WHERE rc.status = 'RESOLVED' AND ra.action = 'REJECT_CANDIDATE'
            """
        )
        rejected_cases = int(cur.fetchone()[0])
        cur.execute("SELECT count(*) FROM pipeline.processing_jobs WHERE stage = 'EXTRACT' AND status = 'FAILED'")
        failed = int(cur.fetchone()[0])
        return {"pending": pending, "published": published, "rejected": archived + rejected_cases, "failed": failed}

    def get_meta(self) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            counts = self.get_counts(cur)
        cf_ready = bool(
            os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
            and os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        )
        return {
            "operator_id": self.settings.operator_id or "diiblo",
            "public_channel_username": self.settings.public_channel_username,
            "public_web_url": PUBLIC_WEB_URL if cf_ready else None,
            "counts": counts,
            "taxonomy": {
                "event_types": self.taxonomy["event_types"],
                "context_tags": self.taxonomy["context_tags"],
            },
            "geo_ref": {
                "regions": sorted(self.geo_ref["regions"].keys()),
                "cities": {
                    name: {
                        "region": meta["region"],
                        **({"department": meta["department"]} if meta.get("department") else {}),
                        "latitude": meta["latitude"],
                        "longitude": meta["longitude"],
                    }
                    for name, meta in self.geo_ref["cities"].items()
                },
                "neighborhoods": {
                    name: {
                        "city": meta["city"],
                        "latitude": meta["latitude"],
                        "longitude": meta["longitude"],
                    }
                    for name, meta in self.geo_ref["neighborhoods"].items()
                },
            },
        }

    def list_items(
        self,
        *,
        tab: str = "pending",
        query: str = "",
        region: str = "",
        event_type: str = "",
        geo_issue: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        safe_limit = max(1, min(int(limit), 200))
        safe_offset = max(0, int(offset))
        q = query.strip().lower()
        like = f"%{q}%"
        reg_filter = region.strip()
        type_filter = event_type.strip()
        items: list[dict[str, Any]] = []
        total = 0
        with self._connect() as conn, conn.cursor() as cur:
            if tab == "pending":
                where_sql = """
                    WHERE rc.status = 'OPEN'
                      AND (%s = '' OR lower(coalesce(ec.normalized_json::text, ec.extraction_json::text, '')) LIKE %s)
                      AND (%s = '' OR coalesce(ec.normalized_json->'location'->>'region', ec.normalized_json->>'region', ec.extraction_json->>'region', '') = %s)
                      AND (%s = '' OR coalesce(ec.normalized_json->>'event_type', ec.extraction_json->>'event_type', '') = %s)
                      AND (
                            NOT %s
                            OR coalesce(ec.normalized_json->'location'->>'location_precision', ec.normalized_json->>'location_precision', 'UNKNOWN') NOT IN ('CITY', 'NEIGHBORHOOD', 'EXACT')
                            OR coalesce(ec.normalized_json->'location'->>'city', ec.normalized_json->>'city', '') = ''
                          )
                """
                params = (q, like, reg_filter, reg_filter, type_filter, type_filter, geo_issue)
                cur.execute(
                    f"""
                    SELECT count(*)
                    FROM staging.review_cases rc
                    JOIN staging.event_candidates ec ON ec.candidate_id = rc.candidate_id
                    {where_sql}
                    """,
                    params,
                )
                total = int(cur.fetchone()[0])
                cur.execute(
                    f"""
                    SELECT rc.review_case_id, rc.status,
                           ec.normalized_json, ec.extraction_json,
                           sm.published_at
                    FROM staging.review_cases rc
                    JOIN staging.event_candidates ec ON ec.candidate_id = rc.candidate_id
                    JOIN raw.source_messages sm ON sm.source_message_id = ec.source_message_id
                    {where_sql}
                    ORDER BY rc.review_case_id ASC
                    LIMIT %s OFFSET %s
                    """,
                    (*params, safe_limit, safe_offset),
                )
                for cid, status, norm, raw_cand, pub_at in cur.fetchall():
                    n = norm or raw_cand or {}
                    loc = n.get("location") or {}
                    imp = n.get("impact") or n.get("impacts") or {}
                    prec = loc.get("location_precision") or n.get("location_precision") or "UNKNOWN"
                    has_coords = (
                        loc.get("latitude", n.get("latitude")) is not None
                        and loc.get("longitude", n.get("longitude")) is not None
                        and prec in {"CITY", "NEIGHBORHOOD", "EXACT"}
                    )
                    items.append(
                        {
                            "kind": "review_case",
                            "id": int(cid),
                            "status": status,
                            "event_type": n.get("event_type"),
                            "event_subtype": n.get("event_subtype"),
                            "region": loc.get("region") or n.get("region"),
                            "city": loc.get("city") or n.get("city"),
                            "location_precision": prec,
                            "has_coords": has_coords,
                            "event_date": n.get("event_date"),
                            "published_at": _iso(pub_at),
                            "death_count": imp.get("death_count", n.get("death_count")),
                            "summary": n.get("factual_summary") or n.get("summary") or "",
                        }
                    )
            elif tab == "failed":
                where_sql = """
                    WHERE pj.stage = 'EXTRACT'
                      AND pj.status = 'FAILED'
                      AND (%s = '' OR lower(coalesce(sm.clean_text, '') || ' ' || coalesce(pj.last_error_code, '') || ' ' || pj.job_id::text || ' ' || coalesce(sm.message_id::text, '')) LIKE %s)
                """
                params = (q, like)
                cur.execute(
                    f"""
                    SELECT count(*)
                    FROM pipeline.processing_jobs pj
                    JOIN raw.source_messages sm ON sm.source_message_id = pj.source_message_id
                    {where_sql}
                    """,
                    params,
                )
                total = int(cur.fetchone()[0])
                cur.execute(
                    f"""
                    SELECT pj.job_id, pj.last_error_code, sm.clean_text, sm.published_at
                    FROM pipeline.processing_jobs pj
                    JOIN raw.source_messages sm ON sm.source_message_id = pj.source_message_id
                    {where_sql}
                    ORDER BY pj.job_id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (*params, safe_limit, safe_offset),
                )
                for job_id, err_code, clean_text, pub_at in cur.fetchall():
                    items.append(
                        {
                            "kind": "failed_job",
                            "id": int(job_id),
                            "status": "FAILED",
                            "event_type": err_code,
                            "summary": (clean_text or "")[:180],
                            "published_at": _iso(pub_at),
                            "has_coords": False,
                        }
                    )
            else:
                ev_status = "ACTIVE" if tab == "published" else "SPLIT_ARCHIVED"
                where_sql = """
                    WHERE e.status = %s
                      AND (%s = '' OR lower(coalesce(e.city,'') || ' ' || coalesce(e.region,'') || ' ' || coalesce(e.factual_summary,'') || ' ' || coalesce(e.event_type,'') || ' ' || coalesce(e.event_subtype,'') || ' ' || e.event_id::text) LIKE %s)
                      AND (%s = '' OR coalesce(e.region, '') = %s)
                      AND (%s = '' OR coalesce(e.event_type, '') = %s)
                      AND (
                            NOT %s
                            OR e.location_precision NOT IN ('CITY', 'NEIGHBORHOOD', 'EXACT')
                            OR l.latitude IS NULL
                            OR l.longitude IS NULL
                          )
                """
                params = (ev_status, q, like, reg_filter, reg_filter, type_filter, type_filter, geo_issue)
                cur.execute(
                    f"""
                    SELECT count(*)
                    FROM core.events e
                    LEFT JOIN core.locations l ON l.location_id = e.location_id
                    {where_sql}
                    """,
                    params,
                )
                total = int(cur.fetchone()[0])
                cur.execute(
                    f"""
                    SELECT e.event_id, e.status, e.event_type, e.event_subtype,
                           e.region, e.city, e.location_precision,
                           (l.latitude IS NOT NULL AND l.longitude IS NOT NULL AND e.location_precision IN ('CITY', 'NEIGHBORHOOD', 'EXACT')) AS has_coords,
                           e.event_date, e.factual_summary,
                           ei.death_count,
                           (SELECT min(sm.published_at)
                              FROM core.event_mentions em
                              JOIN raw.source_messages sm ON sm.source_message_id = em.source_message_id
                             WHERE em.event_id = e.event_id) AS published_at
                    FROM core.events e
                    LEFT JOIN core.locations l ON l.location_id = e.location_id
                    LEFT JOIN core.event_impacts ei
                      ON ei.event_id = e.event_id AND ei.revision_id = e.current_revision_id
                    {where_sql}
                    ORDER BY e.event_id DESC
                    LIMIT %s OFFSET %s
                    """,
                    (*params, safe_limit, safe_offset),
                )
                for ev_id, status, etype, esub, reg, city, prec, has_coords, edate, summary, deaths, pub_at in cur.fetchall():
                    items.append(
                        {
                            "kind": "event",
                            "id": int(ev_id),
                            "status": status,
                            "event_type": etype,
                            "event_subtype": esub,
                            "region": reg,
                            "city": city,
                            "location_precision": prec,
                            "has_coords": bool(has_coords),
                            "event_date": _iso(edate),
                            "published_at": _iso(pub_at),
                            "death_count": deaths,
                            "summary": summary or "",
                        }
                    )
        return {
            "tab": tab,
            "items": items,
            "total": total,
            "has_more": (safe_offset + len(items)) < total,
        }

    def get_item(self, kind: str, item_id: int) -> dict[str, Any]:
        with self._connect() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT event_id, coalesce(city, region, 'Cameroun'), event_type, left(coalesce(factual_summary, ''), 65)
                FROM core.events
                WHERE status = 'ACTIVE'
                ORDER BY event_id DESC
                LIMIT 50
                """
            )
            matching_candidates = [
                {"event_id": int(eid), "label": f"#{eid} · {loc} · {et} — {s}"}
                for eid, loc, et, s in cur.fetchall()
            ]

            if kind == "review_case":
                cur.execute(
                    """
                    SELECT rc.review_case_id, rc.case_version, rc.status,
                           ec.normalized_json, ec.extraction_json,
                           er.model_id, er.prompt_version,
                           sm.message_id, sm.published_at, sm.clean_text
                    FROM staging.review_cases rc
                    JOIN staging.event_candidates ec ON ec.candidate_id = rc.candidate_id
                    LEFT JOIN staging.extraction_runs er ON er.extraction_run_id = ec.extraction_run_id
                    JOIN raw.source_messages sm ON sm.source_message_id = ec.source_message_id
                    WHERE rc.review_case_id = %s
                    """,
                    (item_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise KeyError(f"Dossier introuvable : {item_id}")
                cid, cver, status, norm, raw_cand, model_name, prompt_ver, tg_id, pub_at, clean_text = row
                n = norm or raw_cand or {}
                loc = n.get("location") or {}
                imp = n.get("impact") or n.get("impacts") or {}
                ev_quotes = _extract_evidence_quotes(n, raw_cand)
                fields = {
                    "event_type": n.get("event_type") or "OTHER_PUBLIC_SAFETY",
                    "event_subtype": n.get("event_subtype") or "",
                    "weapon_raw": n.get("weapon_raw") or "",
                    "context_tags": list(n.get("context_tags") or []),
                    "region": loc.get("region") or n.get("region") or "",
                    "department": loc.get("department") or n.get("department") or "",
                    "city": loc.get("city") or n.get("city") or "",
                    "neighborhood": loc.get("neighborhood") or n.get("neighborhood") or "",
                    "locality": loc.get("locality") or n.get("locality") or "",
                    "location_precision": loc.get("location_precision") or n.get("location_precision") or "UNKNOWN",
                    "latitude": loc.get("latitude", n.get("latitude")),
                    "longitude": loc.get("longitude", n.get("longitude")),
                    "event_date": n.get("event_date") or (_iso(pub_at)[:10] if pub_at else ""),
                    "event_time": n.get("event_time") or "",
                    "temporal_precision": n.get("temporal_precision") or "UNKNOWN",
                    **{k: imp.get(k, n.get(k)) for k in IMPACT_FIELDS},
                    "factual_summary": n.get("factual_summary") or n.get("summary") or "",
                }
                return {
                    "kind": "review_case",
                    "id": int(cid),
                    "case_version": int(cver),
                    "status": status,
                    "telegram_message_id": int(tg_id) if tg_id is not None else None,
                    "published_at": _iso(pub_at),
                    "clean_text": clean_text or "",
                    "evidence_quotes": [str(q) for q in ev_quotes if q],
                    "model_name": model_name,
                    "prompt_version": prompt_ver,
                    "confidence": n.get("confidence"),
                    "fields": fields,
                    "matching_candidates": matching_candidates,
                }

            if kind == "failed_job":
                cur.execute(
                    """
                    SELECT pj.job_id, pj.status, pj.last_error_code, pj.last_error,
                           sm.message_id, sm.published_at, sm.clean_text
                    FROM pipeline.processing_jobs pj
                    JOIN raw.source_messages sm ON sm.source_message_id = pj.source_message_id
                    WHERE pj.job_id = %s AND pj.stage = 'EXTRACT'
                    """,
                    (item_id,),
                )
                row = cur.fetchone()
                if row is None:
                    raise KeyError(f"Échec IA introuvable : {item_id}")
                jid, status, err_code, err_detail, tg_id, pub_at, clean_text = row
                pub_iso = _iso(pub_at)
                return {
                    "kind": "failed_job",
                    "id": int(jid),
                    "status": status,
                    "telegram_message_id": int(tg_id) if tg_id is not None else None,
                    "published_at": pub_iso,
                    "clean_text": clean_text or "",
                    "evidence_quotes": [f"Échec IA ({err_code}) : {err_detail}"],
                    "model_name": err_code,
                    "prompt_version": "manual-triage",
                    "confidence": None,
                    "fields": {
                        "event_type": "OTHER_PUBLIC_SAFETY",
                        "event_subtype": "",
                        "weapon_raw": "",
                        "context_tags": [],
                        "region": "",
                        "department": "",
                        "city": "",
                        "neighborhood": "",
                        "locality": "",
                        "location_precision": "UNKNOWN",
                        "latitude": None,
                        "longitude": None,
                        "event_date": pub_iso[:10] if pub_iso else "",
                        "event_time": "",
                        "temporal_precision": "DAY" if pub_at else "UNKNOWN",
                        **{k: None for k in IMPACT_FIELDS},
                        "factual_summary": "",
                    },
                    "matching_candidates": matching_candidates,
                }

            cur.execute(
                """
                SELECT e.event_id, e.status, e.event_type, e.event_subtype, e.weapon_raw,
                       e.context_tags, e.region, l.department, e.city, e.neighborhood, e.locality,
                       e.location_precision, l.latitude, l.longitude,
                       e.event_date, e.event_time, e.temporal_precision, e.factual_summary,
                       ei.death_count, ei.injured_count, ei.kidnapped_count, ei.missing_count,
                       ei.displaced_count, ei.arrested_count, ei.rescued_count
                FROM core.events e
                LEFT JOIN core.locations l ON l.location_id = e.location_id
                LEFT JOIN core.event_impacts ei ON ei.event_id = e.event_id AND ei.revision_id = e.current_revision_id
                WHERE e.event_id = %s
                """,
                (item_id,),
            )
            row = cur.fetchone()
            if row is None:
                raise KeyError(f"Événement introuvable : {item_id}")
            (
                ev_id, status, etype, esub, weapon, ctags, reg, dept, city, nb, loc_txt,
                lprec, lat, lon, edate, etime, tprec, summary, *impacts,
            ) = row
            cur.execute(
                """
                SELECT sm.message_id, sm.published_at, sm.clean_text, ec.extraction_json,
                       er.model_id, er.prompt_version
                FROM core.event_mentions em
                JOIN raw.source_messages sm ON sm.source_message_id = em.source_message_id
                LEFT JOIN staging.event_candidates ec ON ec.candidate_id = em.candidate_id
                LEFT JOIN staging.extraction_runs er ON er.extraction_run_id = ec.extraction_run_id
                WHERE em.event_id = %s
                ORDER BY sm.published_at ASC NULLS LAST, em.mention_id ASC
                LIMIT 1
                """,
                (item_id,),
            )
            mrow = cur.fetchone()
            tg_id, pub_at, clean_text, raw_cand, model_name, prompt_ver = mrow if mrow else (None, None, "", None, None, None)
            ev_quotes = _extract_evidence_quotes(raw_cand)
            fields = {
                "event_type": etype or "OTHER_PUBLIC_SAFETY",
                "event_subtype": esub or "",
                "weapon_raw": weapon or "",
                "context_tags": list(ctags or []),
                "region": reg or "",
                "department": dept or "",
                "city": city or "",
                "neighborhood": nb or "",
                "locality": loc_txt or "",
                "location_precision": lprec or "UNKNOWN",
                "latitude": float(lat) if lat is not None else None,
                "longitude": float(lon) if lon is not None else None,
                "event_date": _iso(edate) or "",
                "event_time": _iso(etime)[:5] if etime else "",
                "temporal_precision": tprec or "UNKNOWN",
                **{k: v for k, v in zip(IMPACT_FIELDS, impacts)},
                "factual_summary": summary or "",
            }
            return {
                "kind": "event",
                "id": int(ev_id),
                "status": status,
                "telegram_message_id": int(tg_id) if tg_id is not None else None,
                "published_at": _iso(pub_at),
                "clean_text": clean_text or "",
                "evidence_quotes": [str(q) for q in ev_quotes if q],
                "model_name": model_name,
                "prompt_version": prompt_ver,
                "confidence": (raw_cand or {}).get("confidence"),
                "fields": fields,
                "matching_candidates": [c for c in matching_candidates if c["event_id"] != int(ev_id)],
            }

    def _validate_fields(self, fields: dict[str, Any]) -> dict[str, Any]:
        etype = str(fields.get("event_type") or "").strip()
        allowed_subtypes = self.taxonomy["event_types"].get(etype)
        if allowed_subtypes is None:
            raise ValueError(f"Catégorie inconnue : {etype!r}")
        esub = str(fields.get("event_subtype") or "").strip() or None
        if esub is not None and esub not in allowed_subtypes:
            raise ValueError(f"Sous-catégorie {esub!r} incompatible avec {etype!r}")
        allowed_tags = set(self.taxonomy["context_tags"])
        tags = [str(t).strip() for t in (fields.get("context_tags") or []) if str(t).strip() in allowed_tags]
        edate_str = str(fields.get("event_date") or "").strip()
        edate = date.fromisoformat(edate_str) if edate_str else None
        etime_str = str(fields.get("event_time") or "").strip()
        etime = time.fromisoformat(etime_str) if etime_str else None
        tprec = str(fields.get("temporal_precision") or "UNKNOWN").strip().upper() or "UNKNOWN"
        if tprec == "APPROXIMATE":
            tprec = "APPROX"
        if tprec not in {"EXACT", "DAY", "APPROX", "UNKNOWN"}:
            tprec = "UNKNOWN"
        impacts = {k: parse_nullable_int(fields.get(k)) for k in IMPACT_FIELDS}
        loc = normalize_event_location(
            {
                "country_raw": "Cameroun",
                "region_raw": str(fields.get("region") or "").strip() or None,
                "city_raw": str(fields.get("city") or "").strip() or None,
                "district_raw": None,
                "neighborhood_raw": str(fields.get("neighborhood") or "").strip() or None,
                "locality_raw": str(fields.get("locality") or "").strip() or None,
            },
            geo_ref=self.geo_ref,
        )
        dept = loc.department or (str(fields.get("department") or "").strip() or None)
        summary = str(fields.get("factual_summary") or "").strip()
        if not summary:
            raise ValueError("Le résumé factuel public ne peut pas être vide.")
        return {
            "event_type": etype,
            "event_subtype": esub,
            "weapon_raw": str(fields.get("weapon_raw") or "").strip() or None,
            "context_tags": tags,
            "event_date": edate,
            "event_time": etime,
            "temporal_precision": tprec,
            "impacts": impacts,
            "loc": loc,
            "department": dept,
            "factual_summary": summary,
        }

    def _upsert_location(self, cur: psycopg.Cursor, loc: Any, department: str | None) -> int:
        loc_key = _location_key(loc, department)
        cur.execute(
            """
            INSERT INTO core.locations (
                location_key, country, region, department, city, district,
                neighborhood, locality, location_precision, geo_ref_version,
                latitude, longitude, geom
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                CASE WHEN %s::double precision IS NOT NULL AND %s::double precision IS NOT NULL
                     THEN ST_SetSRID(ST_MakePoint(%s::double precision, %s::double precision), 4326)
                     ELSE NULL END
            )
            ON CONFLICT (location_key) DO UPDATE SET
                location_key = EXCLUDED.location_key
            RETURNING location_id
            """,
            (
                loc_key, loc.country, loc.region, department, loc.city, loc.district,
                loc.neighborhood, loc.locality, loc.location_precision, loc.geo_ref_version,
                loc.latitude, loc.longitude,
                loc.longitude, loc.latitude, loc.longitude, loc.latitude,
            ),
        )
        return int(cur.fetchone()[0])

    def save_item(self, kind: str, item_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        decision = str(payload.get("decision") or ("UPDATE_EVENT" if kind == "event" else "CREATE_EVENT")).strip()
        reason = str(payload.get("reason") or "Fact-checking via dashboard admin").strip()
        operator = self.settings.operator_id or "diiblo"

        if kind == "review_case":
            from telegram_data.review import ReviewRepository
            repo = ReviewRepository(self.settings)
            expected_ver = int(payload.get("case_version") or 1)
            raw_target = payload.get("target_event_id")
            if decision == "LINK_EXISTING":
                if raw_target is None or str(raw_target).strip() == "":
                    raise ValueError("Événement cible requis pour LINK_EXISTING.")
                target_ev = int(raw_target)
                with self._connect() as conn, conn.cursor() as cur:
                    cur.execute(
                        "SELECT current_revision_no FROM core.events WHERE event_id = %s AND status = 'ACTIVE'",
                        (target_ev,),
                    )
                    row = cur.fetchone()
                    if row is None or row[0] is None:
                        raise KeyError(f"Événement cible actif introuvable : {target_ev}")
                    expected_event_revision = int(row[0])
                res = repo.decide(
                    item_id,
                    action="LINK_EXISTING",
                    operator_id=operator,
                    reason=reason,
                    expected_version=expected_ver,
                    event_id=target_ev,
                    expected_event_revision=expected_event_revision,
                )
                event_id = int(res["event_id"])
                with self._connect() as conn, conn.cursor() as cur:
                    counts = self.get_counts(cur)
                return {"status": "OK", "event_id": event_id, "counts": counts}

            cleaned = self._validate_fields(payload.get("fields") or {})
            res = repo.decide(
                item_id,
                action="CREATE_EVENT",
                operator_id=operator,
                reason=reason,
                expected_version=expected_ver,
                event_id=None,
                expected_event_revision=None,
            )
            event_id = int(res["event_id"])
        else:
            cleaned = self._validate_fields(payload.get("fields") or {})
            event_id = int(item_id)

        with self._connect() as conn:
            with conn.cursor() as cur:
                loc_id: int | None = None
                if kind == "failed_job":
                    cur.execute(
                        """
                        SELECT processing_run_id
                        FROM pipeline.processing_jobs
                        WHERE job_id = %s AND stage = 'EXTRACT' AND status = 'FAILED'
                        FOR UPDATE
                        """,
                        (item_id,),
                    )
                    job_row = cur.fetchone()
                    if job_row is None:
                        raise KeyError(f"Échec IA introuvable : {item_id}")
                    processing_run_id = job_row[0]
                    loc_id = self._upsert_location(cur, cleaned["loc"], cleaned["department"])
                    cur.execute(
                        """
                        INSERT INTO core.events (
                            canonical_event_uid, event_type, event_subtype, event_date, event_time,
                            temporal_precision, location_id, country, region, city, neighborhood,
                            locality, location_precision, factual_summary, context_tags,
                            weapon_raw, created_by_run_id
                        ) VALUES (
                            %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s
                        )
                        RETURNING event_id
                        """,
                        (
                            str(uuid4()), cleaned["event_type"], cleaned["event_subtype"],
                            cleaned["event_date"], cleaned["event_time"], cleaned["temporal_precision"],
                            loc_id, cleaned["loc"].country, cleaned["loc"].region, cleaned["loc"].city,
                            cleaned["loc"].neighborhood, cleaned["loc"].locality,
                            cleaned["loc"].location_precision, cleaned["factual_summary"],
                            json.dumps(cleaned["context_tags"], ensure_ascii=False),
                            cleaned["weapon_raw"], processing_run_id,
                        ),
                    )
                    event_id = int(cur.fetchone()[0])
                    before_json = None
                    next_rev_no = 1
                else:
                    cur.execute(
                        """
                        SELECT e.current_revision_no, r.after_json
                        FROM core.events e
                        LEFT JOIN core.event_revisions r ON r.revision_id = e.current_revision_id
                        WHERE e.event_id = %s
                        FOR UPDATE OF e
                        """,
                        (event_id,),
                    )
                    ev_row = cur.fetchone()
                    if ev_row is None:
                        raise KeyError(f"Événement introuvable : {event_id}")
                    current_rev_no, before_json = ev_row
                    next_rev_no = int(current_rev_no or 0) + 1

                after_json = deepcopy(before_json) if isinstance(before_json, dict) else {}
                prev_impacts = (after_json.get("impact") or {}) if isinstance(after_json.get("impact"), dict) else {}
                prev_sources = (after_json.get("impact_sources") or {}) if isinstance(after_json.get("impact_sources"), dict) else {}
                imp = cleaned["impacts"]
                next_sources: dict[str, Any] = {}
                for field in IMPACT_FIELDS:
                    val = imp[field]
                    if val is None:
                        continue
                    if field in prev_sources and prev_impacts.get(field) == val:
                        next_sources[field] = prev_sources[field]
                    else:
                        next_sources[field] = f"admin:{operator}"

                after_json.update(
                    {
                        "status": "ACTIVE",
                        "event_type": cleaned["event_type"],
                        "event_subtype": cleaned["event_subtype"],
                        "weapon_raw": cleaned["weapon_raw"],
                        "context_tags": cleaned["context_tags"],
                        "event_date": _iso(cleaned["event_date"]),
                        "event_time": _iso(cleaned["event_time"]),
                        "temporal_precision": cleaned["temporal_precision"],
                        "location": _location_payload(cleaned["loc"], cleaned["department"]),
                        "impact": dict(imp),
                        "impact_sources": next_sources,
                        "factual_summary": cleaned["factual_summary"],
                    }
                )

                correction_id = str(uuid4())
                plan_json = {"source": "admin_dashboard", "event_id": event_id, "kind": kind}
                result_json = {"status": "APPLIED", "event_id": event_id, "revision_no": next_rev_no}
                cur.execute(
                    """
                    INSERT INTO audit.canonical_corrections (
                        correction_id, operation, operator_id, reason, plan_json, result_json
                    ) VALUES (%s, 'CORRECT_EVENT', %s, %s, %s::jsonb, %s::jsonb)
                    """,
                    (
                        correction_id,
                        operator.strip(),
                        reason.strip(),
                        json.dumps(plan_json, ensure_ascii=False),
                        json.dumps(result_json, ensure_ascii=False),
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO core.event_revisions (
                        event_id, revision_no, before_json, after_json, correction_id
                    ) VALUES (%s, %s, %s::jsonb, %s::jsonb, %s)
                    RETURNING revision_id
                    """,
                    (
                        event_id,
                        next_rev_no,
                        json.dumps(before_json, ensure_ascii=False) if before_json is not None else None,
                        json.dumps(after_json, ensure_ascii=False),
                        correction_id,
                    ),
                )
                new_rev_id = int(cur.fetchone()[0])
                cur.execute(
                    "INSERT INTO audit.correction_events (correction_id, event_id) VALUES (%s, %s)",
                    (correction_id, event_id),
                )

                if loc_id is None:
                    loc_id = self._upsert_location(cur, cleaned["loc"], cleaned["department"])
                cur.execute(
                    """
                    UPDATE core.events
                    SET event_type = %s,
                        event_subtype = %s,
                        weapon_raw = %s,
                        context_tags = %s::jsonb,
                        event_date = %s,
                        event_time = %s,
                        temporal_precision = %s,
                        location_id = %s,
                        country = %s,
                        region = %s,
                        city = %s,
                        neighborhood = %s,
                        locality = %s,
                        location_precision = %s,
                        factual_summary = %s,
                        current_revision_id = %s,
                        current_revision_no = %s,
                        status = 'ACTIVE',
                        updated_at = NOW()
                    WHERE event_id = %s
                    """,
                    (
                        cleaned["event_type"], cleaned["event_subtype"], cleaned["weapon_raw"],
                        json.dumps(cleaned["context_tags"], ensure_ascii=False), cleaned["event_date"], cleaned["event_time"],
                        cleaned["temporal_precision"], loc_id,
                        cleaned["loc"].country, cleaned["loc"].region, cleaned["loc"].city,
                        cleaned["loc"].neighborhood, cleaned["loc"].locality,
                        cleaned["loc"].location_precision, cleaned["factual_summary"],
                        new_rev_id, next_rev_no, event_id,
                    ),
                )
                cur.execute(
                    """
                    INSERT INTO core.event_impacts (
                        event_id, revision_id,
                        death_count, injured_count, kidnapped_count, missing_count,
                        displaced_count, arrested_count, rescued_count
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (event_id) DO UPDATE SET
                        revision_id = EXCLUDED.revision_id,
                        death_count = EXCLUDED.death_count,
                        injured_count = EXCLUDED.injured_count,
                        kidnapped_count = EXCLUDED.kidnapped_count,
                        missing_count = EXCLUDED.missing_count,
                        displaced_count = EXCLUDED.displaced_count,
                        arrested_count = EXCLUDED.arrested_count,
                        rescued_count = EXCLUDED.rescued_count
                    """,
                    (
                        event_id, new_rev_id,
                        imp["death_count"], imp["injured_count"], imp["kidnapped_count"],
                        imp["missing_count"], imp["displaced_count"], imp["arrested_count"],
                        imp["rescued_count"],
                    ),
                )
                if kind == "failed_job":
                    cur.execute(
                        "UPDATE pipeline.processing_jobs SET status = 'SUCCEEDED', completed_at = NOW(), updated_at = NOW() WHERE job_id = %s",
                        (item_id,),
                    )
                counts = self.get_counts(cur)
            conn.commit()
        return {"status": "OK", "event_id": event_id, "revision_no": next_rev_no, "counts": counts}

    def reject_item(self, kind: str, item_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        reason = str(payload.get("reason") or "Rejeté / faux positif via dashboard admin").strip()
        operator = self.settings.operator_id or "diiblo"
        if kind == "review_case":
            from telegram_data.review import ReviewRepository
            repo = ReviewRepository(self.settings)
            expected_ver = int(payload.get("case_version") or 1)
            repo.decide(
                item_id,
                action="REJECT_CANDIDATE",
                operator_id=operator,
                reason=reason,
                expected_version=expected_ver,
            )
            with self._connect() as conn, conn.cursor() as cur:
                counts = self.get_counts(cur)
            return {"status": "OK", "counts": counts}
        if kind == "failed_job":
            with self._connect() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        UPDATE pipeline.processing_jobs
                        SET status = 'SUCCEEDED',
                            completed_at = NOW(),
                            last_error_code = 'MANUAL_DISMISSED',
                            last_error = %s,
                            updated_at = NOW()
                        WHERE job_id = %s AND stage = 'EXTRACT' AND status = 'FAILED'
                        RETURNING job_id
                        """,
                        (reason, item_id),
                    )
                    if cur.fetchone() is None:
                        raise KeyError(f"Échec IA introuvable : {item_id}")
                    counts = self.get_counts(cur)
                conn.commit()
            return {"status": "OK", "counts": counts}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE core.events SET status = 'SPLIT_ARCHIVED', updated_at = NOW() WHERE event_id = %s RETURNING event_id",
                    (item_id,),
                )
                if cur.fetchone() is None:
                    raise KeyError(f"Événement introuvable : {item_id}")
                cur.execute(
                    "UPDATE core.event_embeddings SET is_current = false WHERE event_id = %s AND is_current = true",
                    (item_id,),
                )
                counts = self.get_counts(cur)
            conn.commit()
        return {"status": "OK", "counts": counts}

    def restore_event(self, event_id: int) -> dict[str, Any]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE core.events SET status = 'ACTIVE', updated_at = NOW() WHERE event_id = %s AND status = 'SPLIT_ARCHIVED' RETURNING event_id",
                    (event_id,),
                )
                if cur.fetchone() is None:
                    raise KeyError(f"Événement archivé introuvable : {event_id}")
                cur.execute(
                    """
                    UPDATE core.event_embeddings
                    SET is_current = true
                    WHERE event_embedding_id = (
                        SELECT event_embedding_id
                        FROM core.event_embeddings
                        WHERE event_id = %s
                        ORDER BY revision_no DESC, event_embedding_id DESC
                        LIMIT 1
                    )
                    """,
                    (event_id,),
                )
                counts = self.get_counts(cur)
            conn.commit()
        return {"status": "OK", "event_id": event_id, "counts": counts}

    def publish_web_snapshot(self) -> dict[str, Any]:
        report = AnalyticsRepository(self.settings).export_all(self.export_dir)
        rec = report["reconciliation"]
        result: dict[str, Any] = {
            "status": "OK",
            "active_events_count": rec["active_events_count"],
            "geolocated_events_count": rec["geolocated_events_count"],
            "reconciliation_delta": rec["reconciliation_delta"],
        }
        account_id = os.environ.get("CLOUDFLARE_ACCOUNT_ID", "").strip()
        api_token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
        web_dist = Path(os.environ.get("TELEGRAM_DATA_WEB_DIST_DIR") or "/app/web_dist")
        if account_id and api_token and web_dist.is_dir():
            snapshot_bytes = (self.export_dir / "web_snapshot.json").read_bytes()
            result["public_url"] = deploy_directory(
                web_dist,
                account_id=account_id,
                api_token=api_token,
                extra_files={"/data/web_snapshot.json": snapshot_bytes},
            )
        return result


def make_admin_handler(
    store: AdminStore,
    static_dir: Path,
    pipeline: PipelineController | None = None,
) -> type[BaseHTTPRequestHandler]:
    resolved_static = static_dir.resolve()
    controller = pipeline or PipelineController(store.settings, export_dir=store.export_dir)

    class AdminHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, payload: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 2_000_000:
                raise ValueError("Corps de requête trop volumineux.")
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                if path == "/healthz":
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b"ok\n")
                    return
                if path == "/api/meta":
                    self._send_json(store.get_meta())
                    return
                if path == "/api/pipeline/status":
                    self._send_json(controller.get_status())
                    return
                if path == "/api/pipeline/logs":
                    qs = parse_qs(parsed.query)
                    self._send_json(
                        controller.get_logs(
                            level=(qs.get("level") or ["ALL"])[0],
                            stage=(qs.get("stage") or ["ALL"])[0],
                            query=(qs.get("q") or [""])[0],
                            limit=int((qs.get("limit") or ["200"])[0]),
                        )
                    )
                    return
                if path == "/api/pipeline/logs/export":
                    data = controller.export_logs_jsonl()
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                    self.send_header("Content-Disposition", 'attachment; filename="pipeline-logs.jsonl"')
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if path == "/api/items":
                    qs = parse_qs(parsed.query)
                    tab = (qs.get("tab") or ["pending"])[0]
                    q = (qs.get("q") or [""])[0]
                    region = (qs.get("region") or [""])[0]
                    event_type = (qs.get("event_type") or [""])[0]
                    geo_issue = (qs.get("geo_issue") or ["0"])[0].lower() in {"1", "true", "yes"}
                    limit = int((qs.get("limit") or ["50"])[0])
                    offset = int((qs.get("offset") or ["0"])[0])
                    self._send_json(
                        store.list_items(
                            tab=tab,
                            query=q,
                            region=region,
                            event_type=event_type,
                            geo_issue=geo_issue,
                            limit=limit,
                            offset=offset,
                        )
                    )
                    return
                parts = [p for p in path.split("/") if p]
                if len(parts) == 4 and parts[0] == "api" and parts[1] == "items" and parts[2] in {"review_case", "event", "failed_job"}:
                    self._send_json(store.get_item(parts[2], int(parts[3])))
                    return
            except KeyError as err:
                self._send_json({"status": "ERROR", "error": str(err)}, HTTPStatus.NOT_FOUND)
                return
            except (ValueError, psycopg.Error) as err:
                self._send_json({"status": "ERROR", "error": str(err)}, HTTPStatus.BAD_REQUEST)
                return

            # Fichiers statiques SPA
            rel = path.lstrip("/") or "index.html"
            candidate = (resolved_static / rel).resolve()
            if not candidate.is_relative_to(resolved_static) or not candidate.is_file():
                candidate = resolved_static / "index.html"
            if not candidate.is_file():
                self._send_json({"status": "ERROR", "error": "Frontend admin non compilé."}, HTTPStatus.NOT_FOUND)
                return
            data = candidate.read_bytes()
            ctype = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache" if candidate.name == "index.html" else "public, max-age=31536000, immutable")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            parts = [p for p in parsed.path.split("/") if p]
            try:
                body = self._read_json()
                if parsed.path == "/api/publish":
                    self._send_json(store.publish_web_snapshot())
                    return
                if parsed.path == "/api/pipeline/action":
                    self._send_json(controller.handle_action(body))
                    return
                if parsed.path == "/api/pipeline/logs/clear":
                    self._send_json(controller.clear_logs())
                    return
                if len(parts) == 5 and parts[0] == "api" and parts[1] == "items" and parts[2] in {"review_case", "event", "failed_job"}:
                    item_id = int(parts[3])
                    if parts[4] == "save":
                        self._send_json(store.save_item(parts[2], item_id, body))
                        return
                    if parts[4] == "reject":
                        self._send_json(store.reject_item(parts[2], item_id, body))
                        return
                    if parts[4] == "restore" and parts[2] == "event":
                        self._send_json(store.restore_event(item_id))
                        return
                self._send_json({"status": "ERROR", "error": "Route inconnue."}, HTTPStatus.NOT_FOUND)
            except KeyError as err:
                self._send_json({"status": "ERROR", "error": str(err)}, HTTPStatus.NOT_FOUND)
            except (ValueError, json.JSONDecodeError, psycopg.Error) as err:
                self._send_json({"status": "ERROR", "error": str(err)}, HTTPStatus.BAD_REQUEST)
            except RuntimeError as err:
                self._send_json({"status": "ERROR", "error": str(err)}, HTTPStatus.BAD_GATEWAY)

    return AdminHandler


def run_admin_server(
    settings: Settings,
    *,
    host: str = "0.0.0.0",
    port: int = 8081,
    static_dir: Path = Path("/app/admin_dist"),
    export_dir: Path = Path("/app/data/output/web"),
) -> None:
    store = AdminStore(settings, export_dir=export_dir)
    server = ThreadingHTTPServer((host, port), make_admin_handler(store, static_dir))
    print(f"Admin Fact-Checking actif sur http://{host}:{port}", flush=True)
    server.serve_forever()
