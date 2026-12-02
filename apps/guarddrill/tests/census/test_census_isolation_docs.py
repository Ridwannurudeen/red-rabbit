"""The texts follow the code: the removed limits are gone, the staying ones remain, and each
README states the policy, the Receiver table, the seccomp list and the opt-out (Requirement 13,
4.7, 12.5).
"""

from __future__ import annotations

from pathlib import Path

import pytest

from guarddrill.linuxiso import landlock, receivers

REPO = Path(__file__).resolve().parents[4]
SKELETON_README = REPO / "skeleton" / "README.md"
GUARDDRILL_README = REPO / "apps" / "guarddrill" / "README.md"
CENSUS_README = REPO / "apps" / "guarddrill" / "guarddrill" / "census" / "README.md"
TESTS_README = REPO / "apps" / "guarddrill" / "tests" / "census" / "README.md"
LINUXISO_README = REPO / "apps" / "guarddrill" / "guarddrill" / "linuxiso" / "README.md"
PROCGUARD = REPO / "skeleton" / "redrabbit" / "procguard.py"
HEADCOUNT = REPO / "skeleton" / "redrabbit" / "headcount.py"
REQUIREMENTS = REPO / ".kiro" / "specs" / "linux-isolation" / "requirements.md"
DESIGN = REPO / ".kiro" / "specs" / "linux-isolation" / "design.md"

# The code-text files of the spec-delta list (entries 15 to 24): the files this spec edits.
# The other specs (entries 1 to 14) are edited by their owners and are not scanned here.
CODE_TEXT_FILES = [
    PROCGUARD, HEADCOUNT, SKELETON_README, GUARDDRILL_README, CENSUS_README,
    TESTS_README, LINUXISO_README,
    REPO / "apps" / "guarddrill" / "guarddrill" / "isolate.py",
    REPO / "apps" / "guarddrill" / "guarddrill" / "census" / "launcher.py",
    REPO / "apps" / "guarddrill" / "guarddrill" / "census" / "runtimegate.py",
    REPO / "apps" / "guarddrill" / "guarddrill" / "census" / "policy.py",
    REPO / "apps" / "guarddrill" / "guarddrill" / "canary.py",
    REPO / "apps" / "guarddrill" / "guarddrill" / "census" / "sandbox.py",
]

# Requirement 13.2 holds these phrases in one place; they must not appear after the edits.
REMOVED_PHRASES = (
    "do not block reads of files that the backend leaves visible",
    "proves writes, network and process escape only, not secret reads",
    "does not clear the environment",
    "The standard library cannot sandbox",
    "on Linux all) is not seen",
    "forks and changes its identity between two polls",
    "cannot be proven to descend",
)


def _norm(text: str) -> str:
    return " ".join(text.split())


def test_removed_phrases_are_listed_once():
    assert len(REMOVED_PHRASES) == len(set(REMOVED_PHRASES)) == 7


def test_no_removed_limit_text_remains():
    offenders = []
    for path in CODE_TEXT_FILES:
        text = path.read_text(encoding="utf-8")
        for n, line in enumerate(text.splitlines(), 1):
            for phrase in REMOVED_PHRASES:
                if phrase in line:
                    offenders.append(f"{path.name}:{n}: {phrase}")
    assert offenders == [], offenders


def test_spec_delta_lists_every_removed_limit():
    listed = REQUIREMENTS.read_text(encoding="utf-8")
    for phrase in REMOVED_PHRASES:
        assert phrase in listed, phrase
    # The design's spec-delta section names the limits L1 to L9 and the removed phrases.
    delta = DESIGN.read_text(encoding="utf-8")
    assert "## Spec delta" in delta
    assert "The phrases that the test treats as removed" in delta


def test_staying_limits_are_still_stated():
    skeleton = SKELETON_README.read_text(encoding="utf-8")
    # S2: push by URL and the write after the last file check stay.
    assert "a push by URL to an unconfigured remote" in skeleton
    assert "a write after the last file check is not detected" in skeleton
    # S3: WMI and the Task Scheduler stay on Windows.
    assert "WMI and the Task Scheduler" in skeleton


def test_procguard_text_has_no_linux_limit():
    text = PROCGUARD.read_text(encoding="utf-8")
    for phrase in REMOVED_PHRASES:
        assert phrase not in text, phrase
    # The namespace replaced the old Linux limits.
    assert "pid namespace unavailable" in text
    assert "adopted child on a namespace run" in text


def test_readme_policy_block_equals_the_printed_policy():
    policy = _norm(landlock.policy_text())
    assert policy in _norm(CENSUS_README.read_text(encoding="utf-8"))
    assert policy in _norm(LINUXISO_README.read_text(encoding="utf-8"))


def test_readme_receiver_table_equals_the_module_table():
    readme = _norm(LINUXISO_README.read_text(encoding="utf-8"))
    for name, handling in receivers.RECEIVER_HANDLING.items():
        assert name in readme, name
        assert _norm(handling) in readme, name


def test_readmes_name_each_layer_and_its_test():
    linuxiso = LINUXISO_README.read_text(encoding="utf-8")
    for layer in ("Landlock", "Bridge", "Receiver", "seccomp", "opt-out"):
        assert layer in linuxiso, layer
    # each layer names a test file
    for test_file in ("test_census_landlock.py", "test_census_bridge.py",
                      "test_census_receivers.py", "test_census_seccomp.py"):
        assert test_file in linuxiso, test_file
    census = CENSUS_README.read_text(encoding="utf-8")
    assert "test_census_isolation_docs.py::test_readme_policy_block_equals_the_printed_policy" in census


def test_opt_out_text_states_the_loss():
    for readme in (LINUXISO_README, CENSUS_README):
        text = readme.read_text(encoding="utf-8")
        assert "without Landlock" in text or "kernel without Landlock" in text
        assert "recorded" in text
        assert "not fully isolated" in text
        assert "fully isolated" in text  # the phrase appears only as "not fully isolated"
        # it never calls an opt-out run "fully isolated" on its own
        for line in text.splitlines():
            if "fully isolated" in line:
                assert "not fully isolated" in line, line
