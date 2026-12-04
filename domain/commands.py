"""Map tea-setting stock, matching and circulation operations to local roles."""
from domain import holds, index as color_index, matching, releases, stock, vacancies

READ = {"admin", "operator", "viewer"}
WORK = {"admin", "operator"}
SUPERVISOR = {"admin"}
OPERATIONS = {
    "stock.family": (stock.new_family, SUPERVISOR),
    "stock.chart": (stock.revise, SUPERVISOR),
    "stock.add": (stock.add_cup, WORK),
    "stock.recheck": (stock.recheck, SUPERVISOR),
    "stock.quarantine": (stock.quarantine, WORK),
    "stock.view": (stock.show, READ),
    "stock.cup": (stock.description, READ),
    "stock.journal": (stock.journal, WORK),
    "stock.totals": (stock.count_states, READ),
    "tea.setting": (vacancies.add_setting, SUPERVISOR),
    "tea.vacancy": (vacancies.add, WORK),
    "tea.revise": (vacancies.edit, SUPERVISOR),
    "tea.view": (vacancies.list_vacancies, READ),
    "tea.journal": (vacancies.sequence, READ),
    "tea.status": (vacancies.status_by_setting, READ),
    "tea.versions": (vacancies.check_revisions, READ),
    "tea.chart_coverage": (vacancies.chart_coverage, READ),
    "match.rank": (matching.query, READ),
    "match.view": (matching.inspect, READ),
    "match.item": (matching.compare_item, READ),
    "match.verify": (matching.validate_saved, READ),
    "match.preview": (matching.shortlist_preview, WORK),
    "index.status": (color_index.status, READ),
    "index.view": (color_index.status, READ),
    "index.rebuild": (color_index.rebuild, WORK),
    "index.build": (color_index.rebuild, WORK),
    "hold.reserve": (holds.reserve, WORK),
    "hold.attest": (holds.attest, WORK),
    "hold.cancel": (holds.cancel, WORK),
    "hold.sweep": (holds.sweep, WORK),
    "hold.expire": (holds.sweep, WORK),
    "hold.view": (holds.describe, READ),
    "hold.available": (holds.on_shelf, READ),
    "hold.active": (holds.active_for_setting, WORK),
    "hold.extend": (holds.extend, WORK),
    "hold.journal": (holds.hold_history, WORK),
    "hold.verify_witness": (holds.verify_witnessing, WORK),
    "release.sign": (releases.sign, SUPERVISOR),
    "release.return": (releases.returned, WORK),
    "release.view": (releases.inspect, READ),
    "release.chart": (releases.charts, READ),
    "release.history": (releases.history, READ),
    "release.mark": (releases.meet_original, WORK),
    "release.counter_audit": (releases.counter_audit, WORK),
    "release.obsolete": (releases.retired_checkout_summary, WORK),
    "release.return_record": (releases.current_return, READ),
}

NO_REPLAY = {name for name in OPERATIONS if name.startswith(("hold.", "match.", "release.", "stock.", "index."))}


def worker_once(conn):
    # The background worker keeps temporary leases honest and advances the
    # resumable color-index rebuild one batch per tick.
    expired = holds.expire(conn)
    index_tick = color_index.worker_tick(conn)
    return {"expired_holds": expired, "index": index_tick}
