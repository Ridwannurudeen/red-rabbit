"""Claims of a planter session: parser, quote check and Rabbit_Ids. Pure, no file reads."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Literal

from redrabbit.parser import _CRITERION_RE
from redrabbit.planter.mutations import Proposal, proposal_fault

BUG_SHAPES: tuple[str, ...] = (
    "change_identifier_used",
    "change_numeric_literal",
    "change_boolean_literal",
    "wrong_function_name",
    "same_function_more_args",
    "same_function_less_args",
    "same_function_change_caller",
    "same_function_swap_args",
    "change_binary_operator",
    "change_unary_operator",
    "change_operand",
    "more_specific_if",
    "less_specific_if",
    "missing_raise",
    "delete_raise",
    "other",
)

SLOT_NAME_RE = r"candidate-[0-9]{1,3}"
_SLOT_RE = re.compile(SLOT_NAME_RE)
_ID_BAD_RE = re.compile(r"[^A-Za-z0-9._-]")
_SEPARATORS = ("-", "\u2013", "\u2014", ":")
_LINE_BREAK_RE = re.compile(r"\r\n|\r|\n")
_QUOTE_NOT_FOUND = "quote not found in the criterion"


@dataclass(frozen=True)
class Claim:
    candidate: str
    bug_shape: str
    shape_reason: str | None
    situation: str
    quote: str
    mutation: Proposal | None = None  # the proposed place and rule; trusted code builds the edit


@dataclass(frozen=True)
class QuoteResult:
    ok: bool
    reason: str
    span: str


def sanitize_promise_id(promise_id: str) -> str:
    return _ID_BAD_RE.sub("-", promise_id)[:80]


def _is_bound(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 999


def rabbit_id(position: int, promise_id: str, k: int) -> str:
    if not _is_bound(position) or not _is_bound(k):
        raise ValueError("position and rank must be integers from 1 to 999")
    return f"p{position}-{sanitize_promise_id(promise_id)}-r{k}"


def _single_line(value: str) -> bool:
    return (
        bool(value.strip())
        and "\r" not in value
        and "\n" not in value
        and len(value.splitlines()) == 1
    )


def parse_claims(
    data: bytes | None, mode: Literal["planter", "control"] = "planter"
) -> tuple[list[Claim], dict[str, str], str | None]:
    """Parse claims.json. Total: never raises.

    Returns (valid claims in file order, {slot name or "#<position>": fault}, whole-file fault).
    """
    if data is None:
        return [], {}, "claims.json is missing"
    try:
        text = bytes(data).decode("utf-8")
    except (UnicodeDecodeError, TypeError, ValueError):
        return [], {}, "claims.json is not UTF-8"
    try:
        doc = json.loads(text)
    except (ValueError, RecursionError):
        return [], {}, "claims.json is not JSON"
    if not isinstance(doc, dict) or not isinstance(doc.get("claims"), list):
        return [], {}, "claims.json is not an object with a claims list"

    claims: list[Claim] = []
    faults: dict[str, str] = {}
    seen: set[str] = set()
    for index, item in enumerate(doc["claims"], start=1):
        name = f"#{index}"
        if isinstance(item, dict) and isinstance(item.get("candidate"), str):
            if _SLOT_RE.fullmatch(item["candidate"]):
                name = item["candidate"]
        fault = _claim_fault(item, mode, name, seen)
        if isinstance(fault, str):
            faults.setdefault(name, fault)
            continue
        seen.add(fault.candidate)
        claims.append(fault)
    return claims, faults, None


_MUTATION_KEYS = ("path", "line", "rule", "index", "value", "to", "old", "new")


def _mutation_of(raw: object) -> Proposal | str | None:
    """The proposal of a claim: a Proposal, a fault text, or None when the claim has none."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        return "mutation is not an object"
    extra = [k for k in raw if k not in _MUTATION_KEYS]
    if extra:
        return f"unknown mutation field: {str(extra[0])[:40]}"
    for key in ("path", "rule"):
        if not isinstance(raw.get(key), str):
            return f"mutation {key} is missing or not a string"
    for key in ("to", "old", "new"):
        if key in raw and not isinstance(raw[key], str):
            return f"mutation {key} is not a string"
    for key in ("line", "index", "value"):
        if key in raw and (type(raw[key]) is not int):
            return f"mutation {key} is not an integer"
    if "line" not in raw:
        return "mutation line is missing"
    proposal = Proposal(
        raw["path"], raw["line"], raw["rule"], raw.get("index", 0), raw.get("value"),
        raw.get("to", ""), raw.get("old", ""), raw.get("new", ""),
    )
    fault = proposal_fault(proposal)
    return fault if fault is not None else proposal


