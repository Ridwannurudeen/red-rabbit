"""Property tests of the Line app (Properties 1 to 9 of the line-app design).

Every property here is pure: it starts no git, pytest or hook process, so each runs at 100
examples. Property 8 copies a few small files into a temporary folder.
"""

from __future__ import annotations

import contextlib
import io
import json
import shlex
import shutil
import string
import sys
import tempfile
from datetime import date
from pathlib import Path
from unittest import mock

from _line_support import (
    QUOTES,
    REQUIREMENTS,
    SAMPLE_SET,
    app_parse,
    engine_namespace,
    legacy_parse,
)
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from line import acceptance, cli, defaults

PURE = settings(
    max_examples=100,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large, HealthCheck.filter_too_much],
)

TOKEN = st.text(alphabet="abc-_./1", min_size=1, max_size=4)
SAFE_TOKEN = TOKEN.filter(lambda t: not t.startswith("-"))
INT_TOKEN = st.sampled_from(["0", "1", "7", "-2", "x", "1.5"])

# (option, kind): "one" takes one value, "many" takes zero to three, "ints" takes integer text,
# "flag" takes none.
OPTIONS = {
    "drill": [("--repo", "one"), ("--spec", "one"), ("--rabbits", "one"), ("--out", "one"),
              ("--gates", "many"), ("--seeds", "ints"), ("--reviewer-agent", "one"),
              ("--kiro-cli", "many"), ("--confirm-credits", "flag")],
    "plant": [("--repo", "one"), ("--spec", "one"), ("--out", "one"), ("--confirm-credits", "flag"),
              ("--controls", "flag"), ("--per-promise", "one"), ("--promise", "one"),
              ("--promise", "one"), ("--kiro-cli", "many")],
    "render": [("--record", "one"), ("--out", "one")],
}


REQUIRED_OPTIONS = {
    "drill": {"--repo", "--spec", "--rabbits", "--out"},
    "plant": {"--repo", "--spec", "--out"},
    "render": {"--record", "--out"},
}


def _build_argv(draw, *, valid: bool) -> list[str]:
    """An argument list for one command. ``valid`` builds only accepted lists."""
    command = draw(st.sampled_from(sorted(OPTIONS)))
    chunks: list[list[str]] = []
    seen_promise = 0
    for option, kind in OPTIONS[command]:
        required = option in REQUIRED_OPTIONS[command]
        if option == "--promise":
            seen_promise += 1
            if seen_promise == 2 and not draw(st.booleans()):
                continue
        if required:
            include = valid or draw(st.sampled_from([True] * 9 + [False]))
        else:
            include = draw(st.sampled_from([True, True, False]))
        if not include:
            continue
        token = SAFE_TOKEN if valid else TOKEN
        if kind == "flag":
            values: list[str] = []
        elif kind == "one":
            count = 1 if valid else draw(st.sampled_from([1] * 17 + [0, 2, 2]))
            values = [draw(token) for _ in range(count)]
        elif kind == "ints":
            pool = st.integers(-5, 50).map(str) if valid else INT_TOKEN
            values = draw(st.lists(pool, min_size=1 if valid else 0, max_size=3))
        else:
            values = draw(st.lists(token, min_size=1 if valid else 0, max_size=3))
        chunks.append([option, *values])
    chunks = draw(st.permutations(chunks))
    argv = [command] + [token for chunk in chunks for token in chunk]
    if not valid and draw(st.sampled_from([False] * 19 + [True])):
        argv.append("--bogus")
    return argv


@st.composite
def argv_lists(draw) -> list[str]:
    """Mixed lists: most are accepted, some are refused for a missing or malformed part."""
    return _build_argv(draw, valid=False)


@st.composite
def valid_argv_lists(draw) -> list[str]:
    """Lists that both parsers must accept: every required option once, optional ones at random."""
    return _build_argv(draw, valid=True)


# Feature: line-app, Property 1: Parser parity
@PURE
@given(argv=argv_lists())
def test_property_1_parser_parity(argv: list[str]) -> None:
    ours = app_parse(argv)
    legacy = legacy_parse(argv)
    assert (ours is None) == (legacy is None), argv
    if ours is None:
        return
    expected = {k: v for k, v in vars(legacy).items() if k != "command"}
    assert vars(engine_namespace(ours)) == expected, argv


# Feature: line-app, Property 1: Parser parity (lists that must be accepted)
@PURE
@given(argv=valid_argv_lists())
def test_property_1_parser_parity_for_accepted_lists(argv: list[str]) -> None:
    ours = app_parse(argv)
    legacy = legacy_parse(argv)
    assert ours is not None and legacy is not None, argv
    expected = {k: v for k, v in vars(legacy).items() if k != "command"}
    assert vars(engine_namespace(ours)) == expected, argv

