"""The pinned Kiro tree and the working-tree proof table of ``--repo``.

Git supplies the names in the pinned ``.kiro`` folders. The working tree supplies
the trial rows of ``TRIALS.md``, the table ``How each Kiro feature is used`` of
``README.md`` and the pin of ``apps/line/exhibit-self/pin.json``. Every file is read as UTF-8 and
bounded. A missing piece is an ``InputError`` (exit code 2) that names it.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from redrabbit import _guard
from redrabbit.inputs import InputError
from redrabbit.report.sources import read_text_file

MAX_BYTES = 2_000_000
SPECS = ".kiro/specs"
STEERING = ".kiro/steering"
HOOKS = ".kiro/hooks"
AGENTS = ".kiro/agents"
TRIALS = "TRIALS.md"
README = "README.md"
PIN = "apps/line/exhibit-self/pin.json"
PROOF_HEADING = "## How each Kiro feature is used"
POWERS_TRIAL = "T9"
COMMIT = re.compile(r"[0-9a-f]{40}")
VERSION = re.compile(r"kiro-cli ([0-9]+(?:\.[0-9]+)+)")


@dataclass(frozen=True)
class ProofRow:
    feature: str
    how: str
    evidence: tuple[str, ...]  # repo-relative paths, or empty when the cell says pending
    pending: bool


@dataclass(frozen=True)
class Trail:
    specs: tuple[str, ...]
    steering: tuple[str, ...]
    hooks: tuple[str, ...]
    agents: tuple[str, ...]
    powers_trial: str  # the lead of the trial row of both powers, as TRIALS.md writes it
    kiro_cli_version: str
    proofs: tuple[ProofRow, ...]
    pin: str  # the exhibit pin commit of pin.json
    after_setup_commit: str  # pin.json, after_setup.source_commit


def _read(root: Path, name: str) -> str:
    return read_text_file(root / name, MAX_BYTES, f"--repo: {name}")


def _names(root: Path, commit: str, folder: str, *, directories: bool, suffix: str = "") -> tuple[str, ...]:
    prefix = folder + "/"
    try:
        listing = _guard.run_git(["ls-tree", "-z", "--full-tree", commit, "--", ":(literal)" + prefix],
                                 str(root), max_output_bytes=MAX_BYTES)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise InputError(f"--repo: cannot list {folder} at the exhibit pin") from exc
    if listing.returncode or not listing.stdout.endswith("\0"):
        raise InputError(f"--repo: cannot list {folder} at the exhibit pin")
    modes = {"040000"} if directories else {"100644", "100755"}
    found = []
    for entry in listing.stdout[:-1].split("\0"):
        metadata, _, path = entry.partition("\t")
        if metadata.partition(" ")[0] in modes and path.startswith(prefix) and path.endswith(suffix):
            found.append(path[len(prefix):])
    return tuple(sorted(found))


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _proofs(readme: str) -> tuple[ProofRow, ...]:
    lines = readme.split("\n")
    try:
        start = lines.index(PROOF_HEADING)
    except ValueError:
        raise InputError(f"--repo: {README} has no section `{PROOF_HEADING[3:]}`") from None
    rows: list[ProofRow] = []
    for line in lines[start + 1:]:
        if line.startswith("## "):
            break
        if not line.startswith("|"):
            continue
        cells = _cells(line)
        if len(cells) != 3 or set(cells[0]) <= set("-: ") or cells[0] == "Kiro feature":
            continue
        feature, how, evidence = cells
        paths = tuple(part.strip("` ") for part in evidence.split(",") if part.strip("` ").strip())
        pending = evidence.strip() == "pending"
        rows.append(ProofRow(feature, how, () if pending else paths, pending))
    if not rows:
        raise InputError(f"--repo: the table of {README} has no row")
    return tuple(rows)


def _trial(trials: str) -> tuple[str, str]:
    for line in trials.split("\n"):
        if line.startswith("|") and _cells(line)[0] == POWERS_TRIAL:
            status = _cells(line)[1]
            lead = status.split(", after")[0].split(":")[0].replace("`", "")
            found = VERSION.search(lead)
            if found is None:
                raise InputError(f"--repo: the {POWERS_TRIAL} row of {TRIALS} names no kiro-cli version")
            return lead, found.group(1)
    raise InputError(f"--repo: {TRIALS} has no {POWERS_TRIAL} row")


def read(root: Path) -> Trail:
    """The Trail of the working tree at ``root``."""
    lead, version = _trial(_read(root, TRIALS))
    try:
        pin = json.loads(_read(root, PIN))
        commit = pin["pin"]
        after = pin["after_setup"]["source_commit"]
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise InputError(f"--repo: {PIN} does not hold `pin` and `after_setup.source_commit`") from exc
    if not (isinstance(commit, str) and COMMIT.fullmatch(commit) and isinstance(after, str) and COMMIT.fullmatch(after)):
        raise InputError(f"--repo: {PIN} holds a commit that is not a full lower-case commit id")
    return Trail(
        specs=_names(root, commit, SPECS, directories=True),
        steering=_names(root, commit, STEERING, directories=False, suffix=".md"),
        hooks=_names(root, commit, HOOKS, directories=False, suffix=".json"),
        agents=_names(root, commit, AGENTS, directories=False, suffix=".json"),
        powers_trial=lead,
        kiro_cli_version=version,
        proofs=_proofs(_read(root, README)),
        pin=commit,
        after_setup_commit=after,
    )
