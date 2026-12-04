#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ -z "${DOCKER_HOST:-}" && -S /run/kiri/docker.sock ]]; then
  export DOCKER_HOST="unix:///run/kiri/docker.sock"
fi

echo "==> Démarrage de Cameroon DataViz (PostgreSQL + Portail Public + Admin Fact-Checking)..."
mkdir -p data/output/web data/private/logs

# 1. Démarrer la base PostgreSQL et attendre qu'elle soit saine
docker compose up -d db
echo -n "    Attente de PostgreSQL "
for _ in $(seq 1 30); do
  status="$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q db)" 2>/dev/null || echo starting)"
  if [[ "$status" == "healthy" ]]; then
    echo "OK"
    break
  fi
  echo -n "."
  sleep 1
done

# 2. Démarrer le portail public DataViz (:8080, réseau isolé web_only)
docker compose --profile web up -d web

# 3. Résoudre l'IP Docker de db et démarrer l'Admin en mode local (accès Ollama 127.0.0.1:11434)
ADMIN_DATABASE_URL="$(python3 - <<'PY'
import json
from scripts.run_app_local import COMPOSE, database_url_for_container, output

config = json.loads(output(*COMPOSE, "config", "--format", "json"))
db_url = config["services"]["app"]["environment"]["DATABASE_URL"]
cid = output(*COMPOSE, "ps", "-q", "db")
inspect = json.loads(output("docker", "inspect", cid))[0]
db_ip = inspect["NetworkSettings"]["Networks"][config["name"] + "_default"]["IPAddress"]
print(database_url_for_container(db_url, db_ip))
PY
)"
export ADMIN_DATABASE_URL

if [[ -f data/private/gate10/attestation.json ]]; then
  docker compose -f compose.yaml -f compose.admin.local.yaml --profile admin up -d --force-recreate admin
else
  docker compose --profile admin up -d --force-recreate admin
fi

sleep 2
echo ""
echo "✅ Application prête :"
echo "   • Portail Public DataViz   : http://127.0.0.1:${TELEGRAM_DATA_WEB_PORT:-8080}"
echo "   • Admin & Pipeline IA      : http://127.0.0.1:${TELEGRAM_DATA_ADMIN_PORT:-8081}"
echo ""
echo "Commandes utiles : ./status.sh   |   ./stop.sh"
