# Implementation Plan

- [x] 1. Specify the development hook helper from its frozen tests
  - Write requirements.md and design.md from `skeleton/tests/test_dev_hooks.py`, the three `.kiro/hooks/dev-*.json` files and the README section "Development hooks".
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 1.5, 1.6, 2.1, 2.2, 2.3, 2.4, 2.5_

- [x] 2. Rewrite `.kiro/dev-hooks/devhooks.py` from this spec
  - Keep every public name and message the tests pin; no test file changes; `test_dev_hooks.py` passes on Windows and in WSL.
  - _Requirements: 3.1 to 3.6, 4.1 to 4.6, 5.1 to 5.4_

- [x] 3. Fix round 1 (Astra review HOOKS R1)
  - Correct requirements 3.3, 4.6 and 5.2 to the frozen behaviour (`__init__.py` selects no test file, an unexpected Stop error goes to stdout, a range covers at most 201 ids), and rewrite the helper bodies the review found copied from `e8cdb50`; no test file changes.
  - _Requirements: 3.3, 4.6, 5.2_

- [x] 4. Fix round 2 (Opus review HOOKS R2)
  - Rewrite `read_payload`, `scan_text`, `references` and `spec_links` in a new structure, checked by the deep AST comparison against `e8cdb50`; no test file changes.
  - _Requirements: 2.1, 4.1, 5.1_
