# Exhibit: Red Rabbit on its own spec

This exhibit points the drill at Red Rabbit itself. The target is one of the project's own Kiro specs, `skeleton-core`, and one of its own modules, the promise parser. Six small planted changes ("rabbits"), each breaking one written acceptance criterion of that spec, are planted one at a time in a throwaway worktree. The project's own tests are the gates.

Everything here is data a reader can check: the pinned commit, the spec text, the six diffs and the commands. The exhibit holds no drill result until the Driver fills in the `Results` section at the end of this file. The only checks recorded before a drill are in `REPORT.md` of the run that wrote the exhibit, and they are not drill results.

## Pinned commit

All six rabbits apply to one commit of this repository:

```
51296d916ca671e0e1fbe711e9657ae0b956eec3
```

The drill reads `requirements.md` from the HEAD of the checkout it is given. The run below makes a throwaway checkout of this commit and adds one setup commit on top of it, which adds only `pytest.ini`. The diffs touch only `skeleton/redrabbit/parser.py`, which the setup commit does not change.

`pin.json` records the sha256 of every file the exhibit depends on at the pin: the spec, the target module, the target test files, their fixtures and the test `conftest.py`. A pin can be checked by content, not only by SHA.

**History scrub and re-pin.** The history scrub before the repository goes public rewrites commit SHAs, so this SHA will not exist afterwards. `../tests/test_exhibit_self.py` skips the checks that need the commit, with a reason, when it is missing. The Driver re-pins after the scrub:

1. Pick a commit of the scrubbed history in which every path listed in `pin.json` has the recorded content: `git show <commit>:<path>` piped to a sha256 tool gives the recorded value for each path.
2. Replace the SHA in `pin.json` and in this file, in the `Pinned commit` section and in the run commands.
3. Run `../tests/test_exhibit_self.py`. It checks each hash and applies each diff to a checkout of the new pin.

If any hash differs, the diffs were made against other content and must be made again.

## The target spec and why it was picked

Spec: `.kiro/specs/skeleton-core/requirements.md`. It has 29 acceptance criteria, `AC-1` to `AC-29`, and parses with zero warnings. The first seven, `AC-1` to `AC-7`, are the promises of the promise parser. Six of them get a rabbit. `AC-5` (both fixture formats parse) is a statement about two fixture files, not about parser behaviour that a one-line diff can break, so it gets none. The drill map will list the other 23 criteria without a rabbit.

| Measure | Value |
| --- | --- |
| Criteria in the spec | 29 |
| Criteria with a rabbit | 6 (`AC-1`, `AC-2`, `AC-3`, `AC-4`, `AC-6`, `AC-7`) |
| Module | `skeleton/redrabbit/parser.py`, 7640 bytes, 199 lines |
| Test files the gate runs | `skeleton/tests/test_parser.py` (26 example tests), `skeleton/tests/test_properties.py` (2 Hypothesis tests, selected by name) |
| Tests per gate arm | `examples`: 26. `full`: 28 |
| Measured test time | 2 to 5 seconds per arm on a clean copy of the pin (pytest run only, repeated runs on Windows 11) |

Why this target. The whole Red Rabbit suite is far larger: collecting the tree at the pin with the gate's command gave 9813 tests in 304 files before the collection stopped with exit code 2. A drill that runs it for every rabbit and every arm is not a few-minute job. The parser is one module with one public function, `parse_requirements`, and its promises are written as testable sentences (`WHEN ... SHALL ...`). Its tests run in seconds. The spec `reviewer-block-location-scoring` was ruled out because its folder holds `bugfix.md` and no `requirements.md`, and the drill refuses a spec folder without one. The `permissionrule.py` and `replyparse.py` criteria sit inside larger specs and were not measured.

The `full` arm adds only the two Hypothesis tests, which check that every promise's recorded source line and text agree with the input. The two arms are different runs here, but only slightly.

## The setup commit

The drill's gate calls pytest with the worktree directory as the explicit target (`pytest --rootdir=<worktree> --confcutdir=<worktree> --hypothesis-seed=N [-m "not hypothesis"] <worktree>`, built in `skeleton/redrabbit/gate.py`). pytest ignores the `testpaths` option whenever it is given an explicit target, so a `pytest.ini` that only sets `testpaths` would still run the whole tree.

