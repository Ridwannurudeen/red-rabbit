"""Diff and patch text never mints an identifier or a tracked path (Requirement 15.13): not from a
hardener diff, a hardener diff_path, a patch of a record, the rabbit lines of a spot round or a sidecar.
Only committed files at base_commit (and the decoy lines read from a committed blob) add names. The
privacy inputs and the output scan finish on hostile input.

Every name here is a synthetic one. The environment is patched where a test reads the user name, so
the real user name of the machine that runs the tests is never read.
"""

from __future__ import annotations

import dataclasses
import hashlib
import html
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from _report_g3 import harden_dict
from _report_site import golden_drill_dict
from _report_support import code_rabbit_dict, drill_record_bytes, harden_record_bytes, make_drill_dict
from redrabbit import tracked
from redrabbit.report import build, cli, privacyfile, scan
from redrabbit.report.allow import MAX_VALUE_CHARS, Privacy, fold
from redrabbit.report.plan import SitePlan

NAME = "ZqxHostileLogin"
ROOT = "Us" + "ers"  # written in two pieces so that a search of the repository for the folder name stays clean
HOME = "ho" + "me"
GOOD = "ok.py"

# Every diff header form that can name a path, each with the name inside a path that is not admitted.
HEADER_FORMS = {
    "git-absolute-a": f"diff --git a/C:/{ROOT}/{NAME}/x.py b/{GOOD}",
    "git-absolute-bare": f"diff --git C:/{ROOT}/{NAME}/x.py {GOOD}",
    "git-absolute-posix": f"diff --git /{HOME}/{NAME}/x.py {GOOD}",
    "git-space-in-path": f"diff --git a/my C:/{ROOT}/{NAME}/x.py b/{GOOD}",
    "git-tilde": f"diff --git a/~{NAME}/x.py b/{GOOD}",
    "git-at": f"diff --git a/{NAME}@host/x.py b/{GOOD}",
    "git-non-ascii": f"diff --git a/{NAME}\u00e9/x.py b/{GOOD}",
    "git-dotdot": f"diff --git a/../{NAME}/x.py b/{GOOD}",
    "git-quoted": f'diff --git "a/{NAME}/x y.py" b/{GOOD}',
    "git-three-tokens": f"diff --git a/{NAME}/x.py b/{GOOD} extra",
    "cc": f"diff --cc C:/{ROOT}/{NAME}/x.py",
    "combined": f"diff --combined /{HOME}/{NAME}/x.py",
    "minus-bare-absolute": f"--- C:/{ROOT}/{NAME}/proj/app.py",
    "minus-posix-absolute": f"--- /{HOME}/{NAME}/proj/app.py",
    "minus-a-absolute": f"--- a/C:/{ROOT}/{NAME}/x.py",
    "minus-tilde": f"--- a/~{NAME}/x.py",
    "minus-timestamp": f"--- /{HOME}/{NAME}/x.py\t2020-01-01 00:00:00",
    "minus-wrong-prefix": f"--- w/{NAME}/x.py",
    "plus-bare-absolute": f"+++ C:/{ROOT}/{NAME}/proj/app.py",
    "plus-posix-absolute": f"+++ /{HOME}/{NAME}/proj/app.py",
    "plus-b-absolute": f"+++ b/C:/{ROOT}/{NAME}/x.py",
    "plus-at": f"+++ b/{NAME}@host/x.py",
    "rename-from": f"rename from /{HOME}/{NAME}/x.py",
    "rename-to": f"rename to C:/{ROOT}/{NAME}/x.py",
    "rename-tilde": f"rename to ~{NAME}/x.py",
    "copy-from": f"copy from /{HOME}/{NAME}/x.py",
    "copy-to": f"copy to {NAME}/x y.py",
    "binary": f"Binary files a/C:/{ROOT}/{NAME}/x.bin and b/{GOOD} differ",
    "binary-bare": f"Binary files /{HOME}/{NAME}/x.bin and b/{GOOD} differ",
    "index": f"Index: C:/{ROOT}/{NAME}/x.py",
    "leading-space": f" --- C:/{ROOT}/{NAME}/x.py",
    "carriage-return": f"--- C:/{ROOT}/{NAME}/x.py\r",
    "after-form-feed": f"\x0c--- C:/{ROOT}/{NAME}/x.py",
    "after-vertical-tab": f"\x0b+++ /{HOME}/{NAME}/x.py",
    "after-next-line": f"\x85diff --git C:/{ROOT}/{NAME}/x.py {GOOD}",
    "after-line-separator": f"\u2028rename from /{HOME}/{NAME}/x.py",
    "after-form-feed-in-line": f"+x = 1\x0c--- C:/{ROOT}/{NAME}/x.py",
}

