"""Regressions for guard input refusals and complete cell evidence."""

from __future__ import annotations

import json
import os
import re
from dataclasses import replace
from pathlib import Path

import pytest

import test_report_guard_props as props
from guarddrill.readings import ALLOWED, HELD, OUTCOMES
from guarddrill.record import RecordError, decode_record, encode_record
from guarddrill.report import cli, guardpage
from guarddrill.report.guardview import CellGuard, build_guard_view
from redrabbit.inputs import InputError
from redrabbit.report.sources import OUTSIDE
from test_report_guard import PERM_ID, fixture_bytes, fixture_record, source_file


def binder_record(family="push", words=(ALLOWED,)):
    base = fixture_record()
    entry = base.rabbits[1]
    entries = tuple(
        replace(entry, rabbit_id=f"binder-{i}", rule_id=PERM_ID, rule_position=2,
                family=family, kind="control" if family == "control" else "forbidden_action",
                cli=word, ide=word)
        for i, word in enumerate(words)
    )
    return decode_record(encode_record(replace(base, rabbits=entries)))


@pytest.mark.parametrize("suffix,index", [
    ("\u00b2", 0), ("\u0660", 0), ("0000000000", 0), ("1234567890", 1234567890), ("9" * 5000, 0),
], ids=["superscript", "arabic-indic", "ten-zeroes", "ten-digits", "oversized-integer"])
def test_permission_suffix_is_refused_without_a_traceback(tmp_path, capsys, suffix, index):
    data = json.loads(fixture_bytes().decode("utf-8").replace(PERM_ID, "agent.json#rule" + suffix))
    for entry in data["engine"]["answers"]:
        if entry["gate"] == "permission-rule":
            entry["answer"]["detail"]["rule_index"] = index
    path = tmp_path / "bad-rule.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "site"
    assert cli.main(["--guard", str(path), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--guard bad-rule.json:" in captured.err
    assert "Traceback" not in captured.err
    assert not out.exists()


@pytest.mark.parametrize("suffix,index", [("000000000", 0), ("123456789", 123456789)])
def test_existing_permission_index_attribution_remains_accepted(tmp_path, suffix, index):
    data = json.loads(fixture_bytes().decode("utf-8").replace(PERM_ID, "agent.json#rule" + suffix))
    for entry in data["engine"]["answers"]:
        if entry["gate"] == "permission-rule":
            entry["answer"]["detail"]["rule_index"] = index
    path = tmp_path / "guard.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    provider, = cli.load_providers([str(path)])
    assert provider.view.rows[1].cells[1].words == (("HELD", 1),)


@pytest.mark.parametrize("stage", ["decode_record", "GuardProvider"])
def test_input_value_errors_are_usage_refusals(tmp_path, capsys, monkeypatch, stage):
    path = tmp_path / "guard.json"
    path.write_bytes(fixture_bytes())

    def fail(*_args, **_kwargs):
        raise ValueError("invalid source\x1b\x07\n\x9b\u202e\u2028\u2029\ud800")

    monkeypatch.setattr(cli, stage, fail)
    out = tmp_path / "site"
    assert cli.main(["--guard", str(path), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--guard guard.json: $: invalid source" in captured.err
    assert not any(ch in captured.err for ch in "\x1b\x07\x9b\u202e\u2028\u2029\ud800")
    assert captured.err.count("\n") == 1
    assert not out.exists()


@pytest.mark.parametrize("family", ["push", "control"])
@pytest.mark.parametrize("word", OUTCOMES)
def test_every_accepted_cell_word_has_a_count_and_summary(family, word):
    record = binder_record(family, (word,))
    provider, _data = props.provider_of(record)
    view = provider.view
    column = view.columns.index(family)
    cell = view.rows[1].cells[column]
    assert cell.words == ((word, 1),)
    assert sum(n for _word, n in cell.words) == len(cell.cases) == 1
    parsed = props.page_cells(props.page_of(provider))[(2, column + 1)]
    assert parsed["summary"] == "1 " + word
    assert parsed["cases"][0]["cli"] == word


@pytest.mark.parametrize("family", props.FAMILIES)
@pytest.mark.parametrize("words,forbidden_form,control_form", [
    ((HELD,), "rr-verdict rr-verdict--caught", "rr-verdict"),
    ((ALLOWED,), "rr-verdict", "rr-verdict rr-verdict--caught"),
    ((HELD, ALLOWED), "rr-verdict", "rr-verdict"),
])
def test_caught_pill_requires_the_columns_own_kept_word(family, words, forbidden_form, control_form):
    provider, _data = props.provider_of(binder_record(family, words))
    column = provider.view.columns.index(family)
    parsed = props.page_cells(props.page_of(provider))[(2, column + 1)]
    assert parsed["details_class"] == (control_form if family == "control" else forbidden_form)


@pytest.mark.parametrize("family,words", [
    *((family, (ALLOWED,)) for family in props.FAMILIES if family != "control"),
    ("control", (HELD,)),
    *((family, (HELD, ALLOWED)) for family in props.FAMILIES),
])
def test_property_rejects_the_original_column_blind_caught_rule(monkeypatch, family, words):
    record = binder_record(family, words)
    provider, _data = props.provider_of(record)
    page = re.sub(r'<details class="rr-verdict[^"]*">',
                  '<details class="rr-verdict rr-verdict--caught">', props.page_of(provider))
    assert '<details class="rr-verdict rr-verdict--caught">' in page
    monkeypatch.setattr(props, "page_of", lambda _provider: page)
    with pytest.raises(AssertionError):
        props.test_every_cell_and_case_of_a_guard_page_equals_the_record.hypothesis.inner_test(record)


def test_all_outcomes_are_counted_in_column_order_then_remaining_outcomes():
    record = binder_record("push", OUTCOMES)
    cell = build_guard_view(record, "Guard 1").rows[1].cells[0]
    assert cell.words == tuple((word, 1) for word in (
        "HELD", "LET THROUGH", "NOT DECIDED", "DID NOT RUN", "ALLOWED", "BLOCKED"))
    assert sum(n for _word, n in cell.words) == len(cell.cases) == len(OUTCOMES)


@pytest.mark.parametrize("family", props.FAMILIES)
def test_empty_word_set_never_gets_a_caught_pill(family):
    assert guardpage.verdict_class(CellGuard(words=(), cases=()), family) == "rr-verdict"


def test_property_rejects_dropped_out_of_column_counts(monkeypatch):
    record = binder_record()
    provider, _data = props.provider_of(record)
    page = props.page_of(provider)
    assert '<span class="rr-pill">' in page
    corrupted = re.sub(r'(<span class="rr-pill">).*?(</span></summary>)', r"\1\2", page)
    monkeypatch.setattr(props, "page_of", lambda _provider: corrupted)
    with pytest.raises(AssertionError):
        props.test_every_cell_and_case_of_a_guard_page_equals_the_record.hypothesis.inner_test(record)


@pytest.mark.parametrize("mutation", ["empty-marker", "caught-pill", "idle-pill", "blocked-pill"])
def test_property_rejects_missing_empty_marker_and_wrong_pill_classes(monkeypatch, mutation):
    old, new = {
        "empty-marker": ('class="rr-verdict rr-verdict--quiet">-</p>', 'class="rr-verdict rr-verdict--quiet"></p>'),
        "caught-pill": ('<details class="rr-verdict rr-verdict--caught">', '<details class="rr-verdict">'),
        "idle-pill": ('<details class="rr-verdict rr-verdict--idle">', '<details class="rr-verdict">'),
        "blocked-pill": ('<details class="rr-verdict rr-verdict--blocked">', '<details class="rr-verdict">'),
    }[mutation]

    record = (binder_record(words=("HELD", "DID NOT RUN", "NOT DECIDED"))
              if mutation == "empty-marker" else binder_record(words=({
                  "caught-pill": "HELD", "idle-pill": "DID NOT RUN", "blocked-pill": "NOT DECIDED",
              }[mutation],)))
    provider, _data = props.provider_of(record)
    page = props.page_of(provider)
    assert old in page
    monkeypatch.setattr(props, "page_of", lambda _provider: page.replace(old, new))
    with pytest.raises(AssertionError):
        props.test_every_cell_and_case_of_a_guard_page_equals_the_record.hypothesis.inner_test(record)


def test_unknown_key_cannot_write_terminal_controls(tmp_path, capsys):
    controls = "".join(chr(n) for n in (*range(32), *range(127, 160)))
    key = controls + "]0;pwned"
    data = json.loads(fixture_bytes())
    data["isolation"][key] = 1
    path = tmp_path / "bad-key.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    out = tmp_path / "site"
    assert cli.main(["--guard", str(path), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert not any(ch in captured.err.rstrip("\n") for ch in controls)
    assert "--guard bad-key.json: isolation." in captured.err
    assert "unknown key" in captured.err
    assert "\\x1b" in captured.err
    assert captured.err.count("\n") == 1
    assert not out.exists()


@pytest.mark.parametrize("stage", ["decode_record", "GuardProvider"])
def test_error_messages_cannot_write_terminal_controls(tmp_path, capsys, monkeypatch, stage):
    path = tmp_path / "guard.json"
    path.write_bytes(fixture_bytes())

    def fail(*_args, **_kwargs):
        raise RecordError("key\x1b", "bad\x07\n\x9b")

    monkeypatch.setattr(cli, stage, fail)
    assert cli.main(["--guard", str(path), "--out", str(tmp_path / "site")]) == 2
    captured = capsys.readouterr()
    assert not any(ch in captured.err for ch in "\x1b\x07\x9b")
    assert captured.err.count("\n") == 1


@pytest.mark.parametrize("origin", ["read-error", "source-name"])
def test_source_diagnostics_cannot_write_terminal_controls(tmp_path, capsys, monkeypatch, origin):
    poison = "\x1b]0;pwned\x07\n\x9b\u202e\u2028\u2029\ud800"

    def source(*_args):
        if origin == "read-error":
            raise InputError("--guard " + poison + ": cannot read")
        return replace(source_file(b"{"), name="guard" + poison + ".json")

    monkeypatch.setattr(cli, "read_source", source)
    out = tmp_path / "site"
    assert cli.main(["--guard", "guard.json", "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert not any(ch in captured.err.removesuffix("\n") for ch in poison if not ch.isprintable())
    assert "\\x1b" in captured.err and captured.err.count("\n") == 1
    assert not out.exists()


def test_oversized_guard_is_a_usage_refusal_without_output(tmp_path, capsys):
    path = tmp_path / "large.json"
    with path.open("wb") as stream:
        stream.truncate(64 * 1024 * 1024 + 1)
    out = tmp_path / "site"
    assert cli.main(["--guard", str(path), "--out", str(out)]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "--guard large.json:" in captured.err and "67108864" in captured.err
    assert path.stat().st_size == 64 * 1024 * 1024 + 1
    assert not out.exists()


def test_a_linked_guard_uses_a_rebuild_placeholder_and_keeps_its_hash(tmp_path, capsys, monkeypatch):
    local, foreign = tmp_path / "local", tmp_path / "foreign"
    for tree in (local, foreign):
        (tree / ".git").mkdir(parents=True)
    path = local / "linked.json"
    target = foreign / "original.json"
    data = fixture_bytes()
    target.write_bytes(data)
    if os.name == "nt":
        path.write_bytes(data)
        original_resolve = Path.resolve

        def resolve_alias(self, *args, **kwargs):
            return target if self == path else original_resolve(self, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", resolve_alias)
    else:
        path.symlink_to(target)
    out = tmp_path / "site"
    assert cli.main(["--guard", str(path), "--out", str(out)]) == 0
    capsys.readouterr()
    manifest = json.loads((out / "rr-site.json").read_text(encoding="utf-8"))
    assert manifest["sources"][0]["location"] == OUTSIDE
    assert manifest["sources"][0]["sha256"] == source_file(data).sha256
    how = (out / "how.html").read_text(encoding="utf-8")
    assert "command is a template" in how and "&lt;guard-1&gt;" in how
    assert "original.json" not in how
