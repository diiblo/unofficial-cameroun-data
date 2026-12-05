# Cameroon DataViz — Observatoire Telegram Data

**Cameroon DataViz** transforme des publications Telegram locales en un **registre structuré, sourcé et cartographié** des faits de sécurité publique au Cameroun (accidents, criminalité, conflits, catastrophes, sécurité civile, etc.), entièrement exécuté **en local** avec **PostgreSQL / PostGIS / pgvector** et **Ollama** (`qwen2.5:7b` + `qwen3-embedding:4b`).

> **Principe fondamental** : le système structure des faits *rapportés* ; il ne certifie pas leur véracité judiciaire. Les valeurs inconnues restent explicitement `Non précisé` (`NULL`) — jamais inventées — et **aucune donnée personnelle (PII) ni aucun texte brut Telegram** n’est exposé sur le portail public.

---

## Les 2 applications incluses

### 1. Portail Public DataViz — `http://127.0.0.1:8080` (`web/`)
Carte interactive plein écran des **10 régions officielles du Cameroun** (`geoBoundaries-CMR-ADM1`, MapLibre GL JS + Apache ECharts) avec :
- Choroplèthe régionale, clusters cliquables avec infobulle de survol et points colorés par catégorie.
- Panneau flottant redimensionnable (mode **Sombre / Clair**) :
  - **Analyse** : KPIs, courbe `Évolution mensuelle`, `Top 10 villes`, répartition par catégorie, sous-types et tags de contexte, filtres repliables.
  - **Comparer** : comparaison libre de 2 à *N* villes, régions, catégories ou années.
  - **Événements** : liste paginée par 30 avec fiche détaillée, liens externes Telegram optionnels et export filtré **CSV / GeoJSON**.
  - **Partage d’URL** : lien partageable conservant les filtres actifs.
- Conteneur Nginx non-root (`UID 101`, `read_only`, réseau isolé `web_only`) sans aucun accès à PostgreSQL ni à Ollama.

### 2. Dashboard Privé Admin Fact-Checking & Pipeline IA — `http://127.0.0.1:8081` (`admin-web/`)
Interface locale de revue humaine et de pilotage du traitement IA (strictement liée à `127.0.0.1:8081`) :
- **Revue & Fact-Checking (`À vérifier`, `Publiés`, `Rejetés`)** :
  - Vue 3 colonnes : file filtrable par région, catégorie et **`Sans GPS`** (paginée par 50), texte source Telegram avec **citations Qwen 2.5 surlignées**, et formulaire complet d’édition (catégorie, sous-catégorie, arme, 15 tags de contexte, localisation Cameroun sur 172 villes / 82 quartiers, datation avec bouton 1-clic `= Date pub.`, 7 bilans humains nullable).
  - Rapprochement (`Créer` / `Rattacher à un événement existant`), rejet réversible (`Restaurer`), historique de révisions audité en PostgreSQL, raccourcis clavier (`Ctrl+S`, `Alt+↑/↓`) et bouton **« Republier sur la carte »**.
- **Onglet `Pipeline IA` & Console de logs structurés** :
  - Pilotage des lots IA (`25`, `50`, `100`, `250`, `Continu`), switch **Auto-publication carte** (avec garde anti-doublon), contrôles contextuels (**`Lancer`**, **`Mettre en pause`**, **`Reprendre`**, **`Arrêter`**, **`Nouveau lot`**, **`Relancer les échecs`**).
  - Barre de progression multi-segments en temps réel (`publiés / ignorés / échecs / restants`), stepper en 5 étapes avec latences, progression globale du corpus et santé temps réel (`PostgreSQL`, `Ollama`, `Portail :8080`).
  - Console de logs structurés en direct (ordre chronologique, auto-scroll intelligent + bouton `Revenir en direct`, filtres par niveau/étape/recherche, export `.jsonl`, zéro PII).

---

## Démarrage rapide (en 1 commande)

### Prérequis
- **Docker** + **Docker Compose** *(compatible Fedora / Kiri : détection automatique de `/run/kiri/docker.sock`)*
- **Ollama** actif sur l’hôte (`http://127.0.0.1:11434`) avec les deux modèles :
  ```bash
  ollama pull qwen2.5:7b
  ollama pull qwen3-embedding:4b
  ```
- Un fichier `.env` à la racine (copié depuis `.env.example` et renseigné localement — jamais versionné).

### Lancer, vérifier et arrêter l’application
```bash
# 1. Démarrer PostgreSQL + Portail Public (:8080) + Admin & Pipeline IA (:8081)
./start.sh

# 2. Vérifier l'état des conteneurs et des sondes HTTP (:8080, :8081, Ollama :11434)
./status.sh

# 3. Arrêter proprement tous les services (les données PostgreSQL sont conservées)
./stop.sh

# 4. Publier le portail public + snapshot sans PII sur Cloudflare (0 €/mois)
./publish-public.sh
```

