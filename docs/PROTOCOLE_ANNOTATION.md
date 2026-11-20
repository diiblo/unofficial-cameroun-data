# Protocole d’annotation et d’évaluation

Ce protocole accompagne le Gate 1. Il prépare une référence contrôlée pour évaluer l’extraction et le rapprochement ; une sélection automatique ou une annotation proposée par une IA ne vaut pas validation humaine.

## Préparer la revue

Les textes et pistes de paires sont dans `data/private/gate1/`. Les états d’annotation sont `UNANNOTATED`, `DRAFT` et `VALIDATED`, indépendamment des statuts des futurs jobs et dossiers de revue. Une annotation validée doit porter une identité d’opérateur réelle et une justification lorsqu’un arbitrage est nécessaire.

Les [annotations initiales](01-Annotations_Initiales.md) sont disponibles dans un fichier distinct, `data/private/gate1/annotations/extraction_draft_v1.json`, et un dossier de lecture `ANNOTATIONS_A_REVOIR.md` dans le même répertoire. L’échantillon initial reste inchangé. Les cas à arbitrer peuvent conserver `is_relevant=null` et `events=null` uniquement au stade du brouillon ; ils ne sont pas des sorties conformes du futur contrat IA strict et ne peuvent pas servir de références validées.

Le script `scripts/annotation_review.py` contrôle la structure et les citations sans approuver leur sens. Les propositions portent `annotation_method=AI_PROPOSED` et `annotator_id=null`. Après une revue humaine effective, une version corrigée peut porter `annotation_method=HUMAN_REVIEWED`, une identité réelle et le statut `VALIDATED`. Conserver le brouillon et les corrections sous des versions distinctes.

Une relance du script n’écrase pas un fichier différent de la nouvelle sortie calculée. Après le début de l’annotation, utiliser un nouveau répertoire pour produire une autre sélection.

## Annoter les messages

1. Lire le texte reconstruit et les métadonnées. Une référence de média non inclus ne donne aucune information visuelle exploitable. Un message vide ou de service peut être étiqueté sans fait après vérification.
2. Renseigner `annotation.is_relevant`. Sans fait admissible, utiliser `false` et `annotation.events=[]`. `events=null` signifie que l’annotation n’a pas été faite.
3. Pour un message pertinent, utiliser `true` et décrire un événement par fait distinct, avec les champs du contrat IA de la spécification données V4.4 §7. Ne pas ajouter de classe ou sous-type hors taxonomie.
4. Conserver les expressions brutes de date, heure et lieu. Un nombre absent reste `null` ; ne pas compléter un bilan à partir de connaissances extérieures. Les impacts ne sont pas supposés égaux à zéro.
5. Fournir des preuves pour les champs critiques, par exemple `{ "field": "impact.death_count", "quote": "citation exacte" }`. Une citation doit se retrouver à l’identique dans `raw_text`. Les offsets du futur texte nettoyé seront calculés après définition du nettoyage au Gate 6 ; ne pas assimiler les offsets bruts et nettoyés.
6. Attribuer un identifiant de groupe de fait par événement dans `annotation.event_group_ids`, dans le même ordre que `events`. Deux récits d’un même fait partagent ce groupe.
7. Renseigner `annotator_id`, les notes utiles et le statut. Un résultat préparé par une IA conserve `DRAFT` jusqu’à revue humaine.

L’échantillon initial privilégie la diversité des formats. Après la première annotation, compléter les catégories, lieux, périodes et récits difficiles insuffisamment couverts. Le nombre de 100 messages n’est pas une garantie de couverture ou de qualité.

## Constituer le jeu distinct de rapprochement

Les trente pistes lexicales sont un amorçage, pas un jeu de vérité terrain. Rechercher et ajouter des récits du même fait, des bilans révisés, des faits distincts très proches et des cas aux dates ou lieux incertains.

Un [premier jeu distinct de 30 paires](01-Jeu_Rapprochement.md), avec labels proposés, est maintenant disponible sous `data/private/gate1/matching/v1/`. Il élargit la sélection à 47 publications de l’export ; les premières pistes lexicales restent inchangées. Le dossier `PAIRES_A_REVOIR.md` présente les sources complètes et le passage cible de chaque comparaison. Les labels `proposed_label` restent `DRAFT` jusqu’à une revue humaine conservée dans une nouvelle version.

| Label | Interprétation |
| --- | --- |
| `SAME_EVENT` | Deux descriptions du même fait, sans mise à jour déterminante. |
| `DISTINCT_EVENT` | Faits distincts, y compris des récits très similaires. |
| `UPDATE` | Même fait avec information nouvelle ou bilan révisé. |
| `UNCERTAIN` | Données insuffisantes ou contradiction nécessitant un arbitrage. |

Pour chaque paire, renseigner `label`, `annotator_id`, `reason` et `status`. Le score `selection_score` sert uniquement à sélectionner des pistes lexicales. Pour deux faits distincts, conserver leurs groupes séparés ; ne pas leur attribuer artificiellement un groupe commun.

Dans le jeu proposé, `proposed_label` distingue explicitement une proposition du label de référence à fixer après revue. Chaque côté comporte `message_id`, `event_focus` et `evidence` ; les actualisations ajoutent `changes` avec citations avant/après et interprétation proposée. Ne pas confondre un nombre de personnes touchées avec un nombre de morts, un minimum avec un compte exact, ni une identité corrigée avec une certitude judiciaire.

Une paire multi-faits doit préciser les candidats ou passages comparés. Une paire de messages contenant plusieurs événements ne doit pas devenir une vérité de rapprochement ambiguë au niveau du message entier.

## Séparer puis geler les jeux

Les valeurs finales de `split` sont `CALIBRATION` et `HOLDOUT`. Avant de les attribuer, construire les groupes reliant toutes les mentions d’un même fait, les messages multi-faits et les messages comparés au sein des paires. Un groupe lié reste dans une seule partition. Les jeux d’extraction et de matching suivent cette convention globale pour éviter une fuite entre tâches.

Le ratio et les effectifs restent à définir selon la couverture obtenue. Conserver un manifeste local de version : empreinte de source, sélection et graine, identités d’annotation, groupes, partitions et date de gel. Les seuils, prompts et règles sont réglés sur la calibration. Le jeu final ne sert pas à leur réglage ; un nouveau réglage après sa consultation impose une nouvelle évaluation indépendante.

Les cas `UNCERTAIN` sont suivis séparément des références tranchées. Documenter leur nombre et les désaccords, plutôt que de les convertir automatiquement en doublons ou faits distincts.

## Fixer les objectifs avant les tests finaux

| Domaine | Mesures à prévoir | Objectif |
| --- | --- | --- |
| Extraction | Catégorie/sous-type, dates, lieux, impacts, nombre de faits et preuves exactes. | À fixer après le diagnostic et avant l’évaluation finale du Gate 5. |
| Recherche | Rappel des événements connus parmi les voisins, cas difficiles, effets des filtres et latence. | À fixer avant l’évaluation finale du Gate 7. |
| Matching | Précision des rapprochements, fausses fusions, actualisations correctes, couverture automatique et charge de revue. | À fixer avant l’évaluation finale du Gate 8. |

Une couverture trop faible ou des résultats insuffisants conduisent à enrichir les jeux et à conserver les décisions sensibles en revue. Aucun score cible, résultat de benchmark ou taux de déduplication sûre n’est présumé atteint par la préparation de ces fichiers.
