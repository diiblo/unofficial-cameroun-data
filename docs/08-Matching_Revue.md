# Propositions de rapprochement et revue humaine

Étape du Gate 8 du 23 novembre 2026. Le moteur distingue proposition, observation sourcée et modification acceptée. La migration [0005_matching_review.sql](../src/telegram_data/sql_migrations/0005_matching_review.sql), [matching.py](../src/telegram_data/matching.py) et [review.py](../src/telegram_data/review.py) fournissent le premier parcours `MATCH → revue → APPLY`.

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app migrate apply --json
docker compose run --rm app review list --json
```

`telegram-data match next --json` réserve un seul job MATCH du `ProcessingRunSpec` courant, calcule la proposition puis sort ; si aucun job n’est disponible, il affiche `IDLE`. Il n’active pas de boucle de traitement du corpus. Le service Compose `worker` conserve son précontrôle et les fonctions de traitement des étapes sont appelables séparément.

`review list` affiche les dossiers ouverts et leurs versions, sans texte source. `review show ID` présente la source, ses preuves, le candidat, la proposition et les actions déjà prises. `review event ID` présente la révision courante, les révisions précédentes et les observations contradictoires. Les commandes de consultation ouvrent une transaction en lecture seule.

## Politique conservatrice

La politique exécutable porte l’identifiant `v1-review-first-001`. Toutes les propositions de ce moteur exigent une revue humaine : ni un score cosinus élevé, ni une égalité de signature, ni l’absence de voisin ne déclenchent une création ou un rattachement.

| Proposition | Condition au pilote |
| --- | --- |
| `NEW_EVENT` | Date et ville précises, aucun voisin compatible ; nouveauté à confirmer humainement. |
| `SAME_EVENT` | Un seul voisin compatible, signature identique, révision acceptée présente et aucun compteur connu différent ; rattachement à confirmer. |
| `UPDATE_PROPOSED` | Même situation, avec au moins un compteur renseigné différent de l’état accepté ; bilan à arbitrer. |
| `REVIEW_REQUIRED` | Date/ville insuffisante, plusieurs voisins possibles ou identité sémantique non confirmée. |

Les catégories, sous-types, dates précises, heures précises et lieux renseignés incompatibles bloquent une proposition automatique de même fait. Les circonstances et identités qui ne sont pas représentées de façon déterministe par le contrat restent à vérifier dans les sources par l’opérateur. Les scores servent à présenter le voisinage ; aucun seuil numérique de fusion n’est adopté à cette étape.

Le worker utilise la [recherche du Gate 7](07-Embeddings_Pgvector.md) dans le même `embedding_spec_id`, avec `top_k=5`, fenêtre de sept jours et voie élargie à dix voisins si date/région manquante. La proposition conserve les paramètres effectifs, voisins, scores, blocages, révisions cibles observées, identifiant du vecteur et empreinte du candidat normalisé. L’artefact EMBED doit correspondre à l’empreinte d’entrée du job MATCH et à la version normalisée ; une dérive ne devient jamais une proposition de fait nouveau.

Le job MATCH réussit techniquement lorsque la proposition est enregistrée dans `audit.match_decisions` et `pipeline.stage_artifacts`. Le dossier est `OPEN`, le candidat `REVIEW_REQUIRED` et le job APPLY `BLOCKED`. La proposition, le dossier et le job aval sont créés dans une seule transaction avec contrôle du bail. Une recherche impossible ou un candidat modifié produit une erreur technique ; aucun événement canonique n’est écrit par MATCH.

## Décider avec un auteur et une version

L’identité est fournie par `--operator` ou `TELEGRAM_DATA_OPERATOR_ID`. Aucun auteur n’est déduit par défaut. Le motif `--reason` et la version du dossier `--expected-version` sont obligatoires. Pour rattacher ou actualiser, `--event-id` et `--expected-event-revision` sont également nécessaires ; ces valeurs se lisent avec `review show` et `review event`.

Exemple de syntaxe, après avoir renseigné les variables à partir du dossier et de l’événement examinés :

```bash
docker compose run --rm app review decide "$review_case_id" \
  --action ACCEPT_UPDATE --event-id "$canonical_event_id" \
  --expected-version "$review_case_version" \
  --expected-event-revision "$canonical_revision" \
  --operator "$TELEGRAM_DATA_OPERATOR_ID" --reason "$review_reason" --json
