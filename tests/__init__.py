"""Load exact synthetic color compatibility cases for the display counter."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from domain.seed import seed
from runtime import dispatch, storage
from runtime.errors import BusinessError


class CupCase(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "tea.sqlite3"
        with storage.transaction(self.path) as conn:
            seed(conn)

    def call(self, operation, data, role="admin", request_key=None):
        return dispatch.invoke(operation, data, role, self.path, request_key)

    def deny(self, operation, data, reason, role="admin", request_key=None):
        with self.assertRaises(BusinessError) as fail:
            self.call(operation, data, role, request_key)
        self.assertEqual(fail.exception.code, reason)

    def rank(self, snapshot="QUERY-FIRST", slot="SLOT-L", **extra):
        return self.call("match.rank", {"setting": "TABLE-FRONT", "vacancy": slot, "snapshot": snapshot, **extra})

    def hold(self, key="HOLD-FIRST", cup="CUP-ALPHA", snapshot="QUERY-FIRST", role="operator"):
        return self.call("hold.reserve", {"snapshot": snapshot, "hold": key, "cup": cup, "seconds": 500}, role)

    def witness(self, key="HOLD-FIRST", mark="MARK-ALPHA", **extra):
        form = {"hold": key, "cup_mark": mark, "receipt": "CHECK-FIRST", "glaze_revision": 1,
                "note": "实体杯底色号符合要求", **extra}
        return self.call("hold.attest", form, "operator")

    def sign(self, hold="HOLD-FIRST", certificate="SIGNED-FIRST", proof="CHECK-FIRST"):
        return self.call("release.sign", {"hold": hold, "release": certificate, "counter_receipt": proof})

    def finish(self):
        self.rank()
        self.hold()
        self.witness()
        return self.sign()

    def figures(self, **extra):
        return {"family": "GLAZE-PALE", "lightness": 80, "a_axis": .1, "b_axis": 4,
                "height_mm": 65, "finish": "matte", **extra}

    def chart(self):
        return self.call("stock.chart", {"family": "GLAZE-PALE", "expected_revision": 1, "chart_ref": "CHART-PALE-2"})
