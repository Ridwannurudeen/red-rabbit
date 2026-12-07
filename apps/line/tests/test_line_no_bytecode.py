"""The slice drill writes no bytecode into the repository it drills, with no environment variable set.

The repository holds a copy of the Red Rabbit source, as in a self-drill or a fresh clone where the
drill runs from the checkout it drills. Python must not write ``__pycache__`` there after the drill's
before-snapshot, so the headcount passes on the first run. The headcount itself stays strict.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _line_support import APP, SKELETON, make_tmp

_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".hypothesis")


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=str(repo), check=True,
                   capture_output=True, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)


def _env(repo: Path, home: Path) -> dict[str, str]:
    """Parent environment that allows bytecode writing: no variable that turns it off."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX", "PYTHONPATH")}
    env["PYTHONPATH"] = os.pathsep.join([str(repo / "skeleton"), str(repo / "apps" / "line")])
    env["HOME"] = env["USERPROFILE"] = str(home)
    return env


def _run(repo: Path, env: dict[str, str], *args: str, bytecode: bool) -> subprocess.CompletedProcess:
    flags = [] if bytecode else ["-B"]
    return subprocess.run([sys.executable, *flags, *args], cwd=str(repo), env=env, capture_output=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL, shell=False,
                          timeout=600)


@pytest.fixture()
def world():
    repo = make_tmp("line-nobc-repo-")
    home = make_tmp("line-nobc-home-")
    shutil.copytree(SKELETON / "redrabbit", repo / "skeleton" / "redrabbit", ignore=_IGNORE)
    shutil.copytree(APP / "line", repo / "apps" / "line" / "line", ignore=_IGNORE)
    spec = repo / "specs" / "s"
    spec.mkdir(parents=True)
    (spec / "requirements.md").write_text(
        "# Requirements\n\n## Acceptance Criteria\n\n1. WHEN the value is read THEN the system SHALL give 1\n",
        encoding="utf-8", newline="\n")
    (repo / "mod.py").write_text("VALUE = 1\n", encoding="utf-8", newline="\n")
    (repo / "test_mod.py").write_text("import mod\n\n\ndef test_value():\n    assert mod.VALUE == 1\n",
                                      encoding="utf-8", newline="\n")
    _git(repo, "init", "-q")
    for key, value in (("user.email", "t@example.com"), ("user.name", "T"), ("commit.gpgsign", "false")):
        _git(repo, "config", key, value)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "init")
    rabbits = make_tmp("line-nobc-rabbits-")
    (rabbits / "rabbit-1.diff").write_text(
        "diff --git a/mod.py b/mod.py\n--- a/mod.py\n+++ b/mod.py\n@@ -1 +1 @@\n-VALUE = 1\n+VALUE = 2\n",
        encoding="utf-8", newline="\n")
    (rabbits / "rabbits.json").write_text(
        '{"rabbits": [{"diff": "rabbit-1.diff", "criterion": "1", "description": "value becomes 2"}]}',
        encoding="utf-8")
    env = _env(repo, home)
    done = _run(repo, env, "-m", "redrabbit", "containment", "install", str(repo), bytecode=False)
    assert done.returncode == 0, done.stderr
    yield repo, rabbits, env
    for path in (repo, home, rabbits):
        shutil.rmtree(path, ignore_errors=True)


def _pycaches(repo: Path, module: str) -> list[str]:
    """Every bytecode file in the repository that Python could not avoid writing before the entry code ran.

    Python compiles a package's ``__init__`` and the ``__main__`` module before running anything in them,
    so ``line/__init__`` and ``line/__main__`` (for ``python -m line``) and the modules ``redrabbit/__init__``
    imports eagerly (for ``python -m redrabbit``) are cached before the entry code can switch bytecode off.
    They exist before the drill's snapshot, so they cannot fail the headcount. They are the only files this
    list leaves out.
    """
    found = []
    for pyc in repo.rglob("*.pyc"):
        rel = pyc.relative_to(repo)
        if ".git" in rel.parts:
            continue
        if module == "line" and rel.parts[:4] == ("apps", "line", "line", "__pycache__") \
                and rel.name.startswith(("__init__.", "__main__.")):
            continue
        if module == "redrabbit" and rel.parts[:3] == ("skeleton", "redrabbit", "__pycache__"):
            continue
        found.append(str(rel))
    return sorted(found)


def _baseline_report(record: Path) -> str:
    """Each clean baseline's exit code, reason and output from the drill record: a red baseline's cause."""
    if not record.exists():
        return ""
    data = json.loads(record.read_text(encoding="utf-8"))
    parts = []
    for entry in data["baseline_answers"]:
        answer = entry["answer"]
        head = f"{entry['arm']} seed {entry['seed']}: exit {answer['exit_code']}, reason: {answer['reason']}"
        parts.append(f"{head}\nstdout:\n{answer['stdout_excerpt']}\nstderr:\n{answer['stderr_excerpt']}")
    return "\n\n".join(parts)


def _drill(repo: Path, rabbits: Path, env: dict[str, str], module: str) -> tuple[subprocess.CompletedProcess, str]:
    out = make_tmp("line-nobc-out-")
    try:
        done = _run(repo, env, "-m", module, "drill", "--repo", str(repo), "--spec", "specs/s",
                    "--rabbits", str(rabbits), "--out", str(out / "o"), "--gates", "examples", "full",
                    bytecode=True)
        return done, _baseline_report(out / "o" / "drill-record.json")
    finally:
        shutil.rmtree(out, ignore_errors=True)


@pytest.mark.parametrize("module", ["line", "redrabbit"])
def test_drill_writes_no_pycache_and_the_headcount_passes(world, module) -> None:
    repo, rabbits, env = world
    assert not _pycaches(repo, module)
    done, baselines = _drill(repo, rabbits, env, module)
    assert done.returncode == 0, f"clean baselines:\n{baselines}\nstdout:\n{done.stdout}\nstderr:\n{done.stderr}"
    assert _pycaches(repo, module) == []


def test_a_real_stray_file_still_fails_the_headcount(world) -> None:
    repo, rabbits, env = world
    # A committed conftest.py that writes a real stray file into the drilled repository.
    bomb = repo / "conftest.py"
    bomb.write_text(
        "import os\nfrom pathlib import Path\n\n\ndef pytest_sessionfinish(session):\n"
        f"    Path({str(repo)!r}, 'stray.txt').write_text('x')\n",
        encoding="utf-8", newline="\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "stray writer")
    done, baselines = _drill(repo, rabbits, env, "line")
    assert done.returncode == 1, f"clean baselines:\n{baselines}\nstdout:\n{done.stdout}\nstderr:\n{done.stderr}"
    assert "files changed since the drill started" in done.stderr
    assert (repo / "stray.txt").exists()
    assert _pycaches(repo, "line") == []
