"""The candidate worker: runs inside the container and serves the new parser to the trusted grader.

Standard library only. The image starts it as ``python -I /opt/rr/entry.py`` with no argument. It
holds no test, no pytest and no verdict. It:

1. Applies the second layer (``no_new_privs``, Landlock, seccomp) where the kernel allows it, and
   sends one status frame (what was applied and what was not) before it receives any source.
2. Receives the validated ``parser.py`` once, as one frame on standard input, and loads it as
   ``redrabbit.parser`` next to the pinned ``redrabbit`` package.
3. Serves one request at a time: a requirements text in, the promises and warnings of
   ``parse_requirements`` out, as strict length-prefixed JSON (``wire.py``). An exception of the
   parser is one fixed tag with no message.

The channel is private descriptors; descriptors 0, 1 and 2 are pointed at /dev/null, so whatever the
parser prints goes nowhere. A parser can still write to the channel and so answer wrongly or break the
protocol; the grader then scores the answer it got, or reports DID_NOT_RUN. It holds no verdict pipe.
"""

from __future__ import annotations

import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import wire  # noqa: E402

MAX_SOURCE = 65536
MAX_TEXT = 2048
READ_EXEC = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc", "/proc")


def _clip(text: str, limit: int = MAX_TEXT) -> str:
    cleaned = "".join(ch if ch == "\n" or (ord(ch) >= 32 and ord(ch) != 127) else " " for ch in text)
    return cleaned[:limit]


# ---------------------------------------------------------------------------
# The second layer
# ---------------------------------------------------------------------------
def readable_paths(root: str) -> list[str]:
    """The folders the visitor's code may read and run: the system folders, this script's own root
    and the interpreter's prefixes (``/usr/local`` in the image, a venv elsewhere). A folder that
    lies under another listed one is left out, and so is one that does not exist."""
    wanted = [*READ_EXEC, os.path.realpath(root), os.path.realpath(sys.prefix), os.path.realpath(sys.base_prefix)]
    chosen: list[str] = []
    for path in wanted:
        if not os.path.isdir(path) or path in chosen:
            continue
        chosen.append(path)
    return [p for p in chosen if not any(q != p and (p + "/").startswith(q.rstrip("/") + "/") for q in chosen)]

def apply_layers(root: str) -> dict[str, str]:
    """Apply no_new_privs, Landlock and seccomp where the kernel allows it. Never raises.

    The result holds one short text for each of "landlock" and "seccomp": what was applied, or why
    not. An unavailable layer changes no container flag: the container stays as it was started.
    """
    result = {"landlock": "unavailable: not tried", "seccomp": "unavailable: not tried"}
    if not sys.platform.startswith("linux"):
        result["landlock"] = result["seccomp"] = "unavailable: not Linux"
        return result
    sys.path.insert(0, root)
    try:
        import landlock  # type: ignore[import-not-found]
        import seccomp  # type: ignore[import-not-found]
    except Exception as exc:  # the modules are part of the image; a missing one is only reported
        result["landlock"] = result["seccomp"] = "unavailable: modules not loaded (" + type(exc).__name__ + ")"
        return result
    finally:
        sys.path.remove(root)
    try:
        prctl = seccomp._libc_prctl()
        if prctl(seccomp.PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) < 0:
            raise OSError("no_new_privs refused")
    except Exception as exc:
        reason = "unavailable: no_new_privs failed (" + type(exc).__name__ + ")"
        result["landlock"] = result["seccomp"] = reason
        return result
    try:
        abi = landlock.detect_abi()
        if abi < 1:
            result["landlock"] = "unavailable: the kernel has no Landlock"
        else:
            read_exec = readable_paths(root)
            devices = {p: r for p, r in landlock.DEVICE_FILES.items() if os.path.exists(p)}
            rules = landlock.build_rules(read_exec, [], devices, abi)
            done = landlock.apply(rules, abi)
            result["landlock"] = "applied, ABI %d, %d rules" % (done.abi, len(done.applied))
    except Exception as exc:
        result["landlock"] = "unavailable: " + type(exc).__name__ + " " + _clip(str(exc), 120).replace("\n", " ")
    try:
        arch = seccomp.current_arch()
        seccomp.install(seccomp.build_program(arch), prctl)
        result["seccomp"] = "applied, " + arch
    except Exception as exc:
        result["seccomp"] = "unavailable: " + type(exc).__name__ + " " + _clip(str(exc), 120).replace("\n", " ")
    return result

# ---------------------------------------------------------------------------
# The parser and the loop
# ---------------------------------------------------------------------------

def load_parser(root: str, source: str):
    """``parse_requirements`` of the new source, loaded as ``redrabbit.parser``; None if it does not load."""
    skeleton = os.path.join(root, "tree", "skeleton")
    sys.path.insert(0, skeleton)
    try:
        import redrabbit  # noqa: F401
        import redrabbit.records  # noqa: F401

        module = types.ModuleType("redrabbit.parser")
        module.__package__ = "redrabbit"
        module.__file__ = os.path.join(skeleton, "redrabbit", "parser.py")
        exec(compile(source, module.__file__, "exec"), module.__dict__)
        sys.modules["redrabbit.parser"] = module
        return module.parse_requirements
    except BaseException:
        return None


def _reply(number: int, function, text: str) -> dict:
    try:
        result = function(text)
        promises = [{"id": p.id, "text": p.text, "source_line": p.source_line} for p in result.promises]
        warnings = [{"message": w.message, "lines": list(w.lines)} for w in result.warnings]
        reply = {"n": number, "ok": True, "promises": promises, "warnings": warnings}
        wire.check_reply(reply, number)
        return reply
    except BaseException:  # a parser exception, or a result that is not a valid one: one fixed tag
        return {"n": number, "ok": False, "error": wire.ERROR_TAG}


def serve(root: str, inp, out, layers: dict[str, str]) -> int:
    budget = wire.Budget()
    wire.write_frame(out, {"status": layers}, budget)
    try:
        source = wire.check_source(wire.read_frame(inp, budget))
    except wire.WireError:
        return 2
    if len(source.encode("utf-8", "replace")) > MAX_SOURCE:
        return 2
    function = load_parser(root, source)
    while True:
        try:
            number, text = wire.check_request(wire.read_frame(inp, budget))
        except wire.WireError:
            return 0  # the grader closed the channel, or sent something that is not a request
        reply = _reply(number, function, text) if function is not None else \
            {"n": number, "ok": False, "error": wire.ERROR_TAG}
        try:
            wire.write_frame(out, reply, budget)
        except wire.WireError:
            return 3


def main(argv: list[str]) -> int:
    root, layers_on = "/opt/rr", True
    args = list(argv)
    while args:  # the image passes no argument; the options exist for the tests
        flag = args.pop(0)
        if flag == "--root" and args:
            root = args.pop(0)
        elif flag == "--no-layers":
            layers_on = False
        else:
            return 2
    inp = os.fdopen(os.dup(0), "rb", buffering=0)
    out = os.fdopen(os.dup(1), "wb", buffering=0)
    null = os.open(os.devnull, os.O_RDWR)
    for fd in (0, 1, 2):
        os.dup2(null, fd)
    layers = apply_layers(root) if layers_on else \
        {"landlock": "unavailable: switched off", "seccomp": "unavailable: switched off"}
    try:
        return serve(root, inp, out, layers)
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))