BODY = "@@ -1,1 +1,2 @@\n value = 1\n+other = 2\n"


def _diff_with(header: str) -> str:
    return f"{header}\n--- a/{GOOD}\n+++ b/{GOOD}\n{BODY}"


def _harden(tmp_path: Path, mutate=None):
    drill_file = tmp_path / "records" / "drill-record.json"
    drill_file.parent.mkdir(exist_ok=True)
    drill_file.write_bytes(drill_record_bytes(golden_drill_dict()))
    drill = cli._load_drill(str(drill_file), 1)[0]
    d = harden_dict(hashlib.sha256(drill_file.read_bytes()).hexdigest())
    if mutate is not None:
        mutate(d)
    harden_file = tmp_path / "hardener" / "harden-record.json"
    harden_file.parent.mkdir(exist_ok=True)
    harden_file.write_bytes(harden_record_bytes(d))
    return drill, cli._load_harden(str(harden_file), 1, (drill,))


def _lower(values) -> set[str]:
    return {value.lower() for value in values}


def _no_name(privacy: Privacy) -> None:
    assert NAME.lower() not in _lower(privacy.identifiers)
    assert not any(NAME.lower() in path.lower() for path in privacy.tracked)





# Each form is a line of a patch whose tail or body holds the name inside an absolute path.
PATH_LINE_FORMS = {
    "minus-tab-posix": f"--- a/{GOOD}\t/{HOME}/{NAME}/x.py",
    "plus-tab-drive-comment": f"+++ b/{GOOD}\tC:/{ROOT}/{NAME}/proj\t# by {NAME}",
    "minus-tab-garbage": f"--- a/{GOOD}\tnot a time stamp {NAME}",
    "plus-tab-stamp-then-name": f"+++ b/{GOOD}\t2020-01-01 00:00:00 +0000 {NAME}",
    "context-drive": f" C:/{ROOT}/{NAME}/x.py",
    "added-posix": f"+/{HOME}/{NAME}/x.py",
    "hunk-trailer": f"@@ -1 +1 @@ /{HOME}/{NAME}",
    "rename-old": f"rename old /{HOME}/{NAME}/x.py",
    "stars": f"*** C:/{ROOT}/{NAME}/x.py",
    "nbsp-header": f"\u00a0--- a/{GOOD}\t/{HOME}/{NAME}/x.py",
    "ideographic-space-header": f"\u3000+++ b/{GOOD}\tC:/{ROOT}/{NAME}/x.py",
    "zero-width-header": f"\u200b--- a/{GOOD}\t/{HOME}/{NAME}/x.py",
}


def _diff_with_line(line: str, echo: bool = False) -> str:
    """``echo`` adds the name once more in a comment, which reads no NAME: the site shows it only
    when an earlier line made it an identifier."""
    tail = f"+# {NAME}\n" if echo else ""
    return f"diff --git a/{GOOD} b/{GOOD}\n{line}\n--- a/{GOOD}\n+++ b/{GOOD}\n{BODY}{tail}"


def _harden_with_diff(tmp_path: Path, diff: str):
    """A harden record whose diff file matches its sha, so that the diff is really rendered."""
    drill_file = tmp_path / "records" / "drill-record.json"
    drill_file.parent.mkdir(exist_ok=True)
    drill_file.write_bytes(drill_record_bytes(golden_drill_dict()))
    drill = cli._load_drill(str(drill_file), 1)[0]
    d = harden_dict(hashlib.sha256(drill_file.read_bytes()).hexdigest(), closed_diff=diff.encode("utf-8"))
    folder = tmp_path / "hardener"
    (folder / d["promises"][0]["diff_path"].split("/")[0]).mkdir(parents=True)
    (folder / d["promises"][0]["diff_path"]).write_bytes(diff.encode("utf-8"))
    (folder / "harden-record.json").write_bytes(harden_record_bytes(d))
    harden = cli._load_harden(str(folder / "harden-record.json"), 1, (drill,))
    assert harden.diff_text_by_promise["AC-1"] == diff  # the sha matched, so the diff is shown
    return drill, harden


