"""Configuration explicite par variables d’environnement, sans accès aux sources."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
import os
from pathlib import Path
import re
from urllib.parse import urlsplit


class ConfigurationError(ValueError):
    """Erreur affichable sans recopier une valeur potentiellement secrète."""


def validate_url(value: str, name: str, schemes: set[str], *, credentials: bool = False):
    try:
        parts = urlsplit(value)
        port = parts.port
        valid = (parts.scheme in schemes and bool(parts.hostname)
                 and not any(character.isspace() for character in value) and not parts.fragment
                 and (port is None or 1 <= port <= 65535))
        if not credentials:
            valid = valid and parts.username is None and parts.password is None and not parts.query
        if not valid:
            raise ValueError
    except ValueError:
        raise ConfigurationError(f"{name} : URL invalide.") from None
    return parts


@dataclass(frozen=True)
class Settings:
    database_url: str | None = field(default=None, repr=False)
    ollama_base_url: str = "http://host.docker.internal:11434"
    extraction_model: str = "qwen2.5:7b"
    embedding_model: str = "qwen3-embedding:4b"
    batch_size: int = 20
    llm_concurrency: int = 1
    input_dir: Path = Path("data/input")
    output_dir: Path = Path("data/output")
    private_dir: Path = Path("data/private")
    operator_id: str | None = field(default=None, repr=False)
    public_channel_username: str | None = None

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None, *, root: Path | None = None) -> Settings:
        env = os.environ if environ is None else environ
        base = Path.cwd() if root is None else root

        def integer(name, default):
            try:
                value = int(env.get(name, str(default)))
                if value <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                raise ConfigurationError(f"{name} : entier strictement positif attendu.") from None
            return value

        def model(name, default):
            value = env.get(name, default).strip()
            if not value or any(character.isspace() for character in value):
                raise ConfigurationError(f"{name} : nom de modèle invalide.")
            return value

        def folder(name, default):
            value = env.get(name, default).strip()
            if not value:
                raise ConfigurationError(f"{name} : répertoire vide.")
            path = Path(value)
            return path if path.is_absolute() else base / path

        ollama = env.get("OLLAMA_BASE_URL", cls.ollama_base_url).strip()
        validate_url(ollama, "OLLAMA_BASE_URL", {"http", "https"})
        database = env.get("DATABASE_URL", "").strip() or None
        if database:
            parts = validate_url(database, "DATABASE_URL", {"postgres", "postgresql"}, credentials=True)
            if not parts.path.strip("/"):
                raise ConfigurationError("DATABASE_URL : nom de base absent.")
        public_channel = env.get("TELEGRAM_PUBLIC_CHANNEL_USERNAME", "").strip() or None
        if public_channel is not None and not re.fullmatch(r"[A-Za-z0-9_]{5,32}", public_channel):
            raise ConfigurationError("TELEGRAM_PUBLIC_CHANNEL_USERNAME : nom d’utilisateur Telegram invalide.")
        return cls(database_url=database, ollama_base_url=ollama.rstrip("/"),
                   extraction_model=model("TELEGRAM_DATA_EXTRACTION_MODEL", cls.extraction_model),
                   embedding_model=model("TELEGRAM_DATA_EMBEDDING_MODEL", cls.embedding_model),
                   batch_size=integer("TELEGRAM_DATA_BATCH_SIZE", cls.batch_size),
                   llm_concurrency=integer("TELEGRAM_DATA_LLM_CONCURRENCY", cls.llm_concurrency),
                   input_dir=folder("TELEGRAM_DATA_INPUT_DIR", "data/input"),
                   output_dir=folder("TELEGRAM_DATA_OUTPUT_DIR", "data/output"),
                   private_dir=folder("TELEGRAM_DATA_PRIVATE_DIR", "data/private"),
                   operator_id=env.get("TELEGRAM_DATA_OPERATOR_ID", "").strip() or None,
                   public_channel_username=public_channel)
