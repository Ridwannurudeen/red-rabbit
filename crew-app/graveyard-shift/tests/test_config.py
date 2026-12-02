"""R4: config validation, including hostile inputs (P2, P3)."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st

from graveyard_shift import config as cfgmod
from graveyard_shift.config import ALLOWED_GATES, ConfigError, load_config, validate_config

from conftest import make_world


def test_valid_config_and_defaults(world):
    cfg, raw, base = world
    assert cfg.gates == ("examples", "full")
    assert cfg.seeds == (0,)
    assert not cfg.uses_credits
    assert cfg.spec == ".kiro/specs/demo"
    assert cfg.timeout_secs == 3600 and cfg.keep_runs == 30
    assert cfg.python == sys.executable
    assert cfg.label == "repo"
    assert not any(str(base) in str(v) for v in cfg.summary().values())


def test_gates_are_normalised_and_reviewer_enables_credits(tmp_path):
    cfg, _ = make_world(tmp_path, gates=["reviewer", "examples", "examples"])
    assert cfg.gates == ("examples", "reviewer")
    assert cfg.uses_credits


def test_default_out_dir_is_used_when_absent(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    _, raw = make_world(tmp_path)
    raw.pop("out_dir")
    cfg = validate_config(raw)
    assert cfg.out_dir.name == "out" and cfg.out_dir.parent.name == ".graveyard-shift"


UNC = ["\\\\server\\share\\repo", "//server/share/repo", "\\\\?\\C:\\repo", "\\\\.\\pipe\\x", "\\\\?\\UNC\\server\\share"]


@pytest.mark.parametrize("key", ["repo", "rabbits", "out_dir", "python"])
@pytest.mark.parametrize("bad", UNC)
def test_network_paths_rejected(tmp_path, key, bad):
    _, raw = make_world(tmp_path)
    raw[key] = bad
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.parametrize("key", ["repo", "rabbits", "out_dir", "python"])
@pytest.mark.parametrize("bad", ["repo", "./repo", "../repo", "", "   ", "~", "~/repo"])
def test_relative_or_empty_paths_rejected(tmp_path, key, bad):
    _, raw = make_world(tmp_path)
    raw[key] = bad
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.parametrize(
    "key,bad",
    [
        ("repo", "bad\x00path"), ("repo", "x" * 2000), ("rabbits", "a\nb"), ("spec", ".kiro\x00/specs"),
        ("label", "a\x1bb"), ("out_dir", "\x7f"),
    ],
)
def test_control_characters_and_long_values_rejected(tmp_path, key, bad):
    _, raw = make_world(tmp_path)
    raw[key] = bad
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.parametrize("bad", [".kiro/../../x", "..", "../repo2", "/etc", "C:/x", "C:\\x", "-rf", "--spec", ".", "", "no/such/folder", "src.py"])
def test_spec_must_be_a_folder_inside_the_repo(tmp_path, bad):
    _, raw = make_world(tmp_path)
    raw["spec"] = bad
    with pytest.raises(ConfigError):
        validate_config(raw)


def test_spec_symlink_escape_rejected(tmp_path):
    cfg, raw = make_world(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    link = tmp_path / "repo" / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks are not permitted here")
    raw["spec"] = "linked"
    with pytest.raises(ConfigError):
        validate_config(raw)


def test_repo_must_exist_be_a_folder_and_hold_git(tmp_path):
    _, raw = make_world(tmp_path)
    for bad in (str(tmp_path / "missing"), str(tmp_path / "repo" / "src.py"), str(tmp_path / "rabbits")):
        with pytest.raises(ConfigError):
            validate_config({**raw, "repo": bad})


def test_rabbits_must_exist_and_be_a_folder(tmp_path):
    _, raw = make_world(tmp_path)
    for bad in (str(tmp_path / "missing"), str(tmp_path / "repo" / "src.py")):
        with pytest.raises(ConfigError):
            validate_config({**raw, "rabbits": bad})


def test_out_dir_rules(tmp_path):
    _, raw = make_world(tmp_path)
    for bad in (
        str(tmp_path / "repo" / "out"), str(tmp_path / "repo"), str(tmp_path),
        os.path.abspath(os.sep), str(tmp_path / "repo" / "src.py"),
    ):
        with pytest.raises(ConfigError):
            validate_config({**raw, "out_dir": bad})


@pytest.mark.parametrize(
    "gates",
    [[], "examples", None, 3, ["Examples"], ["examples", "kiro"], ["reviewer;rm"], [1], [["full"]], ["full", ""], {"full": 1}, ["examples "]],
)
def test_gates_must_come_from_the_allowed_list(tmp_path, gates):
    _, raw = make_world(tmp_path)
    raw["gates"] = gates
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.parametrize(
    "key,bad",
    [
        ("seeds", []), ("seeds", [True]), ("seeds", [-1]), ("seeds", [2**31]), ("seeds", list(range(6))), ("seeds", "0"), ("seeds", [1.5]),
        ("timeout_secs", True), ("timeout_secs", 0), ("timeout_secs", 59), ("timeout_secs", 10**9), ("timeout_secs", "60"),
        ("keep_runs", 1), ("keep_runs", False), ("keep_runs", 366),
        ("label", ""), ("label", "-x"), ("label", "a/b"), ("label", "C:\\x"), ("label", "x" * 41), ("label", 5),
        ("python", "/bin/sh"), ("python", "C:\\Windows\\System32\\cmd.exe"),
    ],
)
def test_other_fields_out_of_range_rejected(tmp_path, key, bad):
    _, raw = make_world(tmp_path)
    raw[key] = bad
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.parametrize(
    "key", ["confirm_credits", "kiro_cli", "reviewer_agent", "shell", "approval_mode", "env", "args", "Repo", ""]
)
def test_unknown_keys_rejected(tmp_path, key):
    _, raw = make_world(tmp_path)
    raw[key] = True
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.parametrize("raw", [None, [], "x", 3, {}, {"repo": "x"}])
def test_not_an_object_or_missing_keys(raw):
    with pytest.raises(ConfigError):
        validate_config(raw)


def test_python_option_accepts_a_python_named_file(tmp_path):
    _, raw = make_world(tmp_path)
    fake = tmp_path / "python3.12"
    fake.write_text("", encoding="utf-8")
    cfg = validate_config({**raw, "python": str(fake)})
    assert cfg.python == str(fake)
    not_python = tmp_path / "evil.exe"
    not_python.write_text("", encoding="utf-8")
    with pytest.raises(ConfigError):
        validate_config({**raw, "python": str(not_python)})


@pytest.mark.skipif(os.name != "nt", reason="drive types exist on Windows only")
def test_remote_drive_rejected_on_windows(tmp_path, monkeypatch):
    _, raw = make_world(tmp_path)
    monkeypatch.setattr(cfgmod, "_drive_type", lambda root: 4)
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.skipif(os.name != "nt", reason="drive types exist on Windows only")
def test_unclassifiable_drive_fails_closed(tmp_path, monkeypatch):
    _, raw = make_world(tmp_path)

    def boom(root):
        raise OSError("no")

    monkeypatch.setattr(cfgmod, "_drive_type", boom)
    with pytest.raises(ConfigError):
        validate_config(raw)


@pytest.mark.skipif(os.name == "nt", reason="mount tables are read on Linux")
def test_network_mount_rejected_on_linux(tmp_path, monkeypatch):
    _, raw = make_world(tmp_path)
    monkeypatch.setattr(cfgmod, "_mount_table", lambda: [("/", "nfs4")])
    with pytest.raises(ConfigError):
        validate_config(raw)


def test_load_config_reads_a_file_and_rejects_bad_files(tmp_path):
    _, raw = make_world(tmp_path)
    good = tmp_path / "c.json"
    good.write_text(json.dumps(raw), encoding="utf-8")
    assert load_config(good).spec == ".kiro/specs/demo"
    for name, body in (("bad.json", "{nope"), ("list.json", "[]"), ("big.json", " " * 70000)):
        p = tmp_path / name
        p.write_text(body, encoding="utf-8")
        with pytest.raises(ConfigError):
            load_config(p)
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.json")


def test_load_config_uses_the_env_path(tmp_path, monkeypatch):
    _, raw = make_world(tmp_path)
    good = tmp_path / "env.json"
    good.write_text(json.dumps(raw), encoding="utf-8")
    monkeypatch.setenv("GRAVEYARD_SHIFT_CONFIG", str(good))
    assert load_config().label == "repo"


def test_error_messages_never_echo_the_value(tmp_path):
    _, raw = make_world(tmp_path)
    marker = "SENTINEL-VALUE-12345"
    for key, bad in (("gates", [marker]), ("spec", "../" + marker), ("label", marker + "/"), ("repo", marker)):
        with pytest.raises(ConfigError) as err:
            validate_config({**raw, key: bad})
        assert marker not in str(err.value)


@pytest.fixture(scope="module")
def module_world(tmp_path_factory):
    return make_world(tmp_path_factory.mktemp("w"))[1]


_ANY = settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


@_ANY
@given(st.lists(st.sampled_from(ALLOWED_GATES), min_size=1, max_size=6))
def test_property_every_subset_of_allowed_gates_is_accepted_in_canonical_order(module_world, gates):
    cfg = validate_config({**module_world, "gates": gates})
    assert cfg.gates == tuple(g for g in ALLOWED_GATES if g in gates)


@_ANY
@given(
    st.lists(st.sampled_from(ALLOWED_GATES), max_size=3),
    st.text(min_size=1, max_size=20).filter(lambda s: s not in ALLOWED_GATES),
)
def test_property_a_name_outside_the_list_rejects_the_config(module_world, good, bad):
    with pytest.raises(ConfigError):
        validate_config({**module_world, "gates": [*good, bad]})


@_ANY
@given(st.dictionaries(st.text(max_size=12), st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=30)), max_size=6))
def test_property_arbitrary_dicts_never_crash(module_world, extra):
    try:
        validate_config({**extra})
    except ConfigError:
        pass


@_ANY
@given(st.text(max_size=60))
def test_property_arbitrary_spec_text_never_escapes_the_repo(module_world, spec):
    try:
        cfg = validate_config({**module_world, "spec": spec})
    except ConfigError:
        return
    assert ".." not in cfg.spec.split("/") and not cfg.spec.startswith(("/", "-"))
    assert (cfg.repo / cfg.spec).resolve().relative_to(cfg.repo.resolve())