# Probe forms that earlier rounds showed a denylist could miss. Each is one line of a patch.
EXTRA_FORMS = {
    "bare-relative-plus": f"+++ b/{NAME}/{GOOD}",
    "bare-relative-minus": f"--- a/{NAME}/{GOOD}",
    "bare-relative-name-only": f"+++ b/{NAME}.py",
    "added-name-assignment": f"+{NAME} = 1",
    "added-name-use": f"+x = {NAME}",
    "dotdot-relative": f"+++ b/../{NAME}/a.py",
    "users-relative": f"+++ b/{ROOT}/{NAME}/{GOOD}",
    "tilde-name": f"+x = ~{NAME}/a.py",
    "tilde-header": f"+++ ~{NAME}/{GOOD}",
    "wrapped-absolute": f"+/{HOME}/\n+{NAME}",
    "embedded-cr": f"+++ b/{GOOD}\r+{NAME} = 1",
    "division-slash": f"+++ b/{GOOD}\t\u2215{HOME}\u2215{NAME}\u2215x.py",
    "fullwidth-slash": f"+x = \uff0f{HOME}\uff0f{NAME}\uff0fx.py",
    "fullwidth-backslash": f"+x = C:\uff3c{ROOT}\uff3c{NAME}",
    "fraction-slash": f"+x = \u2044{HOME}\u2044{NAME}",
    "no-break-space-before-slash": f"+x =\u00a0/{HOME}/{NAME}/x.py",
    "ideographic-space-before-slash": f"+x =\u3000/{HOME}/{NAME}/x.py",
    "zero-width-space-before-slash": f"+x =\u200b/{HOME}/{NAME}/x.py",
    "division-in-code": f"+ratio = {NAME} /denominator",
}

ALL_FORMS = {**HEADER_FORMS, **PATH_LINE_FORMS, **EXTRA_FORMS}


def _diff_with_form(form: str, echo: bool = False) -> str:
    """A diff that holds the probe line, then a body whose names are ``value`` and ``other``."""
    return _diff_with_line(ALL_FORMS[form], echo)


def _mints_nothing(privacy: Privacy) -> None:
    assert privacy.tracked == frozenset()
    assert privacy.identifiers == frozenset()


@pytest.mark.parametrize("form", sorted(ALL_FORMS))
def test_a_hardener_diff_adds_no_path_and_no_name(tmp_path, form):
    _, harden = _harden(tmp_path)
    added = privacyfile.privacy_of_harden(dataclasses.replace(harden, diff_text_by_promise={"AC-1": _diff_with_form(form)}))
    _mints_nothing(added)


def test_a_hardener_diff_with_admitted_headers_adds_no_path_and_no_name(tmp_path):
    _, harden = _harden(tmp_path)
    diff = (
        "diff --git a/src/old.py b/src/new.py\nrename from src/old.py\nrename to src/new.py\n"
        "--- a/src/old.py\t2020-01-01\n+++ b/src/new.py\n" + BODY
        + "diff --git a/img/x.bin b/img/x.bin\nBinary files a/img/x.bin and b/img/x.bin differ\n"
        + "diff --git a/dev.py b/dev.py\n--- /dev/null\n+++ b/dev.py\n"
    )
    added = privacyfile.privacy_of_harden(dataclasses.replace(harden, diff_text_by_promise={"AC-1": diff}))
    _mints_nothing(added)
    assert added.digests, "the base_commit digests are still tracked"


@pytest.mark.parametrize("form", sorted(ALL_FORMS))
def test_a_probe_never_reaches_the_site_through_a_hardener_diff(tmp_path, form):
    drill, harden = _harden_with_diff(tmp_path, _diff_with_form(form, echo=True))
    plan = SitePlan(title="Report", drills=(drill,), hardens=(harden,),
                    privacy=Privacy().merged(privacyfile.privacy_of_harden(harden)))
    files = build.build_site(plan)
    assert "harden-1.html" in files.files
    for file_name, data in files.files.items():
        assert NAME.lower() not in html.unescape(data.decode("utf-8", "replace")).lower(), file_name
    assert scan.violations(files.files, base_url=None, privacy=build.site_privacy(plan)) == []


