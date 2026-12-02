# Portail Web & DataViz — Observatoire du Cameroun (Docker)

## Rôle et périmètre

Le portail web `web/` est un **observatoire analytique statique conteneurisé** (`telegram-data-web:v1`) permettant d’explorer les événements canoniques dédupliqués publiés depuis la couche `analytics.*` :

- **Espace carte centrale + panneau latéral en carte arrondie** :
  - **Grande carte interactive** : choroplèthe des 10 régions du Cameroun (frontières officielles simplifiées `geoBoundaries-CMR-ADM1`) + points/clusters (uniquement pour les événements `CITY` ou `NEIGHBORHOOD`, sans jamais inventer de coordonnées pour `REGION`), avec légende compacte sous la carte.
  - **Panneau latéral arrondi (3 modes)** :
    - `Analyse` : filtres rapides avec pilules actives, 4 KPIs (`Non précisé` si inconnu), *Top villes* et *Répartition par catégorie* avec cross-filtering synchronisé sur la carte.
    - `Comparer` : sélection libre de **2 à N éléments** (villes, régions, catégories ou années) via puces multi-sélection, graphique ECharts multi-séries, tableau comparatif et mise en évidence synchronisée sur la carte.
    - `Événements` : liste recherchable ouvrant la fiche détaillée (`EventDrawer`) avec `Non précisé` pour les valeurs `null` et les liens externes vers Telegram.
  - **Barre supérieure compacte** : sélecteur d’indicateur, exports CSV / GeoJSON des résultats filtrés et bouton **Méthodologie** ouvrant une fenêtre modale dédiée (provenance, biais, confidentialité).

## Règles de confidentialité et liens sources

- Le conteneur `web` **n’a aucun accès** à PostgreSQL (`raw.*`, `staging.*`, `core.*`) ni à Ollama : il est placé sur un réseau Docker isolé (`web_only`), sans variables de connexion ni `depends_on`.
- Il sert uniquement les assets statiques et le snapshot JSON publié dans `data/output/web/web_snapshot.json` (monté en lecture seule `:ro`).
- Le snapshot (`web-snapshot-v1`) applique le filtre `FORBIDDEN_PII_FIELDS` et **ne republie jamais `raw_text` ni `clean_text`**.
- Les liens vers les publications Telegram d’origine (`https://t.me/<TELEGRAM_PUBLIC_CHANNEL_USERNAME>/<telegram_message_id>`) ne sont construits que si la variable optionnelle `TELEGRAM_PUBLIC_CHANNEL_USERNAME` est renseignée dans `.env` (hors Git).
- Tant que `data/output/web/web_snapshot.json` est absent ou vide (`0` événement validé), le portail charge automatiquement un jeu de démonstration synthétique (16 événements fictifs) avec un bandeau d’avertissement explicite.

## Exploitation sous Docker

```bash
# 1. (Optionnel) Renseigner TELEGRAM_PUBLIC_CHANNEL_USERNAME et TELEGRAM_DATA_WEB_PORT dans .env
# 2. Publier les données analytiques + web_snapshot.json (./data/output est monté sur /app/data/output)
docker compose run --rm app export all --output-dir /app/data/output/web

# 3. Démarrer le portail web (Nginx non-root UID 101, read-only, réseau isolé web_only, 127.0.0.1:${TELEGRAM_DATA_WEB_PORT:-8080})
docker compose --profile web up -d web

# 4. Vérifier la santé du service
curl -fsS http://127.0.0.1:${TELEGRAM_DATA_WEB_PORT:-8080}/healthz
```

Ouvrir ensuite `http://127.0.0.1:8080` (ou le port défini par `TELEGRAM_DATA_WEB_PORT`) dans le navigateur.
