# Précontrôle du traitement complet, exécution du pipeline, quasi-doublons et rapport qualité (Gate 10)

Étape du Gate 10 du 23 novembre 2026, complétée le 28 novembre 2026. Le module [backfill.py](../src/telegram_data/backfill.py) et la CLI `telegram-data backfill` (`preflight`, `run`, `near-duplicates`, `report`) fournissent le garde-fou d’autorisation avant traitement massif de l’historique, le point d’entrée d’exécution enchaînant les étapes `EXTRACT → VALIDATE → EMBED → MATCH` avec reprise idempotente, la réconciliation comptable des volumes `RAW → candidats → mentions → événements`, la détection des quasi-doublons résiduels entre événements canoniques actifs, la vérification de la reconstruction des bilans courants depuis leurs révisions acceptées et la génération du rapport qualité consolidé (`backfill-quality-report-v1`).

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app backfill preflight --json
docker compose run --rm app backfill run --attestation /chemin/vers/attestation.json --json
docker compose run --rm app backfill near-duplicates --similarity-threshold 0.88 --json
docker compose run --rm app backfill report --json
```

## Garde-fou avant traitement intégral (`backfill preflight`)

Conformément aux règles du [plan de progression](PLAN_PROGRESSION.md) et du CDC technique (§8.10 et §15), le traitement massif de l’export complet est subordonné :

1. à la disponibilité technique (`worker-check` à `READY` : PostgreSQL, PostGIS, pgvector, migrations `0001` à `0007` à jour et modèles `qwen2.5:7b` / `qwen3-embedding:4b` présents dans Ollama),
2. à la configuration explicite de l’identité d’opérateur (`TELEGRAM_DATA_OPERATOR_ID`),
3. à la validation attestée des quatre Gates d’évaluation métier préalables : **Gate 1** (jeux annotés gelés), **Gate 5** (qualité d’extraction), **Gate 7** (rappel des voisins) et **Gate 8** (rapprochement et revue).

Tant qu’un manifeste `gate-attestation-v1` validé pour ces quatre Gates n’est pas fourni via `--attestation`, `backfill preflight` et `backfill run` retournent `status="BLOCKED_BY_PREREQUISITES"`, `full_backfill_authorized=false`, la liste explicite des motifs bloquants (`GATE1_NOT_VALIDATED`, `GATE5_NOT_VALIDATED`, `GATE7_NOT_VALIDATED`, `GATE8_NOT_VALIDATED`) et un code de sortie `1`. Aucun import ni traitement massif de l’export complet réel n’est exécuté prématurément.

## Point d’entrée d’exécution et reprise (`backfill run`)

`run_backfill_pipeline` (`telegram-data backfill run [--attestation PATH] [--source-name NAME] [--max-jobs N] [--worker-id ID] [--llm-timeout SEC] [--output PATH] [--json]`) orchestre le traitement du corpus de manière contrôlée :

Sur Fedora, le [lanceur local](../scripts/run_app_local.py) fournit à `app` un accès vérifié à Ollama et à PostgreSQL sans modifier les services hôtes : `DOCKER_HOST=unix:///run/kiri/docker.sock python scripts/run_app_local.py backfill preflight --json`. Le précontrôle reste bloquant tant que l’identité d’opérateur et les attestations des Gates 1, 5, 7 et 8 manquent. Ce chemin n’autorise pas à lui seul le traitement intégral.