# Feature: line-app, Property 2: Defaults apply exactly when the option is absent
@PURE
@given(
    gates=st.one_of(st.none(), st.lists(st.sampled_from(["examples", "full", "reviewer"]), min_size=1, max_size=3)),
    seeds=st.one_of(st.none(), st.lists(st.integers(-5, 50), min_size=1, max_size=3)),
    kiro=st.one_of(st.none(), st.lists(TOKEN.filter(lambda t: not t.startswith("-")), min_size=1, max_size=3)),
    per_promise=st.one_of(st.none(), st.sampled_from(["1", "2", "10", "x"])),
    plant_kiro=st.one_of(st.none(), st.lists(TOKEN.filter(lambda t: not t.startswith("-")), min_size=0, max_size=2)),
)
def test_property_2_defaults_apply_exactly_when_absent(gates, seeds, kiro, per_promise, plant_kiro) -> None:
    before = (defaults.DEFAULT_GATES, defaults.DEFAULT_SEEDS, defaults.DEFAULT_KIRO_CLI,
              defaults.DEFAULT_PER_PROMISE)
    base = ["drill", "--repo", "r", "--spec", "s", "--rabbits", "b", "--out", "o"]
    argv = list(base)
    for option, value in (("--gates", gates), ("--seeds", seeds), ("--kiro-cli", kiro)):
        if value is not None:
            argv += [option, *[str(v) for v in value]]
    ns = cli.drill_namespace(app_parse(argv))
    assert ns.gates == (list(defaults.DEFAULT_GATES) if gates is None else gates)
    assert ns.seeds == (list(defaults.DEFAULT_SEEDS) if seeds is None else seeds)
    assert ns.kiro_cli == (list(defaults.DEFAULT_KIRO_CLI) if kiro is None else kiro)
    assert isinstance(ns.gates, list) and isinstance(ns.seeds, list) and isinstance(ns.kiro_cli, list)
    ns.gates.append("changed")
    ns.seeds.append(99)
    ns.kiro_cli.append("changed")

    pargv = ["plant", "--repo", "r", "--spec", "s", "--out", "o"]
    if per_promise is not None:
        pargv += ["--per-promise", per_promise]
    if plant_kiro is not None:
        pargv += ["--kiro-cli", *plant_kiro]
    pns = cli.plant_namespace(app_parse(pargv))
    assert pns.per_promise == (defaults.DEFAULT_PER_PROMISE if per_promise is None else per_promise)
    assert pns.kiro_cli == (None if plant_kiro is None else plant_kiro)

    after = (defaults.DEFAULT_GATES, defaults.DEFAULT_SEEDS, defaults.DEFAULT_KIRO_CLI,
             defaults.DEFAULT_PER_PROMISE)
    assert after == before
    # A second parse still gives the defaults: the first call's list changes did not leak.
    again = cli.drill_namespace(app_parse(base))
    assert again.gates == list(defaults.DEFAULT_GATES)


VALID = {
    "drill": ["drill", "--repo", "r", "--spec", "s", "--rabbits", "b", "--out", "o"],
    "plant": ["plant", "--repo", "r", "--spec", "s", "--out", "o"],
    "render": ["render", "--record", "x.json", "--out", "o"],
}
REQUIRED = {
    "drill": ["--repo", "--spec", "--rabbits", "--out"],
    "plant": ["--repo", "--spec", "--out"],
    "render": ["--record", "--out"],
}


# No option or subcommand of the app starts with one of these characters, so a text drawn from
# them is never read as an abbreviation of a real name.
UNLIKE_ANY_OPTION = "xyz0123456789"


def _drop_option(argv: list[str], option: str) -> list[str]:
    i = argv.index(option)
    return argv[:i] + argv[i + 2:]


@st.composite
def refused_argv(draw) -> list[str]:
    command = draw(st.sampled_from(sorted(VALID)))
    argv = list(VALID[command])
    fault = draw(st.sampled_from(["drop", "unknown-option", "bad-int", "unknown-command"]))
    if fault == "drop":
        return _drop_option(argv, draw(st.sampled_from(REQUIRED[command])))
    if fault == "unknown-option":
        return argv + ["--" + draw(st.text(alphabet=UNLIKE_ANY_OPTION, min_size=3, max_size=12)), "v"]
    if fault == "bad-int" and command == "drill":
        return argv + ["--seeds", draw(st.sampled_from(["x", "1.5", ""]))]
    word = draw(st.text(alphabet=UNLIKE_ANY_OPTION, min_size=3, max_size=12))
    return [word, *argv[1:]]


