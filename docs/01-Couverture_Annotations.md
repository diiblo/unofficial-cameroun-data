# Couverture du jeu annoté

Diagnostic du 22 novembre 2026 sur les 100 annotations de `review/v2/`, après intégration des indications de `diiblo`. Le [script d’audit](../scripts/audit_annotation_coverage.py) vérifie les annotations et les empreintes des textes avant de compter les seules annotations validées.

## Résultats

Les 100 messages comprennent 36 publications pertinentes et 64 exclusions. Les 44 événements extraits sont des mentions, avec des répétitions entre publications, et non 44 faits canoniques indépendants.

| Catégorie | Mentions validées |
| --- | ---: |
| `CRIME` | 27 |
| `ARMED_CONFLICT` | 2 |
| `CIVIL_UNREST` | 1 |
| `SECURITY_OPERATION` | 3 |
| `ACCIDENT` | 4 |
| `DISASTER` | 0 |
| `DISAPPEARANCE` | 1 |
| `OTHER_PUBLIC_SAFETY` | 6 |

Sept catégories sur huit sont présentes. Les enlèvements représentent 12 des 27 mentions de crimes ; les opérations de sécurité couvrent uniquement `ARREST_OPERATION`. Dix-huit sous-types sont présents et 24 sont absents. L’absence d’une classe dans ce jeu n’indique pas son absence dans l’export.

Les publications couvrent 2023 à 2026 : 11, 39, 28 et 22 messages. Parmi les messages pertinents, la répartition est respectivement 0, 18, 8 et 10. Ce sont des années de publication en UTC, distinctes des dates des faits. Le complément vise aussi des récits publiés en 2023.

Une région n’est explicitement renseignée que dans quatre mentions : deux formes brutes `l’Extrême-Nord`, une `Sud` et une `l’Ouest`. Les 40 autres ne sont pas géolocalisées par déduction dans cet audit. La couverture géographique reste à enrichir ; ces chiffres ne mesurent pas les régions réellement représentées par les villes et localités citées.

Vingt-deux mentions n’ont pas d’expression brute de date du fait. Six messages contiennent plusieurs événements. Les annotations déclarent 42 groupes, dont un répété dans plusieurs publications : ces groupes provisoires ne prouvent pas que toutes les mentions d’un même fait ont été réconciliées.

## Complément ciblé préparé

Une première recherche par mots-clés a montré des faux positifs : référence politique à un conflit, usage courant du mot « manifestation », suspect en fuite plutôt que personne disparue. Ce premier lot reste conservé sous `coverage/v1/` pour traçabilité.

Après lecture des pistes, neuf publications sont sélectionnées sous `data/private/gate1/coverage/v2/` : trois pistes de catastrophes, deux de troubles civils, deux de conflits armés et deux de disparitions. Elles couvrent les années de publication 2023 à 2026 et comprennent notamment des régions explicitement citées, un événement rappelant deux occurrences, des dates relatives, des recherches de victimes et une demande de rançon à qualifier.

Le choix est enregistré dans `data/private/gate1/coverage/selection_v2.json`, avec l’empreinte de l’export, un motif et une citation exacte par publication. Le script contrôle les sources, les citations, l’unicité et l’absence d’identifiants ou de textes identiques à ceux du premier échantillon et des 47 sources de matching. Il ne garantit pas l’absence de récits du même fait dans ces jeux ; les liens devront être intégrés au partitionnement.

Le complément reste `UNANNOTATED`. Ses pistes ne comptent pas comme catégories validées. La sélection exploratoire ne constitue pas un jeu final indépendant : elle a déjà été consultée pour préparer ce diagnostic.

Les trois sorties sont privées :

- `coverage.json` : compteurs, lacunes et empreintes des entrées.
- `coverage_candidates.json` : neuf sources, citations, motifs et annotations non renseignées.
- `COMPLEMENT_A_ANNOTER.md` : dossier de lecture du complément.

## Reproduction et contrôles

```bash
python3 scripts/audit_annotation_coverage.py \
  --sample data/private/gate1/extraction_sample.json \
  --annotations data/private/gate1/review/v2/extraction_review_v2.json \
  --matching-sources data/private/gate1/matching/v1/matching_messages.json \
  --file docs/result.json \
  --selection data/private/gate1/coverage/selection_v2.json \
  --output-dir data/private/gate1/coverage/v2
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
```

Une sortie différente bloque l’écriture ; une relance identique conserve les fichiers. Les versions précédentes et annotations validées restent inchangées. Sans `--selection`, le script produit des pistes reproductibles par mots-clés, avec des réservoirs bornés par catégorie et année. Les quotas exploratoires ne sont pas des objectifs statistiques de validation.

Contrôles de l’étape : 66 tests réussis, dont six sur le diagnostic, l’exclusion des brouillons, les sources altérées, les pistes non annotées, les citations et doublons des sélections ciblées. Le Gate 1 reste ouvert : complément à annoter, couverture à réévaluer, paires et partitions à terminer, critères finaux à arrêter.
