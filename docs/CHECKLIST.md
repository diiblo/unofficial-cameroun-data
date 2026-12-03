# Checklist de progression de Telegram Data

Mise à jour : 2 décembre 2026. Cette checklist suit les tâches du [plan global](PLAN_PROGRESSION.md). Le [journal de progression](SUIVI_PROGRESSION.md) rassemble les preuves et résultats des contrôles.

Une case cochée indique un livrable réalisé et vérifié. Une annotation proposée par une IA ne coche jamais la validation humaine. Un Gate est terminé lorsque tous ses critères de passage sont satisfaits.

Chaque étape terminée et vérifiée est enregistrée dans un commit local au nom explicite, selon les [consignes Git du projet](../AGENTS.md).

**Gates 0 à 9 validés et attestés (`data/private/gate10/attestation.json`), portail web DataViz Cameroun livré sous Docker ; le Gate 10 (drainage complet des `41 794` jobs `EXTRACT` restants) et la clôture finale du Gate 11 restent ouverts.**

## Vue des Gates

| Gate | État |
| --- | --- |
| 0 — Cadrage documentaire | Terminé |
| 1 — Source et jeux annotés | Validé (attesté le 2 déc.) |
| 2 — Socle technique | Terminé |
| 3 — Ingestion RAW | Terminé |
| 4 — Jobs et reprise | Terminé |
| 5 — Extraction IA | Validé sur `HOLDOUT` (attesté le 2 déc.) |
| 6 — Validation et normalisation | Terminé |
| 7 — Embeddings et recherche | Validé (attesté le 2 déc.) |
| 8 — Matching et revue | Validé (attesté le 2 déc.) |
| 9 — Analytique et exports | Terminé |
| 10 — Historique complet | En cours (`41 804` RAW ingérés, pilote `10/10` OK, `41 794` à drainer) |
| 11 — Fiabilisation | En cours (outillage vérifié, livraison finale après Gate 10) |

## Gate 0 Cadrage documentaire

- [x] Lire les trois spécifications V4.4 et fixer le périmètre V1.
- [x] Enregistrer le plan global, le README et le suivi de progression.
- [x] Définir les rôles, concepts et invariants métier.
- [x] Documenter la politique initiale de rapprochement et de revue.
- [x] Consigner les écarts documentaires et décisions d’architecture.
- [x] Identifier l’environnement WSL2 et les outils accessibles.
- [x] Préparer les exclusions des sources, échantillons privés et secrets.
- [x] Vérifier le contrôle de sortie du [cadrage](00-Cadrage.md).

## Gate 1 Source et jeux annotés

