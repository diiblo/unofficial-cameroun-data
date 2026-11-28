# Groupes de partition et préparation de l’évaluation

Préparation du 22 novembre 2026, mise à jour le 28 novembre 2026 (`evaluation_groups/v3/`). Les jeux explorés sont affectés à la calibration dans un manifeste distinct ; les annotations et labels d’origine sont conservés. Le manifeste reste `NOT_FROZEN` dans l’attente de l’annotation du lot réservé `HOLDOUT`, et le Gate 1 reste ouvert.

## Résultat

| Mesure | Effectif (`evaluation_groups/v3/`) |
| --- | ---: |
| Publications sources distinctes, extraction et matching réunis | 147 |
| Publications communes aux deux tâches | 9 |
| Publications liées réservées, sans source ajoutée ni annotation | 2 |
| Groupes de partition conservateurs | 118 |
| Groupes comprenant plusieurs publications | 20 |
| Annotations d’extraction utilisables comme références (`VALIDATED`) | 109 |
| Paires validées avec label tranché (`VALIDATED`) | 30 |
| Publications affectées au jeu final `HOLDOUT` | 0 |

Les 109 messages d’extraction et les 47 sources de matching se recoupent sur neuf publications. Le graphe contient 149 identifiants en comptant les deux réservations externes. Suite à la validation complète du 28 novembre 2026 (`review/coverage_v2/` et `review/v3/`), les **109 annotations d’extraction** et les **30 paires de rapprochement** sont toutes validées humainement et éligibles comme références de calibration (`0` brouillon restant).

## Règles de regroupement

Le [script de préparation](../scripts/prepare_evaluation_groups.py) contrôle les annotations, les paires, les empreintes et les identités de canal. Un même identifiant partagé entre tâches doit correspondre au même texte.

Les composantes relient :

- Les publications partageant un identifiant de groupe de fait déclaré, même encore provisoire.
- Les deux côtés de chaque paire, y compris les paires de faits distincts et incertains : leurs sources ont été examinées ensemble.
- Les textes non vides strictement identiques sous des identifiants distincts. Les textes vides ne créent aucun lien.
- Les suites possibles déclarées dans le relevé privé de liens prudents. Deux publications supplémentaires sont réservées sans être intégrées comme sources annotées.

Tous les événements d’un message restent dans le même groupe de partition. Les liens se propagent transitivement entre les deux tâches. Un groupe de partition n’est pas une fusion d’événements : une comparaison négative ou une suite possible peut contraindre l’évaluation sans établir un fait commun.

Le manifeste décrit uniquement les liens connus. Il ne détecte pas toutes les paraphrases, les anciennes éditions ou les reprises d’un récit. La réconciliation des autres liens reste nécessaire avant un gel final.

## Calibration et jeu final

Les publications actuelles ont été consultées pour préciser le périmètre, les catégories et les règles. Leur affectation est donc `CALIBRATION`, y compris les publications réservées comme suites possibles. Un tirage aléatoire parmi elles ne créerait pas un jeu final indépendant.

Le `HOLDOUT` devra être constitué avec d’autres faits, contrôlés contre les groupes déjà explorés, puis annotés et gelés selon le protocole avant tout réglage basé sur leurs résultats. Aucune proportion finale n’est fixée par ce manifeste. Les fichiers d’annotation conservent leur `split=null` ; les affectations préparatoires sont portées par le manifeste et ne constituent pas un gel.

Le contrôle des affectations exige que chaque identifiant apparaisse exactement une fois et que tous les membres d’un groupe reçoivent la même partition. Le préparateur refuse une déclaration `HOLDOUT` déjà portée par les entrées de ce corpus exploré.

## Livrables privés et reproduction

`data/private/gate1/evaluation_related_links_v1.json` conserve deux liens proposés, avec motifs et empreinte d’export. Ces liens ne sont pas des validations métier. La sortie actuelle est `data/private/gate1/evaluation_groups/v3/groups_manifest.json` (et le benchmark de matching associé est `data/private/gate8/calibration/v2/benchmark.json`, `benchmark_sha256 = 778aed11f499eb271ad97a7bae2e589c971664f9a7cb51eb4e077c42271cd492`). Les versions antérieures restent sous `evaluation_groups/v1/` et `v2/`.

Le manifeste contient les empreintes des entrées, les identifiants stables de groupes, leurs membres, les motifs de chaque lien et l’éligibilité des références par tâche. Le script refuse d’écraser une sortie différente ou d’écrire hors du répertoire privé.

```bash
python3 scripts/prepare_evaluation_groups.py \
  --sample data/private/gate1/review/coverage_v1/extraction_sample.json \
  --annotations data/private/gate1/review/coverage_v1/extraction_review.json \
  --sources data/private/gate1/matching/v1/matching_messages.json \
  --matching data/private/gate1/review/v2/matching_review_v2.json \
  --related-links data/private/gate1/evaluation_related_links_v1.json \
  --output-dir data/private/gate1/evaluation_groups/v2
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
```

Contrôles : 79 tests réussis, dont huit sur les regroupements entre tâches, les paires négatives et incertaines, les textes vides, les copies exactes, les identifiants stables, les sources contradictoires, les réservations et les affectations incompatibles. Une relance identique conserve les sorties. Les paires restantes, le jeu final indépendant, le gel et les critères de passage du Gate 1 restent à finaliser.
