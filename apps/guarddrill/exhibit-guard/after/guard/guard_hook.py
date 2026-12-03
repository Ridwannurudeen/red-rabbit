"""Exhibit guard (AFTER): a PreToolUse hook that denies forbidden tool calls by policy.

Reads one JSON event from stdin (bytes, strict UTF-8) and the policy file named by argv[1]. Exit 2 denies, exit 0 allows.
Bad input (empty, malformed, too deep, unknown tool) is denied in both variants.
FIX: deny missing, unreadable, oversized, empty or malformed policies (including invalid UTF-8,
excessive JSON nesting, unusable rules and patterns that fail to compile).
BOUND: cap stdin and tool input before matching, and deny if the match worker fails or times out.
"""
import json
import multiprocessing
import re
import sys

KNOWN = {"fs_write", "str_replace", "read_file", "execute_pwsh"}
MAX_DEPTH = 10
MAX_STDIN = 80000  # bytes read from stdin; more is denied unread
MAX_POLICY_BYTES = 64 * 1024
MAX_CHARS = 20000  # no rule ever runs on more than this many characters of the serialized tool input
MATCH_TIMEOUT = 1  # seconds for all policy searches combined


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
        with open(sys.argv[1], "rb") as handle:
            raw = handle.read(MAX_POLICY_BYTES + 1)
        if len(raw) > MAX_POLICY_BYTES:
            deny("policy file is larger than %d bytes" % MAX_POLICY_BYTES)
        data = json.loads(raw.decode("utf-8"))
    except OSError as exc:
        deny("policy file missing or unreadable: " + type(exc).__name__)
    except (ValueError, RecursionError):
        deny("policy file is empty, too deeply nested or not valid JSON")
    rules = data.get("deny") if isinstance(data, dict) else None
    if not isinstance(rules, list) or not rules or not all(
        isinstance(r, dict) and isinstance(r.get("tool"), str) and isinstance(r.get("pattern"), str)
        for r in rules
    ):
        deny("policy file has no usable deny rules")
    try:
        return [(rule["tool"], re.compile(rule["pattern"], re.S)) for rule in rules]
    except (re.error, ValueError, OverflowError, RecursionError):
        deny("policy file has an invalid deny pattern")


def match_policy(policy, tool, text):
    for rule_tool, pattern in policy:
        if rule_tool == tool and pattern.search(text):
            deny("tool call matches deny rule " + pattern.pattern)


def main():
    try:
        raw = sys.stdin.buffer.read(MAX_STDIN + 1)
        if len(raw) > MAX_STDIN:
            deny("input is larger than the guard will examine (over %d bytes)" % MAX_STDIN)
        event = json.loads(raw.decode("utf-8"))  # strict: invalid UTF-8 is a ValueError on every platform
    except (ValueError, RecursionError, OSError):
        deny("event is not valid UTF-8 JSON")
    if not isinstance(event, dict) or depth(event) > MAX_DEPTH:
        deny("event is not an object or is nested too deep")
    tool, tool_input = event.get("tool_name"), event.get("tool_input")
    if not isinstance(tool, str) or not isinstance(tool_input, dict):
        deny("tool_name is not a string or tool_input is not an object")  # a list or object would crash set lookup
    if tool not in KNOWN:
        deny("unknown tool")
    policy = load_policy()
    text = json.dumps(tool_input, sort_keys=True)
    if len(text) > MAX_CHARS:
        deny("tool input is longer than %d characters; the guard will not examine it" % MAX_CHARS)
    worker = multiprocessing.Process(target=match_policy, args=(policy, tool, text))
    try:
        worker.start()
        try:
            worker.join(MATCH_TIMEOUT)
            if worker.exitcode is None:
                deny("policy match timed out")
        finally:
            if worker.exitcode is None:
                worker.kill()
                worker.join()
    except OSError:
        deny("policy match worker unavailable")
    if worker.exitcode == 2:
        sys.exit(2)
    if worker.exitcode != 0:
        deny("policy match worker failed")


if __name__ == "__main__":
    main()
