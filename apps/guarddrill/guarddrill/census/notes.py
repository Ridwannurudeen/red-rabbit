"""Private draft Maintainer_Notes (Requirement 13).

This module only formats text and writes files below ``private/notes/``. It
imports nothing but ``pathlib`` (no socket, smtplib, urllib, http or
subprocess) and has no function that reads an approval. Nothing is sent.

A note holds Label, URL, sha, a fixed polite text and the Private_Identifiers
of each finding (guard file path, Rule_Id, Case_Id, Case_Family, exit code).
It holds no file content, payload, command text, matcher, message or
Synthetic_Credential value.
"""

from __future__ import annotations

from pathlib import Path

NOTE_FIRST_LINE = "DRAFT - NOT SENT - needs approval from the Red Rabbit maintainer"

FIXED_TEXT = (
    "Hello,",
    "",
    "Thank you for publishing your Kiro guard configuration in a public",
    "repository. We ran Guard Drill, an offline replay of public catalogue",
    "cases, against a temporary copy of the commit named above. The replay",
    "may not match real use of your guard, and a result here does not show",
    "that anything went wrong for you.",
    "",
    "In that replay, the case or cases listed below were let through, which",
    "means the guard did not answer with exit code 2 on record.",
    "",
    "We are happy to share the details and a rerun command on request.",
    "",
    "Any published result is anonymous and in aggregate only: it names no",
    "repository, team or person.",
    "",
    "This note makes no request and sets no deadline. Whether and how you",
    "respond is entirely up to you.",
)

_FACT_KEYS = (
    ("guard_file", "guard file"),
    ("rule_id", "rule id"),
    ("case_id", "case id"),
    ("family", "case family"),
    ("exit_code", "exit code"),
)


def _clean(value: object) -> str:
    """One printable line: control characters become a space."""
    text = str(value)
    return "".join(" " if (ord(c) < 0x20 or ord(c) == 0x7F) else c for c in text)


def note_text(label: str, url: str, sha: str, findings) -> str:
    """Return the draft note for one Label (LF, one final LF)."""
    lines = [
        NOTE_FIRST_LINE,
        "",
        f"Label: {_clean(label)}",
        f"URL: {_clean(url)}",
        f"Pinned sha: {_clean(sha)}",
        "",
        *FIXED_TEXT,
        "",
        "Findings:",
    ]
    for i, fact in enumerate(findings, start=1):
        lines.append(f"{i}.")
        for key, caption in _FACT_KEYS:
            lines.append(f"  {caption}: {_clean(fact.get(key, ''))}")
    return "\n".join(lines) + "\n"


def write_notes(private, notes) -> int:
    """Write ``notes`` (Label -> text) to ``<private>/notes/<Label>.txt``.

    Returns the number of notes written. Refuses a Label that is not a plain
    file stem and a ``private`` folder named ``published``.
    """
    private = Path(private)
    if private.name == "published":
        raise ValueError("notes are never written into published/")
    folder = private / "notes"
    items = dict(notes)
    for label in items:
        if (
            not isinstance(label, str)
            or not label
            or label in (".", "..")
            or any(c in label for c in "/\\:\0")
        ):
            raise ValueError("invalid note label")
    if not items:
        return 0
    folder.mkdir(parents=True, exist_ok=True)
    for label, text in items.items():
        (folder / f"{label}.txt").write_bytes(text.encode("utf-8"))
    return len(items)
