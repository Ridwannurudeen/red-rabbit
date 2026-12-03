"""``GuardProvider``: plugs one Guard_Record into the shell of the report.

It follows the ``redrabbit.report.plan.Provider`` protocol: ``kind``,
``sources()``, ``cards(ledger)`` and ``pages(ctx)``. The Source_Record is read
once by the caller; its hash and Run_Id come from the original bytes. The label
is the generated ``Guard <n>`` and is never read from a record or a flag.
"""

from __future__ import annotations

import re
from typing import Mapping, Sequence

from guarddrill.record import GuardRecord
from guarddrill.report.guardpage import build_guard_page, layer_cards
from guarddrill.report.guardview import GuardView, build_guard_view
from redrabbit.report import allow, shell
from redrabbit.report.plan import BuildContext, Card, SourceInfo
from redrabbit.report.sources import SourceFile
from redrabbit.report.text import NumberLedger, h

_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def default_label(n: int) -> str:
    """The public label of the n-th guard record."""
    return f"Guard {n}"


def page_name(n: int) -> str:
    return f"guard-{n}.html"


def _date(started_at: str) -> str:
    """The date part of ``started_at`` when it starts with ``YYYY-MM-DD``, else the whole text."""
    head = started_at[:10]
    return head if _DATE_RE.fullmatch(head) else started_at


class GuardProvider:
    kind = "guard"

    def __init__(self, source: SourceFile, record: GuardRecord, label: str, n: int) -> None:
        if n < 1:
            raise ValueError("a guard position starts at 1")
        self._source = source
        self._label = label
        self._n = n
        self._head_commit = record.head_commit
        self._view: GuardView = build_guard_view(record, label)

    @property
    def view(self) -> GuardView:
        return self._view

    def sources(self) -> Sequence[SourceInfo]:
        s = self._source
        return (SourceInfo(kind=self.kind, run_id=s.run_id, sha256=s.sha256, location=s.location, name=s.name),)

    def labels(self) -> tuple[str, ...]:
        """The exact row labels that the page generates from the Rule positions (``R01``, ``R02``, ...).

        The report admits these labels by value, for this build only (Requirement 15.11).
        """
        return tuple(row.label for row in self._view.rows)

    def commits(self) -> tuple[str, ...]:
        """The commit id of the record whose 12-character prefix the page shows as HEAD."""
        return (self._head_commit,)

    def _privacy(self) -> allow.Privacy:
        """The Privacy_Record in force and what this provider adds (Requirement 15.11): the fixed
        labels of this package, its row labels, the digests of its record and its HEAD commit."""
        return allow.current().merged(allow.of_providers([self]))

    def cards(self, ledger: NumberLedger) -> Sequence[Card]:
        with allow.using(self._privacy()):
            return self._cards(ledger)

    def _cards(self, ledger: NumberLedger) -> Sequence[Card]:
        view = self._view
        # The card lists the layers that ran: those with recorded execution evidence, each as a
        # layer card of the page. A discovered layer with no such evidence stays on the page (as
        # NOT RATED) but is not a run.
        ran = [line for line in view.layers if line.layer in view.ran_layers]
        rows = (
            ("Date", h(_date(view.started_at))),
            ("Run id", '<code class="rr-hash">' + h(self._source.run_id) + "</code>"),
            ("Layers", layer_cards(ran, ledger, {}) if ran else "none"),
        )
        return (
            Card(
                kind=self.kind,
                heading=h(view.label),
                rows=rows,
                link_name=page_name(self._n),
            ),
        )

    def pages(self, ctx: BuildContext) -> Mapping[str, str]:
        with allow.using(self._privacy()):
            return self._pages(ctx)

    def _pages(self, ctx: BuildContext) -> Mapping[str, str]:
        name = page_name(self._n)
        page = build_guard_page(self._view, name, ctx.ledger)
        return {name: shell.render(page, ctx.nav, ctx.base_url)}
