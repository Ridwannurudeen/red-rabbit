"""An independent check of finished report text and report data. It fails closed.

Nothing here rewrites text. ``check_text`` answers one question: is every part of this text allowed?
It does not use the scrubber's code, only the vendored wordlist data. Text passes only when

* prose contains only the permitted ASCII characters. Generated Markdown syntax is checked separately,
* any credential cue invalidates the entire report, including everything after the cue,
* a mark sentinel such as ``[x]`` counts only as a whole word; one glued to other characters is a problem,
* it holds no absolute path, e-mail address or URL credential,
* every word is a number, a builtin, a listed word, or a name or path of the configured repository,
* it holds no denied atom and no private value (user name, home folder, repository and output paths).

``check_data`` validates the report data against a closed schema, so a field that is not in the schema,
or holds a value outside its grammar, is a problem.
"""

from __future__ import annotations

import re

from .allow import Allow, default_allow
from .words import BUILTINS, PIECES, SHORT3, is_word

NIGHT_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z")
HEX_COMMIT = re.compile(r"[0-9a-f]{4,40}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}")
ID = re.compile(r"[A-Za-z][A-Za-z0-9]{0,11}(?:[-.][A-Za-z0-9]{1,12}){0,4}")
GATES = ("examples", "full", "reviewer")
VERDICTS = ("caught", "escaped", "did_not_run")
FAILURE_CATEGORIES = (
    "input_rejected", "failed", "timeout", "containment_failed", "not_installed", "no_record",
    "bad_record", "locked", "unsafe_output", "withheld",
)
MAX_COUNT = 10_000_000
MAX_ROWS = 20

_BAD_CHAR = re.compile(r"[^A-Za-z0-9 .,:;()/'_\n-]")
_MARK_NAMES = (
    r"(?:path|secret|email|name|x|id|none|text withheld"
    r"|(?:text|report) withheld: it did not pass the privacy check)"
)
# Generated marks occupy an entire word, possibly wrapped in ordinary punctuation.
_MARKS = re.compile(r"(?<!\S)(['(),.;:]*)\[" + _MARK_NAMES + r"\](['(),.;:]*)(?!\S)")
_NAME_PART = r"([A-Z](?:[a-z]+|[A-Z]+))"
_NAME = re.compile(rf"(?<![A-Za-z0-9_]){_NAME_PART}(?=,?[ \n]+\(?{_NAME_PART}(?![A-Za-z0-9_]))")
_DRIVE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[/\\]")
_DRIVE_RELATIVE = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]:[A-Za-z0-9.]")
_HOME = re.compile(r"(?:^|/)(?:home|users)/[^/]+", re.I)
_PRIVATE_NUMBER = re.compile(
    r"(?<![0-9])(?:\(?[0-9]{3}\)?[ .-]?[0-9]{3}[ .-]?[0-9]{4}|(?:[0-9][ -]?){12,18}[0-9])(?![0-9])"
)
_MULTIWORD_CUE = re.compile(r"(?:private|api) +key")
_CUES = (
    "authoriz", "bearer", "digest", "cookie", "passw", "passphrase", "pwd", "secret", "apikey",
    "api-key", "api_key", "api key", "privatekey", "private-key", "private_key", "private key",
    "credential", "-----begin",
)
_WEAK = ("token", "auth", "key", "session", "sig", "response", "nonce", "opaque", "sid", "pass")
_URL_CREDENTIAL = re.compile(r"://[^\s/]*@")
_RUNS = re.compile(r"[a-z0-9_.-]+")
_ALNUM = re.compile(r"[A-Za-z0-9]+")
# The fixed lines of a report that carry a commit id, and the title line that carries the label.
_GATE_LIST = r"(?:examples|full|reviewer)(?:, (?:examples|full|reviewer)){0,2}"
_COMMIT_LINE = re.compile(
    rf"Commit ([0-9a-f]{{4,12}}|unknown)\. Gates: (?:{_GATE_LIST}|none ran)\. Kiro credits: "
    r"(?:none used\.|USED\. The reviewer gate ran with credit confirmation from the config\.)"
    r"(?: Duration: [0-9]{1,8} seconds\.)?"
)
_COMPARED_LINE = re.compile(
    r"Compared with (?:the previous night|unknown time|[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} UTC)"
    rf" \(commit ([0-9a-f]{{4,12}}|unknown)\): [0-9]+ rabbits paired, gates compared: (?:{_GATE_LIST}|none)\."
)
_TITLE_LINE = re.compile(
    r"\A# Graveyard Shift: ([A-Za-z0-9][A-Za-z0-9 ._-]{0,39}), "
    r"(?:[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} UTC|unknown time)$", re.M
)
_HEADING = re.compile(r"^## (?=Totals$|(?:Got through|Fell asleep|Woke up) \([0-9]+\)$)", re.M)
_NOT_INSTALLED = "python -m redrabbit could not run. Is redrabbit installed for the configured python?"
_REPORT_ID = r"(?:[a-zA-Z0-9.-]{1,40}|\[(?:id|none)\])"
_RABBIT_ID = re.compile(r"[a-z]{2}-rabbit-[0-9]{1,4}")
_CLAIM_PREFIX = re.compile(
    rf"- (?:({_REPORT_ID}) \({_REPORT_ID}\) got past {_GATE_LIST}"
    rf"(?:\. Caught by: {_GATE_LIST})?(?:\. Did not run: {_GATE_LIST})?"
    rf"|(?:examples|full|reviewer) caught ({_REPORT_ID}) \({_REPORT_ID}\) last night and now says escaped)"
)
_WOKE = re.compile(rf"- (?:examples|full|reviewer) now catches ({_REPORT_ID}) \({_REPORT_ID}\); last night: escaped\.")
_PUNCT = "'(),.;:"
_SEGMENT = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._+-]*[A-Za-z0-9])?")
MAX_SEGMENTS = 6
MAX_MIXED = 2  # runs that mix letters and digits (r1, py312) in one word
MAX_SHORTS = 2  # one- or two-letter fragments that are not words in one word
SEPARATORS = "\"' \t\n\\"


