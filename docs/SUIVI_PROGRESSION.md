# Suivi de progression de Telegram Data

Mis à jour le 22 novembre 2026. Le [plan global](PLAN_PROGRESSION.md) définit les livrables et critères de passage ; la [checklist](CHECKLIST.md) suit les tâches réalisées et restantes. Un statut « validé » s’appuie sur des preuves adaptées au Gate ; un document d’architecture ne constitue pas une preuve de fonctionnement.

| Gate | Statut | Preuves disponibles ou travail restant |
| --- | --- | --- |
| 0 — Cadrage | **Validé pour le cadrage documentaire** | [Cadrage et contrôle de sortie](00-Cadrage.md), [ADR 0001](adr/0001-architecture-v1.md), [README](../README.md), plan et suivi. Les écarts documentaires sont consignés. |
| 1 — Source et jeux annotés | **En cours** | [Profilage](01-Exploration_Source.md), [jeux initiaux](01-Annotations_Initiales.md), [rapprochement](01-Jeu_Rapprochement.md), [revue humaine](01-Revue_Humaine.md), [couverture enrichie](01-Couverture_Annotations.md), [cibles à confirmer](PROTOCOLE_ANNOTATION.md) et [fixtures](01-Fixtures_Sources.md). 109 messages, 105 annotations validées, quatre brouillons et 3 paires validées ; partitions et critères définitifs à finaliser. |
| 2 — Socle technique | **En cours** | [Docker et Compose](02-Docker.md), [versions et digests](docker-lock.md), pilote psycopg et 114 tests dans Docker vérifiés. PostgreSQL, ses extensions et le volume persistant opérationnels. [Essais Ollama](02-Ollama.md) réussis pour `qwen2.5:7b` et `qwen3-embedding:4b` ; 2 560 dimensions et aller-retour SQL vérifiés. Migrations exécutables et services worker/Jupyter à préparer avant clôture. |
| 3 — Ingestion RAW | À faire | Import progressif, identité de canal, réimport et éditions. |
| 4 — Jobs et reprise | À faire | File durable, étapes, leases, idempotence et reprise après panne. |
| 5 — Extraction IA | À faire | Contrat JSON, prompts, preuves et benchmark d’extraction. |
| 6 — Validation | À faire | Taxonomie, preuves, dates, géographie et impacts. |
| 7 — Embeddings | À faire | Espaces compatibles, modèle et dimensions mesurés, rappel des voisins. |
| 8 — Matching et revue | À faire | Décisions, observations, révisions, CLI et tests de concurrence. |
| 9 — Analytique | À faire | Vues, exports et tableaux de bord réconciliés. |
| 10 — Historique complet | À faire | Traitement complet après validation des Gates requis ; rapport qualité et comptabilité des volumes. |
| 11 — Fiabilisation | À faire | Installation propre, sauvegarde/restauration et procédures d’exploitation. |

## Journal de progression

### 20 novembre 2026

