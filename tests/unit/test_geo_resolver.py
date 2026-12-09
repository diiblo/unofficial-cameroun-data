"""Tests unitaires TDD du résolveur géographique SOLID (geo_resolver)."""

from __future__ import annotations

from collections import defaultdict
import unittest

from telegram_data.extraction import LOCATION_FIELDS
from telegram_data.geo_resolver import GeoIndex, GeoResolver, fold_geo_key
from telegram_data.validation import load_geo_reference, normalize_event_location


class GeoResolverTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base = {k: None for k in LOCATION_FIELDS}
        self.ref = load_geo_reference()
        self.index = GeoIndex.from_reference(self.ref)
        self.resolver = GeoResolver(self.index)

    def test_geo_reference_has_zero_duplicate_folded_keys_per_section(self) -> None:
        for section in ("cities", "neighborhoods", "departments"):
            seen: dict[str, set[str]] = defaultdict(set)
            for name, meta in self.ref.get(section, {}).items():
                seen[fold_geo_key(name)].add(name)
                for alias in meta.get("aliases", []):
                    seen[fold_geo_key(alias)].add(name)
            dups = {k: sorted(v) for k, v in seen.items() if len(v) > 1}
            self.assertEqual(dups, {}, msg=f"Doublons détectés dans {section}: {dups}")

    def test_geo_index_preserves_homonyms_across_entity_kinds(self) -> None:
        candidates = self.index.lookup_all("Bali")
        kinds = {(c.kind, c.canonical, c.region) for c in candidates}
        self.assertIn(("CITY", "Bali", "Nord-Ouest"), kinds)
        self.assertIn(("NEIGHBORHOOD", "Bali", "Littoral"), kinds)

    def test_homonym_disambiguation_uses_region_or_flags_ambiguous(self) -> None:
        # Bali + Littoral -> quartier de Douala
        res_dla = self.resolver.resolve({**self.base, "city_raw": "Bali", "region_raw": "Littoral"})
        self.assertEqual((res_dla.city, res_dla.neighborhood, res_dla.region, res_dla.location_precision),
                         ("Douala", "Bali", "Littoral", "NEIGHBORHOOD"))
        self.assertIsNotNone(res_dla.latitude)

        # Bali + Nord-Ouest -> commune de Bali
        res_nw = self.resolver.resolve({**self.base, "city_raw": "Bali", "region_raw": "Nord-Ouest"})
        self.assertEqual((res_nw.city, res_nw.neighborhood, res_nw.region, res_nw.location_precision),
                         ("Bali", None, "Nord-Ouest", "CITY"))
        self.assertIsNotNone(res_nw.latitude)

        # Bali seul sans contexte -> AMBIGUOUS, aucun point inventé
        res_amb = self.resolver.resolve({**self.base, "city_raw": "Bali"})
        self.assertEqual(res_amb.location_precision, "AMBIGUOUS")
        self.assertIn("GEO_HOMONYM_AMBIGUOUS", res_amb.flags)
        self.assertIsNone(res_amb.latitude)

        # Douala + quartier Bali -> non ambigu
        res_explicit = self.resolver.resolve({**self.base, "city_raw": "Douala", "neighborhood_raw": "Bali"})
        self.assertEqual((res_explicit.city, res_explicit.neighborhood, res_explicit.location_precision),
                         ("Douala", "Bali", "NEIGHBORHOOD"))

    def test_department_contradiction_is_detected_without_invented_point(self) -> None:
        res = self.resolver.resolve({**self.base, "city_raw": "Douala/Sanaga-Maritime"})
        self.assertEqual(res.location_precision, "AMBIGUOUS")
        self.assertIn("GEO_HIERARCHY_CONTRADICTION", res.flags)
        self.assertIsNone(res.latitude)
        self.assertIsNone(res.srid)

    def test_trace_explains_resolution_and_rejection_decisions(self) -> None:
        res_ok, trace_ok = self.resolver.resolve_with_trace({**self.base, "city_raw": "Immeuble BICEC Akwa"})
        self.assertEqual((res_ok.city, res_ok.neighborhood), ("Douala", "Akwa"))
        self.assertTrue(any(step.rule == "embedded_neighborhood" and "Akwa" in step.candidates for step in trace_ok))

        res_bad, trace_bad = self.resolver.resolve_with_trace({**self.base, "city_raw": "Bopda Hervé"})
        self.assertIsNone(res_bad.city)
        self.assertIn("UNREGISTERED_CITY", res_bad.flags)
        self.assertTrue(any(step.outcome == "rejected_unregistered_city" for step in trace_bad))

        # Compatibilité stricte de la façade normalize_event_location()
        facade = normalize_event_location({**self.base, "city_raw": "Koutaba"})
        self.assertEqual((facade.city, facade.region, facade.location_precision), ("Koutaba", "Ouest", "CITY"))


if __name__ == "__main__":
    unittest.main()
