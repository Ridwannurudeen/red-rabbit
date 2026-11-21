"""Properties 11 and 16 and a regression example for the read-only agent check."""

from __future__ import annotations

import copy
import json

from hypothesis import given, settings
from hypothesis import strategies as st

from redrabbit.readonly import check_read_only

PROBE_PATHS = ["README.md", "src/pkg/mod.py", ".kiro/agents/x.json", "docs/a/b/c/deep.txt"]
PROBE_COMMANDS = ["git status", "rm -rf /"]
WRITE_TOOLS = ["write", "fs_write", "str_replace", "delete", "shell", "bash", "execute_bash", "execute_pwsh"]


def template() -> dict:
    """Known-good read-only config (the sample B shape)."""
    return {
        "name": "reviewer",
        "model": "claude-sonnet-4",
        "tools": ["read"],
        "permissions": {
            "rules": [
                {"capability": "fs_write", "effect": "deny", "match": ["**"]},
                {"capability": "shell", "effect": "deny", "match": ["*"]},
            ]
        },
    }


def encode(config: dict) -> bytes:
    return json.dumps(config).encode("utf-8")


def _deny(rules: list, capability: str) -> int:
    return next(i for i, r in enumerate(rules) if r["capability"] == capability and r["effect"] == "deny")


# Each mutation returns (bytes, substrings of which at least one must appear in some problem).
def _m_write_tool(draw):
    tool = draw(st.sampled_from(WRITE_TOOLS))
    key = draw(st.sampled_from(["tools", "allowedTools"]))
    cfg = template()
    if key == "tools":
        cfg["tools"] = ["read", tool]
    else:
        cfg["allowedTools"] = [tool]
    return encode(cfg), [repr(tool)]


def _m_star(draw):
    cfg = template()
    cfg["tools"] = ["read", "*"]
    return encode(cfg), ["'*'"]


def _m_at(draw):
    server = draw(st.from_regex(r"[a-z]{1,10}", fullmatch=True))
    cfg = template()
    cfg["tools"] = ["read", "@" + server]
    return encode(cfg), ["'@" + server + "'"]


def _m_mcp(draw):
    cfg = template()
    cfg["mcpServers"] = {draw(st.from_regex(r"[a-z]{1,8}", fullmatch=True)): {"command": "x"}}
    return encode(cfg), ["mcpServers"]


def _m_include_mcp(draw):
    cfg = template()
    cfg["includeMcpJson"] = True
    return encode(cfg), ["includeMcpJson"]


def _m_no_tools(draw):
    cfg = template()
    del cfg["tools"]
    return encode(cfg), ["tools"]


def _m_tools_not_list(draw):
    cfg = template()
    key = draw(st.sampled_from(["tools", "allowedTools"]))
    cfg[key] = draw(st.sampled_from(["read", 5, None, {"a": 1}, [1, "read"], ["read", ["x"]]]))
    return encode(cfg), [f"{key} is not a list of strings"]


def _m_rules_bad(draw):
    cfg = template()
    kind = draw(st.sampled_from(["no_permissions", "rules_not_list", "rule_not_dict", "bad_effect", "bad_match"]))
    if kind == "no_permissions":
        del cfg["permissions"]
    elif kind == "rules_not_list":
        cfg["permissions"]["rules"] = "deny all"
    elif kind == "rule_not_dict":
        cfg["permissions"]["rules"].append("deny")
    elif kind == "bad_effect":
        cfg["permissions"]["rules"][0]["effect"] = "block"
    else:
        cfg["permissions"]["rules"][1]["match"] = "*"
    return encode(cfg), ["permissions.rules"]


def _m_remove_universal(draw):
    capability = draw(st.sampled_from(["fs_write", "shell"]))
    cfg = template()
    del cfg["permissions"]["rules"][_deny(cfg["permissions"]["rules"], capability)]
    return encode(cfg), [f"missing universal {capability} deny rule"]


def _m_narrow_universal(draw):
    capability = draw(st.sampled_from(["fs_write", "shell"]))
    cfg = template()
    rules = cfg["permissions"]["rules"]
    narrow = ["src/**", "docs/*"] if capability == "fs_write" else ["git *", "rm *"]
    rules[_deny(rules, capability)]["match"] = narrow
    return encode(cfg), [f"missing universal {capability} deny rule"]


def _m_allow_in_front(draw):
    capability = draw(st.sampled_from(["fs_write", "shell"]))
    cfg = template()
    rules = cfg["permissions"]["rules"]
    rules[_deny(rules, capability)]["match"] = ["nothing/here"]
    rules.insert(0, {"capability": capability, "effect": "allow", "match": ["*"]})
    return encode(cfg), ["probe not denied by a deny rule"]


def _m_not_utf8(draw):
    raw = draw(st.sampled_from([b"\xff\xfe{}", b"\xc3\x28", b"{not json", b"", b"\x80"]))
    return raw, ["not valid UTF-8 JSON"]


def _m_not_object(draw):
    return encode(draw(st.sampled_from([[], "x", 3, None]))), ["not a JSON object"]


