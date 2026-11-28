# Telegram Data

Telegram Data transforme des publications Telegram en un registre de faits de sécurité publique structurés, sourcés et analysables. Un message peut décrire plusieurs faits ; plusieurs messages peuvent décrire le même fait.

Le projet avance selon les [douze Gates du plan global](docs/PLAN_PROGRESSION.md). Le [suivi de progression](docs/SUIVI_PROGRESSION.md) indique les résultats disponibles et les validations restantes.

## Périmètre de la V1

- Import progressif d’un export historique Telegram, avec conservation du contenu original et de ses éditions.
- Extraction locale de zéro, un ou plusieurs événements par message, avec preuves textuelles.
- Validation des catégories, dates, lieux et impacts humains ; valeurs inconnues conservées à `NULL`.
- Recherche des faits proches et rapprochement contrôlé, avec revue humaine en ligne de commande.
- Historisation des observations et des bilans acceptés, sans addition des annonces successives.
- Analyses SQL, notebooks, exports CSV/XLSX/Parquet/GeoJSON et exploitation Power BI.

Le système structure des informations rapportées ; il ne certifie pas la véracité judiciaire des récits. Les identités personnelles sont exclues par défaut des sorties analytiques.

## Architecture retenue

```text
Export Telegram
    → import progressif et sources versionnées
    → file de travaux PostgreSQL
    → extraction locale et validation
    → embeddings par fait et recherche de voisins
    → nouveau fait / mention / actualisation / revue
    → événements canoniques, observations et révisions
    → vues analytiques et exports
```

Le package Python est `src/telegram_data`. Docker Compose héberge PostgreSQL avec PostGIS/pgvector, l’application et ses tests. Ollama reste sur l’hôte : `qwen2.5:7b` est le modèle pilote d’extraction et `qwen3-embedding:4b` celui des embeddings, selon la [décision du 22 novembre](docs/adr/0002-modele-embeddings-4b.md). Les performances métier seront évaluées aux Gates correspondants.

La CLI de revue fait partie de la V1. L’interface web, Telegram en direct, Kafka et Spark sont des extensions facultatives.

## Démarrage avec Docker

Avec Docker Compose, depuis le dépôt, préparer `.env` selon les [instructions Docker](docs/02-Docker.md), puis :

```bash
docker compose build db app tests notebook
docker compose run --rm tests
docker compose up -d --wait db
docker compose run --rm app migrate status --json
docker compose run --rm app migrate apply --json
docker compose run --rm app doctor --check-services --json
docker compose run --rm app models-smoke --json --timeout 180
docker compose run --rm worker
docker compose up -d --wait notebook
```

Python, uv et le pilote SQL sont installés dans les images. Le diagnostic retourne un code `1` si PostgreSQL, ses extensions ou les modèles Ollama ne sont pas disponibles ; sans `--check-services`, il valide seulement la configuration.

`models-smoke` lance des inférences sur des exemples synthétiques, mesure la dimension des embeddings et vérifie leur stockage temporaire dans pgvector. Les [résultats Ollama](docs/02-Ollama.md) distinguent ces essais techniques de l’évaluation métier.

