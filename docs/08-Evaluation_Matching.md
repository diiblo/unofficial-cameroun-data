# Protocole d’évaluation et diagnostic de calibration du rapprochement

Étape du Gate 8 du 23 novembre 2026, en complément du [rapprochement et de la revue ordinaire](08-Matching_Revue.md) et des [corrections canoniques](08-Corrections_Canoniques.md). Les modules [matching_evaluation.py](../src/telegram_data/matching_evaluation.py) et [matching_probe.py](../src/telegram_data/matching_probe.py), la commande `telegram-data match evaluate` et les scripts [prepare_matching_evaluation.py](../scripts/prepare_matching_evaluation.py) et [run_matching_calibration.py](../scripts/run_matching_calibration.py) séparent les métriques de proposition, l’automatisation et la couverture technique, sans mélanger les brouillons IA avec les références revues humainement.

## Commandes

Le benchmark courant de calibration est `data/private/gate8/calibration/v2/benchmark.json` (30 paires revues). Sur Fedora/Kiri, le conteneur de diagnostic utilise le réseau hôte pour joindre Ollama sur sa boucle locale, sans modifier son écoute. Il ne se connecte pas à PostgreSQL et ne publie aucun port. Choisir un dossier privé neuf pour chaque configuration de benchmark, modèle et prompt ; réutiliser ce même dossier pour reprendre un lot partiel :

```bash
docker compose run --rm --no-deps calibration \
  --benchmark /app/data/private/gate8/calibration/v2/benchmark.json \
  --matching /app/data/private/gate1/review/v3/matching_review_v3.json \
  --sources /app/data/private/gate1/matching/v1/matching_messages.json \
  --output-dir /app/data/private/gate8/calibration/run_v4 \
  --timeout 180 --max-new-extractions 1

# À lancer seulement lorsque predictions.json existe après la dernière tranche :
docker compose run --rm --no-deps \
  --volume "$PWD/data/private/gate8/calibration/v2:/reference:ro" \
  --volume "$PWD/data/private/gate8/calibration/run_v4:/predictions:ro" \
  app match evaluate --benchmark /reference/benchmark.json --predictions /predictions/predictions.json --json
```

Le service `calibration` du [Compose](../compose.yaml) utilise l’image de tests et ne démarre que sur demande. Chaque commande traite au plus **une nouvelle publication par défaut** (`--max-new-extractions`) et écrit un statut `PARTIAL_EXTRACTIONS` lorsque le lot reste incomplet. Les résultats `predictions.json` et `metrics.json` ne sont écrits qu’une fois toutes les publications tentées. Le cache `extraction_cache.json` est remplacé atomiquement dans le dossier privé : les succès sont repris seulement si le benchmark, le digest du modèle et la version du prompt correspondent ; les échecs restent retentables et seuls leurs codes sont enregistrés. Un cache invalide ou incompatible arrête la commande sans l’écraser ; choisir alors un nouveau dossier privé. L’image `telegram-data-tests:gate2` doit être reconstruite après toute modification du code. `match evaluate` fonctionne hors ligne, sans connexion PostgreSQL ni appel Ollama. Le backfill applicatif dispose de son [propre chemin local](02-Docker.md) vers les deux services.

## Règles de mesure (`matching-metrics-v1`)

1. **Séparation des partitions et exclusion des brouillons** :
   - Le contrat `matching-benchmark-v1` vérifie la provenance (`matching_sha256`, `sources_sha256`, `groups_sha256`) et l’appartenance des deux messages de chaque paire au même groupe de partition.
   - Une évaluation `HOLDOUT` exige `manifest_status == "FROZEN"`, `criteria_status == "FROZEN"` et uniquement des paires `VALIDATED` (`HUMAN_REVIEWED` avec `annotator_id` non vide).
   - En `CALIBRATION`, les paires `DRAFT` (`AI_PROPOSED`) restent dans le benchmark pour la comptabilité de couverture (`excluded_drafts`) mais sont exclues des références évaluées ; toute prédiction portant sur un brouillon est refusée.
