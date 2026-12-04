"""Keep independently measured sample-cups and their exact glaze chart provenance."""
from runtime.errors import BusinessError

from domain import index as color_index
from domain.inputs import DIMENSIONS, clock, measure, number, ref, text


def family(conn, key):
    row = conn.execute("SELECT * FROM glaze_families WHERE code=?", (key,)).fetchone()
    if row is None:
        raise BusinessError("Glaze family not found in display stock", 404, code="family_missing")
    return dict(row)


def head(conn, key):
    query = "SELECT * FROM glaze_editions WHERE family=? ORDER BY revision DESC LIMIT 1"
    found = conn.execute(query, (key,)).fetchone()
    if found is None:
        raise BusinessError("This glaze family has no measured color chart", code="chart_missing")
    return dict(found)


def cup(conn, key):
    row = conn.execute("SELECT * FROM spare_cups WHERE code=?", (key,)).fetchone()
    if row is None:
        raise BusinessError("Physical sample cup not found", 404, code="cup_missing")
    return dict(row)


def new_family(conn, body, _role):
    key = ref(body, "family")
    label = text(body, "label", 3, 100)
    initial = ref(body, "chart_ref")
    conn.execute("INSERT INTO glaze_families VALUES (?,?)", (key, label))
    conn.execute("INSERT INTO glaze_editions VALUES (?,1,?)", (key, initial))
    return {**family(conn, key), "chart": head(conn, key)}


def revise(conn, body, _role):
    key = ref(body, "family")
    family(conn, key)
    previous = number(body, "expected_revision", 1, 1_000_000, whole=True)
    current = head(conn, key)
    if previous != current["revision"]:
        raise BusinessError("A newer glaze color chart is already active", code="chart_revision")
    new_ref = ref(body, "chart_ref")
    new_revision = previous + 1
    conn.execute("INSERT INTO glaze_editions VALUES (?,?,?)", (key, new_revision, new_ref))
    # A card change opens a new background rebuild generation; older in-flight
    # generations are fenced off so their unfinished index can never go live.
    color_index.on_chart_revised(conn, key, new_revision)
    kept = conn.execute(
        "SELECT count(*) FROM spare_cups WHERE family=? AND glaze_revision<=? AND status='stock'",
        (key, previous),
    ).fetchone()[0]
    return {"family": key, "revision": new_revision, "chart_ref": new_ref,
            "prior_stock_requires_recheck": kept,
            "index_build": color_index.get_build(conn, key, new_revision)}


def add_cup(conn, body, _role):
    key = ref(body, "cup")
    color = ref(body, "family")
    family(conn, color)
    chart = head(conn, color)
    revision = number(body, "revision", 1, 1_000_000, whole=True)
    if revision != chart["revision"]:
        raise BusinessError("Register sample cups against the current color chart", code="glaze_obsolete")
    observed = measure(body)
    marker = ref(body, "physical_mark")
    values = tuple(observed[key] for key in DIMENSIONS)
    conn.execute("INSERT INTO spare_cups VALUES (?,?,?,?,?,?,?,?,?,'stock')",
                 (key, color, revision, marker, *values))
    event(conn, key, "registered", revision, marker)
    created = cup(conn, key)
    # Counter registration is collected into the index immediately, even while a
    # background rebuild is still sweeping earlier cup codes.
    color_index.record_cup(conn, created)
    return created


def recheck(conn, body, _role):
    key = ref(body, "cup")
    item = cup(conn, key)
    chart = head(conn, item["family"])
    if ref(body, "physical_mark") != item["physical_mark"]:
        raise BusinessError("Color recheck needs the original sample cup marker", code="physical_mark")
    if item["status"] == "checked_out" or conn.execute(
        "SELECT 1 FROM cup_holds WHERE cup=? AND state IN ('reserved','collected')", (key,),
    ).fetchone():
        raise BusinessError("A cup under reservation or demonstration cannot be remeasured", code="cup_in_use")
    if ref(body, "chart_ref") != chart["chart_ref"]:
        raise BusinessError("The incoming measurement used an obsolete color chart", code="glaze_obsolete")
    observed = measure(body)
    conn.execute(
        "UPDATE spare_cups SET glaze_revision=?,lightness=?,a_axis=?,b_axis=?,height_mm=?,finish=?,status='stock' WHERE code=?",
        (chart["revision"], *(observed[key] for key in DIMENSIONS), key),
    )
    event(conn, key, "remeasured", chart["revision"], chart["chart_ref"])
    refreshed = cup(conn, key)
    # Re-measurement moves the cup to the current chart and refreshes its index row.
    color_index.record_cup(conn, refreshed)
    return refreshed


def quarantine(conn, body, _role):
    key = ref(body, "cup")
    item = cup(conn, key)
    if item["status"] != "stock" or conn.execute(
        "SELECT 1 FROM cup_holds WHERE cup=? AND state IN ('reserved','collected')", (key,),
    ).fetchone():
        raise BusinessError("Only unreserved store stock can be isolated", code="cup_in_use")
    reason = text(body, "reason", 6)
    conn.execute("UPDATE spare_cups SET status='quarantine' WHERE code=?", (key,))
    event(conn, key, "quarantine", item["glaze_revision"], reason)
    return {"cup": key, "status": "quarantine"}


def show(conn, body, _role):
    key = ref(body, "family")
    found = family(conn, key)
    current = head(conn, key)
    records = conn.execute("SELECT * FROM spare_cups WHERE family=? ORDER BY code", (key,))
    output = []
    for row in records:
        pinned = dict(row)
        pinned["current_chart"] = row["glaze_revision"] == current["revision"]
        output.append(pinned)
    return {**found, "chart": current, "inventory": output}


def description(conn, body, _role):
    item = cup(conn, ref(body, "cup"))
    chart = head(conn, item["family"])
    return {**item, "requires_recheck": item["glaze_revision"] != chart["revision"]}


def event(conn, key, action, version, note):
    conn.execute(
        "INSERT INTO stock_events(cup,action,version,note,observed_at) VALUES (?,?,?,?,?)",
        (key, action, version, note, clock(conn)),
    )


def journal(conn, body, _role):
    target = cup(conn, ref(body, "cup"))
    query = "SELECT action,version,note,observed_at FROM stock_events WHERE cup=? ORDER BY id"
    changes = [dict(row) for row in conn.execute(query, (target["code"],))]
    return {"cup": target["code"], "state": target["status"], "events": changes}


def count_states(conn, body, _role):
    key = ref(body, "family")
    active = head(conn, key)["revision"]
    totals = {"stock": 0, "checked_out": 0, "quarantine": 0, "needs_recheck": 0}
    query = "SELECT glaze_revision,status,count(*) AS items FROM spare_cups WHERE family=? GROUP BY status,glaze_revision"
    for row in conn.execute(query, (key,)):
        state = row["status"]
        if state == "stock" and row["glaze_revision"] != active:
            state = "needs_recheck"
        totals[state] += row["items"]
    return {"family": key, "active_chart": active, "stock_states": totals}
