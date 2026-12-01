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

La [revue du 22 novembre](01-Revue_Humaine.md) ajoute des métadonnées humaines facultatives `annotation.review_labels` : chaque entrée indique `event_index`, `label` et une citation exacte `quote`. Les libellés versionnés distinguent les abus allégués des forces de sécurité, les coupures d’électricité et l’absence durable d’accès. Le type du fait et les champs de l’événement restent ceux du contrat V3/V4.4. Une confirmation explicite dans la conversation peut résoudre un commentaire absent ou mal attribué ; le registre conserve cette confirmation et l’anomalie initiale.

Le complément de couverture précise la préférence de `diiblo` : une grève seule, sans violence ou autre incident de sécurité rapporté, est exclue du périmètre statistique. La taxonomie conserve `STRIKE` pour d’éventuels faits admissibles dans ce contexte. Une personne disparue ou bloquée n’est pas comptée comme morte sur la seule hypothèse de sa non-réapparition ; cette hypothèse humaine reste distincte du bilan sourcé. Une qualification déléguée à l’IA conserve `DRAFT` jusqu’à revue humaine effective des champs proposés.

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

Le [manifeste préparatoire des groupes](01-Groupes_Evaluation.md) rassemble les liens connus entre extraction et matching. Les publications explorées sont affectées à `CALIBRATION` dans ce fichier auxiliaire ; les annotations gardent `split=null` jusqu’au gel. Les paires négatives et incertaines imposent aussi des regroupements de partition sans fusionner les événements. Les copies textuelles vides n’établissent aucun lien. Aucun `HOLDOUT` indépendant n’est déclaré sur les publications déjà utilisées pour préciser les règles.

La [réserve préparatoire du jeu final](01-Reservation_Jeu_Final.md) contient 24 publications non annotées, sélectionnées sans afficher leurs textes pendant la préparation. Elle n’est ni indépendante certifiée ni gelée. Ses semaines et empreintes doivent être exclues des futurs compléments de calibration ; une annotation indépendante et la vérification des liens sémantiques restent nécessaires avant attribution finale de `HOLDOUT`.

## Cibles proposées pour les évaluations finales des Gates 5 7 et 8

Les valeurs ci-dessous ont été proposées dans le commit `74e63e4`. Elles restent des cibles de travail, à confronter au diagnostic de calibration et aux jeux annotés, puis à arrêter avant toute consultation du jeu final. Leur présence ne clôt pas le critère « objectifs fixés » du Gate 1. Les règles de rejet des structures invalides, preuves inventées et vecteurs incompatibles restent obligatoires indépendamment de ces cibles.

