#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ -z "${DOCKER_HOST:-}" && -S /run/kiri/docker.sock ]]; then
  export DOCKER_HOST="unix:///run/kiri/docker.sock"
fi

echo "==> Arrêt de Cameroon DataViz..."
docker compose -f compose.yaml -f compose.admin.local.yaml --profile web --profile admin stop admin web db 2>/dev/null || \
  docker compose --profile web --profile admin stop admin web db
echo "✅ Tous les services sont arrêtés proprement (les données PostgreSQL sont conservées)."
