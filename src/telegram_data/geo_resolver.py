"""Résolveur géographique SOLID et traçable pour le Cameroun."""

from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


GEO_REF_VERSION = "geo-v1"

NON_LOCATION_TOKENS = frozenset({
    "n'zui manto", "nzui manto", "n'zui", "nzui",
    "ambazoniens", "ambazonien", "ambazonie", "ambazonia",
    "cameroun", "cameroon",
    "la meme ville", "meme ville", "village", "domicile", "ici a droite", "dieu", "ville inconnue",
})

FOREIGN_MARKERS = (
    "espagne", "allemagne", "france", "tunisie", "belgique", "maroc", "dubai", "ajman",
    "paris", "berlin", "bruxelles", "dortmund", "bilbao", "aubervilliers", "stendal",
    "libreville", "brazzaville", "ouesso", "niger", "nigeria",
)


def fold_geo_key(value: str) -> str:
    """Normalise une clé géographique (sans accents, minuscules, tirets unifiés)."""
    normalized = unicodedata.normalize("NFKD", value.strip().lower())
    without_accents = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    cleaned = re.sub(r"[’'`]", "'", without_accents)
    cleaned = re.sub(r"[-–—]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


@dataclass(frozen=True)
class GeoEntity:
    kind: str  # CITY | NEIGHBORHOOD | DEPARTMENT | REGION | COUNTRY
    canonical: str
    country: str | None = None
    region: str | None = None
    department: str | None = None
    city: str | None = None
    latitude: float | None = None
    longitude: float | None = None


@dataclass(frozen=True)
class GeoTraceStep:
    field: str
    raw_value: str
    key: str
    rule: str
    candidates: tuple[str, ...]
    outcome: str


@dataclass(frozen=True)
class GeographicResolution:
    country: str | None
    region: str | None
    department: str | None
    city: str | None
    district: str | None
    neighborhood: str | None
    locality: str | None
    latitude: float | None
    longitude: float | None
    srid: int | None
    location_precision: str
    geo_ref_version: str
    flags: tuple[str, ...]


class GeoIndex:
    """Index immuable du référentiel Cameroun conservant tous les candidats par clé."""

    def __init__(
        self,
        *,
        version: str,
        default_country: str,
        valid_regions: frozenset[str],
        countries: dict[str, GeoEntity],
        regions: dict[str, GeoEntity],
        departments: dict[str, GeoEntity],
        cities: dict[str, GeoEntity],
        neighborhoods: dict[str, GeoEntity],
        all_by_key: dict[str, tuple[GeoEntity, ...]],
    ) -> None:
        self.version = version
        self.default_country = default_country
        self.valid_regions = valid_regions
        self.countries = countries
        self.regions = regions
        self.departments = departments
        self.cities = cities
        self.neighborhoods = neighborhoods
        self._all_by_key = all_by_key
        self._sorted_region_keys = tuple(sorted(regions.keys(), key=len, reverse=True))
        self._sorted_nb_keys = tuple(sorted((k for k in neighborhoods if len(k) >= 4), key=len, reverse=True))
        self._sorted_city_keys = tuple(sorted((k for k in cities if len(k) >= 4), key=len, reverse=True))

    @classmethod
    def from_reference(cls, ref: dict) -> "GeoIndex":
        version = str(ref.get("version", GEO_REF_VERSION))
        default_country = str(ref.get("default_country", "Cameroun"))
        all_map: dict[str, list[GeoEntity]] = {}

        def _register(key: str, entity: GeoEntity) -> None:
            if not key:
                return
            bucket = all_map.setdefault(key, [])
            if entity not in bucket:
                bucket.append(entity)

        countries: dict[str, GeoEntity] = {}
        for alias, canonical in ref.get("country_aliases", {}).items():
            ent = GeoEntity(kind="COUNTRY", canonical=canonical, country=canonical)
            key = fold_geo_key(alias)
            countries[key] = ent
            _register(key, ent)

        regions: dict[str, GeoEntity] = {}
        for canonical_reg, aliases in ref.get("regions", {}).items():
            ent = GeoEntity(kind="REGION", canonical=canonical_reg, country=default_country, region=canonical_reg)
            for label in (canonical_reg, *aliases):
                key = fold_geo_key(label)
                regions[key] = ent
                _register(key, ent)

        departments: dict[str, GeoEntity] = {}
        for canonical_dept, meta in ref.get("departments", {}).items():
            ent = GeoEntity(
                kind="DEPARTMENT",
                canonical=canonical_dept,
                country=str(meta.get("country", default_country)),
                region=str(meta["region"]),
                department=canonical_dept,
            )
            for label in (canonical_dept, *meta.get("aliases", [])):
                key = fold_geo_key(label)
                departments[key] = ent
                _register(key, ent)

        cities: dict[str, GeoEntity] = {}
        for canonical_city, meta in ref.get("cities", {}).items():
            ent = GeoEntity(
                kind="CITY",
                canonical=canonical_city,
                country=str(meta.get("country", default_country)),
                region=str(meta["region"]),
                department=meta.get("department"),
                city=canonical_city,
                latitude=float(meta["latitude"]),
                longitude=float(meta["longitude"]),
            )
            for label in (canonical_city, *meta.get("aliases", [])):
                key = fold_geo_key(label)
                cities[key] = ent
                _register(key, ent)

        neighborhoods: dict[str, GeoEntity] = {}
        for canonical_nb, meta in ref.get("neighborhoods", {}).items():
            parent_city = str(meta["city"])
            city_ent = cities.get(fold_geo_key(parent_city))
            ent = GeoEntity(
                kind="NEIGHBORHOOD",
                canonical=canonical_nb,
                country=city_ent.country if city_ent else default_country,
                region=city_ent.region if city_ent else None,
                department=city_ent.department if city_ent else None,
                city=parent_city,
                latitude=float(meta["latitude"]),
                longitude=float(meta["longitude"]),
            )
            for label in (canonical_nb, *meta.get("aliases", [])):
                key = fold_geo_key(label)
                neighborhoods[key] = ent
                _register(key, ent)

        return cls(
            version=version,
            default_country=default_country,
            valid_regions=frozenset(ref.get("regions", {}).keys()),
            countries=countries,
            regions=regions,
            departments=departments,
            cities=cities,
            neighborhoods=neighborhoods,
            all_by_key={k: tuple(v) for k, v in all_map.items()},
        )

    def lookup_all(self, raw: str) -> tuple[GeoEntity, ...]:
        return self._all_by_key.get(fold_geo_key(raw), ())

    def find_embedded_region(self, folded: str) -> tuple[GeoEntity, str] | None:
        for key in self._sorted_region_keys:
            match = re.search(rf"(?<!\w){re.escape(key)}(?!\w)", folded)
            if match:
                rem = (folded[:match.start()] + " " + folded[match.end():]).strip(" ,;-–—()[]")
                rem = re.sub(r"\b(?:region|de|du|des|dans|d'|l'|la|le|les)\b", " ", rem).strip(" ,;-–—()[]'")
                return self.regions[key], rem
        return None

    def find_embedded_neighborhood(self, folded: str) -> GeoEntity | None:
        for key in self._sorted_nb_keys:
            if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", folded):
                return self.neighborhoods[key]
        return None

    def find_embedded_city(self, folded: str) -> GeoEntity | None:
        for key in self._sorted_city_keys:
            if re.search(rf"(?<!\w){re.escape(key)}(?!\w)", folded):
                return self.cities[key]
        return None


@dataclass
class _ParsedLocation:
    country: str | None = None
    region: str | None = None
    department: str | None = None
    city_entity: GeoEntity | None = None
    neighborhood_entity: GeoEntity | None = None
    neighborhood_text: str | None = None
    district: str | None = None
    locality: str | None = None
    flags: list[str] = None  # type: ignore[assignment]
    trace: list[GeoTraceStep] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.flags is None:
            self.flags = []
        if self.trace is None:
            self.trace = []


class LocationFieldParser:
    """Nettoie et interprète les champs bruts extraits par le LLM sans inventer de ville."""

    def __init__(self, index: GeoIndex) -> None:
        self.index = index

    def parse(self, raw_location: dict[str, str | None]) -> _ParsedLocation:
        state = _ParsedLocation()
        country_raw = raw_location.get("country_raw")
        region_raw = raw_location.get("region_raw")
        city_raw = raw_location.get("city_raw")
        district_raw = raw_location.get("district_raw")
        neighborhood_raw = raw_location.get("neighborhood_raw")
        locality_raw = raw_location.get("locality_raw")

        # 1. Nettoyage des non-lieux et dédoublonnages évidents
        if city_raw and fold_geo_key(city_raw) in NON_LOCATION_TOKENS:
            state.trace.append(GeoTraceStep("city_raw", city_raw, fold_geo_key(city_raw), "non_location_filter", (), "ignored"))
            city_raw = None
        if region_raw and fold_geo_key(region_raw) in NON_LOCATION_TOKENS:
            if fold_geo_key(region_raw) in {"cameroun", "cameroon"} and not country_raw:
                country_raw = self.index.default_country
            region_raw = None
        if region_raw and fold_geo_key(region_raw) in self.index.neighborhoods and not neighborhood_raw:
            neighborhood_raw = region_raw
            region_raw = None

        if country_raw and fold_geo_key(country_raw) in self.index.cities and not city_raw:
            city_raw, country_raw = country_raw, None
        elif country_raw and city_raw and fold_geo_key(country_raw) == fold_geo_key(city_raw):
            country_raw = None

        if region_raw and fold_geo_key(region_raw) in self.index.cities and not city_raw:
            city_raw, region_raw = region_raw, None
        elif region_raw and city_raw and fold_geo_key(region_raw) == fold_geo_key(city_raw):
            region_raw = None

        # 2. Pays & Région
        self._parse_country(country_raw, state)
        region_leftover = self._parse_region(region_raw, state, has_city=bool(city_raw), has_nb=bool(neighborhood_raw))
        if region_leftover and not locality_raw:
            locality_raw = region_leftover

        # 3. Promotion éventuelle de locality_raw / district_raw vers city_raw ou axe routier
        city_raw, district_raw, locality_raw = self._promote_from_aux_fields(
            city_raw, district_raw, locality_raw, state
        )

        # 4. Département éventuel dans district_raw
        if district_raw and fold_geo_key(district_raw) in self.index.departments:
            dept_ent = self.index.departments[fold_geo_key(district_raw)]
            state.department = dept_ent.canonical
            if state.region is None:
                state.region = dept_ent.region
            state.trace.append(GeoTraceStep("district_raw", district_raw, fold_geo_key(district_raw), "exact_department", (dept_ent.canonical,), "resolved_department"))
            district_raw = None

        # 5. Ville (liste blanche stricte + désambiguïsation d'homonymes)
        neighborhood_raw, locality_raw = self._parse_city(city_raw, neighborhood_raw, locality_raw, state)

        # 6. Quartier
        for field_name, cand_nb in (("neighborhood_raw", neighborhood_raw), ("locality_raw", locality_raw)):
            if cand_nb and state.neighborhood_entity is None:
                f_nb = fold_geo_key(cand_nb)
                if f_nb in self.index.neighborhoods:
                    state.neighborhood_entity = self.index.neighborhoods[f_nb]
                    state.trace.append(GeoTraceStep(field_name, cand_nb, f_nb, "exact_neighborhood", (state.neighborhood_entity.canonical,), "resolved_neighborhood"))
                    break
        if state.neighborhood_entity is None and neighborhood_raw:
            state.neighborhood_text = neighborhood_raw.strip()

        state.district = district_raw.strip() if district_raw else None
        if locality_raw and not state.locality:
            state.locality = locality_raw.strip()
        return state

    def _parse_country(self, country_raw: str | None, state: _ParsedLocation) -> None:
        if not country_raw:
            return
        key = fold_geo_key(country_raw)
        ent = self.index.countries.get(key)
        if ent is not None:
            state.country = ent.canonical
            state.trace.append(GeoTraceStep("country_raw", country_raw, key, "exact_country", (ent.canonical,), "resolved_country"))
        else:
            state.country = country_raw.strip()
            state.flags.append("UNREGISTERED_COUNTRY")
            state.trace.append(GeoTraceStep("country_raw", country_raw, key, "unregistered_country", (), "flagged"))

    def _parse_region(
        self,
        region_raw: str | None,
        state: _ParsedLocation,
        *,
        has_city: bool,
        has_nb: bool,
    ) -> str | None:
        if not region_raw:
            return None
        key = fold_geo_key(region_raw)
        if key in self.index.regions:
            state.region = self.index.regions[key].canonical
            state.trace.append(GeoTraceStep("region_raw", region_raw, key, "exact_region", (state.region,), "resolved_region"))
            return None

        leftovers: list[str] = []
        if "," in region_raw:
            for part in (p.strip() for p in region_raw.split(",") if p.strip()):
                fp = fold_geo_key(part)
                if state.region is None and fp in self.index.regions:
                    state.region = self.index.regions[fp].canonical
                elif not has_city and state.city_entity is None and fp in self.index.cities:
                    state.city_entity = self.index.cities[fp]
                elif not has_nb and state.neighborhood_entity is None and fp in self.index.neighborhoods:
                    state.neighborhood_entity = self.index.neighborhoods[fp]
                elif fp not in NON_LOCATION_TOKENS:
                    leftovers.append(part)

        if state.region is None:
            embedded = self.index.find_embedded_region(key)
            if embedded is not None:
                reg_ent, rem = embedded
                state.region = reg_ent.canonical
                if rem and rem not in NON_LOCATION_TOKENS and not leftovers:
                    leftovers.append(rem)

        if state.region is not None:
            state.trace.append(GeoTraceStep("region_raw", region_raw, key, "composite_region", (state.region,), "resolved_region"))
            return ", ".join(leftovers) if leftovers else None

        state.flags.append("UNREGISTERED_REGION")
        state.trace.append(GeoTraceStep("region_raw", region_raw, key, "unregistered_region", (), "moved_to_locality"))
        return ", ".join(leftovers) if leftovers else region_raw.strip()

    def _promote_from_aux_fields(
        self,
        city_raw: str | None,
        district_raw: str | None,
        locality_raw: str | None,
        state: _ParsedLocation,
    ) -> tuple[str | None, str | None, str | None]:
        if city_raw:
            return city_raw, district_raw, locality_raw
        if locality_raw and fold_geo_key(locality_raw) in self.index.cities:
            return locality_raw, district_raw, None
        if district_raw and fold_geo_key(district_raw) in self.index.cities:
            return district_raw, None, locality_raw
        if locality_raw and re.search(r"[-–—]|\s+[àa]\s+", locality_raw, flags=re.IGNORECASE):
            if self._try_road_axis(locality_raw, state):
                return None, district_raw, None
            if re.search(r"\s+[àa]\s+", locality_raw, flags=re.IGNORECASE):
                left, right = re.split(r"\s+[àa]\s+", locality_raw.strip(), maxsplit=1, flags=re.IGNORECASE)
                if fold_geo_key(right) in self.index.cities or fold_geo_key(left) in self.index.cities:
                    return locality_raw, district_raw, None
        return city_raw, district_raw, locality_raw

    def _try_road_axis(self, raw_val: str, state: _ParsedLocation) -> bool:
        stripped = re.sub(r"^(?:axe|route)\s+", "", raw_val.strip(), flags=re.IGNORECASE)
        if not re.search(r"[-–—]", stripped):
            return False
        parts = [p.strip() for p in re.split(r"\s*[-–—]\s*", stripped) if p.strip()]
        matched = [self.index.cities[fold_geo_key(p)] for p in parts if fold_geo_key(p) in self.index.cities]
        if len(parts) == 2 and len(matched) == 2 and matched[0].canonical != matched[1].canonical:
            c1, c2 = matched
            state.locality = f"Axe {c1.canonical}–{c2.canonical}"
            if state.region is None and c1.region == c2.region:
                state.region = c1.region
            if state.country is None:
                state.country = c1.country
            state.flags.append("ROAD_CORRIDOR_AXIS")
            state.trace.append(GeoTraceStep("city_raw", raw_val, fold_geo_key(raw_val), "road_axis", (c1.canonical, c2.canonical), "resolved_road_axis"))
            return True
        return False

    def _reject_city(self, raw_val: str, locality_raw: str | None, state: _ParsedLocation, rule: str) -> str | None:
        cleaned = raw_val.strip()
        if cleaned and not locality_raw and fold_geo_key(cleaned) not in NON_LOCATION_TOKENS:
            locality_raw = cleaned
        state.flags.append("UNREGISTERED_CITY")
        state.trace.append(GeoTraceStep("city_raw", raw_val, fold_geo_key(raw_val), rule, (), "rejected_unregistered_city"))
        return locality_raw

    def _parse_city(
        self,
        city_raw: str | None,
        neighborhood_raw: str | None,
        locality_raw: str | None,
        state: _ParsedLocation,
    ) -> tuple[str | None, str | None]:
        if not city_raw:
            return neighborhood_raw, locality_raw

        folded = fold_geo_key(city_raw)
        has_foreign = any(re.search(rf"(?<!\w){re.escape(fm)}(?!\w)", folded) for fm in FOREIGN_MARKERS)
        if has_foreign and folded not in self.index.cities:
            return neighborhood_raw, self._reject_city(city_raw, locality_raw, state, "foreign_marker")

        # 1. Homonyme exact (ex. "Bali" : commune Nord-Ouest ET quartier Douala)
        city_match = self.index.cities.get(folded)
        nb_match = self.index.neighborhoods.get(folded)
        if city_match and nb_match and not neighborhood_raw:
            return self._disambiguate_homonym(city_raw, folded, city_match, nb_match, locality_raw, state)

        if city_match:
            state.city_entity = city_match
            state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "exact_city", (city_match.canonical,), "resolved_city"))
            return neighborhood_raw, locality_raw

        if nb_match and not neighborhood_raw:
            state.neighborhood_entity = nb_match
            state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "exact_neighborhood_from_city", (nb_match.canonical,), "resolved_neighborhood"))
            return None, locality_raw

        if folded in self.index.departments:
            dept_ent = self.index.departments[folded]
            state.department = dept_ent.canonical
            if state.region is None:
                state.region = dept_ent.region
            state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "exact_department_from_city", (dept_ent.canonical,), "resolved_department"))
            return neighborhood_raw, locality_raw

        # 2. Séparateurs composites : ",", "/", "()"
        if any(sep in city_raw for sep in (",", "/", "(")):
            for part in (p.strip() for p in re.split(r"[,/()]+", city_raw) if p.strip()):
                fp = fold_geo_key(part)
                if state.city_entity is None and fp in self.index.cities:
                    state.city_entity = self.index.cities[fp]
                elif not neighborhood_raw and state.neighborhood_entity is None and fp in self.index.neighborhoods:
                    state.neighborhood_entity = self.index.neighborhoods[fp]
                elif state.department is None and fp in self.index.departments:
                    dept_ent = self.index.departments[fp]
                    state.department = dept_ent.canonical
                    if state.region is None:
                        state.region = dept_ent.region
                elif state.region is None and fp in self.index.regions:
                    state.region = self.index.regions[fp].canonical
            if state.city_entity or state.neighborhood_entity or state.department:
                cands = tuple(x for x in (state.city_entity.canonical if state.city_entity else None, state.neighborhood_entity.canonical if state.neighborhood_entity else None, state.department) if x)
                state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "composite_split", cands, "resolved_composite"))
                return neighborhood_raw, locality_raw
            return neighborhood_raw, self._reject_city(city_raw, locality_raw, state, "composite_unregistered")

        # 3. "<Lieu> à <Ville>"
        if re.search(r"\s+[àa]\s+", city_raw, flags=re.IGNORECASE):
            left, right = re.split(r"\s+[àa]\s+", city_raw.strip(), maxsplit=1, flags=re.IGNORECASE)
            fl, fr = fold_geo_key(left), fold_geo_key(right)
            if fr in self.index.cities:
                state.city_entity = self.index.cities[fr]
                if not neighborhood_raw and fl in self.index.neighborhoods:
                    neighborhood_raw = left
                elif not locality_raw and fl not in NON_LOCATION_TOKENS:
                    locality_raw = left
                state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "preposition_a", (state.city_entity.canonical,), "resolved_city"))
                return neighborhood_raw, locality_raw
            if fl in self.index.cities:
                state.city_entity = self.index.cities[fl]
                if not neighborhood_raw and fr in self.index.neighborhoods:
                    neighborhood_raw = right
                elif not locality_raw and fr not in NON_LOCATION_TOKENS:
                    locality_raw = right
                state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "preposition_a", (state.city_entity.canonical,), "resolved_city"))
                return neighborhood_raw, locality_raw
            return neighborhood_raw, self._reject_city(city_raw, locality_raw, state, "preposition_a_unregistered")

        # 4. Axe routier ("Yaoundé-Bertoua")
        if re.search(r"[-–—]", city_raw):
            if self._try_road_axis(city_raw, state):
                return neighborhood_raw, locality_raw
            return neighborhood_raw, self._reject_city(city_raw, locality_raw, state, "dash_unregistered")

        # 5. Préfixe "<Ville> <Quartier/Localité>" (ex. "Yaoundé Nkozoa")
        tokens = city_raw.strip().split()
        for k in range(len(tokens) - 1, 0, -1):
            prefix = " ".join(tokens[:k])
            fp = fold_geo_key(prefix)
            if fp in self.index.cities:
                state.city_entity = self.index.cities[fp]
                suffix = " ".join(tokens[k:])
                fs = fold_geo_key(suffix)
                if not neighborhood_raw and fs in self.index.neighborhoods:
                    neighborhood_raw = suffix
                elif not locality_raw and fs not in NON_LOCATION_TOKENS:
                    locality_raw = suffix
                state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "prefix_city", (state.city_entity.canonical,), "resolved_city"))
                return neighborhood_raw, locality_raw

        # 6. Repère embarquant un quartier ou une ville connue (ex. "Immeuble BICEC Akwa", "La Falaise de Dschang")
        if not neighborhood_raw:
            emb_nb = self.index.find_embedded_neighborhood(folded)
            if emb_nb is not None:
                state.neighborhood_entity = emb_nb
                if not locality_raw:
                    locality_raw = city_raw.strip()
                state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "embedded_neighborhood", (emb_nb.canonical,), "resolved_neighborhood"))
                return None, locality_raw

        emb_city = self.index.find_embedded_city(folded)
        if emb_city is not None:
            state.city_entity = emb_city
            if not locality_raw:
                locality_raw = city_raw.strip()
            state.trace.append(GeoTraceStep("city_raw", city_raw, folded, "embedded_city", (emb_city.canonical,), "resolved_city"))
            return neighborhood_raw, locality_raw

        return neighborhood_raw, self._reject_city(city_raw, locality_raw, state, "unregistered_city")

    def _disambiguate_homonym(
        self,
        raw_val: str,
        folded: str,
        city_ent: GeoEntity,
        nb_ent: GeoEntity,
        locality_raw: str | None,
        state: _ParsedLocation,
    ) -> tuple[str | None, str | None]:
        cands = (f"CITY:{city_ent.canonical}({city_ent.region})", f"NEIGHBORHOOD:{nb_ent.canonical}({nb_ent.city})")
        if state.region is not None:
            if state.region == nb_ent.region and state.region != city_ent.region:
                state.neighborhood_entity = nb_ent
                state.trace.append(GeoTraceStep("city_raw", raw_val, folded, "homonym_by_region", cands, "resolved_neighborhood"))
                return None, locality_raw
            if state.region == city_ent.region and state.region != nb_ent.region:
                state.city_entity = city_ent
                state.trace.append(GeoTraceStep("city_raw", raw_val, folded, "homonym_by_region", cands, "resolved_city"))
                return None, locality_raw

        state.flags.append("GEO_HOMONYM_AMBIGUOUS")
        if not locality_raw:
            locality_raw = raw_val.strip()
        state.trace.append(GeoTraceStep("city_raw", raw_val, folded, "homonym_unresolved", cands, "flagged_ambiguous"))
        return None, locality_raw


