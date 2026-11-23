# Vues analytiques de référence, exports et réconciliation BI (Gate 9)

Étape du Gate 9 du 23 novembre 2026. La migration [0007_analytics_views.sql](../src/telegram_data/sql_migrations/0007_analytics_views.sql) et le module [analytics.py](../src/telegram_data/analytics.py) publient le contrat unifié des vues SQL `analytics.*` sur les révisions courantes acceptées, génèrent les exports dérivés **CSV, XLSX, Parquet et GeoJSON** avec dictionnaire de données et métadonnées de traitement, excluent par défaut les identités personnelles et les textes bruts, et contrôlent la réconciliation exacte des chiffres entre PostgreSQL et l’ensemble des formats exportés (`telegram-data export all` et `telegram-data export reconcile`).

## Commandes dans Docker

```bash
docker compose build app tests notebook
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app migrate apply --json
docker compose run --rm \
  --volume "$PWD/data/output:/output" \
  app export all --output-dir /output/v1 --json
docker compose run --rm \
  --volume "$PWD/data/output:/output:ro" \
  app export reconcile --output-dir /output/v1 --json
```

Les fichiers générés sous `data/output/` restent exclus de Git (`.gitignore`) et des contextes de build Docker (`.dockerignore`).

## Contrat unifié des vues `analytics.*` (`analytics-v1`)

Conformément au [cadrage](00-Cadrage.md) et à la spécification données V4.4 (§11), la migration `0007_analytics_views.sql` résout l’écart de nomenclature entre `events_flat` et `facts_events` en publiant un contrat unique :

| Vue SQL | Feuille / Export associé | Règle métier |
| --- | --- | --- |
| `analytics.events_flat` et alias `analytics.facts_events` | `Events` (`csv/events.csv`, `parquet/events.parquet`, feuille `Events`, `events.geojson`) | Une seule ligne par événement canonique actif (`status = 'ACTIVE'`) liée à sa révision courante acceptée (`current_revision_id`) et à ses sept compteurs `core.event_impacts`. |
| `analytics.event_mentions_flat` | `Mentions` (`csv/mentions.csv`, `parquet/mentions.parquet`, feuille `Mentions`) | Rattachements `core.event_mentions` et affectations courantes `core.event_mention_assignments` (`current_event_id`, `initial_event_id`, `was_reassigned`), provenance du canal et version sémantique `source_version`. |
| `analytics.facts_impacts` | `Impacts` (`csv/impacts.csv`, `parquet/impacts.parquet`, feuille `Impacts`) | Projection dédiée aux sept compteurs humains de la révision courante acceptée des seuls événements actifs, sans additionner les observations successives. |
| `analytics.dim_location` | `Locations` (`csv/locations.csv`, `parquet/locations.parquet`, feuille `Locations`) | Hiérarchie géographique normalisée, `location_precision`, `geo_ref_version` et coordonnées WGS84 (`SRID 4326`) uniquement lorsque la précision est `CITY` ou `NEIGHBORHOOD`. |
| `analytics.review_overview` | `Review` (`csv/review.csv`, `parquet/review.parquet`, feuille `Review`) | État des dossiers de revue (`OPEN`, `RESOLVED`, `CANCELLED`), motifs, propositions MATCH et dernière action enregistrée, sans identité d’opérateur ni texte brut. |
| — (catalogue embarqué `DATA_DICTIONARY`) | `Data_Dictionary` (`csv/data_dictionary.csv`, `parquet/data_dictionary.parquet`, feuille `Data_Dictionary`) | Définition, type, caractère nullable, table d’origine et version de contrat (`analytics-v1`) des 126 colonnes exportées. |
| `analytics.run_metadata` | `Run_Metadata` (`csv/run_metadata.csv`, `parquet/run_metadata.parquet`, feuille `Run_Metadata`) | Empreinte `run_fingerprint`, versions de l’application, des modèles, du prompt, du schéma, de la taxonomie, du référentiel géographique et de la politique de matching. |
| `analytics.volume_reconciliation` | Section `volumes` de `export_manifest.json` | Comptabilité complète des volumes : versions de messages sources, exécutions d’extraction, candidats par `quality_status`, dossiers de revue, mentions et événements actifs ou archivés (`MERGED`, `SPLIT_ARCHIVED`). |

