"""Validation déterministe, résolution temporelle, normalisation géographique et score qualité (Gate 6)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
from importlib.resources import files
import json
import re
import unicodedata

from telegram_data.extraction import (
    ExtractionError,
    IMPACT_FIELDS,
    LOCATION_FIELDS,
    load_taxonomy,
    validate_and_enrich_event_candidate,
)
from telegram_data.ingestion import normalize_text
from telegram_data.jobs import JobQueue, ProcessingRunSpec
from telegram_data.settings import Settings


GEO_REF_VERSION = "geo-v1"
TEMPORAL_POLICY_ID = "africa_douala_utc_plus_1_v1"
SOURCE_ANCHOR_TZ = timezone(timedelta(hours=1))

TEMPORAL_PRECISIONS = ("EXACT", "DAY", "APPROX", "UNKNOWN")
LOCATION_PRECISIONS = (
    "NEIGHBORHOOD",
    "CITY",
    "REGION",
    "COUNTRY",
    "UNRESOLVED_LOCALITY",
    "AMBIGUOUS",
    "UNKNOWN",
)

FRENCH_MONTHS = {
    "janvier": 1,
    "fevrier": 2,
    "février": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "aout": 8,
    "août": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "decembre": 12,
    "décembre": 12,
}

FRENCH_NUMBER_WORDS = frozenset({
    "un", "une", "deux", "trois", "quatre", "cinq", "six", "sept", "huit", "neuf", "dix",
    "onze", "douze", "treize", "quatorze", "quinze", "seize", "vingt", "trente",
    "quarante", "cinquante", "soixante", "cent", "cents", "mille",
})

APPROXIMATE_MARKERS = (
    "environ",
    "au moins",
    "près de",
    "pres de",
    "plus de",
    "une dizaine",
    "des dizaines",
    "une vingtaine",
    "une centaine",
)


@dataclass(frozen=True)
class TemporalResolution:
    event_date: str | None
    event_time: str | None
    temporal_precision: str
    anchor_timezone_policy: str
    flags: tuple[str, ...]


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


@dataclass(frozen=True)
class CandidateValidationResult:
    quality_status: str
    quality_score: float
    normalized_json: dict
    review_reason_code: str | None
    review_reason_detail: str | None
    flags: tuple[str, ...]


def load_geo_reference() -> dict:
    raw_bytes = files("telegram_data").joinpath("taxonomy/geo_ref_v1.json").read_bytes()
    return json.loads(raw_bytes.decode("utf-8"))


def _fold_key(value: str) -> str:
    norm = unicodedata.normalize("NFKD", value.strip().lower())
    without_accents = "".join(ch for ch in norm if not unicodedata.combining(ch))
    cleaned = re.sub(r"[\u2019'`]", "'", without_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


def resolve_event_time(event_time_raw: str | None, event_date_raw: str | None = None) -> tuple[str | None, bool, list[str]]:
    flags: list[str] = []
    for candidate_raw in (event_time_raw, event_date_raw):
        if not candidate_raw:
            continue
        text = candidate_raw.strip().lower()
        match = re.search(r"\b([01]?[0-9]|2[0-3])\s*(?:h|:)\s*([0-5][0-9])?\b", text)
        if match:
            hour = int(match.group(1))
            minute = int(match.group(2)) if match.group(2) is not None else 0
            return time(hour, minute, 0).isoformat(), True, flags
    if event_time_raw and event_time_raw.strip():
        flags.append("APPROXIMATE_TIME_OF_DAY")
    return None, False, flags


def resolve_event_datetime(
    event_date_raw: str | None,
    event_time_raw: str | None,
    published_at: datetime | None,
) -> TemporalResolution:
    resolved_time, has_exact_time, flags = resolve_event_time(event_time_raw, event_date_raw)

    anchor_date: date | None = None
    if published_at is not None:
        if published_at.tzinfo is None or published_at.utcoffset() is None:
            anchor_date = published_at.replace(tzinfo=timezone.utc).astimezone(SOURCE_ANCHOR_TZ).date()
        else:
            anchor_date = published_at.astimezone(SOURCE_ANCHOR_TZ).date()

    raw_expr = (event_date_raw or "").strip()
    if not raw_expr and event_time_raw:
        low_time = event_time_raw.strip().lower()
        if any(token in low_time for token in ("ce matin", "ce soir", "cette nuit", "hier")):
            raw_expr = event_time_raw.strip()

    if not raw_expr:
        return TemporalResolution(
            event_date=None,
            event_time=resolved_time,
            temporal_precision="UNKNOWN",
            anchor_timezone_policy=TEMPORAL_POLICY_ID,
            flags=tuple(flags + ["MISSING_EVENT_DATE"]),
        )

    low = raw_expr.lower()
    resolved_date: date | None = None
    precision = "UNKNOWN"

    # 1. ISO YYYY-MM-DD
    iso_match = re.search(r"\b(19[9][0-9]|20[0-3][0-9])-([01][0-9])-([0-3][0-9])\b", low)
    if iso_match:
        try:
            resolved_date = date(int(iso_match.group(1)), int(iso_match.group(2)), int(iso_match.group(3)))
            precision = "EXACT" if has_exact_time else "DAY"
        except ValueError:
            flags.append("INVALID_CALENDAR_DATE")

    # 2. DD/MM/YYYY ou DD-MM-YYYY
    if resolved_date is None:
        dmy_match = re.search(r"\b([0-3]?[0-9])[/-]([01]?[0-9])[/-](19[9][0-9]|20[0-3][0-9])\b", low)
        if dmy_match:
            try:
                resolved_date = date(int(dmy_match.group(3)), int(dmy_match.group(2)), int(dmy_match.group(1)))
                precision = "EXACT" if has_exact_time else "DAY"
            except ValueError:
                flags.append("INVALID_CALENDAR_DATE")

    # 3. Date française complète : "10 janvier 2026", "1er mai 2025"
    if resolved_date is None:
        fr_full = re.search(
            r"\b([0-3]?[0-9])(?:er)?\s+(janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)\s+(19[9][0-9]|20[0-3][0-9])\b",
            low,
        )
        if fr_full:
            try:
                day_num = int(fr_full.group(1))
                month_num = FRENCH_MONTHS[fr_full.group(2)]
                year_num = int(fr_full.group(3))
                resolved_date = date(year_num, month_num, day_num)
                precision = "EXACT" if has_exact_time else "DAY"
            except ValueError:
                flags.append("INVALID_CALENDAR_DATE")

    # 4. Année seule ou Mois + Année ("en 2022", "janvier 2025") -> précision APPROX, pas de jour inventé
    if resolved_date is None:
        if re.fullmatch(r"(?:en\s+|depuis\s+)?(19[9][0-9]|20[0-3][0-9])", low) or re.search(
            r"\b(janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)\s+(19[9][0-9]|20[0-3][0-9])\b",
            low,
        ):
            flags.append("PARTIAL_YEAR_OR_MONTH_ONLY")
            return TemporalResolution(
                event_date=None,
                event_time=resolved_time,
                temporal_precision="APPROX",
                anchor_timezone_policy=TEMPORAL_POLICY_ID,
                flags=tuple(flags),
            )

    # 5. Expressions relatives nécessitant published_at
    if resolved_date is None:
        if anchor_date is None:
            flags.append("RELATIVE_DATE_WITHOUT_PUBLISHED_ANCHOR")
            return TemporalResolution(
                event_date=None,
                event_time=resolved_time,
                temporal_precision="UNKNOWN",
                anchor_timezone_policy=TEMPORAL_POLICY_ID,
                flags=tuple(flags),
            )

        if any(tok in low for tok in ("avant-hier", "avant hier")):
            resolved_date = anchor_date - timedelta(days=2)
            precision = "EXACT" if has_exact_time else "DAY"
        elif any(tok in low for tok in ("hier", "la veille")):
            resolved_date = anchor_date - timedelta(days=1)
            precision = "EXACT" if has_exact_time else "DAY"
        elif any(tok in low for tok in ("aujourd'hui", "aujourd’hui", "ce jour", "ce matin", "ce soir", "cet après-midi", "cet apres-midi", "cette nuit")):
            resolved_date = anchor_date
            precision = "EXACT" if has_exact_time else "DAY"
        else:
            days_ago = re.search(r"\b(?:il y a|depuis)\s+([0-9]+)\s+jours?\b", low)
            if days_ago:
                resolved_date = anchor_date - timedelta(days=int(days_ago.group(1)))
                precision = "APPROX"
                flags.append("APPROXIMATE_RELATIVE_DURATION")
            else:
                fr_partial = re.search(
                    r"\b([0-3]?[0-9])(?:er)?\s+(janvier|février|fevrier|mars|avril|mai|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre)\b",
                    low,
                )
                if fr_partial:
                    try:
                        candidate_date = date(anchor_date.year, FRENCH_MONTHS[fr_partial.group(2)], int(fr_partial.group(1)))
                        if candidate_date > anchor_date + timedelta(days=1):
                            candidate_date = date(anchor_date.year - 1, candidate_date.month, candidate_date.day)
                        resolved_date = candidate_date
                        precision = "APPROX"
                        flags.append("INFERRED_YEAR_FROM_PUBLICATION")
                    except ValueError:
                        flags.append("INVALID_CALENDAR_DATE")

    if resolved_date is None:
        flags.append("UNRESOLVED_DATE_EXPRESSION")
        return TemporalResolution(
            event_date=None,
            event_time=resolved_time,
            temporal_precision="APPROX",
            anchor_timezone_policy=TEMPORAL_POLICY_ID,
            flags=tuple(flags),
        )

    # Contrôle de plausibilité
    if resolved_date < date(1990, 1, 1) or (anchor_date is not None and resolved_date > anchor_date + timedelta(days=1)):
        flags.append("IMPLAUSIBLE_EVENT_DATE")
        return TemporalResolution(
            event_date=None,
            event_time=None,
            temporal_precision="UNKNOWN",
            anchor_timezone_policy=TEMPORAL_POLICY_ID,
            flags=tuple(flags),
        )

    return TemporalResolution(
        event_date=resolved_date.isoformat(),
        event_time=resolved_time,
        temporal_precision=precision,
        anchor_timezone_policy=TEMPORAL_POLICY_ID,
        flags=tuple(flags),
    )


def normalize_event_location(
    raw_location: dict[str, str | None],
    *,
    geo_ref: dict | None = None,
) -> GeographicResolution:
    ref = load_geo_reference() if geo_ref is None else geo_ref
    version = str(ref.get("version", GEO_REF_VERSION))
    flags: list[str] = []

    country_lookup = {_fold_key(alias): canonical for alias, canonical in ref["country_aliases"].items()}
    region_lookup: dict[str, str] = {}
    for canonical_reg, aliases in ref["regions"].items():
        region_lookup[_fold_key(canonical_reg)] = canonical_reg
        for alias in aliases:
            region_lookup[_fold_key(alias)] = canonical_reg

    city_lookup: dict[str, tuple[str, dict]] = {}
    for canonical_city, meta in ref["cities"].items():
        city_lookup[_fold_key(canonical_city)] = (canonical_city, meta)
        for alias in meta.get("aliases", []):
            city_lookup[_fold_key(alias)] = (canonical_city, meta)

    neighborhood_lookup: dict[str, tuple[str, dict]] = {}
    for canonical_nb, meta in ref["neighborhoods"].items():
        neighborhood_lookup[_fold_key(canonical_nb)] = (canonical_nb, meta)
        for alias in meta.get("aliases", []):
            neighborhood_lookup[_fold_key(alias)] = (canonical_nb, meta)

    department_lookup: dict[str, tuple[str, str]] = {}
    for canonical_dept, meta in ref.get("departments", {}).items():
        reg_name = str(meta["region"])
        department_lookup[_fold_key(canonical_dept)] = (canonical_dept, reg_name)
        for alias in meta.get("aliases", []):
            department_lookup[_fold_key(alias)] = (canonical_dept, reg_name)

    country_raw = raw_location.get("country_raw")
    region_raw = raw_location.get("region_raw")
    city_raw = raw_location.get("city_raw")
    district_raw = raw_location.get("district_raw")
    neighborhood_raw = raw_location.get("neighborhood_raw")
    locality_raw = raw_location.get("locality_raw")

    # Exclure les noms de canaux/acteurs, formules génériques ou le nom du pays s'ils fuient dans city_raw / region_raw
    non_location_tokens = {
        "n'zui manto", "nzui manto", "n'zui", "nzui",
        "ambazoniens", "ambazonien", "ambazonie", "ambazonia",
        "cameroun", "cameroon",
        "la meme ville", "meme ville", "village", "domicile", "ici a droite", "dieu", "ville inconnue",
    }
    foreign_markers = (
        "espagne", "allemagne", "france", "tunisie", "belgique", "maroc", "dubai", "ajman",
        "paris", "berlin", "bruxelles", "dortmund", "bilbao", "aubervilliers", "stendal",
        "libreville", "brazzaville", "ouesso", "niger", "nigeria",
    )
    if city_raw and _fold_key(city_raw) in non_location_tokens:
        city_raw = None
    if region_raw and _fold_key(region_raw) in non_location_tokens:
        if _fold_key(region_raw) in {"cameroun", "cameroon"} and not country_raw:
            country_raw = "Cameroun"
        region_raw = None
    if region_raw and _fold_key(region_raw) in neighborhood_lookup and not neighborhood_raw:
        neighborhood_raw = region_raw
        region_raw = None

    # Si le LLM a recopié le nom de la ville dans country_raw ou region_raw, ne pas le traiter comme pays/région contradictoire
    if country_raw and _fold_key(country_raw) in city_lookup and not city_raw:
        city_raw = country_raw
        country_raw = None
    elif country_raw and city_raw and _fold_key(country_raw) == _fold_key(city_raw):
        country_raw = None

    if region_raw and _fold_key(region_raw) in city_lookup and not city_raw:
        city_raw = region_raw
        region_raw = None
    elif region_raw and city_raw and _fold_key(region_raw) == _fold_key(city_raw):
        region_raw = None

    resolved_country: str | None = None
    if country_raw:
        folded_c = _fold_key(country_raw)
        if folded_c in country_lookup:
            resolved_country = country_lookup[folded_c]
        else:
            resolved_country = country_raw.strip()
            flags.append("UNREGISTERED_COUNTRY")

    resolved_region: str | None = None
    if region_raw:
        folded_r = _fold_key(region_raw)
        if folded_r in region_lookup:
            resolved_region = region_lookup[folded_r]
        else:
            leftovers: list[str] = []
            if "," in region_raw:
                for part in (p.strip() for p in region_raw.split(",") if p.strip()):
                    f_part = _fold_key(part)
                    if resolved_region is None and f_part in region_lookup:
                        resolved_region = region_lookup[f_part]
                    elif not city_raw and f_part in city_lookup:
                        city_raw = part
                    elif not neighborhood_raw and f_part in neighborhood_lookup:
                        neighborhood_raw = part
                    elif f_part not in non_location_tokens:
                        leftovers.append(part)
            if resolved_region is None:
                for reg_key in sorted(region_lookup.keys(), key=len, reverse=True):
                    m = re.search(rf"(?<!\w){re.escape(reg_key)}(?!\w)", folded_r)
                    if m:
                        resolved_region = region_lookup[reg_key]
                        rem = (folded_r[:m.start()] + " " + folded_r[m.end():]).strip(" ,;-–—()[]")
                        rem_clean = re.sub(r"\b(?:region|de|du|des|dans|d'|l'|la|le|les)\b", " ", rem).strip(" ,;-–—()[]'")
                        if rem_clean and rem_clean not in non_location_tokens and not leftovers:
                            leftovers.append(rem_clean)
                        break
            if resolved_region is not None:
                if leftovers and not locality_raw:
                    locality_raw = ", ".join(leftovers)
            else:
                if not locality_raw:
                    locality_raw = ", ".join(leftovers) if leftovers else region_raw.strip()
                flags.append("UNREGISTERED_REGION")

    if not city_raw:
        if locality_raw and _fold_key(locality_raw) in city_lookup:
            city_raw = locality_raw
            locality_raw = None
        elif district_raw and _fold_key(district_raw) in city_lookup:
            city_raw = district_raw
            district_raw = None
        elif locality_raw and re.search(r"[-–—]|\s+[àa]\s+", locality_raw, flags=re.IGNORECASE):
            # Permet de résoudre un axe routier ("Axe Bafoussam–Dschang") ou "<lieu> à <ville>" saisi dans locality_raw
            stripped_loc = re.sub(r"^(?:axe|route)\s+", "", locality_raw.strip(), flags=re.IGNORECASE)
            if re.search(r"[-–—]", stripped_loc):
                parts = [p.strip() for p in re.split(r"\s*[-–—]\s*", stripped_loc) if p.strip()]
                matched = [city_lookup[_fold_key(p)] for p in parts if _fold_key(p) in city_lookup]
                if len(parts) == 2 and len(matched) == 2 and matched[0][0] != matched[1][0]:
                    c1, m1 = matched[0]
                    c2, m2 = matched[1]
                    locality_raw = f"Axe {c1}–{c2}"
                    if resolved_region is None and m1["region"] == m2["region"]:
                        resolved_region = m1["region"]
                    if resolved_country is None:
                        resolved_country = m1["country"]
                    flags.append("ROAD_CORRIDOR_AXIS")
            elif re.search(r"\s+[àa]\s+", locality_raw, flags=re.IGNORECASE):
                left, right = re.split(r"\s+[àa]\s+", locality_raw.strip(), maxsplit=1, flags=re.IGNORECASE)
                if _fold_key(right) in city_lookup or _fold_key(left) in city_lookup:
                    city_raw = locality_raw
                    locality_raw = None

    resolved_city: str | None = None
    resolved_department: str | None = None
    city_meta: dict | None = None

    def _reject_unregistered_city(raw_val: str) -> None:
        nonlocal locality_raw
        cleaned = raw_val.strip()
        if cleaned and not locality_raw and _fold_key(cleaned) not in non_location_tokens:
            locality_raw = cleaned
        flags.append("UNREGISTERED_CITY")

    if city_raw:
        folded_city = _fold_key(city_raw)
        has_foreign = any(re.search(rf"(?<!\w){re.escape(fm)}(?!\w)", folded_city) for fm in foreign_markers)
        if has_foreign and folded_city not in city_lookup:
            _reject_unregistered_city(city_raw)
        elif folded_city in city_lookup:
            resolved_city, city_meta = city_lookup[folded_city]
        elif folded_city in neighborhood_lookup and not neighborhood_raw:
            neighborhood_raw = city_raw
            city_raw = None
        elif folded_city in department_lookup:
            dept_name, dept_reg = department_lookup[folded_city]
            resolved_department = dept_name
            if resolved_region is None:
                resolved_region = dept_reg
            city_raw = None
        elif "," in city_raw or "/" in city_raw or "(" in city_raw:
            # Ex. "Yaoundé, Santa Barbara", "Douala/Wouri", "Bambui (Nord-Ouest)", "Bamessingue (Mbouda)"
            for part in (p.strip() for p in re.split(r"[,/()]+", city_raw) if p.strip()):
                f_part = _fold_key(part)
                if resolved_city is None and f_part in city_lookup:
                    resolved_city, city_meta = city_lookup[f_part]
                elif not neighborhood_raw and f_part in neighborhood_lookup:
                    neighborhood_raw = part
                elif resolved_department is None and f_part in department_lookup:
                    dept_name, dept_reg = department_lookup[f_part]
                    resolved_department = dept_name
                    if resolved_region is None:
                        resolved_region = dept_reg
                elif resolved_region is None and f_part in region_lookup:
                    resolved_region = region_lookup[f_part]
            if resolved_city is None and not neighborhood_raw and resolved_department is None:
                _reject_unregistered_city(city_raw)
        elif re.search(r"\s+[àa]\s+", city_raw, flags=re.IGNORECASE):
            # Ex. "Nyalla à Douala" : sépare quartier/lieu et ville
            left, right = re.split(r"\s+[àa]\s+", city_raw.strip(), maxsplit=1, flags=re.IGNORECASE)
            f_left, f_right = _fold_key(left), _fold_key(right)
            if f_right in city_lookup:
                resolved_city, city_meta = city_lookup[f_right]
                if not neighborhood_raw and f_left in neighborhood_lookup:
                    neighborhood_raw = left
                elif not locality_raw and f_left not in non_location_tokens:
                    locality_raw = left
            elif f_left in city_lookup:
                resolved_city, city_meta = city_lookup[f_left]
                if not neighborhood_raw and f_right in neighborhood_lookup:
                    neighborhood_raw = right
                elif not locality_raw and f_right not in non_location_tokens:
                    locality_raw = right
            else:
                _reject_unregistered_city(city_raw)
        elif re.search(r"[-–—]", city_raw) and not any(k == folded_city for k in city_lookup):
            # Ex. "Yaoundé-Bertoua" ou "Axe Bafoussam–Dschang" : axe routier entre deux villes connues -> jamais stocké comme une ville
            stripped_axis = re.sub(r"^(?:axe|route)\s+", "", city_raw.strip(), flags=re.IGNORECASE)
            dash_parts = [p.strip() for p in re.split(r"\s*[-–—]\s*", stripped_axis) if p.strip()]
            matched_cities = [city_lookup[_fold_key(p)] for p in dash_parts if _fold_key(p) in city_lookup]
            if len(dash_parts) == 2 and len(matched_cities) == 2 and matched_cities[0][0] != matched_cities[1][0]:
                c1, m1 = matched_cities[0]
                c2, m2 = matched_cities[1]
                if not locality_raw:
                    locality_raw = f"Axe {c1}–{c2}"
                if resolved_region is None and m1["region"] == m2["region"]:
                    resolved_region = m1["region"]
                if resolved_country is None:
                    resolved_country = m1["country"]
                flags.append("ROAD_CORRIDOR_AXIS")
            else:
                _reject_unregistered_city(city_raw)
        else:
            # Fallback "<Ville> <Quartier/Localité>" ou repère contenant un quartier/ville connu (ex. "Immeuble BICEC Akwa", "La Falaise de Dschang")
            tokens = city_raw.strip().split()
            for k in range(len(tokens) - 1, 0, -1):
                prefix = " ".join(tokens[:k])
                f_prefix = _fold_key(prefix)
                if f_prefix in city_lookup:
                    resolved_city, city_meta = city_lookup[f_prefix]
                    suffix = " ".join(tokens[k:])
                    f_suffix = _fold_key(suffix)
                    if not neighborhood_raw and f_suffix in neighborhood_lookup:
                        neighborhood_raw = suffix
                    elif not locality_raw and f_suffix not in non_location_tokens:
                        locality_raw = suffix
                    break
            if resolved_city is None and not neighborhood_raw:
                for nb_key in sorted((k for k in neighborhood_lookup if len(k) >= 4), key=len, reverse=True):
                    if re.search(rf"(?<!\w){re.escape(nb_key)}(?!\w)", folded_city):
                        neighborhood_raw = neighborhood_lookup[nb_key][0]
                        if not locality_raw:
                            locality_raw = city_raw.strip()
                        break
            if resolved_city is None and not neighborhood_raw:
                for c_key in sorted((k for k in city_lookup if len(k) >= 4), key=len, reverse=True):
                    if re.search(rf"(?<!\w){re.escape(c_key)}(?!\w)", folded_city):
                        resolved_city, city_meta = city_lookup[c_key]
                        if not locality_raw:
                            locality_raw = city_raw.strip()
                        break
            if resolved_city is None and not neighborhood_raw:
                _reject_unregistered_city(city_raw)

    resolved_neighborhood: str | None = None
    nb_meta: dict | None = None
    for candidate_nb in (neighborhood_raw, locality_raw):
        if candidate_nb and nb_meta is None:
            folded_nb = _fold_key(candidate_nb)
            if folded_nb in neighborhood_lookup:
                resolved_neighborhood, nb_meta = neighborhood_lookup[folded_nb]
                break
    if resolved_neighborhood is None and neighborhood_raw:
        resolved_neighborhood = neighborhood_raw.strip()

    resolved_district = district_raw.strip() if district_raw else None
    resolved_locality = locality_raw.strip() if locality_raw else None

    # Vérification de cohérence quartier -> ville
    if nb_meta is not None:
        expected_city = nb_meta["city"]
        if resolved_city is not None and resolved_city != expected_city:
            flags.append("GEO_HIERARCHY_CONTRADICTION")
        else:
            resolved_city = expected_city
            _, city_meta = city_lookup[_fold_key(expected_city)]

    # Vérification de cohérence ville -> région / pays
    if city_meta is not None:
        expected_region = city_meta["region"]
        expected_country = city_meta["country"]
        resolved_department = city_meta.get("department")
        if resolved_region is not None and resolved_region != expected_region:
            flags.append("GEO_HIERARCHY_CONTRADICTION")
        else:
            resolved_region = expected_region
        if resolved_country is not None and resolved_country != expected_country:
            flags.append("GEO_HIERARCHY_CONTRADICTION")
        else:
            resolved_country = expected_country

    if resolved_region in ref["regions"] and resolved_country is None:
        resolved_country = str(ref.get("default_country", "Cameroun"))

    # Attribution des coordonnées PostGIS (Point 4326) uniquement si précision suffisante et sans contradiction
    latitude: float | None = None
    longitude: float | None = None
    srid: int | None = None
    if "GEO_HIERARCHY_CONTRADICTION" in flags:
        precision = "AMBIGUOUS"
    elif nb_meta is not None:
        latitude = float(nb_meta["latitude"])
        longitude = float(nb_meta["longitude"])
        srid = 4326
        precision = "NEIGHBORHOOD"
    elif city_meta is not None:
        latitude = float(city_meta["latitude"])
        longitude = float(city_meta["longitude"])
        srid = 4326
        precision = "CITY"
    elif "ROAD_CORRIDOR_AXIS" in flags and resolved_region is not None and "UNREGISTERED_REGION" not in flags:
        precision = "REGION"
    elif any((resolved_city, resolved_neighborhood, resolved_locality, resolved_district)):
        precision = "UNRESOLVED_LOCALITY"
    elif resolved_region is not None and "UNREGISTERED_REGION" not in flags:
        precision = "REGION"
    elif resolved_country is not None and "UNREGISTERED_COUNTRY" not in flags:
        precision = "COUNTRY"
    elif any((resolved_region, resolved_country)):
        precision = "UNRESOLVED_LOCALITY"
    else:
        precision = "UNKNOWN"
        flags.append("MISSING_LOCATION")

    return GeographicResolution(
        country=resolved_country,
        region=resolved_region,
        department=resolved_department,
        city=resolved_city,
        district=resolved_district,
        neighborhood=resolved_neighborhood,
        locality=resolved_locality,
        latitude=latitude,
        longitude=longitude,
        srid=srid,
        location_precision=precision,
        geo_ref_version=version,
        flags=tuple(flags),
    )


def _quote_has_explicit_quantity(quote: str) -> bool:
    if re.search(r"[0-9]", quote):
        return True
    tokens = re.findall(r"[a-zàâçéèêëîïôûùüÿñæœ]+", quote.lower())
    return any(tok in FRENCH_NUMBER_WORDS for tok in tokens)


def _quote_is_approximate(quote: str) -> bool:
    low = quote.lower()
    return any(marker in low for marker in APPROXIMATE_MARKERS)


def validate_and_normalize_candidate(
    candidate_json: object,
    *,
    clean_text: str,
    clean_text_hash: str | None = None,
    published_at: datetime | None = None,
    taxonomy: dict | None = None,
    geo_ref: dict | None = None,
) -> CandidateValidationResult:
    """Exécute dans l’ordre obligatoire (CDC technique §8.2) la validation et la normalisation d’un candidat."""
    computed_clean_hash = sha256(clean_text.encode("utf-8")).hexdigest()
    if clean_text_hash is not None and clean_text_hash != computed_clean_hash:
        return CandidateValidationResult(
            quality_status="REJECTED",
            quality_score=0.0,
            normalized_json={
                "rejection_code": "CLEAN_TEXT_HASH_MISMATCH",
                "rejection_detail": "L’empreinte clean_text_hash ne correspond pas au texte nettoyé.",
            },
            review_reason_code=None,
            review_reason_detail=None,
            flags=("CLEAN_TEXT_HASH_MISMATCH",),
        )

    tax = load_taxonomy() if taxonomy is None else taxonomy
    try:
        enriched = validate_and_enrich_event_candidate(candidate_json, clean_text, tax)
    except ExtractionError as error:
        return CandidateValidationResult(
            quality_status="REJECTED",
            quality_score=0.0,
            normalized_json={
                "rejection_code": error.error_code,
                "rejection_detail": str(error),
            },
            review_reason_code=None,
            review_reason_detail=None,
            flags=(error.error_code,),
        )

    flags: list[str] = []

    # Contrôle déterministe des impacts : aucun nombre sans quantité explicite dans la preuve
    evidence_by_field: dict[str, list[str]] = {}
    for item in enriched["evidence"]:
        evidence_by_field.setdefault(item["field"], []).append(item["quote"])

    normalized_impact: dict[str, int | None] = {}
    for imp_key in IMPACT_FIELDS:
        val = enriched["impact"][imp_key]
        if val is None:
            normalized_impact[imp_key] = None
            continue
        quotes = evidence_by_field.get(f"impact.{imp_key}", [])
        if not any(_quote_has_explicit_quantity(q) for q in quotes):
            # Pluralité ou mention sans nombre explicite -> remise à NULL et signalement en revue
            normalized_impact[imp_key] = None
            flags.append(f"UNQUANTIFIED_IMPACT_RESET_TO_NULL:{imp_key}")
        else:
            normalized_impact[imp_key] = val
            if any(_quote_is_approximate(q) for q in quotes):
                flags.append(f"APPROXIMATE_IMPACT_COUNT:{imp_key}")

    temporal = resolve_event_datetime(
        enriched["event_date_raw"],
        enriched["event_time_raw"],
        published_at,
    )
    flags.extend(temporal.flags)

    geographic = normalize_event_location(
        enriched["location"],
        geo_ref=geo_ref,
    )
    flags.extend(geographic.flags)

    if enriched["event_type"] == "OTHER_PUBLIC_SAFETY":
        flags.append("GENERIC_PUBLIC_SAFETY_CATEGORY")

    # Calcul déterministe du score de qualité observable (0.0 à 1.0)
    score = 0.40  # Base : conformité schéma + taxonomie V3 + preuves vérifiées
    subtype = enriched["event_subtype"]
    if subtype is not None and not subtype.startswith("OTHER"):
        score += 0.10
    if temporal.temporal_precision in {"EXACT", "DAY"}:
        score += 0.25
    elif temporal.temporal_precision == "APPROX":
        score += 0.10
    if geographic.location_precision in {"NEIGHBORHOOD", "CITY"}:
        score += 0.25
    elif geographic.location_precision in {"REGION", "UNRESOLVED_LOCALITY"}:
        score += 0.10
    score = round(min(1.0, score), 4)

    review_reasons: list[tuple[str, str]] = []
    if temporal.temporal_precision not in {"EXACT", "DAY"}:
        review_reasons.append((
            "TEMPORAL_PRECISION_INSUFFICIENT",
            f"Date du fait non résolue au jour près (précision={temporal.temporal_precision}).",
        ))
    if geographic.location_precision not in {"NEIGHBORHOOD", "CITY"}:
        review_reasons.append((
            "LOCATION_PRECISION_INSUFFICIENT",
            f"Lieu du fait non résolu à une ville ou un quartier du référentiel (précision={geographic.location_precision}).",
        ))
    if any(f.startswith("UNQUANTIFIED_IMPACT_RESET_TO_NULL:") for f in flags):
        review_reasons.append((
            "UNQUANTIFIED_IMPACT_NUMBER",
            "Un compteur d’impact sans quantité explicite dans la citation a été ramené à NULL.",
        ))
    if any(f.startswith("APPROXIMATE_IMPACT_COUNT:") for f in flags):
        review_reasons.append((
            "APPROXIMATE_IMPACT_COUNT",
            "Un bilan humain comporte une expression approximative ou une borne minimale.",
        ))
    if "GENERIC_PUBLIC_SAFETY_CATEGORY" in flags:
        review_reasons.append((
            "GENERIC_PUBLIC_SAFETY_CATEGORY",
            "Catégorie OTHER_PUBLIC_SAFETY soumise à revue humaine en V1.",
        ))

    if review_reasons:
        quality_status = "REVIEW_REQUIRED"
        reason_code = review_reasons[0][0]
        reason_detail = " ".join(detail for _, detail in review_reasons)
    else:
        quality_status = "AUTO_VALIDATED"
        reason_code = None
        reason_detail = None

    normalized_payload = {
        "clean_text_hash": computed_clean_hash,
        "context_tags": enriched["context_tags"],
        "event_date": temporal.event_date,
        "event_date_raw": enriched["event_date_raw"],
        "event_subtype": enriched["event_subtype"],
        "event_time": temporal.event_time,
        "event_time_raw": enriched["event_time_raw"],
        "event_type": enriched["event_type"],
        "evidence": enriched["evidence"],
        "factual_summary": enriched["factual_summary"],
        "impact": normalized_impact,
        "location": {
            "city": geographic.city,
            "country": geographic.country,
            "department": geographic.department,
            "district": geographic.district,
            "geo_ref_version": geographic.geo_ref_version,
            "latitude": geographic.latitude,
            "location_precision": geographic.location_precision,
            "locality": geographic.locality,
            "longitude": geographic.longitude,
            "neighborhood": geographic.neighborhood,
            "region": geographic.region,
            "srid": geographic.srid,
        },
        "temporal_anchor_policy": temporal.anchor_timezone_policy,
        "temporal_precision": temporal.temporal_precision,
        "validation_flags": list(dict.fromkeys(flags)),
        "weapon_raw": enriched["weapon_raw"],
    }

    return CandidateValidationResult(
        quality_status=quality_status,
        quality_score=score,
        normalized_json=normalized_payload,
        review_reason_code=reason_code,
        review_reason_detail=reason_detail,
        flags=tuple(dict.fromkeys(flags)),
    )


def process_next_validate_job(
    settings: Settings,
    queue: JobQueue,
    run_spec: ProcessingRunSpec,
    *,
    worker_id: str = "validate-worker-1",
    lease_seconds: float = 60.0,
    now: datetime | None = None,
) -> dict | None:
    """Réserve un job VALIDATE, normalise le candidat et persiste le résultat ou le dossier de revue."""
    claimed = queue.claim_next_job(
        worker_id=worker_id,
        stages=("VALIDATE",),
        processing_run_id=str(run_spec.processing_run_id),
        lease_seconds=lease_seconds,
        now=now,
    )
    if claimed is None:
        return None

    import psycopg
    with psycopg.connect(settings.database_url, autocommit=True) as connection:
        row = connection.execute(
            "SELECT c.extraction_json, s.clean_text, s.clean_text_hash, s.published_at "
            "FROM staging.event_candidates c "
            "JOIN raw.source_messages s ON s.source_message_id = c.source_message_id "
            "WHERE c.candidate_id = %s",
            (claimed.candidate_id,),
        ).fetchone()
    if row is None:
        return queue.fail_job(
            job_id=claimed.job_id,
            worker_id=worker_id,
            lease_token=claimed.lease_token,
            error_code="CANDIDATE_NOT_FOUND",
            error_detail="Candidat ou message source introuvable pour VALIDATE.",
            retryable=False,
            now=now,
        )

    extraction_json, clean_text, clean_text_hash, published_at = row[0], row[1], row[2], row[3]
    result = validate_and_normalize_candidate(
        extraction_json,
        clean_text=clean_text,
        clean_text_hash=clean_text_hash,
        published_at=published_at,
    )
    return queue.complete_validate_job(
        job_id=claimed.job_id,
        worker_id=worker_id,
        lease_token=claimed.lease_token,
        run_spec=run_spec,
        normalized_json=result.normalized_json,
        quality_status=result.quality_status,
        quality_score=result.quality_score,
        review_reason_code=result.review_reason_code,
        review_reason_detail=result.review_reason_detail,
        now=now,
    )
