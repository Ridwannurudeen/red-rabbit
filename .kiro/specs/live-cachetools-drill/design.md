# Design: cachetools drill

## Why the verdict can be trusted

In the parser drill a visitor writes code, so the trusted grader runs outside the container and talks to the candidate through a strict wire (`.kiro/specs/live-drill/design.md`). Here the visitor sends only a proposal: a promise id, a line number, a rule name from a closed list, an integer or an operator word from a closed table, and a place index. `mutations.build_edit` turns that into bytes, and its own after-the-fact check requires the edited syntax tree to equal the pinned tree with the one intended change. `ctmutate` adds two checks: the masked trees (the function's body removed) must be equal, and the body must differ in exactly one node. The text that a proposal can place in the file is a number or a fixed operator word. So the edit is trusted code, and pytest, the observer and `grader.evaluate` may run in the same process as the edit.

The container is still used for resource isolation (a mutant can loop or allocate), with the exact flags of `runner.docker_argv`.

## Parts

| Module | Role |
|---|---|
| `livedrill/ctcontext.py` | the committed manifest (`--freeze`) and the Context_Dir (`--out`), git only |
| `livedrill/ctpin.py` | loads and re-checks a Context_Dir |
| `livedrill/ctmutate.py` | the legal proposals, the build and the single-node check, the recorded diffs |
| `livedrill/ctworker.py` | inside the container: one arm, pytest in process, `grader.Observer` with subtests folded in, `grader.evaluate` against the roster |
| `livedrill/ctrunner.py` | `CtRunner(DockerRunner)`: four arms in one slot of the shared `SlotAllocator` |
| `livedrill/ctdrill.py` | `CtService.drill(body)`: parse, build, run, shape, rate; `page_data` for the page |
| `livedrill/ctconfig.py` | limits and fixed messages |
| `redrabbit/report/ctdrillpage.py`, `ctdrillscript.py` | the page and its one script |

## Subtests

The suite uses `unittest` `subTest`. pytest 9 reports each subtest as an extra `call` report (`SubtestReport`), and a failing subtest leaves the parent's own `call` passed while the session exits 1. `grader.Observer` would mark the second `call` as a duplicate and the gate would not complete. `ctworker.CtObserver` folds the subtest reports into the parent: a failing subtest fails the parent's call.

## Random eviction

`RRCache` evicts at random. Under rabbit 2.1 the test `tests/test_rr.py::RRCacheTest::test_getsizeof_replace_grow` failed in the recorded examples arm and passed in the recorded full arm, and it failed in 13 of 30 local runs. The manifest marks it `optional` for 2.1; parity allows only that id to differ.

## Sharing with the parser drill

`runner.SlotAllocator` holds the two installation-owned names. `DockerRunner` takes an optional `allocator`; without one it builds its own, as before. `CtRunner` subclasses `DockerRunner`, so `release`, `absent`, `_reap`, `recover` and `sweep` are the same methods and the same label (`rrdrill=1`). The start-up recovery of the parser runner covers the cachetools containers. `CtService` takes the parser service's `Gate` and its `closed` event. Integration (outside this spec) builds one allocator, passes it to both runners, and registers `POST /api/drill/cachetools`.

## Answer

`gates` is the mutant phase (the same meaning as in the parser drill); `phases.clean` and `phases.mutant` hold both arms. `rating[i]` is AWAKE when the clean arm passed and the mutant arm was CAUGHT, ASLEEP when the clean arm passed and the mutant ESCAPED, and NOT RATED otherwise. An escaped mutant may be equivalent to the pin; the page says that "every test passed on the change" and nothing more.