# Extraction IA structurée, preuves et découpage (Gate 5)

Étape du Gate 5 commencée le 22 novembre 2026. Le module [extraction.py](../src/telegram_data/extraction.py) implémente le fournisseur d’extraction Ollama (`qwen2.5:7b`), le prompt initial `extract-v1` et sa version courante `extract-v2`, le schéma JSON strict `event-candidate-v1`, la vérification déterministe des citations avec offsets Unicode `[start_offset, end_offset)`, le découpage non destructif des messages longs avec réconciliation locale des candidats, l’intégration avec `JobQueue` (`process_next_extract_job`) et l’évaluateur de prédictions (`evaluate_extraction_predictions`).

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app extract-smoke --json --timeout 180
```

La commande `telegram-data extract-smoke` soumet trois cas synthétiques (0, 1 et 2 événements distincts) à `qwen2.5:7b` avec le schéma complet `event-candidate-v1` et valide toutes les preuves et positions sur le texte nettoyé.

## Contrat JSON (`event-candidate-v1`) et taxonomie V3 embarquée

La ressource [src/telegram_data/taxonomy/v3.json](../src/telegram_data/taxonomy/v3.json) embarque la taxonomie V3 dans le paquet installé ; un test unitaire vérifie son identité exacte avec [taxonomy/v3.json](../taxonomy/v3.json).

`build_extraction_json_schema()` génère le JSON Schema transmis au paramètre `format` d’Ollama `/api/generate` (`additionalProperties: false` à chaque niveau) :

- Racine : `message_id` (`string`), `is_relevant` (`boolean`), `events` (`array` d’objets `EventCandidate`).
- `EventCandidate` : `event_type`, `event_subtype`, `event_date_raw`, `event_time_raw`, `location` (6 champs bruts `country_raw`, `region_raw`, `city_raw`, `district_raw`, `neighborhood_raw`, `locality_raw`), `impact` (7 compteurs entiers $\ge 0$ ou `null`), `context_tags`, `weapon_raw`, `factual_summary`, `evidence` (liste de `{"field", "quote"}`).

Après décodage JSON, `validate_extraction_payload` applique les contrôles déterministes avant toute écriture dans `staging.event_candidates` :

1. Cohérence `bool(events) == is_relevant` (`is_relevant=false` si et seulement si `events=[]`).
2. Appartenance de `event_type` aux 8 catégories V3, compatibilité de `event_subtype` avec `event_type` et validité de `context_tags`.
3. Rejet des booléens ou nombres négatifs dans `impact.*` ; conservation de `null` pour toute valeur non renseignée.
4. Présence d’au moins une preuve dans `evidence` pour chaque champ critique non `null` (`event_type`, `event_subtype`, `event_date_raw`, `event_time_raw`, `weapon_raw`, `location.*`, `impact.*` et `context_tags` non vide).
5. Localisation exacte de chaque `quote` dans `clean_text` (`locate_quote_offsets`) et enrichissement de la preuve avec `"start_offset"` et `"end_offset"` vérifiant `clean_text[start_offset:end_offset] == quote`.

## Messages sans texte, messages longs et réconciliation locale

- **Court-circuit sans appel LLM** : les messages de service (`message_type == 'service'`) et les messages dont `clean_text` est vide produisent immédiatement `is_relevant=False`, `events=[]`, `chunk_count=0`, `latency_ms=0`.
- **Découpage non destructif (`chunk_clean_text`)** : au-delà de `max_chunk_chars` (2 400 caractères par défaut, chevauchement de 240 caractères), le texte nettoyé est découpé aux frontières de paragraphes, de phrases ou de mots. Chaque `TextChunk` conserve `source_message_id`, `chunk_index`, `start_offset`, `end_offset`, `clean_text_hash` et `chunk_hash`, avec `clean_text[start_offset:end_offset] == chunk.text`.
- **Rattachement des offsets et réconciliation (`reconcile_chunk_candidates`)** : les citations extraites d’un chunk sont localisées en priorité dans la fenêtre `[chunk.start_offset, chunk.end_offset)` du message complet, puis les candidats redondants extraits dans la zone de chevauchement de deux chunks consécutifs (même type, sous-type compatible, absence de contradiction spatio-temporelle ou d’impact et recouvrement d’offsets de preuves ou d’ancrage local) sont fusionnés localement avant création des lignes `staging.event_candidates`.

## Intégration avec la file durable et évaluation

- `process_next_extract_job` réserve un job `EXTRACT` via `JobQueue.claim_next_job`, charge `raw.source_messages` en dehors de toute transaction ouverte, exécute `OllamaExtractionProvider.extract_message`, puis appelle `complete_extract_job` (qui crée `staging.extraction_runs`, les candidats `staging.event_candidates` et leurs jobs `VALIDATE`) ou `fail_job` (`RETRY_WAIT` / `FAILED` avec enregistrement dans `audit.pipeline_errors`).
- `evaluate_extraction_predictions` compare un lot de prédictions aux seules annotations `VALIDATED` (`HUMAN_REVIEWED`), ignore explicitement les brouillons (`DRAFT`) et calcule la conformité au schéma, l’exactitude des citations, la préservation des impacts `NULL`, les scores de pertinence (précision, rappel, F1), l’exactitude et le F1 macro sur `event_type` et `event_subtype`, l’exactitude des 7 compteurs d’impact et les percentiles de latence (`p50`, `p95`, `max`).

## Vérifications et état du Gate 5

- **147 tests unitaires** réussis sans réseau dans le conteneur `tests` (dont 8 suites dans [test_extraction.py](../tests/unit/test_extraction.py)).
- **14 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests` (dont [test_extraction.py](../tests/integration/test_extraction.py)).
- **Contrôle réel `extract-smoke` avec `qwen2.5:7b` depuis Docker** : `status=OK` sur les trois cas synthétiques du contrat complet `event-candidate-v1` (`zero_event` : 0 candidat, 6 074 ms ; `single_event` : 1 candidat `ACCIDENT`, 69 302 ms ; `two_events` : 2 candidats `ACCIDENT` et `SECURITY_OPERATION`, 117 760 ms), avec citations et offsets Unicode vérifiés sur `clean_text`.
- Le moteur d’extraction, le contrat JSON Schema, le chunking avec offsets et l’intégration à la file durable sont opérationnels. Le benchmark complet sur le corpus annoté et la validation finale du Gate 5 restent ouverts dans l’attente de la finalisation et du gel du jeu d’évaluation du Gate 1.
