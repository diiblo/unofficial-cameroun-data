"""Migrations SQL embarquées, historique vérifié et application transactionnelle."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from importlib.resources import files
from math import ceil
import re

from telegram_data import __version__
from telegram_data.settings import Settings


MIGRATION_NAME = re.compile(r"([0-9]{4})_([a-z][a-z0-9_]*)\.sql")
MIGRATION_LOCK = int.from_bytes(b"TGRAMMIG", "big")
HISTORY_TABLE = "pipeline.schema_migrations"
BOOTSTRAP_SQL = """
CREATE SCHEMA IF NOT EXISTS pipeline;
CREATE TABLE IF NOT EXISTS pipeline.schema_migrations (
    version integer PRIMARY KEY CHECK (version > 0),
    name text NOT NULL UNIQUE,
    checksum text NOT NULL CHECK (checksum ~ '^[a-f0-9]{64}$'),
    applied_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    application_version text NOT NULL
);
"""


class MigrationError(ValueError):
    """Erreur affichable sans SQL brut ni chaîne de connexion."""


@dataclass(frozen=True)
class Migration:
    name: str
    content: bytes

    def __post_init__(self):
        if not MIGRATION_NAME.fullmatch(self.name) or self.version < 1:
            raise MigrationError("Nom de migration invalide.")
        try:
            if not self.content.decode("utf-8").strip():
                raise MigrationError("Migration SQL vide : " + self.name)
        except UnicodeError:
            raise MigrationError("Migration non encodée en UTF-8 : " + self.name) from None

    @property
    def version(self) -> int:
        return int(self.name[:4])

    @property
    def checksum(self) -> str:
        return sha256(self.content).hexdigest()


def validate_catalog(migrations: tuple[Migration, ...]) -> None:
    if not migrations or [migration.version for migration in migrations] != list(range(1, len(migrations) + 1)):
        raise MigrationError("Les migrations doivent être ordonnées et contiguës à partir de 0001.")


def load_migrations() -> tuple[Migration, ...]:
    try:
        directory = files("telegram_data").joinpath("sql_migrations")
        migrations = tuple(Migration(path.name, path.read_bytes()) for path in sorted(
            directory.iterdir(), key=lambda path: path.name) if path.name.endswith(".sql"))
    except (OSError, UnicodeError):
        raise MigrationError("Ressources SQL embarquées inaccessibles.") from None
    validate_catalog(migrations)
    return migrations


def validate_history(migrations: tuple[Migration, ...], rows: list[tuple]) -> None:
    if len(rows) > len(migrations):
        raise MigrationError("Historique SQL plus récent que ce paquet ; utiliser la version adaptée.")
    for migration, row in zip(migrations, rows):
        if tuple(row) != (migration.version, migration.name, migration.checksum):
            raise MigrationError("Historique incompatible ou migration modifiée : " + migration.name)


def read_history(connection) -> list[tuple]:
    if connection.execute("SELECT to_regclass('pipeline.schema_migrations')").fetchone()[0] is None:
        return []
    return connection.execute(
        "SELECT version, name, checksum FROM pipeline.schema_migrations ORDER BY version"
    ).fetchall()


def run_migrations(settings: Settings, *, apply: bool = False, timeout: float = 5,
                   migrations: tuple[Migration, ...] | None = None) -> dict:
    if settings.database_url is None:
        raise MigrationError("DATABASE_URL nécessaire aux migrations.")
    catalog = load_migrations() if migrations is None else migrations
    validate_catalog(catalog)
    import psycopg

    current = None
    try:
        with psycopg.connect(settings.database_url, connect_timeout=ceil(timeout), autocommit=True) as connection:
            with connection.transaction():
                if not apply:
                    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                connection.execute("SET LOCAL lock_timeout = '5000ms'")
                connection.execute("SET LOCAL statement_timeout = '30000ms'")
                connection.execute("SET LOCAL search_path = pg_catalog, public")
                if apply and not connection.execute(
                        "SELECT pg_try_advisory_xact_lock(%s)", (MIGRATION_LOCK,)).fetchone()[0]:
                    raise MigrationError("Une autre exécution détient le verrou des migrations ; relancer après sa fin.")
                rows = read_history(connection)
                validate_history(catalog, rows)
                pending = catalog[len(rows):]
                applied = []
                if apply and pending:
                    connection.execute(BOOTSTRAP_SQL, prepare=False)
                    for migration in pending:
                        current = migration.name
                        connection.execute(migration.content.decode("utf-8"), prepare=False)
                        connection.execute(
                            "INSERT INTO pipeline.schema_migrations (version, name, checksum, application_version) "
                            "VALUES (%s, %s, %s, %s)",
                            (migration.version, migration.name, migration.checksum, __version__))
                        applied.append(migration.name)
                applied_count = len(rows) + len(applied)
                report = {"status": "APPLIED" if applied else ("PENDING" if pending else "UP_TO_DATE"),
                          "history_table": HISTORY_TABLE, "applied": applied,
                          "pending": [migration.name for migration in catalog[applied_count:]],
                          "migrations": [{"version": migration.version, "name": migration.name,
                                          "checksum": migration.checksum,
                                          "state": "APPLIED" if index < applied_count else "PENDING"}
                                         for index, migration in enumerate(catalog)]}
        # Ne confirmer l'application qu'après sortie réussie de la transaction.
        return report
    except psycopg.Error as error:
        location = " pendant " + current if current else ""
        code = error.sqlstate if error.sqlstate and re.fullmatch(r"[A-Z0-9]{5}", error.sqlstate) else "inconnu"
        raise MigrationError(f"Échec PostgreSQL{location} (SQLSTATE {code}) ; transaction annulée.") from None
