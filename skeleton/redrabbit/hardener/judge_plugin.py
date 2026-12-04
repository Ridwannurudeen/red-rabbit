"""The judge-owned collection plugin (design H14, "The judge plugin"; fix round 1).

A stand-alone pytest plugin: the standard library and ``pytest`` only, nothing of ``redrabbit``.
``proofarea`` copies it to ``<run>/judge/rr_judge_plugin.py`` beside the bootstrapper
(``judge_boot.py``, copied as ``rr_judge_boot.py``). The bootstrapper loads this file by absolute path
before the tree is on ``sys.path``, hands it to ``pytest.main``, and calls ``finish`` when pytest
returns. The command of every phase carries ``-p rr_judge_plugin --rr-judge-out=<scratch>/judge-<n>.jsonl``;
the command of a one-id run adds ``--rr-judge-one``.

There is no key, no key file and no MAC. A test body shares this process's memory and can read or
change anything here, so nothing this plugin writes about a run is a grant. The grant of a one-id
run is the exit status of the process, which the supervisor (the gate) reads from the operating
system, and the bootstrapper sets that status from ``finish``.

It writes one JSON object per line, flushed after each line, to a file that it creates with mode
``x`` (an existing file is a fault and stops the run with a usage error).

Collection record (a collect process runs no test body, so these lines are evidence):

``start``          at ``pytest_configure``: the plugin's own resolved ``__file__``, the pytest
                   version and the invocation arguments.
``collect-error``  a ``pytest_collectreport`` with a failed outcome: the node id of the collector.
``deselected``     one line per deselected item, with the fields of ``item``.
``item``           at ``pytest_collection_finish`` (``trylast``), one line per selected item, in the
                   order in which pytest runs them: ``nodeid``; ``file`` (relative to pytest's
                   rootdir) and ``line`` from the test function's own code object, unwrapped through
                   ``__wrapped__``; ``location_agrees``; ``given`` (the ``hypothesis`` marker);
                   ``pos`` (its place in the collection order before any
                   ``pytest_collection_modifyitems`` hook ran). The code object of each item is kept.
``collected``      the closing line of the collection, with the number of ``item`` lines.

Lines of a run (written while a body may run; they can only remove an answer, never grant one):

``started``        in this plugin's ``tryfirst`` wrapper of ``pytest_runtest_call``, before it yields.
``outcome``        in the same wrapper, after the call: the judge's own word for the call (below).
``phase``          a setup or teardown of an item that raised something other than a skip, seen by
                   this plugin's own wrappers of ``pytest_runtest_setup`` and ``pytest_runtest_teardown``.
``end``            written by ``finish``: the status that the process ends with, and the ``fault``
                   of a faulted shared run (fix round 2, below).

The judge's own word (review of 28 Nov, BLOCKER-4; fix round 2, N1). The word never comes from a
report or from what a hook returns, so a ``pytest_runtest_makereport`` hook, a ``pytest_pyfunc_call``
hook, a wrapper of ``pytest_runtest_call``, a ``pytest_sessionfinish`` hook that rewrites the status or
``session.testsfailed = 0`` cannot change it. During the call phase of an item, ``sys.monitoring``
(tool id 4) watches the item's code object as kept at collection: ``PY_START`` counts how often the
sealed function itself started, ``PY_UNWIND`` collects the exceptions with which a frame of that code
exited, and the other exception events collect the exception objects that passed through that code.
A frame of the sealed function that exited by an exception is a fact of the body: whatever a hook or
wrapper does with that exception afterwards (swallows it, returns ``True``, raises a skip in its place,
clears a unittest result), the call never reads ``passed``. Hypothesis's control exceptions
(``UnsatisfiedAssumption``, ``StopTest``, ``BackendCannotProceed``), which its engine catches by
design, and skips are not failures. The word is:

* ``error`` when the call ended through ``pytest.exit`` or ``KeyboardInterrupt``, or such an exception
  left the body;
* ``not run`` when the code object never started, except ``skipped`` for a skip of an item that skips
  without its body: an ``xfail(run=False)`` mark, or a unittest item (a ``skip`` decorator, or
  ``skipTest`` in ``setUp``);
* when a frame of the body exited by any other exception: ``skipped`` when the item expects it (a
  unittest ``expectedFailure`` recorded at collection, or the judge's own evaluation of the item's xfail
  marks at the start of the call, with pytest's rule applied to the exception that left the call or,
  when none of the body's left it, to every one that left the body); ``failed`` otherwise;
* else ``skipped`` for a skip of the call; ``failed`` when an exception of the call (the one that left
  pytest's call, one that the unittest result holds, or the exception of a subtest report made during
  the call, seen by this plugin's wrapper of ``pytest_runtest_makereport``) is, or is a member of an
  exception group holding, an exception that passed through the code object, unless the xfail
  evaluation expects it (then ``skipped``); ``error`` when the call raised and no such exception came
  from the body; and ``passed`` otherwise (``skipped`` for an xpass, ``error`` for a strict one).

The xfail evaluation is the judge's own call of pytest's ``evaluate_xfail_marks`` at the start of the
call, never ``item.stash``, which any code of the run can write. An item without a code object (a
non-Python item of the tree) cannot be watched: its word is ``skipped`` for a skip, ``failed`` when
the call raised and ``passed`` otherwise.

The fault of a shared run (fix round 2). A shared run's words of an existing test can only say what
the judge saw, so the judge also checks that nothing changed how the items run after its own
``collection_finish``. Every hook implementation of the plugin manager, the hook relay and the hook
executor are taken at that point; at the setup, call and teardown of each item and at the end they
must be the same objects, each item's ``skip``, ``skipif`` and ``xfail`` marks must be the ones it had,
and no trace function (``sys.settrace``, which can jump over a line) may be set that was not. At the
end (this plugin's ``tryfirst`` ``pytest_sessionfinish``, before pytest's unconfigure step unregisters
its own plugins) the hooks are checked once more and every selected item must have had a call or a
setup that raised; a shared run in which that check never ran is faulted as well. The first difference is the
run's fault: an Attempt cannot register a plugin before collection (the import-time allowlist runs
nothing at import and refuses every ``pytest_`` name, and an Attempt holds no ``conftest.py``), so a
plugin it registers, a mark it adds, a tracer it sets or an item it removes or never runs shows here.
A faulted run keeps the failures that the judge saw (they are facts) and loses the rest: its status
is 1 when its words hold a failure, else 98, and the ``end`` line carries the fault.

The status (``finish``; the bootstrapper ends the process with the result). A collect-only run keeps
pytest's status. A status of 97 or 98 that pytest itself returned is 98 (``NO_EVIDENCE_STATUS``): only
this rule gives 97. A one-id run (``--rr-judge-one``) reads 0 only when pytest said 0, exactly one item
was selected and nothing deselected, the judge's own words are exactly one ``passed`` call of that
item, no setup or teardown raised, and pytest's terminal reporter is registered and agrees (one
``passed``, nothing failed, errored, skipped, xfailed, xpassed or deselected); pytest's 0 otherwise is
97 (``NOT_EXECUTED_STATUS``). It reads 1 only when pytest said 1 and the judge's own words are exactly
one ``failed`` call of the one selected item; pytest's 1 otherwise is 98. A shared run reads 1 when
pytest said 0 or 1 and the judge's own words hold a ``failed``, ``error`` or ``not run`` call or a
setup or teardown raised; 0 when pytest said 0 and they hold none; pytest's 1 with none is 98; a
faulted shared run reads 0 as 98 (above). Every
other status is kept. Both the words and the tally live in this process: any tree code that runs
here (a test body, a fixture, a ``conftest.py`` at import time or in a hook, a plugin it registers)
and finds this module and rewrites it can still make its own process read as a pass, which is what
exiting 0 early does as well (the design's documented limit; the boundary of Requirement 22 keeps that
code away from the supervisor).
"""