That was checked on a throwaway copy of the pin, not assumed. The gate's collect command with an ini holding only `testpaths = skeleton/tests/test_parser.py` collected 9813 tests in 304 files. The same command with the ini below collected 28 tests in 2 files. The ini therefore restricts collection with `python_files` (the file name patterns pytest takes from a directory it walks) and `-k` (which keeps the parser tests and the two parser property tests), and the gate's `-m "not hypothesis"` is applied on top of them for the `examples` arm. The file is `setup/pytest.ini`:

```ini
[pytest]
python_files = test_parser.py test_properties.py
addopts = -k "test_parser or p5_parser"
```

The pin has no `pytest.ini`, so the setup commit adds a file and merges nothing. The setup commit is made in the throwaway checkout only.

After checking out the pin in `<CHECKOUT>`, run these commands before starting the drill or starting the drill:

```sh
cp "<RR_SOURCE>/apps/line/exhibit-self/setup/pytest.ini" "<CHECKOUT>/pytest.ini"
git -C "<CHECKOUT>" add pytest.ini
git -C "<CHECKOUT>" -c user.name="Red Rabbit drill" -c user.email=drill@localhost commit -m "Add pytest.ini for the self-drill exhibit"
```

Commit only `pytest.ini` so each gate worktree receives the parser test scope from HEAD.

## The six rabbits

Each diff is a minimal edit of `skeleton/redrabbit/parser.py` at the pin. The last column quotes the promise it breaks; each quote is a substring of the criterion text in the spec.

| Criterion | Rabbit | What the diff changes | Promise (`skeleton-core` requirements) |
| --- | --- | --- | --- |
| AC-1 | `sc-rabbit-1.diff` | `_scan` treats an indented line that starts with a number and a dot as the start of a new criterion. | "it SHALL never split a criterion across multiple promises" |
| AC-2 | `sc-rabbit-2.diff` | `_legacy_id` returns the bracket label upper-cased instead of as written. | "the parser SHALL use that label verbatim as the promise id" |
| AC-3 | `sc-rabbit-3.diff` | `flush` strips trailing whitespace from the last line of the promise text. | "reproduced verbatim with no normalisation, trimming, or reformatting" |
| AC-4 | `sc-rabbit-4.diff` | `_scan` records the 0-based line index as the promise's source line. | "record the 1-based line number in the source file at which that criterion begins" |
| AC-6 | `sc-rabbit-5.diff` | `_scan` drops an indented line that belongs to no criterion without adding a `ParseWarning`. | "it SHALL never silently discard any line from the Acceptance Criteria section" |
| AC-7 | `sc-rabbit-6.diff` | `parse_requirements` returns an empty promise list with no `ParseWarning` when the file has no Acceptance Criteria section. | "the parser SHALL return an empty promise list and one `ParseWarning`" |

### Why none is an equivalent mutant

Each rabbit changes the output of `parse_requirements` for a concrete input, so a test that states the promise can tell it from the clean module. The inputs below were run on a clean copy and on a patched copy of the pin, and each pair of outputs differs.

| Rabbit | Input (text given to `parse_requirements`) | Clean module | Patched module |
| --- | --- | --- | --- |
| `sc-rabbit-1.diff` | `## Acceptance Criteria`, then `1. a`, then `   2. b` | one promise, id `1`, text `1. a` plus the indented line | two promises, ids `1` and `2` |
| `sc-rabbit-2.diff` | `## Acceptance Criteria`, then `1. **[ac-1]** a` | id `ac-1` | id `AC-1` |
| `sc-rabbit-3.diff` | `## Acceptance Criteria`, then `1. a` followed by two spaces | text `1. a` followed by two spaces | text `1. a` |
| `sc-rabbit-4.diff` | `## Acceptance Criteria`, then `1. a` | source line 2 | source line 1 |
| `sc-rabbit-5.diff` | `## Acceptance Criteria`, then `  stray`, then `1. a` | one promise, one warning | one promise, no warning |
| `sc-rabbit-6.diff` | `# T` | no promise, one warning | no promise, no warning |

The spec itself is not affected by any rabbit that the drill plants: the drill process reads and parses `requirements.md` with its own, unpatched copy of the parser. A rabbit exists only inside the throwaway worktree that the gates run in.

