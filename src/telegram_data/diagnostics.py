"""Contrôles explicites en lecture seule des services configurés."""

from __future__ import annotations

import json
from math import ceil
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from telegram_data.settings import Settings


def check_database(settings: Settings, timeout: float) -> dict:
    if settings.database_url is None:
        return {"status": "NOT_CONFIGURED"}
    import psycopg

    try:
        with psycopg.connect(settings.database_url, connect_timeout=ceil(timeout), autocommit=True) as connection:
            connection.execute("SET statement_timeout = '5000ms'")
            versions = dict(connection.execute(
                "SELECT extname, extversion FROM pg_extension WHERE extname IN ('postgis', 'vector')"
            ).fetchall())
            return {"status": "OK" if {"postgis", "vector"} <= set(versions) else "MISSING_EXTENSIONS",
                    "server_version": connection.info.server_version, "extensions": versions}
    except psycopg.Error:
        # Ne jamais recopier l'exception du pilote, qui peut contenir la chaîne de connexion.
        return {"status": "UNREACHABLE", "error": "Connexion ou requête PostgreSQL impossible."}


def check_ollama(settings: Settings, timeout: float) -> dict:
    try:
        # Service local : éviter d'envoyer la requête à un proxy HTTP externe.
        opener = build_opener(ProxyHandler({}))
        with opener.open(settings.ollama_base_url + "/api/tags", timeout=timeout) as response:
            body = response.read(1_048_577)
        if len(body) > 1_048_576:
            return {"status": "INVALID_RESPONSE"}
        payload = json.loads(body)
        models = payload.get("models")
        if not isinstance(models, list) or any(not isinstance(item, dict) or not isinstance(item.get("name"), str) for item in models):
            return {"status": "INVALID_RESPONSE"}
        available = {item["name"] for item in models}
        expected = {settings.extraction_model, settings.embedding_model}
        missing = sorted(expected - available)
        return {"status": "MODELS_MISSING" if missing else "OK", "missing_models": missing,
                "configured_models_present": sorted(expected & available)}
    except (OSError, URLError):
        return {"status": "UNREACHABLE", "error": "API Ollama inaccessible."}
    except (ValueError, AttributeError, UnicodeError):
        return {"status": "INVALID_RESPONSE"}


def check_services(settings: Settings, timeout: float) -> dict:
    return {"database": check_database(settings, timeout), "ollama": check_ollama(settings, timeout)}
