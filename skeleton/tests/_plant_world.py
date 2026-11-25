"""Shared world for the planter tests: repositories, a run context and the stand-in command."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from _gitutil import git, install_containment, make_repo, remove_tree
from _plant_standins import PLANT_STANDIN
from redrabbit.drill import DrillLedger
from redrabbit.planter.plan import Limits, PlantPlan

SAMPLE_B_TESTS = ["tests/__init__.py", "tests/test_retry.py", "tests/test_props.py"]
SAMPLE_B_WITNESSES = [
    ".kiro/red-rabbit/witnesses/test_w1.py",
    ".kiro/red-rabbit/witnesses/card_w1.json",
    ".kiro/red-rabbit/v2/witness_ac1.py",
]
MARKER_HOOK = ".kiro/hooks/repo-marker.json"
SPEC = "specs/s"
REQUIREMENTS = (
    "# Requirements\n\n## Acceptance Criteria\n\n"
    "1. WHEN the value is read THEN the system SHALL give 1\n"
)


def repo_files() -> dict[str, str]:
    """A small repository shaped like sample B: sources, tests, old witnesses and a hook."""
    files = {
        "pkg/__init__.py": "",
        "pkg/mod.py": "VALUE = 1\n\n\ndef read():\n    return VALUE\n",
        f"{SPEC}/requirements.md": REQUIREMENTS,
        MARKER_HOOK: json.dumps({"version": "v1", "hooks": []}),
    }
    for path in SAMPLE_B_TESTS + SAMPLE_B_WITNESSES:
        files[path] = "x = 1\n"
    return files


MULTI_MAX = 3


def multi_mod(history: bool) -> str:
    """``pkg/mod.py`` of the ``multi`` stand-in world: a constant and a reader per promise."""
    lines = ["BASE = 1", f"H = {2 if history else 1}"]
    lines += [f"V{k} = 1" for k in range(1, MULTI_MAX + 1)]
    for k in range(1, MULTI_MAX + 1):
        lines += ["", "", f"def read{k}():", f"    return V{k} * BASE"]
    return "\n".join(lines) + "\n"


def multi_files(n: int) -> dict[str, str]:
    """A repository of ``n`` promises where a rabbit of promise k breaks the witness of k only."""
    files = repo_files()
    files["pkg/mod.py"] = multi_mod(True)
    files[f"{SPEC}/requirements.md"] = "# Requirements\n\n## Acceptance Criteria\n\n" + "".join(
        f"{k}. WHEN clause {k} is read THEN the system SHALL give 1\n" for k in range(1, n + 1)
    )
    files["tests/test_retry.py"] = "from pkg.mod import read1\n\n\ndef test_read1():\n    assert read1() == 1\n"
    return files


def make_multi_world(n: int) -> "PlantWorld":
    """A world whose HEAD holds ``H = 1`` after an older commit that held ``H = 2``."""
    w = PlantWorld(multi_files(n))
    (w.repo / "pkg" / "mod.py").write_text(multi_mod(False), encoding="utf-8", newline="")
    git(w.repo, "add", "-A")
    git(w.repo, "commit", "-q", "-m", "fix")
    w.sha = git(w.repo, "rev-parse", "HEAD").stdout.strip()
    return w


def make_world_repo(files: dict[str, str] | None = None) -> tuple[Path, str]:
    """A real temporary repository with containment installed; returns (path, base commit)."""
    repo, sha = make_repo(repo_files() if files is None else files)
    install_containment(repo)
    return repo, sha


@dataclass
class FakeContext:
    """What ``run_session`` reads from the pipeline's run context."""

    plan: PlantPlan
    ledger: DrillLedger
    scratch_store: Path
    limits: Limits
    sessions: list = field(default_factory=list)
    removal_error: str | None = None


def standin_prefix(folder: Path) -> list[str]:
    """``[sys.executable, <script in a folder whose name has a space>]``."""
    home = Path(folder) / "stand in"
    home.mkdir(parents=True, exist_ok=True)
    script = home / "plant_standin.py"
    script.write_text(PLANT_STANDIN, encoding="utf-8")
    return [sys.executable, str(script)]


class PlantWorld:
    """A repository, a scratch folder, the stand-in command and a run context."""

    def __init__(self, files: dict[str, str] | None = None, session_limit: int = 60) -> None:
        self.scratch = Path(tempfile.mkdtemp(prefix="rr-test-plant-"))
        self.repo, self.sha = make_world_repo(files)
        self.prefix = standin_prefix(self.scratch)
        self.log = self.scratch / "standin.jsonl"
        store = self.scratch / "store"
        store.mkdir()
        plan = PlantPlan(
            repo=self.repo, base_commit=self.sha, spec_folder=SPEC, requirements_sha256="0" * 64,
            promises=(), selected_ids=(), out=self.scratch / "out", kiro_cli=tuple(self.prefix),
        )
        self.ctx = FakeContext(plan, DrillLedger(), store, Limits(session=session_limit))

    def script(self, monkeypatch, **script) -> None:
        """Point the stand-in at its log and give it its script."""
        monkeypatch.setenv("RR_STANDIN_LOG", str(self.log))
        monkeypatch.setenv("RR_PLANT_SCRIPT", json.dumps(script))

    def launches(self) -> list[dict]:
        if not self.log.exists():
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [r for r in (json.loads(line) for line in fh if line.strip()) if not r.get("usage")]

    def worktrees(self) -> int:
        return git(self.repo, "worktree", "list", "--porcelain").stdout.count("worktree ")

    def live_entries(self) -> list[str]:
        from redrabbit import live

        folder = live.live_dir(self.repo)
        return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []

    def close(self) -> None:
        remove_tree(self.repo)
        remove_tree(self.scratch)


