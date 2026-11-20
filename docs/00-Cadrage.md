# Cadrage de Telegram Data

Date : 20 novembre 2026. Gate 0 : cadrage documentaire établi sur la base du plan retenu. Les décisions ci-dessous définissent le travail à réaliser ; elles ne prouvent pas le fonctionnement du pipeline.

## Objectif et prérequis

Définir une V1 réalisable, un vocabulaire partagé, une politique de rapprochement prudente et des critères de passage vérifiables. Les trois spécifications V4.4 et le [plan de progression](PLAN_PROGRESSION.md) forment la base documentaire disponible.

## Références et règle de lecture

| Référence | Domaine directeur |
| --- | --- |
| [CDC fonctionnel V4.4](Telegram_Data_CDC_Fonctionnel_V4_4_Aligne.docx) | Besoins, taxonomie, utilisateurs, exigences et scénarios métier. |
| [CDC technique V4.4](Telegram_Data_CDC_Technique_V4_4_Consolide.docx) | Architecture, reprise, transactions, services et Gates techniques. |
| [Spécification données V4.4](Telegram_Data_Specification_Donnees_Taxonomie_IA_V4_4_Alignee.docx) | Champs, contrats d’extraction, preuves, observations, révisions et identités vectorielles. |
| [ADR 0001](adr/0001-architecture-v1.md) | Choix d’implémentation de départ et traitement des ambiguïtés recensées ici. |

Les renvois à la V3 décrivent l’héritage métier et la taxonomie conservée. Ils ne rétablissent pas une architecture Kafka/Spark obligatoire. Toute contradiction nouvelle doit être consignée et résolue avant l’implémentation du composant concerné.

Les DOCX restent les sources historiques de spécification. Les précisions ci-dessous constituent l’alignement de travail ; les DOCX ne sont pas réécrits à cette étape.

## Périmètre et responsabilités

La V1 couvre l’export historique, l’extraction textuelle locale, la normalisation, la recherche sémantique, les décisions de rapprochement, la revue CLI, les bilans historisés et les sorties analytiques.

La collecte en direct, l’analyse visuelle des médias, l’interface web, Kafka, Spark, le fine-tuning, le profilage individuel et la publication automatique de noms sont hors du périmètre V1. Aucun travail de reconnaissance faciale ou de prédiction de crimes n’est prévu.

| Rôle | Responsabilité |
| --- | --- |
| Responsable métier du projet | Arbitrer les changements de taxonomie, organiser la validation des annotations et définir les objectifs de qualité avant les tests finaux. |
| Opérateur de revue | Examiner les sources et preuves, décider avec une identité et un motif, conserver la traçabilité des corrections. |
| Analyste | Utiliser les vues de référence et distinguer les données retenues des propositions non arbitrées. |
| Mainteneur | Implémenter et tester le pipeline, versionner les traitements, surveiller les erreurs et documenter la restauration. |

Une personne peut cumuler plusieurs rôles au pilote local. L’identité d’un opérateur ne doit jamais être inventée ; sa configuration est requise avant une décision de revue au Gate 8.

## Concepts et invariants métier

| Concept | Règle |
| --- | --- |
| `SourceMessage` | Publication originale immuable ; une édition distincte est une nouvelle version de source. |
| `EventCandidate` | Proposition issue d’une extraction précise ; un candidat représente un seul fait. |
| `Event` | Fait canonique avec identifiant stable ; il peut avoir plusieurs mentions. |
| `Evidence` | Citation vérifiée dans la version du texte nettoyé, avec offsets Unicode `[start, end)`. |
| `EventMention` | Rattachement documenté d’un candidat et de sa source à un événement. |
| `EventObservation` | Affirmation propre à une source ; une contradiction reste consultable. |
| `EventRevision` | État accepté du fait et de ses bilans, conservant l’état précédent, le motif et l’auteur ou la règle autorisée. |
| `ProcessingRun` | Versions du code, modèles, prompts, schémas, taxonomie, référentiel et politique de matching. |

Les catégories V3 sont conservées : `CRIME`, `ARMED_CONFLICT`, `CIVIL_UNREST`, `SECURITY_OPERATION`, `ACCIDENT`, `DISASTER`, `DISAPPEARANCE` et `OTHER_PUBLIC_SAFETY`. Les sous-types et tags restent ceux de la spécification données V4.4 ; aucune extension implicite n’est admise.

Les sept impacts sont `death_count`, `injured_count`, `missing_count`, `displaced_count`, `arrested_count`, `kidnapped_count` et `rescued_count`. Une quantité inconnue reste `NULL`. Une date relative nécessite un ancrage connu ; un point géographique exige une précision suffisante.

Un message sans fait exploitable conserve sa source et une extraction vide. Le LLM ne choisit pas l’identifiant canonique et n’écrit jamais directement dans `core.events`.

