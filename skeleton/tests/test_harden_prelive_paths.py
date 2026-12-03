"""Pre-live fixes, round 2: no absolute path in the written record, and a record write that cannot hang
(Requirement 24.8 to 24.12, tasks 8.5 to 8.8 and 8.10).

* An absolute path is found wherever it starts: after a backtick, a quote, ``-``, ``@``, ``*``, ``=``,
  ``:``, ``(`` or a letter, and in its URL-encoded (``%2F``) form. ``/mnt/<drive>/Users/<name>/`` is
  caught anywhere, so a Windows user name that WSL does not know never survives.
* A final guard reads every text of the serialised record and refuses the write when an absolute path is
  still there.
* ``_Ids.swap`` is near linear: 100k ids and 20k texts take seconds.
* ``_Prefixes`` is linear in the worst case: ids that share long prefixes over a long text of the same
  character take seconds too, and it gives the result of a plain leftmost-longest reference. Its build is
  linear in the ids (no sort, no comparison of one id with another), and its scan does not grow with the
  number of distinct id endings.

The user names and paths here are synthetic. No test starts kiro-cli, git or an OS sandbox.
"""

from __future__ import annotations

import builtins
import getpass
import hashlib
import json
import random
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import given, settings, strategies as st

import test_harden_record as codec_cases
from _gitutil import remove_tree
from redrabbit.hardener import cli, hardenrecord, output, pipeline

HOME = "/placeholder/home/alice"
USER = "alice"
MARK = "zqsecret"  # the private part of every probe; it must not reach the written bytes

# Every probe value of the review, then one per separator the review names, the URL-encoded forms and
# the WSL form of a Windows home folder. ``bob`` stands for a Windows user name that WSL does not know.
PROBES = [
    # the review's values as written
    "`/mnt/c/Users/bob/proj`",
    "`/srv/data/secret.txt`",
    "-C/srv/repo",
    "@/srv/args.txt",
    "-C/srv/kiro",
    "`/opt/bob/notes`",
    "x`/srv/wt",
    "`/etc/shadow`",
    # the same forms with the marker, and the other separators
    f"`/mnt/c/Users/bob/{MARK}`",
    f"`/srv/data/{MARK}.txt`",
    f"-C/srv/{MARK}",
    f"@/srv/{MARK}.txt",
    f"`/opt/bob/{MARK}`",
    f"x`/srv/{MARK}",
    f"`/etc/{MARK}`",
    f"\"/srv/{MARK}\"",
    f"'/srv/{MARK}'",
    f"-/srv/{MARK}",
    f"*/srv/{MARK}",
    f"key=/srv/{MARK}",
    f"key:/srv/{MARK}",
    f"f(/srv/{MARK})",
    f"--dir/srv/{MARK}",
    f"xC:\\srv\\{MARK}",
    f"xC:/srv/{MARK}",
    f"%2Fsrv%2F{MARK}",
    f"%2fsrv%2f{MARK}",
    f"x=%2Fsrv%2F{MARK}",
    f"%252Fsrv%252F{MARK}",
    f"%5Csrv%5C{MARK}",
    f"abc/mnt/d/Users/bob/{MARK}",
    f"/mnt/c/Users/bob/{MARK}",
]


@pytest.fixture
def out():
    root = Path(tempfile.mkdtemp(prefix="rr-prelive2-out-"))
    yield root / "out"
    remove_tree(root)


@pytest.fixture(autouse=True)
def synthetic_user(monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path(HOME)))
    monkeypatch.setattr(getpass, "getuser", lambda: USER)
    monkeypatch.setenv("USERPROFILE", HOME)
    monkeypatch.setenv("HOME", HOME)
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.setenv(key, USER)


def base_record() -> dict:
    """A valid record with one NOT CLOSED promise (a recorded escape vetoes CLOSED)."""
    rec = codec_cases.record([codec_cases.not_closed_promise()])
    rec.update(repo="repo", record_file="drill-record.json", planter_out="planter")
    return rec


def _promise(rec: dict) -> dict:
    return rec["promises"][0]


def _set_prompt(rec: dict, value: str) -> None:
    text = f"read {value} and write the test"
    _promise(rec)["session"] = codec_cases.session(prompt=text)


def _set_launch_arg(rec: dict, value: str) -> None:
    _promise(rec)["session"]["launch_args"].insert(1, value)