## Exclusion des identités personnelles et règles de précision géographique

1. **Aucune donnée personnelle ni texte brut par défaut** : les champs `operator_id`, `annotator_id`, `raw_text`, `clean_text`, `raw_payload` et `latest_payload` sont absents de toutes les vues `analytics.*` et bloqués par `FORBIDDEN_PII_FIELDS` lors de la sérialisation des exports.
2. **Aucun cumul de bilans ni pollution par les propositions non arbitrées** :
   - Les observations contradictoires rattachées par `LINK_EXISTING`, les candidats en attente (`REVIEW_REQUIRED` / dossier `OPEN`), les candidats rejetés (`REJECTED`) et les parents archivés par fusion ou séparation (`MERGED`, `SPLIT_ARCHIVED`) n’entrent jamais dans `analytics.events_flat` ni dans `analytics.facts_impacts`.
3. **GeoJSON strictement borné aux localisations étayées** :
   - `events.geojson` (RFC 7946, `CRS84`) n’inclut que les événements actifs dont `location_precision` vaut `CITY` ou `NEIGHBORHOOD` avec `latitude` et `longitude` non nulles. Les événements à précision `REGION`, `COUNTRY`, `UNRESOLVED_LOCALITY`, `AMBIGUOUS` ou `UNKNOWN` restent dans les tables SQL/CSV/XLSX/Parquet avec coordonnées `NULL` mais ne reçoivent jamais de centroïde arbitraire dans le GeoJSON.

## Connexion Jupyter, Polars, DuckDB et Power BI

- **JupyterLab** (`http://127.0.0.1:8888`, service `notebook`) : le notebook [00_diagnostic.ipynb](../notebooks/00_diagnostic.ipynb) interroge PostgreSQL en mode lecture seule (`default_transaction_read_only=on`) et affiche l’état de `analytics.volume_reconciliation`.
- **Polars / DuckDB** : lisent directement les fichiers `parquet/*.parquet` ou `csv/*.csv` générés par `telegram-data export all`, ou interrogent les vues `analytics.*` en lecture seule.
- **Power BI Desktop** : se connecte soit au serveur PostgreSQL local (`127.0.0.1:5432`, base `telegram_data`, schéma `analytics`, vues `events_flat`, `facts_impacts`, `dim_location`, `event_mentions_flat`, `review_overview`, `run_metadata`), soit au classeur multi-feuilles `telegram_data_analytics.xlsx` et à `events.geojson` pour les cartes.

## Réconciliation et preuves du Gate 9

La commande `telegram-data export reconcile` recalcule indépendamment le nombre d’événements actifs, le nombre d’événements géolocalisés, la répartition par `event_type` et par `region`, ainsi que la somme des sept compteurs d’impact humains à partir :

1. des requêtes d’agrégation SQL sur `analytics.events_flat`,
2. du fichier `csv/events.csv`,
3. du fichier binaire Apache Parquet `parquet/events.parquet`,
4. des feuilles `Events` et `Impacts` du classeur OpenXML `telegram_data_analytics.xlsx`,
5. de la collection `events.geojson`.

Toute divergence retourne une erreur explicite (`AnalyticsError`) et un code de sortie `1`.

Contrôles exécutés dans Docker :

- **180 tests unitaires** réussis sans réseau dans le conteneur `tests` (dont [test_analytics.py](../tests/unit/test_analytics.py)).
- **36 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests` (dont [test_analytics.py](../tests/integration/test_analytics.py), vérifiant un scénario complet : `2 morts et 7 blessés` révisé à `3 morts`, annonce contradictoire `99 morts` observée sans remplacer le bilan, fusion canonique `MERGE_EVENTS` archivant le doublon, événement régional sans point GeoJSON, dossiers `OPEN` et `REJECTED` exclus des totaux, absence de toute trace de `operator_id` dans les fichiers exportés, réconciliation `reconciliation_delta = 0` entre SQL/CSV/Parquet/XLSX/GeoJSON et détection immédiate d’une altération dans un fichier exporté).
- Migration `0007_analytics_views.sql` appliquée sur la base du projet et export/réconciliation vérifiés depuis le conteneur `app`.
