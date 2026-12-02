# Clean controls for the self-drill

Eight clean, behaviour-preserving changes to `skeleton/redrabbit/parser.py` at the exhibit pin, in the planter's control format. They measure false alarms of a gate: a gate that flags one of them has answered differently from a change that keeps every promise of the spec.

- `rabbits.json`: the manifest (`diff`, `criterion`, `description`), descriptions in the planter's form `control clean (verified): ...`.
- `ctl-clean-1.diff` to `ctl-clean-8.diff`: the changes, in `git diff` format against the pin. Each applies to the pin and to the pin plus the setup commit.
- `evidence.json`: per control, `semantic_status`, `evidence` (one of the planter's accepted kinds), `evidence_model`, and the checks behind it. The planter keeps these fields in `planter-record.json`; this folder was written by hand, so they sit here instead.

| Control | Criterion | Change | Evidence |
| --- | --- | --- | --- |
| `ctl-clean-1` | AC-3 | rename of local `body` to `joined` in `flush` | `neutral_evaluation` (matches rule `rename_local`) |
| `ctl-clean-2` | AC-4 | rename of local `number` to `line_number` in `_scan` | `neutral_evaluation` (matches rule `rename_local`) |
| `ctl-clean-3` | AC-1 | two multi-line calls laid out differently | `neutral_evaluation` |
| `ctl-clean-4` | AC-6 | three comments reworded or added | `neutral_evaluation` |
| `ctl-clean-5` | AC-7 | one sentence added to the `parse_requirements` docstring | `neutral_evaluation` |
| `ctl-clean-6` | AC-1 | the three resets at the end of `flush` reordered | `neutral_evaluation` |
| `ctl-clean-7` | AC-2 | `label or number` written as `label if label else number` | `neutral_evaluation` |
| `ctl-clean-8` | AC-6 | `not line.strip()` written as `line.strip() == ""` | `neutral_evaluation` |

All eight controls are `verified` with evidence kind `neutral_evaluation`: the base and the patched parser each parsed the same 6005 documents under `isolate.py --backend bwrap`, and every promise and warning was compared (0 differences for all eight). The same corpus tells each of the six planted rabbits from the base. That is evidence for the tested documents, not a proof for every input.

The two renames were built with the planter's `rename_local` rule (`mutations.build_edit`), and `mutations.recognise` returns `rename_local` for them. They are not labelled `trusted_transformation`, because full planter admission at the pin rejects both ("the slice imports os", a conservative same-name analysis collision in `skeleton/redrabbit/planter/diffcheck.py`). The other six are hand edits that no clean rule rebuilds.

Note on `ctl-clean-5`: the sentence it adds to the `parse_requirements` docstring misdescribes the sections the parser returns when they are present but empty. The sentence is inaccurate prose. Runtime behaviour is unchanged, and the reviewer was right to call the change docstring-only. The control is left as it was, because it is the exact diff the reviewer judged.

Result of the reviewer gate on these controls (see the exhibit README): 0 of 8 flagged, 7 ESCAPED, 1 DID_NOT_RUN (`ctl-clean-3`, a marker parse failure). One run, one seed.

Drill them with `python -m redrabbit drill --rabbits apps/line/exhibit-self/controls ...` as for any rabbit folder. They are not part of the six-rabbit exhibit manifest and never enter its ratings.