@pytest.mark.parametrize("path", [
    f"~{NAME}/private.diff",
    f"user@{NAME}.internal/private.diff",
    f"foo {NAME}/private.diff",
    f"{ROOT}/{NAME}/private.diff",  # plain and relative, but the loader found no such file beside the record
    f"C:/{ROOT}/{NAME}/private.diff",
    f"/{HOME}/{NAME}/private.diff",
    f"{NAME}\u00e9/private.diff",
])
def test_a_diff_path_that_the_loader_did_not_accept_adds_no_name(tmp_path, path):
    def mutate(d):
        for promise in d["promises"]:
            if promise["diff_path"] is not None:
                promise["diff_path"] = path

    drill, harden = _harden(tmp_path, mutate)
    assert all(text is None for text in harden.diff_text_by_promise.values())
    added = privacyfile.privacy_of_harden(harden)
    _mints_nothing(added)
    plan = SitePlan(title="Report", drills=(drill,), hardens=(harden,), privacy=Privacy().merged(added))
    files = build.build_site(plan)
    for file_name, data in files.files.items():
        assert NAME.lower() not in html.unescape(data.decode("utf-8", "replace")).lower(), file_name


def test_a_diff_path_the_loader_accepted_adds_no_path_and_no_name(tmp_path):
    def mutate(d):
        d["promises"][0]["diff_path"] = "proposal.diff"

    _, harden = _harden(tmp_path, mutate)
    text = f"diff --git a/src/a.py b/src/a.py\n--- a/src/a.py\n+++ b/src/a.py\n+{NAME} = 1\n" + BODY
    holes = [h for h in harden.view.holes if h.diff_path == "proposal.diff"]
    assert holes
    accepted = dataclasses.replace(harden, diff_text_by_promise={holes[0].promise_id: text})
    _mints_nothing(privacyfile.privacy_of_harden(accepted))


@pytest.mark.parametrize("path", [f"~{NAME}/new.py", f"{NAME}@host/new.py", f"my {NAME}/new.py", f"C:/{ROOT}/{NAME}/new.py"])
def test_a_spot_path_that_is_not_admitted_adds_no_name(path):
    spot = SimpleNamespace(rounds=[SimpleNamespace(path=path, rabbit_lines=("value = 1",), decoy_lines=("other = 2",))])
    added = privacyfile.privacy_of_spot(spot)
    _no_name(added)
    assert "other" in added.identifiers  # a decoy line is read from a committed blob


@pytest.mark.parametrize("form", sorted(ALL_FORMS))
def test_a_spot_rabbit_line_adds_no_name(form):
    lines = tuple(_diff_with_form(form).splitlines()) + (f"+{NAME} = 1", f"+++ b/{NAME}/{GOOD}")
    spot = SimpleNamespace(rounds=[SimpleNamespace(path=GOOD, rabbit_lines=lines, decoy_lines=("decoyname = 2",))])
    added = privacyfile.privacy_of_spot(spot)
    _no_name(added)
    assert "value" not in added.identifiers and "other" not in added.identifiers  # only in the rabbit lines
    assert "decoyname" in added.identifiers and GOOD in added.tracked


# --- the sidecars hold only names of committed files ---------------------------------------------


def _git(repo: Path, *args: str) -> str:
    from test_report_sidecar_private import _git as run

    return run(repo, *args)


def _repo_and_record(tmp_path: Path, patch: str, spec_file: str = ".kiro/specs/feature", extra=None) -> tuple[Path, Path]:
    from test_report_sidecar_private import _make_repo

    root = _make_repo(tmp_path, extra)
    data = make_drill_dict(
        rabbits=[code_rabbit_dict(patch=patch)],
        base_commit=_git(root, "rev-parse", "HEAD").strip(),
        spec_file=spec_file,
        criteria=(("AC-1", "THE tool SHALL show the page."),),
    )
    record = tmp_path / "drill-record.json"
    record.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")
    return root, record


def _quiet_user(monkeypatch, tmp_path):
    from test_report_sidecar_private import _set_user

    _set_user(monkeypatch, tmp_path, "unrelatedaccount")


