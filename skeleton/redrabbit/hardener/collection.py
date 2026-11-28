"""Collection as the authority: the identity check and the seal re-check (pure; design H14).

Pytest's own collection decides which tests an Attempt added. The judge plugin records that
collection (``judge_plugin.py``), ``parse_judge_record`` reads the record, and this module holds
the rules that compare it with the static listing of ``attempt.py``:

``compare_collection``  the identity check: a ``Seal`` only when the listing and the collection
                        agree exactly on node id, defining file, line and ``@given`` status;
                        otherwise the first difference.
``recheck_seal``        the collect phase of every Gate_Run that holds the Proposed_Diff must still
                        hold the seal, and must equal the base's collection outside the new tests.
``per_id_answer``       one process per sealed id (Requirement 11.7): the process's OS exit status
                        (0 executed, 1 caught, 97 not executed, else no evidence) read with the
                        collect record of that run; the run's own lines only veto.
``arm_floor``           the executed-count floor of each arm (Requirement 11.3, H5), from the seal.
``run_fault``           the run-phase cross-check of a Gate_Run (task 3.15's rule, applied by the
                        judges until the boundary's ``finish`` does it): the run phase collected what
                        the collect phase collected, every executed test has its start marker, and the
                        exit status agrees with the judge's own words.
``failed_node_ids``     the failures of a run phase by the judge's own record (fix round 1).

Everything here is pure and total. A missing fact never reads as "equal" or as "nothing there":
an absent or unreadable line makes a record incomplete, and an incomplete record is no evidence.
The one file-system read is ``os.path.realpath`` on the plugin path of a ``start`` line, so that a
short (8.3) name, a junction or a link of the same file compares equal; nothing is written.

A record has no key and no signature (design H14). The collection lines are evidence because no
test body runs while they are written. The ``started``, ``outcome``, ``phase`` and ``end`` lines of a
run are claims: they can remove an answer that the process's exit status gives, and never grant one.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

__all__ = [
    "EXECUTED_STATUS", "CAUGHT_STATUS", "FAILURE_WORDS", "MAX_SEALED_TESTS", "NOT_EXECUTED_STATUS",
    "NO_EVIDENCE_STATUS", "OUTCOMES", "PHASES", "failed_node_ids", "JudgeItem", "JudgeRecord", "Seal", "arm_floor",
    "arm_selection", "compare_collection", "node_file", "parse_judge_record", "per_id_answer",
    "recheck_seal", "run_fault", "seal_fault", "selected_node_ids",
]

MAX_SEALED_TESTS = 40
OUTCOMES = ("passed", "failed", "skipped", "not run", "error")  # the judge's own words of a call
FAILURE_WORDS = ("failed", "error", "not run")  # a call that did not pass, in a shared run a failure
PHASES = ("setup", "teardown")
EXECUTED_STATUS = 0  # the exit status of a one-id run that passed
CAUGHT_STATUS = 1  # ... that failed
NOT_EXECUTED_STATUS = 97  # ... that ended without one passed call (the status of judge_plugin.py)
NO_EVIDENCE_STATUS = 98  # ... whose status and the judge's own words disagree (judge_plugin.py)


@dataclass(frozen=True)
class JudgeItem:
    node_id: str
    file: str
    line: int
    given: bool
    selected: bool
    location_agrees: bool


@dataclass(frozen=True)
class JudgeRecord:
    complete: bool  # start line, plugin path as expected, closing "collected" line, readable lines
    items: tuple[JudgeItem, ...] = ()  # selected and deselected, in collection order
    errors: tuple[str, ...] = ()  # node ids of collect-error lines
    started: tuple[str, ...] = ()  # node ids of started lines, in order
    exit_code: int | None = None
    ended: tuple[int, ...] = ()  # exit statuses of the end lines (a claim)
    outcomes: tuple[tuple[str, str], ...] = ()  # (node id, the judge's own word of the call), in order
    phase_errors: tuple[tuple[str, str], ...] = ()  # (setup | teardown, node id) that raised, in order
    # the fault that the end line names: a shared run whose hooks, marks, tracer or items changed after
    # its collection (fix round 2; a claim, so it only removes)
    fault: str = ""


@dataclass(frozen=True)
class Seal:
    items: tuple[JudgeItem, ...]  # the agreed items of the New_Test_Files, collection order


def node_file(node_id: str) -> str:
    """The file part of a node id: the text before the first ``::``, ``\\`` read as ``/``."""
    return str(node_id).split("::", 1)[0].replace("\\", "/")


def _base_id(node_id: str) -> str:
    return str(node_id).split("[", 1)[0]


def _norm_path(path: object) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _item_from(row: Mapping[str, object], selected: bool) -> tuple[JudgeItem, int] | None:
    node_id, file, line = row.get("nodeid"), row.get("file"), row.get("line")
    given, agrees, pos = row.get("given"), row.get("location_agrees"), row.get("pos")
    if not (isinstance(node_id, str) and node_id and isinstance(file, str) and _is_int(line)
            and isinstance(given, bool) and isinstance(agrees, bool) and _is_int(pos)):
        return None
    return JudgeItem(node_id, file, int(line), given, selected, agrees), int(pos)  # type: ignore[arg-type]


def parse_judge_record(text: str, expected_plugin: str, exit_code: int | None) -> JudgeRecord:
    """Read the lines of a judge record. Total: it never raises.

    The record is ``complete`` only when every line is readable, the first line is the one
    ``start`` line and names ``expected_plugin`` as the plugin path, and the closing ``collected``
    line came once, after every ``item`` line, with the count of the ``item`` lines. No ``started``
    or ``outcome`` line comes before the ``collected`` line, at most one ``end`` line exists, and
    no line follows it. The plugin paths are compared as resolved real paths. An ``end`` line may
    name a ``fault`` (a string). An absent file (empty text), an unreadable line or any other shape
    gives ``complete`` false. ``exit_code`` is the
    process's own status, kept as given; the ``end`` line's status is only a claim (``ended``).
    """
    try:
        return _parse(text, expected_plugin, exit_code)
    except Exception:
        return JudgeRecord(False, exit_code=exit_code if _is_int(exit_code) else None)


def _parse(text: object, expected_plugin: object, exit_code: object) -> JudgeRecord:
    code = int(exit_code) if _is_int(exit_code) else None  # type: ignore[arg-type]
    if not isinstance(text, str) or not text.strip():
        return JudgeRecord(False, exit_code=code)
    ok = True
    seen_start = False
    collected: int | None = None
    selected_rows: list[tuple[int, JudgeItem]] = []
    deselected_rows: list[tuple[int, JudgeItem]] = []
    errors: list[str] = []
    started: list[str] = []
    ended: list[int] = []
    outcomes: list[tuple[str, str]] = []
    phases: list[tuple[str, str]] = []
    fault = ""
    seen_end = False
    raw = text.splitlines()
    for number, line in enumerate(raw):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            ok = False
            continue
        event = row.get("event") if isinstance(row, dict) else None
        if not isinstance(event, str):
            ok = False
            continue
        if number == 0 and event != "start":
            ok = False
        if seen_end:
            ok = False  # nothing follows the end line
        if event == "start":
            if seen_start or number != 0:
                ok = False
            seen_start = True
            plugin = row.get("plugin")
            if (not isinstance(expected_plugin, str) or not expected_plugin
                    or not isinstance(plugin, str) or _norm_path(plugin) != _norm_path(expected_plugin)):
                ok = False
        elif event in ("item", "deselected"):
            parsed = _item_from(row, event == "item")
            if parsed is None or collected is not None:
                ok = False
            elif event == "item":
                selected_rows.append((parsed[1], parsed[0]))
            else:
                deselected_rows.append((parsed[1], parsed[0]))
        elif event == "collect-error":
            node = row.get("nodeid")
            errors.append(node if isinstance(node, str) and node else "<unnamed collector>")
        elif event == "collected":
            count = row.get("count")
            if collected is not None or not _is_int(count):
                ok = False
            else:
                collected = int(count)
        elif event == "started":
            node = row.get("nodeid")
            if isinstance(node, str) and node and collected is not None:
                started.append(node)
            else:
                ok = False  # a start marker before the collection closed was not the judge's
        elif event == "outcome":
            node, outcome = row.get("nodeid"), row.get("outcome")
            if isinstance(node, str) and node and outcome in OUTCOMES and collected is not None:
                outcomes.append((node, outcome))  # type: ignore[arg-type]
            else:
                ok = False
        elif event == "phase":
            when, node = row.get("when"), row.get("nodeid")
            if when in PHASES and isinstance(node, str) and node and collected is not None:
                phases.append((when, node))  # type: ignore[arg-type]
            else:
                ok = False
        elif event == "end":
            status, named = row.get("exitstatus"), row.get("fault", "")
            if seen_end or not _is_int(status) or not isinstance(named, str):
                ok = False
            else:
                ended.append(int(status))  # type: ignore[arg-type]
                fault = named
            seen_end = True
        else:
            ok = False
    if collected is None or collected != len(selected_rows):
        ok = False
    rows = sorted([*selected_rows, *deselected_rows], key=lambda r: r[0])
    positions = [pos for pos, _ in rows]
    if len(set(positions)) != len(positions):
        ok = False  # two lines claim one place in the collection order
    return JudgeRecord(ok and seen_start, tuple(item for _, item in rows), tuple(errors),
                       tuple(started), code, tuple(ended), tuple(outcomes), tuple(phases), fault)


def selected_node_ids(text: str) -> tuple[str, ...]:
    """Node ids of the selected ``item`` lines of a record, in the order of the lines. Total.

    The plugin writes the ``item`` lines in the order of ``session.items`` after every
    ``pytest_collection_modifyitems`` hook, the order of the ``--collect-only -q`` lines, so a base
    ``conftest.py`` that reorders the items changes both alike. Used by ``gate.py`` for that
    cross-check. It does not judge the record; ``parse_judge_record`` does.
    """
    ids: list[str] = []
    try:
        for line in str(text).splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("event") == "item" and isinstance(row.get("nodeid"), str):
                ids.append(row["nodeid"])
    except Exception:
        return ()
    return tuple(ids)


def _key(item: JudgeItem) -> tuple[str, str, int, bool]:
    return item.node_id, item.file, item.line, item.given


def compare_collection(listed: Sequence[object], record: JudgeRecord,
                       new_files: Sequence[str]) -> Seal | str:
    """The identity check. A ``Seal``, or the first difference as text.

    ``listed`` holds ``ListedTest`` values (node id without parameters, file, line, given).
    The six rules of the design: (1) the record is complete, the collect process exited with
    status 0 and no ``collect-error`` line exists anywhere in the tree; (2) no node id appears
    twice; (3) each item of a New_Test_File equals exactly one ``ListedTest`` on node id, file,
    line and ``given``, is selected, and pytest's own location agrees; (4) each ``ListedTest``
    has an item; (5) no item has a file other than the file its node id names; (6) the new files
    hold at most ``MAX_SEALED_TESTS`` items.
    """
    try:
        return _compare(listed, record, new_files)
    except Exception as exc:  # total: a failure to compare is a refusal
        return f"collection could not be compared: {type(exc).__name__}"


def _compare(listed: Sequence[object], record: JudgeRecord, new_files: Sequence[str]) -> Seal | str:
    if record.errors:
        return f"collection failed: {record.errors[0]}"
    if not record.complete:
        return "collection record not available"
    if record.exit_code != 0:
        return (f"the collect process exited with status {record.exit_code}"
                if record.exit_code is not None else "the collect process did not finish")
    seen: set[str] = set()
    for item in record.items:
        if item.node_id in seen:
            return f"node id appears twice: {item.node_id}"
        seen.add(item.node_id)
    for item in record.items:
        if item.file != node_file(item.node_id):
            return (f"{item.node_id}: defined in {item.file}, not in the file its node id names")
    files = {str(f).replace("\\", "/") for f in new_files}
    by_id: dict[str, object] = {}
    for test in listed:
        node = getattr(test, "node_id")
        if node in by_id:
            return f"listed twice: {node}"
        by_id[node] = test
    mine = [item for item in record.items if node_file(item.node_id) in files]
    matched: set[str] = set()
    for item in mine:
        base = _base_id(item.node_id)
        test = by_id.get(base)
        if test is None:
            return f"{item.node_id}: collected but not listed"
        for name, got, want in (("file", item.file, getattr(test, "file")),
                                ("line", item.line, getattr(test, "line")),
                                ("given", item.given, getattr(test, "given"))):
            if got != want:
                return f"{item.node_id}: {name} is {got!r} in the collection and {want!r} in the listing"
        if not item.location_agrees:
            return f"{item.node_id}: pytest's location differs from the code object"
        if not item.selected:
            return f"{item.node_id}: collected but deselected"
        matched.add(base)
    for node in by_id:
        if node not in matched:
            return f"{node}: listed but not collected"
    if len(mine) > MAX_SEALED_TESTS:
        return f"{len(mine)} tests in the new files, more than {MAX_SEALED_TESTS}"
    return Seal(tuple(mine))


def arm_selection(seal: Seal, arm: str) -> tuple[JudgeItem, ...]:
    """The sealed items that ``arm`` selects: ``full`` all, ``examples`` those with ``given`` false."""
    if arm == "full":
        return tuple(seal.items)
    if arm == "examples":
        return tuple(item for item in seal.items if not item.given)
    return ()


def _seal_files(seal: Seal) -> set[str]:
    return {node_file(item.node_id) for item in seal.items}


def seal_fault(seal: Seal, arm: str, record: JudgeRecord) -> str:
    """``""`` when the new-file items of ``record`` are exactly the seal as ``arm`` selects it."""
    files = _seal_files(seal)
    got = [item for item in record.items if node_file(item.node_id) in files]
    want = [(*_key(item), item.selected if arm == "full" else not item.given) for item in seal.items]
    if arm not in ("full", "examples"):
        return f"unknown arm {arm!r}"
    for index in range(max(len(got), len(want))):
        have = (*_key(got[index]), got[index].selected) if index < len(got) else None
        need = want[index] if index < len(want) else None
        if have != need:
            shown = (got[index].node_id if index < len(got) else want[index][0])
            return shown
    for item in got:
        if not item.location_agrees:
            return item.node_id
    return ""


def recheck_seal(seal: Seal, arm: str, record: JudgeRecord, base: JudgeRecord) -> str:
    """``""`` or the fault. Run on the collect phase of every Gate_Run that holds the Proposed_Diff.

    ``base`` is the collect-phase record of the stripped baseline run of the same arm and seed.
    The record must be complete, free of collect errors and of repeated node ids; the items of the
    New_Test_Files must equal the seal for the arm's selection (same node ids in the same order,
    same file, line and ``given``); the items outside them must equal the base's, with the same
    node ids, files, lines, ``given`` and selection.
    """
    try:
        if not record.complete or not base.complete or base.exit_code != 0:
            return "collection record not available"
        if record.exit_code != 0:
            return f"seal broken: the collect process exited with status {record.exit_code}"
        if record.errors:
            return f"seal broken: collection failed: {record.errors[0]}"
        ids = [item.node_id for item in record.items]
        if len(set(ids)) != len(ids):
            repeated = next(i for i in ids if ids.count(i) > 1)
            return f"seal broken: node id appears twice: {repeated}"
        fault = seal_fault(seal, arm, record)
        if fault:
            return f"seal broken: {fault}"
        files = _seal_files(seal)
        outside = [(*_key(i), i.selected) for i in record.items if node_file(i.node_id) not in files]
        before = [(*_key(i), i.selected) for i in base.items if node_file(i.node_id) not in files]
        for index in range(max(len(outside), len(before))):
            have = outside[index] if index < len(outside) else None
            need = before[index] if index < len(before) else None
            if have != need:
                first = have if have is not None else need
                return f"collection differs from the base outside the new tests: {first[0]}"  # type: ignore[index]
        return ""
    except Exception as exc:  # total: a failure to compare is a fault, never a pass
        return f"seal broken: re-check failed: {type(exc).__name__}"


def per_id_answer(node_id: str, seal: Seal, collect: JudgeRecord,
                  run: JudgeRecord) -> tuple[str, str]:
    """``(answer, detail)`` of one per-id Gate_Run: ``executed``, ``not executed``, ``caught`` or
    ``no evidence``. Total. The answer is the process's OS exit status (``run.exit_code``) read with
    the collect record of that run (design H14, (2)):

    * the collect record must be complete, free of collect errors, exited with status 0, and hold
      exactly one item: that sealed id, selected, with the sealed file, line and ``given`` and with
      ``location_agrees`` (a duplicate selection or any other item is ``no evidence``);
    * the run record must be complete, free of collect errors, hold the collect phase's items, and
      close with one ``end`` line that repeats the status (a process that a body ended itself, with
      ``os._exit`` or an ``atexit`` handler, has none);
    * status 0 is ``executed`` and needs exactly one ``started`` line for the id, exactly one
      ``outcome`` line ``passed`` for it and no setup or teardown error; status 1 is ``caught`` and
      needs one ``started`` line and one ``outcome`` line ``failed``; status 97 is ``not executed``
      when no call started (a setup skip), or one call of the id started and its word is ``skipped``,
      ``not run`` or ``failed`` (the plugin's 0 to 97 rule), or it is ``passed`` next to a setup or
      teardown error; any other status, or none (a timeout), and every other shape is ``no
      evidence``.

    The ``outcome`` word is the plugin's own (from its wrapper of the call and ``sys.monitoring``,
    never from a report), and the bootstrapper sets the status from those words after ``pytest.main``
    returned (fix round 1). Both are still written in the test process: they can only remove an
    answer that the status gives, a body that forges lines and exits 0 is the trivially passing test
    of the design, and a body that exits early leaves no ``end`` line and reads ``no evidence``.
    """
    try:
        return _per_id(node_id, seal, collect, run)
    except Exception as exc:
        return "no evidence", f"answer could not be read: {type(exc).__name__}"


def _per_id(node_id: str, seal: Seal, collect: JudgeRecord, run: JudgeRecord) -> tuple[str, str]:
    sealed = [item for item in seal.items if item.node_id == node_id]
    if len(sealed) != 1:
        return "no evidence", f"{node_id} is not a sealed id"
    if not collect.complete or collect.errors or not run.complete or run.errors:
        return "no evidence", "a judge record is incomplete"
    if collect.exit_code != 0:
        return "no evidence", f"collect process status {collect.exit_code}"
    ids = [item.node_id for item in collect.items if item.selected]
    if ids != [node_id] or len(collect.items) != 1:
        return "no evidence", ("collection is not exactly the sealed id: "
                               + (", ".join(i.node_id for i in collect.items) if collect.items
                                  else "nothing collected"))
    got, want = collect.items[0], sealed[0]
    if _key(got) != _key(want) or not got.location_agrees:
        return "no evidence", "the collected item is not the sealed item"
    if tuple(run.items) != tuple(collect.items):
        return "no evidence", "the run phase collected differently from the collect phase"
    code = run.exit_code
    if not _is_int(code):
        return "no evidence", "the run process did not finish"
    if tuple(run.ended) != (code,):
        return "no evidence", "the run record does not close with the exit status"
    started, outcomes, phases = list(run.started), list(run.outcomes), list(run.phase_errors)
    if any(node != node_id for node in started) or any(node != node_id for node, _ in outcomes) or any(
            node != node_id for _, node in phases):
        return "no evidence", "lines of another id: " + ", ".join(started)
    if code == NOT_EXECUTED_STATUS:
        if not started and not outcomes:
            return "not executed", f"exit status {code}"
        if started == [node_id] and len(outcomes) == 1:
            word = outcomes[0][1]
            if word in ("skipped", "not run", "failed") or (word == "passed" and phases):
                return "not executed", f"exit status {code}: {word}"
        return "no evidence", (f"exit status {code} but the outcome lines say "
                               + (", ".join(o for _, o in outcomes) or "nothing"))
    if code not in (EXECUTED_STATUS, CAUGHT_STATUS):
        return "no evidence", f"exit status {code}"
    word = "passed" if code == EXECUTED_STATUS else "failed"
    answer = "executed" if code == EXECUTED_STATUS else "caught"
    if started != [node_id]:
        return "no evidence", ("no start marker for the id: the body did not start" if not started
                               else "start markers: " + ", ".join(started))
    if outcomes != [(node_id, word)]:
        return "no evidence", (f"exit status {code} but the outcome lines say "
                               + (", ".join(o for _, o in outcomes) or "nothing"))
    if code == EXECUTED_STATUS and phases:
        return "no evidence", "exit status 0 but a setup or teardown raised"
    return answer, ""


def failed_node_ids(run: JudgeRecord) -> tuple[str, ...]:
    """The node ids that failed by the judge's own record of a run phase, in first-seen order: a call
    whose word is ``failed``, ``error`` or ``not run``, and a setup or teardown that raised (BLOCKER-2).
    """
    out: list[str] = []
    events = [node for node, word in run.outcomes if word in FAILURE_WORDS]
    events += [node for _when, node in run.phase_errors]
    for node in events:
        if node not in out:
            out.append(node)
    return tuple(out)


def run_fault(collect: JudgeRecord, run: JudgeRecord, executed: int, exit_code: int | None) -> str:
    """``""`` or the fault of the run-phase cross-check of one Gate_Run. Total.

    ``"collection record not available"`` when a record is missing or incomplete, else
    ``"result cross-check failed: <what>"`` unless all of these hold: the collect process exited with
    status 0 and has no collect error; the run phase has no collect error and collected exactly the
    collect phase's items (so every item came before the first start marker); every start marker
    names a selected item, at most once; each start marker has exactly one ``outcome`` line, in the
    same order, and no outcome line is without one (a body that left through ``pytest.exit`` has
    none); the number of calls whose word is not ``skipped``, plus the setups that raised before a
    call, equals ``executed`` (the junit count, which leaves skipped tests out); the exit status
    agrees with the judge's own words (0: no failed call and no setup or teardown error; 1: at least
    one); and the record closes with the ``end`` line whose status is ``exit_code``. A junit file or
    summary line rewritten by a test body after the markers were written therefore cannot raise the
    executed count or invent a run, and ``session.testsfailed = 0`` cannot hide a failure.
    """
    try:
        if not (isinstance(collect, JudgeRecord) and isinstance(run, JudgeRecord)
                and collect.complete and run.complete):
            return "collection record not available"
        if collect.exit_code != 0 or collect.errors:
            return "result cross-check failed: the collect phase did not exit with status 0 cleanly"
        if run.errors:
            return f"result cross-check failed: the run phase had a collection error: {run.errors[0]}"
        if tuple(run.items) != tuple(collect.items):
            return "result cross-check failed: the run phase collected differently from the collect phase"
        selected = {item.node_id for item in collect.items if item.selected}
        if len(set(run.started)) != len(run.started) or not set(run.started) <= selected:
            return "result cross-check failed: a start marker is repeated or names no selected item"
        if [node for node, _ in run.outcomes] != list(run.started):
            return "result cross-check failed: the outcome lines do not match the start markers"
        if not {node for _when, node in run.phase_errors} <= selected:
            return "result cross-check failed: a setup or teardown line names no selected item"
        ran = sum(1 for _, word in run.outcomes if word != "skipped")
        ran += sum(1 for when, node in run.phase_errors if when == "setup" and node not in run.started)
        if not _is_int(executed) or ran != executed:
            return f"result cross-check failed: {ran} executed calls and {executed} executed tests"
        if not _is_int(exit_code) or tuple(run.ended) != (exit_code,):
            return "result cross-check failed: the run record does not close with the exit status"
        failed = bool(failed_node_ids(run))
        if (exit_code == 0 and failed) or (exit_code == 1 and not failed):
            return (f"result cross-check failed: exit status {exit_code} and "
                    f"{'failed' if failed else 'no failed'} calls in the judge record")
        return ""
    except Exception as exc:  # total: a failure to check is a fault, never a pass
        return f"result cross-check failed: {type(exc).__name__}"


def arm_floor(seal: Seal) -> Mapping[str, str]:
    """``{"full": "above", "examples": "above" | "equal"}`` (H5).

    ``examples`` is ``above`` when some sealed item has ``given`` false (it runs in both arms),
    else ``equal``.
    """
    plain = any(not item.given for item in seal.items)
    return {"full": "above", "examples": "above" if plain else "equal"}