class LocationHierarchyResolver:
    """Vérifie la cohérence hiérarchique (quartier -> ville -> département -> région -> pays) et attribue le point."""

    def __init__(self, index: GeoIndex) -> None:
        self.index = index

    def resolve(self, parsed: _ParsedLocation) -> GeographicResolution:
        flags = list(parsed.flags)
        country = parsed.country
        region = parsed.region
        department = parsed.department
        city_ent = parsed.city_entity
        nb_ent = parsed.neighborhood_entity
        city = city_ent.canonical if city_ent else None
        neighborhood = nb_ent.canonical if nb_ent else parsed.neighborhood_text

        # Cohérence quartier -> ville
        if nb_ent is not None:
            expected_city = nb_ent.city
            if city is not None and city != expected_city:
                flags.append("GEO_HIERARCHY_CONTRADICTION")
                parsed.trace.append(GeoTraceStep("neighborhood", nb_ent.canonical, fold_geo_key(nb_ent.canonical), "hierarchy_check", (city, expected_city or ""), "contradiction"))
            elif expected_city:
                city = expected_city
                city_ent = self.index.cities.get(fold_geo_key(expected_city))

        # Cohérence ville -> département / région / pays
        if city_ent is not None:
            if department is not None and city_ent.department and fold_geo_key(department) != fold_geo_key(city_ent.department):
                flags.append("GEO_HIERARCHY_CONTRADICTION")
                parsed.trace.append(GeoTraceStep("department", department, fold_geo_key(department), "hierarchy_check", (department, city_ent.department), "contradiction"))
            elif city_ent.department:
                department = city_ent.department

            if region is not None and city_ent.region and region != city_ent.region:
                flags.append("GEO_HIERARCHY_CONTRADICTION")
                parsed.trace.append(GeoTraceStep("region", region, fold_geo_key(region), "hierarchy_check", (region, city_ent.region), "contradiction"))
            elif city_ent.region:
                region = city_ent.region

            if country is not None and city_ent.country and country != city_ent.country:
                flags.append("GEO_HIERARCHY_CONTRADICTION")
            elif city_ent.country:
                country = city_ent.country

        if region in self.index.valid_regions and country is None:
            country = self.index.default_country

        # Précision et coordonnées (aucun point si contradiction ou homonyme non levé)
        latitude: float | None = None
        longitude: float | None = None
        srid: int | None = None
        if "GEO_HIERARCHY_CONTRADICTION" in flags or "GEO_HOMONYM_AMBIGUOUS" in flags:
            precision = "AMBIGUOUS"
        elif nb_ent is not None:
            latitude, longitude, srid = nb_ent.latitude, nb_ent.longitude, 4326
            precision = "NEIGHBORHOOD"
        elif city_ent is not None:
            latitude, longitude, srid = city_ent.latitude, city_ent.longitude, 4326
            precision = "CITY"
        elif "ROAD_CORRIDOR_AXIS" in flags and region is not None and "UNREGISTERED_REGION" not in flags:
            precision = "REGION"
        elif any((city, neighborhood, parsed.locality, parsed.district)):
            precision = "UNRESOLVED_LOCALITY"
        elif region is not None and "UNREGISTERED_REGION" not in flags:
            precision = "REGION"
        elif country is not None and "UNREGISTERED_COUNTRY" not in flags:
            precision = "COUNTRY"
        elif any((region, country)):
            precision = "UNRESOLVED_LOCALITY"
        else:
            precision = "UNKNOWN"
            flags.append("MISSING_LOCATION")

        return GeographicResolution(
            country=country,
            region=region,
            department=department,
            city=city,
            district=parsed.district,
            neighborhood=neighborhood,
            locality=parsed.locality,
            latitude=latitude,
            longitude=longitude,
            srid=srid,
            location_precision=precision,
            geo_ref_version=self.index.version,
            flags=tuple(flags),
        )


class GeoResolver:
    """Façade orchestrant GeoIndex, LocationFieldParser et LocationHierarchyResolver."""

    def __init__(self, index: GeoIndex) -> None:
        self.index = index
        self._parser = LocationFieldParser(index)
        self._hierarchy = LocationHierarchyResolver(index)

    @classmethod
    def from_reference(cls, ref: dict) -> "GeoResolver":
        return cls(GeoIndex.from_reference(ref))

    def resolve_with_trace(
        self, raw_location: dict[str, str | None]
    ) -> tuple[GeographicResolution, tuple[GeoTraceStep, ...]]:
        parsed = self._parser.parse(raw_location)
        resolved = self._hierarchy.resolve(parsed)
        return resolved, tuple(parsed.trace)

    def resolve(self, raw_location: dict[str, str | None]) -> GeographicResolution:
        resolved, _ = self.resolve_with_trace(raw_location)
        return resolved