def _split_claims(text: str, allow: Allow) -> tuple[str, list[str]]:
    """Cut the quoted claim off every bullet line (``- ... ."claim"``). One pass, no backtracking: the
    claim starts at the first period, space, quote after the bullet and must end the line."""
    quoted: list[str] = []
    lines = text.split("\n")
    for k, line in enumerate(lines):
        if not line.startswith("- "):
            continue
        i = line.find('. "', 2)
        if i >= 0 and line.endswith('"') and len(line) > i + 3:
            match = _CLAIM_PREFIX.fullmatch(line, 0, i)
            if not match:
                continue
            quoted.append(line[i + 3:-1])
            lines[k] = line[: i + 2]
        else:
            match = _WOKE.fullmatch(line)
            if not match:
                continue
        start, end = match.span(match.lastindex)
        rabbit = line[start:end]
        if _RABBIT_ID.fullmatch(rabbit) and check_id(rabbit, allow):
            lines[k] = line[:start] + "[id]" + lines[k][end:]
    return "\n".join(lines), quoted


def _has_cue(low: str) -> bool:
    if any(cue in low for cue in _CUES) or _MULTIWORD_CUE.search(low) or _URL_CREDENTIAL.search(low):
        return True
    for line in low.split("\n"):
        stripped = line.strip()
        if stripped in _WEAK or stripped.startswith((":", "=")):
            return True
    if not any(w in low for w in _WEAK):
        return False
    for run in _RUNS.finditer(low):
        if not any(w in run.group() for w in _WEAK):
            continue
        j = run.end()
        while j < len(low) and low[j] in SEPARATORS:
            j += 1
        if j < len(low) and low[j] in ":=":
            return True
    return False


def _is_mixed(run: str) -> bool:
    return any(c.isdigit() for c in run) and any(c.isalpha() for c in run)


def _token_like(word: str) -> bool:
    return len(word) >= 20 or (_is_mixed(word) and (len(word) >= 8 or not (word.islower() or word.isupper())))


def _words_ok(core: str, allow: Allow, claim: bool = False) -> bool:
    """True when every alphanumeric run of one word is allowed. The limits on short fragments and on
    runs that mix letters and digits are counted over the whole word, so a chain such as ``a1b-c2d-e3f``
    is refused even though each run is short."""
    deny = allow.denied_claim if claim else allow.denied
    shorts = mixed = 0
    for run in _ALNUM.findall(core):
        if deny(run):
            return False
        if run in BUILTINS or run in allow.names:
            continue
        if run.isdigit():
            if len(run) > 5:
                return False
            continue
        if _is_mixed(run):
            mixed += 1
        for piece in PIECES.findall(run):
            low = piece.lower()
            if deny(low):
                return False
            if piece.isdigit():
                if len(piece) > 5:
                    return False
            elif low in allow.words or low in SHORT3 or is_word(low):
                continue
            elif len(piece) <= 2:
                shorts += 1
            else:
                return False
    return shorts <= MAX_SHORTS and mixed <= MAX_MIXED