- Lecture des trois spécifications V4.4 et enregistrement du plan global.
- Cadrage de la V1, politique initiale de rapprochement et de revue, scénarios d’acceptation et décisions d’architecture documentés.
- Références historiques V3, ambiguïtés autour de la revue CLI et différences de noms SQL consignées dans le cadrage.
- Identification de l’environnement WSL2 et des versions de Python, Docker et Compose ; aucun service applicatif déclaré opérationnel.
- Fichiers d’exclusion préparés pour les sources, dérivés sensibles, secrets et futurs builds Docker.
- Autorisation explicite reçue pour lire l’export et préparer le Gate 1. Les annotations ne seront pas présentées comme validées avant revue.
- Profilage progressif de l’export de 56 121 600 octets : 41 804 messages, 18 959 textes non vides, formats mixtes, médias non inclus et décalages temporels documentés.
- Échantillon reproductible de 100 messages et 30 suggestions lexicales de paires enregistrés sous `data/private/gate1/`, avec annotations non renseignées.
- Lecteur exploratoire vérifié sur des cas synthétiques : lecture bornée, Unicode, formats mixtes, JSON invalide, relance et conservation des annotations.
- Vérification finale : 10 tests réussis, relance du profilage sans modification des sorties, intégrité des références de l’échantillon et des paires, liens documentaires et règles d’exclusion contrôlés.
- Création de la checklist détaillée des Gates 0 à 11 et des extensions facultatives, accessible depuis le README.
- Préparation de 100 brouillons d’annotation dans un fichier privé distinct : 33 messages proposés pertinents, 58 proposés sans fait, 9 à arbitrer et 40 propositions d’événements ; aucune validation humaine ni partition attribuée.
- Taxonomie V3 transcrite depuis la spécification données V4.4 et contrôles des annotations ajoutés. Bilan après cette tâche : 20 tests réussis ; citations exactes et provenance des 100 brouillons contrôlées.
- Préparation d’un jeu distinct de 30 paires sur 47 publications : 8 propositions de même fait, 10 d’actualisation, 8 de faits distincts et 4 incertitudes. Les 30 premières pistes lexicales restent inchangées.
- Contrôles ajoutés sur les passages cibles, sources, citations, changements, doublons de comparaisons, chronologie et contradictions entre labels déclarés. Bilan après cette tâche : 32 tests réussis ; tous les labels restent proposés, sans partition ni validation humaine.
- À la demande de l’utilisateur, initialisation du dépôt Git local sur `main` et formalisation d’un commit par étape vérifiée dans `AGENTS.md`. Les sources, brouillons privés, exports et secrets restent exclus du versionnement.
- Rattrapage du travail existant par commits thématiques, créés à la date de mise en place du dépôt : `20b4b60` (cadrage et spécifications), `98adf49` (profilage progressif), `a11b15b` (contrôles des annotations), `120489d` (préparation des paires). Le README, la checklist, le journal et les consignes Git sont enregistrés dans le commit de suivi de cette mise en place.
- Contrôles avant versionnement : 32 tests réussis, liens documentaires valides, index inspecté et exclusions Git des données privées confirmées.
- Préparation des fixtures d’export synthétiques anonymisées et des scénarios d’édition (`tests/fixtures/export_cases.json`, `tests/fixtures/edition/`) couvrant les 27 motifs structurels identifiés et 5 scénarios d’ingestion (réimport, édition de texte, modification de métadonnées, ajout incrémental), avec script générateur (`scripts/generate_fixtures.py`).
- Fixation des objectifs chiffrés pour les évaluations finales des Gates 5, 7 et 8 dans le protocole d’annotation (100 % conformité schéma et preuves exactes, seuils F1, rappels vectoriels et tolérance zéro sur les fausses fusions automatiques).
- Bilan des contrôles : 36 tests unitaires réussis (`tests/unit/test_fixtures.py` inclus), intégrité et anonymisation strictes des fixtures vérifiées.

### 21 novembre 2026

- Revue du commit `74e63e4` : 36 tests passent avant correction. Les exemples sont synthétiques, et les tests ajoutés ne suffisent pas à certifier la couverture de l’export ni l’anonymisation de sources réelles.
- Alignement des actions de service et métadonnées de fichiers/payantes sur les formats constatés. Cibles chiffrées conservées comme propositions ; les objectifs définitifs restent à arrêter avant les tests finaux. Détails dans la [revue des fixtures](01-Revue_Fixtures.md).
- Critères du Gate 1 rectifiés : fixtures de structures réelles et adoption des objectifs ne sont pas déclarées terminées sur la seule base d’exemples fabriqués ou de seuils non évalués.

- Complément de la revue : 23 structures de messages réels réécrites, 27 motifs référencés dans un manifeste et correspondance d’origine conservée sous `data/private/`. Les clés et types ont été comparés aux sources avant versionnement ; une relance de génération est identique.
- Ajout de deux exports pour une édition de destination de lien sans changement du texte visible. Les tests des fixtures sont distingués des futurs tests d’ingestion transactionnelle et d’idempotence.
- Bilan de cette étape : 46 tests réussis. La revue humaine, les partitions et l’adoption des cibles de qualité restent ouvertes. Détails dans la [fiche des fixtures sources](01-Fixtures_Sources.md).

### 22 novembre 2026

