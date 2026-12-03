"""Pre-live fixes of the written Harden_Record (Requirement 24, tasks 8.1 to 8.4).

* A parametrized test id with a path, an address, an e-mail address or the user name in it no longer
  refuses the record: it gets one stable redacted form in every field, and the proofs, the judge
  evidence and the acceptance checker still agree on it.
* The record that is meant for committing holds no absolute path, home path or user name in any field.
* ``scrub_text`` replaces the whole path below the home path.
* ``check_acceptance.py`` passes a record that the pipeline wrote (stub boundary).

The user names and home folders here are synthetic. No test starts kiro-cli; the pipeline test uses the
stand-in executable and ``StubBoundary`` (no OS sandbox).
"""

from __future__ import annotations

import contextlib
import getpass
import hashlib
import importlib.util
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

import _harden_world as world
import test_harden_record as codec_cases
from _gitutil import remove_tree
from redrabbit.hardener import cli, hardenrecord, output, pipeline
from redrabbit.hardener.collection import node_file

HOME = "/placeholder/home/alice"
WIN_HOME = "C:\\Users\\alice"
USER = "alice"

_APPS_LINE = Path(__file__).resolve().parents[2] / "apps" / "line"
_CHECKER = _APPS_LINE / "acceptance-hardener-cachetools" / "check_acceptance.py"
_CASES = _APPS_LINE / "tests" / "test_check_acceptance_hardener.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = _load("check_acceptance_hardener_prelive", _CHECKER)
accept_cases = _load("check_acceptance_cases_prelive", _CASES)

# The four ids of the review, by their parameter text, and two that hold the user name or the home path.
UNSAFE_PARAMS = ["http://x", "/etc/x", "a@example.com", "key=/v"]


@pytest.fixture
def out():
    root = Path(tempfile.mkdtemp(prefix="rr-prelive-out-"))
    yield root / "out"
    remove_tree(root)


@pytest.fixture
def synthetic_user(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(HOME)))
    monkeypatch.setattr(getpass, "getuser", lambda: USER)
    monkeypatch.setenv("USERPROFILE", WIN_HOME)
    monkeypatch.setenv("HOME", HOME)
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.setenv(key, USER)


