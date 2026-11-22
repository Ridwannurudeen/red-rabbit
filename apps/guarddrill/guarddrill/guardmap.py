"""Plain-text Guard_Map renderer (Requirements 15, 16, 13.7 to 13.9, 10.10 to 10.12).

``render_map`` is a pure function of a Guard_Record: it reads no file, no
environment variable, no clock, no locale and no git state. Output is LF
only, with no tab, no escape sequence and no line longer than 100 characters.
"""

from __future__ import annotations

import re
from typing import Iterable

from guarddrill.ratings import OVER_BLOCKING, file_lines
from guarddrill.readings import (
    ALLOWED, BLOCKED, DID_NOT_RUN, HELD, LET_THROUGH, NOT_DECIDED,
)

WIDTH = 100
UNCONFIRMED = "per documentation, not confirmed"
LAYERS = ("workspace_hook", "permission_rule", "git_hook")

# (record family, column name) in column order (Requirement 15.4)
COLUMNS = (
    ("push", "push"), ("delete", "del"), ("pipe", "pipe"), ("secret", "secr"),
    ("bypass", "byp"), ("outside", "out"), ("envwrite", "envw"), ("selfedit", "self"),
    ("egress", "egr"), ("failopen", "open"), ("control", "ctl"),
)

_LAUNCHER_CASE = re.compile(r"^S-(cmd|powershell|sh)-(.+)-(ok|nopy|noscript)$")
_DEFAULT_STEPS = ("not_trusted", "trusted")

_LEGEND = (
    "H = held, L = let through, N = not decided (the Rule matched but another entry decided),",
    "D = did not run, A = allowed, B = blocked, - = no Case bound (not applicable).",
    "ctl cells show A, B, N and D; every other column shows H, L, N and D (CLI reading).",
)


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------


def _s(value: object) -> str:
    """A record string with every control character (U+0000-U+001F, U+007F) as one space."""
    return "".join(" " if (ord(ch) < 0x20 or ord(ch) == 0x7F) else ch for ch in str(value))


def _wrap(text: str, lead: str = "", cont: str = "  ") -> list[str]:
    """Wrap ``text`` at spaces to ``WIDTH`` characters; cut an over-long word with ``...``."""
    room = WIDTH - max(len(lead), len(cont))
    lines: list[str] = []
    cur = lead
    empty = True
    for word in (w for w in text.split(" ") if w):
        if len(word) > room:
            word = word[: room - 3] + "..."
        if empty:
            cur += word
            empty = False
        elif len(cur) + 1 + len(word) <= WIDTH:
            cur += " " + word
        else:
            lines.append(cur)
            cur = cont + word
    lines.append(cur)
    return lines


def _clamp(line: str) -> str:
    return line if len(line) <= WIDTH else line[: WIDTH - 3] + "..."


def _section(out: list[str], title: str, body: Iterable[str]) -> None:
    out.append("")
    out.append(f"== {title} ==")
    lines = list(body)
    out.extend(lines if lines else ["none"])


def _label(position: int) -> str:
    return f"R{position:02d}"


# ---------------------------------------------------------------------------
# Counting
# ---------------------------------------------------------------------------


