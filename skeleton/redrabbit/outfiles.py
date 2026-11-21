"""Atomic whole-file writes for the drill and render commands.

Files are UTF-8 without a byte order mark, with LF line endings. Each write
goes to a temporary file in the target folder and is then moved over the
target with ``os.replace``, so no partial file is ever visible and no
temporary file is left behind.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from redrabbit.records import DrillRecord, drill_record_to_dict


def write_text_file(path: Path, text: str) -> None:
    """Replace ``path`` with ``text`` (UTF-8, no BOM, LF only).

    Raises ``ValueError`` when ``text`` contains a carriage return.
    """
    if "\r" in text:
        raise ValueError("text must not contain a carriage return")
    target = Path(path)
    fd, tmp_name = tempfile.mkstemp(
        prefix=target.name + ".", suffix=".tmp", dir=str(target.parent)
    )
    try:
        # newline="" keeps LF as LF on Windows.
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.replace(tmp_name, target)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def write_record(path: Path, record: DrillRecord) -> None:
    """Write ``record`` as indented JSON with a final LF."""
    text = json.dumps(drill_record_to_dict(record), indent=2) + "\n"
    write_text_file(path, text)