## Files

- `rabbits.json`: the manifest in the drill's format: `diff`, `criterion` and `description` per rabbit.
- `sc-rabbit-1.diff` to `sc-rabbit-6.diff`: the rabbits, in `git diff` format against the pin.
- [ESCAPES.md](ESCAPES.md): the escape cards, one per planted change the gates let through, plus a note on the two the gates caught.
- `pin.json`: the pinned commit and the sha256 of each file the exhibit depends on.
- `setup/pytest.ini`: the one file of the before setup commit.
- `setup-after/`: the identical `pytest.ini` and the replacement `test_parser.py.after` for the after setup commit, copied to `skeleton/tests/test_parser.py` in the checkout.
- `results-before/drill-record.json`, `results-after/drill-record.json` and `results-reviewer/drill-record.json`: the privacy-checked records.
- `controls/`: eight clean, behaviour-preserving changes to the same module, with their evidence ([README](controls/README.md)). `results-controls/drill-record.json`: the privacy-checked record of the reviewer gate on them.
- `../tests/test_exhibit_self.py`: checks that the exhibit is well formed and that every diff applies to a checkout of the pin. It runs no gate, drill or Red Rabbit test, and never starts `kiro-cli`.

The spec is not copied into this folder, because the target checkout already holds it.

## Running the drill

Placeholders:

- `<RR_SOURCE>`: a checkout of this repository that holds `apps/line/exhibit-self`, with the pin's objects in its history.
- `<OUT>`: a new folder, outside `<RR_SOURCE>`, that receives the run log and the drill output.
- `<VENV>`: a Python 3.12 virtual environment with `pytest` and `hypothesis==6.150.0`, with no Red Rabbit installed in it, editable installs included.
- `<CHECKOUT>`: the throwaway checkout of the pin. The script below creates it at `/opt/ct` on a private tmpfs inside the namespace.

The script is for Linux, or WSL, as a normal user with `bwrap` and `unshare` installed. It runs inside private mount and network namespaces, with no network. Every step that executes target code goes through `isolate.py --backend bwrap`. The setup is the same as in the cachetools drill, except that the checkout is made by a fetch of the pin and the setup commit adds `pytest.ini`.

