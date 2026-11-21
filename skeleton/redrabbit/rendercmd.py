"""The ``render`` command: write both maps again from a stored drill record."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from redrabbit import outfiles
from redrabbit.inputs import InputError
from redrabbit.maphtml import render_html
from redrabbit.maptext import render_text
from redrabbit.records import DrillRecord, drill_record_from_dict


def load_record(path: Path) -> DrillRecord:
    path = Path(path)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except OSError as exc:
        raise InputError(f"{path}: cannot read record: {exc}") from exc
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InputError(f"{path}: not a JSON drill record: {exc}") from exc
    try:
        return drill_record_from_dict(data)
    except (ValueError, TypeError, KeyError) as exc:
        raise InputError(f"{path}: not a valid drill record: {exc}") from exc


def run_render(args: argparse.Namespace) -> int:
    out = Path(args.out)
    try:
        record = load_record(args.record)
        text = render_text(record)
        html_text = render_html(record)
        out.mkdir(parents=True, exist_ok=True)
        outfiles.write_text_file(out / "promise-map.txt", text)
        outfiles.write_text_file(out / "promise-map.html", html_text)
    except (InputError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"maps written to {out}")
    return 0