def _spied_engine(code: int = 0, raises: BaseException | None = None):
    spy = mock.Mock(return_value=code, side_effect=raises)
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch("redrabbit.drillcmd.run_drill", spy))
    stack.enter_context(mock.patch("redrabbit.rendercmd.run_render", spy))
    stack.enter_context(mock.patch("redrabbit.planter.cli.run_plant", spy))
    return spy, stack


# Feature: line-app, Property 3: A refused command line reaches no Engine function
@PURE
@given(argv=refused_argv())
def test_property_3_a_refused_command_line_reaches_no_engine_function(argv: list[str]) -> None:
    spy, stack = _spied_engine()
    err = io.StringIO()
    with stack, contextlib.redirect_stderr(err):
        code = cli.main(argv)
    assert code == 2, argv
    assert "line: error:" in err.getvalue()
    spy.assert_not_called()


# Feature: line-app, Property 4: Exit codes pass through
@PURE
@given(command=st.sampled_from(sorted(VALID)), code=st.integers(-3, 300))
def test_property_4_exit_codes_pass_through(command: str, code: int) -> None:
    spy, stack = _spied_engine(code=code)
    with stack:
        assert cli.main(VALID[command]) == code
    assert spy.call_count == 1


# Feature: line-app, Property 4: Exit codes pass through (unhandled exceptions)
@PURE
@given(
    command=st.sampled_from(sorted(VALID)),
    kind=st.sampled_from([RuntimeError, ValueError, OSError, KeyError, ZeroDivisionError]),
    message=st.text(alphabet=string.ascii_letters + string.digits + " .:-_", max_size=30),
)
def test_property_4_unhandled_exception_gives_one_line_and_code_1(command, kind, message) -> None:
    spy, stack = _spied_engine(raises=kind(message))
    err = io.StringIO()
    with stack, contextlib.redirect_stderr(err):
        code = cli.main(VALID[command])
    lines = err.getvalue().splitlines()
    assert code == 1
    assert len(lines) == 1 and lines[0].startswith(f"line: error: {kind.__name__}:")
    assert "Traceback" not in err.getvalue()


# ------------------------------------------------------------------ acceptance properties

RESULTS = ["real bug", "equivalent mutant", "wrong clause"]
NAMES = ["Maintainer", "maintainer", "MAINTAINER", "Someone Else", "Bob", "Maintainer K"]
RABBIT_ID = st.from_regex(r"[A-Za-z0-9][A-Za-z0-9._-]{0,8}", fullmatch=True)


# Feature: line-app, Property 5: Sign-off round trip
@PURE
@given(
    lines=st.lists(
        st.tuples(
            RABBIT_ID, st.sampled_from(RESULTS), st.dates(min_value=date(2000, 1, 1), max_value=date(2099, 12, 31)),
            st.sampled_from(NAMES), st.sampled_from(["", "- ", "* "]),
        ),
        max_size=12,
    ),
    noise=st.lists(st.sampled_from([
        "", "# heading", "<rabbit id>: real bug | equivalent mutant | wrong clause, <date>, <name>",
        "r1: maybe, 2026-01-02, Maintainer", "r1: real bug, 02/01/2026, Maintainer",
    ]), max_size=4),
)
def test_property_5_signoff_round_trip(lines, noise) -> None:
    text_lines = [f"{bullet}{rid}: {result}, {day.isoformat()}, {name}" for rid, result, day, name, bullet in lines]
    expected: dict[str, str] = {}
    for rid, result, _day, name, _bullet in lines:
        if name.casefold() == "maintainer":
            expected[rid] = result
    assert acceptance.parse_signoff("\n".join(noise + text_lines)) == expected


@st.composite
def drill_tables(draw):
    count = draw(st.integers(1, 6))
    gates = draw(st.lists(st.sampled_from(["examples", "full", "reviewer"]), min_size=1, max_size=3, unique=True))
    seeds = draw(st.integers(1, 3))
    verdicts = st.sampled_from(["ESCAPED", "CAUGHT", "DID_NOT_RUN"])
    table = {}
    for n in range(1, count + 1):
        for gate in gates:
            for seed in range(seeds):
                if draw(st.sampled_from([True, True, True, False])):
                    table[(f"r{n}", gate, seed)] = draw(st.sampled_from(["ESCAPED", "ESCAPED", "CAUGHT"]) | verdicts)
    return count, table