Une fois `./start.sh` terminé :
- **Portail Public DataViz** : `http://127.0.0.1:8080`
- **Dashboard Admin & Pipeline IA** : `http://127.0.0.1:8081`

### Première installation (si les images Docker ne sont pas encore construites)
```bash
cp .env.example .env
docker compose build db app tests
docker compose up -d --wait db
docker compose run --rm app migrate apply --json
docker compose run --rm app doctor --check-services --json
./start.sh
```

---

## Architecture

```text
Export Telegram (local, non versionné)
    → Ingestion RAW versionnée (PostgreSQL)
    → File durable de jobs avec baux (pipeline.processing_jobs)
    → Extraction locale Qwen 2.5 (extract-v3, preuves exactes)
    → Validation déterministe & géolocalisation Cameroun (172 villes / 82 quartiers)
    → Embeddings vectoriels (qwen3-embedding:4b, pgvector) & rapprochement
    → Revue humaine / Fact-Checking (Admin :8081) + révisions auditées
    → Export atomique sans PII (web_snapshot.json, CSV, GeoJSON, Parquet, XLSX)
    → Portail Public DataViz (:8080, réseau isolé web_only)
```

### Structure du dépôt
- `src/telegram_data/` — Backend Python (ingestion, file de jobs, extraction Ollama, validation géo, embeddings, matching, corrections auditées, exports analytiques, serveur Admin et contrôleur Pipeline IA).
- `web/` — Portail Public DataViz (React 19, TypeScript, Vite, MapLibre GL JS, ECharts).
- `admin-web/` — Dashboard privé Admin Fact-Checking & Pipeline IA (React 19, TypeScript, Tailwind CSS v4).
- `taxonomy/` — Taxonomie des faits (`taxonomy_v1.json`) et référentiel géographique Cameroun (`geo_ref_v1.json`).
- `sql/migrations/` — Migrations PostgreSQL / PostGIS / pgvector (`0001` à `0007`).
- `start.sh`, `status.sh`, `stop.sh` — Scripts de lancement autonome en 1 commande.
- `tests/` — Tests unitaires Python (`tests/unit/`) et tests d’intégration PostgreSQL (`tests/integration/`).
- `docs/` — Documentation d’architecture, protocoles de qualité et suivi des Gates.

---

## Tests & contrôles qualité

```bash
# Tests unitaires Python (218 tests)
docker compose --profile test run --rm tests

# Tests d'intégration PostgreSQL sur bases temporaires (39 tests)
docker compose --profile test run --rm integration-tests

# Audit sécurité & portabilité du conteneur applicatif
docker compose run --rm app ops security-check --json

# Tests et builds frontends (Vitest + TypeScript + Vite)
docker run --rm -v "$PWD/web:/app/web" -w /app/web node:22-alpine sh -c "npm test && npm run build"
docker run --rm -v "$PWD/admin-web:/app/admin-web" -w /app/admin-web node:22-alpine sh -c "npm test && npm run build"
```

---

## Confidentialité & données exclues

Les exports bruts Telegram (`result.json`), dossiers `data/input/`, `data/output/`, `data/private/`, sauvegardes et fichiers `.env` restent strictement locaux et sont exclus du dépôt via `.gitignore` et `.dockerignore`.

---

## Documentation détaillée

- [Plan global de progression (12 Gates)](docs/PLAN_PROGRESSION.md) · [Checklist](docs/CHECKLIST.md) · [Suivi de progression](docs/SUIVI_PROGRESSION.md)
- [Cadrage métier](docs/00-Cadrage.md) · [ADR 0001 — Architecture V1](docs/adr/0001-architecture-v1.md) · [ADR 0002 — Modèle embeddings 4B](docs/adr/0002-modele-embeddings-4b.md)
- [Docker & portabilité Fedora/Kiri](docs/02-Docker.md) · [Ollama](docs/02-Ollama.md) · [Migrations PostgreSQL](docs/02-Migrations.md)
- [Ingestion RAW](docs/03-Ingestion_RAW.md) · [Jobs & Reprise](docs/04-Jobs_Reprise.md) · [Extraction IA](docs/05-Extraction_IA.md) · [Validation & Géo](docs/06-Validation_Normalisation.md)
- [Embeddings pgvector](docs/07-Embeddings_Pgvector.md) · [Matching & Revue](docs/08-Matching_Revue.md) · [Corrections canoniques](docs/08-Corrections_Canoniques.md)
- [Analytique BI](docs/09-Analytique_BI.md) · [Backfill complet](docs/10-Backfill_Complet.md) · [Fiabilisation & exploitation](docs/11-Fiabilisation_Exploitation.md) · [Portail Web DataViz](docs/12-Portail_Web_DataViz.md)
- [Playbook d’exploitation et dépannage (PB_01)](docs/troubleshooting/PB_01_Exploitation_Depannage.md)