```

| Action | Application |
| --- | --- |
| `CREATE_EVENT` | Crée un identifiant canonique, une première révision acceptée, les impacts, une mention, les observations et la représentation vectorielle sourcée. |
| `LINK_EXISTING` | Ajoute une mention et les observations au fait choisi ; les bilans acceptés restent ceux de la révision courante. |
| `ACCEPT_UPDATE` | Accepte les compteurs renseignés du candidat, avec une nouvelle révision avant/après et la provenance de chaque compteur ; aucune addition. |
| `REJECT_CANDIDATE` | Conserve l’action de rejet, classe le candidat `REJECTED` et bloque ses travaux non terminés ; aucun événement créé. |
| `DEFER` | Conserve l’action et le dossier `OPEN`, en incrémentant sa version ; APPLY reste bloqué. |

`ACCEPT_UPDATE` porte sur les impacts humains. Les attributs d’identité et le résumé descriptif courant sont conservés ; les bilans de référence sont les valeurs structurées de la révision courante et de `core.event_impacts`. Une inconnue dans la nouvelle source reste une observation `NULL` et conserve une valeur déjà acceptée ; zéro explicitement sourcé est une valeur modifiable. Les corrections d’identité et d’affectations passent par la [procédure de correction canonique](08-Corrections_Canoniques.md).

La décision verrouille le candidat, le dossier et l’événement cible, recontrôle la version et les preuves, puis écrit dans une transaction l’action, la mention, les observations, la révision éventuelle, les impacts courants et la réussite du job APPLY. Aucun appel Ollama n’est effectué sous cette transaction. Une erreur annule l’ensemble. Les mises à jour limitées aux compteurs recopient les vecteurs d’identité en conservant les anciennes représentations par révision.

Codes de sortie : `0` succès ; `1` erreur de traitement ou décision invalide ; `2` configuration/arguments invalides ; `3` conflit de version. Un conflit laisse le dossier consultable, sans écriture partielle. Un candidat déjà appliqué ne peut pas être réaffecté ou rejeté par une nouvelle revue ordinaire ; un retraitement MATCH le signale sans rouvrir le dossier ni modifier sa validation humaine.

## Historique et limites

`core.event_mentions` relie le candidat et sa version de source au fait. `core.event_observations` conserve les valeurs par champ et leurs preuves, y compris les annonces contradictoires. `core.event_revisions` conserve les instantanés acceptés ; le pointeur courant de `core.events` et `core.event_impacts` est modifié atomiquement. Les relations SQL interdisent un pointeur de révision appartenant à un autre événement. `audit.review_actions` conserve auteur, motif, version et cible de chaque action.

Propositions, actions, mentions, observations et révisions sont protégées contre `UPDATE` et `DELETE` par des triggers. Le registre de revue sert à l’audit local ; il n’implémente pas l’authentification multi-utilisateur ni les habilitations futures.

La commande dédiée `review correct` fournit les opérations `CORRECT_EVENT`, `MERGE_EVENTS`, `SPLIT_EVENT` et `REASSIGN_MENTIONS`. Elle exige un plan exhaustif des mentions, une identité et un motif lors de l’application et un choix sourcé de chaque bilan. L’aperçu, les contrôles de concurrence et la conservation des historiques sont décrits dans la [procédure de correction canonique](08-Corrections_Canoniques.md). Les actions ordinaires ci-dessus restent celles de la revue d’un candidat non encore appliqué.

## Preuves disponibles

Sur textes synthétiques et bases temporaires PostgreSQL, les contrôles couvrent :

- Les quatre propositions, les incompatibilités prioritaires sur un cosinus identique et les dates/lieux manquants.
- Création, rattachement, refus, report, auteur/motif obligatoires et protection des historiques.
- « 2 morts et 7 blessés », puis « 3 morts » : bilan accepté à 3 morts et 7 blessés, anciennes valeurs consultables et inconnues conservées.
- Annonce contradictoire conservée par `LINK_EXISTING`, sans remplacer le bilan accepté.
- Deux opérateurs concurrents : une seule application ; événement ou dossier obsolète refusé explicitement.
- Annulation de toutes les écritures si APPLY échoue, refus d’un worker périmé ou d’une normalisation modifiée et absence de réouverture d’une décision appliquée.

Résultat du premier parcours : **161 tests unitaires** sans réseau et **25 tests d’intégration SQL** dans Docker. Aucun message réel, candidat réservé ou décision métier de l’utilisateur n’est consommé ou validé par ces tests. Les corrections, fusions et séparations sont complétées par la [procédure dédiée](08-Corrections_Canoniques.md) ; le benchmark de fausses fusions/charge de revue reste ouvert. Les évaluations finales des Gates 5, 7 et 8 restent liées au gel du Gate 1.

La migration est appliquée sur la base du projet ; la liste de revue est vide et le précontrôle worker reste `READY`. Jupyter a été aligné sur le nouveau package après vérification de l’absence de noyau actif. Aucun dossier réel n’a été décidé pendant cette étape.