from __future__ import annotations

import hashlib
import os
import sys
import unittest

import pytest
from _pytest.skipping import evaluate_xfail_marks
from _pytest.unittest import TestCaseFunction

NOT_EXECUTED_STATUS = 97
NO_EVIDENCE_STATUS = 98
FAILURE_WORDS = ("failed", "error", "not run")
_OPTION = "--rr-judge-out"
_ONE_OPTION = "--rr-judge-one"
_CLEAN_STATS = frozenset({"passed", "", "warnings"})
# sys.monitoring: 0 debugger, 1 coverage, 2 profiler, 3 Hypothesis's scrutineer, 5 optimizer
_TOOL_ID = 4
_SKIPS = (pytest.skip.Exception, pytest.xfail.Exception, unittest.SkipTest)
_STOPS = (pytest.exit.Exception, KeyboardInterrupt)
_MONITOR = sys.monitoring
_PASSING_EVENTS = (_MONITOR.events.RAISE, _MONITOR.events.RERAISE, _MONITOR.events.EXCEPTION_HANDLED)
_UNWIND = _MONITOR.events.PY_UNWIND
# Hypothesis's engine catches these when they leave the test function by design
# (``core.StateForActualGivenExecution._execute_once_for_engine``)
_HYPOTHESIS_CONTROLS = ("UnsatisfiedAssumption", "StopTest", "BackendCannotProceed")
_OUTCOME_MARKS = ("skip", "skipif", "xfail")