# Feature: line-app, Property 6: Escapes are exactly the rabbits that every seed let through
@PURE
@given(
    drilled=drill_tables(),
    signed=st.dictionaries(st.integers(1, 6), st.sampled_from(RESULTS + ["unsigned"]), max_size=6),
    plant_exit=st.sampled_from([0, 1, None]),
    drill_exit=st.sampled_from([0, 2, None]),
)
def test_property_6_escapes_are_exactly_what_every_seed_let_through(drilled, signed, plant_exit, drill_exit) -> None:
    count, table = drilled
    ids = [f"r{n}" for n in range(1, count + 1)]
    ac = list(QUOTES)
    planter = {"promises": [
        {"promise_id": ac[n - 1], "rabbits": [{"rabbit_id": f"r{n}", "promise_id": ac[n - 1], "quote": QUOTES[ac[n - 1]]}]}
        for n in range(1, count + 1)
    ]}
    drill = {
        "rabbits": [{"rabbit_id": rid, "patch_id": f"p-{rid}"} for rid in ids],
        "answers": [{"rabbit_id": r, "gate": g, "seed": s, "answer": {"verdict": v}} for (r, g, s), v in table.items()],
    }
    signoff = "\n".join(f"r{n}: {res}, 2026-01-02, Maintainer" for n, res in signed.items() if res != "unsigned")
    result = acceptance.findings(planter, drill, REQUIREMENTS, plant_exit=plant_exit,
                                 drill_exit=drill_exit, signoff_text=signoff)

    # The oracle reads the generated table, not the checker's own helpers.
    gates_seen = sorted({g for (_, g, _) in table})
    expected = []
    for rid in ids:
        gates = []
        for gate in gates_seen:
            seen = [v for (r, g, _s), v in table.items() if r == rid and g == gate]
            if seen and all(v == "ESCAPED" for v in seen):
                gates.append(gate)
        if gates:
            n = int(rid[1:])
            sign = signed.get(n, "unsigned")
            expected.append({"rabbit_id": rid, "gates": gates, "signoff": sign})
    assert result["escapes"] == expected
    assert result["holes"] == [e["rabbit_id"] for e in expected if e["signoff"] == "real bug"]
    assert set(result["holes"]) <= {e["rabbit_id"] for e in result["escapes"]}
    assert result["ok"] == all(c["ok"] for c in result["checks"])
    assert result["rabbit_count"] == count


PATH_PART = st.one_of(
    st.from_regex(r"[a-z][a-z0-9_-]{0,7}", fullmatch=True),
    st.sampled_from(["-first", "a&b", "a|b", "a;b", "$(whoami)", "a`b", "(x)", "<folder>", "a'b", 'a"b', "space here", "a\nb"]),
)
PATHS = st.builds(
    lambda root, parts: root + "/".join(parts),
    st.sampled_from(["", "/", "C:/"]),
    st.lists(PATH_PART, min_size=1, max_size=3),
)


# Feature: line-app, Property 7: Command builders round trip
@PURE
@given(sample_b=PATHS, plant_out=PATHS, drill_out=PATHS, canary_out=PATHS, set_out=PATHS,
       plant_exit=st.integers(0, 9), drill_exit=st.integers(0, 9))
def test_property_7_command_builders_round_trip(sample_b, plant_out, drill_out, canary_out, set_out,
                                                plant_exit, drill_exit) -> None:
    built = acceptance.acceptance_commands(sample_b, plant_out, drill_out, canary_out, set_out)
    check = built["check"]
    check[check.index("--plant-exit") + 1] = str(plant_exit)
    check[check.index("--drill-exit") + 1] = str(drill_exit)
    for label, argv in built.items():
        assert argv[:3] == ["python", "-m", "line"], label
        assert all(isinstance(a, str) and a for a in argv), label
        printed = acceptance._shell_text(argv)
        if sys.platform == "win32":
            assert json.loads(printed) == argv
        else:
            assert shlex.split(printed) == argv
        args = app_parse(argv[3:])
        assert args is not None, (label, argv)
        if label == "canary":
            assert (args.repo, args.out, args.promise, args.per_promise) == (
                Path(sample_b), Path(canary_out), ["AC-1"], "1")
            assert args.confirm_credits and not args.controls
        elif label == "plant":
            assert (args.repo, args.out) == (Path(sample_b), Path(plant_out))
            assert args.confirm_credits and args.controls
        elif label == "drill":
            assert (args.repo, args.rabbits, args.out) == (Path(sample_b), Path(plant_out), Path(drill_out))
            assert args.confirm_credits is True  # the default gates include reviewer
        elif label == "sample-set-drill":
            assert (args.repo, args.out, args.gates) == (Path(sample_b), Path(set_out), ["examples", "full"])
            assert args.confirm_credits is False
        else:
            assert (args.action, args.plant_exit, args.drill_exit, args.plant_dir, args.drill_dir, args.requirements) == (
                "check", plant_exit, drill_exit, Path(plant_out), Path(drill_out),
                Path(sample_b) / acceptance.SPEC_REL / "requirements.md")
            assert args.signoff == acceptance.REPO_ROOT / acceptance.SIGNOFF_REL


