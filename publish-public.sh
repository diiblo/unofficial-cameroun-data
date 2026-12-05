#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

if [[ -z "${DOCKER_HOST:-}" && -S /run/kiri/docker.sock ]]; then
  export DOCKER_HOST="unix:///run/kiri/docker.sock"
fi

# Charger les variables Cloudflare depuis .env si présentes (sans afficher de secret)
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source <(grep -E '^(CLOUDFLARE_API_TOKEN|CLOUDFLARE_ACCOUNT_ID)=' .env || true)
  set +a
fi

if [[ -z "${CLOUDFLARE_API_TOKEN:-}" ]]; then
  echo "❌ CLOUDFLARE_API_TOKEN est absent de .env."
  echo ""
  echo "Pour activer la publication en 1 commande :"
  echo "  1. Crée un token API Cloudflare (modèle « Edit Cloudflare Workers ») sur :"
  echo "     https://dash.cloudflare.com/profile/api-tokens"
  echo "  2. Ajoute ces 2 lignes dans .env (jamais versionné) :"
  echo "     CLOUDFLARE_ACCOUNT_ID=f3e781acf17ed404776bd41395329caa"
  echo "     CLOUDFLARE_API_TOKEN=<ton_token>"
  echo "  3. Relance : ./publish-public.sh"
  exit 1
fi

export CLOUDFLARE_ACCOUNT_ID="${CLOUDFLARE_ACCOUNT_ID:-f3e781acf17ed404776bd41395329caa}"

# 1. Ré-exporter le snapshot depuis PostgreSQL si la base tourne
if docker compose ps -q db 2>/dev/null | grep -q .; then
  echo "==> Export du dernier web_snapshot.json depuis PostgreSQL..."
  docker compose run --rm app export all --output-dir /app/data/output/web --json >/dev/null
fi

SNAPSHOT="data/output/web/web_snapshot.json"
if [[ ! -f "$SNAPSHOT" ]]; then
  echo "❌ Snapshot introuvable : $SNAPSHOT"
  exit 1
fi

# 2. Contrôle strict zéro PII avant toute publication publique
python3 - "$SNAPSHOT" <<'PY'
import json, sys
data = json.load(open(sys.argv[1], encoding="utf-8"))
raw = json.dumps(data, ensure_ascii=False)
for forbidden in ('"clean_text"', '"raw_text"', '"phone_number"'):
    if forbidden in raw:
        raise SystemExit(f"❌ Champ interdit détecté dans le snapshot : {forbidden}")
print(f"    Snapshot vérifié : {len(data.get('events', []))} événements, zéro PII.")
PY

# 3. Compiler web/ et embarquer data/web_snapshot.json dans web/dist/
echo "==> Build du portail public (web/)..."
docker run --rm -v "$PWD/web:/app/web" -w /app/web node:22-alpine npm run build >/dev/null
mkdir -p web/dist/data
cp "$SNAPSHOT" web/dist/data/web_snapshot.json

# 4. Déployer sur Cloudflare Workers Static Assets
echo "==> Déploiement sur Cloudflare (https://cameroon-dataviz.diiblo.workers.dev)..."
docker run --rm --network host \
  -e CLOUDFLARE_API_TOKEN \
  -e CLOUDFLARE_ACCOUNT_ID \
  -v "$PWD/web:/app/web" \
  -w /app/web \
  node:22-alpine \
  npx --yes wrangler@4 deploy

echo ""
echo "✅ Portail public mis à jour : https://cameroon-dataviz.diiblo.workers.dev"