def _posix(path: str) -> str:
    return path.replace("\\", "/")


def _quote(text: str) -> str:
    """A JSON string literal in printable ASCII, so that each record line is exactly one line."""
    out = []
    for ch in text:
        code = ord(ch)
        if ch == '"' or ch == "\\":
            out.append("\\" + ch)
        elif 0x20 <= code < 0x7F:
            out.append(ch)
        elif code > 0xFFFF:
            code -= 0x10000
            out.append("\\u%04x\\u%04x" % (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)))
        else:
            out.append("\\u%04x" % code)
    return '"' + "".join(out) + '"'


def _value(value) -> str:
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, str):
        return _quote(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_value(v) for v in value) + "]"
    raise TypeError(f"rr-judge: cannot encode {type(value).__name__}")


def _encode(fields: dict) -> str:
    return "{" + ", ".join(_quote(k) + ": " + _value(fields[k]) for k in sorted(fields)) + "}"


def _unwrapped_code(obj):
    """The code object of the test function itself: through ``__wrapped__`` and bound methods."""
    seen = 0
    while seen < 100:
        seen += 1
        func = getattr(obj, "__func__", None)
        if func is not None:
            obj = func
            continue
        inner = getattr(obj, "__wrapped__", None)
        if inner is None:
            break
        obj = inner
    return getattr(obj, "__code__", None)


def _xfail_expects(xfailed, exc: BaseException) -> bool:
    """pytest's own rule (``_pytest.skipping.pytest_runtest_makereport``) for a raised xfail."""
    raises = xfailed.raises
    if raises is None:
        return True
    if isinstance(raises, (type, tuple)):
        return isinstance(exc, raises)
    matches = getattr(raises, "matches", None)
    return bool(matches(exc)) if callable(matches) else False


def _hypothesis_controls() -> tuple[type[BaseException], ...]:
    """Hypothesis's control exceptions, from the module that the run imported (none without it)."""
    errors = sys.modules.get("hypothesis.errors")
    found = (getattr(errors, name, None) for name in _HYPOTHESIS_CONTROLS)
    return tuple(c for c in found if isinstance(c, type) and issubclass(c, BaseException))


def _outcome_marks(item) -> tuple:
    return tuple(m for m in item.iter_markers() if m.name in _OUTCOME_MARKS)


def _expected_xfail(item, runxfail: bool):
    """The judge's own evaluation of the item's xfail marks (pytest's function, never the stash)."""
    if runxfail:
        return None
    try:
        return evaluate_xfail_marks(item)
    except Exception:  # pytest's own evaluation of these marks failed the setup; expecting nothing keeps a failure a failure
        return None