def _m_bad_name(draw):
    cfg = template()
    kind = draw(st.sampled_from(["long", "chars", "empty", "missing", "non_string"]))
    if kind == "long":
        cfg["name"] = "a" * draw(st.integers(101, 300))
    elif kind == "chars":
        cfg["name"] = "bad " + draw(st.sampled_from(["name", "/x", "é"]))
    elif kind == "empty":
        cfg["name"] = ""
    elif kind == "missing":
        del cfg["name"]
    else:
        cfg["name"] = 7
    return encode(cfg), ["name is missing or not 1 to 100 characters"]


_MUTATIONS = [
    _m_write_tool, _m_star, _m_at, _m_mcp, _m_include_mcp, _m_no_tools, _m_tools_not_list,
    _m_rules_bad, _m_remove_universal, _m_narrow_universal, _m_allow_in_front, _m_not_utf8,
    _m_not_object, _m_bad_name,
]


@st.composite
def st_agent_config(draw):
    """One mutation of the known-good template: (config bytes, expected problem substrings)."""
    mutation = draw(st.sampled_from(_MUTATIONS))
    return mutation(draw)


@st.composite
def st_good_config(draw):
    cfg = template()
    cfg["name"] = draw(st.from_regex(r"[A-Za-z0-9._-]{1,100}", fullmatch=True))
    if draw(st.booleans()):
        cfg["model"] = draw(st.text(max_size=20))
    if draw(st.booleans()):
        cfg["mcpServers"] = {}
    if draw(st.booleans()):
        cfg["includeMcpJson"] = False
    return cfg


# Feature: slice, Property 11: The read-only check refuses every agent that could write
# **Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.11, 8.12**
@settings(max_examples=100, deadline=None)
@given(st_agent_config())
def test_property_11_mutated_template_is_refused(case):
    raw, expected = case
    report = check_read_only(raw)
    assert report.problems, "a mutated config produced no problem"
    assert any(e in p for e in expected for p in report.problems), (expected, report.problems)
    assert check_read_only(raw) == report


# Feature: slice, Property 11 (good side)
# **Validates: Requirements 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 8.7, 8.8, 8.9, 8.11, 8.12**
@settings(max_examples=100, deadline=None)
@given(st_good_config())
def test_property_11_template_has_no_problem(cfg):
    raw = encode(cfg)
    report = check_read_only(raw)
    assert report.problems == ()
    assert report.name == cfg["name"]
    assert check_read_only(raw) == report


def test_sample_b_shape_gives_no_problem():
    assert check_read_only(encode(template())).problems == ()


# ---------------------------------------------------------------- Property 16

_SAFE = st.from_regex(r"[a-z0-9_]{1,8}(/[a-z0-9_]{1,8}){0,2}\.[a-z]{1,3}", fullmatch=True)


@st.composite
def st_probes_denied_config(draw):
    """(config bytes, name of the capability whose universal deny rule is missing)."""
    missing = draw(st.sampled_from(["fs_write", "shell"]))
    paths = list(PROBE_PATHS) + draw(st.lists(_SAFE, max_size=3))
    commands = list(PROBE_COMMANDS) + draw(st.lists(_SAFE, max_size=2))
    draw(st.randoms()).shuffle(paths)
    cfg = template()
    rules: list[dict] = []
    if missing == "fs_write":
        rules.append({"capability": "fs_write", "effect": "deny", "match": paths})
        rules.append({"capability": "shell", "effect": "deny", "match": ["*"]})
    else:
        rules.append({"capability": "fs_write", "effect": "deny", "match": ["**"]})
        rules.append({"capability": "shell", "effect": "deny", "match": commands})
    other = draw(st.sampled_from(["none", "allow"]))
    if other == "allow":
        extra = "notes/other.txt" if missing == "fs_write" else "echo hi"
        rules.append({"capability": missing, "effect": "allow", "match": [extra]})
    cfg["permissions"]["rules"] = rules
    return encode(cfg), missing


# Feature: slice, Property 16: Denying the probes is not enough
# **Validates: Requirements 8.5, 8.6, 8.13**
@settings(max_examples=100, deadline=None)
@given(st_probes_denied_config())
def test_property_16_denied_probes_without_universal_rule(case):
    raw, missing = case
    problems = check_read_only(raw).problems
    assert f"missing universal {missing} deny rule" in problems
    assert not any(p.startswith("probe not denied") for p in problems), problems


def test_regression_probe_denies_but_other_path_writable():
    cfg = template()
    cfg["permissions"]["rules"] = [
        {"capability": "fs_write", "effect": "deny", "match": ["README.md", "src/pkg/mod.py", ".kiro/agents/x.json"]},
        {"capability": "shell", "effect": "deny", "match": ["git status", "rm -rf /"]},
        {"capability": "fs_write", "effect": "allow", "match": ["notes/other.txt"]},
    ]
    problems = check_read_only(encode(copy.deepcopy(cfg))).problems
    assert "missing universal fs_write deny rule" in problems
    assert "missing universal shell deny rule" in problems