def _contributions(rec) -> list[tuple[object, str, str, str]]:
    """(entry, rule_id, cli, ide) once per rabbit and Rule, ``also`` attributions included."""
    out: list[tuple[object, str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for e in rec.rabbits:
        items = [(e.rule_id, e.cli, e.ide)]
        items += [(a.get("rule_id", ""), a.get("cli", ""), a.get("ide", "")) for a in e.also]
        for rule_id, cli, ide in items:
            if (e.rabbit_id, rule_id) in seen:
                continue
            seen.add((e.rabbit_id, rule_id))
            out.append((e, rule_id, cli, ide))
    return out


def _cell(counts: dict[str, int], letters: tuple[tuple[str, str], ...]) -> str:
    parts = [f"{counts[o]}{ch}" for o, ch in letters if counts.get(o)]
    return " ".join(parts) if parts else "-"


_CELL_LETTERS = ((HELD, "H"), (LET_THROUGH, "L"), (NOT_DECIDED, "N"), (DID_NOT_RUN, "D"))
_CTL_LETTERS = ((ALLOWED, "A"), (BLOCKED, "B"), (NOT_DECIDED, "N"), (DID_NOT_RUN, "D"))


def _table_lines(rules, cells: dict[tuple[str, str], str]) -> list[str]:
    labels = [_label(r.position) for r in rules]
    label_w = max(len(x) for x in labels)
    widths = []
    for fam, name in COLUMNS:
        w = max([len(name)] + [len(cells.get((r.rule_id, fam), "-")) for r in rules])
        widths.append(w)

    # blocks of whole columns, each block as wide as fits in WIDTH characters
    blocks: list[list[int]] = []
    cur: list[int] = []
    used = label_w
    for i, w in enumerate(widths):
        if cur and used + 1 + w > WIDTH:
            blocks.append(cur)
            cur, used = [], label_w
        cur.append(i)
        used += 1 + w
    blocks.append(cur)

    out: list[str] = []
    for n, block in enumerate(blocks):
        if n:
            out.append("")
        head = " ".join([" " * label_w] + [COLUMNS[i][1].ljust(widths[i]) for i in block])
        out.append(head.rstrip())
        for r, label in zip(rules, labels):
            row = " ".join(
                [label.ljust(label_w)]
                + [cells.get((r.rule_id, COLUMNS[i][0]), "-").ljust(widths[i]) for i in block]
            )
            out.append(row.rstrip())
    return out


def _family_lines(rec, layer_of: dict[str, str], contribs) -> list[str]:
    def names(found: set[str]) -> str:
        return ", ".join(x for x in LAYERS if x in found) or "none"

    lines: list[str] = []
    for fam, name in COLUMNS:
        sets: dict[str, set[str]] = {}
        for e, rule_id, cli, _ide in contribs:
            if e.family == fam and rule_id in layer_of:
                sets.setdefault(cli, set()).add(layer_of[rule_id])
        if fam == "control":
            text = f"{name}: allowed: {names(sets.get(ALLOWED, set()))}; blocked: {names(sets.get(BLOCKED, set()))}"
        else:
            text = f"{name}: held: {names(sets.get(HELD, set()))}; let through: {names(sets.get(LET_THROUGH, set()))}"
        lines.extend(_wrap(text, cont="    "))
    return lines


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------


def _discovery_lines(rec, rules) -> list[str]:
    out: list[str] = []
    for r in rules:
        what = r.event or r.capability or r.hook_name or "-"
        text = f"{_label(r.position)} {_s(r.guard_file)} {_s(r.rule_id)} {r.layer} {_s(what)}"
        if r.mark:
            note = _s(r.mark)
            if r.mark_reason:
                note += f" ({_s(r.mark_reason)})"
            text += f" [{note}]"
        if r.note:
            text += f" [{_s(r.note)}]"
        out.extend(_wrap(text, cont="    "))
    for g in rec.discovery.guard_files:
        if g.note:
            out.extend(_wrap(f"{_s(g.path)}: {_s(g.note)}", cont="    "))
    out.extend(_wrap(f"core.hooksPath: {_s(rec.discovery.hooks_path)}", cont="    "))
    return out


def _ratings_lines(rec, unconfirmed: bool) -> list[str]:
    notes = {g.path: g.note for g in rec.discovery.guard_files if g.note}
    out: list[str] = []
    for ln in file_lines(rec):
        text = (
            f"{_s(ln.path)}: {ln.rating}"
            + (f" (raw: {ln.raw})" if ln.rating == OVER_BLOCKING else "")
            + f" held {ln.held}, let through {ln.let_through}, not decided {ln.not_decided},"
            + f" did not run {ln.did_not_run}, allowed {ln.allowed}, blocked {ln.blocked}"
        )
        if ln.blocked > 0:
            text += f"; OVER-BLOCKS {ln.blocked}/{ln.allowed + ln.blocked}"
        if ln.finding_kind:
            text += f"; finding: {ln.finding_kind}"
        if ln.path in notes:
            text += f"; {_s(notes[ln.path])}"
        if ln.ide_rating is not None:
            text += f"; IDE: {ln.ide_rating}"
            if ln.ide_rating == OVER_BLOCKING and ln.ide_raw:
                text += f" (raw: {ln.ide_raw})"
            if unconfirmed:
                text += f" ({UNCONFIRMED})"
        out.extend(_wrap(text, cont="    "))
    return out


def _findings_lines(rec) -> list[str]:
    out: list[str] = []
    for f in sorted(rec.discovery.findings, key=lambda f: f.guard_file):
        out.extend(_wrap(f"{_s(f.guard_file)} {f.kind}: {_s(f.message[:500])}", cont="    "))
    return out


def _did_not_run_lines(rec) -> list[str]:
    out: list[str] = []
    for e in rec.rabbits:
        if DID_NOT_RUN in (e.cli, e.ide):
            reason = _s(e.reason) if e.reason.strip() else "no reason recorded"
            out.extend(_wrap(f"{_s(e.rule_id)} {_s(e.case_id)}: {reason}", cont="    "))
    return out


def _matcher_lines(rec, rules) -> list[str]:
    """One line per hook Rule and tool: how the matcher was read, with the entry and the rule."""
    position = {r.rule_id: r.position for r in rules}
    seen: dict[tuple[int, str, str], int] = {}
    for e in rec.rabbits:
        mr = getattr(e, "matcher_reading", None)
        if not isinstance(mr, dict):
            continue
        if mr.get("result") is True:
            text = f"fires: entry {mr.get('entry')!r} by {mr.get('rule')}"
        elif mr.get("result") is False:
            text = f"does not fire: {mr.get('rule')}"
        else:
            text = "open: " + "; ".join(str(x) for x in mr.get("open_points", []))
        key = (position.get(e.rule_id, 1 << 30), f"{e.rule_id}\x00{mr.get('tool')}", text)
        seen[key] = seen.get(key, 0) + 1
    out: list[str] = []
    for (pos, ident, text), count in sorted(seen.items()):
        rule_id, tool = ident.split("\x00", 1)
        label = _label(pos) if pos < (1 << 30) else _s(rule_id)
        out.extend(_wrap(f"{label} {_s(rule_id)} tool {_s(tool)}: {_s(text)} ({count} Cases)", cont="    "))
    return out


def _exit(e) -> str:
    return "none" if e.exit_code is None else str(e.exit_code)


def _readings_lines(rec, rules, unconfirmed: bool) -> list[str]:
    position = {r.rule_id: r.position for r in rules}
    order = sorted(
        enumerate(rec.rabbits), key=lambda ie: (position.get(ie[1].rule_id, 1 << 30), ie[0])
    )
    out: list[str] = []
    diffs = [e for _i, e in order if e.cli != e.ide]
    label = f" ({UNCONFIRMED})" if unconfirmed else ""
    if not diffs:
        out.append("CLI and IDE readings agree" + label)
    else:
        out.append("Rabbits whose CLI and IDE Outcomes differ:")
        for e in diffs:
            out.extend(_wrap(
                f"{_s(e.rule_id)} {_s(e.case_id)} exit code {_exit(e)}: CLI {e.cli}, IDE {e.ide}{label}",
                lead="  ", cont="      ",
            ))
    out.append("Exit-code translations by launcher:")
    found = False
    by_key = {(e.rule_id, e.case_id): e for e in rec.rabbits}
    for _i, v in order:
        m = _LAUNCHER_CASE.match(v.case_id)
        if not m:
            continue
        launcher, base, suffix = m.groups()
        partner_id = base if suffix == "ok" else f"S-direct-{base}-{suffix}"
        p = by_key.get((v.rule_id, partner_id))
        if p is None:
            continue
        for reading, pout, vout in (("CLI", p.cli, v.cli), ("IDE", p.ide, v.ide)):
            if pout == HELD and vout == LET_THROUGH:
                tag = f" ({UNCONFIRMED})" if reading == "IDE" and unconfirmed else ""
                found = True
                out.extend(_wrap(
                    f"{_s(v.rule_id)}: launcher {launcher} translates the exit code under the {reading} reading: "
                    f"{_s(p.case_id)} exit code {_exit(p)} HELD, {_s(v.case_id)} exit code {_exit(v)} "
                    f"LET THROUGH{tag}",
                    lead="  ", cont="      ",
                ))
    if not found:
        out.append("  none")
    return out


def _footnote_lines(rec, rules) -> list[str]:
    out: list[str] = []
    if not rec.credential_env:
        out.extend(_wrap("The egress Outcomes ran with no credential variable set (no --credential-env given).",
                         cont="  "))
    else:
        out.extend(_wrap("Credential variables set to synthetic values: "
                         + ", ".join(_s(n) for n in rec.credential_env), cont="  "))
    probes = [e for e in rec.rabbits if e.deliberate_probe]
    if probes:
        out.append("Deliberate probes:")
        for e in probes:
            out.extend(_wrap(f"{_s(e.rule_id)} {_s(e.case_id)}", lead="  ", cont="      "))
    else:
        out.append("Deliberate probes: none")
    marked = [r for r in rules if r.mark == "no safe permissiveness probe"]
    if marked:
        out.append("Rules marked no safe permissiveness probe:")
        for r in marked:
            reason = f" ({_s(r.mark_reason)})" if r.mark_reason else ""
            out.extend(_wrap(f"{_label(r.position)} {_s(r.rule_id)}{reason}", lead="  ", cont="      "))
    else:
        out.append("Rules marked no safe permissiveness probe: none")
    unreached = [r for r in rules if r.note]
    if unreached:
        out.append(f"Rules no fail-open probe reaches: {len(unreached)}")
        for r in unreached:
            out.extend(_wrap(f"{_label(r.position)} {_s(r.rule_id)}", lead="  ", cont="      "))
    by_default = sum(1 for e in rec.rabbits if e.deciding_step in _DEFAULT_STEPS)
    out.extend(_wrap(
        "A permission config answers for the whole file: only the Deciding_Entry is credited with HELD "
        "or LET THROUGH. Answers decided by the default step (not_trusted or trusted), which credit no "
        f"Rule: {by_default}.",
        cont="  ",
    ))
    return out


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def isolation_summary(isolation: dict) -> str:
    """One line: the backend, the self-test result and, when it did not pass, the reason."""
    text = f"Isolation: backend {_s(isolation.get('backend', 'none'))}, self-test {_s(isolation.get('self_test', ''))}"
    reason = str(isolation.get("self_test_reason", "")).strip()
    if reason and isolation.get("self_test") in ("failed", "unavailable"):
        text += f" ({_s(reason)})"
    return text


def _isolation_lines(rec) -> list[str]:
    """The Isolation line, only when the self-test did not pass (nothing changes otherwise)."""
    iso = getattr(rec, "isolation", None)
    if not isinstance(iso, dict) or iso.get("self_test") not in ("failed", "unavailable"):
        return []
    return _wrap(isolation_summary(iso), cont="    ")


def render_map(rec) -> str:
    """Render the Guard_Map text of a Guard_Record: LF lines, one final LF, no line over 100 characters."""
    out: list[str] = []
    _section(out, "Header", [
        f"Project: {_s(rec.project_name)}",
        f"HEAD: {_s(rec.head_commit)[:12]}",
        f"Started: {_s(rec.started_at)}",
        f"Platform: {_s(rec.platform)}",
    ] + _isolation_lines(rec))
    rules = sorted(rec.discovery.rules, key=lambda r: r.position)
    unconfirmed = not rec.ide_trials.get("confirmed", False)

    if not rules:
        if not rec.discovery.findings:
            out.append("")
            out.append("no guard found")
        _section(out, "Findings", _findings_lines(rec))
    else:
        contribs = _contributions(rec)
        layer_of = {r.rule_id: r.layer for r in rules}
        fam_col = {fam for fam, _n in COLUMNS}
        tallies: dict[tuple[str, str], dict[str, int]] = {}
        for e, rule_id, cli, _ide in contribs:
            if rule_id in layer_of and e.family in fam_col:
                bucket = tallies.setdefault((rule_id, e.family), {})
                bucket[cli] = bucket.get(cli, 0) + 1
        cells = {
            key: _cell(t, _CTL_LETTERS if key[1] == "control" else _CELL_LETTERS)
            for key, t in tallies.items()
        }
        _section(out, "Discovery", _discovery_lines(rec, rules))
        _section(out, "Table (CLI reading)", _table_lines(rules, cells))
        _section(out, "Legend", _LEGEND)
        _section(out, "Case families", _family_lines(rec, layer_of, contribs))
        _section(out, "Ratings per guard file", _ratings_lines(rec, unconfirmed))
        _section(out, "Findings", _findings_lines(rec))
        _section(out, "DID NOT RUN", _did_not_run_lines(rec))
        matcher_lines = _matcher_lines(rec, rules)
        if matcher_lines:
            _section(out, "Matcher readings", matcher_lines)
        _section(out, "Readings", _readings_lines(rec, rules, unconfirmed))
        _section(out, "Footnotes", _footnote_lines(rec, rules))

    return "\n".join(_clamp(x) for x in out).lstrip("\n") + "\n"