def _set_prefix(rec: dict, value: str) -> None:
    rec["kiro_cli_prefix"] = ["kiro-cli", value]


def _set_record_notes(rec: dict, value: str) -> None:
    rec["isolation_notes"] = f"notes {value}"


def _set_worktree_notes(rec: dict, value: str) -> None:
    _promise(rec)["isolation"]["worktrees"][0]["isolation_notes"] = f"notes {value}"


def _set_worktree_path(rec: dict, value: str) -> None:
    _promise(rec)["isolation"]["worktrees"][0]["path"] = value


def _set_escape(rec: dict, value: str) -> None:
    rec["escapes"] = [f"read {value}"]


def _set_headcount(rec: dict, value: str) -> None:
    rec["headcount"]["message"] = f"counted {value}"


def _set_session_reason(rec: dict, value: str) -> None:
    _promise(rec)["session"]["reason"] = f"ran {value}"


def _set_excerpt(rec: dict, value: str) -> None:
    _promise(rec)["session"]["output_excerpt"] = f"wrote {value}"


def _set_guard_line(rec: dict, value: str) -> None:
    _promise(rec)["guard_refusals"]["first"] = [f"refused {value}"]


def _set_attempt_reason(rec: dict, value: str) -> None:
    _promise(rec)["attempt"]["reason"] = f"checked {value}"


def _set_usage_reason(rec: dict, value: str) -> None:
    rec["usage"]["reason"] = f"read {value}"


def _set_files_written(rec: dict, value: str) -> None:
    _promise(rec)["files_written"].append(value)


def _set_repo(rec: dict, value: str) -> None:
    rec["repo"] = value


def _set_run_reason(rec: dict, value: str) -> None:
    _promise(rec)["proofs"]["escape"]["runs"][0]["reason"] = f"failed in {value}"


def _set_proof_reason(rec: dict, value: str) -> None:
    _promise(rec)["proofs"]["escape"]["reason"] = f"escaped from {value}"


FIELDS = {
    "prompt_text": _set_prompt,
    "launch_args": _set_launch_arg,
    "kiro_cli_prefix": _set_prefix,
    "isolation_notes": _set_record_notes,
    "worktree isolation_notes": _set_worktree_notes,
    "worktree path": _set_worktree_path,
    "escapes": _set_escape,
    "headcount.message": _set_headcount,
    "session.reason": _set_session_reason,
    "output_excerpt": _set_excerpt,
    "guard_refusals.first": _set_guard_line,
    "attempt.reason": _set_attempt_reason,
    "usage.reason": _set_usage_reason,
    "files_written": _set_files_written,
    "repo": _set_repo,
    "run reason": _set_run_reason,
    "proof reason": _set_proof_reason,
}


def assert_public(raw: bytes) -> None:
    folded = raw.decode("utf-8").casefold()
    for needle in (MARK, "/srv", "\\\\srv", "/mnt", "/opt", "/etc", "shadow", "bob", "%2f", "%5c", "%25"):
        assert needle not in folded, needle


@pytest.mark.parametrize("field", list(FIELDS))
@pytest.mark.parametrize("value", PROBES)
def test_an_absolute_path_never_reaches_the_written_record(out, field, value):
    rec = base_record()
    FIELDS[field](rec, value)
    output.write_out_folder(out, rec, {})
    raw = (out / output.RECORD_NAME).read_bytes()
    assert_public(raw)
    data = json.loads(raw.decode("utf-8"))
    session = _promise(data)["session"]
    assert session["prompt_sha256"] == hashlib.sha256(session["prompt_text"].encode("utf-8")).hexdigest()
    assert session["prompt_length"] == len(session["prompt_text"])
    hardenrecord.load_file(out / output.RECORD_NAME)


@pytest.mark.parametrize("value", PROBES)
def test_an_absolute_path_in_a_parametrized_id_is_redacted(out, value):
    rec = base_record()
    node = f"t/test_a.py::test_p[{value}]"
    run = _promise(rec)["proofs"]["escape"]["runs"][0]
    run["executed_test_ids"] = [node]
    run["reason"] = f"{node} failed"
    output.write_out_folder(out, rec, {})
    raw = (out / output.RECORD_NAME).read_bytes()
    assert_public(raw)
    written = json.loads(raw.decode("utf-8"))["promises"][0]["proofs"]["escape"]["runs"][0]
    form = "t/test_a.py::test_p[<redacted>:" + hashlib.sha256(value.encode("utf-8")).hexdigest()[:16] + "]"
    assert written["executed_test_ids"] == [form]


