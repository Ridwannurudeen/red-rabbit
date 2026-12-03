"""Shared helpers for the report tests (feature: report).

Builders for a valid Drill_Record and the report view of a Harden_Record, a temporary-folder
fixture that refuses a path under OneDrive, a page parser built on
``html.parser``, and ``make_repo`` for tests that need a real git repository.

Nothing here starts kiro-cli, makes a network request or reads a global git
configuration. Every subprocess is an argument list with ``shell`` off.
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
from contextlib import contextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterator, NamedTuple

import pytest

from redrabbit.records import DrillRecord, drill_record_from_dict

# ---------------------------------------------------------------------------
# Temporary folders
# ---------------------------------------------------------------------------


def assert_not_onedrive(path: Path | str) -> None:
    """Fail when ``path`` lies under OneDrive (tech rule: no worktree under OneDrive)."""
    if "onedrive" in str(path).lower():
        raise AssertionError(f"temporary path must not lie under OneDrive: {path}")


def _clear_readonly_and_retry(func, path, _exc) -> None:
    os.chmod(path, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
    func(path)


def remove_tree(path: Path | str, attempts: int = 5) -> None:
    """Delete a temporary tree, including git's read-only object files on Windows."""
    path = Path(path)
    for attempt in range(attempts):
        if not path.exists():
            return
        try:
            shutil.rmtree(path, onexc=_clear_readonly_and_retry)
        except OSError:
            if attempt == attempts - 1:
                raise
            time.sleep(0.2 * (attempt + 1))


@contextmanager
def temp_folder(prefix: str = "rr-report-") -> Iterator[Path]:
    """A fresh folder under the system temp directory; removed on exit.

    Uses ``tempfile.mkdtemp`` and asserts that the path holds no ``OneDrive``.
    """
    path = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        assert_not_onedrive(path)
        yield path
    finally:
        remove_tree(path)


@pytest.fixture
def report_tmp() -> Iterator[Path]:
    """Pytest fixture over ``temp_folder``. Import it into a test module to use it."""
    with temp_folder() as path:
        yield path


# ---------------------------------------------------------------------------
# Git (real repository in a temp folder)
# ---------------------------------------------------------------------------

GIT_USER_NAME = "Red Rabbit Test"
GIT_USER_EMAIL = "test@example.invalid"
FIXED_GIT_DATE = "2026-01-02T03:04:05+0000"


def git_env() -> dict[str, str]:
    """Inherited environment with no global or system git configuration and no prompts."""
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_AUTHOR_DATE"] = FIXED_GIT_DATE
    env["GIT_COMMITTER_DATE"] = FIXED_GIT_DATE
    return env


