"""Reserve a unique physical cup, expire abandoned reservations and record counter witnesses."""
from runtime.errors import BusinessError

from domain import matching, stock
from domain.inputs import clock, number, ref, text


def hold(conn, key):
    row = conn.execute("SELECT * FROM cup_holds WHERE code=?", (key,)).fetchone()
    if row is None:
        raise BusinessError("Cup reservation does not exist", 404, code="hold_missing")
    return dict(row)


def expire(conn):
    return conn.execute(
        "UPDATE cup_holds SET state='expired' WHERE state='reserved' AND expires_at<=?", (clock(conn),),
    ).rowcount


def sweep(conn, body=None, _role=None):
    """Release every temporary hold whose lease has run out, restoring cups to candidacy."""
    due = conn.execute(
        "SELECT code,cup FROM cup_holds WHERE state='reserved' AND expires_at<=? ORDER BY code",
        (clock(conn),),
    ).fetchall()
    expired = expire(conn)
    return {"expired": expired,
            "holds": [dict(row) for row in due],
            "cups": sorted({row["cup"] for row in due})}


def reserve(conn, body, role):
    expire(conn)
    key = ref(body, "hold")
    snapshot = ref(body, "snapshot")
    cup = ref(body, "cup")
    duration = number(body, "seconds", 5, 1800, whole=True)
    record, current = matching.verify_candidate(conn, snapshot, cup)
    space = conn.execute(
        "SELECT h.code FROM cup_holds h JOIN candidate_snapshots s ON h.snapshot=s.code "
        "WHERE (s.setting,s.vacancy)=(?,?) AND h.state='reserved' AND h.expires_at>?",
        (record["setting"], record["vacancy"], clock(conn)),
    ).fetchone()
    if space:
        raise BusinessError("A vacancy cannot hold two replacement samples at once", code="vacancy_held")
    now = clock(conn)
    conn.execute(
        "INSERT INTO cup_holds VALUES (?,?,?,?,?,?,'reserved')",
        (key, snapshot, cup, now + duration, now, role),
    )
    return {**hold(conn, key), "distance": current["distance"]}


def still_reserved(conn, key):
    reserved = hold(conn, key)
    if reserved["state"] != "reserved" or reserved["expires_at"] <= clock(conn):
        raise BusinessError("Only a current pending cup hold is usable", code="hold_inactive")
    return reserved


def confirm_cup(conn, key):
    stayed = still_reserved(conn, key)
    saved, desired, current = matching.fresh(conn, stayed["snapshot"])
    material = stock.cup(conn, stayed["cup"])
    prior = next(item for item in saved["results"]["candidates"] if item["cup"] == stayed["cup"])
    observed = matching.explain(conn, desired, material, current["revision"])
    if [code for code in observed["exclusions"] if code != "already_held"] or (
        observed["measurement_fingerprint"] != prior["measurement_fingerprint"]
    ):
        raise BusinessError("Cup color or physical eligibility changed after holding", code="old_measurement")
    return stayed, saved, material, current


def attest(conn, body, _role):
    key = ref(body, "hold")
    _, _, asset, chart = confirm_cup(conn, key)
    marker = ref(body, "cup_mark")
    witnessed = number(body, "glaze_revision", 1, 1_000_000, whole=True)
    if marker != asset["physical_mark"] or witnessed != chart["revision"]:
        raise BusinessError("Counter witness needs the actual marker and current glaze chart", code="counter_mismatch")
    receipt = ref(body, "receipt")
    comment = text(body, "note", 6)
    conn.execute("INSERT INTO counter_witnesses VALUES (?,?,?,?,?)", (key, marker, witnessed, receipt, comment))
    return {"hold": key, "witness": receipt, "physical_mark": marker, "glaze_revision": witnessed}


def witness(conn, key):
    row = conn.execute("SELECT * FROM counter_witnesses WHERE hold=?", (key,)).fetchone()
    if row is None:
        raise BusinessError("Physical cup-counter witness is missing", code="counter_missing")
    return dict(row)


def cancel(conn, body, _role):
    key = ref(body, "hold")
    still_reserved(conn, key)
    conn.execute("UPDATE cup_holds SET state='cancelled' WHERE code=?", (key,))
    return {"hold": key, "state": "cancelled"}


def describe(conn, body, role):
    key = ref(body, "hold")
    result = hold(conn, key)
    if result["state"] == "reserved" and result["expires_at"] <= clock(conn):
        result["state"] = "expired"
    checked = conn.execute("SELECT receipt FROM counter_witnesses WHERE hold=?", (key,)).fetchone()
    if role == "viewer":
        return {"hold": key, "state": result["state"], "witness_recorded": bool(checked)}
    return {**result, "counter_receipt": checked["receipt"] if checked else None}


def on_shelf(conn, body, _role):
    item = stock.cup(conn, ref(body, "cup"))
    state = matching.active_hold(conn, item["code"])
    current = stock.head(conn, item["family"])["revision"]
    return {"cup": item["code"], "available": state is None and item["status"] == "stock" and item["glaze_revision"] == current,
            "reserved": state is not None, "requires_recheck": current != item["glaze_revision"]}


def active_for_setting(conn, body, _role):
    setting = ref(body, "setting")
    states = conn.execute(
        "SELECT h.code,h.cup,s.vacancy,h.state FROM cup_holds h JOIN candidate_snapshots s ON h.snapshot=s.code "
        "WHERE s.setting=? AND (h.state='collected' OR (h.state='reserved' AND h.expires_at>?)) ORDER BY s.vacancy,h.code",
        (setting, clock(conn)),
    )
    return {"setting": setting, "active": [dict(row) for row in states]}


def extend(conn, body, _role):
    key = ref(body, "hold")
    current, _, _, _ = confirm_cup(conn, key)
    number_until = number(body, "expected_expiry", 1, 4_102_444_800, whole=True)
    if current["expires_at"] != number_until:
        raise BusinessError("The counter lease was already revised", code="lease_stale")
    requested = number(body, "additional_seconds", 5, 300, whole=True)
    changed = current["expires_at"] + requested
    if changed - current["created_at"] > 1800:
        raise BusinessError("One cup counter lease cannot exceed thirty minutes", code="lease_limit")
    conn.execute("UPDATE cup_holds SET expires_at=? WHERE code=?", (changed, key))
    return {"hold": key, "expires_at": changed, "replaced_expiry": number_until}


def hold_history(conn, body, _role):
    marker = stock.cup(conn, ref(body, "cup"))
    selects = conn.execute(
        "SELECT h.code,h.state,s.setting,s.vacancy,h.expires_at,c.receipt "
        "FROM cup_holds h JOIN candidate_snapshots s ON s.code=h.snapshot "
        "LEFT JOIN counter_witnesses c ON c.hold=h.code WHERE h.cup=? ORDER BY h.created_at,h.code",
        (marker["code"],),
    )
    history = []
    for select in selects:
        row = dict(select)
        if row["expires_at"] <= clock(conn) and row["state"] == "reserved":
            row["state"] = "expired"
        history.append(row)
    return {"cup": marker["code"], "holds": history}


def verify_witnessing(conn, body, _role):
    current, _, material, chart = confirm_cup(conn, ref(body, "hold"))
    proof = witness(conn, current["code"])
    good = (proof["cup_mark"], proof["witnessed_glaze"]) == (material["physical_mark"], chart["revision"])
    return {"hold": current["code"], "witness": proof["receipt"], "ready_for_supervisor": good}
