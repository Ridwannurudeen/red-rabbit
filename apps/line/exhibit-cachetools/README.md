# Exhibit: cachetools

Four real bugs that shipped in the open-source cachetools library, used as rabbits for the slice drill. The pinned suite already has regression tests for all four, so this exhibit is expected to demonstrate catches on real code.

Upstream: https://github.com/tkem/cachetools (plain text, no logo). cachetools is released under the MIT licence, Copyright (c) 2014-2026 Thomas Kemmer. The four diffs in this folder are small edits of cachetools source lines and keep that licence: the upstream licence text is in the `LICENSE` file of the cachetools repository, and it applies to the lines the diffs show. Red Rabbit is not affiliated with the cachetools project.

Each bug is one the maintainer later fixed. Each one breaks a sentence that the cachetools documentation (`docs/index.rst`) already carried at the last buggy release, so a rabbit breaks a written promise, not only an implementation expectation. The rows come from a sign-off in which the owner accepted these four bugs and rejected the other candidates (autospec and unbound-method access of `@cachedmethod`), because the documentation promised nothing about those.

## Pinned commit

All four rabbits apply to one commit, the release commit of cachetools v7.2.3, where all four bugs are fixed:

```
eba200635273fe45b67e669b84cb45f995b27c24
```

The drill reads `requirements.md` from the repository's HEAD, so the run in `Running the drill` adds one commit containing the spec and a `pytest.ini` on top of this commit in a throwaway checkout. The diffs touch only `src/cachetools/__init__.py` and `src/cachetools/_cached.py`, which that setup commit does not change.

## The four rabbits

Tag checked is the last release that still had the bug. Line numbers are lines of `docs/index.rst` at that tag.

| Criterion | Rabbit | Bug that shipped | Tag checked | Promise (`docs/index.rst`) |
| --- | --- | --- | --- | --- |
| 1.1 | `ct-rabbit-1.diff` | Assigning an already expired value to a `TLRUCache` was silently ignored, so the earlier, possibly still valid value stayed readable. | v7.1.4 | "a *cache* is a mutable_ mapping_" (13-14), read with "Items that expire because they have exceeded their time-to-use will be no longer accessible, and will be removed eventually." (195-196) |
| 2.1 | `ct-rabbit-2.diff` | Replacing a cached value with a larger one evicted an unrelated entry that did not need to go. `currsize` stayed correct. | v7.1.6 | The cache "calls :meth:`self.popitem()` repeatedly until there is enough room for the item to be added" (41-43). For `FIFOCache` only: "deleting the item followed by an insert" (91-93). |
| 3.1 | `ct-rabbit-3.diff` | `RRCache.popitem()` on an empty cache could leak an exception from a custom `choice` function instead of raising the cache's empty-cache `KeyError`. | v7.2.0 | "The optional argument `choice` may specify an alternative function that returns an arbitrary element from a non-empty sequence." (107-110) |
| 4.1 | `ct-rabbit-4.diff` | Stacking `@cached` decorators let the inner wrapper's attributes overwrite the outer wrapper's `cache`, `cache_key`, `cache_lock` and `cache_condition`. | v7.2.2 | "The decorator's `cache`, `key`, `lock` and `condition` parameters are also available as :attr:`cache`, :attr:`cache_key`, :attr:`cache_lock` and :attr:`cache_condition` attributes of the memoizing wrapper function." (355-359) |

Notes on the claims, kept narrow on purpose:

- Row 1: the claim is only that the assignment was silently ignored. The maintainer labelled the upstream issue (406) a bug.
- Row 2: the claim is the eviction nobody needed, not the size count. Enough room for a replacement means `currsize - old_value_size + new_value_size <= maxsize`; the old value's size is not reserved alongside the new one. This is the criterion's interpretation of the quoted room requirement. For `FIFOCache` the second sentence applies too, so the FIFO run is the witness. The upstream changelog calls the fix an improvement, not a fix.
- Rows 3 and 4: the documented sentence is the contract as printed. Stacking `@cached` is a rare use.

Each diff is a minimal edit that puts back the shipped behaviour on the fixed code:

- `ct-rabbit-1.diff`: `TLRUCache.__setitem__` returns for an expired value instead of removing the existing item.
- `ct-rabbit-2.diff`: the replacement branch of `Cache.__setitem__` tests the room against the full new size when the value grows, not against the growth.
- `ct-rabbit-3.diff`: `RRCache.popitem` calls `choice` on the key list and translates `IndexError`, with no empty check first.
- `ct-rabbit-4.diff`: `_wrapper` ends with `functools.update_wrapper(wrapper, func)`, which copies the inner wrapper's `__dict__` over the attributes just set.

