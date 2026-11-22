# Annotations initiales du Gate 1

Date : 20 novembre 2026. État : 100 brouillons IA préparés et contrôlés techniquement ; aucune validation humaine. Le Gate 1 reste en cours.

Cette fiche décrit la préparation initiale. La [revue du 22 novembre](01-Revue_Humaine.md) a depuis enregistré 85 annotations validées et 15 restant à terminer dans une version distincte.

## Résultat de la préparation

Les propositions d’annotation couvrent les 100 messages de l’échantillon initial, qui reste inchangé. Chaque brouillon conserve le lien à sa source, les champs du contrat d’extraction, des citations exactes et les points à revoir. Les cas non tranchés gardent `is_relevant=null` et `events=null` ; ils ne sont pas assimilés aux messages sans événement.

| Mesure | Résultat provisoire |
| --- | --- |
| Messages avec brouillon | 100 |
| Messages proposés pertinents | 33 |
| Messages proposés sans fait admissible | 58 |
| Messages dont la pertinence ou la granularité reste à arbitrer | 9 |
| Propositions d’événements | 40, dont des mentions d’un même fait dans plusieurs publications. |
| Statut `DRAFT` | 100 |
| Annotations validées humainement | 0 |
| Partitions calibration/évaluation attribuées | Aucune |

Ces chiffres décrivent les propositions sur un échantillon exploratoire. Ils ne mesurent ni la qualité du modèle pilote Qwen ni le nombre de faits distincts de l’historique.

La couverture proposée comprend sept catégories : crimes, opérations de sécurité, sécurité publique autre, troubles civils, accidents, conflits armés et disparitions. Aucun exemple n’est proposé dans `DISASTER`. Il faudra compléter cette couverture et vérifier chaque qualification après revue humaine.

## Fichiers disponibles

Les livrables contenant des textes et références de personnes restent sous `data/private/gate1/annotations/`, exclu du versionnement et des builds Docker :

- `extraction_draft_v1.json` : propositions structurées, empreinte de l’échantillon et notes de revue.
- `ANNOTATIONS_A_REVOIR.md` : dossier lisible avec le texte de chaque message et son annotation proposée.

Le fichier original `data/private/gate1/extraction_sample.json` reste `UNANNOTATED`. Les 30 pistes du fichier `matching_pairs_to_review.json` restent également sans label : la préparation des annotations d’extraction ne les transforme pas en jeu de matching validé.

## Points prioritaires de revue

| Messages de l’échantillon | Décision à prendre |
| --- | --- |
| `message-30408`, `message-17297`, `message-5148` | Définir si les coupures ou absences chroniques d’électricité entrent dans le périmètre et à quelle granularité. |
| `message-2208` | Définir le traitement d’un refus de visite en prison sans autre incident décrit. |
| `message-32744`, `message-17767` | Traiter les bilans nationaux et les récits historiques sans les convertir artificiellement en un fait unique ou multiplier leurs impacts. |
| `message-18100` | Arbitrer une allégation dont le texte ne permet pas d’établir la nature du fait ; ne rien inférer de la vidéo. |
| `message-26821` | Arbitrer la qualification d’un incident électoral et son inclusion dans la taxonomie. |
| `message-14360` | Séparer les faits, mentions judiciaires et temporalités d’un récit complexe avant de proposer des événements. |

Les autres brouillons nécessitent aussi une revue. Les points signalés incluent les accusations attribuées à une source, les nombres exprimés par énumération, les lieux de résidence ou de recueil distincts du lieu des faits, les titres qui dépassent ce que décrit le témoignage et les dates historiques distinctes des dates de publication.

Les messages `6847`, `6848` et `6849` apparaissent comme trois parties d’un même témoignage. Le groupe provisoire `draft-student-2022` les relie pour la revue ; il ne constitue pas une décision canonique de fusion. La date présente dans la première partie n’est pas injectée dans les annotations des parties qui ne la mentionnent pas. Une fois le rapprochement confirmé, ces mentions devront rester ensemble lors du partitionnement des jeux.

## Contrôles reproductibles

La [taxonomie V3](../taxonomy/v3.json) reprend les catégories, sous-catégories et tags de la spécification données V4.4 §3, sans nouvelle classe. Le script [annotation_review.py](../scripts/annotation_review.py) effectue les contrôles techniques du jeu d’annotations :

- Empreinte de l’échantillon et liens de source, sans doublon ni message oublié.
- Champs du contrat, correspondance type/sous-type et tags autorisés.
- Impacts entiers non négatifs ou inconnus, sans accepter un booléen comme compteur.
- Citations présentes exactement dans le texte source et preuves fournies pour les champs critiques renseignés.
- Distinction entre brouillon IA, cas à arbitrer et déclaration de revue humaine attribuée.
- Cohérence des groupes renseignés lorsqu’une partition est attribuée.

Ces contrôles ne jugent pas l’interprétation des citations, l’exhaustivité des faits extraits ou la véracité d’une accusation. Le contrôle des groupes porte sur les liens déjà renseignés ; il ne détecte pas à lui seul toutes les mentions d’un même fait. Le script ne modifie pas les annotations et ne prononce aucune validation humaine.

Depuis la racine du projet :

```bash
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
python3 scripts/annotation_review.py --sample data/private/gate1/extraction_sample.json --annotations data/private/gate1/annotations/extraction_draft_v1.json
python3 scripts/annotation_review.py --sample data/private/gate1/extraction_sample.json --annotations data/private/gate1/annotations/extraction_draft_v1.json --report data/private/gate1/annotations/ANNOTATIONS_A_REVOIR.md
```

Résultat attendu pour cette version : `records=100`, `draft=100`, `relevant=33`, `not_relevant=58`, `unresolved=9`, `events=40`. La suite comprend **20 tests réussis**, dont 10 sur le lecteur exploratoire et 10 sur les annotations. Le rapport refuse d’écraser un fichier dont le contenu diffère ; après modification des annotations, choisir un nouveau nom de rapport.

## Suite du travail

Relire et corriger les propositions selon le [protocole d’annotation](PROTOCOLE_ANNOTATION.md), en commençant par les neuf cas à arbitrer. Conserver les brouillons et les corrections sous des versions distinctes. Un opérateur réel renseigne son identité et la méthode de revue lorsqu’il valide une annotation ; aucun auteur humain n’est attribué aux propositions produites par Codex.

Compléter ensuite la couverture métier et le jeu distinct de paires, puis définir les partitions et les objectifs de qualité avant les évaluations finales. Le [suivi](SUIVI_PROGRESSION.md) et la [checklist](CHECKLIST.md) conservent ces validations ouvertes.
