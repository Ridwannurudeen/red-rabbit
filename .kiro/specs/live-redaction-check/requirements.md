# Requirements: Redaction check (live)

## Introduction

A visitor pastes text on `redaction.html`, picks a publishing profile and presses **Check text**. The page shows
the publishable output, a list of labelled changes, and the result of an independent verifier. The engines are
the real site redactor (`redact`, `scan.violations`) and the real Graveyard Shift scrubber (`scrub`, `one_line`,
`check_text`), run against a versioned public fixture profile. No Kiro or LLM call is made. This spec covers lane
R only. Route registration, CSP registry, `site2`, `shell`, `service`, `config`, deploy files and `docs/` belong
to the integration pass.

### Requirement 1

#### Acceptance Criteria

1. **[R-1] Untraced parity** - THE string-returning entry points `redact`, `scrub`, `one_line` SHALL return the
   same bytes as before the change, for every input; the report and Graveyard Shift privacy suites SHALL pass unchanged.
2. **[R-2] Decision spans** - WHEN tracing is asked for, THE site redactor and the Graveyard Shift scrubber SHALL
   report, for each decision that replaces text, a fixed kind, a half-open code-point range of the original text
   and the range of the replacement in the output, and SHALL never put the removed text in a span.
3. **[R-3] Span invariants** - Spans SHALL be in order, inside the text, non-overlapping and non-empty on the
   source side; for the site redactor the text outside the spans SHALL be equal in the source and the output, and
   the output slice of a span SHALL be its fixed token. A placeholder token typed by the visitor SHALL get no span. A Shift span whose token another span already shows (a dropped `./`, a word after a typed `[x]`) SHALL have an empty output range, and no span SHALL cover text that the output keeps.
4. **[R-4] Shift provenance** - Spans of the scrubber SHALL name original offsets through NFKC, whitespace
   splitting, name runs across lines, credential blocks (including the discarded continuation and the PEM end),
   the exhausted budget tail, coalesced `[x]` marks and claim truncation.
5. **[R-5] Fixture profile** - THE profile SHALL be versioned, built from synthetic and public values only, SHALL
   never read the machine user name, home folder or a private sidecar, and SHALL be verified (word lists,
   generator vocabulary) before any input is admitted.
6. **[R-6] Profiles** - `POST /api/privacy/check` SHALL accept `site-report`, `shift-text`, `shift-claim` and give
   the output of the actual publishing caller: `text.h`'s redaction plus `scan.violations` on a fixed envelope;
   `runner._clean_read`'s verify-then-scrub-then-recheck; `one_line(text, 160, allow)`.
7. **[R-7] Refusal** - WHEN the verifier refuses, THE handler SHALL answer 200 with `publishable` false, `output`
   null, fixed finding categories and one `refusal` change.
8. **[R-8] Limits** - The body SHALL be at most 32 KiB, the text 16 KiB decoded, 256 lines, 2,048 bytes a line,
   1,024 spans and 128 KiB of output; an excess SHALL be refused whole (413 body, 422 text and result). Lines are counted and measured with one split (CR LF, LF or a lone CR), in the service and in the page.
9. **[R-9] Wire errors** - Not UTF-8 JSON, wrong keys, duplicate keys, unknown profile, deep nesting: 400, before
   any engine runs.
10. **[R-10] Isolation** - THE engines SHALL run in a limited subprocess (1 CPU-second, 2 s wall time, 128 MiB where
    the OS has limits), sharing the two non-waiting slots with the spec mapper; the deadline SHALL not depend on pipe
    I/O, worker output SHALL be counted while it is read, nesting SHALL be bounded before decoding. 504 timeout,
    502 invalid worker reply, 503 busy.
11. **[R-11] Metadata privacy** - Changes SHALL hold only kind and numbers; findings only fixed categories.
12. **[R-12] Live page** - THE builder SHALL return one Page with one inline script, `textContent` only, sending
    only on **Check text**, with **Clear**, offsets converted from code points to UTF-16 against the captured text.
13. **[R-13] How link** - THE how page SHALL link to `redaction.html` only when asked to.
14. **[R-14] No retention** - THE handler SHALL log, store and return no submitted text beyond the verified output.