## Politique initiale de rapprochement et de revue

Identifiant documentaire de la politique : `v1-review-first-001`. Les paramètres et seuils exécutables seront versionnés lors de l’implémentation. Aucun seuil numérique de fusion n’est arrêté au Gate 0.

| Décision proposée | Application prévue en V1 |
| --- | --- |
| `NEW_EVENT` | Création permise seulement si l’extraction est valide, étayée et si la recherche de faits existants est concluante selon la politique. Si le lieu ou la date manque, ou si la recherche est indisponible ou non concluante, demander une revue. L’absence de voisin ne suffit pas. |
| `SAME_EVENT` | Rattachement automatique limité à une identité de fait déterministe et fiable, ou à une politique ultérieure calibrée et approuvée. Avant cette validation, toute proposition de rattachement fondée sur la sémantique passe en revue. |
| `UPDATE_PROPOSED` | Conserver l’observation ; une modification sensible des impacts humains nécessite une validation humaine en V1. |
| `REVIEW_REQUIRED` | Ouvrir un dossier consultable ; aucune fusion ni modification du bilan courant ne découle implicitement de la proposition. |

Les périodes précises incompatibles, lieux précis incompatibles, identités fiables distinctes et circonstances contradictoires bloquent un rapprochement automatique, quelle que soit la proximité vectorielle. Les dates ou lieux inconnus nécessitent une voie de recherche élargie.

La recherche compare des embeddings du même `embedding_spec_id`. Le score cosinus est une proximité, pas une probabilité de doublon. Le pilote utilise une recherche exacte ; un index de voisinage sera introduit uniquement si les mesures le justifient.

La CLI de revue doit permettre de lister, inspecter et décider. Les actions sont `CREATE_EVENT`, `LINK_EXISTING`, `ACCEPT_UPDATE`, `REJECT_CANDIDATE` et `DEFER`. Une identité d’opérateur et une justification sont obligatoires. `DEFER` conserve le dossier `OPEN`. Les fusions et séparations d’événements canoniques exigent une procédure humaine autorisée et auditée.

L’application d’une décision est transactionnelle : contrôler le dossier et la révision courante, puis enregistrer l’action, les liens, observations et révisions ensemble. Une décision devenue obsolète retourne un conflit explicite. L’historique des actions n’est jamais écrasé.

Les trois dimensions d’état restent distinctes :

- Jobs techniques : `PENDING`, `CLAIMED`, `RETRY_WAIT`, `SUCCEEDED`, `BLOCKED`, `FAILED`.
- Qualité métier : `AUTO_VALIDATED`, `REVIEW_REQUIRED`, `HUMAN_VALIDATED`, `REJECTED`.
- Dossiers de revue : `OPEN`, `RESOLVED`, `CANCELLED`.

Un job réussi peut produire un candidat qui attend encore une décision humaine. Les propositions non retenues n’alimentent pas les agrégats de référence.

## Scénarios à vérifier au fil des Gates

| Cas | Résultat attendu | Gates |
| --- | --- | --- |
| Même export importé deux fois | Même version de source ; pas de duplication des résultats pour la même exécution. | 3–4 |
| Édition d’une publication | Nouvelle version ; anciennes sources, preuves et décisions conservées. | 3–4 |
| Panne après extraction valide | Reprise de l’étape en échec sans extraction redondante ; écriture tardive d’un ancien worker refusée. | 4 |
| Message sans fait / message avec deux faits | Respectivement zéro candidat / deux candidats distincts et sourcés. | 5–6 |
| Nombre, date ou lieu absent | Inconnu conservé ; aucune quantité ni précision inventée. | 5–6 |
| Deux récits du même accident | Un événement et deux mentions après rapprochement validé. | 7–8 |
| Deux accidents similaires mais distincts | Deux événements ; les éléments distinctifs priment sur la proximité. | 7–8 |
| Bilan annoncé à 2 puis à 3 morts | Bilan courant 3 après validation, jamais 5 ; l’ancien bilan reste consultable. | 8 |
| Annonces contradictoires | Observations conservées ; aucune modification sensible sans décision. | 8 |
| Deux opérateurs décident simultanément | Une seule application ; conflit explicite pour la décision obsolète. | 8 |
| Export et tableau de bord | Mêmes chiffres que SQL pour une même version analytique. | 9 |
| Restauration sur un environnement propre | Données et historique récupérés ; dépendance Ollama documentée et testée. | 11 |

## Évaluation et conditions de traitement complet

Le Gate 1 prépare un premier jeu d’extraction de 100 messages et un jeu distinct de paires « même fait », « fait distinct », « actualisation » et « incertain ». Les faits liés restent dans le même groupe lors de la séparation calibration/évaluation finale. Les annotations proposées par une IA ne sont pas présentées comme une vérité terrain validée par un opérateur.

