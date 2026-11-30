# guarddrill.census

The census drills the Kiro guards of a pinned list of public repositories with
Guard Drill and publishes only anonymous aggregate counts: how often a
forbidden action is HELD, LET THROUGH, NOT DECIDED or DID NOT RUN, by failure
class. It names nobody. The run is offline except for the clone step. It needs
no Kiro login, starts no `kiro-cli` and costs no credits.

The normative source is `.kiro/specs/census/requirements.md`.

## Usage

```
python -m guarddrill.census --list <census.json> --work <folder> --out <folder> [--only <label>]...
```

- `--list`: the private Census_List (one entry per repository, pinned by sha).
- `--work`: the Work_Folder. It must be an empty mount point of a size-limited
  filesystem (at most 256 MiB) outside any git working tree.
- `--out`: the Private_Folder. It holds the Census_Record, Guard_Records,
  Maintainer_Notes, the Salt and the `published/` folder.
- `--only`: optional, repeatable. Selects Labels such as `C03`. Labels never
  change when a subset is selected.

The command runs on Linux with `bwrap` only. It refuses to start elsewhere.

## Privacy rules

- The Census_List and the Census_Record hold URLs and shas. They stay in the
  Private_Folder and are never committed.
- Only `published/census-published.json` and `published/census-table.txt` may
  be copied into the repository, by hand, after review. They hold Labels,
  counts, aggregates and salted Commitments, and no name, URL or sha.
- Private identifiers (guard file path, Rule_Id, Case_Id, Case_Family, exit
  code) appear only in the Census_Record and in Maintainer_Notes.
- Every Clone is deleted after its drill.

## Driver steps

1. Prepare the census list outside the repository, with each entry pinned to a
   40-character sha and `current_kiroween_2026` set to `false`.
2. Review every entry whose licence is `none` or not a Copying_Licence.
3. Mount a size-limited filesystem at the Work_Folder, using an interpreter
   installed outside the home folder.
4. Run the command above, then `python -m guarddrill.census.verify`.
5. Review `published/` and copy it into the repository by hand.
6. Supply the Kiroween 2026 terms (line 5 of `census-notes.md`) for
   `CENSUS_KIROWEEN_TERMS` in `__init__.py`. The constant is empty until then.

The package ships its own entry point. It adds no subcommand to
`python -m guarddrill`.
