"""Compatibility alias for the color-index module.

The implementation lives in :mod:`domain.index`; this module keeps the
``color_index`` spelling reachable for callers that prefer the domain name.
"""
from domain.index import (
    BOX_EPSILON,
    CELL_WIDTH,
    DEFAULT_BATCH,
    MAX_BATCH,
    active_build,
    cell,
    current_build,
    ensure_build,
    family_report,
    family_row,
    get_build,
    head_revision,
    on_chart_revised,
    rebuild,
    rebuild_batch,
    rebuild_to_completion,
    reconcile,
    record_cup,
    select_comparison_rows,
    status,
    upsert_entry,
    worker_tick,
)

__all__ = [
    "BOX_EPSILON", "CELL_WIDTH", "DEFAULT_BATCH", "MAX_BATCH",
    "active_build", "cell", "current_build", "ensure_build", "family_report",
    "family_row", "get_build", "head_revision", "on_chart_revised", "rebuild",
    "rebuild_batch", "rebuild_to_completion", "reconcile", "record_cup",
    "select_comparison_rows", "status", "upsert_entry", "worker_tick",
]
