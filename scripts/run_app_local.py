"""Lance ponctuellement la CLI du projet avec accès à Ollama local et à sa base Docker."""

from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit


ROOT = Path(__file__).resolve().parents[1]
COMPOSE = ["docker", "compose", "-f", str(ROOT / "compose.yaml"),
           "-f", str(ROOT / "compose.ollama-local.yaml"), "--profile", "tools"]


class LocalAppError(ValueError):
    """Précondition locale manquante, sans exposer la configuration sensible."""


def database_url_for_container(database_url: str, db_ip: str) -> str:
    try:
        parts = urlsplit(database_url)
        port = parts.port or 5432
        address = str(ipaddress.IPv4Address(db_ip))
    except ValueError as error:
        raise LocalAppError("Adresse ou port PostgreSQL invalide.") from error
    if parts.scheme not in {"postgresql", "postgres"} or parts.hostname != "db":
        raise LocalAppError("DATABASE_URL doit cibler le service Compose db.")
    credentials, separator, _ = parts.netloc.rpartition("@")
    prefix = credentials + separator if separator else ""
    return urlunsplit(parts._replace(netloc=f"{prefix}{address}:{port}"))


def output(*command: str) -> str:
    try:
        result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    except OSError as error:
        raise LocalAppError("Docker est indisponible.") from error
    if result.returncode:
        raise LocalAppError("Commande Docker de précontrôle échouée.")
    return result.stdout.strip()


def main(argv: list[str] | None = None) -> int:
    command = sys.argv[1:] if argv is None else argv
    if not command:
        raise LocalAppError("Indiquer une commande de la CLI, par exemple doctor --check-services --json.")
    config = json.loads(output(*COMPOSE, "config", "--format", "json"))
    database_url = config["services"]["app"]["environment"]["DATABASE_URL"]
    container_id = output(*COMPOSE, "ps", "-q", "db")
    if not container_id:
        raise LocalAppError("Démarrer la base du projet avant cette commande.")
    container = json.loads(output("docker", "inspect", container_id))[0]
    labels = container["Config"]["Labels"]
    if (labels.get("com.docker.compose.project") != config["name"]
            or labels.get("com.docker.compose.service") != "db"
            or container["State"].get("Health", {}).get("Status") != "healthy"):
        raise LocalAppError("La base du projet n’est pas saine.")
    network = container["NetworkSettings"]["Networks"].get(config["name"] + "_default")
    if not network:
        raise LocalAppError("Réseau Docker du projet introuvable.")
    env = os.environ.copy()
    env["DATABASE_URL"] = database_url_for_container(database_url, network["IPAddress"])
    return subprocess.run([*COMPOSE, "run", "--rm", "--no-deps", "app", *command],
                          cwd=ROOT, env=env, check=False).returncode


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (KeyError, IndexError, json.JSONDecodeError, LocalAppError) as error:
        print(f"Précontrôle app local : {error if isinstance(error, LocalAppError) else 'configuration Docker invalide.'}",
              file=sys.stderr)
        raise SystemExit(2) from None
