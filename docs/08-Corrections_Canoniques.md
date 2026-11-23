# Corrections, fusions et séparations canoniques

Étape du Gate 8 du 23 novembre 2026, complément à la [revue ordinaire](08-Matching_Revue.md). La migration [0006_canonical_corrections.sql](../src/telegram_data/sql_migrations/0006_canonical_corrections.sql) et [CorrectionRepository](../src/telegram_data/corrections.py) permettent de corriger une décision déjà appliquée en conservant ses sources, ses observations et ses révisions.

## Choisir l’opération

| Opération | Entrées et résultat |
| --- | --- |
| `CORRECT_EVENT` | Un événement actif reste le même ; son identité est reprise depuis une de ses mentions et ses sept impacts sont arbitrés explicitement. |
| `MERGE_EVENTS` | Plusieurs événements actifs deviennent un seul fait ; l’opérateur choisit un survivant existant. Les autres passent à `MERGED`, avec une révision indiquant le successeur. |
| `SPLIT_EVENT` | Un fait est réparti en au moins deux nouveaux événements. Le parent passe à `SPLIT_ARCHIVED`, avec une révision indiquant ses successeurs. |
| `REASSIGN_MENTIONS` | Plusieurs faits restent actifs ; leurs mentions sont réparties de nouveau, avec au moins un déplacement. Chaque fait conserve au moins une mention. |

Chaque plan contient les identifiants et révisions attendues de tous les événements concernés. Ses sorties doivent former une partition exacte de leurs mentions courantes : aucune mention perdue, ajoutée depuis un autre fait ou affectée deux fois. Une source arrivée depuis l’aperçu invalide donc aussi un plan, même si un simple rattachement n’a pas changé la révision du fait.

L’identité complète — catégorie, sous-type, date, heure, localisation, résumé descriptif, contexte et arme — vient d’une mention explicitement choisie dans la sortie. Le texte nettoyé, son empreinte, les citations et offsets et la correspondance de l’embedding sont recontrôlés. La source doit conserver sa validation humaine. La commande ne permet pas de saisir arbitrairement une date, une ville ou un résumé absent des sources ; si l’extraction doit être corrigée, il faut d’abord disposer d’un candidat correctement étayé, revu et rattaché.

Pour chaque impact, l’opérateur choisit une mention de cette sortie ou `null`. Une mention doit porter une valeur chiffrée avec une preuve de ce champ ; le nombre zéro reste une valeur connue. `null` signifie **remettre explicitement le compteur à inconnu**, y compris s’il était renseigné avant. Les sept choix sont obligatoires pour éviter de recopier implicitement un bilan depuis le mauvais fait lors d’une séparation. Aucun total, maximum ou cumul n’est calculé automatiquement.

Le résumé reste celui de la source choisie pour l’identité ; les compteurs structurés de la révision et de `core.event_impacts` constituent le bilan accepté. La provenance par compteur est conservée dans `impact_sources` (candidat) et `impact_source_mentions` (mention). Une mise à jour ordinaire ultérieure conserve la provenance des champs inchangés et actualise celle des nouveaux chiffres.

## Préparer et examiner un plan

1. Inspecter chaque fait avec `docker compose run --rm app review event ID --json`. La réponse présente les révisions, les mentions avec leur affectation courante, les observations courantes, les observations historiques, les corrections et les déplacements. Vérifier les sources et les preuves des mentions en cause.
2. Enregistrer le plan dans `data/private/review-plans/`, exclu de Git. Les identifiants de l’exemple ci-dessous sont fictifs ; ils doivent être remplacés après examen des faits.
3. Exécuter l’aperçu et vérifier les états avant/après, les compteurs et les événements qui seront archivés.
4. Appliquer le même plan avec `--apply`, une identité et un motif expliquant la correction. Consulter à nouveau les faits et leurs historiques.

Exemple fictif de fusion de deux annonces du même fait, avec 3 morts provenant de la mention 12 et 7 blessés provenant de la mention 11 :

```json
{
  "operation": "MERGE_EVENTS",
  "events": [
    {"event_id": 101, "expected_revision": 1},
    {"event_id": 102, "expected_revision": 1}
  ],
  "outputs": [{
    "event_id": 101,
    "mention_ids": [11, 12],
    "identity_mention_id": 12,
    "impacts": {
      "death_count": {"source_mention_id": 12},
      "injured_count": {"source_mention_id": 11},
      "missing_count": null,
      "displaced_count": null,
      "arrested_count": null,
      "kidnapped_count": null,
      "rescued_count": null
    }
  }]
}
```

