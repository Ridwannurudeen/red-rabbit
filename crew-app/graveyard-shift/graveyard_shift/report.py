"""Build the night report: counts, the comparison with the previous night, and failure notices."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .records import CAUGHT, DID_NOT_RUN, ESCAPED, GATE_ORDER, RecordView
from .scrub import find_leaks, scrub

NIGHT_ID = re.compile(r"\d{8}T\d{6}Z")
MAX_ITEMS = 20
_WORDS = {CAUGHT: "caught", ESCAPED: "escaped", DID_NOT_RUN: "did not run"}
FAILURE_EXPLAIN = {
    "input_rejected": "Red Rabbit rejected the inputs (exit 2). Check the repository, spec and rabbits folder in the config.",
    "failed": "The drill stopped with an error.",
    "timeout": "The drill ran longer than timeout_secs and was stopped.",
    "containment_failed": "Red Rabbit could not install its containment in the repository, so the drill did not start. The raw output is in drill.log.",
    "not_installed": "python -m redrabbit could not run. Is redrabbit installed for the configured python?",
    "no_record": "The drill ended but wrote no drill record.",
    "bad_record": "The drill wrote a record the app could not read.",
    "locked": "Another drill is still running, so this night did not start.",
    "unsafe_output": (
        "The output folder holds a link, a junction or a hard-linked file where the app writes or reads, "
        "so the app refused to use it. Replace that entry with a plain folder or file."
    ),
}


@dataclass(frozen=True)
class Report:
    text: str
    data: dict


def night_title(night_id: str) -> str:
    """``20261125T020000Z`` becomes ``2026-11-25 02:00 UTC``. Anything else becomes ``unknown time``."""
    if not NIGHT_ID.fullmatch(night_id):
        return "unknown time"
    return f"{night_id[0:4]}-{night_id[4:6]}-{night_id[6:8]} {night_id[9:11]}:{night_id[11:13]} UTC"


def _credits_line(used: bool) -> str:
    if used:
        return "Kiro credits: USED. The reviewer gate ran with credit confirmation from the config."
    return "Kiro credits: none used."


def _items(lines: list[str]) -> list[str]:
    if len(lines) <= MAX_ITEMS:
        return lines
    return lines[:MAX_ITEMS] + [f"- and {len(lines) - MAX_ITEMS} more"]


def compare(cur: RecordView, prev: RecordView) -> dict:
    """Pair rabbits by (id, patch id) and gates that ran on both nights. Pure.

    A paired rabbit's verdict is compared only when its own gate ran on both nights: caught to
    escaped is "fell asleep", escaped to caught is "woke up". A verdict of did_not_run on either
    night is no change, and is counted in ``not_compared``.
    """
    shared_gates = [g for g in GATE_ORDER if g in cur.gates and g in prev.gates]
    prev_by_key = {r.key: r for r in prev.counted}
    fell: list[dict] = []
    woke: list[dict] = []
    not_compared = 0
    for rabbit in cur.counted:
        before = prev_by_key.get(rabbit.key)
        if before is None:
            continue
        for gate in shared_gates:
            was, now = prev.verdict(before, gate), cur.verdict(rabbit, gate)
            if DID_NOT_RUN in (was, now):
                not_compared += 1
                continue
            entry = {
                "rabbit_id": rabbit.rabbit_id, "promise_id": rabbit.promise_id,
                "claim": rabbit.claim, "gate": gate, "was": was, "now": now,
            }
            if was == CAUGHT and now == ESCAPED:
                fell.append(entry)
            elif was == ESCAPED and now == CAUGHT:
                woke.append(entry)
    return {
        "shared_gates": shared_gates,
        "paired": len([r for r in cur.counted if r.key in prev_by_key]),
        "fell_asleep": fell,
        "woke_up": woke,
        "not_compared": not_compared,
        "code_changed": cur.commit != prev.commit,
    }


def totals(cur: RecordView) -> dict:
    out = {}
    for gate in cur.gates:
        tally = {CAUGHT: 0, ESCAPED: 0, DID_NOT_RUN: 0}
        for rabbit in cur.counted:
            tally[cur.verdict(rabbit, gate)] += 1
        out[gate] = {
            "caught": tally[CAUGHT], "escaped": tally[ESCAPED],
            "did_not_run": tally[DID_NOT_RUN], "total": len(cur.counted),
        }
    return out


def got_through(cur: RecordView) -> list[dict]:
    rows = []
    for rabbit in cur.counted:
        missed = [g for g in cur.gates if cur.verdict(rabbit, g) == ESCAPED]
        if not missed:
            continue
        rows.append({
            "rabbit_id": rabbit.rabbit_id, "promise_id": rabbit.promise_id, "claim": rabbit.claim,
            "got_past": missed,
            "caught_by": [g for g in cur.gates if cur.verdict(rabbit, g) == CAUGHT],
            "did_not_run": [g for g in cur.gates if cur.verdict(rabbit, g) == DID_NOT_RUN],
            "got_past_all_gates": len(missed) == len(cur.gates),
        })
    return rows


def _finish(text: str, data: dict) -> Report:
    if find_leaks(text):
        text = "\n".join(scrub(line) for line in text.split("\n"))
    return Report(text=text, data=data)


def build_report(
    label: str,
    night_id: str,
    cur: RecordView,
    prev: RecordView | None,
    prev_night_id: str | None,
    credits_used: bool,
) -> Report:
    tot = totals(cur)
    miss = got_through(cur)
    cmp_ = compare(cur, prev) if prev is not None else None
    fell = cmp_["fell_asleep"] if cmp_ else []
    woke = cmp_["woke_up"] if cmp_ else []
    data = {
        "status": "ok",
        "label": label,
        "night": night_id,
        "commit": cur.commit,
        "gates": list(cur.gates),
        "credits_used": credits_used,
        "first_night": prev is None,
        "previous_night": prev_night_id if prev is not None else None,
        "code_changed": bool(cmp_ and cmp_["code_changed"]),
        "totals": tot,
        # The lists are bounded so report.json stays small whatever the rabbit count; the full
        # counts live alongside them, and the report text below shows every total in full.
        "got_through": miss[:MAX_ITEMS],
        "got_through_count": len(miss),
        "fell_asleep": fell[:MAX_ITEMS],
        "fell_asleep_count": len(fell),
        "woke_up": woke[:MAX_ITEMS],
        "woke_up_count": len(woke),
        "not_compared": cmp_["not_compared"] if cmp_ else 0,
        "not_drilled": cur.not_drilled,
        "counted_rabbits": len(cur.counted),
    }
    lines = [
        f"# Graveyard Shift: {label}, {night_title(night_id)}",
        f"Commit {cur.commit}. Gates: {', '.join(cur.gates) if cur.gates else 'none ran'}. {_credits_line(credits_used)}",
    ]
    if cmp_ is None:
        lines.append("First night: there is no earlier record to compare with.")
    else:
        when = night_title(prev_night_id) if prev_night_id else "the previous night"
        lines.append(
            f"Compared with {when} (commit {prev.commit}): {cmp_['paired']} rabbits paired, "
            f"gates compared: {', '.join(cmp_['shared_gates']) or 'none'}."
        )
        if cmp_["code_changed"]:
            lines.append("The code changed between the nights, so a fall can come from the code as well as from a weaker test.")

    if cmp_ is not None:
        lines.append("")
        lines.append(f"## Fell asleep ({len(cmp_['fell_asleep'])})")
        if cmp_["fell_asleep"]:
            lines.extend(_items([
                f"- {e['gate']} caught {e['rabbit_id']} ({e['promise_id']}) last night and now says "
                f"{_WORDS[e['now']]}. \"{e['claim']}\""
                for e in cmp_["fell_asleep"]
            ]))
        else:
            lines.append("None. No gate that caught a paired rabbit last night let it escape tonight.")
        if cmp_["not_compared"]:
            lines.append(
                f"Not compared: {cmp_['not_compared']} verdict(s) of paired rabbits, because the gate "
                "did not run for that rabbit on at least one of the nights."
            )
        if cmp_["woke_up"]:
            lines.append("")
            lines.append(f"## Woke up ({len(cmp_['woke_up'])})")
            lines.extend(_items([
                f"- {e['gate']} now catches {e['rabbit_id']} ({e['promise_id']}); last night: {_WORDS[e['was']]}."
                for e in cmp_["woke_up"]
            ]))

    lines.append("")
    lines.append(f"## Got through ({len(miss)})")
    if miss:
        rows = []
        for m in miss:
            tail = f" Caught by: {', '.join(m['caught_by'])}." if m["caught_by"] else ""
            tail += f" Did not run: {', '.join(m['did_not_run'])}." if m["did_not_run"] else ""
            rows.append(
                f"- {m['rabbit_id']} ({m['promise_id']}) got past {', '.join(m['got_past'])}.{tail} \"{m['claim']}\""
            )
        lines.extend(_items(rows))
    else:
        lines.append("No planted bug escaped a gate that ran.")

    lines.append("")
    lines.append("## Totals")
    if tot:
        for gate, t in tot.items():
            lines.append(
                f"- {gate}: caught {t['caught']}, escaped {t['escaped']}, did not run {t['did_not_run']} (of {t['total']})"
            )
    else:
        lines.append("- No gate produced an answer.")
    if cur.not_drilled:
        lines.append(f"{cur.not_drilled} rabbit(s) were not planted or got no answer, and are not counted.")
    lines.append("")
    lines.append("A verdict is an observation of one planted bug. A gate that did not run has proven nothing.")
    return _finish("\n".join(lines) + "\n", data)


def build_failure_report(
    label: str, night_id: str, category: str, exit_code: int | None, credits_used: bool
) -> Report:
    """A short notice for a night that produced no readable record. It holds no log text."""
    text_cat = category if category in FAILURE_EXPLAIN else "failed"
    code = "none" if exit_code is None else str(exit_code)
    where = (
        "Nothing more was stored for this night."
        if text_cat == "unsafe_output"
        else "The raw output is in the night folder, in drill.log."
    )
    lines = [
        f"# Graveyard Shift: {label}, {night_title(night_id)}",
        f"NIGHT FAILED: {text_cat}. Exit code: {code}. {_credits_line(credits_used)}",
        FAILURE_EXPLAIN[text_cat],
        f"No counts are shown, and this night is not used as the previous night. {where}",
    ]
    data = {
        "status": "failed", "label": label, "night": night_id, "category": text_cat,
        "exit_code": exit_code, "credits_used": credits_used,
    }
    return _finish("\n".join(lines) + "\n", data)
