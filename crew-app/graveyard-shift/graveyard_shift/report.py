"""Build the night report: counts, the comparison with the previous night, and failure notices."""

from __future__ import annotations

from dataclasses import dataclass

from .allow import Allow, default_allow
from .records import CAUGHT, DID_NOT_RUN, ESCAPED, GATE_ORDER, RecordView
from .verify import FAILURE_CATEGORIES, NIGHT_ID, check_data, check_label, check_text

MAX_ITEMS = 20
CLAIM_WITHHELD = "[text withheld]"
DEFAULT_LABEL = "repository"
UNKNOWN_NIGHT = "unknown"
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
    "withheld": "The report failed the privacy check, so its text was withheld. Read drill.log in the night folder.",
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


def withheld_report(label: str, night_id: str, credits_used: bool, allow: Allow | None = None) -> Report:
    """The fixed notice used when a report fails the independent check. It holds no record text."""
    allow = allow or default_allow()
    label = label if check_label(label, allow) else DEFAULT_LABEL
    night_id = night_id if NIGHT_ID.fullmatch(night_id) else UNKNOWN_NIGHT
    lines = [
        f"# Graveyard Shift: {label}, {night_title(night_id)}",
        f"NIGHT FAILED: withheld. Exit code: none. {_credits_line(credits_used)}",
        FAILURE_EXPLAIN["withheld"],
        "No counts are shown, and this night is not used as the previous night. The raw output is in the night folder, in drill.log.",
    ]
    data = {
        "status": "failed", "label": label, "night": night_id, "category": "withheld",
        "exit_code": None, "credits_used": credits_used,
    }
    return Report(text="\n".join(lines) + "\n", data=data)


def passes(report: Report, allow: Allow | None = None) -> bool:
    """True when both the text and the data of report pass the independent verifier."""
    allow = allow or default_allow()
    return not check_text(report.text, allow) and not check_data(report.data, allow)


def build_report(
    label: str,
    night_id: str,
    cur: RecordView,
    prev: RecordView | None,
    prev_night_id: str | None,
    credits_used: bool,
    duration_secs: int | None = None,
    allow: Allow | None = None,
) -> Report:
    """Build the report from validated fields. A report that fails the independent verifier is rebuilt
    with every claim withheld; one that still fails is replaced by a fixed notice."""
    allow = allow or default_allow()
    label = label if check_label(label, allow) else DEFAULT_LABEL
    night_id = night_id if isinstance(night_id, str) and NIGHT_ID.fullmatch(night_id) else UNKNOWN_NIGHT
    if prev_night_id is not None and not (isinstance(prev_night_id, str) and NIGHT_ID.fullmatch(prev_night_id)):
        prev_night_id = None
    if not (isinstance(duration_secs, int) and not isinstance(duration_secs, bool) and 0 <= duration_secs <= 10_000_000):
        duration_secs = None
    for withhold in (False, True):
        report = _build(label, night_id, cur, prev, prev_night_id, credits_used, duration_secs, withhold)
        if passes(report, allow):
            return report
    return withheld_report(label, night_id, credits_used, allow)


def _withheld_claims(rows: list[dict]) -> list[dict]:
    return [{**row, "claim": CLAIM_WITHHELD} for row in rows]


def _build(
    label: str,
    night_id: str,
    cur: RecordView,
    prev: RecordView | None,
    prev_night_id: str | None,
    credits_used: bool,
    duration_secs: int | None,
    withhold: bool,
) -> Report:
    tot = totals(cur)
    miss = got_through(cur)
    cmp_ = compare(cur, prev) if prev is not None else None
    if withhold:
        miss = _withheld_claims(miss)
        if cmp_ is not None:
            cmp_ = {**cmp_, "fell_asleep": _withheld_claims(cmp_["fell_asleep"]), "woke_up": _withheld_claims(cmp_["woke_up"])}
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
    if duration_secs is not None:
        data["duration_secs"] = duration_secs
    lines = [
        f"# Graveyard Shift: {label}, {night_title(night_id)}",
        f"Commit {cur.commit}. Gates: {', '.join(cur.gates) if cur.gates else 'none ran'}. {_credits_line(credits_used)}"
        + (f" Duration: {duration_secs} seconds." if duration_secs is not None else ""),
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
    return Report(text="\n".join(lines) + "\n", data=data)


def build_failure_report(
    label: str, night_id: str, category: str, exit_code: int | None, credits_used: bool,
    allow: Allow | None = None,
) -> Report:
    """A short notice for a night that produced no readable record. It holds no log text."""
    allow = allow or default_allow()
    label = label if check_label(label, allow) else DEFAULT_LABEL
    night_id = night_id if isinstance(night_id, str) and NIGHT_ID.fullmatch(night_id) else UNKNOWN_NIGHT
    text_cat = category if category in FAILURE_EXPLAIN and category in FAILURE_CATEGORIES else "failed"
    if not (isinstance(exit_code, int) and not isinstance(exit_code, bool) and -1_000_000 <= exit_code <= 1_000_000):
        exit_code = None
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
    report = Report(text="\n".join(lines) + "\n", data=data)
    return report if passes(report, allow) else withheld_report(label, night_id, credits_used, allow)