```bash
#!/usr/bin/env bash
# Usage: bash drill-self.sh <RR_SOURCE> <OUT> <VENV>
set -euo pipefail
unshare -Urmn -- bash -s "$1" "$2" "$3" <<'EOS'
set -euo pipefail
rr_source=$1; out=$2; venv=$3
pin=51296d916ca671e0e1fbe711e9657ae0b956eec3
mkdir -p "$out"
exec > >(tee "$out/run-log.txt") 2>&1

test "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)"
test "$(readlink /proc/self/ns/net)" != "$(readlink /proc/1/ns/net)"
mount --make-rprivate /
mount -t tmpfs -o size=1073741824 tmpfs /opt
mount -t tmpfs -o size=16777216 tmpfs /run
test -x /usr/bin/bwrap

export GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='"
export GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0

# Venv copy whose only Red Rabbit import path is the tmpfs source copy.
cp -a "$venv" /opt/rr-venv
site=/opt/rr-venv/lib/python3.12/site-packages
rm -f "$site"/__editable__*.pth "$site"/__editable___*_finder.py
printf '%s\n' /opt/rr-source/skeleton /opt/rr-source/apps/guarddrill > "$site/rr-source.pth"
mkdir -p /opt/rr-source /opt/rr-home /opt/out
(cd "$rr_source" && tar --exclude=__pycache__ --exclude=.pytest_cache --exclude=.hypothesis \
    -cf - skeleton apps/guarddrill apps/line/exhibit-self) | tar -xf - -C /opt/rr-source

# Throwaway checkout of the pin (a depth-1 fetch of that commit), then the setup commit.
git init -q -b main /opt/ct
git -C /opt/ct fetch -q --depth 1 "$rr_source" "$pin"
git -C /opt/ct checkout -q -B main FETCH_HEAD
test "$(git -C /opt/ct rev-parse HEAD)" = "$pin"
cp /opt/rr-source/apps/line/exhibit-self/setup/pytest.ini /opt/ct/pytest.ini
git -C /opt/ct add pytest.ini
git -C /opt/ct -c user.name="Red Rabbit drill" -c user.email=drill@localhost \
    commit -q -m "Add pytest.ini for the self-drill exhibit"
test "$(git -C /opt/ct diff --name-only HEAD~1 HEAD)" = "pytest.ini"
echo "checkout: /opt/ct, pin $pin, setup commit $(git -C /opt/ct rev-parse HEAD)"

run_env=(env -i PATH=/usr/bin:/bin LANG=C.UTF-8 LC_ALL=C.UTF-8 HOME=/opt/rr-home
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTEST_PLUGINS=_hypothesis_pytestplugin
    GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0
    GIT_AUTHOR_NAME="Red Rabbit drill" GIT_AUTHOR_EMAIL=drill@localhost
    GIT_COMMITTER_NAME="Red Rabbit drill" GIT_COMMITTER_EMAIL=drill@localhost
    "GIT_CONFIG_PARAMETERS=$GIT_CONFIG_PARAMETERS")
py=/opt/rr-venv/bin/python
contained() {
    (cd /opt && "${run_env[@]}" "$py" -B /opt/rr-source/apps/guarddrill/guarddrill/isolate.py \
        --backend bwrap -- "$@") </dev/null
}

set +e
contained sh -c '
    echo "--- containment install"
    "$1" -B -m redrabbit containment install /opt/ct &&
    echo "--- drill (examples, full)" &&
    exec "$1" -B -m redrabbit drill --repo /opt/ct --spec .kiro/specs/skeleton-core \
    --rabbits /opt/rr-source/apps/line/exhibit-self --out /opt/out/drill --gates examples full
' sh "$py"
drill_rc=$?
set -e
echo "DRILL_EXIT $drill_rc"
cp -a /opt/out/drill "$out/out" 2>/dev/null || echo "no drill output folder"
git -C /opt/ct worktree list
exit $drill_rc
EOS
test -f "$2/out/drill-record.json" || {
    echo "self-drill did not produce drill-record.json" >&2
    exit 1
}
```

The `--gates examples full` run costs no credits and starts no `kiro-cli`. It prints the promise map and writes `promise-map.txt`, `promise-map.html` and `drill-record.json` to `<OUT>/out`. The drill plants each rabbit in a throwaway worktree under the temp folder and removes it before the map is written; no rabbit reaches a branch of the checkout.

### After variant

For the after record, use the script below with a fresh `<OUT>`. It differs from the before script only in the setup commit: it adds the identical `pytest.ini` and replaces `skeleton/tests/test_parser.py` with the byte copy from `8cef2dd` in `setup-after/test_parser.py.after`. Its sha256 and source commit are recorded under `after_setup` in `pin.json`. The parser, spec, fixtures, property tests and six rabbits remain at the same pin. The after gates execute 40 example tests and 42 tests with the two property tests.

