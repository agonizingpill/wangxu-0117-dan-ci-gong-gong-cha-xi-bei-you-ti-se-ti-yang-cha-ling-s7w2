"""Issue an independent sample-cup receipt and preserve the actual returned condition."""
import json

from runtime.errors import BusinessError

from domain import holds, matching, stock
from domain.inputs import choice, clock, pack, ref, sha

CONDITION = {"intact", "damaged"}


def record(conn, key):
    row = conn.execute("SELECT * FROM display_releases WHERE code=?", (key,)).fetchone()
    if row is None:
        raise BusinessError("No signed tea-setting sample receipt", 404, code="release_missing")
    saved = dict(row)
    saved["proof"] = json.loads(saved["proof"])
    return saved


def sign(conn, body, role):
    key = ref(body, "hold")
    certificate = ref(body, "release")
    signed_against = ref(body, "counter_receipt")
    reserved, ranked, sample, chart = holds.confirm_cup(conn, key)
    if reserved["prepared_by"] == role:
        raise BusinessError("Independent counter authorization is required", code="signer_conflict")
    witness = holds.witness(conn, key)
    if (witness["receipt"], witness["cup_mark"], witness["witnessed_glaze"]) != (
        signed_against, sample["physical_mark"], chart["revision"],
    ):
        raise BusinessError("Signer must confirm the current physical evidence", code="counter_mismatch")
    representation = {"cup": sample["code"], "physical_mark": sample["physical_mark"], "chart_ref": chart["chart_ref"],
                      "glaze_revision": chart["revision"], "setting": ranked["setting"], "vacancy": ranked["vacancy"],
                      "vacancy_revision": ranked["vacancy_revision"], "counter_receipt": witness["receipt"],
                      "shortlist": ranked["fingerprint"]}
    conn.execute("UPDATE spare_cups SET status='checked_out' WHERE code=?", (sample["code"],))
    conn.execute("UPDATE cup_holds SET state='collected' WHERE code=?", (key,))
    conn.execute("INSERT INTO display_releases VALUES (?,?,?,?,?)",
                 (certificate, key, pack(representation), sha(representation), clock(conn)))
    stock.event(conn, sample["code"], "collected", chart["revision"], certificate)
    return record(conn, certificate)


def returned(conn, body, _role):
    key = ref(body, "hold")
    returned_cup = holds.hold(conn, key)
    if returned_cup["state"] != "collected":
        raise BusinessError("Only independently released samples can be returned", code="return_not_collected")
    sample = stock.cup(conn, returned_cup["cup"])
    if ref(body, "cup_mark") != sample["physical_mark"]:
        raise BusinessError("Return witness needs the original physical cup marker", code="physical_mark")
    condition = choice(body, "condition", CONDITION)
    receipt = ref(body, "return_receipt")
    conn.execute("INSERT INTO cup_returns VALUES (?,?,?,?)", (key, receipt, condition, clock(conn)))
    conn.execute("UPDATE cup_holds SET state='returned' WHERE code=?", (key,))
    state = "stock" if condition == "intact" else "quarantine"
    conn.execute("UPDATE spare_cups SET status=? WHERE code=?", (state, sample["code"]))
    stock.event(conn, sample["code"], "return:" + condition, sample["glaze_revision"], receipt)
    return {"hold": key, "cup": sample["code"], "receipt": receipt, "condition": condition, "status": state}


def inspect(conn, body, _role):
    found = record(conn, ref(body, "release"))
    if sha(found["proof"]) != found["fingerprint"]:
        raise BusinessError("The ceramic custody receipt is inconsistent", code="release_integrity")
    outcome = holds.hold(conn, found["hold"])
    event = conn.execute("SELECT receipt,condition,recorded_at FROM cup_returns WHERE hold=?", (found["hold"],)).fetchone()
    return {**found, "state": outcome["state"], "return_evidence": dict(event) if event else None}