Les mesures couvrent la qualité par champ, les preuves, le rappel des voisins, la précision et les erreurs de fusion, la qualité des mises à jour, la charge de revue et les temps de traitement. Les seuils des Gates 5, 7 et 8 sont fixés avant les évaluations finales ; ils restent à définir au Gate 1.

Le traitement complet attend notamment la disponibilité d’une revue CLI utilisable et les validations des Gates 5 à 8. Une sauvegarde récupérable et des sorties analytiques réconciliées font partie de la livraison finale. Les contrôles de protection des données et le cadre d’utilisation des sources doivent être documentés avant exploitation complète ; le cadrage n’atteste aucune validation juridique.

## Écarts documentaires et décisions de travail

| Référence | Ambiguïté constatée | Règle retenue / suite |
| --- | --- | --- |
| CDC technique, introduction et §15 ; CDC fonctionnel §15 | Certains passages demandent encore l’alignement sur des documents V3 alors que les versions fonctionnelle et données V4.4 sont présentes. | Utiliser les trois documents V4.4 selon leur domaine. Les références V3 restent historiques ; la taxonomie reste conservée. |
| CDC technique §4.2 et tableau §5 | `review` est parfois qualifié de futur ou facultatif. | La CLI de revue est obligatoire en V1 au Gate 8. L’interface web et un service web dédié restent facultatifs. |
| CDC technique §8.4–8.5 et §8.9 | Une absence de voisin pourrait être interprétée comme une création automatique suffisante. | Les conditions restrictives du §8.9 et de la politique ci-dessus s’appliquent. Une recherche non concluante conduit en revue. |
| CDC technique §6.2 ; spécification données §6 | Les noms indicatifs de champs de jobs diffèrent (`status`/`state`, `lease_until`/`lease_expires_at`, clés techniques). | Le contrat porte sur les états, l’idempotence et la possession du lease. Une nomenclature SQL unique sera fixée et documentée aux Gates 3–4. |
| CDC technique §7 ; spécification données §11 | Les noms indicatifs des vues analytiques diffèrent (`facts_events`, `events_flat`). | Au Gate 9, publier un contrat de vues unique construit sur les révisions courantes acceptées. |
| Références au guide d’implémentation V4 et au projet us_election_project | Ces références ne font pas partie des fichiers locaux examinés. | Les fiches par Gate servent de guide opératoire progressif. Aucune conformité au contenu externe non consulté n’est revendiquée. |
| Exemples JSON et schémas proposés | Le format réel de l’export et la dimension des vecteurs ne sont pas encore validés. | Mapping de source au Gate 1 ; dimensions et compatibilité vectorielle au Gate 7. |

## État de l’environnement observé

Contrôles locaux du 20 novembre 2026, limités à l’identification de l’environnement :

| Élément | Observation |
| --- | --- |
| Système | Ubuntu 26.04.1 LTS, noyau Linux WSL2, architecture x86_64. |
| Python accessible | Python 3.14.4 ; la version de l’image applicative sera choisie après vérification des dépendances au Gate 2. |
| Client Docker | 29.9.2 ; accès au moteur et compatibilité non vérifiés ici. |
| Docker Compose | v5.6.1 ; lancement des services non testé ici. |
| `uv`, `ollama`, `psql` dans le PATH WSL | Non trouvés. Cela ne permet pas de conclure à l’absence d’Ollama sur Windows. |
| Git | Aucun dépôt lors du diagnostic initial. Dépôt local ensuite initialisé sur `main` le 20 novembre 2026 à la demande de l’utilisateur, avec exclusions des données privées vérifiées. |

Commandes de diagnostic utilisées, depuis la racine du projet :

```bash
uname -srm
cat /etc/os-release
python3 --version
docker --version
docker compose version
command -v uv
command -v ollama
command -v psql
git status --short
```

Une commande `command -v` sans résultat signifie uniquement que l’exécutable n’est pas dans le PATH courant. L’erreur Git du diagnostic initial indiquait l’absence de dépôt ; celui-ci a ensuite été initialisé. Le [suivi de progression](SUIVI_PROGRESSION.md) consigne la mise en place du versionnement.

## Contrôle de sortie du Gate 0

- [x] Périmètre V1, exclusions et rôles décrits.
- [x] Concepts, invariants et scénarios d’acceptation définis.
- [x] Politique initiale de rapprochement et de revue documentée.
- [x] Écarts entre documents consignés et décisions de travail explicites.
- [x] Architecture, environnement observé et vérifications futures distingués.
- [x] README, plan et suivi disponibles.

Le Gate 0 valide ce cadrage documentaire. Les preuves de fonctionnement et les objectifs chiffrés restent attachés à leurs Gates ; aucun modèle, schéma SQL ou service n’est déclaré testé par ce seul document.
