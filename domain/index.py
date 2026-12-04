"""Derived same-glaze color index with generation fencing and resumable rebuilds.

The index only narrows the comparison range: its bounding box is a *necessary*
condition for every eligible cup (Euclidean ``delta_e`` within the limit implies
each axis difference is within that limit), so the exact ``matching.explain``
pass over the indexed rows yields the same candidates as scanning the whole
family stock.

Each chart revision gets one build generation.  A generation is published
(``ready``) only after its checkpoint sweep finishes *and* its revision is still
the family's current chart.  A chart change while a build is in flight marks the
previous generation ``superseded``; it can never serve queries.  Batches commit
their cup-code checkpoint and upsert entries, so an interrupted rebuild resumes
from the last collected cup and a retry never duplicates a row.
"""
import math

from runtime.errors import BusinessError

from domain.inputs import clock, number, ref

# Coarse quantization used for the visible color-cell coverage of an index.
CELL_WIDTH = 2.0
# Widening applied to bounding-box bounds so floating-point rounding can never
# drop a boundary cup from the prefilter superset.
BOX_EPSILON = 1e-6
DEFAULT_BATCH = 200
MAX_BATCH = 1000


def cell(value):
    return math.floor(float(value) / CELL_WIDTH)


def family_row(conn, family):
    row = conn.execute("SELECT * FROM glaze_families WHERE code=?", (family,)).fetchone()
    if row is None:
        raise BusinessError("Glaze family not found in display stock", 404, code="family_missing")
    return dict(row)


def head_revision(conn, family):
    row = conn.execute(
        "SELECT revision FROM glaze_editions WHERE family=? ORDER BY revision DESC LIMIT 1",
        (family,),
    ).fetchone()
    if row is None:
        raise BusinessError("This glaze family has no measured color chart", code="chart_missing")
    return row["revision"]


def get_build(conn, family, revision):
    row = conn.execute(
        "SELECT * FROM glaze_index_builds WHERE family=? AND revision=?", (family, revision),
    ).fetchone()
    return dict(row) if row is not None else None


def current_build(conn, family):
    return get_build(conn, family, head_revision(conn, family))


def upsert_entry(conn, cup, revision=None, now=None):
    """Insert or refresh one indexed cup row (idempotent by generation+cup)."""
    now = clock(conn) if now is None else now
    generation = cup["glaze_revision"] if revision is None else revision
    conn.execute(
        "INSERT INTO glaze_index_entries("
        "family,revision,cup,finish,lightness,a_axis,b_axis,height_mm,"
        "cell_light,cell_a_axis,cell_b_axis,built_revision,indexed_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(family,revision,cup) DO UPDATE SET "
        "finish=excluded.finish, lightness=excluded.lightness, a_axis=excluded.a_axis, "
        "b_axis=excluded.b_axis, height_mm=excluded.height_mm, "
        "cell_light=excluded.cell_light, cell_a_axis=excluded.cell_a_axis, "
        "cell_b_axis=excluded.cell_b_axis, built_revision=excluded.built_revision, "
        "indexed_at=excluded.indexed_at",
        (cup["family"], generation, cup["code"], cup["finish"], cup["lightness"],
         cup["a_axis"], cup["b_axis"], cup["height_mm"],
         cell(cup["lightness"]), cell(cup["a_axis"]), cell(cup["b_axis"]),
         generation, now),
    )


def record_cup(conn, cup):
    """Write-through hook for counter registration and remeasurement."""
    upsert_entry(conn, cup)


def reconcile(conn, family, revision, now=None):
    """Re-collect every cup currently measured against one chart generation."""
    now = clock(conn) if now is None else now
    rows = conn.execute(
        "SELECT * FROM spare_cups WHERE family=? AND glaze_revision=? ORDER BY code",
        (family, revision),
    ).fetchall()
    for row in rows:
        upsert_entry(conn, row, revision=revision, now=now)
    return len(rows)


