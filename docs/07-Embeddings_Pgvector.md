# Signatures versionnées, embeddings et recherche pgvector (Gate 7)

Étape du Gate 7 du 23 novembre 2026. La migration [0004_embeddings_search.sql](../src/telegram_data/sql_migrations/0004_embeddings_search.sql) et le module [embeddings.py](../src/telegram_data/embeddings.py) implémentent les signatures textuelles déterministes par candidat, le référentiel des espaces vectoriels `staging.embedding_specs`, la génération d’embeddings normalisés via Ollama `/api/embed` (`qwen3-embedding:4b`, 2 560 dimensions), le stockage versionné sans écrasement dans `staging.event_candidate_embeddings` et `core.event_embeddings`, la recherche exacte `pgvector` strictement isolée par `embedding_spec_id` avec voie de rappel élargie en cas de date ou de lieu inconnu, ainsi que l’intégration avec `JobQueue` (`process_next_embed_job`).

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app migrate apply --json
docker compose run --rm app embed-smoke --json --timeout 180

# Diagnostic de rappel multi-voisins et comparaison de recettes (Gate 7) :
docker compose run --rm --no-deps -e TELEGRAM_DATA_BATCH_SIZE=15 --entrypoint python \
  calibration /app/scripts/run_embedding_calibration.py \
  --benchmark /app/data/private/gate8/calibration/v2/benchmark.json \
  --matching /app/data/private/gate1/review/v3/matching_review_v3.json \
  --sources /app/data/private/gate1/matching/v1/matching_messages.json \
  --coverage-review /app/data/private/gate1/review/coverage_v2/extraction_review.json \
  --coverage-sample /app/data/private/gate1/review/coverage_v2/extraction_sample.json \
  --extraction-cache /app/data/private/gate8/calibration/v2/extraction_cache.json \
  --output-dir /app/data/private/gate7/calibration/v1 \
  --timeout 180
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

## Évaluation, comparaison de recettes et état du Gate 7

- **196 tests unitaires** réussis sans réseau dans le conteneur `tests` (dont [test_embeddings.py](../tests/unit/test_embeddings.py)).
- **39 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests` (dont [test_embeddings.py](../tests/integration/test_embeddings.py)).
- **Contrôle réel `embed-smoke` avec `qwen3-embedding:4b` depuis Docker** : `status=OK`, 2 560 dimensions, digest `df5bd2e3c74cd8d069d21dc038f1b359fcdc9458fce1c99bd43c9eb1518ff907`, `spec_hash=adc555183b05486a5acdca382bff45cd6682afb6b794aa9a80e9ff35a5a6c590`, similarité cosinus entre le récit initial et son actualisation de bilan (`2 morts` → `3 morts`) de **0,996386** contre **0,704590** pour un fait distinct (latence du lot : 10 699 ms).
- **Diagnostic réel de rappel multi-voisins et changement de recette (`data/private/gate7/calibration/v1/recall_metrics.json`)** via `run_neighbor_recall_calibration` ([matching_probe.py](../src/telegram_data/matching_probe.py)) et [run_embedding_calibration.py](../scripts/run_embedding_calibration.py) :
  - Pool multi-événements canonique de **58 événements** (`15` événements `left` extraits des paires validées + `43` événements distracteurs validés humainement dans `coverage_v2/extraction_review.json` hors publications des paires).
  - Les appels `/api/embed` d’`OllamaEmbeddingProvider.embed_texts` sont segmentés par sous-lots (`batch_size`) avec `keep_alive="2m"` entre sous-lots et déduplication des textes de signature.
  - Comparaison de la recette de référence **`sig-v1`** (`spec_hash = adc555183b05486a5acdca382bff45cd6682afb6b794aa9a80e9ff35a5a6c590`, avec citations d’ancrage) et de la variante **`sig-v2-no-anchors`** (`spec_hash = 5f19e5121996c8fd91ff1bfe25b6ec4d5b80cd9c89e9645019a60d0f24e92941`, `anchors: NONE`) avec vérification d’isolation stricte (`cross_space_returned_neighbors = 0`) :

| Recette (`qwen3-embedding:4b`, 2 560 dim.) | `recall@1` (10 paires positives résolues / 58 événements) | `recall@3` | `recall@5` | `recall@10` | `failure_rate` bout en bout (22 paires positives) | Cosinus moyen paires positives / distinctes | Latence `p50` par signature |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **`sig-v1` (retenue)** | **`0.90` (`9/10`)** | **`1.00` (`10/10`)** | **`1.00`** | **`1.00`** | `0.5455` (`12/22` échecs amont d’extraction/focus) | `0.8915` (`0.8389`–`0.9505`) / `0.6876` (`0.6023`–`0.7729`) | `2 640 ms` |
| `sig-v2-no-anchors` | `0.80` (`8/10`) | `1.00` (`10/10`) | `1.00` | `1.00` | `0.5455` (`12/22` échecs amont d’extraction/focus) | `0.8905` (`0.8276`–`0.9613`) / `0.6789` (`0.5740`–`0.7837`) | `2 640 ms` |

- L’inclusion des citations d’ancrage dans `sig-v1` fait progresser `recall@1` de **`0.80` à `0.90`** sur le pool de 58 événements tout en atteignant **`100 %` dès `recall@3`**. L’évaluation finale sur le jeu `HOLDOUT` réservé reste subordonnée à son annotation humaine et à son gel au Gate 1.
