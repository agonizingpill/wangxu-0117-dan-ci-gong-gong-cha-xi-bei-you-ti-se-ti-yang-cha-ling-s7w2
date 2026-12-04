from tests import CupCase


class ColorTests(CupCase):
    def test_delta_e_prefers_exact_color_and_dimensions(self):
        result = self.rank()
        first, second = result["candidates"]
        self.assertEqual(first["cup"], "CUP-ALPHA")
        self.assertEqual(first["delta_e"], 0)
        self.assertGreater(second["delta_e"], 1)
        self.assertEqual(second["height_delta"], 2)

    def test_identical_rgb_like_measures_do_not_bypass_finish_and_family(self):
        request = {"setting": "TABLE-FRONT", "vacancy": "SLOT-L"}
        shiny = self.call("match.item", {**request, "cup": "CUP-SHINY"})
        foreign = self.call("match.item", {**request, "cup": "CUP-OTHER"})
        self.assertEqual(shiny["delta_e"], 0)
        self.assertIn("surface_finish", shiny["exclusions"])
        self.assertEqual(foreign["delta_e"], 0)
        self.assertIn("glaze_family", foreign["exclusions"])

    def test_explicit_shortlist_limit_preserves_provenance(self):
        result = self.rank(limit=1)
        self.assertEqual(len(result["candidates"]), 1)
        cause = self.call("match.verify", {"snapshot": result["snapshot"]})
        self.assertTrue(cause["matches_measurements"])
        self.assertEqual(cause["candidate_count"], 1)

    def test_current_results_filter_out_competing_hold(self):
        self.rank()
        self.rank("QUERY-OTHER", "SLOT-R")
        self.hold()
        revised = self.call("match.view", {"snapshot": "QUERY-OTHER"})
        self.assertEqual(revised["original_candidates"], 2)
        self.assertEqual([row["cup"] for row in revised["current_candidates"]], ["CUP-BETA"])

    def test_remeasurement_prevents_accepting_prior_rank_geometry(self):
        self.rank()
        form = self.figures(cup="CUP-ALPHA", physical_mark="MARK-ALPHA", chart_ref="CHART-PALE-1")
        self.call("stock.recheck", {**form, "lightness": 81.4})
        self.deny("hold.reserve", {"snapshot": "QUERY-FIRST", "hold": "HOLD-OLD", "cup": "CUP-ALPHA", "seconds": 400},
                  "candidate_remeasured", "operator")
        valid = self.rank("QUERY-NOW")
        self.assertGreater(valid["candidates"][0]["distance"], 0)

    def test_explicit_preview_deduplicates_positions(self):
        request = {"setting": "TABLE-FRONT", "vacancy": "SLOT-L", "cups": ["CUP-DARK", "CUP-ALPHA", "CUP-DARK"]}
        rows = self.call("match.preview", request, "operator")["reviewed"]
        self.assertEqual([row["cup"] for row in rows], ["CUP-ALPHA", "CUP-DARK"])
        self.assertIn("color_band", rows[-1]["exclusions"])

    def test_equal_distance_different_lab_provenance_is_stale(self):
        record = self.figures(cup="CUP-ALPHA", physical_mark="MARK-ALPHA", chart_ref="CHART-PALE-1")
        self.call("stock.recheck", {**record, "lightness": 81})
        start = self.rank()
        mark = next(row for row in start["candidates"] if row["cup"] == "CUP-ALPHA")
        self.call("stock.recheck", {**record, "lightness": 79})
        point = self.call("match.item", {"setting": "TABLE-FRONT", "vacancy": "SLOT-L", "cup": "CUP-ALPHA"})
        self.assertEqual(point["distance"], mark["distance"])
        self.assertNotEqual(point["measurement_fingerprint"], mark["measurement_fingerprint"])
        form = {"snapshot": "QUERY-FIRST", "hold": "HOLD-STALE", "cup": "CUP-ALPHA", "seconds": 300}
        self.deny("hold.reserve", form, "candidate_remeasured", "operator")
