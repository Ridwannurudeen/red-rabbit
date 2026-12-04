"""Tests for ``redrabbit.hardener.judge_plugin`` on the installed pytest (design H14, "The judge plugin").

Every test starts a real ``python -m pytest`` with the plugin loaded from a folder outside the tree,
through the helpers of ``isolation.py`` that a boundary uses, and reads the JSON lines it wrote.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import _harden_world as world
from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.hardener import collection as C
from redrabbit.hardener import judge_boot, judge_plugin
from redrabbit.hardener.isolation import judge_command, judge_env, judge_out_path

NEW = "tests/test_new.py"

SOURCE = """\
import unittest

import pytest
from hypothesis import given, strategies as st


def test_plain():
    assert True


@pytest.mark.parametrize("v", [1, 2])
def test_param(v):
    assert v


@given(st.integers())
def test_prop(x):
    assert isinstance(x, int)


class TestOuter:
    def test_method(self):
        assert True

    class TestInner:
        def test_inner(self):
            assert True


class ByAnyName(unittest.TestCase):
    def test_u(self):
        self.assertTrue(True)
"""


def raw_lines(files, *, phase="collect", targets=(), use_arm=False, one=False, extra=()):
    """Run through the plugin and return ``(parsed lines, exit code, plugin path)`` without the parser."""
    text, code, plugin = run_plugin(files, phase=phase, targets=targets, use_arm=use_arm, one=one,
                                    extra=extra)
    return [json.loads(line) for line in text.splitlines()], code, plugin


def run_plugin(files, *, phase="collect", targets=(), use_arm=False, one=False, extra=(), boot=True):
    """Run through the plugin and return ``(record text, exit code, plugin path)``. ``one`` adds
    ``--rr-judge-one``; ``extra`` are more pytest arguments. There is no key. ``boot=False`` runs
    plain ``python -m pytest -p rr_judge_plugin`` with no bootstrapper, so the exit status is
    pytest's own and the record has no ``end`` line."""
    root = Path(tempfile.mkdtemp(prefix="rr-harden-jp-"))
    try:
        tree, judge, scratch = root / "tree", root / "judge", root / "scratch"
        for folder in (tree, judge, scratch):
            folder.mkdir()
        shutil.copyfile(judge_plugin.__file__, judge / "rr_judge_plugin.py")
        shutil.copyfile(judge_boot.__file__, judge / "rr_judge_boot.py")
        (tree / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
        for rel, text in files.items():
            (tree / rel).parent.mkdir(parents=True, exist_ok=True)
            (tree / rel).write_text(text, encoding="utf-8", newline="\n")
        names = list(targets) or [rel for rel in files if rel.rsplit("/", 1)[-1].startswith("test_")]
        cmd = [sys.executable, "-m", "pytest", *(["--collect-only", "-q"] if phase == "collect" else []),
               *(["--rr-judge-one"] if one else []),
               "-p", "no:cacheprovider", "--rootdir", str(tree), "-c", str(tree / "pytest.ini"),
               *(["-m", "not hypothesis"] if use_arm else []), *extra, *names]
        env = judge_env({**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, judge)
        env["PYTHONPATH"] = os.pathsep.join([str(judge), str(tree)])
        if boot:
            cmd = judge_command(cmd, phase, scratch, judge)
        else:
            cmd = [*cmd[:3], "-p", "rr_judge_plugin", f"--rr-judge-out={judge_out_path(scratch, phase)}", *cmd[3:]]
        proc = subprocess.run(cmd, cwd=str(tree), capture_output=True, encoding="utf-8", errors="replace", env=env)
        out = scratch / ("judge-0.jsonl" if phase == "collect" else "judge-1.jsonl")
        text = out.read_text(encoding="utf-8") if out.exists() else ""
        return text, proc.returncode, str(judge / "rr_judge_plugin.py")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_item_lines_name_node_id_file_line_and_given_from_the_code_object():
    lines, code, plugin = raw_lines({NEW: SOURCE})
    assert code == 0
    assert [r["event"] for r in lines] == ["start", *["item"] * 7, "collected", "end"]
    items = {r["nodeid"]: r for r in lines if r["event"] == "item"}
    assert set(items) == {
        f"{NEW}::test_plain", f"{NEW}::test_param[1]", f"{NEW}::test_param[2]", f"{NEW}::test_prop",
        f"{NEW}::TestOuter::test_method", f"{NEW}::TestOuter::TestInner::test_inner",
        f"{NEW}::ByAnyName::test_u",
    }
    assert items[f"{NEW}::test_plain"]["line"] == 7
    assert items[f"{NEW}::test_param[1]"]["line"] == 11  # the decorator's line, as co_firstlineno
    assert items[f"{NEW}::test_prop"]["line"] == 16 and items[f"{NEW}::test_prop"]["given"] is True
    assert items[f"{NEW}::test_plain"]["given"] is False
    assert items[f"{NEW}::ByAnyName::test_u"]["line"] == 31
    for row in items.values():
        assert row["file"] == NEW and row["location_agrees"] is True
    assert [r["pos"] for r in lines if r["event"] == "item"] == list(range(7))
    assert lines[-2] == {"event": "collected", "count": 7}


def test_the_start_line_holds_the_plugins_own_resolved_path_the_version_and_the_arguments():
    lines, _code, plugin = raw_lines({NEW: SOURCE})
    start = lines[0]
    assert start["event"] == "start" and os.path.normcase(start["plugin"]) == os.path.normcase(os.path.realpath(plugin))
    import pytest

    assert start["pytest"] == pytest.__version__
    assert "--collect-only" in start["args"] and "-p" in start["args"]


def test_a_wrapped_hypothesis_test_reports_its_own_function_not_the_wrapper():
    lines, _code, _plugin = raw_lines({NEW: "from hypothesis import given, settings, strategies as st\n\n\n"
                                            "@settings(max_examples=3)\n@given(st.integers())\n"
                                            "def test_prop(x):\n    assert True\n"})
    (row,) = [r for r in lines if r["event"] == "item"]
    assert (row["line"], row["given"], row["location_agrees"]) == (4, True, True)


def test_deselected_items_are_recorded_with_their_fields_and_merge_in_collection_order():
    lines, _code, _plugin = raw_lines({NEW: SOURCE}, use_arm=True)
    deselected = [r for r in lines if r["event"] == "deselected"]
    assert [r["nodeid"] for r in deselected] == [f"{NEW}::test_prop"]
    assert deselected[0]["given"] is True and deselected[0]["line"] == 16
    items = [r for r in lines if r["event"] == "item"]
    assert f"{NEW}::test_prop" not in [r["nodeid"] for r in items]
    assert lines[-2] == {"event": "collected", "count": len(items)}
    record, _c, _o = world.judge_run({NEW: SOURCE}, use_arm=True)
    assert [(i.node_id.split("::")[-1], i.selected) for i in record.items][2:4] == [
        ("test_param[2]", True), ("test_prop", False)]


def test_a_started_line_comes_after_fixture_setup_and_before_the_body(tmp_path):
    marker = tmp_path / "order.txt"
    source = (
        "import pytest\n\nORDER = %r\n\n\n"
        "@pytest.fixture\ndef fx():\n    open(ORDER, 'a').write('fixture\\n')\n    yield\n\n\n"
        "def test_a(fx):\n    open(ORDER, 'a').write('body\\n')\n" % str(marker).replace("\\", "/")
    )
    lines, code, _plugin = raw_lines({NEW: source}, phase="run")
    assert code == 0
    events = [r["event"] for r in lines]
    assert events.index("collected") < events.index("started") < events.index("end")
    assert [r["nodeid"] for r in lines if r["event"] == "started"] == [f"{NEW}::test_a"]
    assert marker.read_text(encoding="utf-8").split() == ["fixture", "body"]


def test_no_started_line_for_a_test_that_pytest_skips_or_that_a_fixture_ends_early():
    source = "import pytest\n\n\n@pytest.fixture(autouse=True)\ndef stop():\n    pytest.fail('setup failed')\n\n\ndef test_a():\n    assert True\n"
    lines, code, _plugin = raw_lines({NEW: source}, phase="run")
    assert code == 1
    assert [r for r in lines if r["event"] == "started"] == []
    assert lines[-1]["event"] == "end" and lines[-1]["exitstatus"] == 1


def test_a_collect_error_line_names_the_collector_for_an_import_error():
    lines, code, _plugin = raw_lines({NEW: "import not_a_module_anywhere\n\n\ndef test_a():\n    assert True\n",
                                      "tests/test_ok.py": "def test_ok():\n    assert True\n"})
    assert code == 2
    assert [r["nodeid"] for r in lines if r["event"] == "collect-error"] == [NEW]
    assert lines[-1]["event"] == "end" and lines[-1]["exitstatus"] == 2


def test_an_existing_output_file_is_a_fault_and_is_never_overwritten(tmp_path):
    out = tmp_path / "judge-0.jsonl"
    out.write_text("keep\n", encoding="utf-8")
    plugin_dir = tmp_path / "judge"
    plugin_dir.mkdir()
    shutil.copyfile(judge_plugin.__file__, plugin_dir / "rr_judge_plugin.py")
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "test_x.py").write_text("def test_x():\n    pass\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONPATH"] = str(plugin_dir)
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "rr_judge_plugin", f"--rr-judge-out={out}",
                           "-p", "no:cacheprovider", "--collect-only", "-q", str(tree)],
                          cwd=str(tree), capture_output=True, encoding="utf-8", errors="replace", env=env)
    assert proc.returncode != 0 and "rr-judge: cannot create" in proc.stdout + proc.stderr
    assert out.read_text(encoding="utf-8") == "keep\n"


