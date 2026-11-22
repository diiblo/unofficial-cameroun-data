"""Essais techniques reproductibles sur des textes synthétiques, sans corpus privé."""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import re
from time import perf_counter
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

from telegram_data.settings import Settings


SMOKE_VERSION = "gate2-models-v1"
EXTRACTION_CASES = (
    ("zero", "Bonjour et bonne journée à tous.", 0),
    ("one", "Un incendie a détruit un hangar à Ville-Test.", 1),
    ("two", "Un incendie a détruit un hangar à Ville-Test. Une inondation a touché Village-Démo.", 2),
)
EMBEDDING_INPUTS = (EXTRACTION_CASES[1][1], EXTRACTION_CASES[1][1], "Une inondation a touché Village-Démo.")


class SmokeError(ValueError):
    """Erreur technique affichable sans recopier de secret ou de réponse brute."""


def request_json(settings: Settings, path: str, timeout: float, payload: dict | None = None) -> dict:
    request = Request(settings.ollama_base_url + path,
                      data=None if payload is None else json.dumps(payload).encode(),
                      headers={"Content-Type": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(request, timeout=timeout) as response:
            body = response.read(4_194_305)
        if len(body) > 4_194_304:
            raise SmokeError("Réponse Ollama trop volumineuse.")
        result = json.loads(body)
        if not isinstance(result, dict):
            raise SmokeError("Objet JSON Ollama attendu.")
        return result
    except (OSError, URLError):
        raise SmokeError("Appel Ollama impossible pour " + path + ".") from None
    except (ValueError, UnicodeError) as error:
        if isinstance(error, SmokeError):
            raise
        raise SmokeError("Réponse JSON Ollama invalide.") from None


def model_metadata(settings: Settings, timeout: float) -> dict:
    models = request_json(settings, "/api/tags", timeout).get("models")
    if not isinstance(models, list):
        raise SmokeError("Liste de modèles Ollama invalide.")
    result = {}
    for name in (settings.extraction_model, settings.embedding_model):
        matches = [item for item in models if isinstance(item, dict) and item.get("name") == name]
        if len(matches) != 1:
            raise SmokeError("Modèle configuré absent ou ambigu : " + name + ".")
        item = matches[0]
        digest = item.get("digest")
        if not isinstance(digest, str) or not re.fullmatch(r"(?:sha256:)?[a-f0-9]{64}", digest):
            raise SmokeError("Digest de modèle invalide.")
        details = item.get("details", {})
        if not isinstance(details, dict):
            raise SmokeError("Métadonnées de modèle invalides.")
        result[name] = {"digest": digest, **{key: details[key] for key in
                       ("family", "parameter_size", "quantization_level") if key in details}}
    return result


def extraction_smoke(settings: Settings, timeout: float) -> dict:
    schema = {"type": "object", "properties": {"event_count": {"type": "integer", "minimum": 0, "maximum": 2}},
              "required": ["event_count"], "additionalProperties": False}
    results = []
    for case, text, expected in EXTRACTION_CASES:
        start = perf_counter()
        response = request_json(settings, "/api/generate", timeout, {
            "model": settings.extraction_model, "stream": False, "format": schema, "keep_alive": 0,
            "options": {"temperature": 0, "seed": 42, "num_predict": 64, "num_ctx": 2048},
            "system": "Compte les incidents distincts (incendie ou inondation) explicitement décrits. "
                      "Une salutation ne décrit aucun incident. Réponds seulement avec le JSON event_count.",
            "prompt": text})
        try:
            output = json.loads(response["response"])
        except (KeyError, TypeError, ValueError):
            raise SmokeError("Sortie structurée d’extraction invalide.") from None
        if response.get("done") is not True or response.get("model") != settings.extraction_model or \
                not isinstance(output, dict) or set(output) != {"event_count"} or \
                type(output["event_count"]) is not int or output["event_count"] != expected:
            raise SmokeError("Échec du cas synthétique d’extraction : " + case + ".")
        results.append({"case": case, "event_count": expected, "elapsed_seconds": round(perf_counter() - start, 3)})
    return {"status": "OK", "cases": results}


def validate_vectors(payload: dict, expected_count: int, model: str) -> list[list[float]]:
    vectors = payload.get("embeddings")
    if payload.get("model") != model or not isinstance(vectors, list) or len(vectors) != expected_count:
        raise SmokeError("Nombre de vecteurs ou modèle de réponse incorrect.")
    dimension = None
    for vector in vectors:
        if not isinstance(vector, list) or not 1 <= len(vector) <= 16000:
            raise SmokeError("Dimension de vecteur invalide.")
        if dimension is not None and len(vector) != dimension:
            raise SmokeError("Dimensions de vecteurs incohérentes.")
        dimension = len(vector)
        if any(type(value) not in (int, float) or not math.isfinite(value) for value in vector):
            raise SmokeError("Composante vectorielle invalide.")
        norm = math.hypot(*vector)
        if not math.isfinite(norm) or norm <= 0:
            raise SmokeError("Norme vectorielle invalide.")
    return vectors


def vector_roundtrip(settings: Settings, timeout: float, vector: list[float]) -> dict:
    if settings.database_url is None:
        raise SmokeError("DATABASE_URL nécessaire au contrôle pgvector.")
    import psycopg
    try:
        with psycopg.connect(settings.database_url, connect_timeout=math.ceil(timeout)) as connection:
            connection.execute("SET LOCAL statement_timeout = '5000ms'")
            connection.execute("CREATE TEMP TABLE gate2_vector_probe (embedding vector) ON COMMIT DROP")
            serialized = json.dumps(vector, allow_nan=False)
            connection.execute("INSERT INTO gate2_vector_probe VALUES (%s::vector)", (serialized,))
            dimension, distance = connection.execute(
                "SELECT vector_dims(embedding), embedding <=> %s::vector FROM gate2_vector_probe",
                (serialized,)).fetchone()
            if dimension != len(vector) or not math.isfinite(distance) or abs(distance) > 1e-5:
                raise SmokeError("Vecteur altéré lors du contrôle PostgreSQL.")
            return {"status": "OK", "dimension": dimension, "self_cosine_distance": distance,
                    "storage": "temporary_table", "search": "exact"}
    except psycopg.Error:
        raise SmokeError("Contrôle pgvector impossible.") from None


def run_model_smoke(settings: Settings, timeout: float) -> dict:
    version = request_json(settings, "/api/version", timeout).get("version")
    if not isinstance(version, str) or not version.strip():
        raise SmokeError("Version Ollama absente.")
    before = model_metadata(settings, timeout)
    extraction = extraction_smoke(settings, timeout)
    start = perf_counter()
    payload = request_json(settings, "/api/embed", timeout, {"model": settings.embedding_model,
                           "input": list(EMBEDDING_INPUTS), "truncate": False, "keep_alive": 0})
    vectors = validate_vectors(payload, len(EMBEDDING_INPUTS), settings.embedding_model)
    elapsed = round(perf_counter() - start, 3)
    norms = [math.hypot(*vector) for vector in vectors]
    duplicate_cosine = sum(a / norms[0] * (b / norms[1]) for a, b in zip(vectors[0], vectors[1]))
    if abs(duplicate_cosine - 1) > 1e-4:
        raise SmokeError("Embeddings incompatibles pour deux entrées identiques.")
    database = vector_roundtrip(settings, timeout, vectors[0])
    after = model_metadata(settings, timeout)
    if before != after:
        raise SmokeError("Les modèles ont changé pendant les contrôles.")
    return {"status": "OK", "smoke_version": SMOKE_VERSION,
            "checked_at": datetime.now(timezone.utc).isoformat(), "ollama_version": version,
            "models": before, "extraction": extraction,
            "embedding": {"status": "OK", "dimension": len(vectors[0]), "count": len(vectors),
                          "norm_min": min(norms), "norm_max": max(norms),
                          "duplicate_cosine": duplicate_cosine, "elapsed_seconds": elapsed},
            "database": database, "quality_gate_validated": False}