- [x] Obtenir l’autorisation de lecture de l’export pour cette étape.
- [x] Profiler progressivement les 41 804 messages et vérifier les identifiants.
- [x] Documenter textes simples/mixtes, services, médias, éditions et dates.
- [x] Tester le lecteur exploratoire et protéger les annotations contre l’écrasement.
- [x] Préparer un échantillon reproductible de 100 messages.
- [x] Préparer 30 suggestions lexicales de paires, sans labels de référence.
- [x] Écrire le [protocole d’annotation](PROTOCOLE_ANNOTATION.md).
- [x] Préparer les annotations d’extraction proposées, avec preuves, dans un fichier distinct de l’échantillon initial : [100 brouillons](01-Annotations_Initiales.md), dont 9 cas à arbitrer.
- [x] Contrôler leur structure, leur lien aux sources et leurs citations exactes ; 20 tests réussis pour le profilage et les annotations.
- [x] Intégrer la [revue humaine de `diiblo`](01-Revue_Humaine.md) dans une nouvelle version privée : 85 annotations validées, commentaires et décisions en attente conservés.
- [x] Faire revoir les 100 annotations par `diiblo` et conserver les corrections dans une version privée distincte (`review/v2/`).
- [x] Intégrer les confirmations des fiches `59` et `27333`, le classement des abus allégués et les signalements d’électricité ; 60 tests réussis.
- [x] Auditer la [couverture des annotations](01-Couverture_Annotations.md) et préparer neuf sources complémentaires ciblées, encore non annotées ; 66 tests réussis.
- [x] Intégrer les neuf réponses au complément : 109 annotations validées sur 109 (44 pertinentes, 65 exclusions, 53 mentions validées, 0 brouillon) et huit catégories représentées (`review/coverage_v2/`).
- [ ] Compléter la couverture des catégories, régions, périodes et récits multi-faits (et annoter le lot réservé `HOLDOUT`).
- [x] Constituer un premier [jeu distinct de 30 paires](01-Jeu_Rapprochement.md), incluant mêmes faits, actualisations, faits distincts proches et incertitudes, à enrichir après revue.
- [x] Préparer les labels proposés des paires avec passages cibles, raisons et citations ; 32 tests réussis pour les outils du Gate 1.
- [x] Enregistrer deux décisions humaines attribuées à `diiblo` (`match-001` et `match-026`) ; la revue des autres paires reste ouverte.
- [x] Contrôler les validations humaines, corriger les preuves de `match-026` et intégrer `match-028` ; 3 paires validées, 27 restantes et 56 tests réussis.
- [x] Faire valider les paires par un opérateur identifié, corriger et traiter les désaccords (`review/v3/` : 30 paires validées sur 30 par `diiblo` — `8 SAME_EVENT`, `14 UPDATE`, `8 DISTINCT_EVENT` — avec citations exactes vérifiées pour `match-027`, `match-029` et `match-030`).
- [x] Définir les groupes de faits et les partitions calibration/évaluation sans fuite (lot `CALIBRATION` complet dans `evaluation_groups/v3/` avec 109 annotations et 30 paires validées ; lot `HOLDOUT` de 24 publications annoté par `diiblo` et gelé dans `data/private/gate1/holdout_frozen/v1/`, `status="FROZEN"`, `10` pertinentes / `11` événements, `14` non pertinentes).
- [x] Préparer le [manifeste des groupes de partition](01-Groupes_Evaluation.md) : 147 sources, deux réservations liées, 118 groupes en calibration (109 références d’extraction et 30 paires de matching validées dans `evaluation_groups/v3/`) et aucun jeu final présumé ; 79 tests réussis.
- [x] Préparer une [réserve pour le jeu final](01-Reservation_Jeu_Final.md) : 24 candidats non annotés, huit semaines réservées, exclusions de calibration et marges temporelles (`holdout_reservation/v2/`) ; 87 tests réussis.
- [x] Préparer des fixtures synthétiques et sept exports de scénarios d’édition sous `tests/fixtures/` ; leur contrôle ne prouve pas l’idempotence du futur import en base.
- [x] Ajouter des [fixtures issues de 23 structures réelles](01-Fixtures_Sources.md), couvrant 27 motifs après réécriture du contenu et des identifiants ; 46 tests réussis.
- [x] Consigner des cibles chiffrées proposées et révisées après calibration CPU dans le [protocole d’annotation](PROTOCOLE_ANNOTATION.md) (seuils CPU proposés le 1er décembre : `schema_compliance >= 95 %`, `evidence_exact = 100 %`, `null_preservation >= 98 %`, `relevance precision >= 95 % / recall >= 75 % / F1 >= 85 %`, `event_type.accuracy >= 85 %`, latence médiane CPU ≤ 60 s LLM / timeout 240 s).
- [x] Fournir le script de contrôle et de gel aveugle [freeze_holdout.py](../scripts/freeze_holdout.py) : vérification sans exposition de texte de `holdout_reservation/v2/ANNOTATION_INDEPENDANTE.md` (`24/24` textes sources intacts, `24/24` décisions humaines renseignées en texte libre, à structurer en JSON V3 avant `--freeze` ; **201 tests unitaires** réussis dans Docker).
- [x] Arrêter les critères des Gates 5, 7 et 8 après diagnostic de calibration et avant les tests finaux ([PROTOCOLE_ANNOTATION.md](PROTOCOLE_ANNOTATION.md), cibles CPU calibrées attestées par `diiblo` dans `data/private/gate10/attestation.json`).
- [x] Valider le Gate 1 avec les preuves de la [fiche d’exploration](01-Exploration_Source.md), les 109 annotations et 30 paires de calibration validées, et le lot `HOLDOUT` de 24 publications gelé (`data/private/gate1/holdout_frozen/v1/holdout_manifest.json`).

## Gate 2 Socle technique

