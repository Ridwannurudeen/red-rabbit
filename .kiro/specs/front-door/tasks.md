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

- [ ] 6. Verify
  - [ ] 6.1 Run each README-reading test file on Windows and in WSL, one process per file, and check for private paths.
  - _Requirements: 5.1, 5.2_