@pytest.mark.parametrize("value", [
    "tests/test_x.py", "my-pkg/x.py", "a/b", "and/or", "src/app/core.py", "1/2",
])
def test_a_relative_path_is_kept_as_written(out, value):
    rec = base_record()
    _set_launch_arg(rec, value)
    _set_files_written(rec, value)
    _promise(rec)["proofs"]["escape"]["runs"][0]["executed_test_ids"] = [f"t/test_a.py::test_p[{value}]"]
    rec["isolation_notes"] = f"notes {value}"
    output.write_out_folder(out, rec, {})
    data = json.loads((out / output.RECORD_NAME).read_text(encoding="utf-8"))
    promise = data["promises"][0]
    assert value in promise["session"]["launch_args"]
    assert promise["files_written"][-1] == value
    assert promise["proofs"]["escape"]["runs"][0]["executed_test_ids"] == [f"t/test_a.py::test_p[{value}]"]
    assert data["isolation_notes"] == f"notes {value}"


@pytest.mark.parametrize("value", [f"`/srv/{MARK}`", f"%2Fsrv%2F{MARK}", f"abc/mnt/c/Users/bob/{MARK}"])
def test_the_final_guard_refuses_a_record_that_still_holds_an_absolute_path(out, monkeypatch, value):
    monkeypatch.setattr(output, "scrub_text", lambda text: text)
    rec = base_record()
    _set_session_reason(rec, value)
    with pytest.raises(ValueError, match="absolute path"):
        output.write_out_folder(out, rec, {})
    assert not out.exists()


def test_the_cli_reports_a_refused_record_and_writes_nothing(out, monkeypatch, capsys):
    monkeypatch.setattr(output, "scrub_text", lambda text: text)
    rec = base_record()
    _set_session_reason(rec, f"`/srv/{MARK}`")
    record = hardenrecord.loads(json.dumps(rec))
    outcome = pipeline.HardenOutcome(record=record, diffs={}, exit_code=0, errors=())
    plan = SimpleNamespace(out=out, repo=Path("repo"), selected=(object(),))
    code = cli._report(plan, outcome)
    err = capsys.readouterr().err
    assert code == 1
    assert "the record could not be written" in err and "absolute path" in err
    assert not (out / output.RECORD_NAME).exists()


@pytest.mark.parametrize("value", [
    f"`/mnt/c/Users/bob/{MARK}`", f"see abc/mnt/e/Users/bob/{MARK} now", f"%2Fsrv%2F{MARK}",
])
def test_scrub_text_removes_a_windows_home_under_wsl_and_an_encoded_path(value):
    scrubbed = output.scrub_text(value)
    assert MARK not in scrubbed and "bob" not in scrubbed and "%2F" not in scrubbed


# ---------------------------------------------------------------------------------------------
# 8.6 the swap of raw ids in display text is near linear
# ---------------------------------------------------------------------------------------------

N_IDS = 100_000
N_TEXTS = 20_000
BOUND_SECONDS = 20.0  # the old swap took about 40 s on this size; the new one takes well under 2 s


def _hostile_ids() -> list[str]:
    return [f"tests/test_p.py::test_p[/{i}]" for i in range(N_IDS)]


def test_swap_of_100k_ids_over_20k_texts_finishes_in_seconds():
    ids = _hostile_ids()
    swapper = output._Ids(lambda text: "[/" in text, lambda text: "<private>:" + text)
    swapper.learn({"executed_test_ids": ids})
    texts = [f"ERROR collecting {ids[(i * 7) % N_IDS]} - boom {i}" for i in range(N_TEXTS)]
    started = time.perf_counter()
    swapped = [swapper.swap(text) for text in texts]
    elapsed = time.perf_counter() - started
    assert elapsed < BOUND_SECONDS, elapsed
    for i in (0, 1, N_TEXTS - 1):
        raw = ids[(i * 7) % N_IDS]
        assert swapped[i] == f"ERROR collecting {swapper.public(raw)} - boom {i}"
        assert "[/" not in swapped[i]