- [x] Initialiser le versionnement Git local sur `main` et vérifier les exclusions avant le premier ajout de fichiers.
- [x] Créer le [package Python, `pyproject.toml` et `uv.lock`](02-Socle_Python.md).
- [x] Vérifier les versions du socle actuel : Python 3.14.4, uv 0.13.9 et `uv_build==0.13.9`, sans dépendance d’exécution pour ce premier diagnostic.
- [x] Installer une wheel dans un environnement vierge et vérifier la CLI hors du dépôt ; 99 tests réussis.
- [x] Choisir et vérifier les dépendances du socle intégré : psycopg et extra Jupyter verrouillés ; les dépendances des traitements seront vérifiées aux Gates concernés.
- [x] Intégrer `psycopg[binary]` 3.3.9, verrouillé et testé depuis Docker ; les autres dépendances seront vérifiées à leur intégration.
- [x] Construire l’image PostgreSQL 17.12 avec PostGIS 3.7.0 et pgvector 0.8.7 ; requêtes SQL vérifiées.
- [x] Préparer l’image Python commune et les services Compose ; 107 tests réussis dans Docker, sans réseau et avec le paquet installé.
- [x] Documenter la configuration du socle dans `.env.example`, sans secret réel.
- [x] Vérifier le moteur Docker, le healthcheck PostgreSQL et la persistance du volume après recréation du conteneur.
- [x] Vérifier depuis `app` que l’API Ollama répond et que `qwen2.5:7b` est présent ; `qwen3-embedding:0.6b` est absent.
- [x] Retenir `qwen3-embedding:4b` à la demande de l’utilisateur et aligner Python, Compose et la configuration locale ([ADR 0002](adr/0002-modele-embeddings-4b.md)).
- [x] Tester depuis un conteneur les inférences structurées de `qwen2.5:7b` et les embeddings de `qwen3-embedding:4b` sur des exemples synthétiques ; 2 560 dimensions, aller-retour pgvector vérifié.
- [x] Enregistrer les versions et digests Docker vérifiés dans le [manifeste](docker-lock.md).
- [x] Compléter le [manifeste Ollama](02-Ollama.md) avec la version, les digests et les essais réels ; 114 tests unitaires réussis sans réseau dans Docker.
- [x] Documenter le [démarrage et les diagnostics dans Docker](02-Docker.md), sans installation Python sur l’hôte.
- [x] Préparer les [migrations exécutables du socle](02-Migrations.md) : historique SHA-256, verrou et transaction atomique ; six schémas créés, relance vérifiée, 121 tests unitaires et 6 tests SQL réussis dans Docker.
- [x] Préparer les [services worker/Jupyter](02-Services.md) : précontrôle worker sans traitement, Jupyter authentifié et local, noyau et persistance vérifiés ; 127 tests unitaires et 6 tests SQL réussis dans Docker.
- [x] Documenter le démarrage reproductible et vérifier le contrôle de sortie du Gate 2 ; les validations métier du Gate 1 et le worker durable du Gate 4 restent distincts.

## Gate 3 Ingestion RAW

- [x] Créer les migrations des tables RAW en utilisant l’historique d’application du socle (`0002_raw_ingestion.sql` : `raw.ingestion_log`, `raw.ingestion_anomalies`, `raw.source_messages` et déclencheur SQL d’immuabilité).
- [x] Implémenter l’adaptateur Telegram (`HistoricalAdapter`) et la CLI `telegram-data ingest` sur les formats constatés.
- [x] Conserver le payload original immuable, le dernier payload observé, la provenance et les textes reconstruit (`raw_text`) et normalisé NFC (`clean_text`).
- [x] Définir le hash sémantique (`telegram-raw-semantic-v1`, incluant les entités et cibles `href`, excluant `reactions` et métadonnées volatiles) et la numérotation transactionnelle des éditions sous verrou consultatif PostgreSQL.
- [x] Journaliser l’avancement par lot dans `raw.ingestion_log` et les formats non reconnus dans `raw.ingestion_anomalies`.
- [x] Vérifier réimport identique, édition de texte, modification de destination de lien, évolution de réactions et interruption/reprise sans perte silencieuse sur bases PostgreSQL jetables.
- [x] Valider le [Gate 3](03-Ingestion_RAW.md) (134 tests unitaires sans réseau et 9 tests d’intégration PostgreSQL réussis dans Docker).

## Gate 4 Jobs et reprise

