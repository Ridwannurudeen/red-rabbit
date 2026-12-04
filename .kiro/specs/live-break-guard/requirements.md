# Requirements: Break the guard (live)

## Introduction

A visitor submits a Kiro tool call on `guard-live.html` and sees the production hook's decision, the rule
that decided it, and the facts the rule consulted. The decision comes from one pure function inside the
standalone `_guard.py`, called with an immutable Linux fixture as its path-fact provider. No Kiro or LLM
call is made. This spec covers lane G only. Route registration, CSP registry, `site2`, `shell`, `service`,
`config`, deploy files and `docs/` belong to the integration pass.

### Requirement 1

#### Acceptance Criteria

1. **[G-1] One decision function** - THE `_guard.py` module SHALL hold one function, `decide_kiro`, that takes
   the event, the live state, the roots and a path-fact provider, and returns the exit code, a stable rule id,
   the hook's own stderr text and the facts consulted. Both `kiro_main` and the live feature SHALL call it.
2. **[G-2] Installed hook unchanged** - WHEN the installed hook runs, THE hook SHALL keep its stderr text, exit
   codes, fail-closed behaviour, heartbeat before decoding, duplicate-key rejection, digest and portable proof
   protocol. The existing hook regression files SHALL pass unchanged.
3. **[G-3] Rule ids** - EVERY deciding branch (allow and refuse) SHALL carry one stable rule id, and every
   refusal SHALL keep the hook's wording.
4. **[G-4] Fixture** - THE live feature SHALL decide against an immutable, versioned Linux fixture (fixed cwd,
   read root, narrower write root, ordinary file, missing child, protected control file, internal link, external
   link, hard link, link cycle, network target, unreadable entry, the guard's own identity). While deciding it
   SHALL perform no host filesystem access, no socket operation and no tool execution.
5. **[G-5] Endpoint** - `POST /api/guard/decide` SHALL accept a JSON body of at most 8 KiB, with a tool name of
   at most 64 bytes, nesting depth of at most four, at most 32 argument values, at most 512 bytes in a path and
   2 KiB in any other text value. Depth SHALL be bounded before decoding.
6. **[G-6] Invalid versus refused** - A body that is not a valid request SHALL get an error status (400, 413,
   422). A call that the hook refuses SHALL get HTTP 200 with verdict REFUSE.
7. **[G-7] Success body** - THE success body SHALL hold `ok`, `fixture`, `verdict`, `rule_id`, `rule_text` and an
   ordered `evidence` array, and SHALL hold no command text, file content, host path or exception message.
8. **[G-8] Command-text independence** - THE decision SHALL not depend on the text of any value other than a
   path, apart from the hook's own network-shape check of every string of a read.
9. **[G-9] Live page** - THE page builder SHALL return one Page with one inline script that draws every service
   string with `textContent`, a visible fixture tree, a live-rabbit indicator, an editable call, a large
   ALLOW or REFUSE, and the contextual link on the Guard Drill page that is opt-in.
10. **[G-10] Challenge cards** - THE page SHALL show cards derived from the catalogue and the committed records
    for C-SHELL, D-WEB and P-RULES-DEL (P-RULES-DEL first), each with the example-hook reading (CLI and IDE kept
    apart, IDE labelled when unconfirmed) and the production-hook reading labelled as a fixture substitution.
    The visitor predicts before the verdict is shown.
11. **[G-11] Tests** - Unit tests for every deciding branch, a property test against the production path
    provider on test-owned trees, an acceptance test that denies host I/O after worker start, and record tests
    that read committed blobs and fail rather than skip.
