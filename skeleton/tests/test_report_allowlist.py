"""The allowlist model (task 7.7): Properties 3, 15, 16 and 17, the Privacy_Sidecar reader, no ``re``.

Every test here sets its own Privacy_Record with ``allow.using`` or passes it to ``redact``, so what
it shows is what the allowlist does and not what the open record of conftest lets through.
"""

from __future__ import annotations

import ast
import hashlib
import json
import time
from pathlib import Path

import pytest
from hypothesis import given, settings, strategies as st

from redrabbit.inputs import InputError
from redrabbit.report import allow, privacyfile, scan
from redrabbit.report.allow import TOKENS, Privacy, split_atoms
from redrabbit.report.redact import redact

REPORT = Path(__file__).resolve().parents[1] / "redrabbit" / "report"
STRICT = Privacy()
TOKEN_ATOMS = {"redacted", "path", "email", "credits"}

atoms = st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_", min_size=1, max_size=10)
pieces = st.one_of(
    atoms,
    st.sampled_from([" ", "  ", "\n", "\r\n", "/", "\\", "~", "@", ".", ",", ":", "::", "<", ">", "`", '"', "'",
                     "(", ")", "\t", "\x0c", "\x0b", "\r", "\u00a0", "\u200b", "\u2014", "\ufffd", "credits", "a/",
                     "b/", "https://", "file:///", "javascript:", "C:\\", "\\\\", "~/", "<path>", "<redacted>"]),
)
texts = st.lists(pieces, max_size=40).map("".join)


def records():
    return st.builds(
        lambda ids, tracked, logins: Privacy(
            tracked=frozenset(tracked), identifiers=frozenset(ids), logins=frozenset(logins)),
        st.lists(atoms, max_size=6),
        st.lists(st.lists(atoms, min_size=1, max_size=3).map("/".join), max_size=4),
        st.lists(atoms, max_size=2),
    )


def _chunks(text: str) -> list[str]:
    return [chunk for line in text.split("\n") for chunk in line.rstrip("\r").split(" ") if chunk]


def _tracked_core(chunk: str, privacy: Privacy) -> bool:
    core = chunk.strip("\"'`([{<").rstrip("\"'`)]}>,;:.!?").replace("\\", "/")
    core = core[2:] if core.startswith("./") else core
    for cut in ("::",):
        core = core.split(cut, 1)[0]
    head = core
    for index, ch in enumerate(core):
        if ch == ":" and index + 1 < len(core) and core[index + 1].isdigit():
            head = core[:index]
            break
    if head[:2] in ("a/", "b/") and head not in privacy.tracked:
        head = head[2:]
    return head in privacy.tracked


# ---------------------------------------------------------------------------
# Property 3 and Property 15
# ---------------------------------------------------------------------------


# Feature: report, Property 3: Redaction is idempotent and passes only the allowlist
@settings(max_examples=300, deadline=None)
@given(text=texts, privacy=records())
def test_property_3_redaction_is_idempotent(text, privacy):
    """**Validates: Requirements 15.1, 15.4**"""
    once = redact(text, privacy)
    assert redact(once, privacy) == once
    for ch in once:
        assert ch in allow.TEXT_CHARS or ch in "\n\r", (text, once)
    assert "\r" not in once.replace("\r\n", "")  # a lone CR never survives


# Feature: report, Property 15: No atom that is not allowed survives, and the login override holds
@settings(max_examples=300, deadline=None)
@given(text=texts, privacy=records())
def test_property_15_no_unlisted_atom_survives(text, privacy):
    """**Validates: Requirements 15.2, 15.11, 15.12**"""
    once = redact(text, privacy)
    for chunk in _chunks(once):
        has_path = any(ch in chunk for ch in "/\\~")
        if has_path and chunk not in TOKENS:
            assert _tracked_core(chunk, privacy) or "<path>" in chunk, (text, once, chunk)
            continue
        for atom in split_atoms(chunk):
            assert privacy.allowed(atom), (text, once, atom)
    # The login override: no login atom is left anywhere, tracked paths included.
    for atom in split_atoms(once):
        assert not privacy.is_login(atom), (text, once, atom)


