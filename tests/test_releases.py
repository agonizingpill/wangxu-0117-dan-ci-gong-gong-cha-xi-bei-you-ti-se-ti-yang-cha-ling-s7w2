from tests import CupCase


class ReleaseTests(CupCase):
    def test_same_cup_current_chart_and_labeled_vacancy_in_receipt(self):
        signed = self.finish()
        proof = signed["proof"]
        self.assertEqual((proof["cup"], proof["chart_ref"], proof["vacancy"]), ("CUP-ALPHA", "CHART-PALE-1", "SLOT-L"))
        audit = self.call("release.counter_audit", {"setting": "TABLE-FRONT"})
        self.assertTrue(audit["all_reconciled"])
        self.assertEqual(audit["checks"][0]["state"], "collected")

    def test_release_without_physical_witness_is_rejected(self):
        self.rank()
        self.hold()
        wrong = {"hold": "HOLD-FIRST", "release": "SIGNED-FIRST", "counter_receipt": "CHECK-FIRST"}
        self.deny("release.sign", wrong, "counter_missing")
        self.witness()
        self.deny("release.sign", {**wrong, "counter_receipt": "CHECK-WRONG"}, "counter_mismatch")
        self.assertEqual(self.sign()["proof"]["counter_receipt"], "CHECK-FIRST")

    def test_reviewer_cannot_sign_own_stock_reservation(self):
        self.rank()
        self.hold(role="admin")
        self.witness()
        request = {"hold": "HOLD-FIRST", "release": "SIGNED-FIRST", "counter_receipt": "CHECK-FIRST"}
        self.deny("release.sign", request, "signer_conflict")

    def test_revision_invalidation_blocks_currently_waiting_demonstration(self):
        self.rank()
        self.hold()
        self.witness()
        self.chart()
        form = {"hold": "HOLD-FIRST", "release": "SIGNED-FIRST", "counter_receipt": "CHECK-FIRST"}
        self.deny("release.sign", form, "glaze_obsolete")
        self.assertEqual(self.call("hold.view", {"hold": "HOLD-FIRST"})["state"], "reserved")

    def test_damaged_actual_return_quarantined_and_trace_checks_mark(self):
        issued = self.finish()
        returning = {"hold": "HOLD-FIRST", "cup_mark": "MARK-ALPHA", "condition": "damaged", "return_receipt": "RETURN-DAMAGE"}
        self.deny("release.return", {**returning, "cup_mark": "MARK-WRONG"}, "physical_mark", "operator")
        returned = self.call("release.return", returning, "operator")
        self.assertEqual(returned["status"], "quarantine")
        archive = self.call("release.view", {"release": issued["code"]})
        self.assertEqual(archive["return_evidence"]["condition"], "damaged")
        after = self.rank("QUERY-AFTER")
        self.assertNotIn("CUP-ALPHA", [item["cup"] for item in after["candidates"]])

    def test_retired_chart_remains_historical_while_cup_checked_out(self):
        signed = self.finish()
        self.chart()
        report = self.call("release.chart", {"release": signed["code"]})
        self.assertFalse(report["same_chart"])
        outdated = self.call("release.obsolete", {"family": "GLAZE-PALE"})
        self.assertEqual(outdated["obsolete_checked_out"], ["CUP-ALPHA"])
        check = self.call("release.mark", {"release": signed["code"], "physical_mark": "MARK-ALPHA"})
        self.assertTrue(check["expected_shortlist"])
        self.assertTrue(check["evidence_digest_matches"])