def ensure_build(conn, family, revision=None, batch_size=DEFAULT_BATCH, now=None):
    family_row(conn, family)
    if revision is None:
        revision = head_revision(conn, family)
    now = clock(conn) if now is None else now
    build = get_build(conn, family, revision)
    if build is None:
        conn.execute(
            "INSERT INTO glaze_index_builds("
            "family,revision,state,cursor_cup,batch_size,scanned_count,entry_count,"
            "created_at,updated_at,finished_at,note) "
            "VALUES (?,?,'building',NULL,?,0,0,?,?,NULL,'')",
            (family, revision, batch_size, now, now),
        )
        build = get_build(conn, family, revision)
    return build


def on_chart_revised(conn, family, revision, now=None):
    """Open the rebuild generation for a new chart and fence older generations."""
    now = clock(conn) if now is None else now
    # Any in-flight generation for an older chart is superseded immediately;
    # even if its last batch finishes later it can never be published.
    conn.execute(
        "UPDATE glaze_index_builds SET state='superseded', finished_at=?, updated_at=?, "
        "note=? WHERE family=? AND state='building' AND revision<?",
        (now, now, f"superseded by chart revision {revision}", family, revision),
    )
    conn.execute(
        "INSERT INTO glaze_index_builds("
        "family,revision,state,cursor_cup,batch_size,scanned_count,entry_count,"
        "created_at,updated_at,finished_at,note) "
        "VALUES (?,?,'building',NULL,?,?,0,?,?,NULL,'')",
        (family, revision, DEFAULT_BATCH, now, now, now),
    )
    return get_build(conn, family, revision)


def _progress(build, **extra):
    result = {
        "family": build["family"],
        "revision": build["revision"],
        "state": build["state"],
        "cursor": build["cursor_cup"],
        "scanned_count": build["scanned_count"],
        "entry_count": build["entry_count"],
        "batch_size": build["batch_size"],
    }
    result.update(extra)
    return result


def rebuild_batch(conn, family, revision=None, *, batch_size=None, now=None):
    """Advance one resumable batch of a generation.

    The caller owns the transaction; the worker runs one batch per committed
    tick so the cup-code checkpoint survives an interrupted process.
    """
    now = clock(conn) if now is None else now
    build = ensure_build(conn, family, revision, batch_size=batch_size or DEFAULT_BATCH, now=now)
    revision = build["revision"]
    if batch_size is None:
        batch_size = build["batch_size"] or DEFAULT_BATCH
    batch_size = max(1, min(MAX_BATCH, int(batch_size)))

    if build["state"] == "superseded":
        return _progress(build, processed=0, complete=True, published=False,
                         reason="superseded_by_newer_chart")
    if build["state"] == "ready":
        reconciled = reconcile(conn, family, revision, now)
        entry_count = conn.execute(
            "SELECT count(*) FROM glaze_index_entries WHERE family=? AND revision=?",
            (family, revision),
        ).fetchone()[0]
        conn.execute(
            "UPDATE glaze_index_builds SET entry_count=?, updated_at=? WHERE family=? AND revision=?",
            (entry_count, now, family, revision),
        )
        refreshed = get_build(conn, family, revision)
        return _progress(refreshed, processed=0, complete=True, published=True, reconciled=reconciled)

    cursor = build["cursor_cup"] or ""
    rows = conn.execute(
        "SELECT * FROM spare_cups WHERE family=? AND glaze_revision=? AND code>? "
        "ORDER BY code LIMIT ?",
        (family, revision, cursor, batch_size),
    ).fetchall()

    last_cup = cursor or None
    for row in rows:
        upsert_entry(conn, row, revision=revision, now=now)
        last_cup = row["code"]
    scanned = build["scanned_count"] + len(rows)

    if rows:
        conn.execute(
            "UPDATE glaze_index_builds SET cursor_cup=?, scanned_count=?, batch_size=?, updated_at=? "
            "WHERE family=? AND revision=?",
            (last_cup, scanned, batch_size, now, family, revision),
        )

    exhausted = len(rows) < batch_size
    if not exhausted:
        refreshed = get_build(conn, family, revision)
        return _progress(refreshed, processed=len(rows), complete=False, published=False)

    # Sweep reached the end of the ordered cup range.  Re-collect the whole
    # generation to absorb registrations/rechecks that landed behind the cursor
    # while the batches were running ("改动都要收齐").
    reconciled = reconcile(conn, family, revision, now)
    entry_count = conn.execute(
        "SELECT count(*) FROM glaze_index_entries WHERE family=? AND revision=?",
        (family, revision),
    ).fetchone()[0]
    current = head_revision(conn, family)
    if current != revision:
        # A newer card arrived before publication: the previous generation stays offline.
        conn.execute(
            "UPDATE glaze_index_builds SET state='superseded', cursor_cup=?, scanned_count=?, "
            "entry_count=?, updated_at=?, finished_at=? WHERE family=? AND revision=?",
            (last_cup, scanned, entry_count, now, now, family, revision),
        )
        final_state = "superseded"
        published = False
    else:
        conn.execute(
            "UPDATE glaze_index_builds SET state='ready', cursor_cup=?, scanned_count=?, "
            "entry_count=?, updated_at=?, finished_at=? WHERE family=? AND revision=?",
            (last_cup, scanned, entry_count, now, now, family, revision),
        )
        final_state = "ready"
        published = True
    final = get_build(conn, family, revision)
    return _progress(final, processed=len(rows), complete=True, published=published,
                     reconciled=reconciled, entry_count=entry_count, state=final_state)


