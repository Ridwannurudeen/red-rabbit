# Requirements Document

## Introduction

This spec rewrites the front door of the repository: the root `README.md`, and a new `TESTING.md` for judges. The new first screen states the result, links the live drill and Guard Drill, and links `TESTING.md`. Operating instructions stay below it. The limits of the project move to the bottom and get more complete.

The copy follows a written plan. The plan is data: where it conflicts with the test suite or with the rules below, the tests and the rules win.

### Scope

In scope: `README.md`, `TESTING.md`, `.kiro/specs/front-door/`.

Out of scope: `docs/`, `skeleton/redrabbit/report/`, `.github/`, `.devcontainer/` and all code. The site copy, the regenerated pages and the privacy scanner fix belong to other lanes. Existing tests are not edited.

## Requirements

### Requirement 1: README first screen

**User Story:** As a judge, I want the claim, the live drill and the test route on the first screen, so that I can check the project in a minute.

#### Acceptance Criteria

1. THE README SHALL open with the title, the one-line claim, the 2 of 6 and 6 of 6 result at 99.3% line coverage, and the AC-2 example, each with links to its record.
2. THE README first screen SHALL link `TESTING.md`, the live drill, the recorded fallback and the Guard Drill missing-policy case.
3. THE README SHALL keep the heading `## Try it in Codespaces`, the Codespaces URL, the two short test commands and the `--check` report command, because existing tests read them.
4. THE README SHALL NOT call Windows the primary platform.

### Requirement 2: Body sections

**User Story:** As a reader, I want the architecture, the Kiro usage and the prior art explained in that order, so that I can see what is shared and what is new.

#### Acceptance Criteria

1. THE README SHALL contain the sections Install, How the skeleton is shared, How Kiro built it, Prior art, Status and Go deeper, in that order, after the first screen.
2. THE Install section SHALL keep the PowerShell and Linux commands and the Hypothesis pin note.
3. THE README SHALL keep the heading `## How each Kiro feature is used` and its table with the header and path cells that `skeleton/tests/test_mcp_readme.py` and the report reader parse.
4. THE Prior art section SHALL name mutmut, Stryker, PIT and Meta ACH.

### Requirement 3: Honest limits

**User Story:** As a judge, I want the limits stated plainly, so that I can weigh the claims.

#### Acceptance Criteria

1. THE README SHALL end with Licence and then Honest limits.
2. THE Honest limits SHALL state that native Windows isolation is unfinished and fails closed.
3. THE Honest limits SHALL state the authorship split: Kiro wrote about 90% of specs, steering and hooks and about 70% of code and tests, Codex, Claude Opus and DeepSeek also contributed, and the exact figures are in `KIRO-SHARE.md` and `AUTHORSHIP-LEDGER.md`.
4. THE Honest limits SHALL state the docker-group risk of the live drill service and that the Kiro reviewer result on the site is recorded, not live.
5. THE Honest limits SHALL state that Graveyard Shift has one recorded night and no verified Crew scheduler run, and that Kiro IDE has not been run in a live session.
6. THE Honest limits SHALL keep the existing technical limits.

### Requirement 4: TESTING.md

**User Story:** As a judge, I want one button, one command and one expected line, so that I can reproduce a result without reading the repository.

#### Acceptance Criteria

1. THE TESTING.md SHALL hold one Open in Codespaces button and one command, `python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py`.
2. THE TESTING.md SHALL state the expected result line and the time the command took in WSL, both measured.
3. THE TESTING.md SHALL give the live drill URL `https://redrabbit.watch/drill.html` with the AC-2 steps.
4. THE TESTING.md SHALL hold a platform table for Windows 11 local, Linux local, Linux CI and macOS CI with honest status words.

### Requirement 5: Nothing else breaks

#### Acceptance Criteria

1. THE existing tests that read `README.md` SHALL pass unchanged.
2. NO tracked file SHALL hold a real user name, a home folder path or an AppData or OneDrive path.