2. **Dénominateurs complets et non-vacuité** :
   - Les prédictions manquantes (`MISSING`) et les échecs techniques (`ERROR`, ex. `EXTRACTION_FAILED` ou `FOCUS_CANDIDATE_UNRESOLVED`) restent dans le dénominateur de `decision_accuracy` et de `update_recall`.
   - Sous la politique pilote `v1-review-first-001` (`requires_review=True` pour toutes les propositions), `automation.association_count` vaut `0` : `automation.precision` et `automation.false_fusion_rate` valent donc `null` (et jamais `1.0` par vacuité), tandis que `automation.false_fusions` vaut `0`.
   - `gate_passed` reste `null` tant que l’évaluation porte sur la calibration ou que les critères finaux ne sont pas gelés.
3. **Sonde de calibration sans fuite (`run_pairwise_calibration`)** :
   - La sonde n’envoie aux modèles que les textes des sources appartenant aux paires `VALIDATED`, sans transmettre le label ni l’extrait `event_focus` au prompt d’extraction.
   - `select_focus_candidate` sélectionne après extraction et validation déterministe le candidat dont au moins une preuve recoupe la position exacte de `event_focus` dans `clean_text`. Si aucun candidat ou plusieurs candidats recoupent le passage, la paire est enregistrée en échec technique (`FOCUS_CANDIDATE_UNRESOLVED`) sans inventer de fait.
   - La sonde s’exécute en mémoire sans écrire dans les tables métier PostgreSQL et déclare explicitement ses limites (`PAIRWISE_BASELINE_IS_SIMULATED`, `NO_PGVECTOR_RECALL_MEASURE`, `NO_CANONICAL_WRITE`, `NO_ACCEPTED_IMPACT_MEASURE`).

## Diagnostic réel sur les 30 paires validées de calibration

Après un premier essai initial sur 3 paires (`data/private/gate8/calibration/v1/`), la revue humaine complète des 30 paires par `diiblo` (`review/v3/matching_review_v3.json`, `evaluation_groups/v3/groups_manifest.json`) a permis de générer le benchmark complet `data/private/gate8/calibration/v2/benchmark.json` (`benchmark_sha256 = 778aed11f499eb271ad97a7bae2e589c971664f9a7cb51eb4e077c42271cd492`) couvrant **30 paires validées sur 30** (`8 SAME_EVENT`, `14 UPDATE`, `8 DISTINCT_EVENT`, soit 47 publications sources distinctes et `0` brouillon exclu).

En parallèle, le raccordement des preuves ([extraction.py](../src/telegram_data/extraction.py)) et la reprise de la sonde de calibration ([matching_probe.py](../src/telegram_data/matching_probe.py)) ont été consolidés :
- Le prompt `extract-v2`, la taille de segment par défaut (`max_chunk_chars=6000`) et la tolérance aux variantes d’espaces ou d’apostrophes autour de la ponctuation permettent d’extraire en un seul appel les témoignages longs $\le 4\,096$ caractères sans jamais joindre deux mots distincts ni inventer de citation absente.
- `select_focus_candidate` conserve l’exigence stricte qu’au moins une citation `evidence` du candidat validé recoupe les offsets exacts `[start_offset, end_offset)` du passage cible `event_focus`.
- Le cache disque `extraction_cache.json` est écrit atomiquement, vérifie `benchmark_sha256`, `extraction_digest` et `prompt_version` (refus explicite en cas d’incompatibilité sans écraser le fichier), conserve les succès (`42` publications) et les codes d’échec (`5` publications), et permet un traitement par tranches (`--max-new-extractions`, statut `PARTIAL_EXTRACTIONS` tant que des publications restent non tentées).