Pour une séparation, l’entrée contient un événement et chaque sortie porte `"event_id": null`, un groupe distinct de mentions, une source d’identité de ce groupe et les sept choix d’impacts de ce groupe. Les identifiants des nouveaux événements apparaissent seulement lors de l’application.

Les commandes suivantes supposent le plan enregistré dans `data/private/review-plans/correction.json`. Le montage expose seulement ce répertoire en lecture seule à la commande :

```bash
docker compose run --rm \
  --volume "$PWD/data/private/review-plans:/plans:ro" \
  app review correct --plan /plans/correction.json --json

docker compose run --rm \
  --volume "$PWD/data/private/review-plans:/plans:ro" \
  app review correct --plan /plans/correction.json --apply \
  --operator "$TELEGRAM_DATA_OPERATOR_ID" --reason "$correction_reason" --json
```

L’aperçu ne modifie aucune table et n’appelle aucun modèle. Il renvoie `PREVIEW`, sans réserver durablement les faits. L’application recontrôle tout le plan sous verrou ; elle renvoie `APPLIED` ou un conflit explicite. L’identité peut également venir de `TELEGRAM_DATA_OPERATOR_ID` dans Compose. Les codes de sortie sont ceux de la revue : `0` succès, `1` erreur de plan/application, `2` configuration ou arguments, `3` conflit de version. Les plans sont limités à 64 Kio, 50 entrées/sorties et 1 000 mentions par sortie ; les clés JSON répétées et les choix ambigus sont refusés.

## Conserver les historiques et réconcilier les projections

`core.event_mentions` reste immuable : son rattachement initial décrit la décision d’origine. `core.event_mention_assignments` porte l’affectation courante, initialisée automatiquement à la création de chaque mention. La migration reprend les mentions déjà présentes sans modifier leurs décisions. Chaque déplacement ajoute une ligne dans `audit.mention_reassignments`.

`audit.canonical_corrections` conserve auteur, motif, plan et résultat ; `audit.correction_events` relie la correction à tous les faits concernés. Chaque sortie reçoit une nouvelle révision, avec son état avant/après et son bilan réconcilié. Chaque parent archivé reçoit aussi une révision de fermeture. Une révision appartient soit à une décision ordinaire, soit à une correction, jamais aux deux. Ces historiques sont protégés contre la modification et la suppression.

Les champs canoniques et la localisation suivent l’identité choisie. Les anciens vecteurs sont conservés et désactivés ; le nouveau vecteur courant vient exactement de la mention d’identité choisie, dans son espace versionné. Aucun appel Ollama ne se produit sous verrou SQL. Les autres espaces restent sans vecteur courant tant qu’une représentation compatible n’est pas disponible. Les événements archivés sont exclus de la recherche du Gate 7 ; leurs bilans historiques ne doivent pas être ajoutés aux faits actifs dans les futures analyses.

Révisions, champs courants, impacts, affectations, vecteurs et audit sont écrits dans une seule transaction. Les candidats sont verrouillés avant les événements, par identifiant croissant ; les révisions et la partition sont vérifiées à nouveau. Un échec après les déplacements annule aussi les déplacements et les projections. Les actions de revue, jobs APPLY et annotations d’origine ne sont pas réécrits. L’outil fournit l’audit local ; l’authentification et les habilitations multi-utilisateur restent hors de cette étape.

## Vérification et passage du Gate

Les tests synthétiques dans Docker couvrent la correction du quartier avec changement de vecteur, les choix de bilans depuis plusieurs sources, la mise à jour ordinaire après correction, la fusion sans cumul, la séparation, la réaffectation, la consultation des historiques, les plans incomplets/obsolètes, la concurrence et le rollback après déplacement. Un test part du schéma 0005 avec une décision existante, applique 0006 et vérifie la conservation des actions et révisions, la reprise des affectations et la remise explicite d’un compteur à inconnu.

Résultat : **166 tests unitaires et 35 tests SQL réussis dans Docker**. Ces contrôles techniques ne valident aucun fait réel. Le benchmark des fausses fusions et de la charge de revue reste ouvert, avec les évaluations des Gates 5 et 7 et le gel du Gate 1.

La migration 0006 est appliquée à la base du projet, toujours sans message importé ni événement. La liste de revue est vide et le précontrôle worker reste `READY`. Les images app/tests/Jupyter sont alignées ; Jupyter a été actualisé après contrôle de l’absence de noyau actif. Aucune correction réelle n’est appliquée pendant cette étape.