def rebuild_to_completion(conn, family, revision=None, *, batch_size=DEFAULT_BATCH, max_batches=0):
    """Run batches until the generation finishes (or ``max_batches`` elapses)."""
    batches = 0
    last = None
    while True:
        last = rebuild_batch(conn, family, revision, batch_size=batch_size)
        batches += 1
        if last.get("complete"):
            break
        if max_batches and batches >= max_batches:
            break
    last["batches_run"] = batches
    return last


def worker_tick(conn):
    """One background rebuild step: advance the oldest building generation."""
    target = conn.execute(
        "SELECT family,revision FROM glaze_index_builds WHERE state='building' "
        "ORDER BY created_at, family, revision LIMIT 1",
    ).fetchone()
    if target is None:
        return {"batches": []}
    outcome = rebuild_batch(conn, target["family"], target["revision"])
    return {"batches": [outcome]}


def active_build(conn, family, revision=None):
    """Return the published generation for a chart revision, or None while catching up."""
    current = head_revision(conn, family)
    wanted = current if revision is None else revision
    build = get_build(conn, family, wanted)
    if build is None or build["state"] != "ready" or build["revision"] != current:
        return None
    return build


def select_comparison_rows(conn, goal, revision):
    """Return ``(mode, cup rows)``; mode is ``index`` only once the card index caught up."""
    build = active_build(conn, goal["family"], revision)
    if build is None:
        rows = conn.execute(
            "SELECT * FROM spare_cups WHERE family=? ORDER BY code", (goal["family"],),
        ).fetchall()
        return "stock", rows

    delta = float(goal["delta_limit"])
    height_limit = float(goal["height_limit"])
    rows = conn.execute(
        """
        SELECT c.* FROM glaze_index_entries e
        JOIN spare_cups c ON c.code = e.cup
        WHERE e.family=? AND e.revision=? AND e.finish=?
          AND e.lightness BETWEEN ? AND ?
          AND e.a_axis      BETWEEN ? AND ?
          AND e.b_axis      BETWEEN ? AND ?
          AND e.height_mm   BETWEEN ? AND ?
        ORDER BY c.code
        """,
        (
            goal["family"], revision, goal["finish"],
            goal["lightness"] - delta - BOX_EPSILON,
            goal["lightness"] + delta + BOX_EPSILON,
            goal["a_axis"] - delta - BOX_EPSILON,
            goal["a_axis"] + delta + BOX_EPSILON,
            goal["b_axis"] - delta - BOX_EPSILON,
            goal["b_axis"] + delta + BOX_EPSILON,
            goal["height_mm"] - height_limit - BOX_EPSILON,
            goal["height_mm"] + height_limit + BOX_EPSILON,
        ),
    ).fetchall()
    return "index", rows