def _plain_relative(core: str) -> bool:
    """True for a slash phrase or relative path that cannot start at the root: ``and/or``, ``1/2``,
    ``src/app/core.py``. Every segment must start with a letter or digit and hold only letters, digits and
    ``._+-`` and end with a letter or digit; a segment such as ``-``, ``x-``, ``server1:`` or ``root=C:``\n    makes the word a path."""
    segments = core.split("/")
    return len(segments) <= MAX_SEGMENTS and all(_SEGMENT.fullmatch(s) for s in segments)


def check_label(label: object, allow: Allow | None = None) -> bool:
    """A label is chosen by the config owner, so it needs a grammar and no private value, not a wordlist."""
    allow = allow or default_allow()
    if not isinstance(label, str) or not LABEL.fullmatch(label):
        return False
    low = label.lower()
    if _has_cue(low) or _NAME.search(label) or _PRIVATE_NUMBER.search(label) or any(p in low for p in allow.private):
        return False
    if any(_token_like(word) for word in label.split()):
        return False
    mixed = 0
    for run in _ALNUM.findall(label):
        if allow.denied(run):
            return False
        mixed += _is_mixed(run)
    return mixed <= MAX_MIXED


def check_text(text: str, allow: Allow | None = None, claim: bool = False) -> list[str]:
    """Problem kinds found in text: ``charset``, ``secret``, ``path``, ``email``, ``word``, ``private``.

    ``claim`` marks text that is itself a claim: it is held to the stricter rule for words taken from
    private paths. In a report, the quoted tail of a bullet line is checked as a claim.
    """
    allow = allow or default_allow()
    problems: set = set()
    if not isinstance(text, str):
        return ["charset"]
    title = None if claim else _TITLE_LINE.match(text)
    if title:
        if not check_label(title.group(1), allow):
            problems.add("word")
        lines = text[title.end():].split("\n", 3)
        if len(lines) > 1 and (meta := _COMMIT_LINE.fullmatch(lines[1])):
            lines[1] = lines[1][:meta.start(1)] + "unknown" + lines[1][meta.end(1):]
            if len(lines) > 2 and (compared := _COMPARED_LINE.fullmatch(lines[2])):
                lines[2] = lines[2][:compared.start(1)] + "unknown" + lines[2][compared.end(1):]
        text = _HEADING.sub("", "\n".join(lines))
        text = text.replace("\n" + _NOT_INSTALLED + "\n", "\n" + _NOT_INSTALLED[:-1] + "\n")
        if '"' in text or " now catches " in text:
            text, quoted = _split_claims(text, allow)
            for part in quoted:
                problems.update(check_text(part, allow, True))
    if any(a not in BUILTINS and b not in BUILTINS and not (title and (a, b) in (("Red", "Rabbit"), ("NIGHT", "FAILED")))
           for a, b in _NAME.findall(text)):
        problems.add("private")
    if _PRIVATE_NUMBER.search(text):
        problems.add("private")
    # Only complete generated markers are accepted. Every other bracket fails the alphabet.
    if "[" in text:
        text = _MARKS.sub(r"\1 \2", text)
    if _BAD_CHAR.search(text):
        problems.add("charset")
    if _has_cue(text.lower()) or "BEGIN" in text:
        problems.add("secret")
    flat = text.lower().replace("\\", "/")
    if any(p in flat for p in allow.private):
        problems.add("private")
    # Word checks depend only on this word and the current claim context.
    for chunk in set(text.split()):
        if ("../" in chunk or "\\" in chunk or "~" in chunk or "file:" in chunk.lower()
                or _DRIVE.search(chunk) or _DRIVE_RELATIVE.search(chunk)):
            problems.add("path")
            continue
        if _token_like(chunk):
            problems.add("word")
            continue
        core = chunk.strip(_PUNCT)
        if chunk.startswith("./"):
            core = chunk[2:].rstrip(_PUNCT)
        if not core:
            continue
        if core[0] in "/$%" or "://" in core or ("/" in core and (_HOME.search(core) or not _plain_relative(core))):
            problems.add("path")
            continue
        if "@" in core[1:]:
            problems.add("email")
            continue
        if not claim and (core in allow.paths or core in allow.names):
            continue
        if not _words_ok(core, allow, claim):
            problems.add("word")
    return sorted(problems)


def check_id(value: object, allow: Allow | None = None) -> bool:
    allow = allow or default_allow()
    if not isinstance(value, str) or len(value) > 40 or not ID.fullmatch(value):
        return False
    if _RABBIT_ID.fullmatch(value):
        return (not any(p in value for p in allow.private)
                and not any(allow.denied_claim(atom) for atom in (value, *value.split("-"))))
    return not check_text(value, allow)


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_COUNT


def _enum_list(value: object, allowed: tuple) -> bool:
    return isinstance(value, list) and len(value) <= len(allowed) and all(v in allowed for v in value) and len(set(value)) == len(value)


