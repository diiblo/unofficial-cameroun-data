# Validation déterministe, résolution temporelle et géographie (Gate 6)

Étape du Gate 6 du 23 novembre 2026. Le module [validation.py](../src/telegram_data/validation.py) et le référentiel géographique versionné [geo_ref_v1.json](../src/telegram_data/taxonomy/geo_ref_v1.json) implémentent l’étape `VALIDATE` du pipeline selon l’ordre obligatoire du CDC technique V4.4 §8.2.

## Commandes dans Docker

```bash
docker compose build app tests
docker compose run --rm tests
docker compose run --rm integration-tests
```

## Ordre obligatoire de contrôle et normalisation

Pour chaque `EventCandidate` issu de l’extraction, `validate_and_normalize_candidate` exécute séquentiellement :

1. **Intégrité du texte nettoyé** : vérification de `clean_text_hash == sha256(clean_text)`. Une dérive d’empreinte oriente immédiatement le candidat vers `quality_status = 'REJECTED'` (`quality_score = 0.0`).
2. **Schéma, taxonomie V3 et preuves exactes** : validation via `validate_and_enrich_event_candidate` (appartenance aux 8 catégories V3, compatibilité sous-type/catégorie, tags contextuels autorisés, localisation exacte de chaque `quote` dans `clean_text` avec offsets Unicode `[start_offset, end_offset)`). Tout échec rejette le candidat (`quality_status = 'REJECTED'`, aucun job `EMBED` créé).
3. **Contrôle des compteurs d’impacts humains** :
   - Les valeurs inconnues demeurent à `None` (`NULL`).
   - Pour chaque compteur non nul (`death_count`, `injured_count`, `missing_count`, `displaced_count`, `arrested_count`, `kidnapped_count`, `rescued_count`), la citation justificative doit comporter un chiffre (`0-9`) ou un numéral français explicite (`un`, `deux`, `trois`, etc.). Si le modèle a produit un entier à partir d’une pluralité non chiffrée (ex. « plusieurs blessés »), le compteur est ramené à `NULL`, le drapeau `UNQUANTIFIED_IMPACT_RESET_TO_NULL` est posé et le candidat passe en `REVIEW_REQUIRED`.
   - Si la citation contient un marqueur d’approximation ou une borne (« environ », « au moins », « près de », « plus de »), la valeur est conservée avec le drapeau `APPROXIMATE_IMPACT_COUNT` et le candidat passe en `REVIEW_REQUIRED`.
4. **Résolution temporelle (`resolve_event_datetime`) et politique de fuseau** :
   - Politique explicite : `africa_douala_utc_plus_1_v1` (`UTC+01:00`), utilisée pour convertir `published_at` en date d’ancrage locale indépendamment des variations saisonnières (+3 600 s / +7 200 s) de la chaîne `date` d’export constatées au Gate 1.
   - Dates explicites complètes (`YYYY-MM-DD`, `DD/MM/YYYY`, `15 août 2024`, `1er mai 2025`) : résolues en `event_date` avec `temporal_precision = 'EXACT'` si une heure explicite (`14h30`, `08:15`) est présente, sinon `'DAY'`. Les mentions vagues (« matin », « soir », « nuit ») ne fabriquent aucune heure `TIME`.
   - Dates relatives (« aujourd’hui », « ce matin », « ce soir », « hier », « avant-hier ») : résolues par rapport à la date d’ancrage `published_at` en `UTC+01:00` (`'EXACT'` ou `'DAY'`). En l’absence de `published_at`, la date relative reste `event_date = None` et `temporal_precision = 'UNKNOWN'`.
   - Expressions partielles (« en 2022 », « janvier 2025 ») ou durées (« il y a 3 jours ») : `temporal_precision = 'APPROX'` ; aucune date du 1er janvier n’est inventée pour une année seule.
   - Plausibilité : toute date résolue postérieure à `published_at + 1 jour` ou antérieure à `1990-01-01` est invalidée (`event_date = None`, `temporal_precision = 'UNKNOWN'`, drapeau `IMPLAUSIBLE_EVENT_DATE`).
5. **Normalisation géographique (`normalize_event_location`, `geo-v1`)** :
   - Le référentiel [geo_ref_v1.json](../taxonomy/geo_ref_v1.json) (embarqué dans le paquet et vérifié par test unitaire) normalise le pays (`Cameroun`), les 10 régions, les départements, les villes et les quartiers avec leurs alias.
   - Si le LLM a dupliqué le nom de la ville dans `country_raw` ou `region_raw` (ex. `region_raw='Douala'`, `city_raw='Douala'`), le normaliseur nettoie la redondance avant résolution hiérarchique.
   - Un point géométrique WGS84 (`latitude`, `longitude`, `srid = 4326`) est attribué **uniquement** lorsque la résolution atteint un quartier (`location_precision = 'NEIGHBORHOOD'`) ou une ville (`location_precision = 'CITY'`) du référentiel sans contradiction hiérarchique.
   - Une région seule (`location_precision = 'REGION'`), un pays seul (`'COUNTRY'`), une localité absente du référentiel (`'UNRESOLVED_LOCALITY'`) ou une contradiction ville/région (`'AMBIGUOUS'`, drapeau `GEO_HIERARCHY_CONTRADICTION`) conservent `latitude = None`, `longitude = None`, `srid = None` : aucun centroïde de région ou de pays n’est inventé.
6. **Score qualité déterministe et orientation (`quality_status`)** :
   - `quality_score` $\in [0, 1]$ : base `0.40` (schéma, taxonomie V3 et preuves valides) + `0.10` (sous-type spécifique hors `OTHER*`) + `0.25` si `temporal_precision` $\in \{\text{EXACT}, \text{DAY}\}$ (`0.10` si `APPROX`) + `0.25` si `location_precision` $\in \{\text{NEIGHBORHOOD}, \text{CITY}\}$ (`0.10` si `REGION` ou `UNRESOLVED_LOCALITY`).
   - `AUTO_VALIDATED` exige une précision temporelle `EXACT` ou `DAY`, une précision géographique `CITY` ou `NEIGHBORHOOD` sans contradiction, une catégorie hors `OTHER_PUBLIC_SAFETY` et l’absence d’impact approximatif ou non chiffré. Tout autre cas valide reçoit `REVIEW_REQUIRED`, ouvre un dossier `OPEN` dans `staging.review_cases` et crée son job `EMBED` pour préparer la recherche de voisins.

## Vérifications dans Docker

- **151 tests unitaires** réussis sans réseau dans `tests` (dont 4 suites dans [test_validation.py](../tests/unit/test_validation.py)).
- **15 tests d’intégration PostgreSQL** réussis sur bases temporaires dans `integration-tests` (dont [test_validation.py](../tests/integration/test_validation.py), vérifiant le routage simultané de trois candidats d’un même message vers `AUTO_VALIDATED`, `REVIEW_REQUIRED` avec dossier `OPEN` et `REJECTED` sans job `EMBED`).
