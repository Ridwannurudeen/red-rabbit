"""The privacy rule on whole records (task 7.7): the real record of the repository, read in place,
and a Windows-style record with a fake user name. Report task 5.7 extends this file later.
"""

from __future__ import annotations

import html
import json
import time
from pathlib import Path

import pytest

from _report_site import drill_source, fixture_privacy, golden_drill_dict
from _report_support import answer_dict, answer_entry, make_drill_dict
from redrabbit.records import drill_record_from_dict
from redrabbit.report import build, privacyfile, scan
from redrabbit.report.allow import Privacy, fold
from redrabbit.report.plan import SitePlan

REAL_RECORD = Path(__file__).resolve().parents[2] / "apps" / "line" / "acceptance-sample-b" / "drill-record.json"
FAKE_USER = "Zqxperson"
WORKTREE = f"C:\\Users\\{FAKE_USER}\\AppData\\Local\\Temp\\rr-wt-1"


def _build(d: dict, privacy: Privacy):
    """The files of the Site of ``d`` and the Privacy_Record that the build used (``build.site_privacy``),
    which is the one the command gives the Output_Scan: the plan's record and the digests of the source."""
    plan = SitePlan(title="Red Rabbit report", drills=(drill_source(d),), privacy=privacy)
    return build.build_site(plan).files, build.site_privacy(plan)


def _record_privacy(d: dict, tracked=(), identifiers=()) -> Privacy:
    record = drill_record_from_dict(json.loads(json.dumps(d)))
    return privacyfile.privacy_of_record(record, tracked, identifiers)


def _assert_no_trace(built, privacy: Privacy, secrets: list[str]) -> None:
    files, scan_privacy = built
    for name, data in files.items():
        text = data.decode("utf-8")
        low = text.lower()
        folded = fold(text)
        for secret in secrets:
            assert secret.lower() not in low, name  # the value itself is never printed
        for value in privacy.private_values:
            assert value not in folded, name
    assert scan.violations(dict(files), privacy=scan_privacy) == []


# ---------------------------------------------------------------------------
# A Windows-style record with a fake user name
# ---------------------------------------------------------------------------


def _windows_record() -> dict:
    out = (
        "============================= test session starts =============================\r\n"
        f"rootdir: {WORKTREE}\r\n"
        "collected 3 items\r\n"
        f"{WORKTREE}\\tests\\test_retry.py::test_backoff FAILED\r\n"
        f"E   AssertionError: see {WORKTREE}\\src\\retry.py:12\r\n"
        f"cache at C:/Users/{FAKE_USER}/.cache and \\\\host\\share\\{FAKE_USER}\\x\r\n"
        f"mail {FAKE_USER.lower()}@example.invalid, 3 credits used of 7301\r\n"
        "tests/test_retry.py::test_backoff FAILED\r\n"
    )
    d = make_drill_dict(
        answers=[
            answer_entry("r1", "examples", 0, answer_dict("CAUGHT", "examples", 0, stdout_excerpt=out,
                                                          stderr_excerpt=f"warning in {WORKTREE}\\x.py",
                                                          reason=f"failed in {WORKTREE}")),
            answer_entry("r1", "full", 0, answer_dict("ESCAPED", "full", 0, reason="no failure")),
        ],
        worktree_paths=[WORKTREE],
        commands=[["python", "-m", "pytest", "--rootdir", WORKTREE]],
    )
    d["rabbits"][0]["claim"] = f"edits {WORKTREE}\\src\\retry.py"
    return d


def test_a_windows_record_with_a_fake_user_name_leaves_no_trace():
    d = _windows_record()
    privacy = _record_privacy(d, tracked=["src/retry.py", "tests/test_retry.py"], identifiers=["test_backoff"])
    assert privacy.logins == frozenset({FAKE_USER.lower()})
    built = _build(d, privacy)
    _assert_no_trace(built, privacy, [FAKE_USER, "7301", "example.invalid", "AppData"])
    page = built[0]["map-1.html"].decode("utf-8")
    # What the allowlist keeps: the tracked test node id, the identifier, the pytest words.
    assert "tests/test_retry.py::test_backoff FAILED" in page
    assert "test session starts" in page


def test_a_windows_record_without_a_sidecar_still_leaves_no_trace():
    d = _windows_record()
    privacy = _record_privacy(d)
    _assert_no_trace(_build(d, privacy), privacy, [FAKE_USER, "7301", "example.invalid"])


def test_the_login_name_never_passes_even_as_a_tracked_path_or_an_identifier():
    d = _windows_record()
    d["criteria"][0]["text"] = f"Reads {FAKE_USER}/notes.md and {FAKE_USER} and src/{FAKE_USER}.py"
    privacy = _record_privacy(d, tracked=[f"{FAKE_USER}/notes.md", f"src/{FAKE_USER}.py"], identifiers=[FAKE_USER])
    _assert_no_trace(_build(d, privacy), privacy, [FAKE_USER])


