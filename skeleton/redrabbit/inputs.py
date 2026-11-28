"""Input checks for the drill command: repo, spec, gate names and seeds.

Nothing here creates a worktree or writes a file. Every fault raises
``InputError`` (exit code 2) with a message that names the offending value.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from redrabbit import _guard
from redrabbit.replay import _git, _resolve_commit
from redrabbit.parser import parse_requirements
from redrabbit.records import Promise

GATE_NAMES = ("examples", "full", "reviewer")
# The gates that start kiro-cli and so cost credits. The one place that names them.
CREDIT_GATES: tuple[str, ...] = ("reviewer",)


def gates_spend_credits(gate_names: Sequence[str]) -> bool:
    """True when the gate list holds a gate that starts kiro-cli.

    Pure: it reads the names only, never an option value, an environment variable or a
    file, and it checks no name (``check_gate_names`` does that).
    """
    return any(name in CREDIT_GATES for name in gate_names)


class InputError(ValueError):
    """An input fault. The drill command exits with code 2."""


@dataclass(frozen=True)
class SpecInfo:
    spec_rel: str  # Repo-relative, "/" separators
    sha256: str  # of the requirements.md bytes
    criteria: tuple[Promise, ...]  # parse_requirements order


def resolve_repo(repo: Path) -> tuple[Path, str]:
    """Return (top-level path, 40-character commit of HEAD) or raise InputError."""
    repo = Path(repo)
    if not repo.is_dir():
        raise InputError(f"repo {str(repo)!r} is not a directory")
    try:
        proc = _git(["rev-parse", "--show-toplevel"], repo)
    except OSError as exc:
        raise InputError(f"repo {str(repo)!r}: cannot run git: {exc}") from exc
    top = proc.stdout.strip()
    if proc.returncode != 0 or not top:
        raise InputError(f"repo {str(repo)!r} is not a git working tree")
    try:
        sha = _resolve_commit(repo, "HEAD")
    except ValueError as exc:
        raise InputError(f"repo {str(repo)!r}: HEAD does not name a commit") from exc
    return Path(top), sha


def read_requirements(repo: Path, base_commit: str, spec: Path) -> SpecInfo:
    """Read ``requirements.md`` of the spec folder at the base commit and parse it."""
    import hashlib

    repo_real = Path(repo).resolve()
    spec_path = Path(spec)
    if not spec_path.is_absolute():
        spec_path = Path(repo) / spec_path
    spec_real = spec_path.resolve()
    try:
        rel = spec_real.relative_to(repo_real)
    except ValueError as exc:
        raise InputError(f"spec folder {str(spec)!r} lies outside the repo {str(repo)!r}") from exc
    spec_rel = rel.as_posix()
    if spec_rel == ".":
        spec_rel = ""
    req_path = f"{spec_rel}/requirements.md" if spec_rel else "requirements.md"

    proc = _guard.read_blob(f"{base_commit}:{req_path}", str(repo))
    if proc.returncode != 0 and b"larger than" in proc.stderr:
        raise InputError(
            f"spec folder {str(spec)!r}: requirements.md at commit {base_commit[:12]} "
            f"is larger than {_guard.MAX_BLOB_BYTES} bytes"
        )
    if proc.returncode != 0:
        raise InputError(
            f"spec folder {str(spec)!r} has no requirements.md at commit {base_commit[:12]}"
        )
    raw = proc.stdout
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise InputError(f"spec folder {str(spec)!r}: requirements.md is not valid UTF-8") from exc

    result = parse_requirements(text)
    warnings = "; ".join(w.message for w in result.warnings)
    suffix = f" ({warnings})" if warnings else ""
    if not result.promises:
        raise InputError(
            f"spec folder {str(spec)!r}: requirements.md has no acceptance criteria{suffix}"
        )
    seen: set[str] = set()
    for promise in result.promises:
        if promise.id in seen:
            raise InputError(
                f"spec folder {str(spec)!r}: criterion id {promise.id!r} is repeated{suffix}"
            )
        seen.add(promise.id)
    return SpecInfo(
        spec_rel=spec_rel,
        sha256=hashlib.sha256(raw).hexdigest(),
        criteria=tuple(result.promises),
    )


def check_gate_names(names: Sequence[str]) -> tuple[str, ...]:
    seen: list[str] = []
    for name in names:
        if name not in GATE_NAMES:
            raise InputError(
                f"unknown gate {name!r}; allowed gates are {', '.join(GATE_NAMES)}"
            )
        if name in seen:
            raise InputError(f"gate {name!r} is named twice")
        seen.append(name)
    return tuple(seen)


def check_seeds(seeds: Sequence[int]) -> tuple[int, ...]:
    if len(seeds) == 0:
        raise InputError("--seeds is empty; give at least one integer")
    seen: list[int] = []
    for seed in seeds:
        if seed in seen:
            raise InputError(f"seed {seed!r} is named twice")
        seen.append(seed)
    return tuple(seen)
