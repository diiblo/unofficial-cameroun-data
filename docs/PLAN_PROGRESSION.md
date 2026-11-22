# Telegram Data plan global de progression

Date : 20 novembre 2026. Base documentaire : spécifications V4.4. Statut : plan de travail retenu ; avancement et preuves dans le [suivi de progression](SUIVI_PROGRESSION.md).

La [checklist des tâches](CHECKLIST.md) détaille les travaux terminés et les validations restantes pour chaque Gate.

Ce plan organise la réalisation de la V1 en douze étapes de validation, appelées « Gates ». Chaque étape produit un résultat utilisable, des tests et une documentation permettant de la reproduire.

## Objectif et périmètre de la V1

Transformer l’historique Telegram en un registre d’événements structurés et traçables, permettre la revue humaine et fournir des analyses cohérentes.

Un message peut décrire plusieurs événements ; plusieurs messages peuvent mentionner le même événement. Les statistiques comptent les faits distincts et utilisent leurs bilans courants acceptés, sans additionner les annonces successives.

La stack cible comprend Python, PostgreSQL avec PostGIS et pgvector, Docker Compose et Ollama sur la machine hôte. Qwen 2.5:7b est le modèle pilote d’extraction ; le candidat initial Qwen3-Embedding:0.6b est remplacé par `qwen3-embedding:4b` à la demande de l’utilisateur le 22 novembre 2026 ([ADR 0002](adr/0002-modele-embeddings-4b.md)). Leur qualité reste à évaluer. L’analyse repose sur Jupyter, Polars, DuckDB, les exports et Power BI.

## Étapes et critères de validation

| Gate | Travail et livrables | Critère de passage |
| --- | --- | --- |
| **0 — Cadrer le projet** | Fixer le périmètre V1, harmoniser les documents, consigner les décisions d’architecture et les règles de revue. Créer le README et le suivi de progression. | Les contrats métier, responsabilités et critères de validation sont explicites ; les incohérences documentaires sont résolues ou consignées. |
| **1 — Comprendre la source et préparer l’évaluation** | Profiler l’export progressivement : structure, textes, médias, dates, éditions et identité du canal. Constituer un premier jeu de 100 messages annotés et un jeu distinct de paires pour le rapprochement. | Les formats sont documentés et les jeux de calibration et d’évaluation sont séparés, sans répartir un même événement entre les deux. |
| **2 — Installer le socle technique** | Préparer le package Python, les dépendances verrouillées et Docker Compose : PostgreSQL avec PostGIS/pgvector, worker et Jupyter. Tester l’accès à Ollama sur l’hôte. | Démarrage reproductible, migrations exécutables, extensions SQL et deux modèles locaux accessibles. |
| **3 — Importer et conserver les sources** | Développer l’import progressif, la reconstruction du texte, les empreintes et le versionnement des éditions. Journaliser les anomalies. | Réimporter le même contenu ne crée aucun doublon ; une édition crée une nouvelle version sans effacer l’ancienne. |
| **4 — Rendre le traitement durable** | Construire la file PostgreSQL et les étapes `EXTRACT → VALIDATE → EMBED → MATCH → APPLY`, avec réservation temporaire, tentatives et reprise. | Un arrêt ou une panne permet une reprise sans perte ni duplication ; un worker dont la réservation a expiré ne peut plus valider son travail. |
| **5 — Extraire les événements avec l’IA** | Implémenter le fournisseur Ollama, les prompts versionnés et le contrat JSON. Évaluer Qwen 2.5:7b sur les messages annotés. | Extraction de zéro, un ou plusieurs faits, avec preuves ; résultats mesurés selon des critères définis avant l’évaluation finale. |
| **6 — Valider et normaliser** | Contrôler la taxonomie, les citations, les dates, les lieux et les impacts. Orienter les cas incertains vers la revue. | Aucune donnée invalide n’entre dans le registre canonique ; les valeurs absentes restent inconnues. |
| **7 — Retrouver les faits proches** | Construire les signatures par candidat, produire les embeddings et implémenter la recherche pgvector. Versionner les modèles et les recettes. | Seuls des vecteurs compatibles sont comparés ; la qualité de recherche est mesurée sur les paires annotées. |
| **8 — Rapprocher, réviser et arbitrer** | Implémenter les décisions nouveau fait, même fait, actualisation ou revue ; les mentions, observations et révisions ; la CLI de revue. | Les scénarios de doublon, contradiction et bilan révisé fonctionnent ; chaque décision est attribuée et auditée. |
| **9 — Produire les analyses et exports** | Créer les vues analytiques, notebooks et exports CSV, XLSX, Parquet et GeoJSON ; préparer la connexion Power BI. | Les exports et tableaux de bord donnent les mêmes agrégats que les vues SQL pour une même version des données. |
| **10 — Traiter l’historique complet** | Exécuter le traitement intégral, suivre les erreurs, mesurer la charge de revue et rechercher les quasi-doublons résiduels. | Chaque source a un état explicite ; les volumes sources → candidats → événements sont réconciliés et un rapport qualité est disponible. |
| **11 — Fiabiliser et livrer** | Tester sauvegarde/restauration, installation sur un environnement propre, configuration des accès et procédures d’exploitation. | Le projet peut être redémarré, restauré et exploité à partir de sa documentation. |

