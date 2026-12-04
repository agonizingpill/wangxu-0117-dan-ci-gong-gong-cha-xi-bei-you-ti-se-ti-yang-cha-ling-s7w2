from concurrent.futures import ThreadPoolExecutor

from runtime.errors import BusinessError
from tests import CupCase


class CounterConcurrencyTests(CupCase):
    def test_two_simultaneous_reservations_share_one_physical_registry(self):
        self.rank()
        self.rank("QUERY-RIGHT", "SLOT-R")

        def book(label):
            try:
                preserved = self.hold(f"HOLD-{label}", snapshot=label)
                return preserved["state"]
            except BusinessError as reject:
                return reject.code

        with ThreadPoolExecutor(max_workers=2) as child:
            observed = list(child.map(book, ("QUERY-FIRST", "QUERY-RIGHT")))
        self.assertCountEqual(observed, ["reserved", "already_held"])
        report = self.call("hold.active", {"setting": "TABLE-FRONT"})
        self.assertEqual(len(report["active"]), 1)
