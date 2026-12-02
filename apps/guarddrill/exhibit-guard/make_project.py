"""Build a drillable project from one exhibit guard version.

    python make_project.py before|after DEST

DEST must not exist and must lie outside this repository. The result is a git repository with one
commit and the Engine's containment installed. The hook command runs `python` from PATH.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSIONS = ("before", "after")


def _git(args: list[str], cwd: Path) -> None:
    proc = subprocess.run(["git", *args], cwd=str(cwd), shell=False, capture_output=True,
                          encoding="utf-8", errors="replace", timeout=60)
    if proc.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} failed: {proc.stderr.strip()}")


def build(version: str, dest: Path) -> Path:
    from redrabbit import containment

    if version not in VERSIONS:
        raise SystemExit(f"version must be one of {VERSIONS}, got {version!r}")
    if dest.exists():
        raise SystemExit(f"{dest} already exists")
    source = HERE / version
    dest.mkdir(parents=True)
    for path in sorted(p for p in source.rglob("*") if p.is_file()):
        target = dest / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        text = path.read_text(encoding="utf-8")
        target.write_text(text, encoding="utf-8", newline="\n")
    for args in (["init", "-q"], ["config", "user.email", "drill@example.invalid"],
                 ["config", "user.name", "Drill"], ["config", "commit.gpgsign", "false"],
                 ["add", "-A"], ["commit", "-q", "-m", f"exhibit guard ({version})"]):
        _git(args, dest)
    containment.install(dest)
    return dest


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    print(build(argv[0], Path(argv[1]).resolve()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
