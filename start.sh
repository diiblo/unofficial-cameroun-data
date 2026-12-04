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
db_healthy=0
status="starting"
for _ in $(seq 1 30); do
  status="$(docker inspect -f '{{.State.Health.Status}}' "$(docker compose ps -q db)" 2>/dev/null || echo starting)"
  if [[ "$status" == "healthy" ]]; then
    echo "OK"
    db_healthy=1
    break
  fi
  echo -n "."
  sleep 1
done
if [[ "$db_healthy" -ne 1 ]]; then
  echo " ÉCHEC"
  echo "❌ PostgreSQL n'est pas healthy après 30s (dernier état : ${status})." >&2
  exit 1
fi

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

WEB_PORT="${TELEGRAM_DATA_WEB_PORT:-8080}"
ADMIN_PORT="${TELEGRAM_DATA_ADMIN_PORT:-8081}"
WEB_URL="http://127.0.0.1:${WEB_PORT}"
ADMIN_URL="http://127.0.0.1:${ADMIN_PORT}"

wait_healthz() {
  local url="$1"
  for _ in $(seq 1 10); do
    if curl -fsS --max-time 2 "${url}/healthz" >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

web_ok=0
admin_ok=0
wait_healthz "$WEB_URL" && web_ok=1 || true
wait_healthz "$ADMIN_URL" && admin_ok=1 || true

echo ""
if [[ "$web_ok" -eq 1 && "$admin_ok" -eq 1 ]]; then
  echo "✅ Application prête :"
  echo "   • Portail Public DataViz   : ${WEB_URL}"
  echo "   • Admin & Pipeline IA      : ${ADMIN_URL}"
else
  echo "❌ Certains services n'ont pas répondu sur /healthz après 10s :" >&2
  [[ "$web_ok" -eq 1 ]] && echo "   • Portail Public DataViz   : OK (${WEB_URL})" >&2 || echo "   • Portail Public DataViz   : ÉCHEC (${WEB_URL}/healthz)" >&2
  [[ "$admin_ok" -eq 1 ]] && echo "   • Admin & Pipeline IA      : OK (${ADMIN_URL})" >&2 || echo "   • Admin & Pipeline IA      : ÉCHEC (${ADMIN_URL}/healthz)" >&2
  exit 1
fi
echo ""
echo "Commandes utiles : ./status.sh   |   ./stop.sh"