| Gate | Mesures | Seuil cible V1 | Règle d'arbitrage |
| --- | --- | --- | --- |
| **Gate 5 (Extraction)** | • Validité JSON strict<br>• Preuves textuelles (`evidence`) exactes<br>• Précision pertinence (`is_relevant`)<br>• F1-score macro-catégorie (`event_type`)<br>• F1-score sous-catégorie (`event_subtype`)<br>• Préservation des inconnus (`NULL`)<br>• Latence médiane inférence | • **100 %** conforme au schéma<br>• **100 %** de citations exactes du texte source<br>• **≥ 90 %**<br>• **≥ 85 %**<br>• **≥ 75 %**<br>• **≥ 98 %** (interdiction d'inventer des zéros)<br>• **< 5 s** par message | Tout échec de schéma ou citation inventée invalide l'extraction et bloque l'entrée dans le registre. |
| **Gate 7 (Embeddings & Recherche)** | • Compatibilité espace vectoriel<br>• Rappel à 5 (Recall@5) sur faits liés / actualisations<br>• Rappel à 10 (Recall@10)<br>• Respect des filtres négatifs stricts<br>• Latence recherche pgvector exacte | • **100 %** même `embedding_spec_id`<br>• **≥ 85 %**<br>• **≥ 95 %**<br>• **100 %** d'exclusion des dates/lieux incompatibles<br>• **< 50 ms** par requête | Une proximité vectorielle forte ne peut jamais passer outre une contradiction spatio-temporelle explicite. |
| **Gate 8 (Matching & Revue)** | • Précision des rapprochements automatiques<br>• Taux de fausses fusions automatiques<br>• Exactitude des bilans révisés (`UPDATE`)<br>• Charge d'orientation vers la revue<br>• Auditabilité et intégrité de décision CLI | • **≥ 99 %**<br>• **0 %** toléré en automatique<br>• **100 %** des bilans attribués aux sources, sans cumul<br>• **< 20 %** des publications après calibration<br>• **100 %** avec opérateur identifié et transaction atomique | En cas d'ambiguïté, la décision bascule obligatoirement en `REVIEW_REQUIRED`. Aucun seuil probabiliste seul ne fusionne deux faits. |

Les latences de 5 secondes et 50 millisecondes sont des hypothèses à mesurer sur la machine et un volume précisés ; elles ne sont pas encore des engagements. L’orientation de moins de 20 % des publications vers la revue n’est pas un critère bloquant et ne doit jamais inciter à une fusion incertaine. Les fusions sémantiques et bilans sensibles restent soumis à la politique V1. Les filtres négatifs concernent les incompatibilités fiables : des dates ou lieux inconnus ne constituent pas un motif d’exclusion systématique.

### Cibles révisées proposées après calibration sur CPU (1er décembre 2026)

Après les diagnostics complets de calibration sur la machine locale (Fedora, Intel Core i7-13700H, Iris Xe intégrée sans GPU dédié, 15 Gio de RAM, `qwen2.5:7b` avec `extract-v3` et `qwen3-embedding:4b` avec `sig-v1`), les cibles ci-dessous sont proposées pour gel humain par l’opérateur avant l’évaluation unique du `HOLDOUT` :

| Gate | Mesure | Seuil calibré proposé (CPU local) | Observation calibration (référence) |
| --- | --- | --- | --- |
| **Gate 5 (Extraction)** | • Conformité schéma (`schema_compliance_rate`)<br>• Citations exactes (`evidence_exact_quote_rate`)<br>• Préservation des `NULL` (`null_impact_preservation_rate`)<br>• Pertinence (`precision` / `recall` / `f1`)<br>• Exactitude `event_type` (événements appariés)<br>• Latence médiane CPU (appels LLM / globale) | • **≥ 95 %** (0 citation inventée acceptée)<br>• **100 %**<br>• **≥ 98 %**<br>• **≥ 95 %** / **≥ 75 %** / **≥ 85 %**<br>• **≥ 85 %**<br>• **≤ 60 s** LLM (≤ 20 s globale), timeout **240 s** | `97,25 %` (`106/109`)<br>`100 %`<br>`98,62 %`<br>`100 %` / `77,27 %` / `87,18 %`<br>`88,24 %` (`30/34`)<br>`57,6 s` LLM (`16,8 s` globale) |
| **Gate 7 (Embeddings)** | • Isolation d’espace (`embedding_spec_id`)<br>• `Recall@5` / `Recall@10` sur paires positives | • **100 %** (`0` fuite inter-espaces)<br>• **≥ 85 %** / **≥ 95 %** | `100 %` (`0` fuite)<br>`100 %` dès `Recall@3` (`90 %` à `Recall@1`) |
| **Gate 8 (Matching)** | • Fausses fusions automatiques<br>• Orientation en revue (`v1-review-first-001`) | • **0 %** (`0` fausse fusion)<br>• **100 %** des cas résolus en revue au pilote | `0` fausse fusion<br>`100 %` (`12/12` paires résolues) |

La tolérance zéro exprime une règle de décision ; observer zéro fausse fusion sur un petit jeu ne prouve pas un risque nul en exploitation. Le protocole final précisera les effectifs, les dénominateurs, la méthode d’alignement des événements multi-faits et les incertitudes. Une couverture trop faible ou des résultats insuffisants conduisent à enrichir les jeux et à conserver les décisions sensibles en revue. Aucun score n’est présumé atteint sans mesure effective sur le jeu gelé.