def _row_ok(row: object, keys: frozenset, allow: Allow) -> bool:
    if not isinstance(row, dict) or set(row) != keys:
        return False
    if not check_id(row["rabbit_id"], allow) and row["rabbit_id"] != "[id]":
        return False
    if not check_id(row["promise_id"], allow) and row["promise_id"] not in ("[id]", "[none]"):
        return False
    claim = row["claim"]
    return isinstance(claim, str) and len(claim) <= 200 and "\n" not in claim and not check_text(claim, allow, True)


_GOT_KEYS = frozenset({"rabbit_id", "promise_id", "claim", "got_past", "caught_by", "did_not_run", "got_past_all_gates"})
_MOVE_KEYS = frozenset({"rabbit_id", "promise_id", "claim", "gate", "was", "now"})
_OK_KEYS = frozenset({
    "status", "label", "night", "commit", "gates", "credits_used", "first_night", "previous_night",
    "code_changed", "totals", "got_through", "got_through_count", "fell_asleep", "fell_asleep_count",
    "woke_up", "woke_up_count", "not_compared", "not_drilled", "counted_rabbits",
})
_FAILED_KEYS = frozenset({"status", "label", "night", "category", "exit_code", "credits_used"})
_TOTAL_KEYS = frozenset({"caught", "escaped", "did_not_run", "total"})


def check_data(data: object, allow: Allow | None = None) -> list[str]:
    """Problems found in report data. The schema is closed: extra keys, wrong types and values outside
    their grammar are all problems."""
    allow = allow or default_allow()
    if not isinstance(data, dict):
        return ["schema"]
    bad: list[str] = []
    keys = set(data) - {"duration_secs"}
    status = data.get("status")
    if "duration_secs" in data and not _is_count(data["duration_secs"]):
        bad.append("duration_secs")
    if status == "ok" and keys == _OK_KEYS:
        if not check_label(data["label"], allow):
            bad.append("label")
        if not (isinstance(data["night"], str) and (NIGHT_ID.fullmatch(data["night"]) or data["night"] == "unknown")):
            bad.append("night")
        if not (isinstance(data["commit"], str) and (HEX_COMMIT.fullmatch(data["commit"]) or data["commit"] == "unknown")):
            bad.append("commit")
        if not _enum_list(data["gates"], GATES):
            bad.append("gates")
        for key in ("credits_used", "first_night", "code_changed"):
            if not isinstance(data[key], bool):
                bad.append(key)
        prev = data["previous_night"]
        if prev is not None and not (isinstance(prev, str) and NIGHT_ID.fullmatch(prev)):
            bad.append("previous_night")
        for key in ("got_through_count", "fell_asleep_count", "woke_up_count", "not_compared", "not_drilled", "counted_rabbits"):
            if not _is_count(data[key]):
                bad.append(key)
        totals = data["totals"]
        if not isinstance(totals, dict) or not all(
            g in GATES and isinstance(t, dict) and set(t) == _TOTAL_KEYS and all(_is_count(v) for v in t.values())
            for g, t in totals.items()
        ):
            bad.append("totals")
        for key, row_keys in (("got_through", _GOT_KEYS), ("fell_asleep", _MOVE_KEYS), ("woke_up", _MOVE_KEYS)):
            rows = data[key]
            if not isinstance(rows, list) or len(rows) > MAX_ROWS or not all(_row_ok(r, row_keys, allow) for r in rows):
                bad.append(key)
                continue
            for row in rows:
                if key == "got_through":
                    if not (_enum_list(row["got_past"], GATES) and _enum_list(row["caught_by"], GATES)
                            and _enum_list(row["did_not_run"], GATES) and isinstance(row["got_past_all_gates"], bool)):
                        bad.append(key)
                        break
                elif row["gate"] not in GATES or row["was"] not in VERDICTS or row["now"] not in VERDICTS:
                    bad.append(key)
                    break
    elif status == "failed" and keys == _FAILED_KEYS:
        if not check_label(data["label"], allow):
            bad.append("label")
        if not (isinstance(data["night"], str) and (NIGHT_ID.fullmatch(data["night"]) or data["night"] == "unknown")):
            bad.append("night")
        if data["category"] not in FAILURE_CATEGORIES:
            bad.append("category")
        code = data["exit_code"]
        if code is not None and not (isinstance(code, int) and not isinstance(code, bool) and -1_000_000 <= code <= 1_000_000):
            bad.append("exit_code")
        if not isinstance(data["credits_used"], bool):
            bad.append("credits_used")
    else:
        bad.append("schema")
    return bad