def family_report(conn, family):
    family_row(conn, family)
    current = head_revision(conn, family)
    builds = [dict(row) for row in conn.execute(
        "SELECT * FROM glaze_index_builds WHERE family=? ORDER BY revision", (family,),
    )]
    current_build = next((build for build in builds if build["revision"] == current), None)
    published = current_build is not None and current_build["state"] == "ready"
    entries = conn.execute(
        "SELECT count(*) AS n, count(DISTINCT cup) AS cups, "
        "count(DISTINCT cell_light||':'||cell_a_axis||':'||cell_b_axis) AS cells "
        "FROM glaze_index_entries WHERE family=? AND revision=?",
        (family, current),
    ).fetchone()
    report = {
        "family": family,
        "current_revision": current,
        "state": current_build["state"] if current_build else "absent",
        "mode": "index" if published else "stock",
        "active": published,
        "ready": published,
        "revision": current,
        "cursor_cup": current_build["cursor_cup"] if current_build else None,
        "scanned_count": current_build["scanned_count"] if current_build else 0,
        "entry_count": entries["n"],
        "indexed_cups": entries["cups"],
        "color_cells": entries["cells"],
        "build": current_build,
        "builds": builds,
    }
    return report


def status(conn, body, _role):
    family = body.get("family") if isinstance(body, dict) else None
    if family is not None and family != "":
        return family_report(conn, ref({"family": family}, "family"))
    families = [row["code"] for row in conn.execute(
        "SELECT code FROM glaze_families ORDER BY code",
    )]
    reports = [family_report(conn, code) for code in families]
    return {"families": reports, "indexes": reports,
            "active_indexes": sum(1 for report in reports if report["active"]),
            "ready": all(report["ready"] for report in reports) if reports else False,
            "modes": {report["family"]: report["mode"] for report in reports}}


def _optional_int(body, *keys, default=None, lower=1, upper=100000):
    for key in keys:
        if key in body and body[key] is not None:
            return number(body, key, lower, upper, whole=True)
    return default


def rebuild(conn, body, _role):
    """Command handler: rebuild the current-card index for one family or every family."""
    if not isinstance(body, dict):
        raise BusinessError("Command body must be an object", 400)
    family = body.get("family")
    batch_size = _optional_int(body, "batch_size", "batch", "page_size", default=DEFAULT_BATCH,
                               lower=1, upper=MAX_BATCH)
    max_batches = _optional_int(body, "max_batches", "batches", "steps", default=0,
                                lower=1, upper=10000)
    if family is None or family == "":
        targets = [row["code"] for row in conn.execute(
            "SELECT code FROM glaze_families ORDER BY code",
        )]
        results = []
        for code in targets:
            results.append(rebuild_to_completion(
                conn, code, batch_size=batch_size, max_batches=max_batches,
            ))
        return {"rebuilt": results, "families": [item["family"] for item in results]}

    family = ref(body, "family")
    revision = _optional_int(body, "revision", "chart_revision", default=None,
                             lower=1, upper=1_000_000)
    outcome = rebuild_to_completion(
        conn, family, revision=revision, batch_size=batch_size, max_batches=max_batches,
    )
    outcome["ready"] = outcome.get("state") == "ready"
    outcome["report"] = family_report(conn, family)
    return outcome