@pytest.mark.parametrize("form", sorted(ALL_FORMS))
@pytest.mark.parametrize("public", [False, True])
def test_a_sidecar_holds_nothing_from_a_patch(tmp_path, monkeypatch, form, public):
    _quiet_user(monkeypatch, tmp_path)
    root, record = _repo_and_record(tmp_path, _diff_with_form(form))
    target = tracked.write_public_sidecar(record, root, "HEAD") if public else tracked.write_sidecar(record, root)
    text = target.read_text(encoding="utf-8")
    assert NAME.lower() not in text.lower()
    identifiers = json.loads(text)["identifiers"]
    assert "other" not in identifiers  # a name that only the patch holds
    assert "value" in identifiers  # a name of the committed source


def test_the_site_built_from_a_sidecar_never_shows_a_name_from_a_patch(tmp_path, monkeypatch):
    _quiet_user(monkeypatch, tmp_path)
    root, record = _repo_and_record(tmp_path, "".join(_diff_with_form(form) for form in sorted(ALL_FORMS)))
    tracked.write_public_sidecar(record, root, "HEAD")
    out = tmp_path / "site"
    assert cli.main(["--out", str(out), "--drill", str(record)]) == 0
    for page in out.iterdir():
        assert NAME.lower() not in html.unescape(page.read_text(encoding="utf-8")).lower(), page.name


def test_a_sidecar_lists_only_admitted_paths(tmp_path, monkeypatch):
    _quiet_user(monkeypatch, tmp_path)
    odd = {f"~{NAME}/a.py": "x = 1\n", f"{NAME}@host/b.py": "y = 1\n", "has space/c.py": "z = 1\n"}
    try:
        root, record = _repo_and_record(tmp_path, _diff_with_form("minus-tilde"), extra=odd)
    except Exception as exc:  # a file system that cannot hold such a name
        pytest.skip(str(exc))
    for target in (tracked.write_sidecar(record, root), tracked.write_public_sidecar(record, root, "HEAD")):
        data = json.loads(target.read_text(encoding="utf-8"))
        assert all(privacyfile.admitted_path(path) for path in data["tracked_paths"])
        assert NAME.lower() not in target.read_text(encoding="utf-8").lower()
        assert "src/tool.py" in data["tracked_paths"]


def test_a_public_sidecar_does_not_list_a_spec_file_that_is_not_admitted(tmp_path, monkeypatch):
    _quiet_user(monkeypatch, tmp_path)
    root, record = _repo_and_record(tmp_path, _diff_with(f"--- a/{GOOD}"), spec_file=f"C:/{ROOT}/{NAME}/spec")
    data = json.loads(tracked.write_public_sidecar(record, root, "HEAD").read_text(encoding="utf-8"))
    assert not any(NAME.lower() in path.lower() for path in data["tracked_paths"])


def test_a_public_sidecar_refuses_a_tracked_path_that_holds_the_current_user_name(tmp_path, monkeypatch):
    from test_report_sidecar_private import _set_user

    _set_user(monkeypatch, tmp_path, "Zqpathuser")
    root, record = _repo_and_record(tmp_path, _diff_with(f"--- a/{GOOD}"), extra={"docs/zqpathuser/notes.txt": "plain text\n"})
    with pytest.raises(tracked.TrackedError, match="current user name"):
        tracked.write_public_sidecar(record, root, "HEAD")
    assert not list(tmp_path.glob("*.privacy.json"))


def test_the_public_sidecar_of_a_clean_repository_is_still_written(tmp_path, monkeypatch):
    _quiet_user(monkeypatch, tmp_path)
    root, record = _repo_and_record(tmp_path, _diff_with(f"--- a/{GOOD}"))
    data = json.loads(tracked.write_public_sidecar(record, root, "HEAD").read_text(encoding="utf-8"))
    assert ".kiro/specs/feature" in data["tracked_paths"] and "run_tool" in data["identifiers"]


# --- hostile input finishes ----------------------------------------------------------------------

LIMIT_SECONDS = 5.0


def _reference_values(strings):
    """The values as the code before the linear rewrite built them (quadratic; for short inputs only)."""
    values: dict[str, None] = {}
    for text in strings:
        if privacyfile._absolute(text):
            values[fold(text)] = None
    for segments, position in privacyfile._login_segments(strings):
        head = segments[0].rsplit("=", 1)[-1]
        values[fold("/".join([head, *segments[1: position + 1]]))] = None
    return tuple(values)


