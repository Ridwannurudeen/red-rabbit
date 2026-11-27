"""Result summaries built from a stored record. Pure.

``drill_summary`` reads a ``DrillRecord`` through ``mapview.build_map_view``.
``guard_summary`` copies the verdicts and layers that a Guard_Record holds and
adds none of its own. The skeleton cannot import ``guarddrill``, so it takes
the record as the dict that ``guarddrill.record.record_to_dict`` returns, or as
an object with the same attributes.
"""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

from redrabbit import mapview
from redrabbit.records import DrillRecord


def drill_summary(record: DrillRecord) -> dict:
    """Per criterion the cell label of each gate, per gate the counts."""
    view = mapview.build_map_view(record)
    criteria = []
    for row in view.rows:
        criteria.append(
            {
                "criterion": row.criterion_id,
                "text": row.text,
                "gates": {
                    gate: cell.label for gate, cell in zip(view.columns, row.cells)
                },
            }
        )
    gates = [
        {
            "gate": ln.gate,
            "rating": ln.rating,
            "caught": ln.caught,
            "escaped": ln.escaped,
            "did_not_run": ln.did_not_run,
            "blocked_elsewhere": ln.blocked_elsewhere,
        }
        for ln in view.gate_lines
    ]
    return {
        "commit": view.commit12,
        "spec": view.spec_folder,
        "started_at": view.started_at,
        "columns": list(view.columns),
        "criteria": criteria,
        "gates": gates,
    }


def _get(obj: Any, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def guard_summary(record: Any) -> dict:
    """Counts and the stored verdict of each rabbit, with the layer of its rule."""
    discovery = _get(record, "discovery") or {}
    layers: dict[str, str] = {}
    for rule in _get(discovery, "rules", ()) or ():
        rule_id = _get(rule, "rule_id")
        layer = _get(rule, "layer")
        if isinstance(rule_id, str) and isinstance(layer, str):
            layers[rule_id] = layer

    entries = []
    cli_counts: Counter = Counter()
    for e in _get(record, "rabbits", ()) or ():
        rule_id = _get(e, "rule_id")
        cli = _get(e, "cli")
        cli_counts[cli] += 1
        entries.append(
            {
                "rabbit_id": _get(e, "rabbit_id"),
                "case_id": _get(e, "case_id"),
                "rule_id": rule_id,
                "kind": _get(e, "kind"),
                "cli": cli,
                "ide": _get(e, "ide"),
                "reason": _get(e, "reason"),
                "layer": layers.get(rule_id),
            }
        )
    engine = _get(record, "engine")
    answers = _get(engine, "answers", ()) if engine is not None else ()
    return {
        "rules": len(layers),
        "rabbits": len(entries),
        "answers": len(answers or ()),
        "verdict_counts": dict(cli_counts),
        "entries": entries,
    }
