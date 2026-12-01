# Extraction IA structurée, preuves et découpage (Gate 5)

Étape du Gate 5 commencée le 22 novembre 2026. Le module [extraction.py](../src/telegram_data/extraction.py) implémente le fournisseur d’extraction Ollama (`qwen2.5:7b`), la version initiale `extract-v1` et la version courante `extract-v3` (réparation déterministe après génération), le schéma JSON strict `event-candidate-v1`, la vérification déterministe des citations avec offsets Unicode `[start_offset, end_offset)`, le découpage non destructif des messages longs avec réconciliation locale des candidats, l’intégration avec `JobQueue` (`process_next_extract_job`) et l’évaluateur de prédictions (`evaluate_extraction_predictions`).

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
docker compose run --rm app extract-smoke --json --timeout 180

# Diagnostic d’extraction de calibration par tranche (Gate 5) :
docker compose run --rm --no-deps --entrypoint python \
  calibration /app/scripts/run_extraction_calibration.py \
  --sample /app/data/private/gate1/review/coverage_v2/extraction_sample.json \
  --review /app/data/private/gate1/review/coverage_v2/extraction_review.json \
  --output-dir /app/data/private/gate5/calibration/v2 \
  --timeout 180 --max-new-extractions 2
```

La commande `telegram-data extract-smoke` soumet trois cas synthétiques (0, 1 et 2 événements distincts) à `qwen2.5:7b` avec le schéma complet `event-candidate-v1` et valide toutes les preuves et positions sur le texte nettoyé.

## Contrat JSON (`event-candidate-v1`) et taxonomie V3 embarquée

La ressource [src/telegram_data/taxonomy/v3.json](../src/telegram_data/taxonomy/v3.json) embarque la taxonomie V3 dans le paquet installé ; un test unitaire vérifie son identité exacte avec [taxonomy/v3.json](../taxonomy/v3.json).

`build_extraction_json_schema()` génère le JSON Schema transmis au paramètre `format` d’Ollama `/api/generate` (`additionalProperties: false` à chaque niveau) :

- Racine : `message_id` (`string`), `is_relevant` (`boolean`), `events` (`array` d’objets `EventCandidate`).
- `EventCandidate` : `event_type`, `event_subtype`, `event_date_raw`, `event_time_raw`, `location` (6 champs bruts `country_raw`, `region_raw`, `city_raw`, `district_raw`, `neighborhood_raw`, `locality_raw`), `impact` (7 compteurs entiers $\ge 0$ ou `null`), `context_tags`, `weapon_raw`, `factual_summary`, `evidence` (liste de `{"field", "quote"}`).

Après décodage JSON, `validate_extraction_payload` applique les contrôles déterministes avant toute écriture dans `staging.event_candidates` :

1. Cohérence `bool(events) == is_relevant` (`is_relevant=false` si et seulement si `events=[]`).
2. Appartenance de `event_type` aux 8 catégories V3, compatibilité de `event_subtype` avec `event_type` et validité de `context_tags`.
3. Rejet des booléens ou nombres négatifs dans `impact.*` ; conservation de `null` pour toute valeur non renseignée.
4. Preuve exacte pour au moins un des champs `event_type` ou `event_subtype`, localisation directe possible des chaînes brutes non `null` (`event_date_raw`, `event_time_raw`, `weapon_raw`, `location.*`) et preuve obligatoire pour chaque compteur `impact.*` non `null`. Les tags sont contrôlés par la taxonomie, sans obligation de citation dans le validateur.
5. Localisation exacte de chaque `quote` dans `clean_text` (`locate_quote_offsets`) et enrichissement de la preuve avec `"start_offset"` et `"end_offset"` vérifiant `clean_text[start_offset:end_offset] == quote`.

Depuis `extract-v3`, si une sortie échoue pour citation absente ou champ sans preuve, `repair_unproven_model_fields` retire uniquement les citations introuvables et remet à `null` les compteurs d’impact qui ne possèdent plus de citation. Le résultat repasse ensuite **tous** les contrôles ci-dessus ; un type d’événement sans preuve reste rejeté. La sortie brute du modèle et la liste des corrections figurent dans `raw_output` pour l’audit. Le prompt métier et le schéma restent identiques à `extract-v2`, mais la version d’extraction et celle du run passent à `extract-v3` pour isoler les nouveaux résultats. Le cache `extract-v2` ne doit pas être réutilisé comme cache `extract-v3`.

## Messages sans texte, messages longs et réconciliation locale

- **Court-circuit sans appel LLM** : les messages de service (`message_type == 'service'`) et les messages dont `clean_text` est vide produisent immédiatement `is_relevant=False`, `events=[]`, `chunk_count=0`, `latency_ms=0`.
- **Découpage non destructif (`chunk_clean_text`)** : le fournisseur Ollama utilise `max_chunk_chars=6 000` et `overlap_chars=300` ; la fonction appelée seule conserve ses valeurs par défaut de 2 400 et 240 caractères. Le texte nettoyé est découpé aux frontières de paragraphes, de phrases ou de mots. Chaque `TextChunk` conserve `source_message_id`, `chunk_index`, `start_offset`, `end_offset`, `clean_text_hash` et `chunk_hash`, avec `clean_text[start_offset:end_offset] == chunk.text`.
- **Rattachement des offsets et réconciliation (`reconcile_chunk_candidates`)** : les citations extraites d’un chunk sont localisées en priorité dans la fenêtre `[chunk.start_offset, chunk.end_offset)` du message complet, puis les candidats redondants extraits dans la zone de chevauchement de deux chunks consécutifs (même type, sous-type compatible, absence de contradiction spatio-temporelle ou d’impact et recouvrement d’offsets de preuves ou d’ancrage local) sont fusionnés localement avant création des lignes `staging.event_candidates`.

## Intégration avec la file durable et évaluation

- `process_next_extract_job` réserve un job `EXTRACT` via `JobQueue.claim_next_job`, charge `raw.source_messages` en dehors de toute transaction ouverte, exécute `OllamaExtractionProvider.extract_message`, puis appelle `complete_extract_job` (qui crée `staging.extraction_runs`, les candidats `staging.event_candidates` et leurs jobs `VALIDATE`) ou `fail_job` (`RETRY_WAIT` / `FAILED` avec enregistrement dans `audit.pipeline_errors`).
- `evaluate_extraction_predictions` compare un lot de prédictions aux seules annotations `VALIDATED` (`HUMAN_REVIEWED`), ignore explicitement les brouillons (`DRAFT`) et calcule la conformité au schéma, l’exactitude des citations, la préservation des impacts `NULL`, les scores de pertinence (précision, rappel, F1), l’exactitude et le F1 macro sur `event_type` et `event_subtype`, l’exactitude des 7 compteurs d’impact et les percentiles de latence (`p50`, `p95`, `max`).

## Vérifications, sonde de calibration par tranche et état du Gate 5

- **200 tests unitaires** réussis sans réseau dans le conteneur `tests` (dont 14 contrôles dans [test_extraction.py](../tests/unit/test_extraction.py)).
- **39 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests` (dont [test_extraction.py](../tests/integration/test_extraction.py)).
- **Contrôle réel `extract-smoke` avec `qwen2.5:7b` depuis Docker** : `status=OK` sur les trois cas synthétiques du contrat complet `event-candidate-v1` (`zero_event` : 0 candidat, 6 074 ms ; `single_event` : 1 candidat `ACCIDENT`, 69 302 ms ; `two_events` : 2 candidats `ACCIDENT` et `SECURITY_OPERATION`, 117 760 ms), avec citations et offsets Unicode vérifiés sur `clean_text`.
- **Sonde de calibration par tranche (`run_extraction_calibration` dans [matching_probe.py](../src/telegram_data/matching_probe.py) et [run_extraction_calibration.py](../scripts/run_extraction_calibration.py))** sur les 109 annotations validées de `data/private/gate1/review/coverage_v2/` (`data/private/gate5/calibration/v1/extraction_cache.json`) :
  - Vérifie l’intégrité SHA-256 de `extraction_sample.json` par rapport à `extraction_review.json`, court-circuite en 0 ms les **33 messages vides/service** sans consommer le quota `--max-new-extractions`, réutilise sans ré-inférence les **9 publications communes** déjà extraites au Gate 8 avec le même `extraction_digest` et `extract-v2`, et persiste un cache atomique refusant toute incompatibilité sans écrasement.
  - Sur la tranche évaluée de **50 / 109 publications** (`44` extractions réussies dont `33` messages vides en 0 ms et `11` messages textuels validés, `6` échecs `UNSUPPORTED_CRITICAL_FIELDS`, `59` publications textuelles restantes à extraire par tranches) :
    - `evidence_exact_quote_rate` : **`1.0` (`100 %`)**
    - `schema_compliance_rate` : **`0.88` (`44 / 50`)**
    - `relevance` : `tp = 6`, `fp = 0`, `tn = 35`, `fn = 9`, **`precision = 1.0` (`100 %`)**, `recall = 0.40`, `f1 = 0.5714`
    - `event_type.accuracy` : **`1.0` (`100 %` sur les 6 événements appariés)**, `event_subtype.accuracy` : **`0.8333` (`83,33 %`)**
    - `impact_exact_match_rate` : **`0.9048` (`90,48 %`)**, `null_impact_preservation_rate` : **`0.8974` (`89,74 %`)**
