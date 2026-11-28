# Intégration de la revue humaine du Gate 1

Revue du 22 novembre 2026, complétée le 28 novembre 2026, attribuée à `diiblo`. Le Gate 1 reste en cours pour la finalisation du lot `HOLDOUT` et le gel des critères.

Cette fiche documente les 100 messages initiaux et les 30 paires de rapprochement. Le [complément de couverture intégré](01-Couverture_Annotations.md) porte ensuite la collection d’extraction à 109 messages, tous validés humainement (`109/109`).

## Résultats enregistrés

Les commentaires ajoutés aux deux rapports privés et les confirmations de conversation ont été rapprochés des textes et des propositions d’origine. Ils restent conservés dans les fichiers relus et dans un registre distinct. Le script ne déduit pas une validation de l’absence de modification d’un label.

| Livrable | Décisions intégrées | En attente |
| --- | --- | --- |
| Extraction, 100 messages initiaux (+ 9 de couverture = 109) | 100 annotations initiales validées (36 pertinentes et 64 exclues) ; 109 annotations validées avec le complément (44 pertinentes, 65 exclues, 53 mentions) | Aucune sur l’échantillon de calibration |
| Rapprochement, 30 paires | 30 paires validées (`8 SAME_EVENT`, `14 UPDATE`, `8 DISTINCT_EVENT`) | Aucune sur le jeu de 30 paires de calibration |

Les six exclusions décidées parmi les neuf cas initialement indéterminés sont intégrées. Les trois signalements d’absence ou de coupure d’électricité admis dans le périmètre par le relecteur sont structurés : un signalement par ville pour Douala et Yaoundé, un état chronique à MAKEBI et une coupure à Makepe missoke. Les dates relatives et les citations conservent leur formulation source ; l’interprétation humaine des coquilles est enregistrée dans les notes.

Les deux titres incomplets ont été rétablis dans le nouveau rapport après vérification de la source, de l’annotation et de l’identifiant du commentaire. `diiblo` a ensuite confirmé dans la conversation les exclusions proposées pour `59` (erreur d’identifiant) et `27333` (commentaire absent). Cette confirmation est conservée dans le relevé V2 avec les anomalies initiales.

## Décisions de rapprochement

- `match-001` : `SAME_EVENT`, suite du même témoignage, confirmé dans la conversation.
- `match-002` à `match-025` : labels proposés confirmés par `diiblo` le 28 novembre 2026 (`7 SAME_EVENT`, `10 UPDATE`, `7 DISTINCT_EVENT`), avec conservation des citations exactes et des motifs de revue.
- `match-026` : `UPDATE`, capture ultérieure du suspect déjà nommé, confirmé dans la conversation. Cette décision suit l’évolution du même incident ; elle ne permet pas de classer toute arrestation comme mise à jour de n’importe quel crime.
- `match-027` : `UPDATE`, validé par `diiblo` le 28 novembre 2026 (Nkende et Nkapa traités comme variantes/coquilles du canal sur le même homicide d’une élève à Dibombari, avec précision du viol rapportée le lendemain ; preuves exactes avant/après enregistrées).
- `match-028` : `DISTINCT_EVENT`, décidé explicitement dans le rapport.
- `match-029` : `UPDATE`, validé par `diiblo` le 28 novembre 2026 (`Mbankomo` traité comme coquille du canal pour le glissement de terrain de `Mbankolo` à Yaoundé, avec révision du bilan d’une dizaine à 25 morts sans cumul).
- `match-030` : `UPDATE`, validé par `diiblo` le 28 novembre 2026 (le second message du 13 novembre relie le rappel de la disparition de Pamela à la découverte du corps calciné à Makepe et au départ du compagnon en Belgique, avant confirmation formelle dans `match-012`).

Les 30 paires de calibration sont désormais au statut `VALIDATED` (`HUMAN_REVIEWED`, `matching_review_v3.json` au statut `HUMAN_REVIEWED`, `0` brouillon restant).

## Règles métier intégrées dans la V2

- Abus allégués des forces de sécurité : neuf fiches conservent la nature des faits, avec une étiquette de revue `ALLEGED_SECURITY_FORCE_ABUSE` rattachée aux événements et à une citation. Cette métadonnée permet leur analyse sans remplacer un enlèvement par une catégorie générique.
- Électricité : étiquettes `POWER_OUTAGE` pour les coupures et `NO_ELECTRICITY_ACCESS` pour l’absence chronique. Publication, début estimé, durée relative et année seule restent distincts. La date brute de début reste inconnue lorsque le texte ne la donne pas ; l’hypothèse du relecteur est conservée dans les notes. Les seules publications ne mesurent pas le taux réel de coupure d’une ville.
- Conflit avec Boko Haram : sous-type général `OTHER_CONFLICT` lorsque le texte ne donne pas le statut civil de la victime.
- Les étiquettes sont définies dans [review_labels_v1.json](../taxonomy/review_labels_v1.json), au niveau de l’annotation humaine. Elles ne changent pas les huit classes ni les champs du contrat d’extraction V3/V4.4.

## Fichiers locaux et provenance

Les sources et commentaires d’extraction restent dans `data/private/gate1/annotations/`. La sélection de matching initiale reste dans `data/private/gate1/matching/selection_v1.json` ; elle permet de retrouver les propositions IA d’origine. Le dossier `matching/v1/` conserve le rapport relu et le fichier de travail comprenant les deux décisions précédemment enregistrées.

Le relevé explicite des décisions est `data/private/gate1/review/decisions_v1.json`. Il référence par empreinte les six entrées et distingue les confirmations, exclusions, changements de label et décisions en attente. La transcription du sens des commentaires est une opération de revue ; le script ne fait pas d’analyse automatique de leur sens.

Les nouvelles sorties sont dans `data/private/gate1/review/v1/` :

- `extraction_review_v1.json` et `matching_review_v1.json` : versions structurées avec statuts individuels, identité du relecteur et provenance.
- `review_ledger_v1.json` : commentaires conservés, décisions demandées, raisons et résultat de leur intégration.
- `ANNOTATIONS_REVUES.md` et `PAIRES_REVUES.md` : rapports reconstruits avec les statuts actuels.
- `DECISIONS_A_PRECISER.md` : liste des seuls points restants.

Ces fichiers sont privés et exclus de Git. Le commit versionne l’outil, ses tests et le suivi documentaire.

La version courante est désormais `data/private/gate1/review/v3/`, produite le 28 novembre 2026 avec `decisions_v3.json`. Elle contient `extraction_review_v3.json`, `matching_review_v3.json`, `review_ledger_v3.json` et les trois rapports Markdown. Les versions `v1/` et `v2/` sont conservées pour retracer l’intégration progressive. Pour reproduire la V3, utiliser `decisions_v3.json` et le répertoire `review/v3/`.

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

Résultat V1 conservé : 85 annotations validées et 15 brouillons. Résultat V2 : 100 annotations validées et 3 paires validées. Résultat V3 (28 novembre 2026) : 100 annotations initiales validées (36 messages pertinents, 64 exclus, 44 mentions d’événements) et **30 paires de rapprochement validées sur 30** (`8 SAME_EVENT`, `14 UPDATE`, `8 DISTINCT_EVENT`, `0` en attente).
