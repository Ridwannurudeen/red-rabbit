"""R4, R6.8, R8.3: hostile input fails closed and fast (P12).

Built from the review of the first build: a 40,001-character JSON value nested 20,000 levels crashed
the server, the record loader and the config loader, and a record with a 100,000-letter claim
stalled the parser for more than four seconds.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys

import pytest

from graveyard_shift import scrub as scrubmod
from graveyard_shift.config import ConfigError, load_config
from graveyard_shift.mcp_server import handle_line, serve
from graveyard_shift.records import RecordError, decode_record, load_record
from graveyard_shift.runner import _night_ok, list_nights, nights_dir

from conftest import APP, DEEP_JSON

PING = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"})
STALL_SECS = 10  # the patterns are linear; every case below runs in well under a second


def run_python(code: str, stdin: str = "", timeout: float = STALL_SECS) -> subprocess.CompletedProcess:
    env = dict(os.environ, PYTHONPATH=str(APP), PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [sys.executable, "-B", "-c", code], input=stdin, capture_output=True, cwd=str(APP),
        encoding="utf-8", errors="replace", timeout=timeout, env=env,
    )


# ---------------------------------------------------------------- blocker 5: deep JSON

def test_the_deep_value_is_under_every_size_limit():
    assert len(DEEP_JSON) == 40_001
    with pytest.raises(RecursionError):
        json.loads(DEEP_JSON)


def test_a_deep_line_gets_a_parse_error():
    out = json.loads(handle_line(DEEP_JSON))
    assert out["error"]["code"] == -32700 and "nested too deeply" in out["error"]["message"]
    nested = '{"jsonrpc":"2.0","id":1,"method":"ping","params":{"x":' + DEEP_JSON + "}}"
    assert json.loads(handle_line(nested))["error"]["code"] == -32700


def test_the_serve_loop_keeps_running_after_a_deep_line(world):
    cfg, _, _ = world
    stdout = io.StringIO()
    serve(io.StringIO(DEEP_JSON + "\n" + PING + "\n"), stdout, lambda: cfg)
    replies = [json.loads(x) for x in stdout.getvalue().splitlines()]
    assert replies[0]["error"]["code"] == -32700
    assert replies[1] == {"jsonrpc": "2.0", "id": 7, "result": {}}


def test_the_serve_loop_survives_an_unexpected_error(monkeypatch, world):
    cfg, _, _ = world
    from graveyard_shift import mcp_server

    def boom(*a, **k):
        raise RecursionError("deep")

    monkeypatch.setattr(mcp_server, "handle", boom)
    stdout = io.StringIO()
    serve(io.StringIO(PING + "\n" + PING + "\n"), stdout, lambda: cfg)
    replies = [json.loads(x) for x in stdout.getvalue().splitlines()]
    assert [r["error"]["code"] for r in replies] == [-32603, -32603]


def test_the_server_process_answers_and_exits_cleanly_after_a_deep_line():
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.run(
        [sys.executable, "-B", str(APP / "server.py")], input=DEEP_JSON + "\n" + PING + "\n",
        capture_output=True, cwd=str(APP), encoding="utf-8", errors="replace", timeout=60, env=env,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    replies = [json.loads(x) for x in proc.stdout.splitlines()]
    assert replies[0]["error"]["code"] == -32700 and replies[1]["result"] == {}
    assert "Traceback" not in proc.stderr


def test_a_deep_record_is_a_record_error(tmp_path):
    with pytest.raises(RecordError, match="nested too deeply"):
        decode_record(DEEP_JSON)
    path = tmp_path / "drill-record.json"
    path.write_text(DEEP_JSON, encoding="utf-8")
    with pytest.raises(RecordError, match="nested too deeply"):
        load_record(path)


def test_a_deep_config_is_a_config_error(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(DEEP_JSON, encoding="utf-8")
    with pytest.raises(ConfigError, match="nested too deeply"):
        load_config(path)


def test_a_deep_stored_report_json_is_listed_as_no_report(world):
    cfg, _, _ = world
    night = nights_dir(cfg.out_dir) / "20261125T020000Z"
    night.mkdir(parents=True)
    (night / "report.json").write_text(DEEP_JSON, encoding="utf-8")
    assert list_nights(cfg.out_dir) == [{"night": "20261125T020000Z", "status": "no report"}]
    assert _night_ok(cfg.out_dir, "20261125T020000Z") is False


# ---------------------------------------------------------------- blocker 6: claim stalls

def test_a_record_with_a_100000_letter_claim_parses_quickly():
    code = (
        "from graveyard_shift.records import parse_record\n"
        "raw = {'rabbits': [{'rabbit_id': 'r1', 'patch_id': 'p', 'claim': 'a' * 100000}],"
        " 'answers': [{'rabbit_id': 'r1', 'gate': 'examples', 'answer': {'verdict': 'ESCAPED'}}]}\n"
        "view = parse_record(raw)\n"
        "assert len(view.rabbits[0].claim) <= 160, len(view.rabbits[0].claim)\n"
        "print('ok')\n"
    )
    proc = run_python(code)
    assert proc.returncode == 0 and proc.stdout.strip() == "ok", proc.stderr[-2000:]


HOSTILE_SHAPES = {
    "letters": "'a' * 200000",
    "dotted": "'a.' * 100000",
    "jwt_like": "'eyJ-' * 50000",
    "at_signs": "'a@' * 100000",
    "secret_words": "'token.' * 33000",
    "slashes": "'/a' * 100000",
    "percent": "'%a' * 100000",
    "pem_heads": "'-----BEGIN ' * 20000",
    "url_credentials": "'://a:' * 40000",
    "long_domain": "'x@' + 'b' * 200000",
    "open_quotes": "'token=\"' * 30000",
    "names": "'Ada Lovelace ' * 15000",
}


@pytest.mark.parametrize("shape", sorted(HOSTILE_SHAPES))
def test_scrub_and_leak_scan_are_fast_on_hostile_text(shape):
    """The stored-report read path scans up to 200,000 characters, so the patterns themselves must be linear."""
    code = (
        "from graveyard_shift.scrub import find_leaks, one_line, scrub\n"
        f"text = {HOSTILE_SHAPES[shape]}\n"
        "find_leaks(text); out = scrub(text); line = one_line(text)\n"
        "assert find_leaks(out) == [] and find_leaks(line) == [] and len(line) <= 160\n"
        "print('ok')\n"
    )
    proc = run_python(code)
    assert proc.returncode == 0 and proc.stdout.strip() == "ok", proc.stderr[-2000:]


def test_one_line_never_examines_an_oversized_line_with_the_word_rules(monkeypatch):
    seen = []
    real = scrubmod._word

    def spy(word, allow):
        seen.append(word)
        return real(word, allow)

    monkeypatch.setattr(scrubmod, "_word", spy)
    out = scrubmod.one_line("before\n" + "word " * 100_000, 160)
    assert seen == ["before"]
    assert len(out) <= 160 and out.endswith("...")


def test_the_cut_drops_a_split_word_so_no_half_secret_is_left():
    token = "ghp_" + "A1b2" * 10
    text = "x " * ((scrubmod.MAX_SCAN - 10) // 2) + token
    out = scrubmod.one_line(text)
    assert "ghp_" not in out and "A1b2" not in out
    assert scrubmod.find_leaks(out) == []
