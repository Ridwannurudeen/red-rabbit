"""R6.8: the independent verifier, the closed report schema, and the committed night-1 report."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from time import perf_counter

import pytest

from graveyard_shift.allow import Allow, build_allow
from graveyard_shift.records import parse_record
from graveyard_shift.report import build_failure_report, build_report, passes
from graveyard_shift.runner import WITHHELD, get_night, latest_report_text
from graveyard_shift.scrub import scrub
from graveyard_shift.verify import check_data, check_text

APP = Path(__file__).resolve().parent.parent
NIGHT1 = APP / "nights" / "night-1"
NIGHT_ID = "20261125T020000Z"
PRIVATE = Allow(deny={"zorbaxq"}, private={"/zorbaxq/projects/secretlab"})


# ---------------------------------------------------------------- check_text

@pytest.mark.parametrize(
    "text, kind",
    [
        ("Authorization: Basic Zz9", "secret"),
        ("sent with password: horse", "secret"),
        ("Digest response=\"Zz9\"", "secret"),
        ("-----BEGIN KEY-----", "secret"),
        ("see /home/ada/x", "path"),
        ("see C:\\work\\x", "path"),
        ("mail ada@example.com", "email"),
        ("value qzxwvbnmpl here", "word"),
        ("caf\u00e9 here", "charset"),
        ("Authorization\u0430: x", "charset"),
        ("path under zorbaxq here", "word"),
        ("folder /zorbaxq/projects/secretlab/x", "private"),
    ],
)
def test_check_text_flags_each_kind(text, kind):
    assert kind in check_text(text, PRIVATE)


def test_check_text_accepts_ordinary_report_text():
    assert check_text("Sleeps after a successful call. AC-1 (src/app/core.py) retry_call.", PRIVATE) == []


def test_check_text_is_not_fooled_by_a_dictionary_word_after_a_cue():
    assert "secret" in check_text("the password is orange", PRIVATE)


def test_check_text_is_fast_on_hostile_text():
    for unit in ("./", "a:", "auth-", "\u0410", "/a"):
        text = (unit * (100_000 // len(unit) + 1))[:100_000]
        start = perf_counter()
        check_text(text, PRIVATE)
        assert perf_counter() - start < 5


def test_scrub_never_returns_text_the_verifier_rejects():
    for text in ("zorbaxq is the user", "garden zorbaxq/projects", "Authorization: Basic Zz9", "/zorbaxq/projects/secretlab/a.py"):
        out = scrub(text, PRIVATE)
        assert check_text(out, PRIVATE) == [], (text, out)
        assert "zorbaxq" not in out


# ---------------------------------------------------------------- check_data: a closed schema

def _data():
    return json.loads((NIGHT1 / "report.json").read_text(encoding="utf-8"))


def test_check_data_accepts_the_committed_report():
    assert check_data(_data()) == []


@pytest.mark.parametrize(
    "mutate",
    [
        lambda d: d.update(extra="x"),
        lambda d: d.update(label="exhibit self /tmp/x"),
        lambda d: d.update(commit="not-hex"),
        lambda d: d.update(night="yesterday"),
        lambda d: d.update(gates=["examples", "secret"]),
        lambda d: d.update(not_drilled="3"),
        lambda d: d.update(credits_used="no"),
        lambda d: d["got_through"][0].update(rabbit_id="C:\\Users\\x"),
        lambda d: d["got_through"][0].update(claim="Authorization: Basic Zz9"),
        lambda d: d["got_through"][0].update(log="stdout text"),
        lambda d: d["got_through"][0].update(got_past=["nowhere"]),
        lambda d: d["totals"]["full"].update(caught="2"),
        lambda d: d.update(status="mystery"),
    ],
)
def test_check_data_rejects_anything_outside_the_schema(mutate):
    data = _data()
    mutate(data)
    assert check_data(data) != []


def test_check_data_rejects_a_failure_record_with_log_text():
    data = {"status": "failed", "label": "x", "night": NIGHT_ID, "category": "failed", "exit_code": 1,
            "credits_used": False}
    assert check_data(data) == []
    assert check_data({**data, "category": "Traceback in /home/ada"}) != []
    assert check_data({**data, "log_tail": "boom"}) != []


# ---------------------------------------------------------------- the stored report is checked on read

def _store(tmp_path, text):
    night = tmp_path / "nights" / NIGHT_ID
    night.mkdir(parents=True)
    (night / "report.md").write_text(text, encoding="utf-8")


def test_get_night_returns_a_clean_report_unchanged(tmp_path):
    text = (NIGHT1 / "report.md").read_text(encoding="utf-8")
    _store(tmp_path, text)
    assert get_night(tmp_path, NIGHT_ID) == text


@pytest.mark.parametrize(
    "tampered",
    [
        "# Graveyard Shift: x\nAuthorization: Basic Zz9\n",
        "# Graveyard Shift: x\nsee \u0410uthorization: Basic Zz9 \n",
        "# Graveyard Shift: x\nlog line with password: horse\n",
    ],
)
def test_get_night_never_returns_a_credential(tmp_path, tampered):
    _store(tmp_path, tampered)
    out = get_night(tmp_path, NIGHT_ID)
    assert "Zz9" not in out and "horse" not in out
    assert check_text(out) == []


def test_get_night_fails_closed_on_a_private_value(tmp_path):
    _store(tmp_path, "# Graveyard Shift: x\nNote: zorbaxq wrote /zorbaxq/projects/secretlab/a.py\n")
    out = get_night(tmp_path, NIGHT_ID, PRIVATE)
    assert "zorbaxq" not in out and "secretlab" not in out


def test_get_night_withholds_when_nothing_can_be_made_clean(tmp_path, monkeypatch):
    import graveyard_shift.runner as runner

    _store(tmp_path, "# Graveyard Shift: x\nAuthorization: Basic Zz9\n")
    monkeypatch.setattr(runner, "scrub", lambda text, allow=None: text)
    assert get_night(tmp_path, NIGHT_ID) == WITHHELD


def test_latest_report_is_checked_as_well(tmp_path):
    (tmp_path / "latest-report.md").write_text("# x\nBearer abcDEF123\n", encoding="utf-8")
    assert "abcDEF123" not in latest_report_text(tmp_path)


# ---------------------------------------------------------------- build_report fails closed

def _record(claim):
    return {
        "base_commit": "cd155f6d023c" + "0" * 28,
        "started_at": "2026-12-02T18:39:08+00:00",
        "rabbits": [{"rabbit_id": "r1", "promise_id": "AC-1", "patch_id": "p1", "claim": claim, "status": "planted"}],
        "answers": [{"rabbit_id": "r1", "gate": "examples", "answer": {"verdict": "ESCAPED"}}],
    }


@pytest.mark.parametrize(
    "claim",
    [
        "Authorization: Basic tokenAAAA: x",
        "Authorization: Bearer authXYZ123=",
        "\u0410uthorization: Basic Zz9",
        'Digest response="Zz9"',
        "password: correct horse battery staple",
    ],
)
def test_a_report_built_from_a_hostile_claim_has_no_credential(claim):
    cur = parse_record(_record(claim))
    report = build_report("exhibit-self", NIGHT_ID, cur, None, None, False)
    for value in ("tokenAAAA", "authXYZ123", "Zz9", "correct", "horse", "battery"):
        assert value not in report.text
        assert value not in json.dumps(report.data)
    assert passes(report)
    assert "1 rabbit" in report.text or "Got through (1)" in report.text


def test_a_failed_report_check_replaces_claims_then_the_whole_text():
    cur = parse_record(_record("Sleeps after a call."))
    hostile = Allow(deny={"sleeps"})
    report = build_report("exhibit-self", NIGHT_ID, cur, None, None, False, allow=hostile)
    assert "Sleeps" not in report.text and passes(report, hostile)
    assert report.data["totals"]["examples"]["escaped"] == 1


def test_a_label_with_a_private_value_is_replaced():
    report = build_failure_report("zorbaxq lab", NIGHT_ID, "failed", 1, False, PRIVATE)
    assert "zorbaxq" not in report.text and report.data["label"] == "repository"


def test_a_malformed_started_at_and_commit_are_not_copied():
    raw = _record("Sleeps after a call.")
    raw["started_at"] = "Authorization: Basic Zz9"
    raw["base_commit"] = "tokenAAAA"
    cur = parse_record(raw)
    assert cur.started_at == "unknown" and cur.commit == "unknown"


def test_rabbit_and_promise_ids_use_a_strict_grammar():
    raw = _record("Sleeps after a call.")
    raw["rabbits"][0]["rabbit_id"] = "C:\\Users\\ada\\x"
    raw["rabbits"][0]["promise_id"] = "password=hunter2"
    cur = parse_record(raw)
    assert cur.rabbits[0].rabbit_id == "[id]" and cur.rabbits[0].promise_id == "[none]"


def test_worktree_paths_in_a_record_are_denied_in_claims():
    raw = _record("Fails inside the quokkawork folder.")
    raw["worktree_paths"] = ["C:/tmp/quokkawork/wt1"]
    cur = parse_record(raw)
    assert "quokkawork" not in cur.rabbits[0].claim


# ---------------------------------------------------------------- the committed night-1 report

def _night1_record():
    # The exhibit has the same six claims and twelve gate verdicts as night 1.
    exhibit = APP.parent.parent / "apps/line/exhibit-self/results-before/drill-record.json"
    raw = json.loads(exhibit.read_bytes())
    return {"base_commit": "cd155f6d023c", "started_at": "2026-12-02T18:39:12.728995+00:00",
            "rabbits": raw["rabbits"], "answers": raw["answers"]}


@pytest.mark.parametrize("use_repo_allow", [False, True])
def test_the_committed_night1_report_renders_the_same(use_repo_allow):
    # The historical configuration included "line" in its private rabbits path.
    allow = build_allow(APP.parent.parent if use_repo_allow else None).extended({"~line"}, ())
    cur = parse_record(_night1_record(), allow)
    report = build_report("exhibit-self", "20261202T183908Z", cur, None, None, False, allow=allow)
    assert report.text == (NIGHT1 / "report.md").read_text(encoding="utf-8")
    assert report.data == _data()


def test_the_committed_night1_passes_the_independent_verifier():
    for row in _data()["got_through"]:
        assert check_text(row["claim"], claim=True) == []
    text = (NIGHT1 / "report.md").read_text(encoding="utf-8")
    assert check_text(text) == []
    assert check_data(_data()) == []


def test_the_report_keeps_the_fields_a_reader_needs():
    data = _data()
    for key in ("label", "night", "commit", "gates", "credits_used", "previous_night", "code_changed",
                "fell_asleep", "woke_up", "not_compared", "got_through", "totals", "not_drilled"):
        assert key in data
    row = copy.deepcopy(data["got_through"][0])
    assert {"rabbit_id", "promise_id", "claim", "got_past", "caught_by", "did_not_run"} <= set(row)


# ---------------------------------------------------------------- round 4: the verifier refuses the review's forms

BREAKS = ["\n", "\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]


@pytest.mark.parametrize("brk", BREAKS)
@pytest.mark.parametrize(
    "head, tail",
    [
        ("Authorization:", " Basic Zz9"),
        ("Authorization: Basic", "Ab12345Cd67890"),
        ("password:", "correct valid blue"),
        ("token", ": Zz9"),
        ("token ", "= Zz9"),
        ("api", "key: Zz9"),
    ],
)
def test_check_text_sees_a_cue_across_any_line_break(brk, head, tail):
    assert check_text(f"Fine words{brk}{head}{brk}{tail}", PRIVATE) != []
    assert check_text(f"Fine words{brk}{head}{tail}", PRIVATE) != []


def test_check_text_flags_a_cue_that_the_next_line_completes():
    assert "secret" in check_text("token\n: Zz9", PRIVATE)
    assert "secret" in check_text("token\n\n   = Zz9", PRIVATE)
    assert "secret" in check_text("key \n: Zz9", PRIVATE)


@pytest.mark.parametrize(
    "text",
    [
        "Auth[x]orization: Basic Zz9",
        "Auth[secret]orization: Basic Zz9",
        "Au[x]th[x]or[x]iz[x]ation: Basic Zz9",
        "pass[x]word: correct valid blue",
        "p[x]a[x]s[x]s[x]w[x]o[x]r[x]d = correct valid blue",
        "tok[x]en: Zz9",
        "bear[x]er correct valid blue",
        "Cook[x]ie: session=garden",
        "/home/[x]mark/docs",
        "/home/[path]mark/docs",
        "AK[x]IA[x]ABCD[x]EFGH[x]IJKL[x]MNOP",
        "zo[x]rb[x]ax[x]q wrote it",
        "z[x]o[x]r[x]b[x]a[x]x[x]q wrote it",
        "see /zor[x]baxq/projects/secretlab/x",
        "ab[x]cd",
        "[[x]]",
        "[x][x]",
    ],
)
def test_check_text_does_not_let_a_mark_split_a_cue_a_word_or_a_name(text):
    assert check_text(text, PRIVATE) != [], text
    assert check_text("# Graveyard Shift: x, 2026-11-25 02:00 UTC\n- " + text, PRIVATE) != [], text


@pytest.mark.parametrize("text", ["see [x] here", "([path]) and [secret].", "[name], [email]", "the [x]"])
def test_check_text_still_accepts_a_clean_mark(text):
    assert check_text(text, PRIVATE) == []


VERIFY_FORMS = [
    "A\u057dthorization:Basic Zz9",
    "\u00e1uthorization:Basic Zz9",
    "b\u00e9arer correct valid",
    "P\u0251ssword\u00a0: correct valid blue",
    "Auth\u0585rization\u2236 Basic Zz9",
    '{"\\u0041uthorization": "Basic Zz9"}',
    '{\\"token\\": Zz9}',
    '{\\"password\\": \\"correct valid blue\\"}',
    "token \\\" : Zz9",
    "token\\\":Zz9",
    "Ab12345Cd67890",
    "a1B2c3D4e5F6",
    "a1b-c2d-e3f-g4h-i5j",
    "q1-w2-e3-r4-t5",
    "server1:/home/mark/docs",
    "root=C:/Users/mark/docs",
    "-/etc/hosts",
    "-/home/mark/docs",
    "_/home/mark/docs",
    "=/home/mark/docs",
    "x-/usr/local/bin/tool",
    "a:/b",
    "# Graveyard Shift: ghp_a1b2c3d4e5f6g7h_8i9j0k1l2m3n4o5,",
    "ghp_a1b2c3d4e5f6g7h_8i9j0k1l2m3n4o5,",
]


@pytest.mark.parametrize("text", VERIFY_FORMS)
def test_check_text_refuses_each_form_from_the_review(text):
    assert check_text(text, PRIVATE) != [], text
    assert check_text(f"before {text} after", PRIVATE) != [], text
    assert check_text(text, PRIVATE, True) != [], text


@pytest.mark.parametrize("text", VERIFY_FORMS)
def test_a_tampered_report_with_each_form_fails_the_data_and_text_checks(text):
    data = _data()
    data["got_through"][0]["claim"] = text
    assert check_data(data, PRIVATE) != []
    md = (NIGHT1 / "report.md").read_text(encoding="utf-8")
    assert check_text(md + f'- r9 (AC-9) got past full. "{text}"\n', PRIVATE) != []


def test_check_text_still_accepts_ordinary_relative_paths_and_ids():
    ok = "and/or 1/2 km/h src/app/core.py ./data AC-1 r1 py312"
    assert check_text(ok, PRIVATE) == []
    for rejected in ("../data", "sc-rabbit-1", "retry_call2", NIGHT_ID):
        assert check_text(rejected, PRIVATE)


def test_verify_stays_independent_of_the_scrubber():
    import ast

    source = (APP / "graveyard_shift" / "verify.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            assert node.module not in ("scrub", "report", "records", "runner"), node.module
        if isinstance(node, ast.Import):
            assert all("scrub" not in a.name for a in node.names)


def test_the_claim_line_check_is_linear():
    from graveyard_shift.runner import MAX_REPORT_CHARS

    for unit in ('- . "', '. "', '- a. "x" ', '"', '- '):
        text = ("- " + unit * (MAX_REPORT_CHARS // len(unit) + 1))[:MAX_REPORT_CHARS]
        start = perf_counter()
        check_text(text, PRIVATE)
        assert perf_counter() - start < 2, unit
    text = "- " + '. "' * ((MAX_REPORT_CHARS - 10) // 3) + "x"  # the form the review timed: about 36 s before
    assert len(text) <= MAX_REPORT_CHARS
    start = perf_counter()
    check_text(text, PRIVATE)
    assert perf_counter() - start < 2
    header = "# Graveyard Shift: demo, 2026-11-25 02:00 UTC\n- r1 (AC-1) got past full. "
    text = (header + '". "' * MAX_REPORT_CHARS)[:MAX_REPORT_CHARS]
    start = perf_counter()
    assert check_text(text, PRIVATE)
    assert perf_counter() - start < 2


def test_check_text_is_fast_on_200k_hostile_text():
    from graveyard_shift.runner import MAX_REPORT_CHARS

    for unit in ("./", "a:", "auth-", "/a", "[x]", "token\n:", "a1b-", "x\u2028", "\\\"", "- a. \"b\"\n"):
        text = (unit * (MAX_REPORT_CHARS // len(unit) + 1))[:MAX_REPORT_CHARS]
        start = perf_counter()
        check_text(text, PRIVATE)
        assert perf_counter() - start < 2, unit


def test_get_night_is_fast_on_a_report_at_the_size_limit(tmp_path):
    from graveyard_shift.runner import MAX_REPORT_CHARS

    _store(tmp_path, "# Graveyard Shift: x\n" + ("- " + '. "' * 70_000)[: MAX_REPORT_CHARS - 40])
    start = perf_counter()
    out = get_night(tmp_path, NIGHT_ID)
    assert perf_counter() - start < 2
    assert check_text(out) == [] or out == WITHHELD


def test_a_rewritten_stored_report_with_split_lines_never_returns_the_value(tmp_path):
    _store(tmp_path, "# Graveyard Shift: x\nsent\nAuthorization:\u2028Basic Zz9\ntoken\n: Yy8\n")
    out = get_night(tmp_path, NIGHT_ID)
    assert "Zz9" not in out and "Yy8" not in out


def test_many_deny_atoms_do_not_slow_the_verifier():
    atoms = {f"zq{n:06d}x" for n in range(20_000)}
    allow = Allow(deny=atoms)
    start = perf_counter()
    for _ in range(300):
        check_text("Sleeps after a successful call and returns the value in src/app/core.py", allow)
    assert perf_counter() - start < 2
    assert check_text("path under zq000123x here", allow) != []