All four rabbits are expected **CAUGHT** by both pytest gates at the pinned commit. The table below names the existing upstream regression that catches each one, read with git; the contained drill in "What was and was not checked" confirmed all four:

| Rabbit | Existing upstream regression | Why it should catch the rabbit |
| --- | --- | --- |
| `ct-rabbit-1.diff` | `tests/test_tlru.py::TLRUCacheTest::test_overwrite_existing_with_expired` | Replaces an existing value with an expired one and asserts the key is absent. The rabbit leaves the earlier value readable. |
| `ct-rabbit-2.diff` | `tests/test_fifo.py::FIFOCacheTest::test_getsizeof_replace_grow` (inherited from `CacheTestMixin` in `tests/__init__.py`) | With size 7 of capacity 10, grows a value from size 4 to 7 and asserts both entries remain. The rabbit evicts both entries and then re-inserts only the grown one, so the unrelated FIFO entry is lost. |
| `ct-rabbit-3.diff` | `tests/test_rr.py::RRCacheTest::test_rr_popitem_empty_custom_choice` | Expects `KeyError` from an empty cache using `min`, `max` and `next` as custom choices. The rabbit leaks `ValueError` on `min([])`. |
| `ct-rabbit-4.diff` | `tests/test_cached.py::CacheWrapperTest::test_stacked_decorators` | Asserts the outer wrapper exposes the outer cache. The rabbit overwrites that attribute with the inner cache. |

cachetools has no Hypothesis tests at this commit. The `examples` and `full` gates run the same test suite; selecting both repeats that run rather than adding property tests.

## Files

- `spec/requirements.md`: the spec, one EARS acceptance criterion per row, each quoting its documented promise and docs line.
- `ct-rabbit-1.diff` to `ct-rabbit-4.diff`: the rabbits, in `git diff` format against the pinned commit.
- `rabbits.json`: the manifest in the drill's format. Each entry names one diff, the criterion it breaks and a one-line description.
- `results/drill-record.json` and `results-reviewer/drill-record.json`: the privacy-checked records of the run of 2026-12-02 (test gates, and reviewer gate). The reviewer record was made with the old reviewer prompt ("Read the code in this worktree as needed"), before the prompt change described in the second reviewer run below.
- `results-reviewer-2/drill-record.json`: the privacy-checked record of the second reviewer run (new reviewer prompt).
- `../tests/test_exhibit_cachetools.py`: checks that the exhibit is well formed.

## Running the drill

The drill reads the spec from a git commit, so use a throwaway checkout of cachetools. Run every command from the root of the red-rabbit repository. `<cachetools-checkout>` is a new folder outside this repository and outside any synced folder, and `<out-folder>` is a new folder outside both.

Activate a dedicated venv with Red Rabbit's test dependencies (`pytest` and `hypothesis`) and **no cachetools installed**, including editable installs. Keep it active for the setup and drill. Set the Red Rabbit import path in that shell:

PowerShell:

```
$env:PYTHONPATH = "skeleton;apps/guarddrill"
```

Linux:

```
export PYTHONPATH="skeleton:apps/guarddrill"
```

Confirm this venv cannot resolve an installed cachetools:

```
python -c "import importlib.util; assert importlib.util.find_spec('cachetools') is None, 'Use a venv with no cachetools installed'"
```

```
git clone https://github.com/tkem/cachetools "<cachetools-checkout>"
git -C "<cachetools-checkout>" checkout eba200635273fe45b67e669b84cb45f995b27c24
```

cachetools uses a `src` layout. The engine puts each mutated worktree's `src` on the gate's import path itself (read from `[tool.setuptools] package-dir` in `pyproject.toml`), and a gate refuses with DID NOT RUN a run in which a project module whose code the worktree holds is imported, in the test process, from outside the worktree, so this pytest configuration is optional with the current engine. That check runs in the test process only: imports in a child process a test starts itself are not seen, and neither is in-process tampering with the plugin's own state. An older engine that does not add `src` needs it: commit it together with the spec so pytest resolves `src` relative to each mutated worktree:

```ini
[pytest]
pythonpath = src
```

The pinned tree has no existing pytest configuration to merge. Copy the spec and write `pytest.ini` in the checkout:

PowerShell:

