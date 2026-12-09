"""Contrôles unitaires de la validation déterministe, des dates, de la géographie et du score qualité (Gate 6)."""

from datetime import datetime, timezone
from importlib.resources import files
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
sys.path.insert(0, str(SRC))
try:
    from telegram_data import extraction, validation
finally:
    sys.path.pop(0)


class ValidationUnitTests(unittest.TestCase):
    def test_packaged_geo_reference_matches_repository_file(self):
        repo_geo = (ROOT / "taxonomy" / "geo_ref_v1.json").read_text(encoding="utf-8").strip()
        pkg_geo = files("telegram_data").joinpath("taxonomy/geo_ref_v1.json").read_text(encoding="utf-8").strip()
        self.assertEqual(repo_geo, pkg_geo)
        loaded = validation.load_geo_reference()
        self.assertEqual(loaded["version"], "geo-v1")
        self.assertIn("Yaoundé", loaded["cities"])
        self.assertIn("Douala", loaded["cities"])

    def test_temporal_resolution_handles_explicit_relative_partial_and_implausible_dates(self):
        # 2026-01-09 à 23:30 UTC correspond déjà au 2026-01-10 à 00:30 en fuseau source UTC+1 (Douala)
        pub_utc = datetime(2026, 1, 9, 23, 30, 0, tzinfo=timezone.utc)

        # 1. "ce matin" + "8h15" -> 2026-01-10 (ancré en UTC+1), heure 08:15:00, précision EXACT
        r_exact = validation.resolve_event_datetime("ce matin", "8h15", pub_utc)
        self.assertEqual(r_exact.event_date, "2026-01-10")
        self.assertEqual(r_exact.event_time, "08:15:00")
        self.assertEqual(r_exact.temporal_precision, "EXACT")

        # 2. "hier soir" -> 2026-01-09, pas d'heure inventée pour "soir", précision DAY
        r_hier = validation.resolve_event_datetime("hier soir", None, pub_utc)
        self.assertEqual(r_hier.event_date, "2026-01-09")
        self.assertIsNone(r_hier.event_time)
        self.assertEqual(r_hier.temporal_precision, "DAY")

        # 3. Date relative sans ancrage published_at -> UNKNOWN, aucune date inventée
        r_no_anchor = validation.resolve_event_datetime("hier", None, None)
        self.assertIsNone(r_no_anchor.event_date)
        self.assertEqual(r_no_anchor.temporal_precision, "UNKNOWN")
        self.assertIn("RELATIVE_DATE_WITHOUT_PUBLISHED_ANCHOR", r_no_anchor.flags)

        # 4. Date française complète -> résolue même sans published_at
        r_fr = validation.resolve_event_datetime("le 15 août 2024", "14:30", None)
        self.assertEqual(r_fr.event_date, "2024-08-15")
        self.assertEqual(r_fr.event_time, "14:30:00")
        self.assertEqual(r_fr.temporal_precision, "EXACT")

        # 5. Année seule ("en 2022") -> pas de 1er janvier inventé, précision APPROX
        r_year = validation.resolve_event_datetime("en 2022", None, pub_utc)
        self.assertIsNone(r_year.event_date)
        self.assertEqual(r_year.temporal_precision, "APPROX")
        self.assertIn("PARTIAL_YEAR_OR_MONTH_ONLY", r_year.flags)

        # 6. Date dans le futur par rapport à published_at -> rejetée comme implausible
        r_future = validation.resolve_event_datetime("2026-03-15", None, pub_utc)
        self.assertIsNone(r_future.event_date)
        self.assertEqual(r_future.temporal_precision, "UNKNOWN")
        self.assertIn("IMPLAUSIBLE_EVENT_DATE", r_future.flags)

    def test_geographic_normalization_resolves_hierarchy_and_avoids_invented_points(self):
        base_loc = {k: None for k in extraction.LOCATION_FIELDS}

        # 1. Quartier connu -> résout quartier, ville, département, région, pays et Point(4326)
        loc_nb = {**base_loc, "city_raw": "Yaoundé", "neighborhood_raw": "Santa Barbara"}
        res_nb = validation.normalize_event_location(loc_nb)
        self.assertEqual(res_nb.location_precision, "NEIGHBORHOOD")
        self.assertEqual((res_nb.country, res_nb.region, res_nb.department, res_nb.city, res_nb.neighborhood),
                         ("Cameroun", "Centre", "Mfoundi", "Yaoundé", "Santa Barbara"))
        self.assertEqual(res_nb.srid, 4326)
        self.assertIsNotNone(res_nb.latitude)

        # 2. Duplication de la ville dans country_raw / region_raw par le LLM -> nettoyée sans fausse contradiction
        loc_dup = {**base_loc, "country_raw": "Douala", "region_raw": "Douala", "city_raw": "Douala"}
        res_dup = validation.normalize_event_location(loc_dup)
        self.assertEqual(res_dup.location_precision, "CITY")
        self.assertEqual((res_dup.country, res_dup.region, res_dup.city), ("Cameroun", "Littoral", "Douala"))
        self.assertEqual(res_dup.srid, 4326)

        # 3. Région seule ("l'Extrême-Nord") -> normalise région et pays mais N'INVENTE AUCUN point PostGIS
        loc_reg = {**base_loc, "region_raw": "l’Extrême-Nord"}
        res_reg = validation.normalize_event_location(loc_reg)
        self.assertEqual(res_reg.location_precision, "REGION")
        self.assertEqual(res_reg.region, "Extrême-Nord")
        self.assertEqual(res_reg.country, "Cameroun")
        self.assertIsNone(res_reg.city)
        self.assertIsNone(res_reg.latitude)
        self.assertIsNone(res_reg.longitude)
        self.assertIsNone(res_reg.srid)

        # 4. Contradiction explicite entre ville et région -> AMBIGUOUS, aucun point PostGIS
        loc_conflict = {**base_loc, "region_raw": "Extrême-Nord", "city_raw": "Douala"}
        res_conflict = validation.normalize_event_location(loc_conflict)
        self.assertEqual(res_conflict.location_precision, "AMBIGUOUS")
        self.assertIn("GEO_HIERARCHY_CONTRADICTION", res_conflict.flags)
        self.assertIsNone(res_conflict.latitude)
        self.assertIsNone(res_conflict.srid)

        # 5. Localité hors référentiel -> conservée telle quelle, sans coordonnées inventées
        loc_unknown = {**base_loc, "locality_raw": "Carrefour Nord"}
        res_unknown = validation.normalize_event_location(loc_unknown)
        self.assertEqual(res_unknown.location_precision, "UNRESOLVED_LOCALITY")
        self.assertEqual(res_unknown.locality, "Carrefour Nord")
        self.assertIsNone(res_unknown.latitude)

        # 6. Référentiel enrichi GeoNames Cameroun + séparation composite "Ville, Quartier"
        res_comp = validation.normalize_event_location({**base_loc, "city_raw": "Yaoundé, Santa Barbara"})
        self.assertEqual((res_comp.region, res_comp.city, res_comp.neighborhood, res_comp.location_precision),
                         ("Centre", "Yaoundé", "Santa Barbara", "NEIGHBORHOOD"))
        self.assertIsNotNone(res_comp.latitude)

        for raw_city, exp_reg in (("Foumbot", "Ouest"), ("Dimako", "Est"), ("Donenkeng", "Centre"), ("Bamegong, Bamboutos", "Ouest")):
            r = validation.normalize_event_location({**base_loc, "city_raw": raw_city})
            self.assertEqual(r.region, exp_reg, msg=raw_city)
            self.assertEqual(r.location_precision, "CITY", msg=raw_city)
            self.assertIsNotNone(r.latitude, msg=raw_city)

        # 7. Axe routier entre 2 villes ("Yaoundé-Bertoua") -> retiré de city, déplacé en locality
        res_axis = validation.normalize_event_location({**base_loc, "city_raw": "Yaoundé-Bertoua"})
        self.assertIsNone(res_axis.city)
        self.assertIsNone(res_axis.region)
        self.assertEqual(res_axis.country, "Cameroun")
        self.assertEqual(res_axis.locality, "Axe Yaoundé–Bertoua")
        self.assertEqual(res_axis.location_precision, "UNRESOLVED_LOCALITY")
        self.assertIn("ROAD_CORRIDOR_AXIS", res_axis.flags)

        # 8. Hygiène : nom de canal "N'Zui Manto" ignoré, "Région de l’Extrême-Nord" & "Mbankolo" normalisés
        res_chan = validation.normalize_event_location({**base_loc, "city_raw": "N’Zui Manto"})
        self.assertIsNone(res_chan.city)
        res_en = validation.normalize_event_location({**base_loc, "region_raw": "Région de l’Extrême-Nord"})
        self.assertEqual(res_en.region, "Extrême-Nord")
        res_mb = validation.normalize_event_location({**base_loc, "city_raw": "MBANKOLO"})
        self.assertEqual((res_mb.region, res_mb.city, res_mb.neighborhood), ("Centre", "Yaoundé", "Mbankolo"))

        # 9. Durcissement : Ambazonie/Ambazonia ignorés, region_raw non référencée jamais stockée dans region, city depuis locality/district
        res_amb = validation.normalize_event_location({**base_loc, "region_raw": "Ambazonie", "city_raw": "Ambazonia"})
        self.assertIsNone(res_amb.region)
        self.assertIsNone(res_amb.city)

        res_unreg = validation.normalize_event_location({**base_loc, "region_raw": "Zone Inconnue"})
        self.assertIsNone(res_unreg.region)
        self.assertEqual(res_unreg.locality, "Zone Inconnue")
        self.assertEqual(res_unreg.location_precision, "UNRESOLVED_LOCALITY")
        self.assertIn("UNREGISTERED_REGION", res_unreg.flags)

        res_reg_split = validation.normalize_event_location({**base_loc, "region_raw": "Carrefour X, Centre"})
        self.assertEqual(res_reg_split.region, "Centre")
        self.assertEqual(res_reg_split.locality, "Carrefour X")

        res_loc_city = validation.normalize_event_location({**base_loc, "locality_raw": "Douala"})
        self.assertEqual((res_loc_city.city, res_loc_city.region, res_loc_city.location_precision), ("Douala", "Littoral", "CITY"))
        self.assertIsNotNone(res_loc_city.latitude)

        # 10. Liste blanche stricte sur city : personnes, bâtiments sans ville, villes étrangères -> jamais stockés dans city
        for bogus in ("Bopda Hervé", "la même ville", "Village", "face palais des sports", "Berlin, Allemagne", "Paris", "Ouesso"):
            rb = validation.normalize_event_location({**base_loc, "city_raw": bogus})
            self.assertIsNone(rb.city, msg=bogus)

        # 11. Départements officiels dans city_raw -> résout department + region sans polluer city
        r_dept = validation.normalize_event_location({**base_loc, "city_raw": "MAYO-REY"})
        self.assertIsNone(r_dept.city)
        self.assertEqual((r_dept.department, r_dept.region, r_dept.location_precision), ("Mayo-Rey", "Nord", "REGION"))

        # 12. Repères contenant un quartier/ville connu + nouvelles communes ADM3
        r_bicec = validation.normalize_event_location({**base_loc, "city_raw": "Immeuble BICEC Akwa"})
        self.assertEqual((r_bicec.city, r_bicec.neighborhood, r_bicec.region), ("Douala", "Akwa", "Littoral"))
        r_dschang = validation.normalize_event_location({**base_loc, "city_raw": "La Falaise de Dschang"})
        self.assertEqual((r_dschang.city, r_dschang.region), ("Dschang", "Ouest"))
        r_koutaba = validation.normalize_event_location({**base_loc, "city_raw": "Koutaba"})
        self.assertEqual((r_koutaba.city, r_koutaba.region, r_koutaba.location_precision), ("Koutaba", "Ouest", "CITY"))
        self.assertIsNotNone(r_koutaba.latitude)

        res_dist_city = validation.normalize_event_location({**base_loc, "district_raw": "Bafoussam"})
        self.assertEqual((res_dist_city.city, res_dist_city.region, res_dist_city.location_precision), ("Bafoussam", "Ouest", "CITY"))

        # 10. Pass-2 : "<quartier> à <ville>", "<Ville> <Quartier>", fautes de frappe Nkongsamba, et axe routier intra-région
        res_nyalla = validation.normalize_event_location({**base_loc, "city_raw": "Nyalla à Douala"})
        self.assertEqual(
            (res_nyalla.region, res_nyalla.city, res_nyalla.neighborhood, res_nyalla.location_precision),
            ("Littoral", "Douala", "Nyalla", "NEIGHBORHOOD"),
        )
        self.assertIsNotNone(res_nyalla.latitude)

        res_nkozoa = validation.normalize_event_location({**base_loc, "city_raw": "Yaoundé Nkozoa"})
        self.assertEqual(
            (res_nkozoa.region, res_nkozoa.city, res_nkozoa.neighborhood, res_nkozoa.location_precision),
            ("Centre", "Yaoundé", "Nkozoa", "NEIGHBORHOOD"),
        )
        self.assertAlmostEqual(res_nkozoa.latitude, 3.9633, places=4)
        self.assertAlmostEqual(res_nkozoa.longitude, 11.5311, places=4)

        res_nks = validation.normalize_event_location({**base_loc, "city_raw": "Nkonssamba"})
        self.assertEqual((res_nks.region, res_nks.city, res_nks.location_precision), ("Littoral", "Nkongsamba", "CITY"))

        res_corridor = validation.normalize_event_location({**base_loc, "city_raw": "Axe Bafoussam–Dschang"})
        self.assertIsNone(res_corridor.city)
        self.assertEqual(res_corridor.region, "Ouest")
        self.assertEqual(res_corridor.locality, "Axe Bafoussam–Dschang")
        self.assertEqual(res_corridor.location_precision, "REGION")
        self.assertIn("ROAD_CORRIDOR_AXIS", res_corridor.flags)

    def test_validate_and_normalize_candidate_routes_auto_review_and_rejected(self):
        pub = datetime(2026, 1, 10, 12, 0, 0, tzinfo=timezone.utc)
        text = "Un grave accident de la route à Yaoundé ce matin a fait 2 morts et plusieurs blessés, environ 10 déplacés."

        # 1. Candidat complet et précis -> AUTO_VALIDATED, score 1.0
        cand_auto = {
            "event_type": "ACCIDENT",
            "event_subtype": "ROAD",
            "event_date_raw": "ce matin",
            "event_time_raw": None,
            "location": {**{k: None for k in extraction.LOCATION_FIELDS}, "city_raw": "Yaoundé"},
            "impact": {**{k: None for k in extraction.IMPACT_FIELDS}, "death_count": 2},
            "context_tags": ["ROAD_TRAFFIC"],
            "weapon_raw": None,
            "factual_summary": "Accident à Yaoundé avec deux morts.",
            "evidence": [
                {"field": "event_type", "quote": "accident de la route"},
                {"field": "event_date_raw", "quote": "ce matin"},
                {"field": "location.city_raw", "quote": "Yaoundé"},
                {"field": "impact.death_count", "quote": "2 morts"},
            ],
        }
        res_auto = validation.validate_and_normalize_candidate(cand_auto, clean_text=text, published_at=pub)
        self.assertEqual(res_auto.quality_status, "AUTO_VALIDATED")
        self.assertEqual(res_auto.quality_score, 1.0)
        self.assertEqual(res_auto.normalized_json["event_date"], "2026-01-10")
        self.assertEqual(res_auto.normalized_json["location"]["city"], "Yaoundé")
        self.assertEqual(res_auto.normalized_json["location"]["srid"], 4326)

        # 2. Pluralité non chiffrée ("plusieurs blessés") transformée à tort en entier par le LLM -> ramenée à NULL + REVIEW_REQUIRED
        cand_plural = dict(cand_auto)
        cand_plural["impact"] = {**cand_auto["impact"], "injured_count": 3}
        cand_plural["evidence"] = list(cand_auto["evidence"]) + [
            {"field": "impact.injured_count", "quote": "plusieurs blessés"}
        ]
        res_plural = validation.validate_and_normalize_candidate(cand_plural, clean_text=text, published_at=pub)
        self.assertEqual(res_plural.quality_status, "REVIEW_REQUIRED")
        self.assertIsNone(res_plural.normalized_json["impact"]["injured_count"])
        self.assertEqual(res_plural.normalized_json["impact"]["death_count"], 2)
        self.assertEqual(res_plural.review_reason_code, "UNQUANTIFIED_IMPACT_NUMBER")

        # 3. Impact approximatif ("environ 10 déplacés") -> valeur conservée mais orientée en REVIEW_REQUIRED
        cand_approx = dict(cand_auto)
        cand_approx["impact"] = {**cand_auto["impact"], "displaced_count": 10}
        cand_approx["evidence"] = list(cand_auto["evidence"]) + [
            {"field": "impact.displaced_count", "quote": "environ 10 déplacés"}
        ]
        res_approx = validation.validate_and_normalize_candidate(cand_approx, clean_text=text, published_at=pub)
        self.assertEqual(res_approx.quality_status, "REVIEW_REQUIRED")
        self.assertEqual(res_approx.normalized_json["impact"]["displaced_count"], 10)
        self.assertEqual(res_approx.review_reason_code, "APPROXIMATE_IMPACT_COUNT")

        # 4. Empreinte clean_text_hash altérée ou taxonomie invalide -> REJECTED, score 0.0
        res_bad_hash = validation.validate_and_normalize_candidate(
            cand_auto, clean_text=text, clean_text_hash="0" * 64, published_at=pub
        )
        self.assertEqual(res_bad_hash.quality_status, "REJECTED")
        self.assertEqual(res_bad_hash.quality_score, 0.0)


if __name__ == "__main__":
    unittest.main()