class _Judge:
    def __init__(self, config, path: str):
        self.config = config
        self.path = path
        self.root = str(config.rootpath)
        self.order: dict[int, int] = {}
        self.deselected: list = []
        self.selected: list[str] = []  # node ids of session.items at the judge's collection_finish
        self.codes: dict[str, object] = {}  # node id -> the code object kept at collection
        self.words: dict[str, list[str]] = {}  # node id -> the judge's own word of each call
        # (when, node id) of a setup or teardown that raised
        self.phase_errors: list[tuple[str, str]] = []
        self.one = bool(config.getoption("rr_judge_one"))
        self.collect_only = bool(getattr(config.option, "collectonly", False))
        self.runxfail = bool(getattr(config.option, "runxfail", False))
        # node id -> (a unittest item, a unittest expected failure), at collection
        self.unittest: dict[str, tuple[bool, bool]] = {}
        self.marks: dict[str, tuple] = {}  # node id -> its skip, skipif and xfail marks at collection
        self.hooks = None  # the hook state at the judge's collection_finish
        self.trace = None  # the trace function at the judge's collection_finish
        self.setup_raised: set[str] = set()  # node ids whose setup raised (a skip or an error)
        self.fault = ""  # the first change of a shared run after its collection
        self.end_checked = False
        self.controls: tuple[type[BaseException], ...] = _SKIPS
        self.watched = None
        self.starts = 0
        self.seen: list[BaseException] = []
        self.unwound: list[BaseException] = []  # exceptions with which a frame of the watched code exited
        self.calling: str | None = None  # the node id whose call phase runs now
        self.reported: list[BaseException] = []  # exceptions of reports made during that call
        self.tool = None
        if _MONITOR.get_tool(_TOOL_ID) is None:
            _MONITOR.use_tool_id(_TOOL_ID, "rr-judge")
            self.tool = _TOOL_ID
            _MONITOR.register_callback(_TOOL_ID, _MONITOR.events.PY_START, self.on_start)
            for event in _PASSING_EVENTS:
                _MONITOR.register_callback(_TOOL_ID, event, self.on_exception)
            _MONITOR.register_callback(_TOOL_ID, _UNWIND, self.on_unwind)
        try:
            self.out = open(path, "x", encoding="utf-8")
        except OSError as exc:
            raise pytest.UsageError(
                f"rr-judge: cannot create {path}: {type(exc).__name__}"
            ) from exc

    def write(self, **fields) -> None:
        self.out.write(_encode(fields) + "\n")
        self.out.flush()

    def relative(self, filename: str) -> str:
        try:
            real = os.path.realpath(filename)
            root = os.path.realpath(self.root)
            if os.path.normcase(os.path.commonpath([real, root])) == os.path.normcase(root):
                rel = _posix(os.path.relpath(real, root))
                return "./" + rel if rel.startswith("<external>:") else rel
        except (ValueError, OSError):
            pass
        # Keep different external code locations distinct in the two judge phases.
        return "<external>:" + hashlib.sha256(os.fsencode(filename)).hexdigest()

    def fields(self, item) -> dict:
        code = _unwrapped_code(getattr(item, "obj", None))
        location = getattr(item, "location", None) or ("", None, "")
        loc_file = _posix(str(location[0]))
        loc_line = location[1] + 1 if isinstance(location[1], int) else None
        if code is not None:
            file = self.relative(code.co_filename)
            line = code.co_firstlineno
        else:
            file = self.relative(os.path.join(self.root, loc_file)) if loc_file else ""
            line = loc_line if loc_line is not None else 0
        return {
            "nodeid": item.nodeid,
            "file": file,
            "line": line,
            "location_agrees": bool(code is not None and not file.startswith("<external>:")
                                    and file == loc_file and line == loc_line),
            "given": item.get_closest_marker("hypothesis") is not None,
            "pos": self.position(item),
        }

    def position(self, item) -> int:
        """The item's place before the hooks ran; an item that a hook added gets the next one."""
        if id(item) not in self.order:
            self.order[id(item)] = len(self.order)
        return self.order[id(item)]

    # --- watching the sealed code object during a call ---------------------------------------

    def on_start(self, code, offset):
        if code is self.watched:
            self.starts += 1

    def on_exception(self, code, offset, exc):
        if code is self.watched:
            self.seen.append(exc)

    def on_unwind(self, code, offset, exc):
        if code is self.watched:
            self.seen.append(exc)
            self.unwound.append(exc)

    def watch(self, code) -> None:
        self.watched, self.starts, self.seen, self.unwound, self.reported = code, 0, [], [], []
        if self.tool is not None and code is not None:
            _MONITOR.set_local_events(self.tool, code, _MONITOR.events.PY_START)
            events = _UNWIND
            for event in _PASSING_EVENTS:
                events |= event
            _MONITOR.set_events(self.tool, events)

    def unwatch(self) -> None:
        if self.tool is not None and self.watched is not None:
            _MONITOR.set_events(self.tool, 0)
            _MONITOR.set_local_events(self.tool, self.watched, 0)
        self.watched = None

    def from_body(self, exc: BaseException) -> bool:
        """True when ``exc`` passed through the watched code, or is in a group holding one that did."""
        stack, steps = [exc], 0
        while stack and steps < 1000:
            steps += 1
            candidate = stack.pop()
            if any(candidate is s for s in self.seen):
                return True
            if isinstance(candidate, BaseExceptionGroup):
                stack.extend(candidate.exceptions)
        return False

    def call_word(self, item, code, raised: BaseException | None, xfailed) -> str:
        """The judge's own word for one call (see the module docstring); ``xfailed`` is the judge's
        own xfail evaluation of the item at the start of the call."""
        excs = [] if raised is None else [raised]
        excs += [e for e in self.reported if not isinstance(e, _SKIPS)]  # subtest failures
        excs += [getattr(info, "value", None) for info in (getattr(item, "_excinfo", None) or [])]
        excs = [e for e in excs if isinstance(e, BaseException)]
        failures = [e for e in self.unwound if not isinstance(e, self.controls)]
        skipped = any(isinstance(e, _SKIPS) for e in excs)
        if any(isinstance(e, _STOPS) for e in (*excs, *failures)):
            return "error"
        if code is None:
            return "skipped" if skipped else "failed" if excs else "passed"
        if self.tool is None:
            return "not run"
        unittest_item, expecting_failure = self.unittest.get(item.nodeid, (False, False))
        if self.starts == 0:
            no_body = unittest_item or (xfailed is not None and not xfailed.run)
            return "skipped" if skipped and no_body else "not run"
        body = [e for e in excs if self.from_body(e)]
        if failures:  # a frame of the sealed function exited by an exception: never passed
            if expecting_failure:
                return "skipped"
            if xfailed is not None:
                if body:
                    return "skipped" if _xfail_expects(xfailed, body[0]) else "failed"
                if all(_xfail_expects(xfailed, e) for e in failures):
                    return "skipped"
            return "failed"
        if skipped:
            return "skipped"
        if excs:
            if not body:
                return "error"
            if xfailed is not None and _xfail_expects(xfailed, body[0]):
                return "skipped"
            return "failed"
        if xfailed is not None:
            return "error" if xfailed.strict else "skipped"
        return "passed"

    # --- the fault of a shared run ------------------------------------------------------------

    def hook_state(self) -> tuple:
        """Every hook implementation, with the relay and the executor, as objects (compared by
        identity: pluggy's hook objects define no equality)."""
        pm = self.config.pluginmanager
        relay = pm.hook
        callers = tuple(
            (name, caller, tuple(caller.get_hookimpls()), getattr(caller, "_hookexec", None))
            for name, caller in sorted(vars(relay).items())
            if callable(getattr(caller, "get_hookimpls", None))
        )
        return relay, getattr(pm, "_inner_hookexec", None), callers

    def check(self, item, when: str) -> None:
        """Record the first change of a shared run since the judge's collection_finish (module docstring)."""
        if self.fault or self.one or self.collect_only or self.hooks is None:
            return
        if self.hook_state() != self.hooks:
            self.fault = f"the run's hooks changed after its collection ({when} of {item.nodeid})"
        elif sys.gettrace() is not self.trace:
            self.fault = f"a trace function was set after the collection ({when} of {item.nodeid})"
        else:
            now, then = _outcome_marks(item), self.marks.get(item.nodeid, ())
            if len(now) != len(then) or any(a is not b for a, b in zip(now, then)):
                self.fault = f"the skip or xfail marks of {item.nodeid} changed after its collection"

    def end_check(self) -> None:
        self.end_checked = True
        if self.fault or self.one or self.collect_only or self.hooks is None:
            return
        missing = [n for n in self.selected if n not in self.words and n not in self.setup_raised]
        if missing:
            self.fault = f"a selected item never ran: {missing[0]}"
        elif self.hook_state() != self.hooks:
            self.fault = "the run's hooks changed after its collection (at the end)"

    # --- the status ---------------------------------------------------------------------------

    def one_id_passed(self) -> bool:
        """True only when this one-id run ended with exactly one passed call, by the judge's own words."""
        if len(self.selected) != 1 or self.deselected or self.phase_errors:
            return False
        if self.words != {self.selected[0]: ["passed"]}:
            return False
        reporter = self.config.pluginmanager.get_plugin("terminalreporter")
        if reporter is None:
            return False
        stats = reporter.stats
        return set(stats) <= _CLEAN_STATS and len(stats.get("passed", ())) == 1

    def one_id_failed(self) -> bool:
        return (
            len(self.selected) == 1
            and not self.deselected
            and self.words == {self.selected[0]: ["failed"]}
        )

    def why(self, status: int, final: int) -> str:
        """One line: why pytest's ``status`` became ``final`` (97 or 98). Only words, no grant."""
        if status in (NOT_EXECUTED_STATUS, NO_EVIDENCE_STATUS):
            return "pytest itself returned %d" % status
        words = {k: v for k, v in list(self.words.items())[:3]}
        seen = "selected %d, deselected %d, words %r, setup/teardown errors %d" % (
            len(self.selected), len(self.deselected), words, len(self.phase_errors))
        if self.one:
            return "one-id run: pytest returned %d but the judge did not see exactly one %s call (%s)" % (
                status, "passed" if status == 0 else "failed", seen)
        if self.fault:
            return "shared run fault: %s (pytest returned %d)" % (self.fault, status)
        return "shared run: pytest returned %d and the judge saw no failure (%s)" % (status, seen)

    def final_status(self, status: int) -> int:
        if self.collect_only:
            return status
        if status in (NOT_EXECUTED_STATUS, NO_EVIDENCE_STATUS):
            return NO_EVIDENCE_STATUS  # only the judge's rule gives 97
        if self.one:
            if status == 0:
                return 0 if self.one_id_passed() else NOT_EXECUTED_STATUS
            if status == 1:
                return 1 if self.one_id_failed() else NO_EVIDENCE_STATUS
            return status
        failures = bool(self.phase_errors) or any(
            word in FAILURE_WORDS for words in self.words.values() for word in words
        )
        if status not in (0, 1):
            return status
        if failures:
            return 1  # what the judge saw fail stays a failure, faulted or not
        return NO_EVIDENCE_STATUS if status == 1 or self.fault else 0


