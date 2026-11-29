"""Signatures versionnées, fournisseur d’embeddings Ollama, espaces vectoriels et recherche pgvector (Gate 7)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from hashlib import sha256
import json
import math
from math import ceil
import re
from time import perf_counter
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import NAMESPACE_URL, UUID, uuid5

from telegram_data import __version__
from telegram_data.ingestion import normalize_text
from telegram_data.jobs import JobQueue, ProcessingRunSpec, canonical_sha256, ensure_utc
from telegram_data.settings import Settings


SIGNATURE_VERSION = "sig-v1"
SIGNATURE_VERSION_V2_NO_ANCHORS = "sig-v2-no-anchors"
SUPPORTED_SIGNATURE_VERSIONS = (SIGNATURE_VERSION, SIGNATURE_VERSION_V2_NO_ANCHORS)
PROVIDER_VERSION = "ollama-embed-v1"
DEFAULT_METRIC = "cosine"
DEFAULT_NORMALIZATION = "l2_unit"
DEFAULT_TRUNCATION_POLICY = "truncate_false"
DEFAULT_API_ENDPOINT = "/api/embed"


class EmbeddingError(ValueError):
    """Erreur de génération de signature, d’appel Ollama /api/embed ou de recherche pgvector."""

    def __init__(self, message: str, *, error_code: str = "EMBEDDING_ERROR", retryable: bool = True):
        super().__init__(message)
        self.error_code = error_code
        self.retryable = retryable


@dataclass(frozen=True)
class CandidateSignature:
    signature_version: str
    signature_text: str
    signature_hash: str


@dataclass(frozen=True)
class EmbeddingSpecRecord:
    embedding_spec_id: int
    spec_hash: str
    model_id: str
    model_digest: str
    dimensions: int
    metric: str
    normalization: str
    signature_version: str
    truncation_policy: str
    api_endpoint: str
    provider_version: str


@dataclass(frozen=True)
class EmbeddingGenerationResult:
    model_id: str
    model_digest: str
    dimensions: int
    vector: list[float]
    latency_ms: int


@dataclass(frozen=True)
class NeighborCandidate:
    event_id: int
    canonical_event_uid: str
    event_type: str
    event_subtype: str | None
    event_date: str | None
    temporal_precision: str
    region: str | None
    city: str | None
    neighborhood: str | None
    location_precision: str
    factual_summary: str
    embedding_spec_id: int
    signature_version: str
    signature_hash: str
    cosine_distance: float
    cosine_similarity: float
    recall_mode: str


def build_candidate_signature(
    normalized_json: dict,
    *,
    signature_version: str = SIGNATURE_VERSION,
) -> CandidateSignature:
    """Construit la signature textuelle déterministe et versionnée d’un candidat ou d’un événement.

    Règles (Spécification données V4.4 §8.1 et CDC technique §8.3) :
    - Ordre fixe et versionné des composants :
      1. version de recette
      2. catégorie / sous-type
      3. date et heure normalisées avec leur précision réelle (sans date brute bruitée)
      4. lieu normalisé avec sa précision réelle
      5. tags contextuels triés et arme éventuelle
      6. circonstances distinctives sourcées (citations non limitées aux compteurs de bilan) + résumé factuel nettoyé.
    - Les bilans chiffrés (death_count, injured_count, etc.) ne sont PAS injectés comme compteurs dans la signature
      afin qu’une évolution de bilan ("2 morts" -> "3 morts") ne masque pas l’identité du fait.
    """
    if signature_version not in SUPPORTED_SIGNATURE_VERSIONS:
        raise EmbeddingError(
            f"Version de recette de signature non prise en charge : {signature_version}",
            error_code="UNSUPPORTED_SIGNATURE_VERSION",
            retryable=False,
        )
    if not isinstance(normalized_json, dict):
        raise EmbeddingError(
            "normalized_json doit être un objet JSON valide.",
            error_code="INVALID_NORMALIZED_CANDIDATE",
            retryable=False,
        )

    event_type = str(normalized_json.get("event_type") or "").strip()
    if not event_type:
        raise EmbeddingError(
            "event_type manquant dans normalized_json pour la signature.",
            error_code="MISSING_EVENT_TYPE",
            retryable=False,
        )
    event_subtype = str(normalized_json.get("event_subtype") or "NONE").strip() or "NONE"

    temporal_precision = str(normalized_json.get("temporal_precision") or "UNKNOWN").strip()
    event_date = str(normalized_json.get("event_date") or "UNKNOWN").strip()
    event_time = str(normalized_json.get("event_time") or "UNKNOWN").strip()

    loc = normalized_json.get("location") if isinstance(normalized_json.get("location"), dict) else {}
    location_precision = str(loc.get("location_precision") or normalized_json.get("location_precision") or "UNKNOWN").strip()
    country = str(loc.get("country") or normalized_json.get("country") or "UNKNOWN").strip()
    region = str(loc.get("region") or normalized_json.get("region") or "UNKNOWN").strip()
    department = str(loc.get("department") or normalized_json.get("department") or "UNKNOWN").strip()
    city = str(loc.get("city") or normalized_json.get("city") or "UNKNOWN").strip()
    neighborhood = str(loc.get("neighborhood") or normalized_json.get("neighborhood") or "UNKNOWN").strip()
    locality = str(loc.get("locality") or normalized_json.get("locality") or "UNKNOWN").strip()

    raw_tags = normalized_json.get("context_tags")
    tags = sorted({str(t).strip() for t in raw_tags if str(t).strip()}) if isinstance(raw_tags, list) else []
    tags_str = ",".join(tags) if tags else "NONE"

    weapon_raw = normalize_text(str(normalized_json.get("weapon_raw") or "")).strip()
    weapon_str = weapon_raw if weapon_raw else "NONE"

    # Extraire les citations distinctives en excluant les citations purement dédiées aux compteurs impact.*
    evidence_items = normalized_json.get("evidence")
    distinctive_quotes: list[str] = []
    if isinstance(evidence_items, list):
        for item in evidence_items:
            if not isinstance(item, dict):
                continue
            field_name = str(item.get("field") or "")
            if field_name.startswith("impact."):
                continue
            q = normalize_text(str(item.get("quote") or "")).strip()
            if q and q not in distinctive_quotes:
                distinctive_quotes.append(q)
    anchors_str = (
        "NONE"
        if signature_version == SIGNATURE_VERSION_V2_NO_ANCHORS
        else (" ; ".join(distinctive_quotes[:8]) if distinctive_quotes else "NONE")
    )

    summary_raw = normalize_text(str(normalized_json.get("factual_summary") or "")).strip()
    if not summary_raw:
        raise EmbeddingError(
            "factual_summary manquant pour la construction de la signature.",
            error_code="MISSING_FACTUAL_SUMMARY",
            retryable=False,
        )
    # Neutraliser les nombres isolés de bilans dans le résumé pour stabiliser le vecteur lors des mises à jour
    summary_clean = re.sub(
        r"\b([0-9]+|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix)\s+"
        r"(morts?|décès|deces|tués?|tues?|blessés?|blesses?|disparus?|interpellés?|arrêtés?|otage[s]?)\b",
        r"[\2]",
        summary_raw,
        flags=re.IGNORECASE,
    )
    summary_clean = re.sub(r"\s+", " ", summary_clean).strip()

    lines = [
        f"signature_version: {signature_version}",
        f"category: {event_type} / {event_subtype}",
        f"time: precision={temporal_precision} | date={event_date} | hour={event_time}",
        (
            f"location: precision={location_precision} | country={country} | region={region} | "
            f"department={department} | city={city} | neighborhood={neighborhood} | locality={locality}"
        ),
        f"context: tags={tags_str} | weapon={weapon_str}",
        f"anchors: {anchors_str}",
        f"summary: {summary_clean}",
    ]
    signature_text = "\n".join(lines)
    signature_hash = sha256(signature_text.encode("utf-8")).hexdigest()
    return CandidateSignature(
        signature_version=signature_version,
        signature_text=signature_text,
        signature_hash=signature_hash,
    )


def compute_embedding_spec_hash(
    *,
    model_id: str,
    model_digest: str,
    dimensions: int,
    signature_version: str = SIGNATURE_VERSION,
    metric: str = DEFAULT_METRIC,
    normalization: str = DEFAULT_NORMALIZATION,
    truncation_policy: str = DEFAULT_TRUNCATION_POLICY,
    api_endpoint: str = DEFAULT_API_ENDPOINT,
    provider_version: str = PROVIDER_VERSION,
) -> str:
    if not model_id.strip() or not model_digest.strip():
        raise EmbeddingError("model_id et model_digest sont obligatoires pour identifier un espace vectoriel.")
    if type(dimensions) is not int or not 1 <= dimensions <= 16000:
        raise EmbeddingError("dimensions doit être un entier compris entre 1 et 16000.")
    return canonical_sha256({
        "api_endpoint": api_endpoint.strip(),
        "dimensions": dimensions,
        "metric": metric.strip(),
        "model_digest": model_digest.strip(),
        "model_id": model_id.strip(),
        "normalization": normalization.strip(),
        "provider_version": provider_version.strip(),
        "signature_version": signature_version.strip(),
        "truncation_policy": truncation_policy.strip(),
    })


def normalize_l2_vector(raw_vector: object) -> list[float]:
    if not isinstance(raw_vector, list) or not 1 <= len(raw_vector) <= 16000:
        raise EmbeddingError(
            "Dimension de vecteur absente ou hors bornes (1..16000).",
            error_code="INVALID_VECTOR_DIMENSIONS",
            retryable=False,
        )
    cleaned: list[float] = []
    for item in raw_vector:
        if type(item) not in (int, float) or not math.isfinite(item):
            raise EmbeddingError(
                "Composante vectorielle non numérique ou non finie.",
                error_code="NON_FINITE_VECTOR_COMPONENT",
                retryable=False,
            )
        cleaned.append(float(item))
    norm = math.hypot(*cleaned)
    if not math.isfinite(norm) or norm <= 0.0:
        raise EmbeddingError(
            "Vecteur de norme nulle ou invalide refusé.",
            error_code="ZERO_NORM_VECTOR",
            retryable=False,
        )
    return [val / norm for val in cleaned]


class OllamaEmbeddingProvider:
    """Fournisseur d’embeddings locaux via Ollama /api/embed, sans appel sous transaction SQL ouverte."""

    def __init__(
        self,
        settings: Settings,
        *,
        timeout: float = 120.0,
        signature_version: str = SIGNATURE_VERSION,
    ):
        self.settings = settings
        self.timeout = timeout
        self.signature_version = signature_version
        self._cached_digest: str | None = None

    def _request_json(self, path: str, payload: dict | None = None) -> dict:
        request = Request(
            self.settings.ollama_base_url + path,
            data=None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with build_opener(ProxyHandler({})).open(request, timeout=self.timeout) as response:
                body = response.read(8_388_609)
            if len(body) > 8_388_608:
                raise EmbeddingError(
                    "Réponse Ollama /api/embed trop volumineuse.",
                    error_code="OLLAMA_RESPONSE_TOO_LARGE",
                    retryable=False,
                )
            parsed = json.loads(body)
            if not isinstance(parsed, dict):
                raise EmbeddingError(
                    "Objet JSON Ollama attendu.",
                    error_code="OLLAMA_INVALID_JSON",
                    retryable=True,
                )
            return parsed
        except (OSError, URLError):
            raise EmbeddingError(
                f"Appel Ollama impossible sur {path}.",
                error_code="OLLAMA_UNREACHABLE",
                retryable=True,
            ) from None
        except (ValueError, UnicodeError) as error:
            if isinstance(error, EmbeddingError):
                raise
            raise EmbeddingError(
                "Réponse JSON Ollama invalide.",
                error_code="OLLAMA_INVALID_JSON",
                retryable=True,
            ) from None

    def fetch_model_digest(self) -> str:
        if self._cached_digest is not None:
            return self._cached_digest
        payload = self._request_json("/api/tags")
        models = payload.get("models")
        if not isinstance(models, list):
            raise EmbeddingError(
                "Liste de modèles Ollama /api/tags invalide.",
                error_code="OLLAMA_TAGS_INVALID",
                retryable=True,
            )
        for item in models:
            if isinstance(item, dict) and item.get("name") == self.settings.embedding_model:
                digest = item.get("digest")
                if isinstance(digest, str) and digest.strip():
                    self._cached_digest = digest.strip()
                    return self._cached_digest
        raise EmbeddingError(
            f"Modèle d’embeddings absent ou sans digest dans Ollama : {self.settings.embedding_model}",
            error_code="EMBEDDING_MODEL_MISSING",
            retryable=False,
        )

    def embed_texts(self, texts: list[str] | tuple[str, ...]) -> tuple[list[list[float]], str, int]:
        if not texts or any(not isinstance(t, str) or not t.strip() for t in texts):
            raise EmbeddingError(
                "Les textes soumis à /api/embed doivent être des chaînes non vides.",
                error_code="EMPTY_EMBEDDING_INPUT",
                retryable=False,
            )
        digest = self.fetch_model_digest()
        items = list(texts)
        chunk_size = max(1, int(getattr(self.settings, "batch_size", 20) or 20))
        normalized_vectors: list[list[float]] = []
        expected_dim: int | None = None
        start = perf_counter()
        for offset in range(0, len(items), chunk_size):
            batch = items[offset : offset + chunk_size]
            is_last = (offset + chunk_size) >= len(items)
            response = self._request_json(
                DEFAULT_API_ENDPOINT,
                {
                    "model": self.settings.embedding_model,
                    "input": batch,
                    "truncate": False,
                    "keep_alive": 0 if is_last else "2m",
                },
            )
            if response.get("model") != self.settings.embedding_model:
                raise EmbeddingError(
                    "Modèle d’embeddings retourné par Ollama différent du modèle demandé.",
                    error_code="OLLAMA_MODEL_MISMATCH",
                    retryable=False,
                )
            raw_vectors = response.get("embeddings")
            if not isinstance(raw_vectors, list) or len(raw_vectors) != len(batch):
                raise EmbeddingError(
                    "Nombre de vecteurs retournés par Ollama incohérent.",
                    error_code="OLLAMA_VECTOR_COUNT_MISMATCH",
                    retryable=True,
                )
            for vec in raw_vectors:
                unit_vec = normalize_l2_vector(vec)
                if expected_dim is None:
                    expected_dim = len(unit_vec)
                elif len(unit_vec) != expected_dim:
                    raise EmbeddingError(
                        "Dimensions incohérentes au sein du même lot d’embeddings.",
                        error_code="INCONSISTENT_BATCH_DIMENSIONS",
                        retryable=False,
                    )
                normalized_vectors.append(unit_vec)
        elapsed_ms = max(1, int(round((perf_counter() - start) * 1000)))
        return normalized_vectors, digest, elapsed_ms

    def embed_signature(self, signature: CandidateSignature) -> EmbeddingGenerationResult:
        vectors, digest, elapsed_ms = self.embed_texts([signature.signature_text])
        vec = vectors[0]
        return EmbeddingGenerationResult(
            model_id=self.settings.embedding_model,
            model_digest=digest,
            dimensions=len(vec),
            vector=vec,
            latency_ms=elapsed_ms,
        )


def serialize_pgvector(vector: list[float]) -> str:
    norm_vec = normalize_l2_vector(vector)
    return json.dumps(norm_vec, allow_nan=False, separators=(",", ":"))


class EmbeddingRepository:
    """Gestion transactionnelle des espaces vectoriels, vecteurs versionnés et recherches pgvector (Gate 7)."""

    def __init__(self, settings: Settings, *, timeout: float = 5.0):
        if settings.database_url is None:
            raise EmbeddingError("DATABASE_URL nécessaire pour le référentiel d’embeddings.", retryable=False)
        self.settings = settings
        self.timeout = timeout

    def _connect(self):
        import psycopg
        return psycopg.connect(
            self.settings.database_url,
            connect_timeout=ceil(self.timeout),
            autocommit=True,
        )

    @staticmethod
    def _require_tables(connection) -> None:
        row = connection.execute(
            "SELECT to_regclass('staging.embedding_specs'), "
            "to_regclass('staging.event_candidate_embeddings'), "
            "to_regclass('core.events'), "
            "to_regclass('core.event_embeddings')"
        ).fetchone()
        if not row or any(item is None for item in row):
            raise EmbeddingError(
                "Tables du Gate 7 absentes ; appliquer les migrations (telegram-data migrate apply).",
                error_code="MIGRATIONS_MISSING",
                retryable=False,
            )

    def ensure_embedding_spec(
        self,
        *,
        model_id: str,
        model_digest: str,
        dimensions: int,
        signature_version: str = SIGNATURE_VERSION,
        metric: str = DEFAULT_METRIC,
        normalization: str = DEFAULT_NORMALIZATION,
        truncation_policy: str = DEFAULT_TRUNCATION_POLICY,
        api_endpoint: str = DEFAULT_API_ENDPOINT,
        provider_version: str = PROVIDER_VERSION,
    ) -> EmbeddingSpecRecord:
        spec_hash = compute_embedding_spec_hash(
            model_id=model_id,
            model_digest=model_digest,
            dimensions=dimensions,
            signature_version=signature_version,
            metric=metric,
            normalization=normalization,
            truncation_policy=truncation_policy,
            api_endpoint=api_endpoint,
            provider_version=provider_version,
        )
        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = connection.execute(
                        "INSERT INTO staging.embedding_specs ("
                        "spec_hash, model_id, model_digest, dimensions, metric, "
                        "normalization, signature_version, truncation_policy, api_endpoint, provider_version"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (spec_hash) DO UPDATE "
                        "SET spec_hash = EXCLUDED.spec_hash "
                        "RETURNING embedding_spec_id, spec_hash, model_id, model_digest, dimensions, "
                        "metric, normalization, signature_version, truncation_policy, api_endpoint, provider_version",
                        (
                            spec_hash,
                            model_id.strip(),
                            model_digest.strip(),
                            dimensions,
                            metric.strip(),
                            normalization.strip(),
                            signature_version.strip(),
                            truncation_policy.strip(),
                            api_endpoint.strip(),
                            provider_version.strip(),
                        ),
                    ).fetchone()
                    return EmbeddingSpecRecord(
                        embedding_spec_id=int(row[0]),
                        spec_hash=str(row[1]),
                        model_id=str(row[2]),
                        model_digest=str(row[3]),
                        dimensions=int(row[4]),
                        metric=str(row[5]),
                        normalization=str(row[6]),
                        signature_version=str(row[7]),
                        truncation_policy=str(row[8]),
                        api_endpoint=str(row[9]),
                        provider_version=str(row[10]),
                    )
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def store_candidate_embedding(
        self,
        *,
        candidate_id: int,
        processing_run_id: str | UUID,
        spec: EmbeddingSpecRecord,
        signature: CandidateSignature,
        vector: list[float],
        latency_ms: int | None = None,
        now: datetime | None = None,
    ) -> dict:
        if len(vector) != spec.dimensions:
            raise EmbeddingError(
                f"Dimension du vecteur ({len(vector)}) incompatible avec embedding_spec_id={spec.embedding_spec_id} ({spec.dimensions}).",
                error_code="DIMENSION_SPEC_MISMATCH",
                retryable=False,
            )
        if signature.signature_version != spec.signature_version:
            raise EmbeddingError(
                "La version de signature du candidat ne correspond pas à celle de l’espace vectoriel.",
                error_code="SIGNATURE_VERSION_SPEC_MISMATCH",
                retryable=False,
            )
        serialized = serialize_pgvector(vector)
        current_time = ensure_utc(now)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    row = connection.execute(
                        "INSERT INTO staging.event_candidate_embeddings ("
                        "candidate_id, processing_run_id, embedding_spec_id, signature_version, "
                        "signature_hash, signature_text, dimensions, embedding, latency_ms, created_at"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s, %s) "
                        "ON CONFLICT (candidate_id, embedding_spec_id, signature_hash) DO UPDATE "
                        "SET latency_ms = COALESCE(staging.event_candidate_embeddings.latency_ms, EXCLUDED.latency_ms) "
                        "RETURNING candidate_embedding_id",
                        (
                            candidate_id,
                            str(processing_run_id),
                            spec.embedding_spec_id,
                            signature.signature_version,
                            signature.signature_hash,
                            signature.signature_text,
                            spec.dimensions,
                            serialized,
                            latency_ms,
                            current_time,
                        ),
                    ).fetchone()
                    return {
                        "candidate_embedding_id": int(row[0]),
                        "candidate_id": candidate_id,
                        "embedding_spec_id": spec.embedding_spec_id,
                        "spec_hash": spec.spec_hash,
                        "model_id": spec.model_id,
                        "model_digest": spec.model_digest,
                        "dimensions": spec.dimensions,
                        "signature_version": signature.signature_version,
                        "signature_hash": signature.signature_hash,
                        "latency_ms": latency_ms,
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def register_canonical_event_with_embedding(
        self,
        *,
        processing_run_id: str | UUID,
        normalized_json: dict,
        spec: EmbeddingSpecRecord,
        vector: list[float],
        canonical_event_uid: UUID | str | None = None,
        revision_no: int = 1,
        now: datetime | None = None,
    ) -> dict:
        """Crée ou met à jour la représentation vectorielle d’une révision d’événement canonique dans core."""
        if len(vector) != spec.dimensions:
            raise EmbeddingError(
                f"Dimension du vecteur ({len(vector)}) incompatible avec embedding_spec_id={spec.embedding_spec_id} ({spec.dimensions}).",
                error_code="DIMENSION_SPEC_MISMATCH",
                retryable=False,
            )
        signature = build_candidate_signature(normalized_json, signature_version=spec.signature_version)
        serialized = serialize_pgvector(vector)
        current_time = ensure_utc(now)

        loc = normalized_json.get("location") if isinstance(normalized_json.get("location"), dict) else {}
        loc_precision = str(loc.get("location_precision") or "UNKNOWN")
        country = loc.get("country")
        region = loc.get("region")
        department = loc.get("department")
        city = loc.get("city")
        district = loc.get("district")
        neighborhood = loc.get("neighborhood")
        locality = loc.get("locality")
        geo_ref_version = str(loc.get("geo_ref_version") or "geo-v1")
        lat = loc.get("latitude")
        lon = loc.get("longitude")

        loc_key = canonical_sha256({
            "city": city,
            "country": country,
            "department": department,
            "district": district,
            "geo_ref_version": geo_ref_version,
            "latitude": lat,
            "location_precision": loc_precision,
            "locality": locality,
            "longitude": lon,
            "neighborhood": neighborhood,
            "region": region,
        })

        event_uid = (
            str(canonical_event_uid)
            if canonical_event_uid is not None
            else str(uuid5(NAMESPACE_URL, f"telegram-data:event:{signature.signature_hash}:{current_time.isoformat()}"))
        )
        ev_date_raw = normalized_json.get("event_date")
        ev_date = date.fromisoformat(ev_date_raw) if isinstance(ev_date_raw, str) and ev_date_raw else None
        ev_time_raw = normalized_json.get("event_time")
        ev_time = time.fromisoformat(ev_time_raw) if isinstance(ev_time_raw, str) and ev_time_raw else None

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                with connection.transaction():
                    loc_row = connection.execute(
                        "INSERT INTO core.locations ("
                        "location_key, country, region, department, city, district, neighborhood, "
                        "locality, location_precision, geo_ref_version, latitude, longitude, geom, created_at"
                        ") VALUES ("
                        "%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, "
                        "CASE WHEN %s::double precision IS NOT NULL AND %s::double precision IS NOT NULL "
                        "THEN ST_SetSRID(ST_MakePoint(%s::double precision, %s::double precision), 4326) ELSE NULL END, "
                        "%s"
                        ") ON CONFLICT (location_key) DO UPDATE "
                        "SET location_key = EXCLUDED.location_key "
                        "RETURNING location_id",
                        (
                            loc_key, country, region, department, city, district, neighborhood,
                            locality, loc_precision, geo_ref_version, lat, lon,
                            lon, lat, lon, lat,
                            current_time,
                        ),
                    ).fetchone()
                    location_id = int(loc_row[0])

                    ev_row = connection.execute(
                        "INSERT INTO core.events ("
                        "canonical_event_uid, event_type, event_subtype, event_date, event_time, "
                        "temporal_precision, location_id, country, region, city, neighborhood, locality, "
                        "location_precision, factual_summary, context_tags, weapon_raw, "
                        "current_revision_no, created_by_run_id, created_at, updated_at"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s) "
                        "ON CONFLICT (canonical_event_uid) DO UPDATE "
                        "SET current_revision_no = EXCLUDED.current_revision_no, "
                        "updated_at = EXCLUDED.updated_at "
                        "RETURNING event_id",
                        (
                            event_uid,
                            str(normalized_json["event_type"]),
                            normalized_json.get("event_subtype"),
                            ev_date,
                            ev_time,
                            str(normalized_json.get("temporal_precision") or "UNKNOWN"),
                            location_id,
                            country,
                            region,
                            city,
                            neighborhood,
                            locality,
                            loc_precision,
                            str(normalized_json["factual_summary"]),
                            json.dumps(normalized_json.get("context_tags") or [], ensure_ascii=False),
                            normalized_json.get("weapon_raw"),
                            revision_no,
                            str(processing_run_id),
                            current_time,
                            current_time,
                        ),
                    ).fetchone()
                    event_id = int(ev_row[0])

                    # Désactiver l’indicateur is_current uniquement dans le MÊME embedding_spec_id
                    # lorsque une nouvelle révision est enregistrée, tout en conservant les anciens vecteurs.
                    connection.execute(
                        "UPDATE core.event_embeddings "
                        "SET is_current = false "
                        "WHERE event_id = %s AND embedding_spec_id = %s AND revision_no <> %s",
                        (event_id, spec.embedding_spec_id, revision_no),
                    )
                    emb_row = connection.execute(
                        "INSERT INTO core.event_embeddings ("
                        "event_id, revision_no, embedding_spec_id, signature_version, "
                        "signature_hash, signature_text, dimensions, embedding, is_current, created_at"
                        ") VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, true, %s) "
                        "ON CONFLICT (event_id, revision_no, embedding_spec_id, signature_hash) DO UPDATE "
                        "SET is_current = true "
                        "RETURNING event_embedding_id",
                        (
                            event_id,
                            revision_no,
                            spec.embedding_spec_id,
                            signature.signature_version,
                            signature.signature_hash,
                            signature.signature_text,
                            spec.dimensions,
                            serialized,
                            current_time,
                        ),
                    ).fetchone()
                    return {
                        "event_id": event_id,
                        "canonical_event_uid": event_uid,
                        "event_embedding_id": int(emb_row[0]),
                        "embedding_spec_id": spec.embedding_spec_id,
                        "signature_hash": signature.signature_hash,
                    }
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    def search_canonical_neighbors(
        self,
        *,
        candidate_normalized_json: dict,
        query_vector: list[float],
        spec: EmbeddingSpecRecord,
        top_k: int = 5,
        temporal_window_days: int = 7,
    ) -> list[NeighborCandidate]:
        """Recherche exacte pgvector des voisins canoniques dans le même espace vectoriel (embedding_spec_id).

        Règles métier (CDC technique §8.3-8.4 et Spécification données V4.4 §8.1-8.2) :
        1. Ne compare JAMAIS des vecteurs appartenant à un autre `embedding_spec_id`.
        2. Lorsque la date (`EXACT`/`DAY`) ET le lieu (`CITY`/`NEIGHBORHOOD`/`REGION`) du candidat sont connus,
           le mode standard applique une fenêtre temporelle compatible (±`temporal_window_days` ou événements dont
           la date est inconnue/approximative) et une compatibilité géographique (même région/ville ou événements
           dont la région/ville est inconnue).
        3. Voie de rappel élargie (`EXPANDED_RECALL`) : lorsque la date ou le lieu du candidat est inconnu,
           aucun voisin n’est éliminé par le filtre manquant, et la fenêtre de rappel `top_k` est élargie
           (au moins `max(top_k, 10)`).
        """
        if type(top_k) is not int or not 1 <= top_k <= 50:
            raise EmbeddingError("top_k doit être un entier compris entre 1 et 50.", retryable=False)
        if len(query_vector) != spec.dimensions:
            raise EmbeddingError(
                f"Dimension du vecteur requête ({len(query_vector)}) incompatible avec embedding_spec_id={spec.embedding_spec_id} ({spec.dimensions}).",
                error_code="QUERY_DIMENSION_MISMATCH",
                retryable=False,
            )

        serialized_query = serialize_pgvector(query_vector)
        temporal_precision = str(candidate_normalized_json.get("temporal_precision") or "UNKNOWN")
        ev_date_raw = candidate_normalized_json.get("event_date")
        candidate_date = (
            date.fromisoformat(ev_date_raw)
            if isinstance(ev_date_raw, str) and ev_date_raw and temporal_precision in {"EXACT", "DAY"}
            else None
        )

        loc = candidate_normalized_json.get("location") if isinstance(candidate_normalized_json.get("location"), dict) else {}
        loc_precision = str(loc.get("location_precision") or "UNKNOWN")
        candidate_region = loc.get("region") if loc_precision in {"NEIGHBORHOOD", "CITY", "REGION"} else None

        has_strict_date = candidate_date is not None
        has_strict_region = bool(candidate_region)
        recall_mode = "STANDARD" if (has_strict_date and has_strict_region) else "EXPANDED_UNKNOWN_DATE_OR_LOCATION"
        effective_limit = top_k if recall_mode == "STANDARD" else max(top_k, 10)

        import psycopg
        try:
            with self._connect() as connection:
                self._require_tables(connection)
                rows = connection.execute(
                    "SELECT "
                    "e.event_id, e.canonical_event_uid, e.event_type, e.event_subtype, "
                    "e.event_date, e.temporal_precision, e.region, e.city, e.neighborhood, "
                    "e.location_precision, e.factual_summary, "
                    "ee.embedding_spec_id, ee.signature_version, ee.signature_hash, "
                    "(ee.embedding <=> %s::vector) AS cosine_distance "
                    "FROM core.event_embeddings ee "
                    "JOIN core.events e ON e.event_id = ee.event_id "
                    "WHERE ee.embedding_spec_id = %s "
                    "  AND ee.is_current = true "
                    "  AND e.status = 'ACTIVE' "
                    "  AND (%s::date IS NULL OR e.event_date IS NULL OR e.temporal_precision NOT IN ('EXACT', 'DAY') "
                    "       OR abs(e.event_date - %s::date) <= %s) "
                    "  AND (%s::text IS NULL OR e.region IS NULL OR e.location_precision NOT IN ('NEIGHBORHOOD', 'CITY', 'REGION') "
                    "       OR e.region = %s::text) "
                    "ORDER BY ee.embedding <=> %s::vector ASC, e.event_id ASC "
                    "LIMIT %s",
                    (
                        serialized_query,
                        spec.embedding_spec_id,
                        candidate_date,
                        candidate_date,
                        temporal_window_days,
                        candidate_region,
                        candidate_region,
                        serialized_query,
                        effective_limit,
                    ),
                ).fetchall()

                neighbors: list[NeighborCandidate] = []
                for row in rows:
                    dist = float(row[14])
                    sim = round(max(-1.0, min(1.0, 1.0 - dist)), 6)
                    neighbors.append(
                        NeighborCandidate(
                            event_id=int(row[0]),
                            canonical_event_uid=str(row[1]),
                            event_type=str(row[2]),
                            event_subtype=str(row[3]) if row[3] is not None else None,
                            event_date=row[4].isoformat() if row[4] is not None else None,
                            temporal_precision=str(row[5]),
                            region=str(row[6]) if row[6] is not None else None,
                            city=str(row[7]) if row[7] is not None else None,
                            neighborhood=str(row[8]) if row[8] is not None else None,
                            location_precision=str(row[9]),
                            factual_summary=str(row[10]),
                            embedding_spec_id=int(row[11]),
                            signature_version=str(row[12]),
                            signature_hash=str(row[13]),
                            cosine_distance=round(dist, 6),
                            cosine_similarity=sim,
                            recall_mode=recall_mode,
                        )
                    )
                return neighbors
        except psycopg.Error as error:
            raise self._wrap_pg_error(error) from None

    @staticmethod
    def _wrap_pg_error(error) -> EmbeddingError:
        code = error.sqlstate if getattr(error, "sqlstate", None) and re.fullmatch(r"[A-Z0-9]{5}", error.sqlstate) else "inconnu"
        return EmbeddingError(
            f"Échec PostgreSQL dans le module d’embeddings (SQLSTATE {code}).",
            error_code=f"PG_{code}",
            retryable=False,
        )


def process_next_embed_job(
    settings: Settings,
    queue: JobQueue,
    provider: OllamaEmbeddingProvider,
    repository: EmbeddingRepository,
    run_spec: ProcessingRunSpec,
    *,
    worker_id: str = "embed-worker-1",
    lease_seconds: float = 180.0,
    now: datetime | None = None,
) -> dict | None:
    """Réserve un job EMBED, génère la signature et l’embedding hors transaction SQL, puis persiste et crée MATCH."""
    claimed = queue.claim_next_job(
        worker_id=worker_id,
        stages=("EMBED",),
        processing_run_id=str(run_spec.processing_run_id),
        lease_seconds=lease_seconds,
        now=now,
    )
    if claimed is None:
        return None

    import psycopg
    with psycopg.connect(settings.database_url, autocommit=True) as connection:
        row = connection.execute(
            "SELECT normalized_json, quality_status "
            "FROM staging.event_candidates WHERE candidate_id = %s",
            (claimed.candidate_id,),
        ).fetchone()

    if row is None or not isinstance(row[0], dict):
        return queue.fail_job(
            job_id=claimed.job_id,
            worker_id=worker_id,
            lease_token=claimed.lease_token,
            error_code="NORMALIZED_CANDIDATE_MISSING",
            error_detail="Candidat ou normalized_json introuvable pour l’étape EMBED.",
            retryable=False,
            now=now,
        )

    normalized_json, quality_status = row[0], str(row[1])
    if quality_status == "REJECTED":
        return queue.fail_job(
            job_id=claimed.job_id,
            worker_id=worker_id,
            lease_token=claimed.lease_token,
            error_code="REJECTED_CANDIDATE_CANNOT_EMBED",
            error_detail="Un candidat REJECTED ne doit pas être vectorisé.",
            retryable=False,
            now=now,
        )

    try:
        signature = build_candidate_signature(normalized_json, signature_version=provider.signature_version)
        generated = provider.embed_signature(signature)
        spec_record = repository.ensure_embedding_spec(
            model_id=generated.model_id,
            model_digest=generated.model_digest,
            dimensions=generated.dimensions,
            signature_version=signature.signature_version,
        )
        stored = repository.store_candidate_embedding(
            candidate_id=int(claimed.candidate_id),
            processing_run_id=claimed.processing_run_id,
            spec=spec_record,
            signature=signature,
            vector=generated.vector,
            latency_ms=generated.latency_ms,
            now=now,
        )
    except EmbeddingError as error:
        return queue.fail_job(
            job_id=claimed.job_id,
            worker_id=worker_id,
            lease_token=claimed.lease_token,
            error_code=error.error_code,
            error_detail=str(error),
            retryable=error.retryable,
            now=now,
        )

    return queue.complete_embed_job(
        job_id=claimed.job_id,
        worker_id=worker_id,
        lease_token=claimed.lease_token,
        run_spec=run_spec,
        embedding_metadata=stored,
        now=now,
    )


def evaluate_neighbor_recall(
    queries: list[dict],
    *,
    k_values: tuple[int, ...] = (1, 3, 5, 10),
) -> dict:
    """Calcule recall@k, taux d’échec et percentiles de latence sur un lot de requêtes évaluées.

    Chaque entrée de `queries` comporte :
    - `query_id`: identifiant de la paire ou du candidat
    - `expected_event_id`: identifiant de l’événement cible attendu
    - `retrieved_event_ids`: liste ordonnée des `event_id` retournés par `search_canonical_neighbors`
    - `latency_ms`: latence mesurée (optionnelle)
    - `failed`: booléen indiquant un échec technique (optionnel)
    """
    total = len(queries)
    if total == 0:
        raise EmbeddingError("Aucune requête fournie pour l’évaluation du rappel.", retryable=False)

    failures = sum(1 for q in queries if q.get("failed") is True)
    valid_queries = [q for q in queries if not q.get("failed")]
    valid_count = len(valid_queries)

    recall_at_k: dict[str, float] = {}
    for k in k_values:
        hits = 0
        for q in valid_queries:
            expected = q.get("expected_event_id")
            retrieved = q.get("retrieved_event_ids") or []
            if expected is not None and expected in retrieved[:k]:
                hits += 1
        recall_at_k[f"recall@{k}"] = round(hits / valid_count, 4) if valid_count > 0 else 0.0

    latencies = sorted(
        int(q["latency_ms"])
        for q in valid_queries
        if isinstance(q.get("latency_ms"), (int, float)) and q["latency_ms"] >= 0
    )
    if latencies:
        p50 = latencies[min(len(latencies) - 1, int(round(0.50 * (len(latencies) - 1))))]
        p95 = latencies[min(len(latencies) - 1, int(round(0.95 * (len(latencies) - 1))))]
        max_lat = latencies[-1]
    else:
        p50 = p95 = max_lat = 0

    return {
        "total_queries": total,
        "evaluated_queries": valid_count,
        "failure_count": failures,
        "failure_rate": round(failures / total, 4),
        "recall": recall_at_k,
        "latency_ms": {
            "p50": p50,
            "p95": p95,
            "max": max_lat,
        },
    }


def run_embedding_search_smoke(settings: Settings, *, timeout: float = 180.0) -> dict:
    """Vérifie en conditions réelles qwen3-embedding:4b + pgvector sur 3 faits synthétiques (dont une mise à jour de bilan)."""
    provider = OllamaEmbeddingProvider(settings, timeout=timeout)
    event_a = {
        "event_type": "ACCIDENT",
        "event_subtype": "ROAD",
        "event_date": "2026-03-10",
        "event_time": "08:00:00",
        "temporal_precision": "EXACT",
        "location": {
            "country": "Cameroun",
            "region": "Littoral",
            "department": "Wouri",
            "city": "Douala",
            "neighborhood": "Bonabéri",
            "locality": None,
            "location_precision": "NEIGHBORHOOD",
            "geo_ref_version": "geo-v1",
        },
        "context_tags": [],
        "weapon_raw": None,
        "evidence": [
            {"field": "event_type", "quote": "collision entre un camion et un bus"},
            {"field": "location.neighborhood_raw", "quote": "Bonabéri"},
        ],
        "factual_summary": "Collision entre un camion et un bus à Bonabéri (Douala) faisant 2 morts.",
    }
    event_a_update = {
        **event_a,
        "factual_summary": "Le bilan de la collision entre un camion et un bus à Bonabéri (Douala) passe à 3 morts.",
    }
    event_b_distinct = {
        "event_type": "DISASTER",
        "event_subtype": "FLOOD",
        "event_date": "2026-03-10",
        "event_time": None,
        "temporal_precision": "DAY",
        "location": {
            "country": "Cameroun",
            "region": "Extrême-Nord",
            "department": "Diamaré",
            "city": "Maroua",
            "neighborhood": None,
            "locality": None,
            "location_precision": "CITY",
            "geo_ref_version": "geo-v1",
        },
        "context_tags": [],
        "weapon_raw": None,
        "evidence": [
            {"field": "event_type", "quote": "inondation majeure"},
            {"field": "location.city_raw", "quote": "Maroua"},
        ],
        "factual_summary": "Une inondation majeure a détruit des habitations à Maroua.",
    }

    sig_a = build_candidate_signature(event_a)
    sig_a_upd = build_candidate_signature(event_a_update)
    sig_b = build_candidate_signature(event_b_distinct)

    vectors, digest, latency_ms = provider.embed_texts([
        sig_a.signature_text,
        sig_a_upd.signature_text,
        sig_b.signature_text,
    ])
    dim = len(vectors[0])
    sim_same_event_update = round(sum(x * y for x, y in zip(vectors[0], vectors[1])), 6)
    sim_distinct_event = round(sum(x * y for x, y in zip(vectors[0], vectors[2])), 6)
    if sim_same_event_update <= sim_distinct_event or sim_same_event_update < 0.85:
        raise EmbeddingError(
            f"Discrimination insuffisante sur le smoke test : sim_update={sim_same_event_update}, sim_distinct={sim_distinct_event}.",
            error_code="SMOKE_DISCRIMINATION_FAILED",
            retryable=False,
        )

    spec_hash = compute_embedding_spec_hash(
        model_id=settings.embedding_model,
        model_digest=digest,
        dimensions=dim,
        signature_version=SIGNATURE_VERSION,
    )
    return {
        "status": "OK",
        "embedding_model": settings.embedding_model,
        "model_digest": digest,
        "dimensions": dim,
        "signature_version": SIGNATURE_VERSION,
        "spec_hash": spec_hash,
        "same_event_update_cosine": sim_same_event_update,
        "distinct_event_cosine": sim_distinct_event,
        "latency_ms": latency_ms,
    }