- **Tranche du 30 novembre (88 / 109 publications)** : 72 succès, 16 rejets techniques (`12 FABRICATED_EVIDENCE_QUOTE`, `4 UNSUPPORTED_CRITICAL_FIELDS`) et 21 publications restantes. Métriques intermédiaires recalculées sans nouvel appel au modèle avec `--max-new-extractions 0` : conformité du schéma `0.8182`, citations exactes `1.0`, précision de pertinence `1.0`, rappel `0.2647`, F1 `0.4186`, F1 macro des catégories `0.2847`, conservation des impacts inconnus `0.931`. La latence des succès est `p50=7 285 ms`, `p95=107 792 ms` ; 33 messages vides à 0 ms entrent dans cette distribution. Un lot a été arrêté après six publications lorsque la mémoire disponible est descendue vers 2,5 Gio ; le cache est conservé et aucun conteneur de calibration ne reste actif.
- **Calibration complète le 1er décembre (109 / 109 publications)** : `predictions.json` et `metrics.json` sont produits localement dans `data/private/gate5/calibration/v1/` avec le prompt `extract-v2`. Le cache contient 86 succès et 23 rejets (`15 FABRICATED_EVIDENCE_QUOTE`, `6 UNSUPPORTED_CRITICAL_FIELDS`, `2 INCOMPATIBLE_EVENT_SUBTYPE`). La conformité du schéma est `0.789`, les citations des sorties acceptées sont exactes (`1.0`), la pertinence donne `tp=11`, `fp=0`, `tn=65`, `fn=33`, `precision=1.0`, `recall=0.25`, `f1=0.4`. Le F1 macro des catégories est `0.1775`, l’exactitude des sous-types `0.6364`, la conservation des impacts inconnus `0.9429`. Parmi les 33 faux négatifs, 22 sont des sorties rejetées par les contrôles et 11 des réponses sans événement. La latence des 86 succès est `p50=11 554 ms`, `p95=102 321 ms` ; parmi les 53 succès ayant appelé le modèle, `p50=19 031 ms`, `p95=115 848 ms` (33 messages vides/service à 0 ms exclus).
- **Critères proposés non atteints** : conformité du schéma à 100 %, F1 macro des catégories, exactitude des sous-types, conservation des impacts inconnus et latence ; le rappel est également faible. Les 23 sorties rejetées restent comptées comme échecs ; les citations inventées et champs non étayés ne sont pas acceptés. La prochaine étape est d’examiner sur la seule calibration les citations, sous-types et cas sans événement, puis de versionner et mesurer une correction. Le lot final `HOLDOUT` doit être annoté et gelé au Gate 1 avant toute évaluation finale ; cette calibration ne valide pas le Gate 5.
- **Sonde ciblée `extract-v3` du 1er décembre** : deux publications auparavant rejetées sous `extract-v2`, l’une pour champ sans preuve et l’autre pour citation absente, produisent chacune un candidat après remise à `null` du seul compteur d’impact non étayé. Les sorties brutes et les actions de réparation restent auditables. Ce contrôle ne mesure ni les 23 anciens rejets dans leur ensemble, ni les 11 réponses sans événement. **198 tests unitaires et 39 tests d’intégration** passent dans Docker ; la calibration complète `extract-v3` reste à effectuer dans un nouveau répertoire privé avant toute conclusion sur la qualité.
- **Extension déterministe `extract-v3+` et comparaison `qwen3:8b` vs `qwen2.5:7b` (1er décembre)** :
  - `repair_unproven_model_fields` remet désormais aussi à `null` les champs texte déduits sans preuve (`location.*`, `event_date_raw`, `event_time_raw`, `weapon_raw`, sauf si la valeur exacte figure dans `clean_text`), réaligne déterministement un sous-type unique (`INCOMPATIBLE_EVENT_SUBTYPE`, ex. `LANDSLIDE` → `DISASTER`), `locate_quote_offsets` tolère les marqueurs de censure intra-mot (`MO•RTS` → `morts`) tout en renvoyant les offsets exacts, le prompt `extract-v3` explicite les familles de faux négatifs observées sur la calibration, et `_call_ollama_generate` positionne `"think": False` pour les modèles `qwen3*`.
  - Essai comparatif CPU (un seul modèle chargé à la fois en RAM sur 15 Gio) :
    - **`qwen3:8b` (`think: false`, 5,9 Go en RAM)** (`data/private/gate5/calibration/v2_qwen3_8b/`) : `32224` (non pertinent) en `22,5 s`, mais `6735` et `38954` expirent (`OLLAMA_TIMEOUT > 180 s`).
    - **`mistral-nemo:latest` (7,9 Go en RAM)** (`data/private/gate5/calibration/v2_mistral_nemo/`) : `32224` en `28,9 s`, `38954` rejeté (`FABRICATED_EVIDENCE_QUOTE` même après réparation déterministe) et `6735` expire (`OLLAMA_TIMEOUT > 180 s`).
    - **`qwen2.5:7b` (4,7 Go en RAM)** (`data/private/gate5/calibration/v2_qwen25_7b/`, **calibration complète 109 / 109 publications** : `predictions.json` et `metrics.json` produits) : **106 succès et 3 échecs** (`1 FABRICATED_EVIDENCE_QUOTE` sur `3148`, `2 OLLAMA_TIMEOUT > 180 s` issus de la première tranche sur `6735`/`6847`, `0 UNSUPPORTED_CRITICAL_FIELDS`, `0 INCOMPATIBLE_EVENT_SUBTYPE`). Comparaison directe `extract-v2` → `extract-v3+` sur les 109 publications validées :

