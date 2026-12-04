# Implementation Plan: front-door

## Overview

Documentation only. Python 3.12 and the existing environment. Nothing is installed. Every task is required.

## Tasks

- [x] 1. Measure the TESTING.md facts
  - [x] 1.1 Run `python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py` in a fresh WSL clone and record the result line and the time.
  - _Requirements: 4.2_

- [x] 2. Write the README first screen and install
  - [x] 2.1 Replace the opening, add Try Line live and See Guard Drill, keep Codespaces and Install.
  - _Requirements: 1.1, 1.2, 1.3, 1.4, 2.2_

- [x] 3. Write the README body
  - [x] 3.1 Add How the skeleton is shared, How Kiro built it, Prior art, Status and Go deeper.
  - [x] 3.2 Keep the operating sections and the Kiro feature table; fix the Specs cell and the IDE and Crew rows.
  - _Requirements: 2.1, 2.3, 2.4_

- [x] 4. Write the README tail
  - [x] 4.1 Move Honest limits under Licence and add the new limits.
  - _Requirements: 3.1, 3.2, 3.3, 3.4, 3.5, 3.6_

- [x] 5. Write TESTING.md
  - [x] 5.1 Button, command, result line, time, live drill steps, platform table.
  - _Requirements: 4.1, 4.2, 4.3, 4.4_

- [x] 6. Verify
  - [x] 6.1 Run each README-reading test file on Windows and in WSL, one process per file, and check for private paths.
  - _Requirements: 5.1, 5.2_

- [ ] 7. Review fix round 1
  - [ ] 7.1 Merge the current trunk and fix the six review blockers in README.md and TESTING.md; state the refused-launch result and the CI rows as the merged commit and `skeleton/tests/test_gates_properties.py` show them.
  - [ ] 7.2 Run each README-reading test file and `test_gates_properties.py` on Windows and in WSL, one process per file, and check for private paths.
  - _Requirements: 3.6, 4.4, 5.1, 5.2, 6.1, 6.2, 6.3, 6.4, 6.5, 6.6_

- [ ] 8. Add the Who wrote this code section
  - [ ] 8.1 Add `## Who wrote this code` after the Kiro feature table with the measured share at `261131d`, the method, the authors and how to check, and link it from the Honest limits authorship line.
  - _Requirements: 3.3, 7.1, 7.2, 7.3, 7.4, 7.5, 7.6_