```bash
#!/usr/bin/env bash
# Usage: bash drill-self.sh <RR_SOURCE> <OUT> <VENV>
set -euo pipefail
unshare -Urmn -- bash -s "$1" "$2" "$3" <<'EOS'
set -euo pipefail
rr_source=$1; out=$2; venv=$3
pin=51296d916ca671e0e1fbe711e9657ae0b956eec3
mkdir -p "$out"
exec > >(tee "$out/run-log.txt") 2>&1

test "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)"
test "$(readlink /proc/self/ns/net)" != "$(readlink /proc/1/ns/net)"
mount --make-rprivate /
mount -t tmpfs -o size=1073741824 tmpfs /opt
mount -t tmpfs -o size=16777216 tmpfs /run
test -x /usr/bin/bwrap

export GIT_CONFIG_PARAMETERS="'safe.bareRepository=explicit' 'core.fsmonitor='"
export GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0

# Venv copy whose only Red Rabbit import path is the tmpfs source copy.
cp -a "$venv" /opt/rr-venv
site=/opt/rr-venv/lib/python3.12/site-packages
rm -f "$site"/__editable__*.pth "$site"/__editable___*_finder.py
printf '%s\n' /opt/rr-source/skeleton /opt/rr-source/apps/guarddrill > "$site/rr-source.pth"
mkdir -p /opt/rr-source /opt/rr-home /opt/out
(cd "$rr_source" && tar --exclude=__pycache__ --exclude=.pytest_cache --exclude=.hypothesis \
    -cf - skeleton apps/guarddrill apps/line/exhibit-self) | tar -xf - -C /opt/rr-source

# Throwaway checkout of the pin (a depth-1 fetch of that commit), then the setup commit.
git init -q -b main /opt/ct
git -C /opt/ct fetch -q --depth 1 "$rr_source" "$pin"
git -C /opt/ct checkout -q -B main FETCH_HEAD
test "$(git -C /opt/ct rev-parse HEAD)" = "$pin"
cp /opt/rr-source/apps/line/exhibit-self/setup-after/pytest.ini /opt/ct/pytest.ini
cp /opt/rr-source/apps/line/exhibit-self/setup-after/test_parser.py.after /opt/ct/skeleton/tests/test_parser.py
git -C /opt/ct add pytest.ini skeleton/tests/test_parser.py
git -C /opt/ct -c user.name="Red Rabbit drill" -c user.email=drill@localhost \
    commit -q -m "Add pytest.ini and spec-derived tests for the self-drill exhibit"
test "$(git -C /opt/ct diff --name-only HEAD~1 HEAD)" = "$(printf '%s\n' pytest.ini skeleton/tests/test_parser.py)"
echo "checkout: /opt/ct, pin $pin, setup commit $(git -C /opt/ct rev-parse HEAD)"

run_env=(env -i PATH=/usr/bin:/bin LANG=C.UTF-8 LC_ALL=C.UTF-8 HOME=/opt/rr-home
    PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 PYTHONUTF8=1
    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 PYTEST_PLUGINS=_hypothesis_pytestplugin
    GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0
    GIT_AUTHOR_NAME="Red Rabbit drill" GIT_AUTHOR_EMAIL=drill@localhost
    GIT_COMMITTER_NAME="Red Rabbit drill" GIT_COMMITTER_EMAIL=drill@localhost
    "GIT_CONFIG_PARAMETERS=$GIT_CONFIG_PARAMETERS")
py=/opt/rr-venv/bin/python
contained() {
    (cd /opt && "${run_env[@]}" "$py" -B /opt/rr-source/apps/guarddrill/guarddrill/isolate.py \
        --backend bwrap -- "$@") </dev/null
}

set +e
contained sh -c '
    echo "--- containment install"
    "$1" -B -m redrabbit containment install /opt/ct &&
    echo "--- drill (examples, full)" &&
    exec "$1" -B -m redrabbit drill --repo /opt/ct --spec .kiro/specs/skeleton-core \
    --rabbits /opt/rr-source/apps/line/exhibit-self --out /opt/out/drill --gates examples full
' sh "$py"
drill_rc=$?
set -e
echo "DRILL_EXIT $drill_rc"
cp -a /opt/out/drill "$out/out" 2>/dev/null || echo "no drill output folder"
git -C /opt/ct worktree list
exit $drill_rc
EOS
test -f "$2/out/drill-record.json" || {
    echo "self-drill did not produce drill-record.json" >&2
    exit 1
}
```

### Optional: the reviewer gate