- [x] Implémenter les étapes `EXTRACT`, `VALIDATE`, `EMBED`, `MATCH` et `APPLY` dans `JobQueue` et la migration `0003_jobs_pipeline.sql`.
- [x] Ajouter les clés idempotentes (`job_key`, `input_fingerprint`, `run_fingerprint`), artefacts durables (`pipeline.stage_artifacts`, `staging.extraction_runs`, `staging.event_candidates`) et versions par étape.
- [x] Implémenter réservation atomique (`FOR UPDATE SKIP LOCKED`), token de possession (`lease_token`), expiration et tentatives bornées (`max_attempts`, `RETRY_WAIT`, `FAILED`).
- [x] Empêcher l’écriture d’un worker dont la réservation a expiré ou a été reprise (`LeaseExpiredError`).
- [x] Tester reprise après panne et absence de réextraction inutile lors d’un échec aval.
- [x] Séparer erreurs techniques (`audit.pipeline_errors`), qualité métier (`staging.event_candidates.quality_status`) et attente de revue (`staging.review_cases`, job `APPLY` à l’état `BLOCKED`).
- [x] Vérifier les conflits de concurrence, la sérialisation de `APPLY` et valider le [Gate 4](04-Jobs_Reprise.md) (139 tests unitaires et 13 tests SQL réussis dans Docker).

## Gate 5 Extraction IA

- [x] Implémenter le [fournisseur Ollama et les versions d’extraction](05-Extraction_IA.md) (`OllamaExtractionProvider`, version initiale `extract-v1`, version courante `extract-v3`, taxonomie V3 embarquée).
- [x] Formaliser le JSON Schema (`SCHEMA_VERSION=event-candidate-v1`) et sa validation applicative (`validate_extraction_payload`, rejet des citations inventées et des champs sans preuve).
- [x] Ajouter et étendre la réparation déterministe bornée de `extract-v3` : retirer une citation introuvable, mettre à `null` tout compteur d’impact ou champ texte déduit sans preuve (`location.*`, `event_date_raw`, `event_time_raw`, `weapon_raw`), réaligner déterministement un sous-type unique (`INCOMPATIBLE_EVENT_SUBTYPE`), tolérer les marqueurs de censure intra-mot (`MO•RTS`), positionner `"think": False` pour `qwen3*` et revalider intégralement ; essais comparatifs `qwen3:8b` vs `qwen2.5:7b` et **200 tests unitaires / 39 tests SQL** réussis dans Docker.
- [x] Extraire zéro, un ou plusieurs candidats avec preuves et offsets Unicode `[start_offset, end_offset)` par message, intégré à `JobQueue` (`process_next_extract_job`).
- [x] Gérer les messages longs avec conservation des positions (`chunk_clean_text`) et réconciliation locale (`reconcile_chunk_candidates`) ; essai réel `extract-smoke` (`qwen2.5:7b` sur 0, 1 et 2 faits), 147 tests unitaires et 14 tests SQL réussis dans Docker.
- [x] Mesurer latence, erreurs et qualité de Qwen 2.5:7b sur le [jeu de calibration validé](05-Extraction_IA.md) avec `run_extraction_calibration` et [run_extraction_calibration.py](../scripts/run_extraction_calibration.py) : **109 / 109 publications** évaluées sous `data/private/gate5/calibration/v1/`, 86 succès, 23 rejets, `schema_compliance_rate = 0.789`, `relevance.recall = 0.25`, `event_type.macro_f1 = 0.1775`, latence `p50 = 11 554 ms` sur les succès.
- [x] Mesurer `extract-v3` sur les **109 / 109 publications** de calibration dans un nouveau cache privé (`data/private/gate5/calibration/v2_qwen25_7b/`) et comparer aux 23 rejets et 11 réponses sans événement de `extract-v2` : rejets de contrat ramenés de **23 → 1** (`schema_compliance_rate = 0.9725`), oublis silencieux de **11 → 7**, rappel de **0,25 → 0,7727** (`F1 = 0.8718`, `precision = 1.0`), `null_impact_preservation_rate = 0.9862` (≥ 98 %), `evidence_exact_quote_rate = 1.0`.
- [x] Comparer la version corrigée aux critères fixés et évaluer le jeu final `HOLDOUT` après son annotation et son gel au Gate 1 avant de valider le Gate 5 (évaluation finale unique `HOLDOUT` exécutée dans `data/private/gate5/holdout/v1/` : `schema_compliance_rate = 0.9583`, `evidence_exact_quote_rate = 1.0`, `null_impact_preservation_rate = 0.9825`, `relevance`: `precision = 1.0`, `recall = 0.90`, `f1 = 0.9474`, `event_type.accuracy = 1.0`, `event_type.macro_f1 = 0.9222`, `p50 = 19,6 s` ; 201 tests unitaires et 39 tests SQL réussis dans Docker ; Gate 5 attesté par `diiblo` dans `data/private/gate10/attestation.json`).