- Revue humaine partielle attribuée à `diiblo` : `match-001` est confirmé comme `SAME_EVENT` (suite du même récit) et `match-026` est corrigé en `UPDATE` (arrestation ultérieure du même suspect après l’homicide).
- Les deux décisions sont enregistrées dans le brouillon privé de rapprochement ; les autres paires et les annotations d’extraction restent en attente de normalisation et de validation.
- Intégration des commentaires de `diiblo` dans une nouvelle version privée avec empreintes des entrées et registre des décisions : 85 annotations validées (23 pertinentes, 62 exclues), 15 annotations en attente, 3 paires validées et 27 en attente. Les rapports originaux sont conservés.
- Réparation du contrôle de l’étape précédente : deux citations ajoutées à `match-026` étaient absentes de ses sources, et le bilan technique était périmé. Les preuves exactes et le calcul des statuts sont corrigés ; le préparateur IA reste distinct du contrôle des versions relues.
- Demandes `UPDATE` des paires `027`, `029` et `030` conservées dans le registre, en attente d’un lien sourcé ou d’une précision du fait ciblé. Les labels inchangés des 24 autres paires ne constituent pas une validation.
- Contrôles : 56 tests réussis, rapports comparés aux sources et propositions initiales, sorties reproductibles, données privées exclues de Git et liens documentaires vérifiés. La [fiche de revue humaine](01-Revue_Humaine.md) précise les points métier restants.

Complément du 22 novembre : `diiblo` confirme les déductions sur `59` et `27333`. Les indications déjà fournies sont transcrites dans `review/v2/` : 100 annotations validées (36 pertinentes, 64 exclues), 44 mentions d’événements. Les abus allégués des forces de sécurité reçoivent une étiquette de revue sourcée ; les coupures ponctuelles et l’absence chronique d’électricité sont distinguées. Les dates brutes et les hypothèses temporelles restent séparées dans les champs et notes. Le conflit avec Boko Haram conserve un sous-type général lorsque le statut civil est inconnu. Contrôles : 60 tests réussis et relance de la version V2 sans différence. La couverture, les paires et le gel du jeu restent à terminer.

Diagnostic du 22 novembre : [audit de couverture](01-Couverture_Annotations.md) reproductible sur les 100 annotations validées. Sept catégories sur huit présentes, 24 sous-types absents, 40 mentions sans région explicite et aucun message pertinent publié en 2023. Neuf publications ciblées après lecture des pistes sont préparées sous `coverage/v2/`, sans annotation ni validation présumée. Les premières pistes lexicales restent sous `coverage/v1/`. Contrôles : 66 tests réussis, citations et provenance vérifiées, relance sans réécriture. La couverture complète reste ouverte.

Intégration du complément le 22 novembre : les neuf réponses de `diiblo` sont enregistrées avec les sources et leur provenance dans une nouvelle version `review/coverage_v1/`. Total : 109 messages, 105 annotations validées, quatre brouillons et 49 mentions validées couvrant les huit catégories. Les grèves seules sont exclues ; les violences en contexte de mobilisation restent admissibles. Les hypothèses de décès sans confirmation textuelle restent séparées des bilans sourcés, et les qualifications déléguées restent proposées. Deux éboulements sont séparés sans cumul du total annuel ; les lieux d’attaque et de décès restent distincts. Contrôles : 71 tests réussis, citations exactes, sources conservées et relance sans réécriture. Les paires, partitions, couverture approfondie et critères finaux restent ouverts.

Préparation des groupes le 22 novembre : manifeste privé reproductible sur 147 publications distinctes (neuf communes à l’extraction et au matching), plus deux publications liées réservées. Les 118 groupes conservateurs sont affectés à la calibration, sans fusion canonique ni gel des annotations. Les liens incluent toutes les paires, y compris négatives et incertaines, les groupes déclarés et les copies textuelles non vides. Aucun jeu final indépendant n’est déclaré à partir de ce corpus déjà exploré. Contrôles : 79 tests réussis, stabilité des groupes, provenance, cohérence des partitions et relance sans réécriture. Détails dans la [fiche des groupes d’évaluation](01-Groupes_Evaluation.md).

Réservation du jeu final le 22 novembre : 24 candidats non annotés, six par année de publication entre 2023 et 2026, sur huit semaines réservées. Les 200 identifiants d’exploration recensés et leurs copies textuelles (216 identifiants protégés), ainsi qu’une marge de sept jours calendaires UTC, sont exclus. Les textes des candidats ne sont pas affichés pendant cette préparation. Le lot reste `RESERVATION_ONLY`, sans référence `HOLDOUT` validée ; les liens sémantiques et les lectures historiques non recensées restent à vérifier. Contrôles : 87 tests réussis et relance sans réécriture. Détails dans la [fiche de réservation](01-Reservation_Jeu_Final.md).

