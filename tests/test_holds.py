from runtime import storage
from tests import CupCase


class HoldTests(CupCase):
    def test_single_physical_cup_across_two_display_vacancies(self):
        self.rank()
        self.rank("QUERY-SECOND", "SLOT-R")
        self.hold()
        body = {"hold": "HOLD-COMPETING", "snapshot": "QUERY-SECOND", "cup": "CUP-ALPHA", "seconds": 600}
        self.deny("hold.reserve", body, "already_held", "operator")
        self.assertFalse(self.call("hold.available", {"cup": "CUP-ALPHA"})["available"])

    def test_vacancy_can_only_hold_one_current_sample(self):
        self.rank()
        self.hold()
        body = {"hold": "HOLD-COMPETING", "snapshot": "QUERY-FIRST", "cup": "CUP-BETA", "seconds": 600}
        self.deny("hold.reserve", body, "vacancy_held", "operator")
        active = self.call("hold.active", {"setting": "TABLE-FRONT"})
        self.assertEqual([entry["cup"] for entry in active["active"]], ["CUP-ALPHA"])

    def test_expired_reservation_releases_unique_stock(self):
        self.rank()
        self.hold()
        with storage.transaction(self.path) as conn:
            conn.execute("UPDATE cup_holds SET expires_at=1 WHERE code='HOLD-FIRST'")
        state = self.call("hold.view", {"hold": "HOLD-FIRST"}, "viewer")
        self.assertEqual(state["state"], "expired")
        competing = self.hold("HOLD-SECOND")
        self.assertEqual(competing["state"], "reserved")
        old = self.call("hold.journal", {"cup": "CUP-ALPHA"})
        self.assertEqual({h["state"] for h in old["holds"]}, {"expired", "reserved"})

    def test_witness_requires_current_physical_mark_and_glaze(self):
        self.rank()
        self.hold()
        data = {"hold": "HOLD-FIRST", "cup_mark": "MARK-WRONG", "glaze_revision": 1,
                "receipt": "COUNTER-WRONG", "note": "验错的样杯底印"}
        self.deny("hold.attest", data, "counter_mismatch", "operator")
        valid = self.witness()
        compared = self.call("hold.verify_witness", {"hold": "HOLD-FIRST"})
        self.assertEqual(compared["witness"], valid["witness"])
        self.assertTrue(compared["ready_for_supervisor"])

    def test_lease_extension_requires_compare_and_set(self):
        self.rank()
        initial = self.hold()
        terms = {"hold": "HOLD-FIRST", "expected_expiry": initial["expires_at"], "additional_seconds": 30}
        fixed = self.call("hold.extend", terms, "operator")
        self.assertEqual(fixed["expires_at"], initial["expires_at"] + 30)
        self.deny("hold.extend", terms, "lease_stale", "operator")

    def test_cancellation_releases_without_return_evidence(self):
        self.rank()
        self.hold()
        current = self.call("hold.cancel", {"hold": "HOLD-FIRST"}, "operator")
        self.assertEqual(current["state"], "cancelled")
        self.assertTrue(self.call("hold.available", {"cup": "CUP-ALPHA"})["available"])
        self.deny("release.return", {"hold": "HOLD-FIRST"}, "return_not_collected", "operator")