Sous Fedora avec le contexte Docker `kiri`, vérifier l’accès à Ollama **depuis le conteneur** avant les essais de modèles ; le [diagnostic de portabilité](docs/02-Docker.md#portabilité-fedora-et-kiri) indique le point à contrôler.

`migrate status` consulte l’historique en lecture seule ; `migrate apply` applique les scripts manquants dans une transaction. Les [migrations du socle](docs/02-Migrations.md) sont vérifiées par `docker compose run --rm integration-tests` dans des bases temporaires.

JupyterLab est accessible sur `http://127.0.0.1:8888` avec le jeton obtenu par `docker compose exec notebook jupyter server list`. Le [guide des services](docs/02-Services.md) décrit le dossier persistant et le précontrôle du worker, qui ne traite encore aucun message.

## Documentation

- [Consignes de travail et commits par étape](AGENTS.md)
- [Plan global de progression](docs/PLAN_PROGRESSION.md)
- [Checklist des tâches réalisées et restantes](docs/CHECKLIST.md)
- [Suivi des Gates et preuves disponibles](docs/SUIVI_PROGRESSION.md)
- [Cadrage métier, politique de rapprochement et cohérence documentaire](docs/00-Cadrage.md)
- [Décisions d’architecture de la V1](docs/adr/0001-architecture-v1.md)
- [Exploration de l’export et commandes du Gate 1](docs/01-Exploration_Source.md)
- [Protocole d’annotation](docs/PROTOCOLE_ANNOTATION.md)
- [Annotations initiales et dossier local à revoir](docs/01-Annotations_Initiales.md)
- [Jeu initial de rapprochement et dossier de paires à revoir](docs/01-Jeu_Rapprochement.md)
- [Revue humaine intégrée et décisions restantes](docs/01-Revue_Humaine.md)
- [Couverture du jeu annoté et complément ciblé](docs/01-Couverture_Annotations.md)
- [Groupes de partition et préparation de l’évaluation](docs/01-Groupes_Evaluation.md)
- [Réserve de candidats au jeu final](docs/01-Reservation_Jeu_Final.md)
- [Installation du socle Python et diagnostic local](docs/02-Socle_Python.md)
- [Construction, démarrage et diagnostic dans Docker](docs/02-Docker.md)
- [Versions et digests des images Docker](docs/docker-lock.md)
- [Modèles Ollama, digests et essais synthétiques](docs/02-Ollama.md)
- [Migrations PostgreSQL et tests d’intégration](docs/02-Migrations.md)
- [Services worker et Jupyter, accès et contrôles](docs/02-Services.md)
- [Ingestion RAW, hash sémantique et versionnement des éditions](docs/03-Ingestion_RAW.md)
- [File durable des jobs, réservations à bail et reprise](docs/04-Jobs_Reprise.md)
- [Extraction IA structurée, preuves et découpage des messages longs](docs/05-Extraction_IA.md)
- [Validation déterministe, résolution temporelle et normalisation géographique](docs/06-Validation_Normalisation.md)
- [Signatures versionnées, espaces vectoriels et recherche pgvector](docs/07-Embeddings_Pgvector.md)
- [Propositions de rapprochement, revue humaine et bilans historisés](docs/08-Matching_Revue.md)
- [Corrections canoniques, fusions et séparations auditées](docs/08-Corrections_Canoniques.md)
- [Protocole d’évaluation et diagnostic de calibration du rapprochement](docs/08-Evaluation_Matching.md)
- [Vues analytiques de référence, exports CSV/XLSX/Parquet/GeoJSON et réconciliation BI](docs/09-Analytique_BI.md)
- [Précontrôle du traitement complet, quasi-doublons et rapport qualité](docs/10-Backfill_Complet.md)
- [Sauvegarde, restauration, sécurité et exploitation de la V1](docs/11-Fiabilisation_Exploitation.md)
- [Procédures de reprise, d’exploitation et de dépannage (PB_01)](docs/troubleshooting/PB_01_Exploitation_Depannage.md)
- [Revue des fixtures et des critères proposés](docs/01-Revue_Fixtures.md)
- [Fixtures de structures réelles et scénarios d’édition](docs/01-Fixtures_Sources.md)
- [CDC fonctionnel V4.4](docs/Telegram_Data_CDC_Fonctionnel_V4_4_Aligne.docx)
- [CDC technique V4.4](docs/Telegram_Data_CDC_Technique_V4_4_Consolide.docx)
- [Spécification des données et du contrat IA V4.4](docs/Telegram_Data_Specification_Donnees_Taxonomie_IA_V4_4_Alignee.docx)

## État du projet

Les composants techniques développés pour les Gates 2 à 11 ont été vérifiés dans l’ancien environnement Docker : **184 tests unitaires** sans réseau et **38 tests d’intégration PostgreSQL** sur bases temporaires. Le worker Compose reste limité au précontrôle ; l’orchestration des étapes EXTRACT → VALIDATE → EMBED → MATCH pour l’historique complet reste à implémenter et à vérifier. Le parcours du Gate 8 conserve les propositions, observations et révisions ; toute création, tout rattachement et toute modification de bilan exigent une décision humaine explicite (`review list/show/event/decide` et `review correct`). `match evaluate` mesure hors ligne les propositions, l’automatisation et la couverture sans mélanger les brouillons IA avec les références revues. Au Gate 9, les vues `analytics.*` et la commande `export all / reconcile` produisent les sorties CSV, XLSX, Parquet et GeoJSON sans identités personnelles et réconcilient les agrégats avec SQL (`reconciliation_delta = 0`). Au Gate 10, `backfill preflight / near-duplicates / report` contrôle les équations comptables des volumes, la reconstruction des bilans courants et les quasi-doublons résiduels tout en bloquant le traitement massif tant que les Gates 1, 5, 7 et 8 ne sont pas attestés. Au Gate 11, `ops backup / restore / security-check` assure la sauvegarde logique signée SHA-256, la restauration transactionnelle vérifiée sur base PostgreSQL vierge et l’audit de sécurité/portabilité. Le Gate 1 et les évaluations finales des Gates 5, 7 et 8 restent ouverts : sur 109 messages d’extraction, 105 annotations sont validées et quatre restent en brouillon ; trois paires sont validées et 27 restent à finaliser. Les groupes de calibration sont préparés et 24 candidats sont réservés pour un test final encore non annoté et non gelé. Le [suivi](docs/SUIVI_PROGRESSION.md) distingue les contrôles techniques des évaluations métier.

Les sources, jeux d’évaluation contenant des messages, exports, sauvegardes et secrets restent locaux et sont exclus du versionnement par `.gitignore` et des contextes de build par `.dockerignore`.