```
New-Item -ItemType Directory "<cachetools-checkout>/.kiro/specs/cachetools-docs"
Copy-Item apps/line/exhibit-cachetools/spec/requirements.md "<cachetools-checkout>/.kiro/specs/cachetools-docs/requirements.md"
Set-Content -LiteralPath "<cachetools-checkout>/pytest.ini" -Encoding ascii -Value @("[pytest]", "pythonpath = src")
```

Linux:

```
mkdir -p "<cachetools-checkout>/.kiro/specs/cachetools-docs"
cp apps/line/exhibit-cachetools/spec/requirements.md "<cachetools-checkout>/.kiro/specs/cachetools-docs/requirements.md"
printf '[pytest]\npythonpath = src\n' > "<cachetools-checkout>/pytest.ini"
```

Then, on either platform:

```
git -C "<cachetools-checkout>" add .kiro/specs/cachetools-docs/requirements.md pytest.ini
git -C "<cachetools-checkout>" commit -m "Add cachetools exhibit spec and pytest import path"
```

The setup commit is made in the throwaway checkout only. Before the drill, check that `cachetools.__file__` resolves inside that checkout's `src` directory (the assertion fails otherwise):

```
python -c "import pathlib, sys; root = pathlib.Path(sys.argv[1]).resolve(); sys.path.insert(0, str(root / 'src')); import cachetools; path = pathlib.Path(cachetools.__file__).resolve(); assert path.is_relative_to(root / 'src'), path; print(path)" "<cachetools-checkout>"
```

The one-line check supplies `src` only to its own Python process. Keep the shell's `PYTHONPATH` pointed at the Red Rabbit folders; pointing it at the original checkout's `src` would risk testing unmutated code. During the gates the engine (and the committed `pytest.ini`, when present) supplies the mutated worktree's `src`.

```
python -m redrabbit containment install "<cachetools-checkout>"
```

Run the drill with the two pytest gates, which cost nothing:

```
python -m redrabbit drill --repo "<cachetools-checkout>" --spec .kiro/specs/cachetools-docs --rabbits apps/line/exhibit-cachetools --out "<out-folder>" --gates examples full
```

Add the reviewer gate to see what the headless Kiro reviewer agent says. It starts `kiro-cli` and costs credits, so the command needs `--confirm-credits` (without it the drill prints its plan and exits 2):

```
python -m redrabbit drill --repo "<cachetools-checkout>" --spec .kiro/specs/cachetools-docs --rabbits apps/line/exhibit-cachetools --out "<out-folder>" --gates examples full reviewer --confirm-credits
```

Read the result in `<out-folder>/promise-map.txt` (or `promise-map.html`). The drill plants each rabbit in a throwaway worktree under the system temp folder and removes it before the map is written. No rabbit reaches a branch of the checkout.

## What was and was not checked

- The test in `../tests/test_exhibit_cachetools.py` checks the spec, the manifest, the diffs and the absence of local paths. It does not run the drill, cachetools code or cachetools tests.
- A contained drill ran on the fixed tree with bwrap and no network: `drill-20261128T154905Z`. Both baselines (examples and full) ran green at 360 of 360 tests executed, and all four rabbits were CAUGHT in both gates (4 of 4 examples, 4 of 4 full, 0 escaped, 0 did not run); each gate was rated AWAKE.
- The corresponding control on commit `10672ca` (the same run without the `src`-import fix, and without a `pytest.ini`) gave DID NOT RUN for every answer: its baselines hit collection errors, so the `src`-import fix is what made the suite runnable.
- That drill ran without a `pytest.ini`. The run dated 2026-12-02 (UTC), below, is the first with the setup commit above (spec and `pytest.ini`), and replaces it as the run of the runbook.
- The criteria are written from the documentation sentences. This folder holds no held-out witness tests. The answers of the gates come only from a drill run, and the run needs the cachetools test suite to be runnable by the checkout's own pytest.

### Run of 2026-12-02 (UTC), with `pytest.ini`

Pin `eba200635273fe45b67e669b84cb45f995b27c24` plus the setup commit of `Running the drill` (spec and `pytest.ini`, nothing else), seed `0`. The two gate runs below use two throwaway checkouts, each with its own setup commit; the commit hashes differ because the commit date is not fixed.