L’exécution complète du diagnostic sur les **47 publications / 30 paires validées** (`data/private/gate8/calibration/v2/predictions.json` et `metrics.json`) avec `qwen2.5:7b` (digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`, `extract-v2`) et `qwen3-embedding:4b` (2 560 dimensions, `sig-v1`) produit `predictions_sha256 = 2e2a9bc3500b160f5b4b91b5d690ddddcb417484f4c22395c05e97f956d842d8` :

| Mesure | Valeur observée (`calibration/v2/`, 30 paires validées) |
| --- | --- |
| `total_pairs` / `validated_pairs` / `excluded_drafts` | `30` / `30` / `0` |
| `extraction_messages` (`entries` / `failures`) | `47` (`42` / `5`) |
| `successful_predictions` / `technical_failures` | `12` / `18` |
| `prediction_coverage` | `0.40` (`12 / 30`) |
| `review.oriented_cases` / `review.orientation_rate` | `12` / `1.0` (`100 %` des paires résolues orientées en revue humaine) |
| `automation.false_fusions` / `automation.false_fusion_rate` | `0` / `null` (**0 fausse fusion automatique**) |
| `gate_passed` | `null` (`CALIBRATION_DIAGNOSTIC`) |

Enseignements du diagnostic complet sur les 30 paires :

1. **Résolution des 3 paires initialement en échec au V1 (`match-001`, `match-026`, `match-028`)** : les trois paires du diagnostic initial passent désormais avec succès sous l’exigence stricte de preuve recoupant `event_focus` (`match-001` `SAME_EVENT` : cosinus `0.8675`, `match-026` `UPDATE` : cosinus `0.9505`, `match-028` `DISTINCT_EVENT` : cosinus `0.6023` avec blocages `EVENT_TYPE_CONFLICT` et `EVENT_SUBTYPE_CONFLICT`).
2. **Séparation vectorielle (`qwen3-embedding:4b` + `sig-v1`) et garde-fous déterministes sur les 12 paires résolues (`4 SAME_EVENT`, `6 UPDATE`, `2 DISTINCT_EVENT`)** :
   - Sur les 10 paires `SAME_EVENT` et `UPDATE` résolues (`match-001`, `004`, `006`, `007`, `010`, `011`, `015`, `016`, `026`, `029`), la similarité cosinus entre signatures `sig-v1` s’établit entre **`0.8389` et `0.9505`** (ex. `match-004`/`026` Koumassi : `0.9505`, `match-029` Mbankolo : `0.9253`, `match-011` Dschang : `0.9112`, `match-016` Mamfe : `0.9037`).
   - Sur les 2 paires `DISTINCT_EVENT` résolues (`match-023` : `0.7729`, `match-028` : `0.6023`), la similarité cosinus est nettement plus basse et les conflits structurés (`EVENT_TYPE_CONFLICT`, `EVENT_SUBTYPE_CONFLICT`, `CITY_CONFLICT`) sont explicitement détectés.
3. **Orientation systématique en revue (`MISSING_DATE_OR_LOCATION`) et diagnostic des 18 échecs techniques amont** :
   - Les 12 paires résolues reçoivent `decision = REVIEW_REQUIRED` (`reason_code = MISSING_DATE_OR_LOCATION`) car la date ou la ville n’est pas toujours répétée dans les deux messages d’une paire : la politique conservatrice `v1-review-first-001` s’abstient de trancher sans humain (`abstentions = 12`, `false_fusions = 0`).
   - Les 18 échecs techniques (conservés au dénominateur) se répartissent entre 4 paires en `EXTRACTION_FAILED` (`match-002`, `024`, `027`, `030`, liées à 5 publications où un champ extrait manque de citation de preuve) et 14 paires en `FOCUS_CANDIDATE_UNRESOLVED` (10 publications brèves où `qwen2.5:7b` retourne `candidates = []` et 5 publications où le candidat unique extrait porte ses preuves dans le corps du message hors de la ligne de titre `event_focus`).

## Vérifications et travaux restants pour le Gate 8

- **195 tests unitaires** réussis sans réseau dans le conteneur `tests`, dont les cas de [test_matching_evaluation.py](../tests/unit/test_matching_evaluation.py) couvrant la non-vacuité de la politique manuelle, le maintien des erreurs techniques au dénominateur, le rejet des références obsolètes, l’absence de fuite de labels, le refus d’un candidat unique sans preuve sur `event_focus`, la reprise atomique par tranches (`PARTIAL_EXTRACTIONS`) et le refus d’un cache incompatible sans écrasement.
- **39 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests`.
- Le passage final du Gate 8 reste subordonné à l’amélioration du rappel d’extraction sur les brèves courtes, au gel des seuils et à l’évaluation unique sur le jeu final `HOLDOUT` du Gate 1.
