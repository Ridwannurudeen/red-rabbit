"""Replace machine-specific strings in a drill output file with neutral placeholders.

Usage: python sanitize_record.py <input> <output>

Only string substitutions are made, so keys, structure, verdicts, counts and dates are kept:
the sandbox's scratch worktrees become ``<WORKTREE-NN>`` and junit files ``<JUNIT-NN>`` (numbered
in order of first appearance), the venv copy becomes ``<VENV>``, the source copy ``<RR_SOURCE>``,
any other scratch folder ``<TMP>/<name>``, and the sync-folder name quoted in the spec
``<SYNC_FOLDER>``.
"""

from __future__ import annotations

import re
import sys

_NAME = r"[\w.@+-]+"
_TMP = "/" + "tmp/"


def sanitize(text: str) -> str:
    numbering: dict[str, str] = {}

    def numbered(kind: str):
        def sub(match: re.Match[str]) -> str:
            key = match.group(0)
            if key not in numbering:
                count = sum(1 for v in numbering.values() if v.startswith(f"<{kind}-")) + 1
                numbering[key] = f"<{kind}-{count:02d}>"
            return numbering[key]

        return sub

    text = re.sub(_TMP + "redrabbit-wt-" + _NAME, numbered("WORKTREE"), text)
    text = re.sub(_TMP + r"redrabbit-junit-[\w@+-]+\.xml", numbered("JUNIT"), text)
    text = text.replace("/opt/rr-venv", "<VENV>").replace("/opt/rr-source", "<RR_SOURCE>")
    text = re.sub(_TMP + "(" + _NAME + ")", r"<TMP>/\1", text)
    return text.replace("OneDrive", "<SYNC_FOLDER>")


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: sanitize_record.py <input> <output>", file=sys.stderr)
        return 2
    with open(argv[0], encoding="utf-8", newline="") as fh:
        text = fh.read()
    with open(argv[1], "w", encoding="utf-8", newline="") as fh:
        fh.write(sanitize(text))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))