def _claim_fault(item: object, mode: str, name: str, seen: set[str]) -> Claim | str:
    if not isinstance(item, dict):
        return "claim is not an object"
    candidate = item.get("candidate")
    if not isinstance(candidate, str):
        return "candidate is missing or not a string"
    if not _SLOT_RE.fullmatch(candidate):
        return "candidate is not a slot name"
    situation = item.get("situation")
    if not isinstance(situation, str):
        return "situation is missing or not a string"
    if not _single_line(situation):
        return "situation is empty or not a single line"
    if len(situation) > 200:
        return "situation is longer than 200 characters"
    if candidate in seen:
        return "second claim for the same candidate"
    mutation = _mutation_of(item.get("mutation"))
    if isinstance(mutation, str):
        return mutation
    if mode == "control":
        return Claim(candidate, "", None, situation, "", mutation)
    shape = item.get("bug_shape")
    if not isinstance(shape, str):
        return "bug_shape is missing or not a string"
    if shape not in BUG_SHAPES:
        return "unknown bug_shape"
    quote = item.get("quote")
    if not isinstance(quote, str):
        return "quote is missing or not a string"
    reason: str | None = None
    if shape == "other":
        raw = item.get("shape_reason")
        if not isinstance(raw, str):
            return "shape_reason is required for other"
        if not _single_line(raw):
            return "shape_reason is empty or not a single line"
        reason = raw
    return Claim(candidate, shape, reason, situation, quote, mutation)


def criterion_body(promise_text: str) -> tuple[str, int]:
    """The Criterion_Body of a Promise text and its offset in the text."""
    match = _CRITERION_RE.match(promise_text)
    pos = match.end() if match else 0
    if match and "**" in match.group(0):
        first_end = len(promise_text)
        brk = _LINE_BREAK_RE.search(promise_text, pos)
        if brk:
            first_end = brk.start()
        close = promise_text.find("**", pos, first_end)
        if close != -1:
            pos = close + 2
    while pos < len(promise_text) and promise_text[pos] in " \t":
        pos += 1
    if pos < len(promise_text) and promise_text[pos] in _SEPARATORS:
        pos += 1
        while pos < len(promise_text) and promise_text[pos] in " \t":
            pos += 1
    return promise_text[pos:], pos


def _normalise(text: str) -> tuple[str, list[int]]:
    """Delete backticks and asterisks, collapse whitespace, strip. Index map to ``text``."""
    chars: list[str] = []
    index: list[int] = []
    pending_space = -1
    for i, ch in enumerate(text):
        if ch in "`*":
            continue
        if ch.isspace():
            if chars and pending_space < 0:
                pending_space = i
            continue
        if pending_space >= 0:
            chars.append(" ")
            index.append(pending_space)
            pending_space = -1
        chars.append(ch)
        index.append(i)
    return "".join(chars), index


def check_quote(quote: str, promise_text: str) -> QuoteResult:
    if "\r" in quote or "\n" in quote:
        return QuoteResult(False, "quote spans more than one line", "")
    norm_quote, _ = _normalise(quote)
    if not norm_quote:
        return QuoteResult(False, "quote is empty", "")
    body, offset = criterion_body(promise_text)
    body_words = len(_normalise(body)[0].split())
    if len(norm_quote.split()) < min(3, body_words):
        return QuoteResult(False, "quote has fewer than 3 words", "")
    start = 0
    while start <= len(body):
        brk = _LINE_BREAK_RE.search(body, start)
        end = brk.start() if brk else len(body)
        norm_line, index = _normalise(body[start:end])
        found = norm_line.find(norm_quote)
        if found != -1:
            first = offset + start + index[found]
            last = offset + start + index[found + len(norm_quote) - 1]
            lo, hi = first, last + 1
            while lo > offset and promise_text[lo - 1] in "`*":
                lo -= 1
            while hi < len(promise_text) and promise_text[hi] in "`*":
                hi += 1
            return QuoteResult(True, "", promise_text[lo:hi])
        if not brk:
            break
        start = brk.end()
    return QuoteResult(False, _QUOTE_NOT_FOUND, "")