def run_git(repo: Path | str, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    """Run ``git <args>`` in ``repo`` as an argument list, with ``git_env()``."""
    return subprocess.run(
        ["git", *args],
        cwd=str(repo),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=check,
        env=git_env(),
    )


class RepoInfo(NamedTuple):
    path: Path
    base_commit: str


DEFAULT_REPO_FILES: dict[str, str] = {
    "README.md": "# sample\n",
    "src/app.py": "def retry(n):\n    return n + 1\n",
}


def make_repo(tmp: Path | str, files: dict[str, str | bytes] | None = None) -> RepoInfo:
    """Create ``<tmp>/repo`` with one commit and return its path and commit sha.

    Repo-local ``user.name``, ``user.email`` and ``commit.gpgsign`` are set with
    their own git calls before the first commit. The environment names no global
    or system git configuration, and nothing here changes ``safe.bareRepository``.
    """
    tmp = Path(tmp)
    assert_not_onedrive(tmp)
    repo = tmp / "repo"
    repo.mkdir(parents=True, exist_ok=True)
    run_git(repo, "init", "-q")
    run_git(repo, "config", "user.name", GIT_USER_NAME)
    run_git(repo, "config", "user.email", GIT_USER_EMAIL)
    run_git(repo, "config", "commit.gpgsign", "false")
    run_git(repo, "config", "core.autocrlf", "false")
    for name, data in (DEFAULT_REPO_FILES if files is None else files).items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    run_git(repo, "add", "-A")
    run_git(repo, "commit", "-q", "-m", "init")
    return RepoInfo(repo, run_git(repo, "rev-parse", "HEAD").stdout.strip())


@functools.cache
def git_has_reftable() -> bool:
    """True when ``git init --ref-format=reftable`` succeeds (git 2.45+).

    The probe runs in a private temp folder under the strict Git profile inherited
    through ``run_git``'s ``git_env``, so it never reads a global or system config.
    """
    with temp_folder("rr-git-probe-reftable-") as path:
        return run_git(path, "init", "-q", "--ref-format=reftable", "r", check=False).returncode == 0


@functools.cache
def git_has_incremental_midx() -> bool:
    """True when ``git init r && git -C r multi-pack-index write --incremental`` exits 0 (git 2.47+).

    The probe runs in a private temp folder under the strict Git profile inherited
    through ``run_git``'s ``git_env``, so it never reads a global or system config.
    """
    with temp_folder("rr-git-probe-midx-") as path:
        if run_git(path, "init", "-q", "r", check=False).returncode != 0:
            return False
        return run_git(path / "r", "multi-pack-index", "write", "--incremental", check=False).returncode == 0


# ---------------------------------------------------------------------------
# Drill_Record builders
# ---------------------------------------------------------------------------

BASE_COMMIT = "0123456789abcdef0123456789abcdef01234567"
PATCH_ID = "abcdef0123456789"
SAMPLE_PATCH = (
    "diff --git a/src/app.py b/src/app.py\n"
    "--- a/src/app.py\n"
    "+++ b/src/app.py\n"
    "@@ -1,2 +1,2 @@\n"
    " def retry(n):\n"
    "-    return n + 1\n"
    "+    return n\n"
)
DEFAULT_CRITERIA: tuple[tuple[str, str], ...] = (
    ("AC-1", "The call is retried after a failure."),
    ("AC-2", "The delay doubles after each retry."),
)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def code_rabbit_dict(
    rabbit_id: str = "r1",
    promise_id: str = "AC-1",
    *,
    patch: str = SAMPLE_PATCH,
    claim: str = "returns n instead of n + 1",
    situation: str = "",
    status: str = "witnessed",
    patch_id: str = PATCH_ID,
) -> dict:
    return {
        "kind": "code",
        "rabbit_id": rabbit_id,
        "promise_id": promise_id,
        "patch": patch,
        "patch_id": patch_id,
        "claim": claim,
        "situation": situation,
        "status": status,
    }


def answer_dict(
    verdict: str = "CAUGHT",
    gate: str = "examples",
    seed: int = 0,
    *,
    reason: str = "",
    stdout_excerpt: str = "",
    stderr_excerpt: str = "",
    exit_code: int | None = None,
) -> dict:
    """The stored form of a GateAnswer (the ``gate`` form of ``records``)."""
    return {
        "verdict": verdict,
        "gate": gate,
        "commands": [["python", "-m", "pytest"]],
        "exit_code": (1 if verdict == "CAUGHT" else 0) if exit_code is None else exit_code,
        "duration_seconds": 0.5,
        "durations": [0.5],
        "stdout_excerpt": stdout_excerpt,
        "stderr_excerpt": stderr_excerpt,
        "reason": reason,
        "detail": {"seed": seed},
    }


def answer_entry(rabbit_id: str, gate: str, seed: int, answer: dict) -> dict:
    return {"rabbit_id": rabbit_id, "gate": gate, "seed": seed, "answer": answer}


def make_drill_dict(
    *,
    criteria: tuple[tuple[str, str], ...] | None = None,
    rabbits: list[dict] | None = None,
    answers: list[dict] | None = None,
    **overrides: Any,
) -> dict:
    """A small valid drill-record dict. ``overrides`` replace top-level keys."""
    crit = DEFAULT_CRITERIA if criteria is None else criteria
    rabs = [code_rabbit_dict()] if rabbits is None else rabbits
    if answers is None:
        answers = [
            answer_entry("r1", "examples", 0, answer_dict("ESCAPED", "examples", 0)),
            answer_entry("r1", "full", 0, answer_dict("CAUGHT", "full", 0)),
        ]
    d: dict[str, Any] = {
        "base_commit": BASE_COMMIT,
        "spec_file": ".kiro/specs/retry-backoff",
        "spec_hash": "f" * 64,
        "rabbits": rabs,
        "answers": answers,
        "baseline_answers": [],
        "worktree_paths": [],
        "planted_count": len(rabs),
        "started_at": "2026-01-02T03:04:05+00:00",
        "ended_at": "2026-01-02T03:09:05+00:00",
        "commands": [],
        "python_version": "3.12.0",
        "pytest_version": "8.0.0",
        "hypothesis_version": "6.150.0",
        "git_version": "2.54.0",
        "reviewer_answers_present": False,
        "plant_errors": {},
        "skipped_rabbit_ids": [],
        "remote_snapshot": {},
        "reviewer_settings": None,
        "repo_files_sha256": "",
        "repo_files_excluded": [],
        "criteria": [{"id": i, "text": t, "source_line": n + 1} for n, (i, t) in enumerate(crit)],
    }
    d.update(overrides)
    return d


def drill_record_bytes(d: dict) -> bytes:
    """The bytes of a Source_Record file: indent 2, UTF-8, LF, final newline."""
    return (json.dumps(d, indent=2, sort_keys=True) + "\n").encode("utf-8")


def make_drill_record(**kwargs: Any) -> DrillRecord:
    """A DrillRecord decoded by ``records.drill_record_from_dict`` from ``make_drill_dict``."""
    return drill_record_from_dict(json.loads(json.dumps(make_drill_dict(**kwargs))))


# ---------------------------------------------------------------------------
# Harden_Record v2 fixtures for the report view. Codec tests use the fixtures in test_harden_record.
# ---------------------------------------------------------------------------

PROOF_NAMES = ("base", "escape", "fresh", "collateral")
HARDEN_STATES = ("CLOSED", "NOT CLOSED", "NOT RUN")
PRIVATE_HARDEN_KEYS = (
    "repo",
    "planter_out",
    "record_file",
    "usage",
    "session",
    "isolation",
    "guard_refusals",
    "escapes",
    "kiro_cli_prefix",
)


def proof_dict(result: str = "passed", reason: str = "") -> dict:
    return {"result": result, "reason": reason, "cause": "", "runs": []}


def fresh_run_dict(
    arm: str = "examples", seed: int = 0, verdict: str = "CAUGHT", reason: str = ""
) -> dict:
    return {
        "arm": arm,
        "seed": seed,
        "label": f"{arm}-{seed}",
        "verdict": verdict,
        "exit_code": 1 if verdict == "CAUGHT" else 0,
        "tests_executed": 3,
        "failing_test_ids": [],
        "selected_test_ids": [],
        "executed_test_ids": [],
        "judge": None,
        "reason": reason,
    }


def fresh_rabbit_dict(
    rabbit_id: str = "fresh-p1-AC-1-r1",
    *,
    bug_shape: str = "returns n instead of n + 1",
    quote: str = "The call is retried after a failure.",
    diff: str = SAMPLE_PATCH,
    accepted: bool = True,
    applied: bool = True,
    runs: list[dict] | None = None,
) -> dict:
    return {
        "rabbit_id": rabbit_id,
        "planter_rabbit_id": "p1-AC-1-r1",
        "patch_id": PATCH_ID,
        "bug_shape": bug_shape,
        "quote": quote,
        "diff": diff,
        "accepted": accepted,
        "applied": applied,
        "reject_stage": "",
        "runs": [fresh_run_dict()] if runs is None else runs,
        "existing_runs": [],
    }


def harden_promise_dict(
    promise_id: str = "AC-1",
    position: int = 1,
    state: str = "CLOSED",
    *,
    failing_proof: str | None = None,
    reason: str | None = None,
    diff_bytes: bytes | None = None,
    fresh: list[dict] | None = None,
) -> dict:
    """One promise entry. The proofs follow ``state`` (CLOSED: four passed)."""
    if state not in HARDEN_STATES:
        raise ValueError(f"unknown state {state!r}")
    selected = state != "NOT RUN"
    proofs = {name: proof_dict("passed") for name in PROOF_NAMES}
    if state == "NOT RUN":
        proofs = {name: proof_dict("did not run", "not selected") for name in PROOF_NAMES}
        failing_proof = None
        reason = "not selected"
        diff_bytes = None
    elif state == "NOT CLOSED":
        failing_proof = failing_proof or "base"
        proofs[failing_proof if failing_proof in proofs else "base"] = proof_dict(
            "failed", "the proof failed"
        )
        reason = reason if reason is not None else "the proof failed"
    elif reason is None:
        reason = ""
    slug = f"p{position}-{promise_id}"
    return {
        "promise_id": promise_id,
        "promise_position": position,
        "selected": selected,
        "escaped_rabbit_ids": ["r1"] if selected else [],
        "session": {
            "ran": True if selected else "not started",
            "prompt_text": "PRIVATE-PROMPT-TEXT" if selected else "",
            "output_excerpt": "",
        },
        "files_written": [],
        "attempt": {"accepted": selected, "reason": "" if selected else "not selected", "paths": []},
        "diff_path": f"{slug}/proposed-tests.diff" if diff_bytes is not None else None,
        "diff": (
            {"sha256": sha256_hex(diff_bytes), "bytes": len(diff_bytes), "files": 1}
            if diff_bytes is not None
            else None
        ),
        "proofs": proofs,
        "fresh_rabbits": [] if fresh is None else fresh,
        "guard_refusals": {"count": 0, "first": [], "hardener": 0, "planter": 0},
        "isolation": {"worktrees": []},
        "state": state,
        "failing_proof": failing_proof,
        "reason": reason,
    }


def make_harden_dict(
    *,
    record_sha256: str | None = None,
    promises: list[dict] | None = None,
    **overrides: Any,
) -> dict:
    """A v2 report-view fixture with marker values in its private fields."""
    d: dict[str, Any] = {
        "version": "2",
        "repo": "PRIVATE-REPO-PATH",
        "base_commit": BASE_COMMIT,
        "spec_folder": ".kiro/specs/retry-backoff",
        "record_file": "PRIVATE-RECORD-FILE",
        "record_sha256": record_sha256 if record_sha256 is not None else "a" * 64,
        "planter_out": "PRIVATE-PLANTER-OUT",
        "fresh_requested": 1,
        "tests_path": "tests",
        "started_at": "2026-01-03T03:04:05+00:00",
        "ended_at": "2026-01-03T03:14:05+00:00",
        "kiro_cli_prefix": ["PRIVATE-KIRO-CLI"],
        "sessions_started": {"hardener": 1, "planter": 1, "total": 2},
        "usage": {"before": None, "after": None, "by_name": {}, "credits_used": None, "reason": ""},
        "headcount": {
            "result": "passed",
            "planted_count": 1,
            "counted_back_count": 1,
            "message": "",
        },
        "escapes": [],
        "isolation_notes": "",
        "stopped": None,
        "promises": (
            [
                harden_promise_dict("AC-1", 1, "CLOSED", diff_bytes=b"diff --git a/t b/t\n"),
                harden_promise_dict("AC-2", 2, "NOT RUN"),
            ]
            if promises is None
            else promises
        ),
    }
    d.update(overrides)
    return d


def harden_record_bytes(d: dict) -> bytes:
    return (json.dumps(d, indent=2) + "\n").encode("utf-8")


# ---------------------------------------------------------------------------
# Page parser
# ---------------------------------------------------------------------------


class Element(NamedTuple):
    tag: str
    attrs: dict[str, str | None]


class ParsedPage:
    """What ``html.parser`` found in a Page."""

    def __init__(self) -> None:
        self.elements: list[Element] = []
        self.text_nodes: list[str] = []  # outside <style> and <script>
        self.style_text: str = ""
        self.script_text: str = ""

    def tags(self, name: str) -> list[Element]:
        return [e for e in self.elements if e.tag == name]

    def ids(self) -> list[str]:
        return [str(e.attrs["id"]) for e in self.elements if e.attrs.get("id") is not None]

    def hrefs(self) -> list[str]:
        return [str(e.attrs["href"]) for e in self.elements if e.attrs.get("href") is not None]

    def classes(self) -> set[str]:
        out: set[str] = set()
        for e in self.elements:
            out.update(str(e.attrs.get("class") or "").split())
        return out

    def heading_levels(self) -> list[int]:
        return [int(e.tag[1]) for e in self.elements if len(e.tag) == 2 and e.tag[0] == "h" and e.tag[1].isdigit()]

    def attribute_names(self) -> set[str]:
        return {name for e in self.elements for name in e.attrs}

    def visible_text(self) -> str:
        return "".join(self.text_nodes)


class _PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.page = ParsedPage()
        self._raw: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.page.elements.append(Element(tag, dict(attrs)))
        if tag in ("style", "script"):
            self._raw = tag

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.page.elements.append(Element(tag, dict(attrs)))

    def handle_endtag(self, tag: str) -> None:
        if tag == self._raw:
            self._raw = None

    def handle_data(self, data: str) -> None:
        if self._raw == "style":
            self.page.style_text += data
        elif self._raw == "script":
            self.page.script_text += data
        else:
            self.page.text_nodes.append(data)


def parse_page(html: str) -> ParsedPage:
    """Parse a Page with ``html.parser`` and return its elements and text nodes."""
    parser = _PageParser()
    parser.feed(html)
    parser.close()
    return parser.page
