"""Record display-set vacancies with measured fit, explicit limits and revision history."""
from runtime.errors import BusinessError

from domain.inputs import DIMENSIONS, measure, number, ref, text
from domain.stock import family, head


def setting(conn, key):
    row = conn.execute("SELECT * FROM tea_settings WHERE code=?", (key,)).fetchone()
    if row is None:
        raise BusinessError("Tea display setting not found", 404, code="setting_missing")
    return dict(row)


def vacancy(conn, platter, key):
    query = "SELECT * FROM display_vacancies WHERE (setting,code)=(?,?)"
    row = conn.execute(query, (platter, key)).fetchone()
    if row is None:
        raise BusinessError("This display setting has no matching vacancy", 404, code="vacancy_missing")
    return dict(row)


def need(conn, body):
    key = ref(body, "family")
    family(conn, key)
    head(conn, key)
    figures = measure(body)
    return {**figures, "family": key,
            "delta_limit": number(body, "delta_limit", .25, 12),
            "height_limit": number(body, "height_limit", .25, 30)}


def add_setting(conn, body, _role):
    key = ref(body, "setting")
    label = text(body, "label", 3, 100)
    conn.execute("INSERT INTO tea_settings VALUES (?,?)", (key, label))
    return setting(conn, key)


def add(conn, body, _role):
    platter = ref(body, "setting")
    key = ref(body, "vacancy")
    setting(conn, platter)
    figures = need(conn, body)
    origin = ref(body, "intake_ref")
    note = text(body, "note", 6, 150)
    dimensions = tuple(figures[attr] for attr in DIMENSIONS)
    conn.execute(
        "INSERT INTO display_vacancies VALUES (?,?,1,?,?,?,?,?,?,?,?,?)",
        (platter, key, figures["family"], *dimensions, figures["delta_limit"], figures["height_limit"], origin),
    )
    conn.execute("INSERT INTO vacancy_history VALUES (?,?,1,?)", (platter, key, note))
    return vacancy(conn, platter, key)


def consumed(conn, platter, key):
    statement = (
        "SELECT 1 FROM cup_holds h JOIN candidate_snapshots s ON h.snapshot=s.code "
        "WHERE s.setting=? AND s.vacancy=? AND h.state='collected'"
    )
    return bool(conn.execute(statement, (platter, key)).fetchone())


def edit(conn, body, _role):
    platter = ref(body, "setting")
    key = ref(body, "vacancy")
    previous = vacancy(conn, platter, key)
    expected = number(body, "expected_revision", 1, 1_000_000, whole=True)
    if previous["revision"] != expected:
        raise BusinessError("Vacancy has a newer physical requirement", code="vacancy_stale")
    if consumed(conn, platter, key):
        raise BusinessError("Return the existing cup before relabeling this vacancy", code="vacancy_filled")
    figures = need(conn, body)
    note = text(body, "note", 6, 150)
    attributes = ("family", *DIMENSIONS, "delta_limit", "height_limit")
    if all(previous[field] == figures[field] for field in attributes):
        raise BusinessError("The display vacancy measurements were unchanged", code="vacancy_same")
    values = tuple(figures[attr] for attr in attributes)
    conn.execute(
        "UPDATE display_vacancies SET revision=?,family=?,lightness=?,a_axis=?,b_axis=?,height_mm=?,finish=?,"
        "delta_limit=?,height_limit=? WHERE (setting,code)=(?,?)", (expected + 1, *values, platter, key),
    )
    conn.execute("INSERT INTO vacancy_history VALUES (?,?,?,?)", (platter, key, expected + 1, note))
    return vacancy(conn, platter, key)


def sequence(conn, body, _role):
    platter = ref(body, "setting")
    key = ref(body, "vacancy")
    chosen = vacancy(conn, platter, key)
    journal = conn.execute(
        "SELECT revision,note FROM vacancy_history WHERE setting=? AND vacancy=? ORDER BY revision", (platter, key),
    )
    return {"vacancy": chosen, "history": [dict(row) for row in journal], "occupied": consumed(conn, platter, key)}


def list_vacancies(conn, body, _role):
    platter = ref(body, "setting")
    inventory = setting(conn, platter)
    rows = conn.execute("SELECT * FROM display_vacancies WHERE setting=? ORDER BY code", (platter,))
    reports = []
    for row in rows:
        item = dict(row)
        item["occupied"] = consumed(conn, platter, item["code"])
        item["active_chart"] = head(conn, item["family"])["revision"]
        reports.append(item)
    return {**inventory, "vacancies": reports}


def current_receipt(conn, platter, key, version):
    scene = vacancy(conn, platter, key)
    if scene["revision"] != version:
        raise BusinessError("The tea-setting vacancy was revised after ranking", code="vacancy_stale")
    if consumed(conn, platter, key):
        raise BusinessError("The same display vacancy already has an active cup", code="vacancy_filled")
    return scene


def status_by_setting(conn, body, _role):
    place = setting(conn, ref(body, "setting"))
    pending = conn.execute(
        "SELECT h.state,count(*) AS n FROM cup_holds h JOIN candidate_snapshots s ON s.code=h.snapshot "
        "WHERE s.setting=? GROUP BY h.state ORDER BY h.state", (place["code"],),
    )
    group = {row["state"]: row["n"] for row in pending}
    population = conn.execute(
        "SELECT count(*) FROM display_vacancies WHERE setting=?", (place["code"],),
    ).fetchone()[0]
    ready = group.get("collected", 0)
    return {"setting": place["code"], "slots": population, "fulfilled": ready, "needs_cup": population - ready,
            "hold_state_counts": group}


def check_revisions(conn, body, _role):
    code = ref(body, "setting")
    target = ref(body, "vacancy")
    actual = vacancy(conn, code, target)
    current_chart = head(conn, actual["family"])
    old_slot = number(body, "vacancy_revision", 1, 1_000_000, whole=True)
    old_chart = number(body, "glaze_revision", 1, 1_000_000, whole=True)
    return {"setting": code, "vacancy": target, "current_vacancy_revision": actual["revision"],
            "current_glaze_version": current_chart["revision"], "vacancy_changed": actual["revision"] != old_slot,
            "glaze_changed": current_chart["revision"] != old_chart}


def chart_coverage(conn, body, _role):
    place = setting(conn, ref(body, "setting"))
    combined = {}
    for row in conn.execute("SELECT code,family FROM display_vacancies WHERE setting=? ORDER BY code", (place["code"],)):
        tracked = combined.setdefault(row["family"], {"chart": head(conn, row["family"])["chart_ref"], "vacancies": 0,
                                                       "filled": 0})
        tracked["vacancies"] += 1
        tracked["filled"] += int(consumed(conn, place["code"], row["code"]))
    return {"setting": place["code"], "families": combined}
