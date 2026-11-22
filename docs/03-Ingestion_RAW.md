# Ingestion RAW et versionnement des éditions

Étape du Gate 3 du 22 novembre 2026. La migration `0002_raw_ingestion.sql` et l’adaptateur `HistoricalAdapter` importent progressivement les exports JSON Telegram dans `raw.source_messages`, journalisent les exécutions dans `raw.ingestion_log` et enregistrent les formats non reconnus dans `raw.ingestion_anomalies`.

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app migrate apply --json
docker compose run --rm worker
```

Pour importer un export JSON accessible depuis un conteneur applicatif (ou un fichier de test) :

```bash
docker compose run --rm app ingest --file /chemin/export.json --source-name telegram_export --json
```

La commande `ingest` n’appelle jamais Ollama, ne crée pas encore de travaux `pipeline.processing_jobs` (prévus au Gate 4) et n’écrit aucune donnée dans `staging.*` ou `core.*`.

| Statut d’ingestion | Code de sortie | Signification |
| --- | --- | --- |
| `COMPLETED` | `0` | Export intégralement parcouru, aucune anomalie de format. |
| `COMPLETED_WITH_ANOMALIES` | `1` | Export parcouru, messages valides enregistrés et anomalies consignées dans `raw.ingestion_anomalies`. |
| `FAILED` | `1` | Interruption, JSON invalide, identifiant de canal absent ou erreur PostgreSQL ; les lots déjà validés restent tracés. |
| Configuration invalide | `2` | `DATABASE_URL` absent ou arguments CLI invalides (`--source-name`, `--batch-size`, `--timeout`). |

## Schéma SQL et immuabilité (`0002_raw_ingestion.sql`)

La migration [0002_raw_ingestion.sql](../src/telegram_data/sql_migrations/0002_raw_ingestion.sql) (empreinte SHA-256 `2a82cc001545380c463a2639d5e8dc31feaa4ccc9324f8dae14f4a77ba9bdd6f`) crée trois tables dans le schéma `raw` :

1. `raw.ingestion_log` : journalise chaque exécution (`ingestion_id`, `source_name`, `source_file_name`, `source_file_sha256`, `channel_id`, `channel_name`, `channel_type`, `root_metadata`, `status`, compteurs `total_records`, `inserted_versions`, `reused_versions`, `anomaly_count`, `last_message_id`, `error_summary` et horodatages). Une contrainte SQL vérifie `total_records = inserted_versions + reused_versions + anomaly_count`.
2. `raw.ingestion_anomalies` : consigne chaque élément de `messages[]` dont le format ou les types sont invalides (`record_index`, `message_id` éventuel, `anomaly_code`, `detail`, `raw_payload`), avec unicité par `(ingestion_id, record_index)`.
3. `raw.source_messages` : conserve chaque version sémantique de message avec deux contraintes d’unicité SQL :
   - `UNIQUE (source_name, channel_id, message_id, source_version)`
   - `UNIQUE (source_name, channel_id, message_id, source_revision_hash)`

Un déclencheur PostgreSQL (`raw_source_messages_immutable_trg`, fonction `raw.protect_immutable_source_messages()`) interdit toute suppression (`DELETE`) et toute modification des colonnes d’identité, d’horodatage source, de texte (`raw_text`, `clean_text`, `clean_text_hash`), d’empreintes (`source_revision_hash`, `payload_sha256`) et de `raw_payload` initial (erreur SQLSTATE `55000`). Seuls `latest_payload`, `last_seen_ingestion_id` et `last_seen_at` sont actualisés lorsqu’une même révision sémantique est réobservée.

## Contrat du hash sémantique et des éditions

Dans [ingestion.py](../src/telegram_data/ingestion.py), chaque message valide produit :

- `raw_text` : concaténation exacte de `text` (chaîne ou éléments de liste dans l’ordre, sans séparateur inventé).
- `clean_text` et `clean_text_hash` : normalisation non destructive des fins de ligne (`\r\n` et `\r` vers `\n`) et normalisation Unicode `NFC`.
- `payload_sha256` : SHA-256 de l’objet message complet canonisé.
- `source_revision_hash` : SHA-256 du schéma canonisé `telegram-raw-semantic-v1` comprenant :
  - les champs scalaires sémantiques (`id`, `type`, `action`, `date_unixtime`, `actor`, `actor_id`, `title`, `from`, `from_id`, `author`, `forwarded_from`, `forwarded_from_id`, `message_id`, `reply_to_message_id` et descripteurs média `photo`, `photo_file_size`, `width`, `height`, `file`, `file_name`, `file_size`, `media_type`, `mime_type`, `thumbnail`, `thumbnail_file_size`, `duration`, `duration_seconds`) normalisés en `NFC` ;
  - `clean_text` ;
  - la liste ordonnée des entités enrichies non `plain` (`type`, `text`, `href`, `language`).

Les métadonnées volatiles ou dépendantes du contexte d’export (`reactions`, `edited`, `edited_unixtime`, chaîne `date` locale sans fuseau, `price_stars`, `is_broadcast_messages_allowed`) sont exclues de `source_revision_hash` :

- Une évolution de `reactions` ou la simple présence de métadonnées `edited` sans modification du contenu sémantique réutilise la `source_version` existante et actualise `latest_payload`.
- Une modification du texte visible ou de la cible `href` d’un lien `text_link` modifie `source_revision_hash` et insère une nouvelle ligne avec `source_version = max + 1`, sous verrou consultatif transactionnel 64 bits par `(source_name, channel_id, message_id)`.
- Le champ secondaire `messages[].message_id` (référence de message épinglé dans `pin_message`) est conservé comme attribut et n’est jamais confondu avec la clé `messages[].id`.

## Contrôles vérifiés sur les fixtures et scénarios

Les vérifications s’exécutent uniquement sur des bases temporaires isolées et sur les fixtures réécrites ou synthétiques ; l’export complet réel n’est pas importé avant la validation des étapes ultérieures (Gate 10).

- **134 tests unitaires** réussis dans le conteneur `tests` (`network_mode: none`), dont 7 tests sur la migration `0002_raw_ingestion.sql`, le parsing des 23 structures réelles réécrites et des 13 cas synthétiques, le hash sémantique sur les 7 exports d’édition, la normalisation Unicode `NFC`, la classification des anomalies et la CLI `ingest`.
- **9 tests d’intégration PostgreSQL** réussis dans `integration-tests` (6 sur le moteur de migrations et 3 suites complètes sur l’ingestion RAW) :
  - Import par lots des 23 structures de `tests/fixtures/source_shapes/export.json` : 23 versions insérées en 4 lots, `channel_id` racine `900000001`, instant UTC et chaîne `date` originale conservés, `pin_message` (`id=1011`) distinct de sa cible `message_id`.
  - Scénarios d’édition (`tests/fixtures/edition/`) : réimport identique (`0` insertion, `3` réutilisations) ; changement de réactions seules (`0` insertion, `raw_payload` initial conservé à 1 réaction et `latest_payload` mis à jour à 2 réactions) ; texte édité (`source_version=2` créée pour le message 2, version 1 intacte) ; ajout incrémental (`1` insertion, `3` réutilisations) ; modification de `href` à texte visible constant (`source_version=2` créée).
  - Trigger SQL d’immuabilité vérifié : rejet de `DELETE` et de `UPDATE` sur `raw_text` avec `SQLSTATE 55000`.
  - Interruption après le premier lot (`max_batches=1`), journalisation de l’état `FAILED` avec les compteurs du lot commité, puis reprise complète sans doublon et journalisation explicite d’un format de texte invalide dans `raw.ingestion_anomalies` (`COMPLETED_WITH_ANOMALIES`).
  - Lecture des métadonnées racine placées après `messages[]`.