## Gate 6 Validation et normalisation

- [x] Contrôler la taxonomie V3, les sous-types et les tags autorisés (`validate_and_normalize_candidate`).
- [x] Vérifier citations, positions Unicode `[start_offset, end_offset)` et empreinte `clean_text_hash` du texte nettoyé.
- [x] Résoudre les dates (`resolve_event_datetime`) avec la politique explicite de fuseau `africa_douala_utc_plus_1_v1` et les précisions `EXACT`, `DAY`, `APPROX`, `UNKNOWN`.
- [x] Normaliser les lieux (`normalize_event_location`) avec le référentiel versionné `geo_ref_v1.json`, sans centroïde ni précision inventée.
- [x] Contrôler les impacts, ramener à `NULL` les pluralités sans quantité explicite et signaler les valeurs approximatives.
- [x] Calculer le score de qualité déterministe (`quality_score`) et orienter les candidats vers `AUTO_VALIDATED`, `REVIEW_REQUIRED` (avec ouverture de dossier `staging.review_cases`) ou `REJECTED`.
- [x] Vérifier les scénarios métier et valider le [Gate 6](06-Validation_Normalisation.md) (`process_next_validate_job`, 151 tests unitaires et 15 tests SQL réussis dans Docker).

## Gate 7 Embeddings et recherche

- [x] Construire une signature déterministe et versionnée par candidat (`build_candidate_signature`, `SIGNATURE_VERSION=sig-v1`, neutralisation des compteurs d’impact évolutifs).
- [x] Évaluer le modèle d’embeddings et mesurer sa dimension réelle (`qwen3-embedding:4b`, 2 560 dimensions, `telegram-data embed-smoke`).
- [x] Enregistrer spécifications (`staging.embedding_specs`), signatures et vecteurs (`staging.event_candidate_embeddings`, `core.event_embeddings`) sans écraser les versions (`0004_embeddings_search.sql`).
- [x] Comparer uniquement des vecteurs du même espace (`WHERE ee.embedding_spec_id = %s` et contrôle de dimension).
- [x] Implémenter la recherche exacte (`search_canonical_neighbors`) et le rappel élargi (`EXPANDED_UNKNOWN_DATE_OR_LOCATION`) en cas de date/lieu inconnu (`process_next_embed_job`, [fiche Gate 7](07-Embeddings_Pgvector.md)).
- [x] Mesurer rappel des voisins, échecs et latence (`evaluate_neighbor_recall`, `run_neighbor_recall_calibration` et [run_embedding_calibration.py](../scripts/run_embedding_calibration.py) exécutés sur `data/private/gate7/calibration/v1/recall_metrics.json` avec pool de 58 événements : **`recall@1 = 0.90`**, **`recall@3 = 1.00`**, **`recall@5 = 1.00`**, **`recall@10 = 1.00`** sur les 10 paires positives résolues, `p50 = 2 640 ms`).
- [x] Vérifier le changement de modèle/recette et valider le Gate 7 ([comparaison de recettes exécutée](07-Embeddings_Pgvector.md) entre `sig-v1` et `sig-v2-no-anchors` : `spec_hash` distincts, `cross_space_returned_neighbors = 0`, gain de `+10 pt` sur `recall@1` avec les ancres lexicales ; Gate 7 attesté par `diiblo` dans `data/private/gate10/attestation.json`).

## Gate 8 Matching et revue

