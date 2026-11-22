"""Candidate slots: source copies, slot seeding and reading, slot refusals, git-computed diffs."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from redrabbit.planter.claims import SLOT_NAME_RE, Claim, rabbit_id
from redrabbit.planter.rules import is_source_path, is_test_path

SEED_LIMIT_BYTES = 4 * 1024 * 1024
MAX_SLOT_FILE_BYTES = 1_048_576
MAX_SLOT_FILES_READ = 200
_MESSAGE_LIMIT = 300
_SLOT_RE = re.compile(SLOT_NAME_RE)
_SOURCES_DIR = "sources"


@dataclass(frozen=True)
class SourceCopies:
    folder: Path
    paths: tuple[str, ...]
    total_bytes: int
    seeded: bool


@dataclass(frozen=True)
class SlotFault:
    stage: str
    reason: str
    files: Mapping[str, bytes] = field(default_factory=dict)


@dataclass(frozen=True)
class Candidate:
    k: int
    rabbit_id: str
    slot: str
    claim: Claim | None
    diff_text: str | None
    stage: str | None
    fault: str | None
    refused_files: Mapping[str, bytes] = field(default_factory=dict)


@dataclass(frozen=True)
class DiffResult:
    kind: str  # "diff", "no change" or "error"
    text: str
    message: str


def _cut(text: str) -> str:
    return text[:_MESSAGE_LIMIT]


def collect_sources(root: Path, store: Path) -> SourceCopies:
    """Keep one byte copy of every Source_Rule file under ``root``; never follow links."""
    root = Path(root)
    folder = Path(store) / _SOURCES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    found: dict[str, bytes] = {}
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        rel_dir = Path(current).relative_to(root).as_posix()
        if rel_dir == ".":
            rel_dir = ""
            dirnames[:] = [d for d in dirnames if d != ".git"]
            filenames = [f for f in filenames if f != ".git"]
        dirnames.sort()
        for name in sorted(filenames):
            rel = f"{rel_dir}/{name}" if rel_dir else name
            full = Path(current) / name
            try:
                if not stat.S_ISREG(os.lstat(full).st_mode):
                    continue
            except OSError:
                continue
            if not is_source_path(rel):
                continue
            try:
                found[rel] = full.read_bytes()
            except OSError:
                continue
    for rel, data in found.items():
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    total = sum(len(v) for v in found.values())
    return SourceCopies(folder, tuple(sorted(found)), total, total <= SEED_LIMIT_BYTES)


def seed_slots(scratch: Path, copies: SourceCopies, count: int) -> None:
    """Copy each base file to ``candidate-<k>/<repo path>``; seed nothing above the limit."""
    if not copies.seeded:
        return
    for k in range(1, count + 1):
        for rel in copies.paths:
            target = Path(scratch) / f"candidate-{k}" / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(copies.folder / rel, target)


def read_slots(scratch: Path) -> dict[str, dict[str, bytes | str]]:
    """Read each slot: repo path to bytes, or to a fault text for a file that is not regular."""
    scratch = Path(scratch)
    slots: dict[str, dict[str, bytes | str]] = {}
    try:
        names = sorted(os.listdir(scratch))
    except OSError:
        return slots
    for name in names:
        if not _SLOT_RE.fullmatch(name):
            continue
        slot_dir = scratch / name
        try:
            if not stat.S_ISDIR(os.lstat(slot_dir).st_mode):
                continue
        except OSError:
            continue
        files: dict[str, bytes | str] = {}
        read = 0
        for current, dirnames, filenames in os.walk(slot_dir, followlinks=False):
            dirnames.sort()
            rel_dir = Path(current).relative_to(slot_dir).as_posix()
            rel_dir = "" if rel_dir == "." else rel_dir
            for d in list(dirnames):
                if os.path.islink(Path(current) / d):
                    dirnames.remove(d)
                    files[f"{rel_dir}/{d}" if rel_dir else d] = "not a regular file"
            for fname in sorted(filenames):
                rel = f"{rel_dir}/{fname}" if rel_dir else fname
                full = Path(current) / fname
                try:
                    mode = os.lstat(full).st_mode
                except OSError as exc:
                    files[rel] = f"unreadable: {exc}"
                    continue
                if not stat.S_ISREG(mode):
                    files[rel] = "not a regular file"
                    continue
                if read >= MAX_SLOT_FILES_READ:
                    continue
                read += 1
                try:
                    with open(full, "rb") as fh:
                        files[rel] = fh.read(MAX_SLOT_FILE_BYTES + 1)
                except OSError as exc:
                    files[rel] = f"unreadable: {exc}"
        slots[name] = files
    return slots


def normalise_edit(base: bytes, edited: bytes) -> bytes:
    """Bring an edit to the line endings and final-newline state of its base copy."""
    crlf = base.count(b"\r\n")
    lf_only = base.count(b"\n") - crlf
    out = edited
    if crlf == 0 or lf_only == 0:
        out = out.replace(b"\r\n", b"\n")
        if crlf > 0:
            out = out.replace(b"\n", b"\r\n")
    if base.endswith(b"\n"):
        if not out.endswith(b"\n") and out:
            out += b"\r\n" if base.endswith(b"\r\n") else b"\n"
    elif out.endswith(b"\n"):
        out = out[:-2] if out.endswith(b"\r\n") else out[:-1]
    return out


def compute_diff(changed: Mapping[str, tuple[bytes, bytes]]) -> DiffResult:
    """Let git compute the diff of base bytes against edits, for the changed paths only."""
    work = Path(tempfile.mkdtemp(prefix="rr-diff-"))
    try:
        for rel, (base, edit) in changed.items():
            for side, data in (("a", base), ("b", edit)):
                target = work / side / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
        (work / "a").mkdir(exist_ok=True)
        (work / "b").mkdir(exist_ok=True)
        out_path = work / "git-output.bin"
        with open(out_path, "wb") as out:
            try:
                proc = subprocess.run(
                    [
                        "git", "-c", "core.autocrlf=false", "-c", "diff.suppressBlankEmpty=false",
                        "diff", "--no-index", "--no-color", "--no-ext-diff", "--no-textconv",
                        "--no-prefix", "a", "b",
                    ],
                    cwd=str(work),
                    stdout=out,
                    stderr=subprocess.PIPE,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
            except OSError as exc:
                return DiffResult("error", "", _cut(f"git could not run: {exc}"))
        if proc.returncode == 0:
            return DiffResult("no change", "", "no change")
        if proc.returncode != 1:
            return DiffResult("error", "", _cut(proc.stderr.strip() or f"git exit {proc.returncode}"))
        with open(out_path, "rb") as fh:
            raw = fh.read()
        try:
            return DiffResult("diff", raw.decode("utf-8"), "")
        except UnicodeDecodeError:
            return DiffResult("error", "", "diff is not UTF-8")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _slot_number(slot: str) -> int:
    return int(slot.rsplit("-", 1)[1])


def build_candidates(
    position: int,
    promise_id: str,
    copies: SourceCopies,
    slots: Mapping[str, Mapping[str, bytes | str]],
    claims: list[Claim],
    claim_faults: Mapping[str, str],
    per_promise: int,
) -> list[Candidate]:
    """Apply the slot refusals and compute the diff of each live candidate."""
    base_paths = set(copies.paths)
    by_slot = {c.candidate: c for c in claims}
    names = {n for n in slots if _SLOT_RE.fullmatch(n)}
    names |= {c.candidate for c in claims}
    names |= {n for n in claim_faults if _SLOT_RE.fullmatch(n)}
    result: list[Candidate] = []
    for slot in sorted(names, key=_slot_number):
        k = _slot_number(slot)
        if not 1 <= k <= 999:
            continue
        rid = rabbit_id(position, promise_id, k)
        files = slots.get(slot, {})
        claim = by_slot.get(slot)

        def refuse(stage: str, reason: str, kept: Mapping[str, bytes]) -> Candidate:
            return Candidate(k, rid, slot, claim, None, stage, reason, dict(kept))

        raw_bytes = {p: v for p, v in files.items() if isinstance(v, bytes)}
        if k > per_promise:
            result.append(refuse("slot", "over the per-promise cap", raw_bytes))
            continue

        changed: dict[str, tuple[bytes, bytes]] = {}
        kept: dict[str, bytes] = {}
        fault: str | None = None
        for path in sorted(files):
            value = files[path]
            if path not in base_paths:
                if fault is None:
                    suffix = " (test file)" if is_test_path(path) else ""
                    fault = f"creates a file: {path}{suffix}"
                if isinstance(value, bytes):
                    kept[path] = value
                continue
            if isinstance(value, str):
                if fault is None:
                    fault = f"{value}: {path}"
                continue
            if len(value) > MAX_SLOT_FILE_BYTES:
                if fault is None:
                    fault = "slot file too large"
                kept[path] = value
                continue
            base = (copies.folder / path).read_bytes()
            edit = normalise_edit(base, value)
            if edit != base:
                changed[path] = (base, edit)
                kept[path] = value
        if fault is not None:
            for path, (_, _) in changed.items():
                kept.setdefault(path, raw_bytes.get(path, b""))
            result.append(refuse("slot", fault, kept))
            continue
        if changed and claim is None:
            reason = claim_faults.get(slot)
            if reason is not None:
                result.append(refuse("claim", reason, kept))
            else:
                result.append(refuse("slot", "no claim for this candidate", kept))
            continue
        if not changed:
            if claim is not None:
                result.append(refuse("slot", "no change", {}))
            continue
        diff = compute_diff(changed)
        if diff.kind == "diff":
            result.append(Candidate(k, rid, slot, claim, diff.text, None, None, {}))
        elif diff.kind == "no change":
            result.append(refuse("slot", "no change", {}))
        else:
            result.append(refuse("diff", diff.message, kept))
    return result
