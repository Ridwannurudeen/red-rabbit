# Requirements: Map your own spec (live)

## Introduction

A visitor pastes a Kiro requirements document on `spec-map.html` and sees each promise ID beside the
source lines that produced it, with the parser's warnings. The page states one evidence claim: no gates
have run on this spec. The engine is `parse_requirements`; no Kiro or LLM call is made. This spec covers
lane M only. Route registration, CSP registry, `site2`, `shell`, `service`, `config`, deploy files and
`docs/` belong to the integration pass.

### Requirement 1

#### Acceptance Criteria

1. **[M-1] Parser parity** — WHEN a valid submission is mapped, THE specmap worker SHALL return the ordered
   `(id, source_line)` of `parse_requirements(text)` and an inclusive `end_line` that counts CR, CRLF and LF.
2. **[M-2] Input limits** — IF the body exceeds 64 KiB, or the text exceeds 32 KiB, 1,000 lines or 2,048
   bytes on a line, THEN THE handler SHALL refuse it (413 body, 422 text) before any parsing.
3. **[M-3] Wire errors** — IF the body is not UTF-8 JSON with exactly the string key `requirements`, with no
   duplicate key, THEN THE handler SHALL return 400.
4. **[M-4] Empty map** — WHEN no criterion is recognised, THE handler SHALL return 200 with the engine's warning.
5. **[M-5] Output budgets** — IF the result has more than 256 promises, 256 warnings or 128 KiB, THEN THE
   handler SHALL return 422 for the whole result.
6. **[M-6] Isolation** — THE parser SHALL run in a subprocess with 1 CPU-second, 2 s wall time and 128 MiB
   address space (where the OS supports it), reaped on timeout; a timeout is 504, an invalid worker reply 502,
   and the next request SHALL succeed.
7. **[M-7] Criteria-only projection** — `mapview.criteria_view` SHALL project a ParseResult with no gate
   columns, ratings or invented drill record.
8. **[M-8] Live page** — THE page builder SHALL return one Page with one inline script that renders every
   service string with `textContent`, shows criteria from the text captured at send time, ignores a stale
   response, and states "No gates have run on this spec."
9. **[M-9] Line link** — THE Line page SHALL link to `spec-map.html` only when asked to, so the existing
   site is unchanged until the integration pass.
10. **[M-10] Record parity** — Mapping the committed cachetools spec SHALL give lines 15, 24, 33, 42 and Sample B
    lines 23, 25, 27, 29, 31, equal to the stored records' `(id, text, source_line)`.
11. **[M-11] No retention** — THE handler SHALL log, store and return no submitted text.
