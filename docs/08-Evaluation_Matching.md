# Protocole d’évaluation et diagnostic de calibration du rapprochement

Étape du Gate 8 du 23 novembre 2026, en complément du [rapprochement et de la revue ordinaire](08-Matching_Revue.md) et des [corrections canoniques](08-Corrections_Canoniques.md). Les modules [matching_evaluation.py](../src/telegram_data/matching_evaluation.py) et [matching_probe.py](../src/telegram_data/matching_probe.py), la commande `telegram-data match evaluate` et les scripts [prepare_matching_evaluation.py](../scripts/prepare_matching_evaluation.py) et [run_matching_calibration.py](../scripts/run_matching_calibration.py) séparent les métriques de proposition, l’automatisation et la couverture technique, sans mélanger les brouillons IA avec les références revues humainement.

## Commandes

Le benchmark courant de calibration est `data/private/gate8/calibration/v2/benchmark.json` (30 paires revues). Sur Fedora/Kiri, le conteneur de diagnostic peut utiliser le réseau hôte pour joindre Ollama sur sa boucle locale, sans modifier son écoute. Il ne se connecte pas à PostgreSQL et ne publie aucun port. Choisir un nouveau répertoire privé pour chaque exécution :

```bash
docker compose run --rm --no-deps calibration \
  --benchmark /app/data/private/gate8/calibration/v2/benchmark.json \
  --matching /app/data/private/gate1/review/v3/matching_review_v3.json \
  --sources /app/data/private/gate1/matching/v1/matching_messages.json \
  --output-dir /app/data/private/gate8/calibration/run_v3 \
  --timeout 180

docker compose run --rm --no-deps \
  --volume "$PWD/data/private/gate8/calibration/v2:/reference:ro" \
  --volume "$PWD/data/private/gate8/calibration/run_v3:/predictions:ro" \
  app match evaluate --benchmark /reference/benchmark.json --predictions /predictions/predictions.json --json
```

Le service `calibration` du [Compose](../compose.yaml) utilise l’image de tests et ne démarre que sur demande. La première commande charge les modèles et lance des inférences. Elle écrit aussi `extraction_cache.json` dans le dossier privé de sortie : les succès sont repris seulement si le benchmark, le digest du modèle et la version du prompt correspondent ; les échecs restent retentables et seuls leurs codes sont enregistrés. L’image `telegram-data-tests:gate2` doit être reconstruite après toute modification du code. `match evaluate` fonctionne hors ligne, sans connexion PostgreSQL ni appel Ollama, et refuse de recopier un contenu JSON invalide dans sa sortie. Le backfill applicatif reste sur le réseau Compose et ne bénéficie pas de ce chemin de calibration.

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

## Diagnostic réel sur les 3 paires validées de calibration

Le benchmark privé `data/private/gate8/calibration/v1/benchmark.json` (`benchmark_sha256 = d3657d7dcd3c9eb18716c9e75303ef408987061e748aad68efbb34c9743e1e04`) couvre les 30 paires de calibration : **3 paires validées** par `diiblo` (`match-001` `SAME_EVENT`, `match-026` `UPDATE`, `match-028` `DISTINCT_EVENT`, soit 6 publications sources) et **27 brouillons exclus**.

L’exécution réelle de `run_matching_calibration.py` dans Docker avec `qwen2.5:7b` (digest `845dbda0ea48ed749caafd9e6037047aa19acfcfd9e6037047aa19acfcfd82e704d7ca97d631a0b697e`, `extract-v1`) et `qwen3-embedding:4b` (`sig-v1`) produit `predictions_sha256 = aa1d24c7c90f6e8fe1b287d3909494113be75b668184710d4a456ece30faf56a` :

| Mesure | Valeur observée |
| --- | --- |
| `total_pairs` / `validated_pairs` / `excluded_drafts` | `30` / `3` / `27` |
| `extraction_messages` / `successful_extraction_ms` | `6` / `124 180 ms` |
| `successful_predictions` / `technical_failures` | `0` / `3` |
| `prediction_coverage` / `proposals.decision_accuracy` | `0.0` / `0.0` |
| `automation.false_fusions` / `automation.false_fusion_rate` | `0` / `null` |
| `gate_passed` | `null` (`CALIBRATION_DIAGNOSTIC`) |

Détail des trois échecs techniques relevés sans masquage :

- `match-001` (`SAME_EVENT`) et `match-028` (`DISTINCT_EVENT`) : `FOCUS_CANDIDATE_UNRESOLVED` (les preuves retenues sur le candidat extrait ne recoupaient pas l’empan exact `event_focus` de l’un des deux messages de la paire).
- `match-026` (`UPDATE`) : `EXTRACTION_FAILED` (rejet du contrat strict de preuves d’extraction sur l’une des deux publications).

Aucune fausse fusion automatique n’est produite (`false_fusions = 0`), et ces échecs amont d’extraction ou d’alignement du passage cible abaissent explicitement `prediction_coverage` et `decision_accuracy` à `0.0` au lieu d’être ignorés.

## Vérifications et travaux restants pour le Gate 8

Le 29 novembre 2026, l’essai du benchmark `v2` de 30 paires a été interrompu après deux extractions échouées à environ deux minutes chacune, sans résultat réussi en cache à ce stade. Une relance avec un délai HTTP de 30 secondes a d’abord enregistré `OLLAMA_UNREACHABLE` sur une publication (code qui couvrait aussi les délais dépassés à ce moment). Le délai imposé au client Docker n’a pas arrêté immédiatement son conteneur : celui-ci a été arrêté explicitement puis supprimé automatiquement. Le cache privé contient finalement deux extractions réussies et aucun conteneur de calibration ne tourne encore. Le fournisseur distingue désormais `OLLAMA_TIMEOUT` et `OLLAMA_UNREACHABLE` ; le premier code observé ne permet pas de déterminer rétroactivement lequel s’est produit. Aucun score du lot complet n’est disponible. Le diagnostic complet reste ouvert et ne justifie aucun passage de Gate.

- **191 tests unitaires** réussis sans réseau dans le conteneur `tests`, dont les cas de [test_matching_evaluation.py](../tests/unit/test_matching_evaluation.py) couvrant la non-vacuité de la politique manuelle, le maintien des erreurs techniques au dénominateur, le rejet des références obsolètes, l’absence de fuite de labels et la reprise sûre du cache.
- **39 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests`.
- Le passage final du Gate 8 reste ouvert dans l’attente du diagnostic complet des 30 paires validées, de l’amélioration du rappel d’extraction sur les passages cibles et du gel du jeu final du Gate 1.