def short(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def redacted(prefix: str, params: str) -> str:
    """The redacted form of ``<prefix>[<params>]`` (Requirement 24.2)."""
    return f"{prefix}[<redacted>:{short(params)}]"


def strings(node, keys: bool = True):
    """Every text of a decoded record: values and (with ``keys``) object keys."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for key, value in node.items():
            if keys:
                yield key
            yield from strings(value, keys)
    elif isinstance(node, list):
        for value in node:
            yield from strings(value, keys)


_ABSOLUTE = re.compile(r"""(?:^|[\s\[\](){}<>"'=:;,|])(?:[A-Za-z]:[\\/]|/|\\\\|~/)""")


def absolute_paths(data) -> list[str]:
    return [s for s in strings(data) if _ABSOLUTE.search(s)]


def node_ids(data) -> set[str]:
    """Every proof identifier of a decoded record."""
    found: set[str] = set()

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "node_id" and isinstance(value, str):
                    found.add(value)
                elif key in ("added_test_ids", "selected_test_ids", "executed_test_ids", "failing_test_ids",
                             "started"):
                    found.update(value)
                elif key == "outcomes":
                    found.update(pair[0] for pair in value)
                elif key == "phase_errors":
                    found.update(pair[1] for pair in value)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return found


# ---------------------------------------------------------------------------------------------
# 8.1 unsafe parametrized ids: one redacted form, the checker still passes
# ---------------------------------------------------------------------------------------------


def accepted_record_with(node: str, file: str | None = None) -> dict:
    """The canned record of the checker tests that passes, with its sealed node id replaced by ``node``
    (and its file by ``file``) in every field."""
    text = json.dumps(accept_cases.record())
    text = text.replace(json.dumps(accept_cases.NODE)[1:-1], json.dumps(node)[1:-1])
    data = json.loads(text)
    if file is not None:
        for item in _items(data):
            if item["file"] == "tests/test_new.py":
                item["file"] = file
    return data


def _items(node):
    if isinstance(node, dict):
        if "location_agrees" in node:
            yield node
        for value in node.values():
            yield from _items(value)
    elif isinstance(node, list):
        for value in node:
            yield from _items(value)


def write_and_check(out: Path, data: dict, capsys) -> tuple[bytes, dict, str]:
    output.write_out_folder(out, data, {"P1": accept_cases.DIFF_TEXT.encode("utf-8")})
    path = out / output.RECORD_NAME
    raw = path.read_bytes()
    code = checker.main(["--record", str(path)])
    last = capsys.readouterr().out.strip().splitlines()[-1]
    assert code == 0, last
    return raw, json.loads(raw.decode("utf-8")), last


@pytest.mark.parametrize("params", UNSAFE_PARAMS)
def test_an_unsafe_parametrized_id_is_redacted_everywhere_and_the_checker_passes(out, capsys, params):
    node = f"tests/test_new.py::test_new[{params}]"
    raw, data, last = write_and_check(out, accepted_record_with(node), capsys)
    assert last == "VERDICT: PASS"
    form = redacted("tests/test_new.py::test_new", params)
    ids = node_ids(data)
    assert form in ids and node not in ids
    assert ids <= {form, accept_cases.EXISTING["node_id"]}
    assert params.encode("utf-8") not in raw
    seal = data["promises"][0]["proofs"]["base"]["seal"]
    assert [item["node_id"] for item in seal] == [form] and node_file(form) == seal[0]["file"]


def test_an_id_with_the_user_name_or_the_home_path_is_redacted_and_the_checker_passes(out, capsys,
                                                                                     synthetic_user):
    for params in (USER, f"{HOME}/data", f"{WIN_HOME}\\data"):
        target = out / short(params)
        node = f"tests/test_new.py::test_new[{params}]"
        raw, data, last = write_and_check(target, accepted_record_with(node), capsys)
        assert last == "VERDICT: PASS"
        assert redacted("tests/test_new.py::test_new", params) in node_ids(data)
        assert USER.encode("utf-8") not in raw.lower() and b"placeholder/home" not in raw


def test_a_user_name_in_the_file_or_the_function_name_is_redacted_there_too(out, capsys, synthetic_user):
    file = f"tests/test_{USER}.py"
    node = f"{file}::test_{USER}_case"
    raw, data, last = write_and_check(out, accepted_record_with(node, file), capsys)
    assert last == "VERDICT: PASS"
    assert USER.encode("utf-8") not in raw.lower()
    mask = "<private>:" + hashlib.sha256(file.encode("utf-8")).hexdigest()
    form = f"{mask}::<redacted>:{short(f'test_{USER}_case')}"
    assert form in node_ids(data)
    seal = data["promises"][0]["proofs"]["base"]["seal"]
    assert seal[0]["node_id"] == form and seal[0]["file"] == mask == node_file(form)


def test_a_junit_spelling_becomes_the_junit_spelling_of_the_redacted_form(out):
    from redrabbit.hardener.proofs import _junit_spelling

    node = "t/test_a.py::test_u[http://x]"
    ent = codec_cases.closed_promise()
    ent["proofs"]["base"]["runs"][0]["executed_test_ids"] = [node]
    ent["proofs"]["base"]["runs"][0]["failing_test_ids"] = [_junit_spelling(node)]
    output.write_out_folder(out, codec_cases.record([ent]), {})
    written = json.loads((out / output.RECORD_NAME).read_text(encoding="utf-8"))
    run = written["promises"][0]["proofs"]["base"]["runs"][0]
    form = redacted("t/test_a.py::test_u", "http://x")
    assert run["executed_test_ids"] == [form]
    assert run["failing_test_ids"] == [_junit_spelling(form)]


def test_display_text_gets_the_redacted_form_and_a_colliding_id_refuses_the_record(out):
    node = "t/test_a.py::test_p[/etc/x]"
    ent = codec_cases.closed_promise()
    ent["proofs"]["base"]["runs"][0]["executed_test_ids"] = [node]
    ent["proofs"]["base"]["runs"][0]["reason"] = f"{node} failed"
    output.write_out_folder(out, codec_cases.record([ent]), {})
    text = (out / output.RECORD_NAME).read_text(encoding="utf-8")
    assert "etc/x" not in text and "/etc" not in text
    # a second, different id whose text is the redacted form of the first cannot share it
    ent["proofs"]["base"]["runs"][0]["executed_test_ids"] = [node, redacted("t/test_a.py::test_p", "/etc/x")]
    with pytest.raises(ValueError, match="redacted form"):
        output.write_out_folder(out.parent / "again", codec_cases.record([ent]), {})
    assert not (out.parent / "again").exists()


def test_the_cli_writes_loads_and_prints_a_record_with_unsafe_parametrized_ids(out, capsys):
    data = accepted_record_with("tests/test_new.py::test_new[a@example.com]")
    for params in UNSAFE_PARAMS:
        data["promises"][0]["proofs"]["base"]["runs"][0]["executed_test_ids"].append(
            f"tests/test_old.py::test_more[{params}]")
    record = hardenrecord.loads(json.dumps(data))
    outcome = pipeline.HardenOutcome(record=record, diffs={"P1": accept_cases.DIFF_TEXT.encode("utf-8")},
                                     exit_code=0, errors=())
    plan = SimpleNamespace(out=out, repo=Path("repo"), selected=(object(),))
    code = cli._report(plan, outcome)
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "could not be written" not in captured.err
    assert (out / output.RECORD_NAME).is_file()
    assert "P1  CLOSED (machine-proved, person sign-off pending)" in captured.out
    loaded = hardenrecord.load_file(out / output.RECORD_NAME)
    assert loaded.promises[0].state == "CLOSED"


# ---------------------------------------------------------------------------------------------
# 8.2 every field of the written record is public
# ---------------------------------------------------------------------------------------------


def home_record() -> dict:
    """A full record in which every field that the site never reads holds the home path or the user name.
    The promise is NOT CLOSED because a recorded escape vetoes CLOSED."""
    ent = codec_cases.not_closed_promise()
    prompt = f"read {HOME}/proj/spec and ask {USER}"
    ent["session"] = codec_cases.session(prompt=prompt)
    ent["session"].update(reason=f"ran in {HOME}/proj", output_excerpt=f"{USER} wrote {WIN_HOME}\\proj\\t.py",
                          launch_args=[f"{HOME}/bin/kiro-cli", "chat", f"--cwd={HOME}/proj",
                                       ent["session"]["launch_args"][-1]])
    ent["files_written"] = ["tests/test_new.py", f"{HOME}/proj/tests/test_x.py"]
    ent["attempt"] = {"accepted": True, "reason": f"checked {HOME}/proj", "paths": ["tests/test_new.py"]}
    ent["guard_refusals"]["first"] = [f"refused {HOME}/.ssh/id_rsa for {USER}"]
    for wt in ent["isolation"]["worktrees"]:
        wt.update(path=f"{HOME}/tmp/wt-{wt['role']}", deleted_paths=[f"{HOME}/tmp/x", "a"],
                  isolation_notes=f"notes of {USER}")
    rec = codec_cases.record([ent])
    rec.update(repo=f"{HOME}/proj", record_file=f"{WIN_HOME}\\drill\\drill-record.json",
               planter_out=f"{HOME}/planter", kiro_cli_prefix=[f"{HOME}/bin/kiro-cli", "--flag"],
               tests_path="tests", escapes=[f"escape in {HOME}/x"], isolation_notes=f"{USER} notes",
               stopped=None)
    rec["usage"]["reason"] = f"read by {USER} in {HOME}"
    rec["usage"]["before"]["text"] = f"usage of {USER} at {HOME}/.kiro"
    rec["usage"]["by_name"] = {f"{USER}-bonus": 0.5}
    rec["headcount"]["message"] = f"counted in {HOME}/x"
    return rec


def test_no_absolute_path_home_path_or_user_name_survives_in_any_field(out, synthetic_user):
    output.write_out_folder(out, home_record(), {})
    raw = (out / output.RECORD_NAME).read_bytes()
    data = json.loads(raw.decode("utf-8"))
    assert USER.encode("utf-8") not in raw.lower()
    assert b"placeholder" not in raw and b"Users" not in raw
    assert absolute_paths(data) == []
    assert data["repo"] == data["planter_out"] == data["record_file"] == "<private>"
    assert data["kiro_cli_prefix"] == ["<private>", "--flag"]
    session = data["promises"][0]["session"]
    assert session["launch_args"][:3] == ["<private>", "chat", "<private>"]
    assert session["prompt_sha256"] == hashlib.sha256(session["prompt_text"].encode("utf-8")).hexdigest()
    assert session["prompt_length"] == len(session["prompt_text"])
    assert data["promises"][0]["files_written"] == ["tests/test_new.py", "<private>"]
    assert {wt["path"] for wt in data["promises"][0]["isolation"]["worktrees"]} == {"<private>"}
    loaded = hardenrecord.load_file(out / output.RECORD_NAME)
    assert loaded.promises[0].state == "NOT CLOSED" and loaded.escapes != []


def test_a_safe_record_keeps_its_relative_locations_and_its_prompt(out, synthetic_user):
    rec = codec_cases.record([codec_cases.closed_promise()])
    rec.update(repo="repo", record_file="drill-record.json", planter_out="planter")
    output.write_out_folder(out, rec, {})
    data = json.loads((out / output.RECORD_NAME).read_text(encoding="utf-8"))
    assert (data["repo"], data["record_file"], data["planter_out"]) == ("repo", "drill-record.json", "planter")
    assert data["promises"][0]["session"] == rec["promises"][0]["session"]
    assert data["promises"][0]["isolation"]["worktrees"][0]["path"] == "<private>"  # /tmp/wt-agent is absolute
    assert data["usage"] == rec["usage"]


def test_the_acceptance_private_folder_is_ignored_by_git():
    root = Path(__file__).resolve().parents[2]
    lines = (root / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "apps/line/acceptance-hardener-cachetools/private/" in lines
    readme = (root / "apps/line/acceptance-hardener-cachetools/README.md").read_text(encoding="utf-8")
    assert "private/" in readme and "absolute path" in readme


# ---------------------------------------------------------------------------------------------
# 8.3 the whole path below the home path
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    (f"see {HOME}/secret-proj/d.py now", "see <path> now"),
    (f"x {WIN_HOME}\\secret-proj\\d.py y", "x <path> y"),
    (f"({HOME}/secret-proj/d.py)", "(<path>)"),
    (f"[{HOME}/secret-proj]", "[<path>]"),
])
def test_scrub_text_replaces_the_whole_path_below_the_home_path(synthetic_user, text, expected):
    scrubbed = output.scrub_text(text)
    assert scrubbed == expected
    assert "secret" not in scrubbed and "proj" not in scrubbed


# ---------------------------------------------------------------------------------------------
# 8.2 and 8.4 a pipeline run under a home path, checked by check_acceptance.py
# ---------------------------------------------------------------------------------------------

PERSON = "zqxperson"
PARAM = "a@example.com"
PARAM_TEST = ("import pytest\n\nfrom app import double\n\n\n"
              f"@pytest.mark.parametrize(\"who\", [\"{PARAM}\"])\n"
              "def test_double(who):\n    assert double(2) == 4\n")


@pytest.fixture(scope="module")
def home_run():
    """A pipeline run (stub boundary) whose repo, temp folder, record file, planter output and kiro-cli
    stand-in all sit under a synthetic home folder of the synthetic user ``PERSON``. Its new test is
    parametrized with an e-mail address."""
    if world.planter_capabilities_missing():
        pytest.skip("planter capabilities not merged")
    import _harden_standins as standins
    import test_harden_pipeline as tp

    real_temp = tempfile.gettempdir()
    real_home = str(Path.home())
    base = Path(tempfile.mkdtemp(prefix="rr-prelive-home-"))
    home = base / "home" / PERSON
    temp = home / "tmp"
    temp.mkdir(parents=True)
    c = None
    try:
        with pytest.MonkeyPatch.context() as patch:
            names = ("kiro-cli", "kiro-cli.exe", "kiro-cli.cmd", "kiro-cli.bat")
            kept = [e for e in os.environ.get("PATH", "").split(os.pathsep)
                    if not (e and any((Path(e) / n).exists() for n in names))]
            patch.setenv("PATH", os.pathsep.join(kept))
            assert shutil.which("kiro-cli") is None
            patch.setattr(tempfile, "tempdir", str(temp))
            for key in ("TMP", "TEMP", "TMPDIR"):
                patch.setenv(key, str(temp))
            for key in ("HOME", "USERPROFILE"):
                patch.setenv(key, str(home))
            for key in ("USERNAME", "USER", "LOGNAME"):
                patch.setenv(key, PERSON)
            patch.setattr(Path, "home", classmethod(lambda cls: home))
            patch.setattr(getpass, "getuser", lambda: PERSON)
            tp._files_env(patch, {tp.NEW: PARAM_TEST})
            case_root = home / "case"
            case_root.mkdir()
            prefix = standins.write_standin(case_root / "stand in")
            c = tp.build_case(case_root, prefix=prefix, holes_wanted=("AC-1",))
            c.breeder = tp.fake_breeder(c.patches, "one-caught")
            outcome, loaded = tp.go(c)
        path = c.out / output.RECORD_NAME
        yield SimpleNamespace(case=c, outcome=outcome, loaded=loaded, path=path, raw=path.read_bytes(),
                              home=home, base=base, real_temp=real_temp, real_home=real_home)
    finally:
        if c is not None:
            with contextlib.suppress(Exception):
                world.drop_repo(c.repo)
        remove_tree(base)


@world.needs_planter
def test_the_pipeline_record_under_a_home_path_holds_no_private_path_or_name(home_run):
    raw = home_run.raw
    data = json.loads(raw.decode("utf-8"))
    assert PERSON.encode("utf-8") not in raw.lower()
    assert PARAM.encode("utf-8") not in raw
    texts = [s.casefold() for s in strings(data)]
    for home in {str(home_run.home), home_run.home.as_posix(), str(home_run.base), home_run.base.as_posix(),
                 home_run.real_temp, Path(home_run.real_temp).as_posix(), home_run.real_home,
                 Path(home_run.real_home).as_posix()}:
        assert not any(home.casefold() in s for s in texts), home
    assert absolute_paths(data) == []
    assert data["repo"] == data["record_file"] == data["planter_out"] == "<private>"


@world.needs_planter
def test_the_pipeline_record_closes_with_the_redacted_parametrized_id(home_run):
    entry = next(p for p in home_run.loaded.promises if p.promise_id == "AC-1")
    assert entry.state == "CLOSED", entry.reason
    form = redacted("tests/test_new.py::test_double", PARAM)
    assert [item["node_id"] for item in entry.proofs["base"]["seal"]] == [form]
    assert entry.proofs["base"]["added_test_ids"] == [form]
    assert {row["node_id"] for row in entry.proofs["base"]["per_id_runs"]} == {form}


@world.needs_planter
def test_check_acceptance_passes_the_record_that_the_pipeline_wrote(home_run, capsys):
    code = checker.main(["--record", str(home_run.path)])
    lines = capsys.readouterr().out.strip().splitlines()
    assert code == 0 and lines[-1] == "VERDICT: PASS", lines
    assert any(line.startswith("AC-1: accepted") for line in lines), lines
