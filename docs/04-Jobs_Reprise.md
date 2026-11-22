# File durable PostgreSQL, réservations à bail et reprise (Gate 4)

Étape du Gate 4 du 22 novembre 2026. La migration `0003_jobs_pipeline.sql` et l’orchestrateur `JobQueue` implémentent la file durable PostgreSQL pour les cinq étapes `EXTRACT → VALIDATE → EMBED → MATCH → APPLY`, avec clés d’idempotence, artefacts versionnés, baux temporaires, jetons de possession (*fencing tokens*), reprise après panne et séparation entre exécution technique, qualité métier et dossiers de revue.

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app migrate apply --json
docker compose run --rm app jobs status --json
docker compose run --rm worker
```

La commande `telegram-data jobs status [--json]` interroge en lecture seule (`REPEATABLE READ, READ ONLY`) les compteurs de jobs par étape et statut, les exécutions `audit.processing_runs`, les baux expirés (`stale_lease_count`), les candidats par statut de qualité, les dossiers de revue et les erreurs techniques.

## Nomenclature SQL unifiée (`0003_jobs_pipeline.sql`)

Conformément au [cadrage V1](00-Cadrage.md) (résolution de l’écart entre CDC technique §6.2 et spécification données §6), la migration [0003_jobs_pipeline.sql](../src/telegram_data/sql_migrations/0003_jobs_pipeline.sql) (empreinte SHA-256 `936dc31cd6cad5e0d5642ca107dc259ed1f7ef45c84b9d4d873094e4f3f1322b`) fixe une nomenclature SQL unique :

1. `audit.processing_runs` : identifie chaque exécution versionnée (`processing_run_id` UUID v5 déterministe dérivé de `run_fingerprint`, versions du code, des modèles d’extraction et d’embeddings, du prompt, du schéma, de la taxonomie, du référentiel géographique et de la politique de matching).
2. `pipeline.processing_jobs` :
   - Identité et idempotence : `job_id`, `job_key` unique (SHA-256 de `(stage, entity_type, entity_id, processing_run_id, input_fingerprint)`), contrainte `UNIQUE (stage, entity_type, entity_id, processing_run_id, input_fingerprint)`.
   - Cible et traçabilité : `stage` (`EXTRACT`, `VALIDATE`, `EMBED`, `MATCH`, `APPLY`), `entity_type` (`SOURCE_MESSAGE` pour `EXTRACT`, `EVENT_CANDIDATE` pour les quatre étapes suivantes), `entity_id`, `source_message_id` (toujours renseigné) et `candidate_id` (`NULL` pour `EXTRACT`, référence vers `staging.event_candidates` ensuite).
   - États et bail : `status` (`PENDING`, `CLAIMED`, `RETRY_WAIT`, `SUCCEEDED`, `BLOCKED`, `FAILED`), `attempts`, `max_attempts` (3 par défaut), `available_at`, `worker_id`, `lease_token` (UUID v4), `lease_expires_at`, `last_error_code`, `last_error`, `created_at`, `updated_at`, `completed_at`.
   - Invariant SQL de réservation : `(status = 'CLAIMED')` équivaut exactement à la présence simultanée de `worker_id`, `lease_token` et `lease_expires_at`.
3. `pipeline.stage_artifacts` : conserve l’artefact JSON durable (`artifact_version`, `artifact_sha256`, `artifact_payload`, `quality_status`, `review_status`) confirmé dans la même transaction que le passage du job à `SUCCEEDED`.
4. `staging.extraction_runs` et `staging.event_candidates` : enregistrent chaque exécution d’extraction (`candidate_count`, `raw_output`, `model_id`, `prompt_version`, `schema_version`) et chaque candidat extrait (`UNIQUE (extraction_run_id, ordinal)`, `extraction_json`, `extraction_sha256`, `normalized_json`, `quality_status`, `quality_score`). Un message à 0 fait produit `candidate_count = 0` et aucun job aval.
5. `staging.review_cases` : dossiers de revue humaine (`status` : `OPEN`, `RESOLVED`, `CANCELLED`, `stage_origin`, `reason_code`, `reason_detail`, `case_version`).
6. `audit.pipeline_errors` : journal append-only des incidents techniques par tentative (`job_id`, `stage`, `attempt_no`, `worker_id`, `error_code`, `error_detail`, `is_retryable`).

## Réservations, jeton de possession et reprise après panne

Dans [jobs.py](../src/telegram_data/jobs.py) :

- **Réservation atomique sans transaction longue** : `claim_next_job` sélectionne un job éligible (`status IN ('PENDING', 'RETRY_WAIT') AND available_at <= now` ou `status = 'CLAIMED' AND lease_expires_at <= now` avec `attempts < max_attempts`) via `FOR UPDATE SKIP LOCKED`, incrémente `attempts`, attribue un nouveau `lease_token` UUID v4 et referme immédiatement la transaction SQL. Aucun traitement ou appel externe n’est exécuté sous transaction SQL ouverte.
- **Protection contre les workers périmés (*fencing*)** : lors de la validation (`complete_*_job`), de la mise en attente de revue (`block_job_for_review`) ou du signalement d’erreur (`fail_job`), `_verify_active_lease` verrouille la ligne `pipeline.processing_jobs` (`FOR UPDATE`) et vérifie que `status == 'CLAIMED'`, `worker_id`, `lease_token` et `lease_expires_at > now` concordent. Tout appel d’un worker dont le bail a expiré ou a été repris lève `LeaseExpiredError` et annule la transaction sans aucune écriture.
- **Tentatives bornées et absence de réextraction inutile** : une erreur technique transitoire (`retryable=True`) place le job en `RETRY_WAIT` jusqu’à `available_at` tant que `attempts < max_attempts`, puis en `FAILED` au-delà (ou si un bail expire après la dernière tentative autorisée). L’échec d’une étape aval (comme `EMBED` ou `MATCH`) ne remet jamais en cause les étapes amont (`EXTRACT`, `VALIDATE`) déjà `SUCCEEDED`.
- **Sérialisation pilote de `APPLY`** : la réservation d’un job `APPLY` acquiert le verrou consultatif `APPLY_CLAIM_LOCK` et vérifie qu’aucun autre job `APPLY` n’est déjà `CLAIMED` avec un bail actif.

## Séparation des trois dimensions d’état

| Dimension | Valeurs | Règle appliquée |
| --- | --- | --- |
| **Job technique** (`pipeline.processing_jobs.status`) | `PENDING`, `CLAIMED`, `RETRY_WAIT`, `SUCCEEDED`, `BLOCKED`, `FAILED` | Suit l’exécution de l’étape. Une étape `VALIDATE` ou `MATCH` qui détecte un cas ambigu termine son job à `SUCCEEDED` et oriente la suite vers la revue. |
| **Qualité métier** (`staging.event_candidates.quality_status`) | `AUTO_VALIDATED`, `REVIEW_REQUIRED`, `HUMAN_VALIDATED`, `REJECTED` | État du candidat. Un candidat `REJECTED` à la validation n’engendre pas de job `EMBED` ; un candidat `REVIEW_REQUIRED` ouvre un dossier de revue et crée son job `APPLY` à l’état `BLOCKED`. |
| **Dossier de revue** (`staging.review_cases.status`) | `OPEN`, `RESOLVED`, `CANCELLED` | Cycle de décision humaine (CLI prévue au Gate 8), distinct des erreurs techniques (`audit.pipeline_errors`). |

## Vérifications dans Docker

- **139 tests unitaires** réussis sans réseau (`docker compose run --rm tests`, dont 5 suites dans [test_jobs.py](../tests/unit/test_jobs.py)).
- **13 tests d’intégration PostgreSQL** réussis sur bases temporaires (`docker compose run --rm integration-tests`, dont 4 suites complètes dans [test_jobs.py](../tests/integration/test_jobs.py)) :
  - Chaîne complète `EXTRACT → VALIDATE → EMBED → MATCH → APPLY` pour un message sans fait (0 candidat, 0 job aval) et un message à deux faits (un candidat `AUTO_VALIDATED` exécuté jusqu’à `APPLY SUCCEEDED`, un candidat `REVIEW_REQUIRED` ouvrant un dossier `OPEN` dans `staging.review_cases` avec son job `APPLY` à l’état `BLOCKED`).
  - Expiration de bail et *fencing* : refus avec `LeaseExpiredError` de toute écriture ou erreur tardive d’un worker après expiration ou reprise de son bail par un second worker, puis validation propre par le second worker.
  - Échec transitoire de `EMBED` (`RETRY_WAIT` puis `FAILED` après épuisement de `max_attempts`) : journalisation dans `audit.pipeline_errors` et conservation intacte des résultats `EXTRACT` et `VALIDATE` en amont (1 seule tentative chacun, aucune réextraction).
  - Réservations concurrentes (`FOR UPDATE SKIP LOCKED`) distribuant des jobs distincts aux workers et sérialisation effective des réservations `APPLY`.
