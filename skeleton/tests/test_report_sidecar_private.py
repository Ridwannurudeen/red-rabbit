"""A spec that holds a private word never widens the allowlist (Requirement 15.16), and the exhibit
parser pin shows on the how Page while any other unlisted hex stays redacted.

The repositories live under pytest's ``tmp_path``. The environment is patched in each test, so the
real user name of the machine that runs the tests is never read.
"""

from __future__ import annotations

import dataclasses
import html
import json
import subprocess
from pathlib import Path

import pytest

from _report_support import code_rabbit_dict, make_drill_dict
from redrabbit import tracked
from redrabbit.report import build, cli, index, scan
from redrabbit.report import privacyfile
from redrabbit.report.allow import Privacy
from redrabbit.report.redact import redact

ROOT = Path(__file__).resolve().parents[2]
PIN_FILE = ROOT / "apps" / "line" / "exhibit-self" / "pin.json"

HOME_ROOT = "Us" + "ers"  # written in two pieces so that a search of the repository for the folder name stays clean
PLANTED_USER = "Zqplanteduser"
PLANTED_HOST = "hostzqplanted.zqinternal"
PUBLIC_WORD = "zqpublicword"
OTHER_HEX = "abcdefabcdefabcdefabcdefabcdefabcdefabcd"

SPEC = (
    "# Requirements\n\n"
    f"1. THE tool SHALL show {PUBLIC_WORD} to the reader.\n"
    f"2. Run `python -m tool --repo C:/{HOME_ROOT}/{PLANTED_USER}/Work/sample --out x` first.\n"
    f"3. Contact {PLANTED_USER}.{'internal'} or {PLANTED_HOST} for help.\n"
    f"4. A path D:\\{HOME_ROOT}\\{PLANTED_USER}\\Desk\\file holds notes.\n"
)
CRITERION = f"THE tool SHALL show {PUBLIC_WORD}, {PLANTED_USER} and {PLANTED_HOST} to the reader."


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=Red Rabbit test", "-c", "user.email=test@example.invalid",
         "-c", "commit.gpgsign=false", "-C", str(repo), *args],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60, check=True,
    )
    return done.stdout