@settings(max_examples=100, deadline=None)
@given(name=atoms.filter(lambda a: not a.isdigit() and not allow.EMPTY.allowed(a)))
def test_property_15_an_identifier_passes_and_its_login_override_does_not(name):
    """**Validates: Requirements 15.11, 15.12**"""
    assert redact(f"call {name} now", Privacy(identifiers=frozenset({name}))) == f"call {name} now"
    overridden = Privacy(identifiers=frozenset({name}), logins=frozenset({name.lower()}))
    assert redact(f"call {name} now", overridden) == "call <redacted> now"
    tracked = Privacy(tracked=frozenset({f"src/{name}.py"}), logins=frozenset({name.lower()}))
    assert redact(f"see src/{name}.py", tracked) == "see <path>"


# ---------------------------------------------------------------------------
# Property 16: two independent scan assertions
# ---------------------------------------------------------------------------

PLACES = (
    lambda v: {"map-1.html": f"<p>{v}</p>".encode()},
    lambda v: {"map-1.html": f'<p title="{v}">t</p>'.encode()},
    lambda v: {"map-1.html": f"<!-- {v} -->".encode()},
    lambda v: {"rr-site.json": json.dumps({"files": [], "format": "rr-site/1", "sources": [{"location": v}]}).encode()},
    lambda v: {"rr.css": f"/* {v} */\n".encode()},
)


# Feature: report, Property 16: The scan asserts the two things independently
@settings(max_examples=60, deadline=None)
@given(marker=st.text(alphabet="bcdfghjklmnpqrstvwxz", min_size=6, max_size=10), place=st.sampled_from(range(len(PLACES))))
def test_property_16_an_unlisted_atom_is_unlisted_text_and_nothing_else(marker, place):
    """**Validates: Requirement 15.8**"""
    marker = "zq" + marker  # no English word, no Generator_Atom
    found = {v.construct for v in scan.violations(PLACES[place](marker), privacy=STRICT)}
    assert "unlisted text" in found and "private value" not in found


@settings(max_examples=40, deadline=None)
@given(place=st.sampled_from(range(len(PLACES))))
def test_property_16_a_known_private_value_of_allowed_atoms_is_private_value_only(place):
    """**Validates: Requirement 15.8**"""
    value = "/home/project/work"  # every atom is an English word
    privacy = Privacy(private_values=privacyfile.known_private_values([value]))
    found = {v.construct for v in scan.violations(PLACES[place](value), privacy=privacy)}
    assert "private value" in found and "unlisted text" not in found


def test_property_16_a_login_atom_is_private_value_even_when_it_is_a_word():
    privacy = Privacy(logins=frozenset({"river"}))
    found = {v.construct for v in scan.violations({"map-1.html": b"<p>the river</p>"}, privacy=privacy)}
    assert "private value" in found  # (a login atom is never allowed, so it is unlisted text as well)


def test_property_16_the_scan_reads_no_output_of_the_redaction(monkeypatch):
    import redrabbit.report.redact as redact_module

    def fail(*_a, **_k):
        raise AssertionError("the scan called redact")

    monkeypatch.setattr(redact_module, "redact", fail)
    assert scan.violations({"map-1.html": b"<p>zqxname</p>"}, privacy=STRICT) == [scan.Violation("map-1.html", "unlisted text")]


def test_property_16_an_address_of_words_is_still_unlisted_text():
    # Every atom of a@b.example is allowed; the e-mail rule of the Redaction holds in the scan too.
    assert scan.violations({"map-1.html": b"<p>a@b.example</p>"}, privacy=STRICT) == [
        scan.Violation("map-1.html", "unlisted text")]
    assert scan.violations({"map-1.html": b"<p>@@ -1,2 +1,2 @@</p>"}, privacy=STRICT) == []


@given(text=texts)
def test_scan_atom_set_matches_unwrapped_spans(text):
    assert scan._unwrapped_atoms(text) == {
        text[start:end] for start, end, wrapped in allow.atom_spans(text) if not wrapped
    }


# ---------------------------------------------------------------------------
# Property 17: linear time, no re
# ---------------------------------------------------------------------------

ADVERSARIAL = {
    "one char": "a",
    "slashes": "/",
    "quotes": '"',
    "path runs": "/a ",
    "brackets": "(",
    "ats": "@",
    "comma groups": ",111",
    "corner brackets": "\u300c/a",
    "long word": "zqxlongword",
    "credit digits": "1 credits ",
}


