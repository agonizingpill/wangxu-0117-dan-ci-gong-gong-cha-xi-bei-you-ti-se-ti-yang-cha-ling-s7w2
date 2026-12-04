"""Color-index rebuild, cutover equivalence, generation fencing and recovery."""
import json
import subprocess
import sys

from domain import commands as domain_commands
from domain import index as color_index
from runtime import dispatch, storage
from tests import CupCase


class IndexEquivalenceTests(CupCase):
    def rebuild(self, family="GLAZE-PALE", **extra):
        return self.call("index.rebuild", {"family": family, **extra}, "operator")

    def test_indexed_candidates_equal_exhaustive_cup_by_cup(self):
        stock_rank = self.rank("RANK-STOCK", limit=30)
        self.assertEqual(stock_rank["search_mode"], "stock")
        built = self.rebuild()
        self.assertTrue(built["ready"])
        self.assertEqual(built["state"], "ready")

        indexed = self.rank("RANK-INDEX", limit=30)
        self.assertEqual(indexed["search_mode"], "index")
        self.assertTrue(indexed["index_ready"])
        self.assertEqual(
            [row["cup"] for row in indexed["candidates"]],
            [row["cup"] for row in stock_rank["candidates"]],
        )
        self.assertEqual(indexed["candidates"], stock_rank["candidates"])

        report = self.call("index.status", {"family": "GLAZE-PALE"})
        self.assertTrue(report["active"])
        self.assertEqual(report["mode"], "index")
        self.assertEqual(report["entry_count"], 4)

    def test_index_narrowing_matches_exhaustive_over_dense_inventory(self):
        for i in range(24):
            body = self.figures(
                cup=f"CUP-IDX-{i:02d}", physical_mark=f"MARK-IDX-{i:02d}", revision=1,
                lightness=round(80 + ((i % 7) - 3) * 1.5, 3),
                a_axis=round(0.1 + ((i % 5) - 2) * 0.8, 3),
                b_axis=round(4 + ((i // 5) - 2) * 1.2, 3),
                height_mm=65 + (i % 4 - 1) * 2,
                finish="gloss" if i % 6 == 0 else "matte",
            )
            self.call("stock.add", body, "operator")

        stock_rank = self.rank("RANK-DENSE-STOCK", limit=30)
        self.rebuild(batch_size=7)
        indexed = self.rank("RANK-DENSE-INDEX", limit=30)

        self.assertEqual(indexed["search_mode"], "index")
        self.assertEqual(
            [row["cup"] for row in indexed["candidates"]],
            [row["cup"] for row in stock_rank["candidates"]],
        )
        self.assertEqual(indexed["candidates"], stock_rank["candidates"])
        # The index actually narrowed the comparison range: the box prefilter saw
        # only a subset of the family inventory before exact explanation.
        with storage.transaction(self.path, write=False) as conn:
            scanned = conn.execute(
                "SELECT count(*) AS n FROM glaze_index_entries WHERE family='GLAZE-PALE' AND revision=1"
            ).fetchone()["n"]
        self.assertEqual(scanned, 28)


class IndexLifecycleTests(CupCase):
    def rebuild(self, **extra):
        return self.call("index.rebuild", {"family": "GLAZE-PALE", **extra}, "operator")

    def test_chart_change_starts_generation_but_queries_stay_on_stock_until_ready(self):
        changed = self.chart()
        self.assertEqual(changed["revision"], 2)
        self.assertEqual(changed["index_build"]["state"], "building")
        self.assertEqual(changed["index_build"]["revision"], 2)

        status = self.call("index.status", {"family": "GLAZE-PALE"})
        self.assertEqual(status["current_revision"], 2)
        self.assertEqual(status["state"], "building")
        self.assertEqual(status["mode"], "stock")
        self.assertFalse(status["active"])

        # The stock path keeps serving the old inventory with obsolete-chart reasons.
        ranked = self.rank("RANK-AFTER-CHART")
        self.assertEqual(ranked["search_mode"], "stock")
        self.assertEqual(ranked["candidates"], [])
        self.assertEqual(ranked["exclusion_counts"]["obsolete_chart"], 4)

    def test_batched_rebuild_resumes_from_checkpoint_and_never_duplicates(self):
        first = self.rebuild(batch_size=2, max_batches=1)
        self.assertFalse(first["complete"])
        self.assertEqual(first["state"], "building")
        self.assertEqual(first["cursor"], "CUP-BETA")
        self.assertEqual(first["scanned_count"], 2)

        second = self.rebuild(batch_size=2, max_batches=1)
        self.assertEqual(second["cursor"], "CUP-SHINY")
        self.assertFalse(second["complete"])

        done = self.rebuild(batch_size=2)
        self.assertTrue(done["complete"])
        self.assertEqual(done["state"], "ready")
        self.assertTrue(done["published"])

        with storage.transaction(self.path, write=False) as conn:
            rows = conn.execute(
                "SELECT count(*) AS n, count(DISTINCT cup) AS cups "
                "FROM glaze_index_entries WHERE family='GLAZE-PALE' AND revision=1"
            ).fetchone()
            builds = conn.execute(
                "SELECT state,cursor_cup,entry_count FROM glaze_index_builds "
                "WHERE family='GLAZE-PALE' AND revision=1"
            ).fetchone()
        self.assertEqual(rows["n"], 4)
        self.assertEqual(rows["cups"], 4)
        self.assertEqual(builds["state"], "ready")
        self.assertEqual(builds["entry_count"], 4)

        # Retrying a finished rebuild is idempotent: no duplicate collected rows.
        again = self.rebuild()
        self.assertTrue(again["ready"])
        with storage.transaction(self.path, write=False) as conn:
            count = conn.execute(
                "SELECT count(*) AS n FROM glaze_index_entries WHERE family='GLAZE-PALE' AND revision=1"
            ).fetchone()["n"]
        self.assertEqual(count, 4)

    def test_module_batch_api_resumes_after_interruption_between_commits(self):
        with storage.transaction(self.path) as conn:
            first = color_index.rebuild_batch(conn, "GLAZE-PALE", 1, batch_size=2)
        self.assertEqual(first["cursor"], "CUP-BETA")
        self.assertFalse(first["complete"])

        # A new process/worker retry opens a fresh transaction and resumes.
        with storage.transaction(self.path) as conn:
            second = color_index.rebuild_batch(conn, "GLAZE-PALE", 1, batch_size=2)
        self.assertEqual(second["cursor"], "CUP-SHINY")
        self.assertFalse(second["complete"])

        with storage.transaction(self.path) as conn:
            final = color_index.rebuild_batch(conn, "GLAZE-PALE", 1, batch_size=2)
        self.assertEqual(final["state"], "ready")
        self.assertTrue(final["published"])

        with storage.transaction(self.path, write=False) as conn:
            count = conn.execute(
                "SELECT count(*) AS n FROM glaze_index_entries "
                "WHERE family='GLAZE-PALE' AND revision=1"
            ).fetchone()["n"]
        self.assertEqual(count, 4)

    def test_rechart_mid_rebuild_keeps_previous_generation_offline(self):
        partial = self.rebuild(batch_size=2, max_batches=1)
        self.assertEqual(partial["state"], "building")

        # A second card change before the first generation finishes.
        self.chart()  # revision 1 -> 2, fencing the revision-1 build

        status = self.call("index.status", {"family": "GLAZE-PALE"})
        self.assertEqual(status["current_revision"], 2)
        self.assertEqual(status["mode"], "stock")
        self.assertEqual(status["build"]["revision"], 2)
        self.assertEqual(status["build"]["state"], "building")
        old = next(build for build in status["builds"] if build["revision"] == 1)
        self.assertEqual(old["state"], "superseded")
        self.assertIsNotNone(old["finished_at"])

        # Finishing (or retrying) the previous generation must not publish it.
        stale = self.call("index.rebuild", {"family": "GLAZE-PALE", "revision": 1}, "operator")
        self.assertEqual(stale["state"], "superseded")
        self.assertFalse(stale["published"])
        self.assertFalse(stale["ready"])

        with storage.transaction(self.path, write=False) as conn:
            active = color_index.active_build(conn, "GLAZE-PALE")
            old_ready = conn.execute(
                "SELECT state FROM glaze_index_builds WHERE family='GLAZE-PALE' AND revision=1"
            ).fetchone()["state"]
        self.assertIsNone(active)
        self.assertEqual(old_ready, "superseded")

        # The current card's generation catches up and only then cuts over.
        current = self.rebuild()
        self.assertEqual(current["revision"], 2)
        self.assertEqual(current["state"], "ready")
        switched = self.rank("RANK-CUT-OVER")
        self.assertEqual(switched["search_mode"], "index")
        self.assertEqual(switched["candidates"], [])

        # Counter recheck against the new card is collected (write-through) and
        # immediately participates in index-backed ranking.
        form = self.figures(cup="CUP-ALPHA", physical_mark="MARK-ALPHA", chart_ref="CHART-PALE-2")
        rechecked = self.call("stock.recheck", form, "admin")
        self.assertEqual(rechecked["glaze_revision"], 2)
        ranked = self.rank("RANK-RECHECKED")
        self.assertEqual([row["cup"] for row in ranked["candidates"]], ["CUP-ALPHA"])
        self.assertEqual(ranked["candidates"][0]["delta_e"], 0.0)

    def test_registrations_and_rechecks_during_rebuild_are_all_collected(self):
        partial = self.rebuild(batch_size=2, max_batches=1)
        self.assertEqual(partial["cursor"], "CUP-BETA")

        # A brand-new cup whose code sorts BEFORE the checkpoint cursor...
        self.call("stock.add", self.figures(
            cup="CUP-AAA-NEW", physical_mark="MARK-AAA-NEW", revision=1,
        ), "operator")
        # ...and a re-measurement of an already swept cup with changed geometry.
        self.call("stock.recheck", self.figures(
            cup="CUP-ALPHA", physical_mark="MARK-ALPHA", chart_ref="CHART-PALE-1",
            lightness=80.5,
        ), "admin")

        done = self.rebuild()
        self.assertTrue(done["ready"])
        self.assertEqual(done["entry_count"], 5)

        ranked = self.rank("RANK-CHANGES")
        self.assertEqual(ranked["search_mode"], "index")
        cups = [row["cup"] for row in ranked["candidates"]]
        # CUP-AAA-NEW is an exact goal match; rechecked ALPHA is now 0.5 away.
        self.assertEqual(cups[0], "CUP-AAA-NEW")
        alpha = next(row for row in ranked["candidates"] if row["cup"] == "CUP-ALPHA")
        self.assertEqual(alpha["delta_e"], 0.5)
        self.assertIn("CUP-AAA-NEW", cups)

    def test_worker_once_sweeps_due_holds_and_advances_index(self):
        self.rank()
        self.hold()
        with storage.transaction(self.path) as conn:
            conn.execute("UPDATE cup_holds SET expires_at=1 WHERE code='HOLD-FIRST'")
            color_index.ensure_build(conn, "GLAZE-PALE", 1, batch_size=2)

        with storage.transaction(self.path) as conn:
            tick = domain_commands.worker_once(conn)
        self.assertEqual(tick["expired_holds"], 1)
        self.assertEqual(tick["index"]["batches"][0]["cursor"], "CUP-BETA")

        with storage.transaction(self.path, write=False) as conn:
            hold_state = conn.execute(
                "SELECT state FROM cup_holds WHERE code='HOLD-FIRST'"
            ).fetchone()["state"]
            build_state = conn.execute(
                "SELECT state FROM glaze_index_builds WHERE family='GLAZE-PALE' AND revision=1"
            ).fetchone()["state"]
        self.assertEqual(hold_state, "expired")
        self.assertEqual(build_state, "building")

        for _ in range(3):
            with storage.transaction(self.path) as conn:
                domain_commands.worker_once(conn)
        status = self.call("index.status", {"family": "GLAZE-PALE"})
        self.assertTrue(status["active"])

        # The expired qualified cup is immediately back in the candidate pool.
        after = self.rank("RANK-AFTER-SWEEP")
        self.assertEqual(after["candidates"][0]["cup"], "CUP-ALPHA")
        renewed = self.hold("HOLD-AGAIN", cup="CUP-ALPHA", snapshot="RANK-AFTER-SWEEP")
        self.assertEqual(renewed["state"], "reserved")


class ExpiredHoldSweepTests(CupCase):
    def test_sweep_command_restores_expired_cup_to_candidacy(self):
        self.rank()
        self.hold()
        with storage.transaction(self.path) as conn:
            conn.execute("UPDATE cup_holds SET expires_at=1 WHERE code='HOLD-FIRST'")

        swept = self.call("hold.sweep", {}, "operator")
        self.assertEqual(swept["expired"], 1)
        self.assertEqual(swept["cups"], ["CUP-ALPHA"])

        with storage.transaction(self.path, write=False) as conn:
            state = conn.execute(
                "SELECT state FROM cup_holds WHERE code='HOLD-FIRST'"
            ).fetchone()["state"]
        self.assertEqual(state, "expired")

        ranked = self.rank("RANK-RESTORED")
        self.assertEqual(ranked["candidates"][0]["cup"], "CUP-ALPHA")
        self.assertEqual(self.call("hold.available", {"cup": "CUP-ALPHA"}, "viewer")["available"], True)

    def test_viewer_cannot_run_index_rebuild_or_hold_sweep(self):
        commands = dispatch.list_for("viewer")
        self.assertIn("index.status", commands)
        self.assertNotIn("index.rebuild", commands)
        self.assertNotIn("hold.sweep", commands)
        operators = dispatch.list_for("operator")
        self.assertIn("index.rebuild", operators)
        self.assertIn("hold.sweep", operators)
        self.deny("index.rebuild", {"family": "GLAZE-PALE"}, "forbidden", "viewer")
        self.deny("hold.sweep", {}, "forbidden", "viewer")


class IndexDynamicStateTests(CupCase):
    def test_quarantine_and_hold_still_filter_live_under_index(self):
        self.rank("RANK-BEFORE")
        self.call("index.rebuild", {"family": "GLAZE-PALE"}, "operator")
        self.assertEqual(self.rank("RANK-READY")["search_mode"], "index")

        # Quarantine changes live stock state; the index only carries geometry and
        # the joined live row is what explain judges.
        self.call("stock.quarantine", {"cup": "CUP-ALPHA", "reason": "索引后发现裂纹"}, "operator")
        quarantined = self.rank("RANK-QUAR")
        self.assertEqual([row["cup"] for row in quarantined["candidates"]], ["CUP-BETA"])

        # A fresh live hold is evaluated against current hold state as well.
        self.rank("RANK-FOR-HOLD", "SLOT-L")
        self.hold("HOLD-BETA", cup="CUP-BETA", snapshot="RANK-FOR-HOLD")
        held = self.rank("RANK-HELD")
        self.assertEqual(held["candidates"], [])
        self.assertEqual(held["search_mode"], "index")

    def test_rebuild_without_family_builds_every_family(self):
        outcome = self.call("index.rebuild", {}, "operator")
        self.assertCountEqual(outcome["families"], ["GLAZE-PALE", "GLAZE-INK"])
        status = self.call("index.status", {})
        self.assertEqual(status["active_indexes"], 2)
        self.assertEqual(status["modes"]["GLAZE-PALE"], "index")
        self.assertEqual(status["modes"]["GLAZE-INK"], "index")
        ranked = self.rank("RANK-ALL-FAMILIES", slot="SLOT-R")
        self.assertEqual(ranked["search_mode"], "index")
        self.assertEqual([row["cup"] for row in ranked["candidates"]], ["CUP-ALPHA", "CUP-BETA"])


class IndexConsoleTests(CupCase):
    def test_cli_status_rebuild_and_index_rank(self):
        def run(*args):
            command = [sys.executable, "-m", "app", "--database", str(self.path), *args]
            return subprocess.run(command, capture_output=True, text=True, timeout=20)

        status = run("call", "index.status", "--body", '{"family":"GLAZE-PALE"}')
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual(json.loads(status.stdout)["mode"], "stock")

        rebuilt = run("call", "index.rebuild", "--body", '{"family":"GLAZE-PALE"}', "--role", "operator")
        self.assertEqual(rebuilt.returncode, 0, rebuilt.stderr)
        self.assertTrue(json.loads(rebuilt.stdout)["ready"])

        ranked = run("call", "match.rank",
                      "--body", '{"setting":"TABLE-FRONT","vacancy":"SLOT-L","snapshot":"CLI-INDEX"}')
        self.assertEqual(ranked.returncode, 0, ranked.stderr)
        payload = json.loads(ranked.stdout)
        self.assertEqual(payload["search_mode"], "index")
        self.assertEqual([row["cup"] for row in payload["candidates"]], ["CUP-ALPHA", "CUP-BETA"])