def test_the_option_is_required_when_the_plugin_is_loaded(tmp_path):
    plugin_dir = tmp_path / "judge"
    plugin_dir.mkdir()
    shutil.copyfile(judge_plugin.__file__, plugin_dir / "rr_judge_plugin.py")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONPATH"] = str(plugin_dir)
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "rr_judge_plugin", "-p", "no:cacheprovider",
                           "--collect-only", "-q", str(tmp_path)],
                          cwd=str(tmp_path), capture_output=True, encoding="utf-8", errors="replace", env=env)
    assert proc.returncode != 0 and "--rr-judge-out is required" in proc.stdout + proc.stderr


def test_every_line_is_flushed_so_a_process_that_dies_leaves_the_lines_so_far():
    source = ("import os\nimport pytest\n\n\n@pytest.fixture(autouse=True)\ndef bye():\n    os._exit(3)\n\n\n"
              "def test_a():\n    assert True\n")
    lines, code, _plugin = raw_lines({NEW: source}, phase="run")
    assert code == 3
    assert [r["event"] for r in lines] == ["start", "item", "collected"]  # no end line, no started line


def test_the_plugin_imports_the_standard_library_and_pytest_only():
    tree = ast.parse(Path(judge_plugin.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    # ``_pytest``: pytest's own xfail evaluation and its unittest item class, so that the judge's own
    # word follows pytest's xfail and unittest rules (fix round 2: never the stash)
    assert imported <= set(sys.stdlib_module_names) | {"pytest", "_pytest", "__future__"}
    assert "redrabbit" not in imported


def test_a_module_of_the_tree_with_the_plugins_name_is_never_imported():
    # The bootstrapper runs under ``-I`` (no working folder on ``sys.path``) and loads the judge folder's
    # copy by its path before the tree's folders are on ``sys.path`` (fix round 1, BLOCKER-1): a file
    # ``rr_judge_plugin.py`` in the tree root is never imported, so the record is the copy's own.
    files = {NEW: "def test_a():\n    assert True\n",
             "rr_judge_plugin.py": "raise SystemExit('a module of the tree was loaded')\n"}
    record, code, _out = world.judge_run(files)
    assert record.complete is True and code == 0
    assert [i.node_id for i in record.items] == [f"{NEW}::test_a"]

# ---------------------------------------------------------------------------
# H14 (28 Nov 2026): no key, claims, and the exit status of a one-id run
# ---------------------------------------------------------------------------


HASHLIB_NAMES = ("hashlib", "_hashlib")


def _names_hashlib(parts: list[str]) -> bool:
    """Whether a dotted module or imported name has ``hashlib`` or ``_hashlib`` as any part."""
    return any(part in HASHLIB_NAMES for part in parts)


def hashlib_problems(tree: ast.AST) -> list[str]:
    """Every way ``tree`` reaches ``hashlib`` other than one plain ``import hashlib`` whose only use is the
    attribute ``hashlib.sha256``: another import form (``from hashlib import ...``, an alias, a submodule,
    ``_hashlib``, the name taken from another module or reached as an attribute of one), a bare use of the name (an alias assignment, an argument), and the module name as a string
    (``__import__("hashlib")``, ``importlib.import_module``)."""
    parents = {id(kid): node for node in ast.walk(tree) for kid in ast.iter_child_nodes(node)}
    problems: list[str] = []
    plain = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "hashlib" and alias.asname is None:
                    plain += 1
                elif _names_hashlib(alias.name.split(".")) or alias.asname in HASHLIB_NAMES:
                    problems.append(f"import {alias.name}" + (f" as {alias.asname}" if alias.asname else ""))
        elif isinstance(node, ast.ImportFrom):
            # the module it comes from, and each name it takes (``from urllib.request import hashlib as d``)
            if _names_hashlib((node.module or "").split(".")) or any(
                    _names_hashlib(a.name.split(".")) or a.asname in HASHLIB_NAMES for a in node.names):
                problems.append(f"from {node.module} import {', '.join(a.name for a in node.names)}")
        elif isinstance(node, ast.Attribute) and node.attr in HASHLIB_NAMES:
            problems.append(f"the qualified attribute .{node.attr}")
        elif isinstance(node, ast.Name) and node.id in ("hashlib", "_hashlib"):
            parent = parents.get(id(node))
            if not (isinstance(parent, ast.Attribute) and parent.value is node and parent.attr == "sha256"):
                problems.append(f"{node.id} used as more than {node.id}.sha256")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.split(".")[0] in (
                "hashlib", "_hashlib"):
            problems.append(f"the module name {node.value!r} as a string")
    if plain != 1:
        problems.append(f"{plain} plain imports of hashlib, not one")
    return problems


def test_the_hashlib_check_names_every_other_way_to_a_second_algorithm():
    good = "import os\nimport hashlib\nx = hashlib.sha256(os.fsencode(f)).hexdigest()\n"
    assert hashlib_problems(ast.parse(good)) == []
    for extra in ("from hashlib import md5\n", "from hashlib import sha256\n", "from hashlib import *\n",
                  "import hashlib as h\n", "import hashlib.sub\n", "from hashlib.x import y\n", "import _hashlib\n",
                  "from _hashlib import openssl_md5\n", "alias = hashlib\n", "use(hashlib)\n",
                  "m = hashlib.md5(b'')\n", "m = __import__('hashlib')\n", "m = importlib.import_module('hashlib')\n",
                  "from urllib.request import hashlib as digest_module\n", "from urllib.request import hashlib\n",
                  "from os import path as hashlib\n", "from os import path as _hashlib\n", "import os as hashlib\n",
                  "import urllib.hashlib\n", "from urllib import request, hashlib\n",
                  "import urllib.request\nm = urllib.request.hashlib.md5(b'')\n",
                  "m = urllib.request.hashlib.sha256\n", "m = vars(os)['x']._hashlib\n"):
        assert hashlib_problems(ast.parse(good + extra)), extra
    assert hashlib_problems(ast.parse("x = 1\n")) != []  # the permitted import itself must be there
    assert hashlib_problems(ast.parse(good + "import hashlib\n")) != []


def test_there_is_no_key_option_no_hmac_and_no_key_file_in_the_plugin():
    source = Path(judge_plugin.__file__).read_text(encoding="utf-8")
    for word in ("hmac", "rr-judge-key", "rr_judge_key", "secrets", ".key"):
        assert word not in source, word
    # hashlib only names external code locations: an unkeyed SHA-256 of the path, never a keyed digest.
    tree = ast.parse(source)
    assert hashlib_problems(tree) == [], hashlib_problems(tree)
    uses = [node for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "hashlib"]
    assert [use.attr for use in uses] == ["sha256"], [use.attr for use in uses]
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and node.func is uses[0]]
    assert len(calls) == 1 and len(calls[0].args) == 1 and calls[0].keywords == []
    assert ast.unparse(calls[0].args[0]) == "os.fsencode(filename)"
    proc_text, code, _plugin = run_plugin({NEW: "def test_a():\n    assert True\n"}, phase="run")
    assert code == 0
    rows = [json.loads(line) for line in proc_text.splitlines()]
    assert rows[-1] == {"event": "end", "exitstatus": 0}  # a claim: no mac field


def test_a_key_option_is_an_unknown_argument_to_the_plugin(tmp_path):
    plugin_dir = tmp_path / "judge"
    plugin_dir.mkdir()
    shutil.copyfile(judge_plugin.__file__, plugin_dir / "rr_judge_plugin.py")
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    env["PYTHONPATH"] = str(plugin_dir)
    proc = subprocess.run([sys.executable, "-m", "pytest", "-p", "rr_judge_plugin",
                           f"--rr-judge-out={tmp_path / 'j.jsonl'}", "--rr-judge-key=x",
                           "-p", "no:cacheprovider", "--collect-only", "-q", str(plugin_dir)],
                          cwd=str(tmp_path), capture_output=True, encoding="utf-8", errors="replace", env=env)
    assert proc.returncode != 0 and "unrecognized arguments" in proc.stdout + proc.stderr


def test_a_run_record_closes_with_outcome_lines_and_one_end_line_that_is_a_claim():
    source = ("import pytest\n\n\ndef test_a():\n    assert True\n\n\ndef test_b():\n    assert False\n\n\n"
              "def test_c():\n    pytest.skip('no')\n")
    text, code, plugin = run_plugin({NEW: source}, phase="run")
    rows = [json.loads(line) for line in text.splitlines()]
    assert code == 1
    assert [(r["nodeid"].split("::")[1], r["outcome"]) for r in rows if r["event"] == "outcome"] == [
        ("test_a", "passed"), ("test_b", "failed"), ("test_c", "skipped")]
    assert rows[-1] == {"event": "end", "exitstatus": 1}
    record = C.parse_judge_record(text, plugin, code)
    assert record.complete and record.ended == (1,)
    assert record.outcomes == ((f"{NEW}::test_a", "passed"), (f"{NEW}::test_b", "failed"),
                               (f"{NEW}::test_c", "skipped"))


def test_a_second_end_line_or_a_line_after_the_end_makes_the_record_incomplete_and_a_missing_one_does_not():
    text, code, plugin = run_plugin({NEW: "def test_a():\n    assert True\n"}, phase="run")
    raw = text.splitlines()
    assert C.parse_judge_record(text, plugin, code).complete
    assert C.parse_judge_record("".join(line + "\n" for line in raw[:-1]), plugin, code).ended == ()
    assert not C.parse_judge_record(text + raw[-1] + "\n", plugin, code).complete
    forged = text + json.dumps({"event": "started", "nodeid": f"{NEW}::test_a"}) + "\n"
    assert not C.parse_judge_record(forged, plugin, code).complete


def test_the_end_line_holds_the_status_that_sessionfinish_sets_and_the_process_returns():
    conftest = ("import pytest\n\n\ndef pytest_sessionfinish(session):\n"
                "    pytest.exit('changed at the end', returncode=3)\n")
    text, code, plugin = run_plugin({NEW: "def test_a():\n    assert True\n", "tests/conftest.py": conftest},
                                    phase="run", targets=(NEW,))
    assert code == 3
    record = C.parse_judge_record(text, plugin, code)
    assert record.complete and record.ended == (3,) and record.outcomes == ((f"{NEW}::test_a", "passed"),)


# --- Property 28: a 0 without exactly one passed call is 97 -----------------------------------

NOT_EXECUTED = judge_plugin.NOT_EXECUTED_STATUS

BODIES = {
    # name: (source of tests/test_new.py, expected exit status of a one-id run of test_a)
    "pass": ("def test_a():\n    assert True\n", 0),
    "failure": ("def test_a():\n    assert False\n", 1),
    "skip in the body": ("import pytest\n\n\ndef test_a():\n    pytest.skip('x')\n", NOT_EXECUTED),
    "unittest skip": ("import unittest\n\n\nclass TestA(unittest.TestCase):\n"
                      "    def test_a(self):\n        self.skipTest('x')\n", NOT_EXECUTED, f"{NEW}::TestA::test_a"),
    "xfail in the body": ("import pytest\n\n\ndef test_a():\n    pytest.xfail('x')\n", NOT_EXECUTED),
    "xfail then failure": ("import pytest\n\n\n@pytest.mark.xfail\ndef test_a():\n    assert False\n",
                           NOT_EXECUTED),
    "xpass": ("import pytest\n\n\n@pytest.mark.xfail\ndef test_a():\n    assert True\n", NOT_EXECUTED),
    # pytest says 1, but no call failed by the judge's own word: 98, no evidence (fix round 1)
    "setup error": ("import pytest\n\n\n@pytest.fixture\ndef fx():\n    raise RuntimeError('x')\n\n\n"
                    "def test_a(fx):\n    assert True\n", judge_plugin.NO_EVIDENCE_STATUS),
    "teardown error": ("import pytest\n\n\n@pytest.fixture\ndef fx():\n    yield\n    raise RuntimeError('x')\n\n\n"
                       "def test_a(fx):\n    assert True\n", judge_plugin.NO_EVIDENCE_STATUS),
    "failure with testsfailed zeroed": (
        "import pytest\n\n\n@pytest.fixture\ndef fx(request):\n    yield\n"
        "    request.session.testsfailed = 0\n\n\ndef test_a(fx):\n    assert False\n", NOT_EXECUTED),
}


def one_id_status(source, *, extra=(), use_arm=False, target=f"{NEW}::test_a"):
    lines, code, _plugin = raw_lines({NEW: source}, phase="run", targets=(target,), one=True, extra=extra,
                                     use_arm=use_arm)
    return code, lines


@settings(max_examples=10, deadline=None)
@given(st.sampled_from(sorted(BODIES)))
def test_property_28_the_exit_status_of_a_one_id_run_is_0_only_for_one_honest_pass(name):
    # Feature: hardener, Property 28: The plugin turns a status of 0 without exactly one passed call into 97
    source, want, *rest = BODIES[name]
    code, lines = one_id_status(source, **({'target': rest[0]} if rest else {}))
    assert code == want, (name, code)
    assert lines[-1] == {"event": "end", "exitstatus": want}


def test_a_deselect_beside_another_passing_test_is_97_and_a_deselect_of_the_only_item_is_5():
    two = "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"
    lines, code, _plugin = raw_lines({NEW: two}, phase="run", targets=(NEW,), one=True,
                                     extra=(f"--deselect={NEW}::test_a",))
    assert code == NOT_EXECUTED  # test_b passed alone, and an item was deselected
    assert [r["nodeid"] for r in lines if r["event"] == "outcome"] == [f"{NEW}::test_b"]
    one = "def test_a():\n    assert True\n"
    lines, code, _plugin = raw_lines({NEW: one}, phase="run", targets=(NEW,), one=True,
                                     extra=(f"--deselect={NEW}::test_a",))
    assert code == 5 and [r for r in lines if r["event"] == "started"] == []  # nothing ran: not a 0


def test_two_items_in_a_one_id_run_are_97_even_when_both_pass():
    two = "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"
    _lines, code, _plugin = raw_lines({NEW: two}, phase="run", targets=(NEW,), one=True)
    assert code == NOT_EXECUTED


def test_without_the_one_flag_and_in_a_collect_only_run_the_status_is_what_pytest_gave():
    skip = "import pytest\n\n\ndef test_a():\n    pytest.skip('x')\n"
    _l, code, _p = raw_lines({NEW: skip}, phase="run", targets=(f"{NEW}::test_a",), one=False)
    assert code == 0  # pytest's own status for a skip: the plugin leaves a shared run alone
    _l, code, _p = raw_lines({NEW: skip}, phase="collect", targets=(f"{NEW}::test_a",), one=True)
    assert code == 0


REACH = (
    "import sys\n\nimport pytest\n\n\n"
    "def plugin():\n"
    "    for name, mod in list(sys.modules.items()):\n"
    "        if name.endswith('rr_judge_plugin'):\n"
    "            return mod\n\n\n"
    "@pytest.fixture\ndef fx(request):\n    yield\n%s\n\n\n"
    "def test_a(fx):\n    assert False\n"
)


def test_a_failure_whose_session_and_plugin_tally_are_rewritten_after_the_call_still_reads_97():
    # The forge of the 28 Nov review, in a form that finds the plugin by scanning sys.modules: after
    # the call, zero pytest's counter (so pytest itself returns 0) and make the plugin's own words
    # say "passed". The reporter of pytest still holds the failure, and the outcome line that the
    # plugin wrote when the call ended said "failed", so no answer is granted.
    teardown = ("    j = plugin()._judge\n    request.session.testsfailed = 0\n"
                "    j.words[request.node.nodeid] = ['passed']")
    code, lines = one_id_status(REACH % teardown)
    assert code == NOT_EXECUTED
    assert [r["outcome"] for r in lines if r["event"] == "outcome"] == ["failed"]


def test_a_forged_tally_cannot_grant_executed_through_the_answer_even_when_it_sets_the_status():
    teardown = ("    j = plugin()._judge\n    request.session.testsfailed = 0\n"
                "    j.words[request.node.nodeid] = ['passed']\n"
                "    tr = request.config.pluginmanager.get_plugin('terminalreporter')\n"
                "    tr.stats['passed'] = [tr.stats.pop('failed')[0]]")
    answer, detail, code, _collect, run = world.one_id_answer({NEW: REACH % teardown}, f"{NEW}::test_a")
    # Poisoning the judge's words, the counter and the reporter together makes the process exit 0,
    # which is the design's documented limit of a body that controls its own process. The outcome
    # line that was written when the call ended says "failed", so the claims veto the answer.
    assert code == 0
    assert answer == "no evidence", (answer, detail)
    assert run.outcomes == ((f"{NEW}::test_a", "failed"),)


def test_the_constant_of_the_plugin_is_the_constant_of_collection():
    assert judge_plugin.NOT_EXECUTED_STATUS == C.NOT_EXECUTED_STATUS == 97