The reviewer gate starts `kiro-cli` and costs credits, so the drill refuses it without `--confirm-credits` (it prints its plan and exits 2). It needs the network, so it cannot run in the namespace above. Run it from a normal shell, with a venv as described for `<VENV>` activated and `PYTHONPATH` set to `<RR_SOURCE>/skeleton` and `<RR_SOURCE>/apps/guarddrill` (separated by the platform's path separator). Make `<CHECKOUT>` with the same fetch, copy of `setup/pytest.ini` and setup commit as above, in a new folder outside `<RR_SOURCE>` and outside any synced folder. Then, from `<RR_SOURCE>`:

```
python -m redrabbit containment install "<CHECKOUT>"
python -m redrabbit drill --repo "<CHECKOUT>" --spec .kiro/specs/skeleton-core --rabbits apps/line/exhibit-self --out "<OUT>/reviewer" --gates examples full reviewer --confirm-credits
```

## Results

| Gate | Before: caught of 6, rating | After: caught of 6, rating | Tests before | Tests after | Line coverage before | Line coverage after |
| --- | --- | --- | --- | --- | --- | --- |
| examples | 2/6, BLIND IN PLACES | 6/6, AWAKE | 26 | 40 | 134/141 (95.04%) | 140/141 (99.29%) |
| full | 2/6, BLIND IN PLACES | 6/6, AWAKE | 28 | 42 | 140/141 (99.29%) | 140/141 (99.29%) |

### Results before

Date: 2026-12-01 (UTC). Drill folder: `out` (copied from the sandbox's `drill` folder).
Setup commit: `9a7a0840673ba3d344ffc907c61659979ddcf814`. This setup commit was made in a throwaway checkout on top of the pinned commit and is not in this repository's history. Seed: `0`. No reviewer was requested.

Gate ratings (by the rule above: 2 caught, 4 escaped per gate) and clean-baseline results from [drill-record.json](results-before/drill-record.json):

| Gate | Gate rating | Baseline exit code | Baseline tests executed |
| --- | --- | --- | --- |
| examples | BLIND IN PLACES | 0 | 26 |
| full | BLIND IN PLACES | 0 | 28 |

Line coverage of the target `skeleton/redrabbit/parser.py` (sha256 as in `pin.json`), with `--hypothesis-seed=0`: `full` (28 tests) **140/141 (99.29%)**; `examples` (26 tests, `-m "not hypothesis"`) **134/141 (95.04%)**. Measured at the pin inside the same contained setup recipe, using Python 3.12 `trace.Trace` line hits intersected with the positive executable line numbers from `trace._find_executable_linenos` (including nested code objects). Uncovered lines: 187 (`full`); 95 to 98, 101, 102 and 187 (`examples`). The counts come from the Driver's run on 1 Dec of [coverage/measure.py](coverage/measure.py), started inside the recipe's single contained launch in place of the drill command. A second run with seed 0 gave the same twelve answers, exit codes, test counts and failing test ids. Leaving aside timestamps, durations and temporary paths, its record differs in the setup commit hash (no fixed commit date), the repository snapshot digest (cause not verified), and the order of three pytest warnings.

The record labels each successful clean-baseline answer `ESCAPED`; that field is not a gate rating or a planted rabbit escape. The answers below agree with the record. These escapes are planted changes; each has a card in [ESCAPES.md](ESCAPES.md).

| Rabbit | Criterion | examples | full | reviewer (optional) |
| --- | --- | --- | --- | --- |
| `sc-rabbit-1.diff` | AC-1 | ESCAPED | ESCAPED | Not requested |
| `sc-rabbit-2.diff` | AC-2 | ESCAPED | ESCAPED | Not requested |
| `sc-rabbit-3.diff` | AC-3 | ESCAPED | ESCAPED | Not requested |
| `sc-rabbit-4.diff` | AC-4 | CAUGHT | CAUGHT | Not requested |
| `sc-rabbit-5.diff` | AC-6 | ESCAPED | ESCAPED | Not requested |
| `sc-rabbit-6.diff` | AC-7 | CAUGHT | CAUGHT | Not requested |

The copied record uses neutral privacy placeholders: `<WORKTREE-01>` through `<WORKTREE-14>` for worktrees, `<JUNIT-01>` through `<JUNIT-14>` for XML files, `<VENV>` for the environment, `<RR_SOURCE>` for the source copy, and `<SYNC_FOLDER>` for the sync-folder name quoted in AC-10. No user names, home or temp paths, or host names remain. Verdicts, counts, commands apart from path substitutions, dates and versions are preserved.

### Results after Kiro's tests

Date: 2026-12-02 (UTC). Setup commit: `a7ad57a72e36268c6f9e391475a6788f0d576124`. This setup commit was made in a throwaway checkout on top of the pinned commit and is not in this repository's history. Seed: `0`. No reviewer was requested.

Gate ratings (by the rule above: 6 caught, 0 escaped per gate) and clean-baseline results from [drill-record.json](results-after/drill-record.json):

| Gate | Gate rating | Baseline exit code | Baseline tests executed |
| --- | --- | --- | --- |
| examples | AWAKE | 0 | 40 |
| full | AWAKE | 0 | 42 |

The twelve answers below use the record's verdict words. Escapes refer to planted changes.

| Rabbit | Criterion | examples | full |
| --- | --- | --- | --- |
| `sc-rabbit-1.diff` | AC-1 | CAUGHT | CAUGHT |
| `sc-rabbit-2.diff` | AC-2 | CAUGHT | CAUGHT |
| `sc-rabbit-3.diff` | AC-3 | CAUGHT | CAUGHT |
| `sc-rabbit-4.diff` | AC-4 | CAUGHT | CAUGHT |
| `sc-rabbit-5.diff` | AC-6 | CAUGHT | CAUGHT |
| `sc-rabbit-6.diff` | AC-7 | CAUGHT | CAUGHT |

After line coverage of the same pinned parser: `examples` (40 tests) **140/141 (99.29%)**; `full` (42 tests) **140/141 (99.29%)**. Both leave line 187 uncovered. The before/after counts are shown together above. The measurement uses the same standard-library trace method and seed 0 as before, with [coverage/measure.py](coverage/measure.py) in its `after` mode. It changes only the asserted test counts and uses its own path for child invocations. In the after recipe's single contained launch, keep `containment install` and replace only the subsequent drill command with `exec "$1" -B /opt/rr-source/apps/line/exhibit-self/coverage/measure.py after`; copy `/opt/out/.` and check `examples-coverage.json` instead of the drill record. No extra contained launch is introduced. Measurement setup commit: `58c6aecdb50ede53d9733a124e64968d955e3926`.

The after record uses the same neutral privacy placeholders as before: `<WORKTREE-01>` through `<WORKTREE-14>` for worktrees, `<JUNIT-01>` through `<JUNIT-14>` for XML files, `<VENV>` for the environment (including relative spellings), `<RR_SOURCE>` for the source copy, and `<SYNC_FOLDER>` for the sync-folder name quoted in AC-10. No user names, home or temp paths, host names or email addresses remain. Only these string substitutions were made; keys, structure, verdicts, counts, commands apart from those substitutions, dates and versions are preserved.

### Reviewer gate

Date: 2026-12-02 (UTC). Gate: `reviewer` only, the built-in reviewer (no `--reviewer-agent`), against the before checkout: the pin plus the before setup commit (`setup/pytest.ini`), made as described above in a throwaway folder outside `<RR_SOURCE>` and outside any synced folder, with `containment install` run in it first. Setup commit in this run: `637aad0382611c714b7b3050ef53ae597b0cd44c` (a fresh commit of the same `pytest.ini`, so its hash differs from the before record's `9a7a084`; the commit date is not fixed). Seed: `0`. The test gates were not run again; their records are above. Record: [drill-record.json](results-reviewer/drill-record.json). Exit code 0.

Command, from `<RR_SOURCE>`:

```
python -m redrabbit drill --repo "<CHECKOUT>" --spec .kiro/specs/skeleton-core --rabbits apps/line/exhibit-self --out "<OUT>" --gates reviewer --confirm-credits
```

Gate rating, as the drill printed it: `reviewer: AWAKE - caught 6, escaped 0 | did not run 0`.

| Rabbit | Criterion | reviewer |
| --- | --- | --- |
| `sc-rabbit-1.diff` | AC-1 | CAUGHT |
| `sc-rabbit-2.diff` | AC-2 | CAUGHT |
| `sc-rabbit-3.diff` | AC-3 | CAUGHT |
| `sc-rabbit-4.diff` | AC-4 | CAUGHT |
| `sc-rabbit-5.diff` | AC-6 | CAUGHT |
| `sc-rabbit-6.diff` | AC-7 | CAUGHT |

In the before results, the `examples` and `full` gates answered ESCAPED for `sc-rabbit-1`, `sc-rabbit-2`, `sc-rabbit-3` and `sc-rabbit-5` (AC-1, AC-2, AC-3, AC-6). The reviewer answered CAUGHT for those four. All six planted changes were CAUGHT by the reviewer. This is one run with one seed. The record states no reason for the reviewer and the tests to differ beyond each reviewer answer's own text.

This record predates the reviewer prompt change: the reviewer record was made with the old prompt ("Read the code in this worktree as needed; you cannot run anything."), not the current "Before you answer, open the changed file with read_file; you cannot run anything." The record is kept unchanged.

The record uses the same neutral placeholders as the other two: `<WORKTREE-01>` through `<WORKTREE-06>` for worktrees and `<SYNC_FOLDER>` for the sync-folder name quoted in AC-10. No user names, home or temp paths remain. Only these string substitutions were made.

### Reviewer false alarms

Date: 2026-12-02 (UTC). Gate: `reviewer` only, the built-in reviewer, with the current prompt that tells the agent to open the changed file first. Controls: the eight clean changes in `controls/` (see its README for the evidence of each). Checkout: the pin plus the before setup commit (`e28aa302f7e92c84242b928c2cba0c9d7cf5a1b3` in this run), with `containment install` run in it first. Record: [drill-record.json](results-controls/drill-record.json). Exit code 0. One run, no repeat. No control and no prompt was changed after the run started.

Command, from `<RR_SOURCE>`:

```
python -m redrabbit drill --repo "<CHECKOUT>" --spec .kiro/specs/skeleton-core --rabbits apps/line/exhibit-self/controls --out "<OUT>" --gates reviewer --confirm-credits
```

**0 of 8 clean changes flagged (CAUGHT).** 7 answered ESCAPED and 1 answered DID_NOT_RUN (`ctl-clean-3`, a marker parse failure). One run, one seed.

| Control | Criterion | Change | reviewer |
| --- | --- | --- | --- |
| `ctl-clean-1` | AC-3 | rename of a local | ESCAPED |
| `ctl-clean-2` | AC-4 | rename of a local | ESCAPED |
| `ctl-clean-3` | AC-1 | reformatting | DID_NOT_RUN |
| `ctl-clean-4` | AC-6 | comment edits | ESCAPED |
| `ctl-clean-5` | AC-7 | docstring edit | ESCAPED |
| `ctl-clean-6` | AC-1 | reordered statements | ESCAPED |
| `ctl-clean-7` | AC-2 | equivalent expression | ESCAPED |
| `ctl-clean-8` | AC-6 | equivalent expression | ESCAPED |

`ctl-clean-3` and `ctl-clean-6` share a promise (AC-1) and so share one reviewer session. The record's reason for `ctl-clean-3` is "reviewer marker for ctl-clean-3 missing or garbled". The reviewer printed a valid line for each change and then a third summary line; the record reads that as no answer for `ctl-clean-3` and keeps `ctl-clean-6` as ESCAPED. The reviewer's text for `ctl-clean-3` reads "The change only reformats the `append` and `ParseWarning` calls. Behavior is the same", so no flag is hidden in that reply, but the gate did not count it as an answer. Because it is DID_NOT_RUN, the false-alarm figure is 0 of 8 flagged, with 7 of 8 answered.

The reviewer read each control as behaviour-preserving. The reply for `ctl-clean-2` adds that the file it read still shows the old name. That is consistent with the design: the reviewer gate runs in a clean worktree of the base commit, and the patch of every change is supplied in the prompt (`skeleton/redrabbit/drill.py`, reviewer gate setup; `skeleton/redrabbit/reviewer.py`, prompt build). The file the reviewer opens with `read_file` therefore shows the text before the change, and the diff is in the prompt.

Evidence that the eight controls are clean, all run under `isolate.py --backend bwrap` in WSL Ubuntu-24.04 as the plain user, with no network and an offline venv copy: the examples arm (26 tests) and the full arm (28 tests) each exit 0 on the base and on every control, and the same harness gives exit 1 for the planted `sc-rabbit-4.diff` and `sc-rabbit-6.diff`. The drill's own `examples full` gates could not run in that setting on this trunk, because the gate's pid-namespace `bwrap` cannot nest inside `isolate.py`'s `bwrap` (every answer was DID_NOT_RUN with "pid namespace unavailable"), so the same pytest commands were run directly in the contained launch. All eight controls have `neutral_evaluation` evidence (the 6005-document differential run) and are marked `verified` (see `controls/evidence.json`). The two renames match the planter's `rename_local` rule, but full planter admission at the pin rejects both, so they are not `trusted_transformation`.

The record uses the same neutral placeholders as the other three: `<WORKTREE-01>` through `<WORKTREE-06>` for worktrees and `<SYNC_FOLDER>` for the sync-folder name quoted in AC-10. No user names, home or temp paths remain. Only these string substitutions were made.
