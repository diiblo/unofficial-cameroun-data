# Intégration de la revue humaine du Gate 1

Revue du 22 novembre 2026, attribuée à `diiblo`. Le Gate 1 reste en cours.

## Résultats enregistrés

Les commentaires ajoutés aux deux rapports privés ont été rapprochés des textes et des propositions d’origine. Ils restent conservés dans les fichiers relus et dans un registre distinct. Le script ne déduit pas une validation de l’absence de modification d’un label.

| Livrable | Décisions intégrées | En attente |
| --- | --- | --- |
| Extraction, 100 messages | 85 annotations validées : 23 pertinentes et 62 exclues | 15 annotations |
| Rapprochement, 30 paires | 3 paires validées | 27 paires, dont 3 décisions explicites à étayer et 24 sans validation explicite |

Les six exclusions décidées parmi les neuf cas initialement indéterminés sont intégrées. Les trois signalements d’absence ou de coupure d’électricité sont admis dans le périmètre par le relecteur, mais leurs événements structurés restent à préparer. Les dates relatives et les citations conservent leur formulation source ; l’interprétation humaine des coquilles est enregistrée dans les notes.

Les deux titres incomplets ont été rétablis dans le nouveau rapport après vérification de la source, de l’annotation et de l’identifiant du commentaire. La fiche `59` porte un commentaire identifiant un autre message ; la fiche `27333` ne contient pas de commentaire. Elles restent en attente.

## Décisions de rapprochement

- `match-001` : `SAME_EVENT`, suite du même témoignage, confirmé dans la conversation.
- `match-026` : `UPDATE`, capture ultérieure du suspect déjà nommé, confirmé dans la conversation. Cette décision suit l’évolution du même incident ; elle ne permet pas de classer toute arrestation comme mise à jour de n’importe quel crime.
- `match-028` : `DISTINCT_EVENT`, décidé explicitement dans le rapport.

Les demandes `UPDATE` pour `match-027`, `match-029` et `match-030` sont enregistrées dans le registre humain. Leur adoption reste en attente d’une justification du lien entre les localités différentes pour les deux premières, et de l’identité du corps ou d’une clarification du fait ciblé pour la troisième. Les textes bruts ne sont pas corrigés pour faire disparaître ces ambiguïtés.

Les labels inchangés de `match-002` à `match-025` restent proposés. Une validation globale explicite ou des décisions individuelles permettra de les enregistrer.

## Points métier à terminer

- Représentation des abus allégués des forces de sécurité : neuf fiches signalées par le relecteur. Le choix d’un type, sous-type ou autre attribut reste à arrêter ; la taxonomie V3 n’a pas été étendue.
- Coupures d’électricité : préparer les événements par lieu sans assimiler un signalement à une mesure de durée réelle. Conserver la distinction entre date de publication, date supposée, date relative et année seule.
- Conflit avec Boko Haram : le lien au conflit est confirmé, mais le statut civil supposé par le sous-type proposé reste à traiter.
- Compléter les deux fiches à commentaire absent ou mal attribué et les décisions de paires restantes.

## Fichiers locaux et provenance

Les sources et commentaires d’extraction restent dans `data/private/gate1/annotations/`. La sélection de matching initiale reste dans `data/private/gate1/matching/selection_v1.json` ; elle permet de retrouver les propositions IA d’origine. Le dossier `matching/v1/` conserve le rapport relu et le fichier de travail comprenant les deux décisions précédemment enregistrées.

Le relevé explicite des décisions est `data/private/gate1/review/decisions_v1.json`. Il référence par empreinte les six entrées et distingue les confirmations, exclusions, changements de label et décisions en attente. La transcription du sens des commentaires est une opération de revue ; le script ne fait pas d’analyse automatique de leur sens.

Les nouvelles sorties sont dans `data/private/gate1/review/v1/` :

- `extraction_review_v1.json` et `matching_review_v1.json` : versions structurées avec statuts individuels, identité du relecteur et provenance.
- `review_ledger_v1.json` : commentaires conservés, décisions demandées, raisons et résultat de leur intégration.
- `ANNOTATIONS_REVUES.md` et `PAIRES_REVUES.md` : rapports reconstruits avec les statuts actuels.
- `DECISIONS_A_PRECISER.md` : liste des seuls points restants.

Ces fichiers sont privés et exclus de Git. Le commit versionne l’outil, ses tests et le suivi documentaire.

## Contrôles et commande reproductible

Le [script d’intégration](../scripts/apply_human_review.py) vérifie les empreintes, les textes et les annotations incluses dans les rapports, les références des commentaires et la couverture du relevé. Il applique les décisions dans une copie, puis contrôle les annotations et les paires, y compris les citations exactes d’une actualisation validée humainement. Il refuse une sortie existante différente et une sortie hors du répertoire privé.

Le [préparateur de paires](../scripts/prepare_matching_review.py) conserve son mode strict de propositions IA. Le contrôle d’une version relue nécessite explicitement `allow_human=True` ; une décision `VALIDATED` doit alors être attribuée à un relecteur.

Le contrôle complet a rectifié une erreur de l’étape précédente : les citations ajoutées à `match-026` n’étaient pas présentes dans ses sources, et son bilan technique était resté celui des 30 brouillons initiaux. Les citations sont désormais exactes : le premier texte nomme déjà le suspect et le second rapporte sa capture. Un test de non-régression vérifie qu’une citation inventée reste rejetée même sous un statut humain.

Depuis la racine du dépôt :

```bash
python3 scripts/apply_human_review.py \
  --sample data/private/gate1/extraction_sample.json \
  --annotations data/private/gate1/annotations/extraction_draft_v1.json \
  --matching data/private/gate1/matching/selection_v1.json \
  --sources data/private/gate1/matching/v1/matching_messages.json \
  --annotation-report data/private/gate1/annotations/ANNOTATIONS_A_REVOIR.md \
  --pair-report data/private/gate1/matching/v1/PAIRES_A_REVOIR.md \
  --plan data/private/gate1/review/decisions_v1.json \
  --output-dir data/private/gate1/review/v1
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
```

Résultat : 85 annotations validées, 15 brouillons, 3 paires validées et 27 brouillons. Les 40 propositions d’événements du jeu complet incluent encore des brouillons et des mentions répétées ; elles ne représentent pas un total d’événements canoniques. Les partitions restent non attribuées. La suite comprend 56 tests réussis ; une relance identique conserve les sorties.