| Mesure (109 publications validées, `qwen2.5:7b`) | `extract-v2` (`calibration/v1/`) | **`extract-v3+` (`v2_qwen25_7b/`)** |
| --- | --- | --- |
| Rejets de contrat (`FABRICATED` / `UNSUPPORTED` / `INCOMPATIBLE`) | `23` (`15` / `6` / `2`) | **`1`** (`1` / `0` / `0`) + `2 OLLAMA_TIMEOUT` |
| `schema_compliance_rate` | `0.7890` (`86/109`) | **`0.9725` (`106/109`)** |
| `evidence_exact_quote_rate` | `1.00` | **`1.00`** |
| `null_impact_preservation_rate` | `0.9429` | **`0.9862`** (cible ≥ 98 % atteinte) |
| `relevance` (`tp` / `fp` / `tn` / `fn`) | `11` / `0` / `65` / `33` | **`34` / `0` / `65` / `10`** (`7` oublis silencieux) |
| `relevance.precision` / `recall` / `f1` | `1.00` / `0.2500` / `0.4000` | **`1.00` / `0.7727` / `0.8718`** |
| `event_type.accuracy` / `macro_f1` | `0.8182` / `0.1775` | **`0.8824` (`30/34`) / `0.4919`** |
| `event_subtype.accuracy` / `impact_exact_match_rate` | `0.6364` / `0.9481` | `0.5294` / **`0.9538`** |
| Latence (`106` succès / `73` appels LLM hors vides) | `p50=11 554 ms` / `19 031 ms` | `p50=16 775 ms` / `57 641 ms` (`p95=154 824 ms`) |

  - **Évaluation finale unique sur le jeu `HOLDOUT` gelé (2 décembre 2026, `data/private/gate5/holdout/v1/`)** : exécutée une seule fois sur les **24 publications gelées** (`data/private/gate1/holdout_frozen/v1/`, `10` pertinentes / `11` événements, `14` non pertinentes, annotées par `diiblo`) avec `qwen2.5:7b` et `extract-v3+` figé (`--timeout 240`, **0 timeout**, `23/24` succès, `1 FABRICATED_EVIDENCE_QUOTE` sur un cas non pertinent bloquant tout faux positif) :