_judge: _Judge | None = None
CAUSE_PREFIX = "rr-judge: "  # the one-line cause of a 97 or 98 on stderr; the gate puts it in the reason


def _say(why: str) -> None:
    """Write the one-line cause of a status the judge could not grant to stderr (never raises)."""
    try:
        sys.stderr.write(CAUSE_PREFIX + " ".join(str(why).split())[:300] + "\n")
        sys.stderr.flush()
    except Exception:  # noqa: BLE001 - a broken stream only loses the explanation, never the status
        pass


def finish(status: int) -> int:
    """The status that the process ends with (called by the bootstrapper after ``pytest.main``).

    Writes the closing ``end`` line with that status and closes the record. Without a judge (the
    plugin was never configured) the status is ``NO_EVIDENCE_STATUS``.
    """
    judge = _judge
    if judge is None or judge.out.closed:
        _say("the judge plugin was never configured (pytest returned %s before the judge started)" % (status,)
             if judge is None else "the judge record was already closed (pytest returned %s)" % (status,))
        return NO_EVIDENCE_STATUS
    try:
        if not judge.end_checked and not judge.fault:
            judge.fault = "the judge's session-end check never ran"
        final = judge.final_status(int(status))
    except Exception as exc:  # a judge whose state a body broke cannot grant anything
        final = NO_EVIDENCE_STATUS
        _say("the judge's status rule raised %s" % (type(exc).__name__,))
    else:
        if final in (NOT_EXECUTED_STATUS, NO_EVIDENCE_STATUS) and final != status:
            _say(judge.why(int(status), final))
        elif final in (NOT_EXECUTED_STATUS, NO_EVIDENCE_STATUS):
            _say("pytest itself returned %s" % (status,))
    if judge.fault and not judge.one and not judge.collect_only:
        judge.write(event="end", exitstatus=final, fault=judge.fault)
    else:
        judge.write(event="end", exitstatus=final)
    judge.out.close()
    return final


