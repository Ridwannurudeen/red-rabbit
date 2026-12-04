# Implementation Plan: live-cachetools-drill

Python 3.12, standard library, `pytest` and `hypothesis==6.150.0` only. No route registration, no change to `service.py`, `config.py`, `__main__.py`, the report cli, plan, site2, shell, livepage, layout2, `deploy/` or `docs/`: those are integration's.

## Tasks

### 1. Offline context

- [x] 1.1 `ctcontext.py`, `ctpin.py` and `apps/livedrill/cachetools-context/` (manifest, licence, notice, image recipe)
  - _Requirements: 1.1, 1.2, 1.3_
- [x] 1.2 `ctworker.py`; the clean pin runs 360/360 in both arms and the four recorded rabbits reproduce their failing ids
  - _Requirements: 1.4, 1.5_

### 2. Mutation API

- [ ] 2.1 `ctmutate.py`: legal proposals, the build, the single-node check
  - _Requirements: 2.1, 2.2, 2.3_
- [ ] 2.2 `runner.SlotAllocator`, `ctrunner.py` and `ctdrill.py` (`CtService.drill`)
  - _Requirements: 2.4, 2.5, 2.6_

### 3. The page

- [ ] 3.1 `skeleton/redrabbit/report/ctdrillpage.py` and `ctdrillscript.py`, and `page-data.json`
  - _Requirements: 3.1, 3.2, 3.3_

### 4. Tests

- [ ] 4.1 `apps/livedrill/tests/cachetoolsdrill/`: unit, property, parity, shared slots, Docker acceptance (skips without Docker)
  - _Requirements: 4.1, 4.2_