| Mesure (`HOLDOUT` gelé, 24 publications, `qwen2.5:7b` + `extract-v3+`) | Valeur observée | Cible CPU proposée ([PROTOCOLE_ANNOTATION.md](PROTOCOLE_ANNOTATION.md)) |
| --- | --- | --- |
| `schema_compliance_rate` | **`0.9583`** (`23/24`) | ≥ `95 %` (atteint) |
| `evidence_exact_quote_rate` | **`1.00`** (`100 %`) | `100 %` (atteint) |
| `null_impact_preservation_rate` | **`0.9825`** | ≥ `98 %` (atteint) |
| `impact_exact_match_rate` | **`0.9841`** | — |
| `relevance` (`tp` / `fp` / `tn` / `fn`) | **`9` / `0` / `14` / `1`** | `0` faux positif |
| `relevance.precision` / `recall` / `f1` | **`1.00` / `0.9000` / `0.9474`** | ≥ `95 %` / ≥ `75 %` / ≥ `85 %` (atteint) |
| `event_type.accuracy` / `macro_f1` | **`1.00` (`9/9`) / `0.9222`** | ≥ `85 %` (atteint, y compris cible V1 initiale) |
| `event_subtype.accuracy` | `0.5556` (`5/9`) | — |
| Latence CPU (`23` appels LLM) | **`p50 = 19 582 ms`** (`p95 = 112 076 ms`, `max = 166 346 ms`) | ≤ `60 s` (atteint) |

  - **201 tests unitaires et 39 tests d’intégration PostgreSQL** réussis dans Docker. La validation métier formelle des Gates 1, 5, 7 et 8 (signature du manifeste `gate-attestation-v1`) relève de l’opérateur `diiblo`.
