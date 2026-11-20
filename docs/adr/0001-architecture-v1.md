# ADR 0001 Architecture de la V1 historique

Date : 20 novembre 2026. Statut : retenu pour la préparation de la V1, conformément au plan de progression accepté. Les composants seront validés aux Gates associés.

## Contexte

Le premier usage porte sur un export Telegram historique et des modèles locaux. Le besoin central est de transformer des publications en faits distincts, avec provenance, reprises fiables, rapprochement prudent et bilans historisés. Le pilote doit rester reproductible et exploitable sur l’environnement WSL2 du projet.

## Décisions

| Sujet | Choix de départ | Validation |
| --- | --- | --- |
| Code | Un package Python `src/telegram_data` partagé par import, workers, revue et exports. Dépendances déclarées dans `pyproject.toml` et verrouillées dans `uv.lock`. | Gate 2 |
| Services | Docker Compose pour la base et les composants applicatifs. Services d’import ponctuel, worker et Jupyter selon les usages ; CLI de revue disponible en V1. | Gates 2 et 8 |
| Modèles | Ollama sur l’hôte, URL configurable ; Qwen 2.5:7b pour l’extraction et Qwen3-Embedding:0.6b comme candidat d’embeddings. | Accès au Gate 2, qualité aux Gates 5 et 7 |
| Base | Une image PostgreSQL contenant PostGIS et pgvector compatibles. Migrations SQL versionnées ; schémas `raw`, `pipeline`, `staging`, `core`, `audit`, `analytics`. | Gates 2–4 |
| File durable | Jobs PostgreSQL par étape, idempotence, réservation temporaire et token de possession, reprises et artefacts persistés. Aucun appel Ollama sous transaction SQL ouverte. | Gate 4 |
| Contrôle de charge | Lecture pilote par lots de 20 ; un message par requête d’extraction ; un appel IA externe à la fois au départ. Valeurs ajustées sur mesures. | Gates 4–5 et 7 |
| Source | Lecture progressive ; payload original et éditions conservés ; identité de canal vérifiée sur l’export réel. | Gates 1 et 3 |
| Extraction | Zéro, un ou plusieurs candidats par message ; JSON strict et preuves contrôlées avant entrée dans le registre canonique. | Gates 5–6 |
| Recherche | Signature et embedding par candidat valide, espace vectoriel et recette versionnés, comparaison dans le même espace ; recherche exacte au pilote, top-k initial 5–10 à évaluer. | Gate 7 |
| Décision | Politique initiale `v1-review-first-001` du [cadrage](../00-Cadrage.md). Similarité seule insuffisante ; priorité aux contradictions et à la revue. | Gate 8 |
| Application | Un seul worker APPLY au départ ; recontrôle de l’état courant et écritures atomiques. La revue utilise les mêmes invariants. Réconciliation des quasi-doublons résiduels. | Gates 4, 8 et 10 |
| Bilans | Observations sourcées séparées des révisions acceptées. Les vues de référence lisent la révision courante ; les annonces ne sont pas additionnées. | Gates 8–9 |
| Analyse | PostgreSQL `analytics.*` comme référence ; Jupyter, Polars, DuckDB, exports et Power BI comme consommateurs. | Gate 9 |
| Extensions | Telegram live, interface web, Kafka et Spark après justification ; aucun de ces éléments ne bloque la V1 historique. | Après V1 |

## Conséquences

PostgreSQL porte la conservation, la file durable et les transactions : ses sauvegardes et sa restauration font partie des exigences de livraison. Les contraintes SQL empêchent les doublons techniques ; elles ne garantissent pas à elles seules l’unicité sémantique des faits.

Le traitement démarre avec une concurrence limitée afin de mesurer la contention entre extraction et embeddings. Toute augmentation nécessite des mesures et des contrôles de concurrence adaptés.

La portabilité inclut le dépôt, les images, les dépendances verrouillées, une sauvegarde restaurable et un manifeste Ollama. Les modèles restent hors des images Docker. Les versions et digests ne seront renseignés qu’après vérification.

Les sources, leurs dérivés sensibles, les signatures vectorielles, les sauvegardes et les secrets restent hors du versionnement et des images. L’accès aux textes bruts est limité aux usages d’exploitation et de revue ; les identités personnelles sont exclues par défaut des sorties analytiques.

## Points restant à déterminer

- Format constaté de l’export, mapping des champs et fixtures réelles au Gate 1.
- Objectifs chiffrés d’évaluation avant les tests finaux des Gates 5, 7 et 8.
- Versions Python, images et dépendances compatibles, accès au moteur Docker et à Ollama au Gate 2.
- Noms SQL exacts et contraintes transactionnelles aux Gates 3–4 et 7–8.
- Modèle d’embeddings, dimension réelle et recette mesurée au Gate 7.
- Identité de l’opérateur, procédure de correction des fusions/séparations et contrôles de revue au Gate 8.
- Noms et contrat des vues analytiques au Gate 9 ; procédures de conservation et restauration avant exploitation complète.

## Références

- [Cadrage et écarts documentaires](../00-Cadrage.md)
- [CDC technique V4.4](../Telegram_Data_CDC_Technique_V4_4_Consolide.docx), §1–8 et §14.
- [CDC fonctionnel V4.4](../Telegram_Data_CDC_Fonctionnel_V4_4_Aligne.docx), §7–14.
- [Spécification données V4.4](../Telegram_Data_Specification_Donnees_Taxonomie_IA_V4_4_Alignee.docx), §4–12.
