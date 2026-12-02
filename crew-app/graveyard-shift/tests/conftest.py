"""Shared helpers. A stand-in ``redrabbit`` module lets the runner tests run with no real drill."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent
SAMPLES = Path(__file__).resolve().parent / "samples"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

from graveyard_shift.config import validate_config  # noqa: E402

FAKE_MAIN = '''\
import json, os, sys, time

argv = sys.argv[1:]
log = os.environ.get("FAKE_RR_ARGV_LOG")
if log and argv[:1] != ["containment"]:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv) + "\\n")
mode = os.environ.get("FAKE_RR_MODE", "ok")


def opt(name):
    return argv[argv.index(name) + 1]


if argv[:2] == ["containment", "install"]:
    clog = os.environ.get("FAKE_RR_CONTAINMENT_LOG")
    if clog:
        with open(clog, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(argv) + "\\n")
    if mode == "contfail":
        sys.stderr.write("error: refusing to install while a rabbit is live\\n")
        sys.exit(1)
    if mode == "nomodule":
        sys.stderr.write("No module named redrabbit\\n")
        sys.exit(1)
    if mode == "contsleep":
        time.sleep(30)
    sys.exit(0)
if os.environ.get("FAKE_RR_REQUIRE_CONTAINMENT"):
    clog = os.environ.get("FAKE_RR_CONTAINMENT_LOG")
    if not clog or not os.path.exists(clog):
        sys.stderr.write("error: containment is missing or invalid:\\n  - pre-commit: missing\\n")
        sys.exit(1)
if mode == "exit2":
    sys.stderr.write("error: the spec folder is wrong\\n")
    sys.exit(2)
if mode == "fail":
    sys.stderr.write("Traceback at C:\\\\Users\\\\bob\\\\x.py token=abcd1234efgh /home/alice/y.py\\n")
    sys.exit(1)
if mode == "nomodule":
    sys.stderr.write("No module named redrabbit\\n")
    sys.exit(1)
if mode == "sleep":
    time.sleep(30)
    sys.exit(0)
out = opt("--out")
existed = os.path.isdir(out) and not os.path.islink(out)
os.makedirs(out, exist_ok=True)
with open(os.path.join(out, "out-existed.txt"), "w", encoding="utf-8") as fh:
    fh.write("yes" if existed else "no")
if mode == "norecord":
    sys.exit(0)
if mode == "badjson":
    with open(os.path.join(out, "drill-record.json"), "w", encoding="utf-8") as fh:
        fh.write("{not json")
    sys.exit(0)
if mode == "deepjson":
    with open(os.path.join(out, "drill-record.json"), "w", encoding="utf-8") as fh:
        fh.write("[" * 20000 + "0" + "]" * 20000)
    sys.exit(0)
with open(os.environ["FAKE_RR_RECORD"], encoding="utf-8") as src:
    data = src.read()
with open(os.path.join(out, "drill-record.json"), "w", encoding="utf-8") as fh:
    fh.write(data)
with open(os.path.join(out, "promise-map.txt"), "w", encoding="utf-8") as fh:
    fh.write("canned map\\n")
print("drill complete (stand-in)")
'''


def sample(name: str) -> dict:
    with open(SAMPLES / f"{name}.json", encoding="utf-8") as fh:
        return json.load(fh)


# 40,001 characters nested 20,000 levels deep: under every size limit, deeper than any JSON decoder can recurse.
DEEP_JSON = "[" * 20000 + "0" + "]" * 20000


def dir_link(link: Path, target: Path) -> None:
    """Make link point at the folder target: a junction on Windows (no privilege needed), a symlink elsewhere."""
    try:
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(target), str(link))
        else:
            os.symlink(target, link, target_is_directory=True)
    except (OSError, NotImplementedError, AttributeError, ImportError):
        pytest.skip("folder links cannot be made here")


def hard_link(existing: Path, new: Path) -> None:
    try:
        os.link(existing, new)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("hard links cannot be made here")


def file_symlink(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError, AttributeError):
        pytest.skip("file symlinks are not permitted here")


@pytest.fixture()
def fake_rr(tmp_path, monkeypatch):
    """A stand-in ``python -m redrabbit`` on a temporary PYTHONPATH."""
    root = tmp_path / "fakepath"
    pkg = root / "redrabbit"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__main__.py").write_text(FAKE_MAIN, encoding="utf-8")
    log = tmp_path / "argv.log"
    monkeypatch.setenv("PYTHONPATH", str(root))
    monkeypatch.setenv("FAKE_RR_ARGV_LOG", str(log))
    monkeypatch.setenv("FAKE_RR_CONTAINMENT_LOG", str(root / "containment.log"))
    monkeypatch.setenv("FAKE_RR_MODE", "ok")

    class Fake:
        path = root
        argv_log = log
        containment_log = root / "containment.log"

        @staticmethod
        def record(name: str) -> None:
            monkeypatch.setenv("FAKE_RR_RECORD", str(SAMPLES / f"{name}.json"))

        @staticmethod
        def record_file(path) -> None:
            """Point the stand-in drill at an arbitrary record file (used for the large-night case)."""
            monkeypatch.setenv("FAKE_RR_RECORD", str(path))

        @staticmethod
        def mode(value: str) -> None:
            monkeypatch.setenv("FAKE_RR_MODE", value)

        @staticmethod
        def calls() -> list[list[str]]:
            if not log.exists():
                return []
            return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]

    return Fake


def make_world(base: Path, **overrides):
    """A temporary repository, spec folder, rabbits folder and output folder, and the config for them."""
    repo = base / "repo"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    (repo / ".kiro" / "specs" / "demo").mkdir(parents=True, exist_ok=True)
    (repo / "src.py").write_text("x = 1\n", encoding="utf-8")
    rabbits = base / "rabbits"
    rabbits.mkdir(exist_ok=True)
    raw = {
        "repo": str(repo),
        "spec": ".kiro/specs/demo",
        "rabbits": str(rabbits),
        "out_dir": str(base / "out"),
    }
    raw.update(overrides)
    return validate_config(raw), raw


@pytest.fixture()
def world(tmp_path):
    cfg, raw = make_world(tmp_path)
    return cfg, raw, tmp_path