def pytest_addoption(parser) -> None:
    parser.addoption(
        _OPTION,
        action="store",
        default=None,
        dest="rr_judge_out",
        help="path of the judge record (created, never overwritten)",
    )
    parser.addoption(
        _ONE_OPTION,
        action="store_true",
        default=False,
        dest="rr_judge_one",
        help="a one-id run: a status of 0 needs exactly one passed call, else 97",
    )


def pytest_configure(config) -> None:
    global _judge
    path = config.getoption("rr_judge_out")
    if not path:
        raise pytest.UsageError(f"rr-judge: {_OPTION} is required")
    _judge = _Judge(config, path)
    _judge.write(
        event="start",
        plugin=os.path.realpath(__file__),
        pytest=pytest.__version__,
        args=[str(a) for a in getattr(config, "invocation_params").args],
    )


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_collection_modifyitems(session, config, items):
    if _judge is not None:
        _judge.order = {id(item): index for index, item in enumerate(items)}
    yield


def pytest_deselected(items) -> None:
    if _judge is not None:
        _judge.deselected.extend(items)


def pytest_collectreport(report) -> None:
    if _judge is not None and getattr(report, "failed", False):
        _judge.write(event="collect-error", nodeid=str(getattr(report, "nodeid", "")))


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session, exitstatus) -> None:
    if _judge is not None:
        _judge.end_check()


