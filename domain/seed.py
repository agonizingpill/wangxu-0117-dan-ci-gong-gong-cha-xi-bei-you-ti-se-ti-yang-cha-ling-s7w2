"""Seed a fictional two-setting tea display and measured release alternatives."""
from domain import holds, matching, releases


def seed(conn):
    conn.executemany("INSERT OR IGNORE INTO glaze_families VALUES (?,?)",
                     [("GLAZE-PALE", "淡瓷展席暖白带"), ("GLAZE-INK", "陈列台墨边带")])
    conn.executemany("INSERT OR IGNORE INTO glaze_editions VALUES (?,1,?)",
                     [("GLAZE-PALE", "CHART-PALE-1"), ("GLAZE-INK", "CHART-INK-1")])
    conn.executemany("INSERT OR IGNORE INTO spare_cups VALUES (?,?,1,?,?,?,?,?,?,'stock')",
        [("CUP-ALPHA","GLAZE-PALE","MARK-ALPHA",80,.1,4.0,65,"matte"),
         ("CUP-BETA","GLAZE-PALE","MARK-BETA",81,.4,4.3,67,"matte"),
         ("CUP-DARK","GLAZE-PALE","MARK-DARK",71,3.9,1.5,65,"matte"),
         ("CUP-SHINY","GLAZE-PALE","MARK-SHINY",80,.1,4.0,65,"gloss"),
         ("CUP-OTHER","GLAZE-INK","MARK-OTHER",80,.1,4.0,65,"matte")])
    conn.execute("INSERT OR IGNORE INTO tea_settings VALUES ('TABLE-FRONT','暖白茶席前两位')")
    conn.executemany("INSERT OR IGNORE INTO display_vacancies VALUES ('TABLE-FRONT',?,1,'GLAZE-PALE',80,.1,4,65,'matte',3,3,?)",
                     [("SLOT-L","INTAKE-SLOT-L"),("SLOT-R","INTAKE-SLOT-R")])
    conn.executemany("INSERT OR IGNORE INTO vacancy_history VALUES ('TABLE-FRONT',?,1,?)",
                     [("SLOT-L","撤回原样杯并登记空位"),("SLOT-R","按同批前席空位登记")])


def demo(conn):
    ranked = matching.query(conn, {"setting": "TABLE-FRONT", "vacancy": "SLOT-L", "snapshot": "SEARCH-DEMO"}, "viewer")
    key = ranked["candidates"][0]["cup"]
    reserved = holds.reserve(conn, {"snapshot": ranked["snapshot"], "cup": key, "hold": "HOLD-DEMO", "seconds": 300}, "operator")
    holds.attest(conn, {"hold": reserved["code"], "cup_mark": "MARK-ALPHA", "glaze_revision": 1,
                        "receipt": "COUNTER-DEMO", "note": "已核对同釉色带标记"}, "operator")
    signed = releases.sign(conn, {"hold": reserved["code"], "release": "RELEASE-DEMO", "counter_receipt": "COUNTER-DEMO"}, "admin")
    return {"rank": ranked, "release": signed}