def _best_of_three(function, value) -> float:
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter()
        function(value)
        best = min(best, time.perf_counter() - start)
    return best


@pytest.mark.parametrize("name", sorted(ADVERSARIAL))
def test_property_17_redaction_and_the_scan_take_linear_time(name):
    """**Validates: Requirement 15.4** (wall-clock ratio, best of 3, a generous limit)."""
    unit = ADVERSARIAL[name]
    small = unit * (50_000 // len(unit))
    large = unit * (200_000 // len(unit))

    def both(text):
        redact(text, STRICT)
        scan.violations({"map-1.html": ("<p>" + text + "</p>").encode("utf-8")}, privacy=STRICT)

    t_small = max(_best_of_three(both, small), 1e-3)
    t_large = _best_of_three(both, large)
    # 4x the input: a linear algorithm takes about 4x, a quadratic one 16x. The bound is loose
    # because three other runs share the machine.
    assert t_large / t_small < 10, (name, t_small, t_large)
    assert t_large < 20, (name, t_large)


@pytest.mark.parametrize("size", [200_000, 500_000])
@pytest.mark.parametrize("unit", ["credits(1 of 2", "'/a", r"'C:\a"])
def test_unclosed_forms_meet_the_report_time_budget(tmp_path, size, unit):
    from html import unescape

    from _report_support import drill_record_bytes, make_drill_dict
    from redrabbit.report import cli

    repeats, tail = divmod(size - 1, len(unit))
    value = unit * repeats + unit[:tail] + "x"
    started = time.perf_counter()
    scrubbed = redact(value, STRICT)
    redact_seconds = time.perf_counter() - started
    if unit.startswith("credits"):
        assert "<credits>" in scrubbed and "1" not in scrubbed and "2" not in scrubbed
    else:
        assert scrubbed == "'<path>"

    files = {"excerpt.txt": value.encode("ascii")}
    started = time.perf_counter()
    findings = scan.violations(files, privacy=STRICT)
    scan_seconds = time.perf_counter() - started
    assert (scan.Violation("excerpt.txt", scan.CREDIT_FIGURE) in findings) == unit.startswith("credits")

    record = make_drill_dict()
    record["answers"][0]["answer"]["stdout_excerpt"] = value
    path = tmp_path / "record.json"
    path.write_bytes(drill_record_bytes(record))
    (tmp_path / ".git").mkdir()
    out = tmp_path / "docs"
    started = time.perf_counter()
    code = cli.main(["--drill", str(path), "--out", str(out)])
    cli_seconds = time.perf_counter() - started
    assert code == cli.EXIT_OK
    assert scrubbed + "</pre>" in unescape((out / "map-1.html").read_text(encoding="utf-8"))
    assert max(redact_seconds, scan_seconds, cli_seconds) < 1, (redact_seconds, scan_seconds, cli_seconds)


@pytest.mark.parametrize("module", ["redact.py", "scan.py", "allow.py", "generator.py", "privacyfile.py"])
def test_property_17_no_regular_expression_in_the_privacy_modules(module):
    tree = ast.parse((REPORT / module).read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            assert all(alias.name != "re" for alias in node.names), module
        if isinstance(node, ast.ImportFrom):
            assert node.module != "re", module


def test_the_deleted_modules_and_names_are_gone():
    assert not (REPORT / "_di.py").exists()
    import redrabbit.report.redact as redact_module

    for name in ("PATTERNS", "INVISIBLE_FORMATS", "CONTROL_REPLACEMENTS", "PRIVATE_START"):
        assert not hasattr(redact_module, name), name
    assert "\u200b" not in redact("https://x.example/y", STRICT)


# ---------------------------------------------------------------------------
# The Privacy_Sidecar reader
# ---------------------------------------------------------------------------


def _sidecar(tmp_path: Path, record: bytes, **override) -> tuple[Path, str]:
    record_path = tmp_path / "drill-record.json"
    record_path.write_bytes(record)
    digest = hashlib.sha256(record).hexdigest()
    document = {"format": "rr-privacy/1", "record_sha256": digest, "tracked_paths": ["src/a.py"],
                "identifiers": ["max_attempts"], **override}
    privacyfile.sidecar_path(record_path, digest[:12]).write_text(json.dumps(document), encoding="utf-8")
    return record_path, digest


def test_a_sidecar_of_the_record_is_read(tmp_path):
    record_path, digest = _sidecar(tmp_path, b"{}")
    assert privacyfile.load_sidecar(record_path, digest, digest[:12]) == (["src/a.py"], ["max_attempts"])


def test_no_sidecar_gives_two_empty_lists(tmp_path):
    record_path = tmp_path / "drill-record.json"
    record_path.write_bytes(b"{}")
    digest = hashlib.sha256(b"{}").hexdigest()
    assert privacyfile.load_sidecar(record_path, digest, digest[:12]) == ([], [])


@pytest.mark.parametrize(
    "override",
    [
        {"record_sha256": "0" * 64},  # a sidecar of another record
        {"format": "rr-privacy/2"},
        {"tracked_paths": "src/a.py"},
        {"identifiers": [1]},
        {"extra": 1},
    ],
)
def test_a_sidecar_that_is_not_of_this_record_or_not_valid_is_refused(tmp_path, override):
    record_path, digest = _sidecar(tmp_path, b"{}", **override)
    with pytest.raises(InputError):
        privacyfile.load_sidecar(record_path, digest, digest[:12])


def test_a_record_with_a_sidecar_of_another_record_is_refused_by_the_command_with_exit_code_2(tmp_path, capsys):
    from _report_support import make_drill_dict
    from redrabbit.report import cli

    record = json.dumps(make_drill_dict(), sort_keys=True).encode("utf-8")
    record_path, digest = _sidecar(tmp_path, record, record_sha256="1" * 64)
    code = cli.main(["--out", str(tmp_path / "docs"), "--drill", str(record_path)])
    assert code == 2
    assert "another record" in capsys.readouterr().err


def test_login_names_and_known_private_values_come_from_the_record_strings():
    strings = ["C:\\Users\\Zqxuser\\proj", "/home/zqxother/x", "C:\\Users\\Public\\x"]
    assert privacyfile.login_atoms(strings) == frozenset({"zqxuser", "zqxother"})
    values = privacyfile.known_private_values(strings)
    assert "c:/users/zqxuser/proj" in values and "home/zqxother/x" in values


def test_a_tracked_path_that_could_carry_an_address_or_a_home_is_dropped():
    privacy = Privacy(tracked=frozenset({"zqx@example.invalid/drill.json", "~zqx/a", "a b/c", "a\\b", "src/a.py"}))
    assert privacy.tracked == frozenset({"src", "src/a.py"})
    assert redact("zqx@example.invalid/drill.json", privacy) == "<path>"


@pytest.mark.parametrize("label", ["credits_used", "creditsUsed", "remainingCredits", "CREDIT_BALANCE"])
def test_crosscheck_credit_labels_and_neighbouring_figures_are_private(label):
    value = f"7301 before\n{label}: 7301\nafter 7301"
    once = redact(value, STRICT)
    assert "7301" not in once
    assert redact(once, STRICT) == once
    assert scan.CREDIT_FIGURE in {v.construct for v in scan.violations(PLACES[0](value), privacy=STRICT)}


@pytest.mark.parametrize("value", [".kiro/specs:7301 credits used", "credits: a/.kiro/specs:7301"])
def test_crosscheck_credit_figures_cannot_ride_tracked_paths(value):
    privacy = STRICT.with_tracked([".kiro/specs/report/requirements.md"])
    once = redact(value, privacy)
    assert "7301" not in once and "<path>" in once
    assert redact(once, privacy) == once
    assert scan.CREDIT_FIGURE in {v.construct for v in scan.violations(PLACES[0](value), privacy=privacy)}


@pytest.mark.parametrize("value", ['"mark"@example.com', "support'@mail.com", "@example.com", "!@mail.com", "@@example.com"])
def test_crosscheck_quoted_symbol_and_missing_local_parts_fail_closed(value):
    assert redact(value, STRICT) == "<email>"
    assert scan.UNLISTED in {v.construct for v in scan.violations(PLACES[0](value), privacy=STRICT)}


def test_crosscheck_a_domain_is_private_even_when_its_words_are_source_identifiers():
    privacy = Privacy(identifiers=frozenset({"example", "com"}))
    assert redact("@example.com", privacy) == "<email>"
    assert scan.UNLISTED in {v.construct for v in scan.violations(PLACES[0]("@example.com"), privacy=privacy)}


@pytest.mark.parametrize("value", ["s1234567", "x7301", "USERNAME=s1234567", "user k4410921 signed in"])
def test_crosscheck_a_generated_letter_does_not_authorize_login_shaped_atoms(value):
    privacy = STRICT.with_fixed("abcdefghijklmnopqrstuvwxyz")
    assert any(ch.isdigit() for ch in value)
    assert not any(ch.isdigit() for ch in redact(value, privacy))
    assert scan.UNLISTED in {v.construct for v in scan.violations(PLACES[0](value), privacy=privacy)}


def test_crosscheck_only_exact_generated_guard_labels_are_admitted():
    # The label that the guard page prints for a Rule position (``guarddrill.report.guardview.row_label``):
    # written out here, because the skeleton never imports from ``apps/``.
    labels = frozenset(f"R{n:02d}" for n in range(1, 101))
    privacy = STRICT.with_labels(labels)
    assert privacy.labels == labels
    for label in labels:
        assert redact(label, privacy) == label
    for label in ("R00", "R1", "R007", "R101", "r01", "s1234567"):
        assert redact(label, privacy) == "<redacted>"


@pytest.mark.parametrize("value", [
    "e72e16c7e42f292c6912e7710c838347ae178b4a",
    "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318",
    "a" * 40, "F" * 64, "7" * 40, "9" * 64,
])
def test_crosscheck_unrecorded_hex_tokens_are_never_authorized_by_other_lists(value):
    privacy = Privacy(identifiers=frozenset({value}), fixed_atoms=frozenset({value}))
    assert redact(value, privacy) == "<redacted>"
    assert scan.UNLISTED in {v.construct for v in scan.violations(PLACES[0](value), privacy=privacy)}
    tracked = privacy.with_tracked([f"src/{value}.py"])
    assert not tracked.scan_allowed(value)
    assert redact(f"src/{value}.py", tracked) == "<path>"


def test_crosscheck_commit_and_computed_file_hashes_are_admitted_by_value_only():
    commit = "e72e16c7e42f292c6912e7710c838347ae178b4a"
    privacy = STRICT.with_digests(allow.commit_digests(commit))
    assert redact(commit, privacy) == commit
    assert redact(commit[:12], privacy) == commit[:12]
    data = b"the test passed\n"
    digest = hashlib.sha256(data).hexdigest()
    assert scan.violations({"rr.css": data, "map-1.html": f"<p>{digest}</p>".encode()}, privacy=STRICT) == []
    assert scan.UNLISTED in {v.construct for v in scan.violations(PLACES[0](digest), privacy=STRICT)}


def test_crosscheck_private_value_matcher_preserves_substring_and_folded_matches():
    privacy = Privacy(private_values=("srv/build000001/run.py", "home/zqx"))
    for text in ("prefix/srv/build000001/run.py:suffix", "C:\\HOME\\zqx\\work", "//SRV//build000001//run.py"):
        assert scan._private_value(text, privacy)
    assert not scan._private_value("srv/build000002/run.py", privacy)


def test_crosscheck_private_value_matcher_bounds_fail_closed(monkeypatch):
    monkeypatch.setattr(allow, "MAX_MATCHER_STATES", 4)
    privacy = Privacy(private_values=("srv/build/run.py",))
    assert privacy.private_matcher.saturated
    assert scan._private_value("the test passed", privacy)


def test_crosscheck_tracked_parent_expansion_has_a_depth_bound():
    limit = 64
    accepted = "/".join(["src"] * (limit - 1) + ["test.py"])
    refused = "src/" + accepted
    privacy = STRICT.with_tracked([accepted, refused])
    assert accepted in privacy.tracked
    assert refused not in privacy.tracked
    assert len(privacy.tracked) == limit
    assert redact(refused, privacy) == "<path>"
    assert privacy.with_digests(["a" * 64]).tracked == privacy.tracked