- [x] Implémenter les quatre propositions avec revue humaine obligatoire au pilote ([fiche Gate 8](08-Matching_Revue.md)).
- [x] Bloquer les rapprochements automatiques incompatibles sur les champs disponibles ; conserver paramètres, voisins, scores et justifications dans `audit.match_decisions` et l’artefact MATCH.
- [x] Créer mentions, observations, révisions et bilans courants de façon atomique (`0005_matching_review.sql`, `ReviewRepository`).
- [x] Fournir `review list/show/event/decide` avec identité d’opérateur, motif et versions attendues obligatoires pour décider.
- [x] Tester les décisions concurrentes, les corrections des compteurs, les conflits de version, l’annulation transactionnelle et l’historique immuable ; 166 tests unitaires et 35 tests SQL dans Docker.
- [x] Corriger les champs d’identité depuis une mention validée et réaffecter les mentions déjà appliquées, avec aperçu et plan exhaustif (`review correct`, `0006_canonical_corrections.sql`).
- [x] Implémenter et [documenter les fusions/séparations humaines](08-Corrections_Canoniques.md), le choix explicite des bilans et la réconciliation des quasi-doublons sans effacer l’historique initial.
- [x] Vérifier « 2 morts et 7 blessés » puis « 3 morts » : 3 morts et 7 blessés ; conserver les observations contradictoires sans modification implicite du bilan.
- [x] Mesurer les fausses fusions et la charge de revue ([protocole et diagnostic de calibration](08-Evaluation_Matching.md) exécutés sur les 30 paires validées de calibration `calibration/v2/` : **0 fausse fusion automatique**, 12/30 paires résolues de bout en bout sous preuve de focus stricte toutes orientées en revue humaine, cosinus `0.8389`–`0.9505` sur `SAME_EVENT`/`UPDATE` contre `0.6023`–`0.7729` sur `DISTINCT_EVENT`, 18 échecs techniques amont au dénominateur ; Gate 8 attesté en mode revue obligatoire `v1-review-first-001` par `diiblo` dans `data/private/gate10/attestation.json`).
- [x] Fournir et vérifier le service Compose `calibration` en réseau hôte : accès local à Ollama et démarrage du script, sans modifier le service hôte ni lancer l’inférence complète.
- [x] Sécuriser la reprise du diagnostic : cache privé lié au benchmark, au digest du modèle et à la version du prompt ; seuls les succès sont réutilisés, les erreurs sont conservées sous forme de codes et retentables ; preuve de focus toujours obligatoire.
- [x] Borner par défaut la calibration à une nouvelle publication par lancement (`--max-new-extractions`), garder les métriques finales absentes pendant les tranches partielles (`PARTIAL_EXTRACTIONS`), refuser un cache incompatible sans l’écraser et exécuter le diagnostic complet `calibration/v2/` (195 tests unitaires et 39 tests SQL réussis dans Docker).

## Gate 9 Analytique et exports

- [x] Définir les vues de référence sur les révisions courantes acceptées (`0007_analytics_views.sql` : `analytics.events_flat`, alias `analytics.facts_events`, `analytics.facts_impacts`, `analytics.dim_location`, `analytics.event_mentions_flat`, `analytics.review_overview`, `analytics.run_metadata`, `analytics.volume_reconciliation`).
- [x] Produire les exports CSV, XLSX, Parquet et GeoJSON (`AnalyticsRepository.export_all`, `telegram-data export all`).
- [x] Inclure dictionnaire de données (`DATA_DICTIONARY`, 126 champs documentés), provenance et métadonnées de traitement (`Run_Metadata`, `export_manifest.json`).
- [x] Préparer les notebooks ([00_diagnostic.ipynb](../notebooks/00_diagnostic.ipynb)) et documenter la connexion Power BI / Polars / DuckDB ([fiche Gate 9](09-Analytique_BI.md)).
- [x] Exclure les identités personnelles (`operator_id`, `annotator_id`) et les textes bruts par défaut des sorties analytiques (`FORBIDDEN_PII_FIELDS`).
- [x] Réconcilier les chiffres SQL, exports et tableaux de bord (`telegram-data export reconcile`, `reconciliation_delta=0`) ; valider le [Gate 9](09-Analytique_BI.md) (180 tests unitaires et 36 tests SQL réussis dans Docker).

## Gate 10 Historique complet

