# Réservation de candidats au jeu final

Préparation du 22 novembre 2026. Le lot contient 24 publications, réparties sur huit semaines : six publications par année de 2023 à 2026. Le contenu des candidats n’a pas été affiché dans la conversation pendant cette sélection.

## État du lot

Les candidats restent `UNANNOTATED`, avec `split=null`. Le manifeste porte `RESERVATION_ONLY` et `independence_status=NOT_ESTABLISHED`. Il ne compte aucune référence de test final validée. La présence de 24 publications ne garantit ni leur pertinence ni une couverture suffisante des catégories.

Le [préparateur](../scripts/reserve_holdout.py) choisit les publications selon leurs métadonnées et un rang reproductible, sans classification métier. Deux semaines sont retenues par année, avec jusqu’à trois publications contenant du texte par semaine. La graine est `20261122`.

Le texte est reconstruit pour calculer son empreinte, puis conservé seulement pour les candidats sélectionnés dans les livrables privés. Le lecteur parcourt l’export progressivement ; l’index en mémoire contient les métadonnées et empreintes, pas tous les textes de l’historique.

## Exclusions appliquées

Le périmètre d’exploration recensé comprend les 149 identifiants du manifeste de calibration et des exclusions supplémentaires : pistes affichées, recherches de couverture et sources des fixtures. L’union comporte 200 identifiants. Un journal privé conserve ces exclusions et précise que les lectures historiques recensées ne sont pas exhaustives.

Les copies textuelles strictes non vides de ces publications étendent le périmètre protégé à 216 identifiants. Pour chaque publication protégée, les sept jours calendaires UTC précédents et suivants sont exclus, avec les bornes. Les copies situées à une autre date créent elles aussi leur marge temporelle. Les textes vides et les actions de service ne sont pas candidats.

Le script élimine aussi les textes identiques entre candidats. Les huit semaines retenues sont réservées intégralement pour les futures exclusions de calibration, même si seules trois publications de chacune sont proposées à l’annotation. Les futures étapes de sélection et de traitement devront respecter ces réservations et les empreintes enregistrées.

Ces contrôles ne prouvent pas l’indépendance sémantique : une reprise tardive, une paraphrase ou une autre mention du même fait peut échapper au filtrage. La marge de sept jours est une précaution de sélection, pas une durée supposée des événements. Le journal d’exposition et les liens connus devront être complétés au besoin avant le gel.

## Fichiers privés

- `data/private/gate1/exploration_exclusions_v1.json` : exclusions supplémentaires connues, avec empreinte d’export.
- `data/private/gate1/holdout_reservation/v1/reservation_manifest.json` : politique, groupes hebdomadaires, métadonnées, empreintes et diagnostics.
- `data/private/gate1/holdout_reservation/v1/reserved_sources.json` : sources sélectionnées et annotations non renseignées.
- `data/private/gate1/holdout_reservation/v1/ANNOTATION_INDEPENDANTE.md` : dossier destiné à une annotation indépendante, sans proposition IA.

Les textes sont exclus de Git. La sortie terminal du script contient uniquement les compteurs : aucun texte ni identifiant de candidat.

## Travail restant avant un test final

L’opérateur doit vérifier les liens avec la calibration et les publications voisines, annoter les faits et leurs preuves, puis regrouper les mentions liées. Tout candidat déjà utilisé pour préciser les règles doit être retiré de la réserve finale. Les cas non tranchés restent séparés des références validées.

Les critères d’évaluation, versions et empreintes doivent être arrêtés avant les mesures finales. Les prompts et règles seront réglés sur la calibration ; les exemples de ce lot ne doivent pas servir à ces réglages. Le lot de matching final reste également à constituer. La réserve actuelle ne prononce pas le passage du Gate 1.

## Reproduction et contrôles

```bash
python3 scripts/reserve_holdout.py \
  --file docs/result.json \
  --calibration-manifest data/private/gate1/evaluation_groups/v2/groups_manifest.json \
  --exposure-log data/private/gate1/exploration_exclusions_v1.json \
  --output-dir data/private/gate1/holdout_reservation/v1
python3 -m unittest discover -s tests/unit -p 'test_*.py' -v
```

Une sortie différente bloque l’écriture, notamment après ajout de réponses humaines au dossier. Une relance identique conserve les fichiers. Les empreintes d’export et de calibration, le canal et les textes déjà connus sont vérifiés avant sélection.

Contrôles : 87 tests réussis, dont huit sur la stabilité de la réservation, les copies exactes, leurs marges temporelles, les quotas incomplets, l’exclusion des services et textes vides, les paramètres invalides, la provenance et le maintien des statuts non annotés. Aucun résultat de qualité du modèle n’est mesuré à cette étape.
