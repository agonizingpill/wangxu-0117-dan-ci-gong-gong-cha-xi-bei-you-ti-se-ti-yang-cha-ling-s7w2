import json
import subprocess
import sys

from tests import CupCase


class CustodyConsoleTests(CupCase):
    def test_cli_reads_committed_ceramic_issued_receipt(self):
        self.finish()
        command = [sys.executable, "-m", "app", "--database", str(self.path), "call",
                   "release.view", "--body", '{"release":"SIGNED-FIRST"}']
        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        content = json.loads(result.stdout)
        self.assertEqual(content["state"], "collected")
        self.assertEqual(content["proof"]["counter_receipt"], "CHECK-FIRST")

    def test_same_console_excludes_checked_out_candidate_on_another_slot(self):
        self.finish()
        command = [sys.executable, "-m", "app", "--database", str(self.path), "call", "match.rank",
                   "--body", '{"vacancy":"SLOT-R","setting":"TABLE-FRONT","snapshot":"QUERY-CLI"}']
        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        choices = json.loads(result.stdout)
        self.assertEqual([row["cup"] for row in choices["candidates"]], ["CUP-BETA"])
        self.assertEqual(choices["exclusion_counts"]["physical_state"], 1)
