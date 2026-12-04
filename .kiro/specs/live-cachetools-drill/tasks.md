# Implementation Plan: live-cachetools-drill

Python 3.12, standard library, `pytest` and `hypothesis==6.150.0` only. No route registration, no change to `service.py`, `config.py`, `__main__.py`, the report cli, plan, site2, shell, livepage, layout2, `deploy/` or `docs/`: those are integration's.

## Tasks

### 1. Offline context

- [x] 1.1 `ctcontext.py`, `ctpin.py` and `apps/livedrill/cachetools-context/` (manifest, licence, notice, image recipe)
  - _Requirements: 1.1, 1.2, 1.3_
- [x] 1.2 `ctworker.py`; the clean pin runs 360/360 in both arms and the four recorded rabbits reproduce their failing ids
  - _Requirements: 1.4, 1.5_

### 2. Mutation API

- [x] 2.1 `ctmutate.py`: legal proposals, the build, the single-node check
  - _Requirements: 2.1, 2.2, 2.3_
- [x] 2.2 `runner.SlotAllocator`, `ctrunner.py` and `ctdrill.py` (`CtService.drill`)
  - _Requirements: 2.4, 2.5, 2.6_

### 3. The page

- [x] 3.1 `skeleton/redrabbit/report/ctdrillpage.py` and `ctdrillscript.py`, and `page-data.json`
  - _Requirements: 3.1, 3.2, 3.3_

### 4. Tests

- [x] 4.1 `apps/livedrill/tests/cachetoolsdrill/`: unit, property, parity, shared slots, Docker acceptance (skips without Docker)
  - _Requirements: 4.1, 4.2_

### 5. Fix round 1 (review ASTRA-REVIEW-CACHE-R1)

- [x] 5.1 Pin `iniconfig==2.3.1` in the worker image; test that every wheel the installed pytest requires at startup is pinned
- [x] 5.2 `CtObserver` records every subtest report; each `info` case of the four pinned threading tests exactly once, or the arm is DID_NOT_RUN
- [x] 5.3 Record parity: `matches` only on exact per-arm equality; the reviewed flaky id of 2.1 is a "known variation" that the page shows as such
- [x] 5.4 The worker imports the edited module from the edited tree before grading; an import failure is DID_NOT_RUN, never CAUGHT
- [x] 5.5 `CtRunner`: a non-zero worker exit is DID_NOT_RUN; a clean arm is rated only with 360 selected and executed; the slot returns after an unexpected error once cleanup is confirmed
- [x] 5.6 `NOTICE.md` acknowledges the upstream excerpts of `page-data.json`
