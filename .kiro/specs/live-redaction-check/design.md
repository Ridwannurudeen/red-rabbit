# Design: Redaction check (live)

## Modules

- `skeleton/redrabbit/report/redact.py`: `Span`, `redact_traced(text, privacy=None) -> (str, list[Span])`. The
  private chunk functions take an optional list of marks; with `None` they run the former code path.
- `crew-app/graveyard-shift/graveyard_shift/scrub.py`: `Change`, `Traced`, `scrub_traced`, `one_line_traced`.
  `_clean_lines` and `_word` take an optional trace. Every word keeps its origin (a per-line map from normalized
  characters to original characters; a line whose per-segment NFKC differs from the whole-line NFKC maps to the line).
- `apps/livedrill/livedrill/redactionfixture.py`: the versioned public profile as data (`VERSION`).
- `apps/livedrill/livedrill/redactioncheck.py`: validation, worker, `handle(raw_body) -> Reply`.
  Reuses the limited-subprocess supervision of `specmap` (deadline outside pipe I/O, output counted while read,
  `wire.loads_strict` before decoding) and shares its two slots.
- `skeleton/redrabbit/report/howpage2.py`: `build_redaction()`, `REDACTION_SCRIPT`, opt-in link.

## Decisions

- Kinds: site `path`, `email`, `credits`, `redacted`; shift `path`, `word`, `name`, `line`, `block`, `tail`,
  `truncation`; both `refusal`.
- Ranges are code points; the page converts to UTF-16. A refusal change covers the whole text and has no output range.
- Site profile: `using(privacy)`, `redact`, then `scan.violations` on a fixed envelope that holds the escaped fragment.
- Shift text: `check_text(text)` clean means the text passes unchanged (no span); otherwise `scrub_traced`, recheck.
- Shift claim: `one_line_traced(text, 160)`, which verifies as a claim.
- The worker runs the engines; findings are the verifier's fixed categories.
- Integration needs `crew-app/graveyard-shift` and `apps/livedrill` readable by the worker account.

## Tests (`apps/livedrill/tests/redactioncheck/`)

unit (cases of the brief, limits, wire, errors, worker faults), property (bounds, reconstruction, idempotence,
metadata), profile (against the real callers), page.