## Règles de progression

Le travail commence par de petits volumes avant d’augmenter la charge. Le traitement complet attend la validation de l’extraction, du rapprochement et de la revue humaine.

La similarité vectorielle seule ne déclenche aucune fusion. Les rapprochements incertains et les modifications sensibles des bilans passent par une validation humaine en V1. Chaque information retenue reste liée à sa source et à ses preuves ; les observations contradictoires et les révisions antérieures sont conservées.

Chaque Gate possède une fiche comprenant l’objectif, les prérequis, les commandes, les résultats attendus, les tests, les problèmes rencontrés et son statut. Les statuts de suivi sont : **à faire**, **en cours**, **validé** et **bloqué**. Un Gate est validé uniquement lorsque les preuves attendues sont disponibles. Le [suivi de progression](SUIVI_PROGRESSION.md) centralise les statuts à jour.

Le calendrier sera estimé après les premières mesures sur la machine et les modèles.

## Point de départ et accès à la source

Le **Gate 0** est documenté dans le [cadrage](00-Cadrage.md) et les [décisions d’architecture](adr/0001-architecture-v1.md). Le **Gate 1** est en cours ; voir le [suivi de progression](SUIVI_PROGRESSION.md) pour les preuves et les validations restantes.

La lecture de `docs/result.json`, initialement exclue, a été explicitement autorisée le 20 novembre 2026 pour le Gate 1. Le [profilage réel](01-Exploration_Source.md) est réalisé ; les annotations et partitions d’évaluation restent à valider. Les sources et échantillons contenant des messages restent locaux, hors du versionnement. Les exemples synthétiques complètent les contrôles ; ils ne permettent pas de valider à eux seuls le contrat de l’export réel.

## Évolutions après la V1

Telegram en direct, l’interface web, Kafka et Spark restent des évolutions selon les besoins constatés. Dans les spécifications, les Gates 12 et 13 correspondent respectivement à l’extension Telegram direct/Kafka et à Spark distribué ; ils sont facultatifs et ne bloquent pas la livraison de la V1.

## Documents de référence

- [Cahier des charges fonctionnel et métier V4.4](Telegram_Data_CDC_Fonctionnel_V4_4_Aligne.docx)
- [Cahier des charges technique et architecture V4.4](Telegram_Data_CDC_Technique_V4_4_Consolide.docx)
- [Spécification des données, taxonomie et contrat IA V4.4](Telegram_Data_Specification_Donnees_Taxonomie_IA_V4_4_Alignee.docx)