def charts(conn, body, _role):
    found = record(conn, ref(body, "release"))
    origin = found["proof"]
    material = stock.cup(conn, origin["cup"])
    live = stock.head(conn, material["family"])
    return {"release": found["code"], "historical_chart": origin["chart_ref"], "live_chart": live["chart_ref"],
            "same_chart": origin["glaze_revision"] == live["revision"], "current_cup_state": material["status"]}


def history(conn, body, _role):
    location = ref(body, "setting")
    records = conn.execute(
        "SELECT r.code,r.signed_at,h.cup,h.state,s.vacancy,s.glaze_revision FROM display_releases r "
        "JOIN cup_holds h ON h.code=r.hold JOIN candidate_snapshots s ON h.snapshot=s.code "
        "WHERE s.setting=? ORDER BY r.signed_at,r.code", (location,),
    )
    delivered = [dict(row) for row in records]
    return {"setting": location, "releases": delivered, "currently_collected": sum(r["state"] == "collected" for r in delivered)}


def meet_original(conn, body, _role):
    saved = record(conn, ref(body, "release"))
    actual = ref(body, "physical_mark")
    known = saved["proof"]["physical_mark"]
    historical = matching.snapshot(conn, holds.hold(conn, saved["hold"])["snapshot"])
    return {"release": saved["code"], "matches": actual == known,
            "expected_shortlist": historical["fingerprint"] == saved["proof"]["shortlist"],
            "evidence_digest_matches": sha(saved["proof"]) == saved["fingerprint"]}


def counter_audit(conn, body, _role):
    key = ref(body, "setting")
    select = conn.execute(
        "SELECT r.code,h.cup,h.state,w.cup_mark,w.receipt AS counter_receipt,t.receipt AS back_receipt,t.condition "
        "FROM display_releases r JOIN cup_holds h ON h.code=r.hold JOIN candidate_snapshots s ON s.code=h.snapshot "
        "LEFT JOIN counter_witnesses w ON w.hold=h.code LEFT JOIN cup_returns t ON t.hold=h.code "
        "WHERE s.setting=? ORDER BY r.signed_at,r.code", (key,),
    )
    confirmed = []
    for edge in select:
        item = dict(edge)
        physical = stock.cup(conn, item["cup"])
        integrity = item["cup_mark"] == physical["physical_mark"]
        if item["state"] == "returned":
            integrity = integrity and item["back_receipt"] is not None
        if item["state"] == "collected":
            integrity = integrity and physical["status"] == "checked_out"
        item["reconciled"] = integrity
        confirmed.append(item)
    return {"setting": key, "checks": confirmed, "all_reconciled": all(item["reconciled"] for item in confirmed)}


def retired_checkout_summary(conn, body, _role):
    family = ref(body, "family")
    live = stock.head(conn, family)
    rows = conn.execute(
        "SELECT h.code,r.code AS release,s.glaze_revision,h.cup, h.state FROM cup_holds h JOIN display_releases r "
        "ON r.hold=h.code JOIN candidate_snapshots s ON s.code=h.snapshot JOIN spare_cups v ON v.code=h.cup "
        "WHERE v.family=? AND s.glaze_revision<>? ORDER BY r.signed_at,r.code",
        (family, live["revision"]),
    )
    entries = [dict(row) for row in rows]
    obsolete_while_out = [row["cup"] for row in entries if row["state"] == "collected"]
    return {"family": family, "active_revision": live["revision"], "obsolete_checked_out": obsolete_while_out,
            "archived_release_count": len(entries)}


def current_return(conn, body, _role):
    selection = holds.hold(conn, ref(body, "hold"))
    row = conn.execute("SELECT receipt,condition,recorded_at FROM cup_returns WHERE hold=?", (selection["code"],)).fetchone()
    if row is None:
        raise BusinessError("No return recorded for this cup hold", 404, code="return_missing")
    facts = dict(row)
    facts.update({"cup": selection["cup"], "current_stock_state": stock.cup(conn, selection["cup"])["status"]})
    return facts