def _damage_copy(kind: str, index: int, planted: int) -> Path:
    root = Path(tempfile.mkdtemp(prefix="line-prop8-"))
    copy = root / "set"
    shutil.copytree(SAMPLE_SET, copy)
    name = f"b-rabbit-{index}"
    if kind == "delete-diff":
        (copy / f"{name}.diff").unlink()
    elif kind == "carriage-return":
        path = copy / f"{name}.diff"
        path.write_bytes(path.read_bytes() + b"\r\n")
    elif kind == "drop-manifest-entry":
        manifest = json.loads((copy / "rabbits.json").read_text(encoding="utf-8"))
        manifest["rabbits"] = [e for e in manifest["rabbits"] if e["diff"] != f"{name}.diff"]
        (copy / "rabbits.json").write_text(json.dumps(manifest), encoding="utf-8")
    elif kind == "change-recorded-patch":
        record = json.loads((copy / "drill-record.json").read_text(encoding="utf-8"))
        for r in record["rabbits"]:
            if r["rabbit_id"] == name:
                r["patch"] += "x"
        (copy / "drill-record.json").write_text(json.dumps(record), encoding="utf-8")
    else:
        record = json.loads((copy / "drill-record.json").read_text(encoding="utf-8"))
        record["planted_count"] = planted
        (copy / "drill-record.json").write_text(json.dumps(record), encoding="utf-8")
    return copy


# Feature: line-app, Property 8: The Rabbit_Set check fails for every single fault
@PURE
@given(
    kind=st.sampled_from(["delete-diff", "carriage-return", "drop-manifest-entry",
                          "change-recorded-patch", "change-planted-count"]),
    index=st.integers(1, 5),
    planted=st.integers(0, 12).filter(lambda n: n != 5),
)
def test_property_8_the_rabbit_set_check_fails_for_every_single_fault(kind, index, planted) -> None:
    copy = _damage_copy(kind, index, planted)
    try:
        checks = acceptance.check_sample_set(copy)
        assert any(not c["ok"] for c in checks), kind
    finally:
        shutil.rmtree(copy.parent, ignore_errors=True)


# Feature: line-app, Property 8: The Rabbit_Set check fails for every single fault (the undamaged copy)
def test_property_8_the_undamaged_copy_passes() -> None:
    root = Path(tempfile.mkdtemp(prefix="line-prop8-ok-"))
    try:
        shutil.copytree(SAMPLE_SET, root / "set")
        assert all(c["ok"] for c in acceptance.check_sample_set(root / "set"))
    finally:
        shutil.rmtree(root, ignore_errors=True)


# Feature: line-app, Property 9: Printed drill lines confirm credits exactly when the Engine says they spend credits
@PURE
@given(sample_b=PATHS, plant_out=PATHS, drill_out=PATHS, canary_out=PATHS, set_out=PATHS)
def test_property_9_printed_drill_lines_confirm_credits_exactly_when_they_spend(
        sample_b, plant_out, drill_out, canary_out, set_out) -> None:
    """**Validates: Requirements 9.12, 9.13, 5.6**"""
    from redrabbit.inputs import gates_spend_credits

    built = acceptance.acceptance_commands(sample_b, plant_out, drill_out, canary_out, set_out)
    for label in ("drill", "sample-set-drill"):
        argv = built[label]
        args = app_parse(argv[3:])
        assert args is not None and args.command == "drill", (label, argv)
        gates = list(defaults.DEFAULT_GATES) if args.gates is None else list(args.gates)
        spends = gates_spend_credits(gates)
        assert ("--confirm-credits" in argv) is spends, (label, argv)
        assert argv.count("--confirm-credits") == (1 if spends else 0)
        assert args.confirm_credits is spends
        assert cli.drill_namespace(args).confirm_credits is spends
    assert "--confirm-credits" in built["drill"]
    assert "--confirm-credits" not in built["sample-set-drill"]
