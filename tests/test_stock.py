from tests import CupCase


class StockTests(CupCase):
    def test_exact_physical_marker_and_series(self):
        found = self.call("stock.cup", {"cup": "CUP-ALPHA"})
        self.assertEqual(found["physical_mark"], "MARK-ALPHA")
        self.assertFalse(found["requires_recheck"])
        self.assertEqual(found["finish"], "matte")

    def test_old_color_chart_inventory_not_reused(self):
        next_ = self.chart()
        self.assertEqual(next_["prior_stock_requires_recheck"], 4)
        result = self.rank()
        self.assertFalse(result["candidates"])
        self.assertEqual(result["exclusion_counts"]["obsolete_chart"], 4)
        counts = self.call("stock.totals", {"family": "GLAZE-PALE"})
        self.assertEqual(counts["stock_states"]["needs_recheck"], 4)

    def test_catalogue_rejects_old_revision_and_wrong_physical_witness(self):
        self.chart()
        form = self.figures(cup="CUP-MEASURED", revision=1, physical_mark="MARK-MEASURED")
        self.deny("stock.add", form, "glaze_obsolete", "operator")
        wrong = self.figures(cup="CUP-ALPHA", physical_mark="MARK-WRONG", chart_ref="CHART-PALE-2")
        self.deny("stock.recheck", wrong, "physical_mark")
        valid = self.call("stock.recheck", {**wrong, "physical_mark": "MARK-ALPHA"})
        self.assertEqual(valid["glaze_revision"], 2)
        self.assertEqual(self.rank()["candidates"][0]["cup"], "CUP-ALPHA")

    def test_quarantined_unit_is_excluded_from_nearest_search(self):
        result = self.call("stock.quarantine", {"cup": "CUP-ALPHA", "reason": "实物釉带有裂纹"}, "operator")
        self.assertEqual(result["status"], "quarantine")
        optimum = self.rank()["candidates"]
        self.assertEqual([item["cup"] for item in optimum], ["CUP-BETA"])
        complete = self.call("stock.journal", {"cup": "CUP-ALPHA"})
        self.assertEqual(complete["events"][0]["action"], "quarantine")

    def test_cannot_remeasure_or_isolate_reserved_cup(self):
        self.rank()
        self.hold()
        form = self.figures(cup="CUP-ALPHA", physical_mark="MARK-ALPHA", chart_ref="CHART-PALE-1")
        self.deny("stock.recheck", form, "cup_in_use")
        self.deny("stock.quarantine", {"cup": "CUP-ALPHA", "reason": "拟登记磨损印迹"}, "cup_in_use")

    def test_registration_records_new_ceramic_marker_and_measurements(self):
        self.call("stock.family", {"family": "GLAZE-SAND", "label": "沙白染釉新样带", "chart_ref": "CHART-SAND-A"})
        receipt = self.figures(cup="CUP-SAND", family="GLAZE-SAND", revision=1, physical_mark="MARK-SAND")
        added = self.call("stock.add", receipt, "operator")
        self.assertEqual(added["glaze_revision"], 1)
        self.assertEqual(self.call("stock.journal", {"cup": "CUP-SAND"})["events"][0]["note"], "MARK-SAND")
