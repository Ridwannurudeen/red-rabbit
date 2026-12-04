# Design: Break the guard (live)

## Modules

- `skeleton/redrabbit/_guard.py` (standalone, stdlib only):
  - `HostFacts`: the production path-fact provider. Every filesystem fact goes through the existing `_fs_*`
    access layer, so the access-layer test still holds. `is_nt`, `sep`, `getcwd`, `isabs`, `join`, `abspath`,
    `normcase`, `splitdrive`, `dirname`, `commonpath`, `lstat`, `stat`, `readlink`, `realpath`, `exists`,
    `isfile`, `samefile`, `guard_path`, `length_problem`, `note`, `consulted`.
  - The path helpers (`reaches_network`, `_under`, `_norm`, `_inside`, `_contained`, `_read_allowed`,
    `_protected_write`) take an optional `facts` that defaults to the host provider. Calls with the host
    provider keep their old one-argument form so existing monkeypatches still apply.
  - `_read_decide` and `_write_decide` return `(rule_id, reason)`; `_read_allowed` keeps its old contract.
  - `decide_kiro(event, live, roots, facts=None) -> Decision(code, rule_id, message, facts)`. `live` is a
    `(state, items)` pair or a function that returns one, called only after the event is validated.
  - `kiro_main` keeps heartbeat, decoding and the duplicate-key check, then prints `decision.message` and
    returns `decision.code`. The portable proof stays in `_main`.
- `skeleton/redrabbit/guardfixture.py`: the immutable fixture `guard-fixture-1` (a read-only tree of nodes), its
  digest, and `FixtureFacts`, a pure-Python provider with fixed POSIX semantics (lexical join and normalise with
  the fixture cwd, link-by-link lookup with a 40-hop limit, `realpath` as `posixpath.realpath` does for a
  missing tail, errno-faithful errors, hard-link counts and device/inode identity). It holds a step budget and a
  deadline and records each fact it is asked for. It imports no filesystem, socket or process module.
  Both the live handler and the guard page import it, so `guarddrill` never imports `livedrill`.
- `apps/livedrill/livedrill/guardlive.py`: `handle(raw_body) -> Reply`, `validate_body`, limits, depth scan before
  decoding, evidence shaping. In process; no subprocess, no pipe, so there is no pipe deadline to enforce. The
  provider's step budget and monotonic deadline bound the work independently of input size.
- `apps/guarddrill/guarddrill/report/guardsite.py`: `LIVE_NAME`, `LIVE_SCRIPT_TEMPLATE`, `live_script(cards)`,
  `challenge_cards(catalogue, before, after)`, `build_live_page(cards, ledger)`, and an opt-in `live=False` on
  `GuardPairProvider` that adds the link,
  the page and the script to `scripts()` and `pages()`.

## Decisions

- Rule ids: `event.tool_name`, `live.unreadable`, `live.empty`, `tool.denied`, `read.network`, `read.unrooted`,
  `read.path`, `read.expansion`, `read.cwd`, `read.outside`, `read.missing`, `read.allowed`, `write.path`,
  `write.expansion`, `write.device`, `write.network_raw`, `write.network_joined`, `write.cwd`, `write.outside`,
  `write.protected`, `write.allowed`, `guard.error`.
- The live state of the fixture is always "live" and cwd and roots come from the fixture; the body holds only
  `tool_name` and `tool_input`. The empty and unreadable live states are unit-tested through `decide_kiro`.
- `guard.error` returns only the exception class name to the visitor, never its message.
- The fixture digest is pinned in a test; changing the tree needs a new version.
- Windows host cannot be compared with Linux fixture semantics, so the parity property test runs on POSIX only
  and fails on a POSIX host that cannot make symlinks. It is reported as not run on Windows.

## Tests (`apps/livedrill/tests/guardlive/`)

- `test_guardlive_unit.py`: every rule id, wording, evidence, limits, wire errors, fixture graph.
- `test_guardlive_property.py`: fixture provider against `HostFacts` on test-owned trees; repeatability,
  command-text independence, termination.
- `test_guardlive_acceptance.py`: a worker process denies host I/O after start, runs every card and an edited call.
- `test_guardlive_records.py`: cards against committed blobs of the catalogue and both records.
- `test_guardlive_page.py`: page builder, script rules, card order, labels, opt-in link.
- `test_guardlive_adapter.py`: the installed hook prints the decision it exits with; fail-closed cases.
- The fixture's data (tree, examples, cards' calls) is data of the one script, so no fixture path passes through
  the page text and its Redaction.
