"""Verifier of the published numbers (requirement 12).

``python -m guarddrill.census.verify --record <census-record.json> --published <folder>``

Checks, in this order, stopping at the first failure:

1. the folder holds exactly the two published files;
2. the Labels are unique and selected plus unselected equal ``listed``;
3. the view bytes equal ``encode_view(build_view(record))``;
4. the table bytes equal ``render_table(view)``;
5. each Commitment recomputes from the Salt, Label, url and sha;
6. each aggregate cell equals the sum of the per-Label cells.

Exit 0 on success, 1 on the first failure. A failure names the check and the
Label and never prints a url, a sha or the Salt. The verifier reads only its two
inputs, opens no network connection and writes nothing.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import (
    REPOSITORY_STATE_DID_NOT_RUN,
    REPOSITORY_STATE_DRILLED,
)
from .counts import OUTCOME_KEYS
from .publish import (
    PUBLISHED_JSON,
    TABLE_TXT,
    ViewError,
    build_view,
    decode_view,
    encode_view,
    render_table,
)
from .records import RecordError, commitment, decode_record

__all__ = ["CHECKS", "VerifyFailure", "verify", "main"]

CHECKS = (
    "files",
    "labels",
    "view",
    "table",
    "commitment",
    "aggregate",
)


class VerifyFailure:
    """The first failing check and, where one applies, the Label."""

    def __init__(self, check: str, label: str | None = None) -> None:
        self.check = check
        self.label = label

    def __str__(self) -> str:
        if self.label:
            return f"check failed: {self.check} (Label {self.label})"
        return f"check failed: {self.check}"


def _read_bytes(path: Path) -> bytes | None:
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def _first_differing_label(actual: bytes, expected_view: dict) -> str | None:
    try:
        got = decode_view(actual)
    except ViewError:
        return None
    exp_labels = {x["label"]: x for x in expected_view["labels"]}
    for lab in got["labels"]:
        if exp_labels.get(lab["label"]) != lab:
            return lab["label"]
    for name in exp_labels:
        if name not in {x["label"] for x in got["labels"]}:
            return name
    return None


def _aggregate_mismatch(view: dict, rec) -> str | None:
    """Return the name of the first aggregate cell that is not the sum of the Label cells."""
    agg = view["aggregate"]
    labels = view["labels"]
    drilled = [x for x in labels if x["state"] == REPOSITORY_STATE_DRILLED]
    not_run = [x for x in labels if x["state"] == REPOSITORY_STATE_DID_NOT_RUN]
    selected = len(labels)

    simple = {
        "selected": selected,
        "drilled": len(drilled),
        "did_not_run": len(not_run),
        "listed": view["listed"],
        "unselected_count": view["listed"] - selected,
        "copying_allowed_true": sum(1 for t in rec.labels if t.copying_allowed),
        "copying_allowed_false": sum(1 for t in rec.labels if not t.copying_allowed),
        "labels_with_git_hooks_dir": sum(1 for t in rec.labels if t.has_git_hooks_dir),
        "labels_with_note": sum(
            1 for t in rec.labels if t.counts is not None and t.counts.destructive_let_through
        ),
    }
    for key, want in simple.items():
        if agg.get(key) != want:
            return key

    by_reason = agg["did_not_run_by_reason"]
    for code in set(by_reason) | {c for x in labels for c in x["reasons"]}:
        if by_reason.get(code) != sum(1 for x in not_run if code in x["reasons"]):
            return "did_not_run_by_reason"
    with_reason = agg["drilled_with_reason"]
    for code in set(with_reason) | {c for x in labels for c in x["reasons"]}:
        if with_reason.get(code) != sum(1 for x in drilled if code in x["reasons"]):
            return "drilled_with_reason"
    per_layer = agg["labels_per_layer"]
    for layer in set(per_layer) | {c for x in labels for c in x["layers"]}:
        if per_layer.get(layer) != sum(1 for x in labels if layer in x["layers"]):
            return "labels_per_layer"
    named = agg["named"]
    counted = [x for x in drilled]
    for name in set(named) | {k for x in counted for k in x["named_failure_classes"]}:
        if named.get(name) != sum(1 for x in counted if x["named_failure_classes"].get(name)):
            return "named"
    by_class = agg["by_class"]
    names = set(by_class) | {c for x in counted for c in x["classes"]}
    for name in names:
        cell = by_class.get(name)
        if cell is None:
            return "by_class"
        for o in OUTCOME_KEYS:
            if cell.get(o) != sum(x["classes"].get(name, {}).get(o, 0) for x in counted):
                return "by_class"
        let_through = sum(
            1 for x in counted if x["classes"].get(name, {}).get("LET THROUGH", 0) > 0
        )
        if cell.get("labels_with_let_through") != let_through:
            return "by_class"
    return None


def verify(record_path, published_dir) -> VerifyFailure | None:
    """Run the checks in order. ``None`` means every check passed."""
    record_path = Path(record_path)
    folder = Path(published_dir)

    # 1. exactly the two files
    try:
        names = sorted(p.name for p in folder.iterdir())
    except OSError:
        return VerifyFailure("files")
    if names != sorted((PUBLISHED_JSON, TABLE_TXT)):
        return VerifyFailure("files")
    view_bytes = _read_bytes(folder / PUBLISHED_JSON)
    table_bytes = _read_bytes(folder / TABLE_TXT)
    record_bytes = _read_bytes(record_path)
    if view_bytes is None or table_bytes is None or record_bytes is None:
        return VerifyFailure("files")

    # 2. Labels unique, selected plus unselected equal listed
    try:
        rec = decode_record(record_bytes)
    except RecordError as exc:
        if "duplicate Label" in exc.message:
            return VerifyFailure("labels")
        return VerifyFailure("record")
    selected = [t.label for t in rec.labels]
    unselected = list(rec.unselected)
    all_labels = selected + unselected
    if len(set(all_labels)) != len(all_labels) or len(all_labels) != rec.listed:
        return VerifyFailure("labels")

    # 3. view bytes
    try:
        expected_view = build_view(rec)
    except (ValueError, TypeError):
        return VerifyFailure("view")
    if view_bytes != encode_view(expected_view).encode("utf-8"):
        return VerifyFailure("view", _first_differing_label(view_bytes, expected_view))
    try:
        view = decode_view(view_bytes)
    except ViewError:
        return VerifyFailure("view")

    # 4. table bytes
    if table_bytes != render_table(view).encode("utf-8"):
        return VerifyFailure("table")

    # 5. Commitments
    for t in rec.labels:
        if t.commitment != commitment(rec.salt, t.label, t.url, t.sha):
            return VerifyFailure("commitment", t.label)

    # 6. aggregate cells
    bad = _aggregate_mismatch(view, rec)
    if bad is not None:
        return VerifyFailure("aggregate")
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m guarddrill.census.verify")
    parser.add_argument("--record", required=True)
    parser.add_argument("--published", required=True)
    args = parser.parse_args(argv)
    failure = verify(args.record, args.published)
    if failure is not None:
        print(str(failure))
        return 1
    print("verified")
    return 0


if __name__ == "__main__":
    sys.exit(main())