- [x] Vérifier les validations requises avant le traitement intégral (`check_backfill_prerequisites`, CLI `telegram-data backfill preflight` bloquant l’exécution massive tant que les Gates 1, 5, 7 et 8 ne sont pas attestés).
- [x] Fournir un point d’entrée de traitement qui enchaîne les étapes existantes `EXTRACT`, `VALIDATE`, `EMBED` et `MATCH` après précontrôle, avec reprise des jobs (`run_backfill_pipeline`, CLI `telegram-data backfill run`, filtrage par `processing_run_id`, option `--max-jobs` ; 186 tests unitaires et 39 tests SQL réussis dans Docker sur Fedora/Kiri).
- [x] Vérifier un chemin applicatif ponctuel sous Fedora/Kiri vers PostgreSQL et Ollama local (`compose.ollama-local.yaml`, `run_app_local.py`) : `doctor --check-services` confirme les deux services et les modèles, sans port publié ni changement de configuration hôte.
- [ ] Exécuter le traitement complet avec suivi des erreurs et de la progression (précontrôle `AUTHORIZED` avec `data/private/gate10/attestation.json`, ingestion RAW complète de **41 804 messages** avec `0` anomalie, premier lot pilote borné `--max-jobs 10` réussi : `10/10` `EXTRACT` `SUCCEEDED`, `0` erreur, `41 794` jobs `EXTRACT` restants à drainer par lots CPU, `backfill report` `RECONCILED` et sauvegarde signée `pilot_backup_v1.json` créée).
- [x] Réconcilier les volumes sources, candidats, mentions et événements (`BackfillAuditRepository.reconcile_pipeline_volumes`).
- [x] Inventorier les cas en revue et les quasi-doublons résiduels (`detect_residual_near_duplicates`, `telegram-data backfill near-duplicates`).
- [x] Publier le rapport qualité et vérifier la reconstruction des bilans (`build_quality_report`, `verify_impact_reconstruction`, `telegram-data backfill report`, [fiche Gate 10](10-Backfill_Complet.md)).
- [ ] Valider le Gate 10 après exécution sur l’historique complet.

## Gate 11 Fiabilisation

- [x] Tester installation et démarrage sur un environnement propre (`run_migrations`, `worker-check`, bases vierges issues de `template0` dans `integration-tests`).
- [x] Tester sauvegarde et restauration PostgreSQL (`BackupRepository.create_backup` / `restore_backup`, CLI `telegram-data ops backup` / `ops restore`, vérifiés avec révisions, fusions et recalage des séquences sur base vierge).
- [x] Vérifier portabilité des images, dépendances et manifeste Ollama (`run_security_and_portability_audit`, [manifeste Docker](docker-lock.md), [manifeste Ollama](02-Ollama.md)).
- [x] Contrôler les accès, secrets, journaux et expositions réseau (`telegram-data ops security-check`, UID `1000`, `127.0.0.1` uniquement, masquage des secrets dans les erreurs).
- [x] Documenter conservation, purge, anonymisation et cadre d’utilisation des sources ([fiche Gate 11](11-Fiabilisation_Exploitation.md)).
- [x] Finaliser les procédures de reprise, exploitation et dépannage ([PB_01_Exploitation_Depannage.md](troubleshooting/PB_01_Exploitation_Depannage.md)).
- [ ] Valider la livraison finale de la V1 après clôture des Gates métier 1, 5, 7, 8 et 10.

## Après la V1

- [x] Livrer un portail web DataViz Cameroun conteneurisé sous Docker ([fiche portail web](12-Portail_Web_DataViz.md), service `web` sous profil `web`, Nginx non-root `UID 101`, `read_only`, `127.0.0.1:8080`, snapshot `web_snapshot.json` sans PII avec liens `https://t.me/<username>/<message_id>` optionnels et mode démonstration synthétique).
- [x] Livrer une interface web privée de revue / fact-checking (`admin-web/` + `admin_server.py`, service `admin` sous profil `admin`, `127.0.0.1:8081`, maquette `docs/design/admin_factcheck.figcraft`, édition directe PostgreSQL et republication 1 clic vers le portail public).
- [ ] Évaluer Telegram en direct et Kafka seulement selon les besoins constatés.
- [ ] Évaluer Spark seulement si les mesures justifient le traitement distribué.
- [ ] Évaluer une interface web de revue selon l’usage de la CLI.

Ces extensions sont facultatives et ne conditionnent pas la livraison historique V1.
