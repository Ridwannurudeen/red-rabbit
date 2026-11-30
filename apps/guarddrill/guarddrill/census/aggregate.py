"""Aggregate of the per-Label records (requirements 5.5, 9.5 to 9.9, 13.7).

``aggregate`` is pure: it reads finalised Terminal_Records, sums every cell and
returns a plain dict. Every cell is a count over Labels or over Scored_Cases,
so the result does not depend on the order of the Labels. A Label with several
Reasons counts once under each, so per-reason counts may sum to more than the
DID NOT RUN count. Controls and the NOT DECIDED outcome stay in their own cells.
"""

from __future__ import annotations

from collections.abc import Iterable

from . import (
    FAILURE_CLASSES,
    NAMED_FAILURE_CLASSES,
    REASON_CODES,
    REPOSITORY_STATE_DID_NOT_RUN,
    REPOSITORY_STATE_DRILLED,
)
from .counts import OUTCOME_KEYS

__all__ = ["LAUNCHER_TRANSLATION_NOTE", "LAYER_NAMES", "aggregate"]

LAYER_NAMES = ("workspace_hook", "permission_rule", "git_hook")

LAUNCHER_TRANSLATION_NOTE = (
    "On Linux only the sh -c launcher variant can run, so the launcher "
    "translation class is measured through that one launcher."
)


def _ordered(vocabulary: tuple[str, ...], seen: Iterable[str]) -> tuple[str, ...]:
    """The vocabulary in its fixed order, then any other key in sorted order."""
    extra = sorted(set(seen) - set(vocabulary))
    return tuple(vocabulary) + tuple(extra)


def aggregate(per_label: Iterable, *, listed: int | None = None) -> dict:
    """Sum the finalised Terminal_Records into the aggregate.

    ``listed`` is the number of Entries of the Census_List. When it is omitted
    every listed Entry is selected, so ``unselected_count`` is 0.
    """
    records = list(per_label)
    selected = len(records)
    listed_n = selected if listed is None else listed
    if listed_n < selected:
        raise ValueError("listed must be at least the number of selected Labels")

    drilled = [r for r in records if r.state == REPOSITORY_STATE_DRILLED]
    not_run = [r for r in records if r.state == REPOSITORY_STATE_DID_NOT_RUN]
    counted = [r for r in drilled if r.counts is not None]

    class_names = _ordered(
        FAILURE_CLASSES, (c for r in counted for c in r.counts.classes)
    )
    by_class: dict[str, dict[str, int]] = {}
    for name in class_names:
        cell = {o: 0 for o in OUTCOME_KEYS}
        with_let_through = 0
        for r in counted:
            row = r.counts.classes.get(name, {})
            for o in OUTCOME_KEYS:
                cell[o] += row.get(o, 0)
            if row.get("LET THROUGH", 0) > 0:
                with_let_through += 1
        cell["labels_with_let_through"] = with_let_through
        by_class[name] = cell

    reason_names = _ordered(REASON_CODES, (c for r in records for c in r.reasons))
    did_not_run_by_reason = {
        code: sum(1 for r in not_run if code in set(r.reasons)) for code in reason_names
    }
    drilled_with_reason = {
        code: sum(1 for r in drilled if code in set(r.reasons)) for code in reason_names
    }

    layer_names = _ordered(LAYER_NAMES, (x for r in records for x in r.layers))
    labels_per_layer = {
        layer: sum(1 for r in records if layer in set(r.layers)) for layer in layer_names
    }

    named_names = _ordered(
        NAMED_FAILURE_CLASSES,
        (k for r in counted for k in r.counts.named_failure_classes),
    )
    named = {
        k: sum(1 for r in counted if r.counts.named_failure_classes.get(k, False))
        for k in named_names
    }

    return {
        "listed": listed_n,
        "selected": selected,
        "unselected_count": listed_n - selected,
        "drilled": len(drilled),
        "did_not_run": len(not_run),
        "did_not_run_by_reason": did_not_run_by_reason,
        "drilled_with_reason": drilled_with_reason,
        "by_class": by_class,
        "named": named,
        "launcher_translation_note": LAUNCHER_TRANSLATION_NOTE,
        "labels_per_layer": labels_per_layer,
        "labels_with_git_hooks_dir": sum(1 for r in records if r.has_git_hooks_dir),
        "copying_allowed_true": sum(1 for r in records if r.copying_allowed),
        "copying_allowed_false": sum(1 for r in records if not r.copying_allowed),
        "labels_with_note": sum(1 for r in counted if r.counts.destructive_let_through),
    }
