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
3. THE Honest limits SHALL state that Kiro and other AI tools contributed, and SHALL link the section `## Who wrote this code` (Requirement 7).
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
2. NO tracked file SHALL hold a real user name or a private folder path.

### Requirement 6: Review fix round 1

**User Story:** As a judge, I want every claim on the front door to match what ran at the merged commit, so that I do not trust a result that was not observed.

#### Acceptance Criteria

1. THE README headline SHALL say that the full parser gate caught 2 of 6 planted requirement violations with 28 tests, that the 42 tests after Kiro's 14 caught all six, and that parser line coverage stayed at 140/141 (99.3%).
2. THE README and TESTING.md SHALL state what a refused target launch produces at the merged commit, only as far as `skeleton/tests/test_gates_properties.py` proves it, and SHALL report each CI platform's last observed result or say that no rerun result is recorded.
3. THE TESTING.md SHALL say which clone to use, the WSL result, the result without usable Landlock and that a run where all 15 tests skip did not run, SHALL label the local platform results Replay, and SHALL link the committed results as the fallback.
4. THE README SHALL keep the Guard Drill isolation results apart from the Windows Hardener probe, and SHALL state which Linux isolation checks passed and which remain unverified.
5. THE Honest limits SHALL state the record, run and deadline limits that a judge needs.
6. THE README SHALL state the setup facts of the development dependencies, the hook helper and the powers, link `.kiro/specs/` without a pin, and drop the obsolete bytecode workaround and the claim that every folder has its own README.

### Requirement 7: Who wrote this code

**User Story:** As a judge, I want to know who wrote the code and how that was measured, so that I can check the Kiro share myself.

#### Acceptance Criteria

1. THE README SHALL hold a section `## Who wrote this code` right after `## How each Kiro feature is used`, of fewer than 220 words.
2. THE section SHALL give the measured Kiro share at trunk `261131d` for product code, tests, specs and overall, with the line counts given by the owner, and SHALL say that the shares will be measured again on the submitted commit.
3. THE section SHALL say in one or two sentences how the share was measured: `git blame` per tracked line, the rule that makes a commit Kiro's, and the lines left out of both sides.
4. THE section SHALL say that Kiro wrote the code, tests and specs through spec tasks, hooks and steering, that OpenAI Codex, Claude Opus and DeepSeek wrote many fix rounds and some earlier pieces, and that Kiro is rewriting that code from the specs module by module with the tests frozen. It SHALL describe code authorship only.
5. THE section SHALL say how to follow a requirement to its task, commit and code.
6. NEITHER README NOR TESTING.md SHALL claim that the project is 100% Kiro or built entirely with Kiro.

### Requirement 8: Judge path and Kiro table near the top

**User Story:** As a judge, I want the live drill, the Codespaces check and the proof of Kiro use at the top of the README, so that I do not have to hunt for them.

#### Acceptance Criteria

1. THE README SHALL hold a section `## Try it in 30 seconds` of fewer than 90 words right after the opening paragraphs, with the live drill steps for AC-2 in the words of `docs/drill.html`, the Codespaces link and the command `python -m pytest -q apps/livedrill/tests/test_livedrill_entry.py`.
2. THE sections `## How each Kiro feature is used` and `## Who wrote this code` SHALL come right after the new section, with their heading text unchanged.
3. EACH Kiro feature row that is not pending SHALL add one clause of at most 20 words, beginning with "so" or "which", that says why the feature mattered and states only facts the repository shows. The header, the columns, the row names and the row order SHALL stay as `skeleton/tests/test_mcp_readme.py` pins them.
4. THE Who wrote this code section SHALL give a rewrite commit on the branch as its example: `15e9fcd` (task 12.2, the Output_Scan rewrite).