1. **Vérification préalable bloquante** : appelle `check_backfill_prerequisites`. Si un seul prérequis technique ou métier manque, aucun job n’est enfilé ni réservé (`processed_jobs = 0`, code de sortie `1`).
2. **Planification idempotente (`enqueue_extract_jobs`)** : lorsque les prérequis sont validés, enregistre le `ProcessingRunSpec` courant et crée les jobs `EXTRACT` manquants pour les versions sources de `raw.source_messages` (filtrables par `--source-name`), sans dupliquer les jobs existants (`ON CONFLICT (job_key) DO NOTHING`).
3. **Drainage séquentiel par priorité d’étape (`EXTRACT → VALIDATE → EMBED → MATCH`)** : réserve les jobs du `processing_run_id` courant et enchaîne `process_next_extract_job`, `process_next_validate_job`, `process_next_embed_job` et `process_next_match_job`. Chaque candidat valide progresse jusqu’à l’ouverture de son dossier de revue (`staging.review_cases` à `OPEN` et job `APPLY` à `BLOCKED`, conformément à la politique `v1-review-first-001`).
4. **Bornage et reprise** : `--max-jobs` permet d’exécuter un lot borné (`status="PARTIAL_MAX_JOBS_REACHED"`, code `0`) puis de reprendre exactement là où la file s’est arrêtée lors d’un appel ultérieur (`status="COMPLETED"` lorsque plus aucun job éligible ne subsiste, ou `COMPLETED_WITH_ERRORS` avec code `1` si des jobs sont passés en `FAILED` ou `RETRY_WAIT`). Le service Compose `worker` conserve par défaut `worker-check --json` pour éviter tout démarrage automatique non sollicité.

## Réconciliation des volumes, quasi-doublons et reconstruction des bilans

Le rapport qualité (`telegram-data backfill report --json`) vérifie trois familles d’invariants sur la base PostgreSQL :

1. **Équations comptables des volumes (`reconcile_pipeline_volumes`)** :
   - Partition exacte des versions sources RAW : `total_source_versions == regular_message_versions + service_message_versions`.
   - Partition exacte des candidats extraits par statut qualité : `total_candidates == auto_validated_candidates + review_required_candidates + human_validated_candidates + rejected_candidates`.
   - Égalité entre mentions créées et candidats validés humainement : `total_mentions == human_validated_candidates`.
   - Cohérence des affectations courantes : `active_canonical_events <= active_assigned_mentions <= total_mentions`.
2. **Reconstruction des bilans courants (`verify_impact_reconstruction`)** :
   - Pour chaque événement actif (`status = 'ACTIVE'`), vérifie que `core.event_impacts.revision_id` pointe exactement sur `core.events.current_revision_id`, que chaque compteur (`death_count`, `injured_count`, `missing_count`, `displaced_count`, `arrested_count`, `kidnapped_count`, `rescued_count`) est strictement égal à l’instantané `after_json.impact` de la révision courante acceptée, et que chaque compteur non nul conserve sa provenance dans `after_json.impact_sources`.
3. **Inventaire des cas en revue et détection des quasi-doublons résiduels (`detect_residual_near_duplicates`)** :
   - Agrège les dossiers `staging.review_cases` par `(stage_origin, reason_code, status)` et les propositions `audit.match_decisions` par décision.
   - Recherche par distance cosinus exacte (`ee1.embedding <=> ee2.embedding`) les paires d’événements canoniques actifs (`e1.event_id < e2.event_id`) dans le **même `embedding_spec_id`** partageant la même catégorie `event_type`, une région compatible et un écart temporel maximal de 7 jours (ou date inconnue) dont la similarité cosinus dépasse le seuil d’inspection (`0.88` par défaut). Les paires détectées peuvent ensuite être fusionnées de manière auditée via `telegram-data review correct` (`MERGE_EVENTS`).

## État du Gate 10

- **186 tests unitaires** réussis sans réseau dans le conteneur `tests` (dont 4 suites dans [test_backfill.py](../tests/unit/test_backfill.py)).
- **39 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests` (dont 2 suites dans [test_backfill.py](../tests/integration/test_backfill.py), vérifiant l’enchaînement complet `EXTRACT → VALIDATE → EMBED → MATCH` avec arrêt borné `--max-jobs` et reprise idempotente, la réconciliation des volumes, la reconstruction d’un bilan révisé de 2 à 3 morts, l’inventaire des revues et la détection d’une paire de quasi-doublons résiduels).
- L’outillage complet d’audit, le point d’entrée d’exécution `backfill run`, la réconciliation des volumes, la détection des quasi-doublons et le rapport qualité sont opérationnels. L’exécution du traitement intégral sur les 41 804 messages de l’export historique et la validation finale du Gate 10 restent bloquées par le garde-fou `backfill preflight` tant que les validations métier des Gates 1, 5, 7 et 8 ne sont pas gelées.