def _make_repo(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    root = tmp_path / "target"
    files = {".kiro/specs/feature/requirements.md": SPEC, "src/tool.py": "def run_tool(value):\n    return value\n"}
    files.update(extra or {})
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _record(tmp_path: Path) -> Path:
    rabbit = code_rabbit_dict()
    data = make_drill_dict(
        rabbits=[rabbit],
        base_commit=_git(tmp_path / "target", "rev-parse", "HEAD").strip(),
        spec_file=".kiro/specs/feature",
        criteria=(("AC-1", CRITERION),),
    )
    path = tmp_path / "drill-record.json"
    path.write_text(json.dumps(data, sort_keys=True, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


def _set_user(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str) -> None:
    home = tmp_path / "home" / name
    home.mkdir(parents=True, exist_ok=True)
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.setenv(key, name)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))


def test_a_contaminated_spec_admits_neither_the_user_name_nor_the_host(tmp_path, monkeypatch):
    _set_user(monkeypatch, tmp_path, "unrelatedaccount")
    folder_name = "check_" + "one" + "drive" + "_free"  # a code name that holds a cloud-sync folder name
    root = _make_repo(tmp_path, {"src/probe.py": f"def {folder_name}():\n    pass\n"})
    record = _record(tmp_path)
    sidecar = tracked.write_public_sidecar(record, root, "HEAD")
    identifiers = set(json.loads(sidecar.read_text(encoding="utf-8"))["identifiers"])
    assert {"SHALL", PUBLIC_WORD, "run_tool"} <= identifiers
    leaked = {i for i in identifiers if i.lower() in {PLANTED_USER.lower(), "zqhostplanted", "zqinternal", "hostzqplanted", "users"}}
    assert not leaked, leaked
    assert folder_name not in identifiers
    assert not any("zqinternal" in i.lower() or "hostzqplanted" in i.lower() for i in identifiers)
    # The same words as a spec_words call on the repository.
    commit = _git(root, "rev-parse", "HEAD").strip()
    words = tracked.spec_words(root, commit, tracked.list_tracked(root, commit))
    assert PUBLIC_WORD in words and PLANTED_USER not in words and HOME_ROOT not in words


def test_the_built_site_does_not_show_what_the_contaminated_spec_holds(tmp_path, monkeypatch):
    _set_user(monkeypatch, tmp_path, "unrelatedaccount")
    root = _make_repo(tmp_path)
    record = _record(tmp_path)
    tracked.write_public_sidecar(record, root, "HEAD")
    out = tmp_path / "site"
    assert cli.main(["--out", str(out), "--drill", str(record)]) == 0
    text = "\n".join(
        html.unescape(p.read_text(encoding="utf-8")) for p in out.iterdir() if p.suffix in (".html", ".json")
    ).lower()
    assert PUBLIC_WORD in text  # the control: a public word of the same spec does show
    assert PLANTED_USER.lower() not in text
    assert "zqinternal" not in text and "hostzqplanted" not in text


def test_public_refuses_when_a_candidate_equals_the_current_user_name(tmp_path, monkeypatch, capsys):
    _set_user(monkeypatch, tmp_path, PLANTED_USER)
    # The user name stands as a bare word of the prose, so it is a candidate identifier.
    root = _make_repo(tmp_path, {".kiro/specs/feature/design.md": f"{PLANTED_USER} writes the notes.\n"})
    record = _record(tmp_path)
    with pytest.raises(tracked.TrackedError, match="current user name"):
        tracked.write_public_sidecar(record, root, "HEAD")
    code = tracked.main(["--repo", str(root), "--record", str(record), "--public", "HEAD"])
    assert code == 2
    err = capsys.readouterr().err
    assert "current user name" in err and PLANTED_USER not in err
    assert not list(tmp_path.glob("*.privacy.json"))


def test_public_refuses_when_a_python_name_equals_the_home_folder_name(tmp_path, monkeypatch):
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.delenv(key, raising=False)
    home = tmp_path / "accounts" / "zqhomefolder"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    root = _make_repo(tmp_path, {"src/other.py": "zqhomefolder = 1\n"})
    with pytest.raises(tracked.TrackedError, match="current user name"):
        tracked.write_public_sidecar(_record(tmp_path), root, "HEAD")
    assert not list(tmp_path.glob("*.privacy.json"))


def test_the_exhibit_pin_constant_is_the_value_of_pin_json():
    assert json.loads(PIN_FILE.read_text(encoding="utf-8"))["pin"] == index.SELF_PIN


def _exhibit_plan(title: str):
    from redrabbit.report.plan import SitePlan, SpotInput

    base = ROOT / "apps" / "line" / "exhibit-self"
    before_path, after_path = base / "results-before" / "drill-record.json", base / "results-after" / "drill-record.json"
    if not (before_path.is_file() and after_path.is_file()):
        pytest.skip("the exhibit records are not in this tree")
    before = cli._load_drill(str(before_path), 1)[0]
    after = cli._load_drill(str(after_path), 2)[0]
    return SitePlan(title=title, base_url="/red-rabbit/", drills=(before, after), spot=SpotInput(1, ()), after_n=2)


def test_the_exhibit_pin_shows_on_how_html_and_other_hex_stays_redacted():
    plan = dataclasses.replace(_exhibit_plan(f"Report {OTHER_HEX}"), privacy=Privacy())
    files = build.build_site(plan)
    how = html.unescape(files.files["how.html"].decode("utf-8"))
    assert index.SELF_PIN in how  # the pin of pin.json, as a digest
    assert "<redacted>" in how or OTHER_HEX not in how
    for name, data in files.files.items():
        assert OTHER_HEX not in html.unescape(data.decode("utf-8", "replace")), name  # any other unlisted hex
    assert scan.violations(files.files, base_url="/red-rabbit/") == []


def test_the_pin_is_a_digest_only_for_the_two_exhibit_records():
    plan = dataclasses.replace(_exhibit_plan("Report"), privacy=Privacy())
    assert index.SELF_PIN in build.site_privacy(plan).digests
    one_record = dataclasses.replace(plan, drills=plan.drills[:1], spot=None, after_n=None)
    assert index.SELF_PIN in build.site_privacy(one_record).digests
    other = dataclasses.replace(_exhibit_plan("Report"), privacy=Privacy())
    other_drill = dataclasses.replace(
        other.drills[0], source=dataclasses.replace(other.drills[0].source, sha256="a" * 64, run_id="a" * 12)
    )
    unrelated = dataclasses.replace(other, drills=(other_drill,), spot=None, after_n=None)
    assert index.SELF_PIN not in build.site_privacy(unrelated).digests
    assert redact(index.SELF_PIN, build.site_privacy(unrelated)) == "<redacted>"
    assert redact(OTHER_HEX, build.site_privacy(plan)) == "<redacted>"

def test_a_word_that_ends_in_the_scheme_name_never_leaves_it_before_a_colon():
    # An identifier list can admit ``scriptjavascript``; the colon after it must still not survive
    # (Requirement 15.10: no ``javascript:`` in record text, whatever the atom before the colon).
    privacy = Privacy(identifiers=frozenset({"scriptjavascript", "alert"}))
    assert redact("scriptjavascript:alert(1)", privacy) == "<redacted>:alert(1)"
    assert "javascript:" not in redact("see xJavaScript: now", privacy).lower()


PUNCTUATED_USERS = ["Zqalpha-Zqbeta", "Zqalpha Zqbeta", "Zqalpha.Zqbeta", "Zqalpha_Zqbeta"]


@pytest.mark.parametrize("name", PUNCTUATED_USERS)
def test_current_user_names_hold_the_whole_name_and_every_atom(tmp_path, monkeypatch, name):
    _set_user(monkeypatch, tmp_path, name)
    names = privacyfile.current_user_names()
    assert {"zqalpha", "zqbeta", "zqalpha_zqbeta", name.lower()} <= names
    assert tracked.current_user_names() == names


@pytest.mark.parametrize("name", PUNCTUATED_USERS)
@pytest.mark.parametrize("candidate", ["Zqalpha", "zqBETA", "Zqalpha_Zqbeta"])
def test_public_refuses_a_candidate_that_is_an_atom_or_the_whole_of_a_punctuated_name(
    tmp_path, monkeypatch, capsys, name, candidate
):
    _set_user(monkeypatch, tmp_path, name)
    root = _make_repo(tmp_path, {"src/other.py": f"{candidate} = 1\n"})
    record = _record(tmp_path)
    with pytest.raises(tracked.TrackedError, match="current user name"):
        tracked.write_public_sidecar(record, root, "HEAD")
    assert tracked.main(["--repo", str(root), "--record", str(record), "--public", "HEAD"]) == 2
    err = capsys.readouterr().err
    assert "current user name" in err and "zqalpha" not in err.lower() and "zqbeta" not in err.lower()
    assert not list(tmp_path.glob("*.privacy.json"))


@pytest.mark.parametrize("name", PUNCTUATED_USERS)
def test_public_refuses_the_atoms_of_a_punctuated_name_written_in_a_spec(tmp_path, monkeypatch, name):
    _set_user(monkeypatch, tmp_path, name)
    root = _make_repo(tmp_path, {".kiro/specs/feature/design.md": "Zqalpha writes the notes.\n"})
    with pytest.raises(tracked.TrackedError, match="current user name"):
        tracked.write_public_sidecar(_record(tmp_path), root, "HEAD")
    assert not list(tmp_path.glob("*.privacy.json"))


@pytest.mark.parametrize("name", PUNCTUATED_USERS)
def test_public_refuses_a_punctuated_home_folder_name(tmp_path, monkeypatch, name):
    for key in ("USERNAME", "USER", "LOGNAME"):
        monkeypatch.delenv(key, raising=False)
    home = tmp_path / "accounts" / name
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    root = _make_repo(tmp_path, {"src/other.py": "zqbeta = 1\n"})
    with pytest.raises(tracked.TrackedError, match="current user name"):
        tracked.write_public_sidecar(_record(tmp_path), root, "HEAD")
    assert not list(tmp_path.glob("*.privacy.json"))


def test_a_short_atom_of_the_user_name_is_refused_too(tmp_path, monkeypatch):
    _set_user(monkeypatch, tmp_path, "Q.Zqgamma")
    assert "q" in privacyfile.current_user_names()
    root = _make_repo(tmp_path, {"src/other.py": "q = 1\n"})
    with pytest.raises(tracked.TrackedError, match="current user name"):
        tracked.write_public_sidecar(_record(tmp_path), root, "HEAD")


def test_an_unrelated_candidate_is_still_admitted_for_a_punctuated_name(tmp_path, monkeypatch):
    _set_user(monkeypatch, tmp_path, "Zqalpha-Zqbeta")
    root = _make_repo(tmp_path)
    identifiers = set(json.loads(tracked.write_public_sidecar(_record(tmp_path), root, "HEAD").read_text(encoding="utf-8"))["identifiers"])
    assert {"run_tool", PUBLIC_WORD} <= identifiers
    assert not {i for i in identifiers if i.lower() in privacyfile.current_user_names()}


def test_the_output_scan_reports_the_whole_name_and_each_atom(tmp_path, monkeypatch):
    _set_user(monkeypatch, tmp_path, "Zqalpha-Zqbeta")
    privacy = Privacy(logins=privacyfile.current_user_names(), identifiers=frozenset({"Zqalpha", "Zqbeta"}))
    for text in ("Zqalpha-Zqbeta", "zqalpha", "ZQBETA"):
        files = {"note.txt": text.encode("utf-8")}
        assert scan.violations(files, privacy=privacy), text
    assert not scan.violations({"note.txt": b"show the page"}, privacy=privacy)

def test_a_name_inside_a_rejected_absolute_diff_path_never_becomes_an_identifier(tmp_path):
    # The reviewer's repro: an absolute diff path under a synthetic home folder is rejected by the
    # loader, and the name inside it must not reach the identifiers, the build or the scan.
    from _report_g3 import harden_dict
    from _report_site import golden_drill_dict
    from _report_support import drill_record_bytes, harden_record_bytes

    name = "ZqxHostileLogin"
    drill_file = tmp_path / "records" / "drill-record.json"
    drill_file.parent.mkdir()
    drill_file.write_bytes(drill_record_bytes(golden_drill_dict()))
    drill = cli._load_drill(str(drill_file), 1)[0]
    import hashlib

    d = harden_dict(hashlib.sha256(drill_file.read_bytes()).hexdigest())
    for promise in d["promises"]:
        if promise["diff_path"] is not None:
            promise["diff_path"] = f"C:/{HOME_ROOT}/{name}/private.diff"
    d["promises"][1]["reason"] = name
    harden_file = tmp_path / "hardener" / "harden-record.json"
    harden_file.parent.mkdir()
    harden_file.write_bytes(harden_record_bytes(d))

    harden = cli._load_harden(str(harden_file), 1, (drill,))
    assert all(text is None for text in harden.diff_text_by_promise.values())
    added = privacyfile.privacy_of_harden(harden)
    assert name.lower() not in {x.lower() for x in added.identifiers}
    assert not any(name.lower() in p.lower() for p in added.tracked)

    # A diff body whose header path is rejected adds no name from that path either.
    body = f"diff --git a/C:/{HOME_ROOT}/{name}/x.py b/C:/{HOME_ROOT}/{name}/x.py\n--- a/C:/{HOME_ROOT}/{name}/x.py\n+++ b/ok.py\n+value = 1\n"
    with_body = dataclasses.replace(harden, diff_text_by_promise={"AC-1": body})
    names = privacyfile.privacy_of_harden(with_body)
    assert name.lower() not in {x.lower() for x in names.identifiers}
    assert names.identifiers == frozenset() and names.tracked == frozenset()  # diff text adds no name and no path

    plan = dataclasses.replace(
        __import__("redrabbit.report.plan", fromlist=["SitePlan"]).SitePlan(
            title="Report", drills=(drill,), hardens=(harden,)),
        privacy=Privacy().merged(added),
    )
    files = build.build_site(plan)
    for file_name, data in files.files.items():
        assert name.lower() not in html.unescape(data.decode("utf-8", "replace")).lower(), file_name
    assert scan.violations(files.files, base_url=None, privacy=build.site_privacy(plan)) == []
    # No sidecar of a repository that holds no such name holds it either.
    root = _make_repo(tmp_path)
    record = _record(tmp_path)
    tracked.write_public_sidecar(record, root, "HEAD")
    for sidecar in tmp_path.glob("*.privacy.json"):
        assert name.lower() not in sidecar.read_text(encoding="utf-8").lower()