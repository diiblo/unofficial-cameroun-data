# Portail Web & DataViz — Observatoire du Cameroun (Docker)

## Rôle et périmètre

Le portail web `web/` est un **observatoire analytique statique conteneurisé** (`telegram-data-web:v1`) permettant d’explorer les événements canoniques dédupliqués publiés depuis la couche `analytics.*` :

- **Carte plein écran + card flottante à bords arrondis + mode Nuit / Jour** :
  - **Carte plein écran sans bord arrondi** : les 10 régions officielles du Cameroun (`geoBoundaries-CMR-ADM1`) occupent tout l’écran avec cadrage asymétrique (`fitBounds`) laissant la carte parfaitement dégagée à gauche de la card flottante et au-dessus de la légende compacte.
  - **Card flottante à bords arrondis (repliable / dépliable, 3 modes)** :
    - `Analyse` : filtres rapides (période, région, ville, catégorie, recherche, bascule *Avec décès signalés uniquement*, pilules actives), 4 KPIs (`Non précisé` si inconnu), **Évolution mensuelle**, *Top villes*, *Répartition par catégorie* (cross-filtering cliquable) et **Classement des 10 régions**.
    - `Comparer` : sélection libre de **2 à N éléments** (villes, régions, catégories ou années) via puces interactives + préréglages 1 clic (`Douala · Yaoundé · Bamenda`, `Nord-Ouest · Sud-Ouest`, `2025 · 2026`), graphique ECharts multi-séries, tableau comparatif et carte synchronisée.
    - `Événements` : liste recherchable ouvrant la fiche détaillée (`EventDrawer`) avec `Non précisé` pour les valeurs `null` et les liens externes vers Telegram.
  - **Mode Nuit / Jour synchronisé** : bascule persistée dans `localStorage` adaptant l’interface, la palette MapLibre et les graphiques ECharts, accompagnée des exports CSV / GeoJSON filtrés et de la fenêtre modale **Méthodologie**.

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

## Dashboard privé Admin Fact-Checking (`127.0.0.1:8081`)

Une interface d’administration distincte et **strictement locale** (`admin-web/` + `src/telegram_data/admin_server.py`, maquette FigCraft dans `docs/design/admin_factcheck.figcraft`) permet de relire, corriger et valider visuellement les extractions de `qwen2.5:7b` sans jamais exposer `clean_text` ni PostgreSQL au portail public (`web_only`) :

```bash
# Démarrer le dashboard admin privé (127.0.0.1:${TELEGRAM_DATA_ADMIN_PORT:-8081})
docker compose --profile admin up -d admin

# Vérifier la santé
curl -fsS http://127.0.0.1:8081/healthz
```

- **3 colonnes** : file filtrable (*À vérifier*, *Publiés*, *Rejetés*), message Telegram original + citations Qwen, formulaire complet pré-rempli (`Catégorie`, `Sous-catégorie`, `Arme / Moyen`, 15 `Tags de contexte`, `Localisation Cameroun` avec autocomplétion sur 162 villes / 79 quartiers + GPS auto, `Datation`, **7 bilans humains numériques** où vide = `Non précisé`, `Rapprochement` et `Résumé public sans PII`).
- Le bouton **Republier sur la carte** déclenche `export all --output-dir /app/data/output/web` en 1 clic pour actualiser `http://127.0.0.1:8080`.