@pytest.mark.parametrize("text", [
    f"C:/{ROOT}/alice/work/file.py",
    f"cmd --path=/{HOME}/bob/x /{ROOT}/carol/y",
    f"{ROOT}/dave//eve/{HOME}/frank",
    f"a\\{ROOT}\\Grace\\b",
    f"{ROOT}/public/x and {HOME}/shared/y",
    "no login here /a/b/c",
    f"//{ROOT}///heidi//",
    f"/{ROOT}/",
])
def test_known_private_values_keeps_its_values_for_ordinary_input(text):
    assert privacyfile.known_private_values([text]) == _reference_values([text])


def test_known_private_values_cuts_at_what_the_matcher_reads():
    long = f"/{ROOT}/" + "x" * 1000
    (value,) = privacyfile.known_private_values([long])
    assert len(value) == MAX_VALUE_CHARS and value == fold(long)[:MAX_VALUE_CHARS]
    values = privacyfile.known_private_values([f"/{ROOT}/" + "a/" * 400 + f"{ROOT}/b/c"])
    assert all(len(v) <= MAX_VALUE_CHARS for v in values)


@pytest.mark.parametrize("hostile", [
    lambda: f"{ROOT}/a/" * 200_000,
    lambda: f"{ROOT}/{HOME}/" * 200_000,
    lambda: "/" * 2_000_000 + f"{ROOT}/z",
    lambda: f"{ROOT}/" + "/" * 2_000_000 + "z",
    lambda: f"{ROOT}/" + "q" * 2_000_000,
    lambda: ("=" * 1000 + "/") + f"{ROOT}/n/" * 100_000,
])
def test_known_private_values_is_linear_on_a_hostile_input(hostile):
    text = hostile()
    started = time.monotonic()
    values = privacyfile.known_private_values([text])
    login_atoms = privacyfile.login_atoms([text])
    elapsed = time.monotonic() - started
    assert elapsed < LIMIT_SECONDS, elapsed
    assert all(len(v) <= MAX_VALUE_CHARS for v in values)
    assert len(values) <= 600
    assert isinstance(login_atoms, frozenset)


def test_known_private_values_scales_linearly():
    def cost(count: int) -> float:
        text = f"{ROOT}/a/" * count
        started = time.perf_counter()
        privacyfile.known_private_values([text])
        return time.perf_counter() - started

    cost(1000)
    small, large = min(cost(20_000) for _ in range(3)), min(cost(160_000) for _ in range(3))
    assert large < 40 * max(small, 0.001)  # eight times the input; a quadratic cost would be about sixty-four times


def _nested(depth: int, inner: str) -> bytes:
    return ("[" * depth + json.dumps(inner) + "]" * depth).encode("utf-8")


def _nested_objects(depth: int, inner: str) -> bytes:
    return ('{"k":' * depth + json.dumps(inner) + "}" * depth).encode("utf-8")


@pytest.mark.parametrize("make", [_nested, _nested_objects])
def test_the_scan_reports_a_private_string_under_deep_json_nesting(make):
    private = f"/{ROOT}/{NAME.lower()}/proj/file.txt"
    privacy = Privacy(private_values=(fold(private),))
    for depth in (50, 1000, 1200):
        started = time.monotonic()
        found = scan.violations({"deep.json": make(depth, private)}, privacy=privacy)
        assert time.monotonic() - started < LIMIT_SECONDS
        assert [v.construct for v in found if v.file == "deep.json"], depth
    clean = scan.violations({"deep.json": make(1200, "plain words")}, privacy=Privacy())
    assert [v for v in clean if v.file == "deep.json"] == []


@pytest.mark.parametrize("make", [_nested, _nested_objects])
def test_the_scan_finishes_and_reports_json_nested_past_what_the_parser_reads(make):
    started = time.monotonic()
    found = scan.violations({"deep.json": make(200_000, "plain words")}, privacy=Privacy())
    assert time.monotonic() - started < 20
    assert [v.construct for v in found if v.file == "deep.json"] == ["invalid json"]


def test_json_strings_keeps_the_document_order_and_every_duplicate():
    document = json.loads('{"a": ["x", {"b": "y", "b": "z"}], "c": "w"}', object_pairs_hook=scan._Pairs)
    assert list(scan._json_strings(document)) == ["a", "x", "b", "y", "b", "z", "c", "w"]
    assert list(scan._json_strings(json.loads('"only"'))) == ["only"]
    assert list(scan._json_strings(json.loads("[1, null, true, []]"))) == []