@pytest.fixture
def no_real_kiro(monkeypatch):
    """Remove every ``PATH`` entry that holds a ``kiro-cli`` executable."""
    kept = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and any(
            os.path.exists(os.path.join(entry, name))
            for name in ("kiro-cli", "kiro-cli.exe", "kiro-cli.cmd", "kiro-cli.bat")
        ):
            continue
        kept.append(entry)
    monkeypatch.setenv("PATH", os.pathsep.join(kept))
    assert shutil.which("kiro-cli") is None


# ----------------------------------------------------------------- full runs through replay.main

USAGE_ANSWERS = ["pool: 1.00/100 credits used", "pool: 1.50/100 credits used"]


def _path_without_kiro() -> str:
    kept = []
    for entry in os.environ.get("PATH", "").split(os.pathsep):
        if entry and any(
            os.path.exists(os.path.join(entry, name))
            for name in ("kiro-cli", "kiro-cli.exe", "kiro-cli.cmd", "kiro-cli.bat")
        ):
            continue
        kept.append(entry)
    return os.pathsep.join(kept)


def run_plant_cli(
    w: PlantWorld, script: dict, per: int = 3, select=None, controls: bool = False,
    out: Path | None = None,
) -> tuple[int, Path]:
    """``python -m redrabbit plant`` through ``replay.main`` with the stand-in as ``--kiro-cli``.

    The environment is patched for the call only, so this works inside a Hypothesis test.
    Only the three keys are set and restored: a full-environment snapshot restore would drop
    a natively inherited empty Git config value on Windows.
    """
    from redrabbit.replay import main

    out = Path(out) if out is not None else w.scratch / "out"
    argv = [
        "plant", "--repo", str(w.repo), "--spec", SPEC, "--out", str(out),
        "--confirm-credits", "--per-promise", str(per),
    ]
    for pid in select or []:
        argv += ["--promise", str(pid)]
    if controls:
        argv.append("--controls")
    argv += ["--kiro-cli", *w.prefix]
    env = {
        "RR_STANDIN_LOG": str(w.log),
        "RR_PLANT_SCRIPT": json.dumps(script),
        "PATH": _path_without_kiro(),
    }
    with pytest.MonkeyPatch.context() as mp:
        for key, value in env.items():
            mp.setenv(key, value)
        assert shutil.which("kiro-cli") is None
        return main(argv), out


def standin_pids(w: PlantWorld) -> list[str]:
    """Process ids of Python processes whose command line names this world's stand-in script."""
    import subprocess

    marker = str(w.prefix[1])
    if sys.platform == "win32":
        ps = (
            "Get-CimInstance Win32_Process | Where-Object { $_.Name -like 'python*' -and "
            "$_.CommandLine -and $_.CommandLine.Contains('" + marker.replace("'", "''") + "') } "
            "| ForEach-Object { $_.ProcessId }"
        )
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, encoding="utf-8", errors="replace",
        )
        return done.stdout.split()
    found = []
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            cmd = (entry / "cmdline").read_bytes().decode("utf-8", errors="replace")
        except OSError:
            continue
        if marker in cmd and entry.name != str(os.getpid()):
            found.append(entry.name)
    return found


def failing_witness_files(w: PlantWorld, out: Path, diff_name: str | None) -> set[str]:
    """Re-apply ``out/<diff_name>`` in a fresh stripped copy of the base commit, run every written
    ``witnesses/test_w*.py`` there and return the names of the witness files that fail.

    The copy is a ``git archive`` of the base commit in a temporary folder (not a worktree), so no
    worktree is left behind. ``diff_name`` of None runs the witnesses on the base itself.
    """
    import io
    import subprocess
    import tarfile

    from redrabbit.planter.strip import strip_tree

    root = Path(tempfile.mkdtemp(prefix="rr-test-reapply-"))
    try:
        data = subprocess.run(
            ["git", "archive", "--format=tar", w.sha], cwd=str(w.repo), capture_output=True, check=True,
        ).stdout
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            tar.extractall(root, filter="data")
        strip_tree(root)
        if diff_name is not None:
            done = subprocess.run(
                ["git", "apply", "--whitespace=nowarn", str(Path(out) / diff_name)], cwd=str(root),
                capture_output=True, encoding="utf-8", errors="replace",
            )
            assert done.returncode == 0, done.stderr
        witness_dir = root / ".rr-witness"
        witness_dir.mkdir()
        names = sorted(p.name for p in (Path(out) / "witnesses").glob("test_w*.py"))
        for name in names:
            (witness_dir / name).write_bytes((Path(out) / "witnesses" / name).read_bytes())
        if not names:
            return set()
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--tb=no", "-rfE",
             *[f".rr-witness/{n}" for n in names]],
            cwd=str(root), capture_output=True, encoding="utf-8", errors="replace",
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        failed = set()
        for line in done.stdout.splitlines():
            if line.startswith(("FAILED ", "ERROR ")):
                node = line.split(" ", 1)[1].split("::", 1)[0].replace("\\", "/")
                failed.add(node.rsplit("/", 1)[-1])
        if done.returncode not in (0, 1):
            raise AssertionError(f"witness run did not finish: {done.returncode}\n{done.stdout}")
        return failed
    finally:
        remove_tree(root)