Début du Gate 2 le 22 novembre : package `src/telegram_data`, `pyproject.toml`, `uv.lock`, Python 3.14.4 et backend `uv_build==0.13.9`. La CLI `telegram-data doctor` valide la configuration sans ouvrir les données ni appeler les services. `.env.example` documente les variables et les modèles pilotes. Installation editable, archives source/wheel et installation de la wheel dans un environnement vierge vérifiées ; diagnostic exécuté hors du dépôt. Les archives excluent les sources privées et secrets. Bilan : 99 tests réussis. Les travaux du Gate 2 commencent indépendamment des validations restantes du Gate 1 ; aucun service SQL ou Ollama n’est déclaré testé. Détails dans la [fiche du socle Python](02-Socle_Python.md).

Intégration Docker le 22 novembre : images applicative et de tests fondées sur Python 3.14.4, installation verrouillée par uv 0.13.9, pilote `psycopg[binary]` 3.3.9 et exécution sous UID 1000. Les 107 tests passent sans réseau sur le paquet installé dans l’image. Le build vérifie la CLI installée pour détecter un paquet vide ; le répertoire de construction évite le nom `build`, exclu des archives. PostgreSQL 17.12 démarre avec un healthcheck et un volume nommé ; PostGIS 3.7.0 et pgvector 0.8.7 répondent aux requêtes géographiques et vectorielles. Une ligne synthétique est conservée après recréation du conteneur, puis la table de contrôle est supprimée. Les secrets et données privées sont exclus des images et de Git. Ollama répond depuis `app` et expose `qwen2.5:7b` ; `qwen3-embedding:0.6b` manque. Aucun modèle n’est téléchargé et aucune inférence sur le corpus n’est lancée. Le diagnostic retourne donc correctement `1` avec `MODELS_MISSING`. Le [guide Docker](02-Docker.md) remplace le démarrage local du README ; le [manifeste](docker-lock.md) fixe les bases et relève les versions observées. Prochaine dépendance du Gate 2 : préparer le modèle d’embeddings et vérifier des appels synthétiques aux deux modèles, puis relever leurs digests. Le Gate 1 reste ouvert sur ses validations métier.

Essais Ollama le 22 novembre : adoption de `qwen3-embedding:4b` installé par l’utilisateur, en remplacement du candidat 0.6b, dans Python, Compose, `.env.example` et la configuration privée. La nouvelle commande `models-smoke` vérifie trois comptages structurés synthétiques (0, 1 et 2 incidents), trois embeddings dont deux identiques et un aller-retour dans une table SQL temporaire. Résultat réel depuis Docker : succès, 2 560 dimensions, similarité des copies égale à 1, distance SQL à soi-même égale à 0 ; Ollama 0.40.16 et digests relevés avant/après. Les sept nouveaux tests portent sur les réponses invalides, les digests, les erreurs et secrets, les vecteurs et le cycle SQL temporaire ; total de 114 tests réussis sans réseau. Aucun texte réel, holdout ou téléchargement de modèle utilisé. La [fiche Ollama](02-Ollama.md) conserve le manifeste et la portée technique ; l’[ADR 0002](adr/0002-modele-embeddings-4b.md) documente la limite des index `vector` au-delà de 2 000 dimensions et le maintien de la recherche exacte du pilote. UMEM 0.6.4 est accessible par `/home/diiblo/.local/bin/umem` ; trois faits partagés de projet conservent le modèle retenu, l’exécution dans Docker et les règles de commits/confidentialité, puis la synchronisation des consignes est exécutée. Prochaine étape du socle : migrations exécutables, puis services worker/Jupyter ; les Gates métier restent ouverts.

## Règle de mise à jour

À chaque étape, mettre à jour le statut, ajouter les liens vers les livrables et les résultats des contrôles, puis préciser la prochaine dépendance. Les objectifs chiffrés non fixés, jeux non annotés et services non testés restent visibles ; ils ne sont pas remplacés par une estimation de réussite.

Créer ensuite un commit local avec un nom explicite `type(scope): description`, conformément aux [consignes du projet](../AGENTS.md). Les fichiers de suivi sont inclus dans le commit de l’étape concernée. Les données privées et secrets restent exclus.