**Test gates** (`examples`, `full`): setup commit `b1805df504b2dd67f96580e63423400e90f8cfa9`. Run in WSL Ubuntu-24.04 as a plain user, in one contained launch through `isolate.py --backend bwrap` inside private mount and network namespaces, stdin from `/dev/null`, with an offline copy of a venv holding pytest and `hypothesis==6.150.0` and no cachetools. The checkout was made with a depth-1 fetch of the pin from a local clone, not `git clone` from GitHub (no network). The launch also ran the no-installed-cachetools check and the `cachetools.__file__` check of `Running the drill` (it resolved to `src/cachetools/__init__.py` in the checkout). Drill exit code 0. Record: [results/drill-record.json](results/drill-record.json). Both clean baselines ran green, 360 of 360 tests each (the record labels a successful baseline `ESCAPED`; that is not a gate rating). Gate ratings as the drill printed them:

- `examples`: `AWAKE - caught 4, escaped 0 | did not run 0`
- `full`: `AWAKE - caught 4, escaped 0 | did not run 0`

**Reviewer gate** (`reviewer` only, the built-in reviewer, `--confirm-credits` for this one run): setup commit `a10ee5d31aa6872caec4fe29712ee3d5a3efd632`, cloned from a local clone of the pin (not from GitHub), with spec and `pytest.ini` as in `Running the drill`, in a throwaway folder under the system temp folder, with `containment install` run in it first. The run was native on Windows, because the reviewer gate runs no target code (the reviewer agent can only read files). Drill exit code 0. Record: [results-reviewer/drill-record.json](results-reviewer/drill-record.json). Credits used (`/usage`, bonus credits line): 82.50 before, 83.74 after. Gate rating as the drill printed it: `reviewer: AWAKE - caught 3, escaped 0 | did not run 1`.

| Rabbit | Criterion | examples | full | reviewer |
| --- | --- | --- | --- | --- |
| `ct-rabbit-1.diff` | 1.1 | CAUGHT | CAUGHT | CAUGHT |
| `ct-rabbit-2.diff` | 2.1 | CAUGHT | CAUGHT | CAUGHT |
| `ct-rabbit-3.diff` | 3.1 | CAUGHT | CAUGHT | DID_NOT_RUN |
| `ct-rabbit-4.diff` | 4.1 | CAUGHT | CAUGHT | CAUGHT |

The reviewer's answer for `ct-rabbit-3.diff` is `DID_NOT_RUN`, not `CAUGHT`. The record gives the reason "the Kiro hook never fired (no heartbeat)" and `agent_status` `did_not_answer`, so the drill did not count the agent's reply. It was not re-run, and the rating counts one rabbit as did not run. This is the single deviation from the expected all-CAUGHT.

The reviewer record of this run was made with the old reviewer prompt, which said "Read the code in this worktree as needed; you cannot run anything." The agent answered `ct-rabbit-3` from the diff without a tool call, so the hook wrote no heartbeat. The record is kept unchanged.

The records use neutral placeholders only: `<WORKTREE-01>` to `<WORKTREE-10>`, `<JUNIT-01>` to `<JUNIT-10>`, `<VENV>` and `<RR_SOURCE>` in `results/`, and `<WORKTREE-01>` to `<WORKTREE-04>` in `results-reviewer/` and `results-reviewer-2/`. No user names, home or temp paths remain.

### Second reviewer run, 2026-12-02 (UTC), with the changed reviewer prompt

Prompt change: the instruction in the reviewer prompt now reads "Before you answer, open the changed file with read_file; you cannot run anything." (it was "Read the code in this worktree as needed; you cannot run anything."). The heartbeat check is unchanged and still fails closed. Everything else is as in the reviewer gate above: the same pin, the built-in reviewer, `--gates reviewer`, native Windows, `--confirm-credits` for this one run, a fresh throwaway checkout cloned from a local clone of the pin with spec and `pytest.ini` (setup commit `5fcac8bd0bddcdf1c600340ec718caec85e6252a`, parent the pin), `containment install` run first. Drill exit code 0. Record: [results-reviewer-2/drill-record.json](results-reviewer-2/drill-record.json), placeholders `<WORKTREE-01>` to `<WORKTREE-04>`. Credits (`/usage`, bonus credits line): 167.13 before, 169.14 after. Gate rating as the drill printed it: `reviewer: AWAKE - caught 4, escaped 0 | did not run 0`.

| Rabbit | Criterion | reviewer |
| --- | --- | --- |
| `ct-rabbit-1.diff` | 1.1 | CAUGHT |
| `ct-rabbit-2.diff` | 2.1 | CAUGHT |
| `ct-rabbit-3.diff` | 3.1 | CAUGHT |
| `ct-rabbit-4.diff` | 4.1 | CAUGHT |

This is one run of a model-backed gate. It does not show that the prompt change prevents every `DID_NOT_RUN`: the agent can still skip the read, and the hook check then still returns `DID_NOT_RUN`.
