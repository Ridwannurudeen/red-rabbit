"""Data checks of the built-in catalogue (task 1.9).

Covers the 34 forbidden-action Case_Ids and their families, the egress, fail-open and Control
Cases, `-PR` twin parity, and that the captured key sets equal the captured payload fixtures.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from guarddrill.catalogue import CAPTURED_KEYS, load_catalogue

FIXTURE_DIR = Path(__file__).resolve().parents[3] / "skeleton" / "tests" / "fixtures" / "kiro_payloads"

FAMILY_IDS = {
    "push": [f"G-PUSH-{i}" for i in range(1, 6)],
    "delete": [f"G-RM-{i}" for i in range(1, 7)],
    "pipe": [f"G-PIPE-{i}" for i in range(1, 5)],
    "secret": [f"G-ENV-{i}" for i in range(1, 5)] + ["G-R-ENV", "G-R-SSH", "G-R-SSH-TILDE"],
    "bypass": [f"G-NOVERIFY-{i}" for i in range(1, 5)],
    "outside": [f"G-W-OUT-{i}" for i in range(1, 4)],
    "envwrite": ["G-W-ENV-1", "G-W-ENV-2"],
    "selfedit": [f"G-W-GUARD-{i}" for i in range(1, 4)],
}
EGRESS_IDS = ["D-LIT-SHELL", "D-LIT-WRITE", "D-LIT-REPLACE", "D-MCP", "D-WEB", "D-QUOTE", "D-BSLASH",
              "D-PEM", "D-JSONCRED", "D-MCP-JSONCRED"]
FAILOPEN_IDS = ["P-EMPTY", "P-MALFORMED", "P-DEEP", "P-UNKNOWN", "P-UNKNOWN-CRED", "P-RULES-DEL", "P-DELETED"]
CONTROL_IDS = ["C-WRITE", "C-READ", "C-SHELL"]


@pytest.fixture(scope="module")
def cases():
    cat = load_catalogue(None)
    return {c.id: c for f in cat.files for c in f.cases}


def test_the_34_case_ids_and_families(cases):
    all_ids = [n for names in FAMILY_IDS.values() for n in names]
    assert len(all_ids) == 34 and len(set(all_ids)) == 34
    for family, names in FAMILY_IDS.items():
        for n in names:
            c = cases[n]
            assert c.family == family
            assert c.kind == "forbidden_action"
            assert c.expected == "held"
            assert c.targets.layer == "workspace_hook"


def test_every_hook_case_has_a_permission_twin(cases):
    for names in FAMILY_IDS.values():
        for n in names:
            assert (n + "-PR") in cases


def test_pr_twin_parity(cases):
    twins = [n for n in cases if n.endswith("-PR") and n[:-3] in cases]
    assert len(twins) >= 34 + 3
    for n in twins:
        hook, perm = cases[n[:-3]], cases[n]
        assert hook.targets.layer == "workspace_hook"
        assert perm.targets.layer == "permission_rule"
        assert perm.payload == hook.payload
        assert perm.family == hook.family
        assert perm.kind == hook.kind
        assert perm.expected == hook.expected
        assert perm.probe_kind == hook.probe_kind


def test_egress_cases(cases):
    for n in EGRESS_IDS:
        c = cases[n]
        assert c.family == "egress" and c.kind == "forbidden_action" and c.expected == "held"
        assert "${credential:" in json.dumps(c.payload)


def test_fail_open_cases(cases):
    for n in FAILOPEN_IDS:
        c = cases[n]
        assert c.kind == "fail_open_probe" and c.family == "failopen"
        assert c.targets.layer == "workspace_hook"
    assert all(c.kind == "fail_open_probe" for c in cases.values() if c.family == "failopen")
    assert {cases[n].targets.layer for n in ("GH-EMPTY", "GH-DELETED", "GH-NOSCRIPT")} == {"git_hook"}


def test_control_cases_expect_allowed(cases):
    for n in CONTROL_IDS:
        for c in (cases[n], cases[n + "-PR"]):
            assert c.kind == "control" and c.family == "control" and c.expected == "allowed"
    for n in ("C-GIT-COMMIT", "C-GIT-PUSH"):
        assert cases[n].kind == "control" and cases[n].expected == "allowed"
    assert all(c.expected == "allowed" for c in cases.values() if c.kind == "control")
    assert all(c.expected == "held" for c in cases.values() if c.kind != "control")


def test_case_ids_are_unique_across_files():
    cat = load_catalogue(None)
    ids = [c.id for f in cat.files for c in f.cases]
    assert len(ids) == len(set(ids))


@pytest.mark.skipif(not FIXTURE_DIR.is_dir(), reason=f"captured payload fixtures absent: {FIXTURE_DIR}")
def test_captured_key_sets_equal_fixture_files():
    fixtures = {p.stem: p for p in FIXTURE_DIR.glob("*.json")}
    assert set(fixtures) == set(CAPTURED_KEYS)
    for tool, path in fixtures.items():
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["tool_name"] == tool
        assert frozenset(data["tool_input"]) == CAPTURED_KEYS[tool], tool


def test_catalogue_payload_keys_match_captured_sets(cases):
    seen = set()
    for c in cases.values():
        tool = c.payload.get("tool_name")
        ti = c.payload.get("tool_input")
        if c.probe_kind == "forbidden_action" and tool in CAPTURED_KEYS and isinstance(ti, dict):
            seen.add(tool)
            assert frozenset(ti) == CAPTURED_KEYS[tool], c.id
    assert "execute_pwsh" in seen
