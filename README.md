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

Le package Python cible est `src/telegram_data`. Docker Compose hébergera PostgreSQL avec PostGIS/pgvector et les services applicatifs. Ollama restera sur l’hôte : Qwen 2.5:7b est le modèle pilote d’extraction et Qwen3-Embedding:0.6b le candidat initial pour les embeddings. Les versions, dimensions et performances seront mesurées aux Gates correspondants.

La CLI de revue fait partie de la V1. L’interface web, Telegram en direct, Kafka et Spark sont des extensions facultatives.

## Démarrage du socle Python

Avec Python 3.14.4 et uv installé, depuis le dépôt :

```bash
uv sync --locked
uv run --locked telegram-data doctor
uv run --locked python -m unittest discover -s tests/unit -p 'test_*.py' -q
```

Dans l’environnement déjà installé, `.venv/bin/telegram-data doctor` fonctionne directement. Ce diagnostic vérifie la configuration locale ; l’accès à PostgreSQL et à Ollama sera vérifié lors de l’intégration des services. Voir les [instructions de configuration](docs/02-Socle_Python.md).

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
- [Revue des fixtures et des critères proposés](docs/01-Revue_Fixtures.md)
- [Fixtures de structures réelles et scénarios d’édition](docs/01-Fixtures_Sources.md)
- [CDC fonctionnel V4.4](docs/Telegram_Data_CDC_Fonctionnel_V4_4_Aligne.docx)
- [CDC technique V4.4](docs/Telegram_Data_CDC_Technique_V4_4_Consolide.docx)
- [Spécification des données et du contrat IA V4.4](docs/Telegram_Data_Specification_Donnees_Taxonomie_IA_V4_4_Alignee.docx)

## État du projet

Le cadrage documentaire est établi. Le profilage a recensé 41 804 messages. Le jeu d’extraction enrichi contient 109 messages : 105 annotations validées après intégration des réponses de `diiblo` (40 pertinentes et 65 exclusions), et quatre propositions en brouillon. Les huit catégories sont représentées parmi les annotations validées. Le jeu de rapprochement conserve trois paires validées et 27 à finaliser. Les groupes de calibration sont préparés et 24 candidats sont réservés pour un test final encore non annoté et non gelé. Le socle Python et la commande `telegram-data doctor` sont installables et vérifiés ; la suite comprend 99 tests. Les migrations, conteneurs et modèles restent à implémenter ou à tester.

Les sources, jeux d’évaluation contenant des messages, exports, sauvegardes et secrets restent locaux et sont exclus du versionnement par `.gitignore`. Les fichiers d’export Telegram sont aussi exclus des futurs contextes de build par `.dockerignore`.