def test_swap_replaces_the_longest_id_at_each_place_and_keeps_other_text():
    swapper = output._Ids(lambda text: "[/" in text, lambda text: "<private>:" + text)
    short_id, long_id = "t/a.py::t[/x]", "t/a.py::t[/x]::u[/y]"
    swapper.learn({"executed_test_ids": [short_id, long_id]})
    a, b = swapper.public(short_id), swapper.public(long_id)
    assert swapper.swap(f"{long_id} and {short_id}, again {short_id}") == f"{b} and {a}, again {a}"
    assert swapper.swap("nothing here") == "nothing here"
    assert swapper.swap("") == ""


def test_a_record_with_100k_unsafe_ids_and_20k_errors_is_written_in_seconds(out):
    ids = _hostile_ids()
    rec = base_record()
    run = _promise(rec)["proofs"]["escape"]["runs"][0]
    run["executed_test_ids"] = ids
    errors = [f"ERROR collecting {ids[(i * 7) % N_IDS]} - boom" for i in range(N_TEXTS)]
    judge = {"complete": True, "items": [], "errors": errors, "started": [], "exit_code": 0, "ended": [],
             "outcomes": [], "phase_errors": [], "fault": ""}
    run["judge"] = {"collect": judge, "run": dict(judge, errors=[])}
    started = time.perf_counter()
    output.write_out_folder(out, rec, {})
    elapsed = time.perf_counter() - started
    assert elapsed < 60.0, elapsed  # about 9 s; the old swap alone took over 3 minutes here
    raw = (out / output.RECORD_NAME).read_bytes()
    assert b"[/" not in raw


# ---------------------------------------------------------------------------------------------
# 8.8 the swap is linear in the worst case (ids that share long prefixes, review round 2)
# ---------------------------------------------------------------------------------------------

def _prefix_ids(count: int) -> list[str]:
    """The review's hostile ids: ``"t"*k + "::t[/]"`` for k = 1 .. count, each a prefix chain of the next."""
    return ["t" * k + "::t[/]" for k in range(1, count + 1)]


def _record_with(ids: list[str], errors: list[str]) -> dict:
    rec = base_record()
    run = _promise(rec)["proofs"]["escape"]["runs"][0]
    run["executed_test_ids"] = ids
    judge = {"complete": True, "items": [], "errors": errors, "started": [], "exit_code": 0, "ended": [],
             "outcomes": [], "phase_errors": [], "fault": ""}
    run["judge"] = {"collect": judge, "run": dict(judge, errors=[])}
    return rec


def _timed_write(out: Path, rec: dict) -> float:
    started = time.perf_counter()
    output.write_out_folder(out, rec, {})
    return time.perf_counter() - started


def test_the_reviews_hostile_record_at_four_times_its_size_is_written_in_under_5_s(out):
    # The review: k = 1..600 and one 60 000-character errors entry took 8.7 s. Four times that size here.
    rec = _record_with(_prefix_ids(2400), ["t" * 240_000])
    elapsed = _timed_write(out, rec)
    assert elapsed < 5.0, elapsed
    raw = (out / output.RECORD_NAME).read_bytes()
    assert b"[/" not in raw


def test_a_16_mib_scale_record_of_prefix_ids_is_written_in_under_30_s(out):
    longest = "t" * 2000 + "::t[/]"
    errors = [(longest + " ") * 60 for _ in range(40)] + ["t" * 300_000 + "::t[/]" for _ in range(30)]
    rec = _record_with(_prefix_ids(2000), errors)
    size = len(json.dumps(hardenrecord.to_dict(rec)).encode("utf-8"))
    assert 12 * 1024 * 1024 <= size <= hardenrecord.MAX_RECORD_BYTES, size
    elapsed = _timed_write(out, rec)
    assert elapsed < 30.0, elapsed
    raw = (out / output.RECORD_NAME).read_bytes()
    assert b"[/" not in raw


def test_prefix_ids_are_swapped_longest_first_without_overlap():
    ids = _prefix_ids(50)
    forms = {raw: f"<f{len(raw)}>" for raw in ids}
    swaps = output._Prefixes(forms.items())
    text = "t" * 80 + "::t[/] and t::t[/]t::t[/] tt::t[ end"
    assert swaps.replace(text) == "t" * 30 + forms[ids[-1]] + " and " + forms[ids[0]] * 2 + " tt::t[ end"
    assert swaps.replace("t" * 1000) == "t" * 1000