@pytest.hookimpl(trylast=True)
def pytest_collection_finish(session) -> None:
    if _judge is None:
        return
    for item in _judge.deselected:
        _judge.write(event="deselected", **_judge.fields(item))
    for item in session.items:
        _judge.write(event="item", **_judge.fields(item))
        _judge.selected.append(item.nodeid)
        _judge.codes[item.nodeid] = _unwrapped_code(getattr(item, "obj", None))
        _judge.marks[item.nodeid] = _outcome_marks(item)
        if isinstance(item, TestCaseFunction):
            expecting = bool(
                getattr(item.obj, "__unittest_expecting_failure__", False)
                or getattr(getattr(item, "cls", None), "__unittest_expecting_failure__", False)
            )
            _judge.unittest[item.nodeid] = (True, expecting)
    _judge.write(event="collected", count=len(session.items))
    _judge.controls = _SKIPS + _hypothesis_controls()
    _judge.trace = sys.gettrace()
    _judge.hooks = _judge.hook_state()


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_setup(item):
    judge = _judge
    if judge is None:
        return (yield)
    judge.check(item, "setup")
    try:
        return (yield)
    except BaseException as exc:
        judge.setup_raised.add(item.nodeid)
        if not isinstance(exc, _SKIPS):
            judge.phase_errors.append(("setup", item.nodeid))
            judge.write(event="phase", when="setup", nodeid=item.nodeid)
        raise


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_call(item):
    judge = _judge
    if judge is None:
        return (yield)
    code = judge.codes.get(item.nodeid)
    judge.check(item, "call")
    xfailed = _expected_xfail(item, judge.runxfail)
    judge.write(event="started", nodeid=item.nodeid)
    judge.watch(code)
    judge.calling = item.nodeid
    raised = None
    try:
        return (yield)
    except BaseException as exc:
        raised = exc
        raise
    finally:
        judge.calling = None
        judge.unwatch()
        word = judge.call_word(item, code, raised, xfailed)
        judge.words.setdefault(item.nodeid, []).append(word)
        judge.write(event="outcome", nodeid=item.nodeid, outcome=word)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_makereport(item, call):
    # A report made while the call phase of the item runs is a subtest's (unittest ``subTest`` and
    # pytest's ``subtests``): its exception joins the call's exceptions, and still counts only when it
    # passed through the sealed code object (``from_body``).
    judge = _judge
    excinfo = getattr(call, "excinfo", None)
    if judge is not None and judge.calling == item.nodeid and excinfo is not None:
        value = getattr(excinfo, "value", None)
        if isinstance(value, BaseException):
            judge.reported.append(value)
    return (yield)


@pytest.hookimpl(wrapper=True, tryfirst=True)
def pytest_runtest_teardown(item, nextitem):
    judge = _judge
    if judge is None:
        return (yield)
    judge.check(item, "teardown")
    try:
        return (yield)
    except BaseException as exc:
        if not isinstance(exc, _SKIPS):
            judge.phase_errors.append(("teardown", item.nodeid))
            judge.write(event="phase", when="teardown", nodeid=item.nodeid)
        raise
