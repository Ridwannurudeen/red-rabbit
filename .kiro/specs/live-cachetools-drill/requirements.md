# Requirements Document

## Introduction

This spec adds the cachetools drill, a trusted mutation drill (lane C). A visitor picks one of the four promises of the cachetools exhibit (`apps/line/exhibit-cachetools/`), then a line of the pinned function of that promise and a rule of Red Rabbit's mutation grammar (`skeleton/redrabbit/planter/mutations.py`) with its one argument, or loads the recorded rabbit of that promise. Trusted code builds the edit. The unmodified upstream test suite runs on the clean pin and on the edit, in both arms, each in a fresh container, and the page shows each arm's verdict and the gate rating.

The visitor never sends source code. Every byte of an edit is built by the server from a rule, so no visitor-written code can exist in the edit. The upstream suite may therefore run in the same process as the edit, and its CAUGHT or ESCAPED verdict is trusted. This is what separates the cachetools drill from the parser drill (`.kiro/specs/live-drill/`), where a stranger's code runs and the grader stays outside the container.

### Background

- Upstream pin `eba200635273fe45b67e669b84cb45f995b27c24`, tree `bf6261f68aabdf19fa31ecdeef9d87bbd5d31150`, release v7.2.3 of cachetools, MIT, Copyright (c) 2014-2026 Thomas Kemmer. It is read from a local clone with git only.
- The recorded run (`results/drill-record.json`) ran 360 of 360 tests in each clean arm, and the four rabbits failed 1, 7, 1 and 6 tests in the examples arm (1, 6, 1, 6 in the full arm).
- cachetools has no Hypothesis tests, so the examples and full arms run the same suite.
- The setup commit of the record (`b1805df5`) is in no repository we hold; its two files are rebuilt from the exhibit README.

## Glossary

- **Context_Dir**: the folder that `python -m livedrill.ctcontext` builds from a clone and the committed manifest; the worker image is built from it.
- **Proposal**: `{promise, line, rule, arg, index}`. `arg` is a whole number or an operator word of the rule's table; `index` picks the place on the line.
- **Arm**: one run of the suite (`examples` or `full`) in one fresh container.
- **Phase**: `clean` (the pin) or `mutant` (the edit). A run is four arms: both phases, both arms.
- **Roster**: the 360 collected node ids; its fingerprint is the SHA-256 of the sorted ids joined by LF.

## Requirements

### Requirement 1: Offline context

#### Acceptance Criteria

1. THE committed `apps/livedrill/cachetools-context/manifest.json` SHALL bind the pin, its tree, the git blob id, size and SHA-256 of every upstream file, the spec and `pytest.ini` overlay with its bytes, the SHA-256 of the four diffs and of `rabbits.json`, the recorded failing ids, the roster count and fingerprint, and the four pinned functions.
2. WHEN the Context_Dir is built, THE builder SHALL read the clone with `git ls-tree` and `git cat-file` only and SHALL refuse any file that differs from the manifest.
3. THE context SHALL carry the upstream MIT licence byte for byte and an attribution notice, and a worker image recipe.
4. WHEN the clean pin runs, EACH arm SHALL run 360 of 360 tests whose roster fingerprint equals `f33c0a47...`, and all SHALL pass.
5. WHEN a recorded rabbit runs, EACH arm SHALL fail exactly the recorded ids, except the one id that the manifest marks optional because it depends on random eviction.

### Requirement 2: Mutation API

#### Acceptance Criteria

1. THE service SHALL list, for each promise, every `(line, rule, index)` of the grammar's behaviour rules that builds inside the body of the pinned function, with the arguments that fit.
2. WHEN a request `{promise, line, rule, arg?, index?}` arrives, THE service SHALL build the edit with `build_edit` and its after-the-fact syntax-tree check, and SHALL refuse an edit that changes anything outside the function's body or more than one node of it.
3. WHEN a request `{promise, recorded: true}` arrives, THE service SHALL apply the committed diff of that promise.
4. THE answer SHALL hold the fields of the parser drill (`ok`, `promise`, `function`, `label`, `seconds`, `layers`, `gates`), the `clean` and `mutant` phases with both arms, a rating per arm and the built diff.
5. EVERY rejection SHALL answer with a fixed message; no part of a request SHALL be echoed except the server-built diff and the checked proposal.
6. THE cachetools runner SHALL take its slot from the allocator of the parser runner, so that the two drills never run more than two containers together, and a slot whose cleanup is uncertain SHALL stay held.

### Requirement 3: The page

#### Acceptance Criteria

1. THE page `cachetools-drill.html` SHALL hold one inline script: pick a promise, click a line, pick a rule (and argument), see the diff, Run, then see the gate rating.
2. THE page SHALL work without the script as a description of the drill, and SHALL label a live answer "Live run, not a committed record".
3. THE page builder SHALL live in the skeleton and SHALL NOT import from `apps/`; it reads the page data that the app writes.

### Requirement 4: Tests

#### Acceptance Criteria

1. THE tests SHALL include unit tests, a property test that every built mutant differs from the pin in exactly one node of the chosen function, and parity with the four records.
2. Docker-backed acceptance tests SHALL skip without Docker.