def _reference(pairs: dict[str, str], text: str) -> str:
    """Leftmost-longest, non-overlapping: at each place the longest key that starts there."""
    keys = sorted((key for key in pairs if key), key=len, reverse=True)
    parts, pos = [], 0
    while pos < len(text):
        for key in keys:
            if text.startswith(key, pos):
                parts.append(pairs[key])
                pos += len(key)
                break
        else:
            parts.append(text[pos])
            pos += 1
    return "".join(parts)


@settings(max_examples=300, deadline=None)
@given(st.dictionaries(st.text("ab[/]:", min_size=0, max_size=7), st.text("XY", max_size=3), max_size=10),
       st.text("ab[/]:c", max_size=60))
def test_prefixes_replace_equals_a_plain_leftmost_longest_reference(pairs, text):
    assert output._Prefixes(pairs.items()).replace(text) == _reference(pairs, text)


# ---------------------------------------------------------------------------------------------
# 8.10 a linear build and a scan whose cost does not grow with the number of ids (review round 3)
# ---------------------------------------------------------------------------------------------

LONG = 200_000


def _timed_build(pairs) -> tuple[float, object]:
    started = time.perf_counter()
    swaps = output._Prefixes(pairs)
    return time.perf_counter() - started, swaps


def test_two_long_ids_that_share_their_last_characters_are_built_in_linear_time(monkeypatch):
    # Two ids of LONG characters that share their last LONG - 1: a sort followed by a common-prefix
    # search compares about LONG / 2 characters on each of log LONG steps. The build must insert each
    # reversed id directly: no sort, no comparison of one id with another.
    tail = "x" * (LONG - 1)
    pairs = [("a" + tail, "<A>"), ("b" + tail, "<B>")]
    calls: list[str] = []
    monkeypatch.setattr(output, "sorted", lambda *a, **k: calls.append("sorted") or builtins.sorted(*a, **k),
                        raising=False)
    if hasattr(output, "_common_prefix"):
        real = output._common_prefix
        monkeypatch.setattr(output, "_common_prefix", lambda *a: calls.append("_common_prefix") or real(*a))
    elapsed, swaps = _timed_build(pairs)
    monkeypatch.undo()
    assert calls == [], calls
    # Tight bound: no slower than building one id of the same total length (2 * LONG distinct steps).
    baseline = min(_timed_build([("y" * (2 * LONG), "<Y>")])[0] for _ in range(3))
    assert elapsed <= 2 * baseline + 0.05, (elapsed, baseline)
    assert elapsed < 2.0, elapsed
    assert swaps.replace("a" + tail + "b" + tail) == "<A><B>"
    assert swaps.replace(tail + tail) == tail + tail


SCAN_LENGTH = 30_000


def _ending_ids(count: int) -> list[str]:
    """Ids whose last characters are ``count`` distinct non-BMP characters, no two next to each other."""
    return [f"t::t[/]{chr(0x10000 + 2 * i)}" for i in range(count)]


def _best_scan(count: int, text: str) -> float:
    swaps = output._Prefixes((raw, "<f>") for raw in _ending_ids(count))
    best = float("inf")
    for _ in range(7):
        started = time.perf_counter()
        result = swaps.replace(text)
        best = min(best, time.perf_counter() - started)
        assert result == text
    return best


def test_a_scan_with_no_match_does_not_grow_with_the_number_of_distinct_id_endings():
    # Non-BMP characters that are never an id ending (odd offsets), so nothing matches anywhere.
    text = "".join(chr(0x10001 + 2 * (i % 4096)) for i in range(SCAN_LENGTH))
    small = _best_scan(32, text)
    big = _best_scan(4096, text)
    assert big <= 4 * small + 0.005, (small, big)


def test_prefixes_replace_equals_a_naive_reference_on_seeded_random_cases():
    rng = random.Random(20261203)
    alphabet = "ab:[/" + chr(0x1F600) + chr(0x10001)
    for _ in range(3000):
        endings = ["".join(rng.choices(alphabet, k=rng.randint(1, 3))) for _ in range(rng.randint(1, 3))]
        pairs: dict[str, str] = {}
        for i in range(rng.randint(0, 12)):
            raw = "".join(rng.choices(alphabet, k=rng.randint(0, 6))) + rng.choice(endings)
            pairs[raw] = f"<{i}>"
        pieces = list(pairs) + endings + list(alphabet)
        text = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 25)))
        assert output._Prefixes(pairs.items()).replace(text) == _reference(pairs, text), (pairs, text)