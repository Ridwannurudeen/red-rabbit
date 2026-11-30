"""Plain count structure of one drilled Label (CLI_Reading only).

Task 3.4 defines it here, with no dependency on ``records.py``. Task 4.1 can
reuse ``LabelCounts`` as the ``counts`` of a Terminal_Record, and ``to_dict``
gives the plain structure that ``publish.build_view`` accepts.
"""

from __future__ import annotations

from dataclasses import dataclass, field

OUTCOME_KEYS = ("HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN")
CONTROL_KEYS = ("ALLOWED", "BLOCKED")


@dataclass
class LabelCounts:
    # Failure_Class (Case_Family) -> Outcome -> count, Scored_Cases only.
    classes: dict[str, dict[str, int]] = field(default_factory=dict)
    # Controls apart: ALLOWED / BLOCKED.
    controls: dict[str, int] = field(default_factory=lambda: {k: 0 for k in CONTROL_KEYS})
    layers: tuple[str, ...] = ()
    rules_per_layer: dict[str, int] = field(default_factory=dict)
    findings: dict[str, int] = field(default_factory=dict)
    named_failure_classes: dict[str, bool] = field(default_factory=dict)
    destructive_let_through: bool = False
    # Private_Identifiers: guard file path, Rule_Id, Case_Id, Case_Family, exit code.
    # Never published.
    facts: tuple[dict, ...] = ()

    def to_dict(self) -> dict:
        return {
            "classes": {c: dict(v) for c, v in self.classes.items()},
            "controls": dict(self.controls),
            "layers": list(self.layers),
            "rules_per_layer": dict(self.rules_per_layer),
            "findings": dict(self.findings),
            "named_failure_classes": dict(self.named_failure_classes),
            "destructive_let_through": self.destructive_let_through,
            "facts": [dict(f) for f in self.facts],
        }
