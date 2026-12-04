"""Retrieve neighboring ceramic color measurements after checking physical eligibility."""
import json
from math import sqrt

from runtime.errors import BusinessError

from domain import index as color_index
from domain import stock, vacancies
from domain.inputs import clock, number, pack, ref, sha

COLOR_AXES = ("lightness", "a_axis", "b_axis")


def delta_e(left, right):
    deltas = [left[key] - right[key] for key in COLOR_AXES]
    return sqrt(sum(value * value for value in deltas))


def active_hold(conn, key):
    row = conn.execute(
        "SELECT code,state FROM cup_holds WHERE cup=? AND (state='collected' OR (state='reserved' AND expires_at>?))",
        (key, clock(conn)),
    ).fetchone()
    return dict(row) if row else None


def explain(conn, goal, item, revision):
    distance = delta_e(goal, item)
    height = abs(goal["height_mm"] - item["height_mm"])
    reasons = []
    if item["family"] != goal["family"]:
        reasons.append("glaze_family")
    if item["glaze_revision"] != revision:
        reasons.append("obsolete_chart")
    if item["finish"] != goal["finish"]:
        reasons.append("surface_finish")
    if distance > goal["delta_limit"]:
        reasons.append("color_band")
    if height > goal["height_limit"]:
        reasons.append("height_band")
    if item["status"] != "stock":
        reasons.append("physical_state")
    if active_hold(conn, item["code"]):
        reasons.append("already_held")
    rank = distance / goal["delta_limit"] + .25 * height / goal["height_limit"]
    measurements = [item[name] for name in (*COLOR_AXES, "height_mm", "finish", "glaze_revision")]
    return {"cup": item["code"], "delta_e": round(distance, 5), "height_delta": round(height, 5),
            "distance": round(rank, 6), "eligible": not reasons, "exclusions": reasons,
            "measurement_fingerprint": sha(measurements)}


def query(conn, body, _role):
    setting = ref(body, "setting")
    vacancy = ref(body, "vacancy")
    snapshot = ref(body, "snapshot")
    limit = number(body, "limit", 1, 30, whole=True) if "limit" in body else 8
    goal = vacancies.vacancy(conn, setting, vacancy)
    if vacancies.consumed(conn, setting, vacancy):
        raise BusinessError("This display position has already been fulfilled", code="vacancy_filled")
    # Due temporary holds release before ranking so qualified cups return at once.
    from domain import holds
    holds.expire(conn)
    revision = stock.head(conn, goal["family"])["revision"]
    # Until the current chart's index has caught up, scan the whole family stock;
    # once the generation is published the index narrows the comparison range and
    # the same exact explain/ranking produces the identical candidate result.
    search_mode, comparison_rows = color_index.select_comparison_rows(conn, goal, revision)
    eligible = []
    removed = {}
    for raw in comparison_rows:
        checked = explain(conn, goal, dict(raw), revision)
        if checked["eligible"]:
            eligible.append(checked)
        else:
            for reason in checked["exclusions"]:
                removed[reason] = removed.get(reason, 0) + 1
    ranked = sorted(eligible, key=lambda item: (item["distance"], item["cup"]))[:limit]
    bundle = {"candidates": ranked, "exclusion_counts": removed}
    fingerprint = sha([setting, vacancy, goal["revision"], revision, bundle])
    conn.execute(
        "INSERT INTO candidate_snapshots VALUES (?,?,?,?,?,?,?,?)",
        (snapshot, setting, vacancy, goal["revision"], revision, pack(bundle), fingerprint, clock(conn)),
    )
    return {"snapshot": snapshot, "vacancy_revision": goal["revision"], "glaze_revision": revision,
            "search_mode": search_mode, "index_ready": search_mode == "index",
            **bundle, "fingerprint": fingerprint}


def snapshot(conn, key):
    record = conn.execute("SELECT * FROM candidate_snapshots WHERE code=?", (key,)).fetchone()
    if record is None:
        raise BusinessError("No archived candidate search for this setting", 404, code="snapshot_missing")
    found = dict(record)
    found["results"] = json.loads(found["results"])
    return found


def fresh(conn, key):
    record = snapshot(conn, key)
    target = vacancies.current_receipt(conn, record["setting"], record["vacancy"], record["vacancy_revision"])
    chart = stock.head(conn, target["family"])
    if chart["revision"] != record["glaze_revision"]:
        raise BusinessError("The candidate search uses an older glaze chart", code="glaze_obsolete")
    return record, target, chart


def verify_candidate(conn, key, cup_key):
    record, desired, chart = fresh(conn, key)
    candidate = next((item for item in record["results"]["candidates"] if item["cup"] == cup_key), None)
    if candidate is None:
        raise BusinessError("The cup is not on the measured candidate shortlist", code="candidate_outside")
    match = explain(conn, desired, stock.cup(conn, cup_key), chart["revision"])
    if not match["eligible"]:
        raise BusinessError("The selected cup is no longer an available match", code=match["exclusions"][0])
    if match["measurement_fingerprint"] != candidate["measurement_fingerprint"]:
        raise BusinessError("Repeat the color search after rechecking this specimen", code="candidate_remeasured")
    return record, match


def inspect(conn, body, _role):
    key = ref(body, "snapshot")
    record, target, chart = fresh(conn, key)
    visible = []
    for item in record["results"]["candidates"]:
        result = explain(conn, target, stock.cup(conn, item["cup"]), chart["revision"])
        if result["eligible"] and result["measurement_fingerprint"] == item["measurement_fingerprint"]:
            visible.append(item)
    return {"snapshot": key, "original_candidates": len(record["results"]["candidates"]),
            "current_candidates": visible, "fingerprint": record["fingerprint"]}


def compare_item(conn, body, _role):
    location = vacancies.vacancy(conn, ref(body, "setting"), ref(body, "vacancy"))
    item = stock.cup(conn, ref(body, "cup"))
    chart = stock.head(conn, location["family"])
    result = explain(conn, location, item, chart["revision"])
    return {"setting": location["setting"], "vacancy": location["code"], "chart_ref": chart["chart_ref"], **result}


def validate_saved(conn, body, _role):
    key = ref(body, "snapshot")
    saved = snapshot(conn, key)
    frozen = sha([saved["setting"], saved["vacancy"], saved["vacancy_revision"], saved["glaze_revision"], saved["results"]])
    return {"snapshot": key, "matches_measurements": frozen == saved["fingerprint"],
            "candidate_count": len(saved["results"]["candidates"])}


def shortlist_preview(conn, body, _role):
    target = vacancies.vacancy(conn, ref(body, "setting"), ref(body, "vacancy"))
    chart = stock.head(conn, target["family"])
    supplied = body.get("cups")
    if not isinstance(supplied, list) or not 1 <= len(supplied) <= 16:
        raise BusinessError("Provide between one and sixteen definite sample-cup marks", 422, code="input")
    checked = []
    for key in dict.fromkeys(ref({"cup": candidate}, "cup") for candidate in supplied):
        checked.append(explain(conn, target, stock.cup(conn, key), chart["revision"]))
    return {"setting": target["setting"], "vacancy": target["code"], "chart": chart["chart_ref"],
            "reviewed": sorted(checked, key=lambda row: (not row["eligible"], row["distance"], row["cup"]))}
