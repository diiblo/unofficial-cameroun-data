# Signatures versionnées, embeddings et recherche pgvector (Gate 7)

Étape du Gate 7 du 23 novembre 2026. La migration [0004_embeddings_search.sql](../src/telegram_data/sql_migrations/0004_embeddings_search.sql) et le module [embeddings.py](../src/telegram_data/embeddings.py) implémentent les signatures textuelles déterministes par candidat, le référentiel des espaces vectoriels `staging.embedding_specs`, la génération d’embeddings normalisés via Ollama `/api/embed` (`qwen3-embedding:4b`, 2 560 dimensions), le stockage versionné sans écrasement dans `staging.event_candidate_embeddings` et `core.event_embeddings`, la recherche exacte `pgvector` strictement isolée par `embedding_spec_id` avec voie de rappel élargie en cas de date ou de lieu inconnu, ainsi que l’intégration avec `JobQueue` (`process_next_embed_job`).

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app migrate apply --json
docker compose run --rm app embed-smoke --json --timeout 180
```

## Signature déterministe et versionnée (`sig-v1`)

La fonction `build_candidate_signature` construit la signature textuelle `sig-v1` à partir du `normalized_json` validé au Gate 6 :

1. `signature_version: sig-v1`
2. `category: <event_type> / <event_subtype>`
3. `time: precision=<temporal_precision> | date=<event_date> | hour=<event_time>`
4. `location: precision=<location_precision> | country=<country> | region=<region> | department=<department> | city=<city> | neighborhood=<neighborhood> | locality=<locality>`
5. `context: tags=<tags_triés> | weapon=<weapon_raw>`
6. `anchors: <citations_distinctives_hors_compteurs_d_impact>`
7. `summary: <résumé_factuel_avec_neutralisation_des_nombres_de_victimes>`

Conformément à la spécification données V4.4 (§8.1) et au CDC technique (§8.3), les décomptes chiffrés d’impact (`death_count`, `injured_count`, etc.) sont exclus des ancres et neutralisés dans le résumé (`2 morts` et `3 morts` deviennent `[morts]`) afin qu’une actualisation de bilan produise une signature stable et ne masque pas l’identité du fait. L’empreinte `signature_hash` est le SHA-256 hexadécimal du texte exact de la signature.

## Référentiel des espaces vectoriels et stockage sans écrasement

La migration `0004_embeddings_search.sql` crée :

- `staging.embedding_specs` : identifie immuablement chaque espace vectoriel (`embedding_spec_id`, `spec_hash` unique) par la combinaison `(model_id, model_digest, dimensions, metric='cosine', normalization='l2_unit', signature_version, truncation_policy='truncate_false', api_endpoint='/api/embed', provider_version='ollama-embed-v1')`.
- `staging.event_candidate_embeddings` : conserve les vecteurs des candidats avec la contrainte `UNIQUE (candidate_id, embedding_spec_id, signature_hash)` et le contrôle SQL `CHECK (vector_dims(embedding) = dimensions)`. Un changement de modèle, de digest ou de recette (`signature_version`) crée un nouvel `embedding_spec_id` et une nouvelle ligne sans supprimer l’ancien vecteur ni relancer l’étape `EXTRACT`.
- `core.locations`, `core.events` et `core.event_embeddings` : stockent les faits canoniques et leurs représentations vectorielles liées à `revision_no` (`UNIQUE (event_id, revision_no, embedding_spec_id, signature_hash)`), avec l’indicateur explicite `is_current` par `(event_id, embedding_spec_id)`.

## Recherche exacte pgvector et voie de rappel élargie

`EmbeddingRepository.search_canonical_neighbors` exécute la recherche exacte par distance cosinus (`ee.embedding <=> %s::vector`) :

- **Isolation stricte des espaces** : la clause `WHERE ee.embedding_spec_id = %s AND ee.is_current = true` interdit toute comparaison entre vecteurs issus de modèles, de digests ou de recettes différents. Toute différence de dimension entre le vecteur requête et `spec.dimensions` est rejetée avant l’exécution SQL.
- **Mode `STANDARD`** (date résolue à `EXACT`/`DAY` et région connue à `NEIGHBORHOOD`/`CITY`/`REGION`) : filtre les événements actifs situés dans la fenêtre temporelle compatible ($\pm 7$ jours par défaut ou événements sans date précise) et la région compatible (même région ou région inconnue), puis classe par distance cosinus croissante sur `top_k`.
- **Voie de rappel élargie (`EXPANDED_UNKNOWN_DATE_OR_LOCATION`)** : lorsque la date ou la région du candidat est inconnue, aucun voisin n’est écarté par le critère manquant et la limite `top_k` est automatiquement portée à `max(top_k, 10)`.

## Évaluation et état du Gate 7

- **155 tests unitaires** réussis sans réseau dans le conteneur `tests` (dont [test_embeddings.py](../tests/unit/test_embeddings.py)).
- **16 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests` (dont [test_embeddings.py](../tests/integration/test_embeddings.py)).
- **Contrôle réel `embed-smoke` avec `qwen3-embedding:4b` depuis Docker** : `status=OK`, 2 560 dimensions, digest `df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907`, `spec_hash=adc555183b05486a5acdca382bff45cd6682afb6b794aa9a80e9ff35a5a6c590`, similarité cosinus entre le récit initial et son actualisation de bilan (`2 morts` → `3 morts`) de **0,996386** contre **0,704590** pour un fait distinct (latence du lot : 10 699 ms).
- `evaluate_neighbor_recall` calcule `recall@1`, `recall@3`, `recall@5`, `recall@10`, le taux d’échec technique (`failure_rate`) et les percentiles de latence (`p50`, `p95`, `max`).
- Le moteur de signatures, le versionnement des espaces vectoriels, la recherche exacte `pgvector` et l’intégration à `JobQueue` (`process_next_embed_job`) sont opérationnels. La mesure finale du rappel des voisins sur le jeu de paires réservé et la validation finale du Gate 7 restent liées à la finalisation et au gel des jeux du Gate 1.