# ---------------------------------------------------------------------------
# The real record of the repository, read in place
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def real_record() -> dict:
    if not REAL_RECORD.is_file():
        pytest.skip("the acceptance record is not in this tree")
    with open(REAL_RECORD, encoding="utf-8") as handle:
        return json.load(handle)


def test_the_real_record_names_a_login_and_the_site_shows_none_of_it(real_record):
    # The committed record is scrubbed; add a private positive control to a copy of its real shape.
    d = json.loads(json.dumps(real_record))
    d["worktree_paths"].append(WORKTREE)
    d["commands"].append(["python", "-m", "pytest", "--rootdir", WORKTREE])
    d["answers"][0]["answer"]["reason"] += f" {FAKE_USER} in {WORKTREE}"
    record = drill_record_from_dict(d)
    strings = privacyfile.record_strings(record)
    privacy = privacyfile.privacy_of_record(record)
    assert privacy.logins, "the injected Windows worktree must name a Login_Name"
    assert FAKE_USER.lower() in privacy.logins
    assert privacy.private_values
    built = _build(d, privacy)
    # Login atoms and absolute paths are inferred from the augmented record; the committed fixture is unchanged.
    _assert_no_trace(built, privacy, sorted(privacyfile.login_names(strings)))


def test_the_real_record_with_its_tracked_names_keeps_its_evidence(real_record):
    record = drill_record_from_dict(real_record)
    patches = [getattr(rabbit, "patch", "") or "" for rabbit in record.rabbits]
    identifiers = set()
    for patch in patches:
        identifiers |= privacyfile.names_in(patch)
    # the simulated sidecar of the target repository: the tracked paths that its patches change
    tracked = sorted({line[len("+++ b/"):] for patch in patches for line in patch.splitlines() if line.startswith("+++ b/")})
    privacy = privacyfile.privacy_of_record(record, tracked, identifiers)
    built = _build(real_record, privacy)
    _assert_no_trace(built, privacy, sorted(privacyfile.login_names(privacyfile.record_strings(record))))
    page = built[0]["map-1.html"].decode("utf-8")
    # The diff headers of the patches name tracked files, so they are kept whole.
    assert tracked and "diff --git a/" + tracked[0] in page
    assert "passed" in page


@pytest.mark.parametrize(
    "probe, secret",
    [
        ("credits_used: 7301", "7301"),
        ("creditsUsed=7301", "7301"),
        ("remainingCredits 7301", "7301"),
        (".kiro/specs:7301 credits used", "7301"),
        ("credits: a/.kiro/specs:7301", "7301"),
        ('"mark"@example.com', "@example.com"),
        ("support'@mail.com", "@mail.com"),
        ("@example.com", "@example.com"),
        ("s1234567", "s1234567"),
        ("x7301", "x7301"),
        ("USERNAME=s1234567", "s1234567"),
        ("user k4410921 signed in", "k4410921"),
        ("GITHUB_TOKEN=" + "e72e16c7e42f292c6912e7710c838347ae178b4a", "e72e16c7e42f292c6912e7710c838347ae178b4a"),
        ("private key " + "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318", "4c0883a69102937d6231471b5dbb6204fe5129617082792ae468d01a3f362318"),
    ],
)
def test_crosscheck_private_text_is_absent_from_every_published_file(probe, secret):
    d = golden_drill_dict()
    privacy = fixture_privacy(d, locations=["records/drill-record.json"])
    privacy = privacy.with_tracked([".kiro/specs/report/requirements.md"])
    d["worktree_paths"] = ["/home/zqx/wt"]
    d["criteria"][0]["text"] = probe
    d["rabbits"][0]["claim"] = probe
    for entry in d["answers"]:
        entry["answer"]["reason"] = probe
    privacy = privacy.merged(_record_privacy(d))
    plan = SitePlan(title=probe, drills=(drill_source(d),), privacy=privacy)
    files = build.build_site(plan).files
    for name, data in files.items():
        assert secret not in html.unescape(data.decode("utf-8")), name
    assert scan.violations(files, privacy=build.site_privacy(plan)) == []


def test_crosscheck_scan_with_twelve_thousand_private_values_is_bounded():
    d = golden_drill_dict()
    d["commands"] = [[f"/srv/build{index:06d}/run.py"] for index in range(12_000)]
    for entry in d["answers"]:
        entry["answer"]["reason"] = "the test passed " * 30_000
    privacy = _record_privacy(d).merged(fixture_privacy(golden_drill_dict()))
    plan = SitePlan(title="Red Rabbit report", drills=(drill_source(d),), privacy=privacy)
    files = build.build_site(plan).files
    assert sum(map(len, files.values())) >= 4_800_000
    assert len(privacy.private_values) >= 12_000
    started = time.perf_counter()
    assert scan.violations(files, privacy=build.site_privacy(plan)) == []
    elapsed = time.perf_counter() - started
    assert elapsed < 25, elapsed
