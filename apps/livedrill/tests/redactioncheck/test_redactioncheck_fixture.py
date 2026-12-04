"""The public fixture profile (spec live-redaction-check, R-5)."""

from __future__ import annotations

import ast
import getpass
import json
import os
import re
from pathlib import Path

import pytest

import rcsupport
from livedrill import redactioncheck, redactionfixture as fixture

SOURCE = Path(fixture.__file__).read_text(encoding="utf-8")


def machine_names() -> set[str]:
    """The names of this machine that must never reach the profile (read here, only to look for them)."""
    names = {getpass.getuser(), Path.home().name, *Path.home().parts}
    for key in ("USERNAME", "USER", "LOGNAME", "COMPUTERNAME", "HOSTNAME"):
        if os.environ.get(key):
            names.add(os.environ[key])
    return {n.lower() for n in names if len(n) >= 3 and n not in ("\\", "/") and not re.fullmatch(r"[A-Za-z]:\\?", n)}


def fixture_text() -> str:
    data = [fixture.VERSION, fixture.TRACKED, fixture.IDENTIFIERS, fixture.LOGINS, fixture.PRIVATE_VALUES, fixture.DIGESTS,
            fixture.LABELS, fixture.SHIFT_DENY, fixture.SHIFT_PRIVATE, fixture.SHIFT_OUT_DIR, fixture.SHIFT_WORDS]
    return json.dumps(data).lower()


def test_the_version_and_the_fingerprint_are_pinned_together():
    assert fixture.VERSION == "public-fixture-1"
    assert fixture.fingerprint() == fixture.FINGERPRINT  # a change to a value needs a new version and a new pin


def test_the_fingerprint_covers_every_value():
    base = fixture.fingerprint()
    for name in ("TRACKED", "IDENTIFIERS", "LOGINS", "PRIVATE_VALUES", "DIGESTS", "LABELS", "SHIFT_DENY", "SHIFT_PRIVATE",
                 "SHIFT_WORDS"):
        original = getattr(fixture, name)
        try:
            setattr(fixture, name, original + ("zzz-extra",))
            assert fixture.fingerprint() != base, name
        finally:
            setattr(fixture, name, original)
    assert fixture.fingerprint() == base


def test_the_profile_holds_no_name_or_path_of_this_machine():
    text = fixture_text()
    for name in machine_names():
        assert name not in text, "the profile holds a name of this machine"
    # fragments of a home folder path, written in two parts so that this file holds none whole
    for fragment in ("app" + "data", "one" + "drive", "c:" + "\\\\users", "/ho" + "me/", "/us" + "ers/"):
        assert fragment not in text, fragment


def test_the_fixture_module_reads_nothing_from_the_machine():
    tree = ast.parse(SOURCE)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for forbidden in ("getpass", "environ", "getenv", "home", "expanduser", "open", "subprocess", "default_allow",
                      "build_allow", "_local_denials", "read_text", "Path"):
        assert forbidden not in names, forbidden
    assert re.findall(r"^(?:from|import) (\S+)", SOURCE, re.M) == ["__future__", "hashlib", "json"]
    docstrings = {id(n.body[0].value) for n in ast.walk(tree) if isinstance(n, (ast.Module, ast.FunctionDef)) and n.body
                  and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
    constants = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docstrings]
    for value in constants:
        assert ".env" not in value and "sidecar" not in value and "privacyfile" not in value

def test_the_tracked_paths_are_files_of_this_repository():
    for path in fixture.TRACKED:
        assert (rcsupport.REPO / path).is_file(), path


def test_the_logins_and_private_values_are_made_up_and_denied_by_both_engines():
    privacy, allow = fixture.site_privacy(), fixture.shift_allow()
    assert privacy.logins == frozenset(fixture.LOGINS)
    assert all(privacy.is_login(login) for login in fixture.LOGINS)
    assert all(allow.denied(login) for login in fixture.LOGINS)
    assert set(privacy.private_values) == set(fixture.PRIVATE_VALUES)
    assert fixture.shift_report_allow().private == tuple(sorted({*(p.lower() for p in fixture.SHIFT_PRIVATE), fixture.SHIFT_OUT_DIR}))


def test_the_shift_allow_does_not_deny_the_machine_user_as_the_default_allow_does():
    from graveyard_shift.allow import default_allow

    machine = default_allow()
    allow = fixture.shift_allow()
    assert machine.deny and not (machine.deny & allow.deny)
    assert not (set(machine.private) & set(allow.private))
    for name in machine_names():
        assert name not in allow.deny and not any(name in entry for entry in allow.private)


def test_verification_passes_for_the_shipped_profile_and_each_profile_alone():
    assert fixture.verify() == []
    for profile in redactioncheck.PROFILES:
        assert fixture.verify(profile) == []


def test_verification_fails_when_a_word_list_is_missing(monkeypatch):
    from graveyard_shift import words
    from redrabbit.report import generator

    monkeypatch.setattr(words, "WORDS", frozenset())
    assert "shift word list" in fixture.verify("shift-text")
    assert fixture.verify("site-report") == []  # the site profile reads no Shift list
    monkeypatch.undo()
    monkeypatch.setattr(generator, "atoms", lambda: frozenset())
    assert "site vocabulary" in fixture.verify("site-report")
    assert fixture.verify("shift-claim") == []
    monkeypatch.undo()
    monkeypatch.setattr(generator, "atoms", lambda: (_ for _ in ()).throw(RuntimeError("unreadable")))
    assert fixture.verify("site-report") == ["word lists"]


def test_input_is_not_admitted_when_the_profile_does_not_verify(monkeypatch):
    from graveyard_shift import words

    monkeypatch.setattr(words, "WORDS", frozenset())
    with pytest.raises(RuntimeError):
        redactioncheck.run_check("shift-claim", "hello")


def test_a_changed_value_fails_verification(monkeypatch):
    monkeypatch.setattr(fixture, "LOGINS", fixture.LOGINS + ("someone",))
    assert "fingerprint" in fixture.verify()
    with pytest.raises(RuntimeError):
        redactioncheck.run_check("site-report", "hello")


def test_every_answer_names_the_profile_version():
    for profile in redactioncheck.PROFILES:
        assert redactioncheck.run_check(profile, "hello")["profile_version"] == fixture.VERSION
