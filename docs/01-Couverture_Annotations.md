# Couverture du jeu annoté

Diagnostic du 22 novembre 2026 sur les 100 annotations de `review/v2/`, après intégration des indications de `diiblo`. Le [script d’audit](../scripts/audit_annotation_coverage.py) vérifie les annotations et les empreintes des textes avant de compter les seules annotations validées.

Mise à jour après les réponses dans le complément et la confirmation finale du 28 novembre 2026 : le jeu intégré (`review/coverage_v2/`) contient désormais **109 messages, tous validés humainement (`109/109`, `0` brouillon)**, dont 44 publications pertinentes, 65 exclusions et 53 mentions d’événements validées. Les huit catégories sont représentées parmi les annotations validées. Les résultats ci-dessous conservent le diagnostic initial ; la section finale décrit l’intégration V1 et V2.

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

## Intégration des réponses au complément

Les neuf réponses de `diiblo` sont conservées dans le rapport relu et transcrites dans `data/private/gate1/coverage/review_decisions_v1.json`. Le [script d’intégration](../scripts/integrate_coverage_review.py) vérifie les empreintes, l’identité de chaque fiche, le texte source et la reproduction exacte du commentaire. Il produit une nouvelle collection sans modifier les 100 annotations initiales.

Les sorties V1 sont conservées sous `data/private/gate1/review/coverage_v1/` ; la version courante du 28 novembre 2026 est sous `data/private/gate1/review/coverage_v2/` (produite avec `review_decisions_v2.json`) : `extraction_sample.json`, `extraction_review.json`, `coverage.json` et `ANNOTATIONS_INTEGREES.md`.

Résultats en `coverage_v2/` : **109 messages, 109 annotations validées (`status="HUMAN_REVIEWED"`, `0` brouillon)**, 44 publications pertinentes, 65 exclusions et **53 mentions d’événements validées**. Les huit catégories sont présentes parmi les validations : `CRIME=27`, `ARMED_CONFLICT=4`, `CIVIL_UNREST=2`, `SECURITY_OPERATION=3`, `ACCIDENT=4`, `DISASTER=4`, `DISAPPEARANCE=3`, `OTHER_PUBLIC_SAFETY=6`. Trois messages pertinents publiés en 2023 sont désormais couverts (`2023: 3`, `2024: 19`, `2025: 9`, `2026: 13`). Vingt sous-types sont couverts et 22 sous-types restent sans exemple validé dans ce lot de calibration.

Les arbitrages sont intégrés comme suit :

- Deux éboulements au même endroit (`32207`) donnent deux événements et deux morts par occurrence. Le total sur douze mois n’est pas ajouté aux deux bilans.
- La grève salariale sans violence rapportée (`4172`) est exclue conformément à la préférence du relecteur. Les violences et bilans survenus dans un contexte de mobilisation (`31473`) restent admissibles.
- Les bilans de morts, blessés, arrestations et enlèvements restent séparés et attribués à leurs sources.
- Le lieu d’une attaque (`304`, Ladary) reste distinct de l’hôpital où une victime décède (Fotokol) ; la date du décès n’est pas automatiquement celle de l’attaque.
- Les quatre annotations prudentes (`301` inondation à Douala avec `missing_count=1` et `death_count=null`, `16686` éboulement à Logbessou avec deux manœuvres bloqués sous terre et `death_count=null`, `1889` disparition à Japoma avec `missing_count=1`, `3148` enfant disparue à Yaoundé avec `missing_count=1` et demande de rançon anonyme en contexte) sont confirmées et validées par `diiblo` le 28 novembre 2026 dans le respect de la règle « aucun décès inventé sans confirmation textuelle ».

Les liens éventuels avec d’autres publications et les groupes restent à réconcilier avant partitionnement. La couverture complète, les paires et les critères de passage du Gate 1 restent ouverts.

```bash
python3 scripts/integrate_coverage_review.py \
  --sample data/private/gate1/extraction_sample.json \
  --annotations data/private/gate1/review/v2/extraction_review_v2.json \
  --candidates data/private/gate1/coverage/v2/coverage_candidates.json \
  --report data/private/gate1/coverage/v2/COMPLEMENT_A_ANNOTER.md \
  --plan data/private/gate1/coverage/review_decisions_v1.json \
  --output-dir data/private/gate1/review/coverage_v1
```

Contrôles : 71 tests réussis ; fusion sur copies, provenance, refus des sources modifiées et commentaires mal attribués, conservation des hypothèses et exclusion des brouillons des compteurs de couverture. Une relance identique ne réécrit pas les sorties.
