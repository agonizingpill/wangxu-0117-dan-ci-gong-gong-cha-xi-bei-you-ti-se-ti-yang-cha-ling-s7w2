from tests import CupCase


class VacancyTests(CupCase):
    def tune(self, **extra):
        return self.figures(setting="TABLE-FRONT", vacancy="SLOT-L", expected_revision=1, delta_limit=3,
                            height_limit=3, note="重查展示样杯高度", **extra)

    def test_add_independent_display_slot_and_revision_trace(self):
        place = self.call("tea.setting", {"setting": "TABLE-NEW", "label": "第二展台陈列"})
        body = self.figures(setting=place["code"], vacancy="SLOT-TOP", delta_limit=2,
                            height_limit=3, intake_ref="INTAKE-TOP", note="登记一项陈列空位")
        chosen = self.call("tea.vacancy", body, "operator")
        self.assertEqual(chosen["revision"], 1)
        journal = self.call("tea.journal", {"setting": place["code"], "vacancy": "SLOT-TOP"})
        self.assertFalse(journal["occupied"])
        self.assertEqual(journal["history"][0]["note"], body["note"])

    def test_revised_dimensions_invalidate_waiting_candidate(self):
        self.rank()
        self.call("tea.revise", {**self.tune(), "height_mm": 70})
        self.deny("match.view", {"snapshot": "QUERY-FIRST"}, "vacancy_stale")
        trace = self.call("tea.versions", {"setting": "TABLE-FRONT", "vacancy": "SLOT-L",
                                          "vacancy_revision": 1, "glaze_revision": 1})
        self.assertTrue(trace["vacancy_changed"])
        self.assertFalse(trace["glaze_changed"])

    def test_old_slot_revision_cannot_override_new_record(self):
        body = {**self.tune(), "height_mm": 72}
        self.call("tea.revise", body)
        self.deny("tea.revise", {**body, "height_mm": 74}, "vacancy_stale")
        trace = self.call("tea.journal", {"setting": "TABLE-FRONT", "vacancy": "SLOT-L"})
        self.assertEqual([row["revision"] for row in trace["history"]], [1, 2])

    def test_occupied_slot_requires_actual_return_before_relabel(self):
        self.finish()
        self.deny("tea.revise", {**self.tune(), "height_mm": 70}, "vacancy_filled")
        receipt = {"hold": "HOLD-FIRST", "cup_mark": "MARK-ALPHA", "condition": "intact", "return_receipt": "CUP-BACK"}
        self.call("release.return", receipt, "operator")
        result = self.call("tea.revise", {**self.tune(), "height_mm": 70})
        self.assertEqual(result["revision"], 2)

    def test_active_and_unfulfilled_totals_reflect_collected_only(self):
        self.rank()
        self.hold()
        before = self.call("tea.status", {"setting": "TABLE-FRONT"})
        self.assertEqual(before["fulfilled"], 0)
        self.witness()
        self.sign()
        after = self.call("tea.status", {"setting": "TABLE-FRONT"})
        self.assertEqual(after["fulfilled"], 1)
        self.assertEqual(after["needs_cup"], 1)
        self.assertEqual(self.call("tea.chart_coverage", {"setting": "TABLE-FRONT"})["families"]["GLAZE-PALE"]["filled"], 1)

    def test_noop_edit_preserves_retrieval_snapshot(self):
        initial = self.rank()
        self.deny("tea.revise", self.tune(), "vacancy_same")
        lookup = self.call("match.view", {"snapshot": initial["snapshot"]})
        self.assertEqual(len(lookup["current_candidates"]), 2)
