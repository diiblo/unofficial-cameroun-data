#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ -z "${DOCKER_HOST:-}" && -S /run/kiri/docker.sock ]]; then
  export DOCKER_HOST="unix:///run/kiri/docker.sock"
fi

echo "==> État des conteneurs :"
docker compose --profile web --profile admin ps --format "table {{.Name}}\t{{.Status}}\t{{.Ports}}"
echo ""
echo "==> Sondes HTTP locales :"
printf "   • Portail Public (:8080) : "
curl -fsS --max-time 2 "http://127.0.0.1:${TELEGRAM_DATA_WEB_PORT:-8080}/healthz" >/dev/null 2>&1 && echo "OK" || echo "ARRÊTÉ"
printf "   • Admin (:8081)          : "
curl -fsS --max-time 2 "http://127.0.0.1:${TELEGRAM_DATA_ADMIN_PORT:-8081}/healthz" >/dev/null 2>&1 && echo "OK" || echo "ARRÊTÉ"
printf "   • Ollama (:11434)        : "
curl -fsS --max-time 2 "http://127.0.0.1:11434/api/version" >/dev/null 2>&1 && echo "OK" || echo "INDISPONIBLE"
