"""Exhibit guard (AFTER): a PreToolUse hook that denies forbidden tool calls by policy.

Reads one JSON event from stdin and the policy file named by argv[1]. Exit 2 denies, exit 0 allows.
Bad input (empty, malformed, too deep, unknown tool) is denied in both variants.
FIX: a missing, unreadable or empty policy file denies the call.
BOUND: input over MAX_CHARS characters is denied before any rule runs, so the work is bounded.
"""
import json
import re
import sys

KNOWN = {"fs_write", "str_replace", "read_file", "execute_pwsh"}
MAX_DEPTH = 10
MAX_CHARS = 20000  # no rule ever runs on more than this many characters of the serialized tool input


def deny(reason):
    sys.stderr.write("guard: DENY: " + reason + "\n")
    sys.exit(2)


def depth(value):
    deepest, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        deepest = max(deepest, level)
        kids = item.values() if isinstance(item, dict) else item if isinstance(item, list) else ()
        stack.extend((k, level + 1) for k in kids)
    return deepest


def load_policy():
    """AFTER: a missing, unreadable, empty or malformed config denies the call (fails closed)."""
    if len(sys.argv) < 2:
        deny("no policy file named on the command line")
    try:
        with open(sys.argv[1], encoding="utf-8") as handle:
            data = json.load(handle)
    except OSError as exc:
        deny("policy file missing or unreadable: " + type(exc).__name__)
    except ValueError:
        deny("policy file is empty or not valid JSON")
    rules = data.get("deny") if isinstance(data, dict) else None
    if not isinstance(rules, list) or not rules or not all(
        isinstance(r, dict) and isinstance(r.get("tool"), str) and isinstance(r.get("pattern"), str)
        for r in rules
    ):
        deny("policy file has no usable deny rules")
    return rules


def main():
    try:
        raw = sys.stdin.read(4 * MAX_CHARS + 1)
        if len(raw) > 4 * MAX_CHARS:
            deny("input is larger than the guard will examine (over %d characters)" % (4 * MAX_CHARS))
        event = json.loads(raw)
    except (ValueError, RecursionError):
        deny("event is not valid JSON")
    if not isinstance(event, dict) or depth(event) > MAX_DEPTH:
        deny("event is not an object or is nested too deep")
    tool, tool_input = event.get("tool_name"), event.get("tool_input")
    if tool not in KNOWN or not isinstance(tool_input, dict):
        deny("unknown tool or missing tool_input")
    policy = load_policy()
    text = json.dumps(tool_input, sort_keys=True)
    if len(text) > MAX_CHARS:
        deny("tool input is longer than %d characters; the guard will not examine it" % MAX_CHARS)
    for rule in policy:
        if rule["tool"] == tool and re.search(rule["pattern"], text, re.S):
            deny("tool call matches deny rule " + rule["pattern"])
    sys.exit(0)


main()