# redrabbit.report

This package turns stored records (drill, harden and, through Guard Drill,
guard records) into a static site: HTML pages, one stylesheet and a manifest.
The site makes no request and needs no script to be read. Gate results come
from record files. The featured self-drill's line coverage is a separate measurement
documented in `apps/line/exhibit-self/README.md`, Results, at the exhibit pin;
the finding is bound to the exact self-drill record digest in `index.py`.
Unchanged spot code excerpts, including their digits, come
from the committed file in `--repo` at the drill's `base_commit`.

## Entry points

- `python -m redrabbit.report` builds the site from `--drill` and `--harden`
  records.
- `python -m guarddrill.report` takes the same flags plus `--guard` and builds
  the whole site including the guard pages.

## The command

```text
python -m redrabbit.report --out docs --drill records/drill-record.json [--harden harden-record.json]
    [--spot records/drill-record.json --rabbits <Rabbit_Folder> --repo <git working tree>]
    [--after apps/line/exhibit-self/results-after/drill-record.json]
    [--title TEXT] [--base-url /path/] [--repo-url https://github.com/<owner>/<repository>] [--check]
```

`--out` and at least one record are needed. `--drill` and `--harden` repeat.
`--guard` is refused here and names `python -m guarddrill.report`;
`--guard-label` is refused by both commands (guard labels are generated as
`Guard <n>`).

`--spot` names one of the `--drill` files (the bytes must be identical) and
needs `--rabbits` and `--repo`. The Rabbit_Folder is read with
`manifest.parse_manifest` and every code rabbit must have a matching diff.
Empty folders, duplicate record rabbit ids, a difference or an unknown id
exit with code 2. `gitblob.BlobReader` validates the full commit id once,
rejects tree and symlink entries, and checks each blob's byte size before
requesting its content by full object id through `_guard.run_git`.
Every read opts into `_guard.run_git(max_output_bytes=...)`, which scrubs
inherited `GIT_*` overrides, checks the repository's own `.git` entry, and
enforces the shared hook, fsmonitor, replacement-object and transport policy.
Git runs in a git dir written for each read, with only the repository's
validated object store, so no config, ref or worktree file of `--repo`
reaches it; the object format follows the commit id's length.
Only exact object queries run; filters and textconv are never requested.
Metadata is capped at 131072 bytes and blob content at 2000000 bytes. The
size check precedes the content read, which captures at most its cap plus
one byte before UTF-8 replacement decoding. Standard error is discarded;
overflow or timeout kills and reaps the child. Any refusal fails closed.

`--after` is optional and requires `--spot` to name the exact before self-drill
record among the `--drill` inputs. Both record digests are pinned in `index.py`.
It adds the after record as the next drill map unless its bytes are already
listed by `--drill`. The index compares each test gate's caught changes, rating,
baseline tests executed and separately measured coverage of `parser.py`.
Coverage measurements from the exhibit Results are bound to each exact digest.
Spot always uses the before record. The how page names both setup commits and
the parser pin, and its rebuild command includes `--after`.

### Publishing the repository's own site: the sidecar

The command reads the Privacy_Sidecar `<record>.<sha256 prefix>.privacy.json` that
lies beside each `--drill` record. With no sidecar the Tracked_List is empty, and
the site shows `<path>` for the spec folder and `<redacted>` for ids such as `AC-1`
and for spec words. The rebuild command needs no extra flag: the sidecars are
committed beside the records and found by name. Write them again, for each
`--drill` record, whenever a record or a tracked file changes:

```text
python -m redrabbit.tracked --repo . --record apps/line/exhibit-self/results-before/drill-record.json --public HEAD
```

`--public REV` takes the Tracked_List from `git ls-tree -r` of the repository itself
(and of the record's base commit when the repository holds it), and the Identifier_Set
from the NAMEs of the tracked Python source, the record's patches, and the words and ids
of the tracked spec files. The allowlist, the scan and the Redaction are unchanged;
a Login_Name, a home or temp path, a credit figure and a non-public hex value are still
removed. The git calls take about two minutes per record. Run the build, then `--check`.

The checks run in a fixed order and the first failure ends the run: the
arguments, `--title`, `--base-url` and `--repo-url`, each record (`--drill`
files, `--harden` files, then the provider loader of the Guard command), the
links between them (a hardener record to the drill whose sha256 is its
`record_sha256`) and the `--spot` inputs, the Out_Folder, the build in memory,
the preflight of the files to write, the Output_Scan, and the write.

## Site v2 (`--site-v2`, Requirement 23)

`--site-v2` builds the public site of this repository instead of the v1 page set: `index.html`
(Play), `line.html`, `guard.html`, `cachetools.html` and `how.html`, linked by file name only,
with one `Repo` link per page. It needs the seven exhibit records as `--drill` (found by sha256,
`exhibit.py`), `--spot` (the self-drill before record), `--rabbits`, `--repo`, `--controls` (the
clean-control folder, checked against its record and `evidence.json`, `controls.py`) and
`--repo-url`; the Guard Drill page needs `python -m guarddrill.report` with the two guard records.
`--spot-ref <commit>` names the commit whose blobs the code cards are checked against (default: the
record's `base_commit`); the public build uses the exhibit pin, so a fresh clone can run it. The
rounds of the game are chosen from a fixed seed among the candidates whose code card the Redaction
leaves unchanged (`rounds.py`). The allowlist, the scan, the sidecars and `--check` are those of v1;
the scan takes each page's script by exact bytes. The command that `docs/` is built with is printed
on `how.html` and run with `--check` by the `site` job of `.github/workflows/ci.yml`.

## The hardener page and the spot page

`hardenread.py` reads a Harden_Record (hardener data model, version 2) with
its own checks and imports nothing from `redrabbit.hardener`. It reads only the
keys the page uses and names a missing or mistyped key as a path
(`promises[1].proofs.base.result`); `repo`, `planter_out`, `record_file`,
`usage`, `session` and the other private keys are never read. `base_commit`
must be a full lowercase hexadecimal commit id. A `CLOSED`
promise with a proof that is not `passed` is refused (exit code 2). The
hardener page shows the state words, the failing proof, the four proofs, the
fresh rabbits, the proposed test diff only when the file beside the record has
the recorded sha256, and links to the escaped `examples` and `full` cells of a
`--drill` whose sha256 is the record's `record_sha256`.

`spot.py` parses a patch and picks, for each code rabbit, an unchanged hunk of
the same file and size as a decoy; `spotpage.py` writes `spot.html`: two
numbered code blocks per round, with the rabbit's diff, claim, criterion and
verdicts in a closed `<details class="rr-reveal">`. The page works with no
script; `SPOT_SCRIPT` (under 1000 bytes, covered by the CSP hash) only adds a
ten-second count.

| Exit code | Meaning |
|---|---|
| 0 | the site was written, or `--check` found no difference |
| 1 | a write failed, the Output_Scan found a construct, or `--check` found a difference |
| 2 | an input was refused; nothing was written |

Standard output lists each file written (relative to the Out_Folder, the
manifest last) and then `Pages: <n>`. With `--check` it lists
`differs: <file>`, `missing: <file>` and `extra: <file>`. Messages go to
standard error.

`--check` writes nothing and repairs nothing. It refuses (exit code 2) only
what a run would refuse about the folder itself: an Out_Folder that a run may
not use, a previous `rr-site.json` that fails its schema, and a link or
reparse point at the Out_Folder or at a file name. A foreign file, a folder or
a missing file at a Site name, the manifest included, is a difference (exit
code 1), so a folder that lacks only `rr-site.json` reads `missing: rr-site.json`.

The repository's existing `docs/CONTAINMENT.md` can coexist with the generated
site only at the exact public-content sha256 pinned in `outdir.py`. The check
reads it through the same no-follow, stable-file checks as managed files, but
never adopts, rewrites or lists it in the generated manifest. Changed contents,
another Markdown file, a link, or a non-file still counts as extra.

## The how page and its rebuild command

The how page gives the command that rebuilds the site, written for
PowerShell: `--out docs`, each record by its path in the repository, and the
`--title`, `--base-url` and `--repo-url` that the site was built with (a
default value needs no flag). Every value is one single-quoted PowerShell
string with each quote doubled, so no character of a file name or a title is
run as code. A value that the page cannot show exactly is a fixed positional
placeholder such as `<drill-1>`, `<title>`, `<base-url>` or `<repo-url>`: a
record held outside the repository, a value that redaction would change (a
web address always is), and a value with a character outside printable ASCII,
a double quote, a backslash, an angle bracket or a leading `-`. The page then
calls the command a template and says what replaces each placeholder. No
private value is encoded to get past the privacy rule.

Spot builds also include `--spot`, `--rabbits`, `--repo` and any `--after`, resolved from
the output repository root. An input outside that root or one that cannot
be shown exactly becomes `<spot>`, `<rabbits>` or `<repo>`, with an explanation.
Record locations in a spot build use the same output root, including when
a record belongs to a nested repository. The printed `--check` command
compares the complete site, including the spot page.

## The output folder

`outdir.py` owns every write. Inside a git working tree the only folder
allowed is `docs/` of that tree; anything else in a tree, and anything
inside `.git`, is refused. A folder outside every tree is allowed. Before the
first write the command validates a previous `rr-site.json` strictly (exact
keys, generated flat file names only, no separator, `..`, drive or UNC form,
no link), checks every name of the new site against the same flat-name rule,
refuses an Out_Folder or a target that is a symbolic link or a Windows
reparse point, and refuses a file that has a Site name but is not listed by
the previous manifest. Files are written through a temporary file and
`os.replace` (`outfiles.write_text_file`; a busy file is retried a few times),
stale files of the previous manifest are removed after the new files, and
`rr-site.json` is written last. Files that no manifest listed are never
touched.

The check pins the identity of the Out_Folder (or of its nearest existing
parent folder). Before every write, delete and retry, and after every write,
the run checks that the folder is still that folder, still no link, and still
at its resolved path, and checks the target again: a name that the previous
manifest does not list must still be absent, so a foreign file that appears
during the run is never overwritten. When a write fails, the run takes back
the new files it created that are still its own (same file, same bytes); it
leaves foreign files, files that changed after it wrote them, and the outputs
that the old manifest still lists. The next run then starts clean.

What this cannot promise: between the last check of one step and its system
call, a process that can write to the parent folder could still swap the
folder or create a target. Python has no folder-handle-relative rename on
Windows, so that window of one system call stays open; the run stops at the
next check and never deletes what such a swap redirected. A run that is
killed takes nothing back, and the next run refuses its new files as foreign
until a person removes them.

## Modules

- `allow.py`, `_words.py`, `generator.py`: the allowlist (the Privacy_Record, the atom
  rules, the vendored wordlist and the words of the builder's own strings).
- `publicsrc.py`: the words of text that the repository already publishes (committed specs, the two
  exhibit folders, the pinned cachetools context, the README), read as git blobs of one pinned commit.
- `redact.py`: `redact(text)`, one linear pass of set lookups, no `re`.
- `privacyfile.py`: Login_Names, Known_Private_Values and the Privacy_Sidecar reader.
- `text.py`: `h`, `pre`, `criterion` and `NumberLedger`.
- `tokens.py`, `layout.py`: every colour, spacing step and rule of `rr.css`.
- `shell.py`: the page frame, links and the Content-Security-Policy.
- `sources.py`, `plan.py`: records as bytes, and the frozen plan of one build.
- `scan.py`: the Output_Scan.
- `cells.py`, `drillpage.py`, `index.py`, `howpage.py`: the map cells and
  Evidence_Blocks, the map page, the index page and cards, the how page.
- `hardenread.py`, `hardenpage.py`: the Harden_Record reader and the hardener page.
- `gitblob.py`, `spot.py`, `spotpage.py`: hardened object reads, the rounds
  of "spot the rabbit", and its page.
- `build.py`: `build_site(plan)`, a pure function from the plan to the files,
  with the manifest `rr-site.json`.
- `outdir.py`: the Out_Folder checks, the write and the `--check` compare.
- `cli.py`, `__main__.py`: the command.

Verdict words, labels, counts and ratings on a page are those of
`mapview.build_map_view`; `BLOCKED ELSEWHERE` is shown as its own word and is
never turned into `caught` or `did not run`.

Criterion text names the clause a rabbit targets. It shows `**strong**`
and inline code spans as `<strong>` and `<code>`. Nothing else
of Markdown is read: raw HTML, a link or an image stays text.

A provider (the Guard_Site_Builder) is of kind `guard`, and each of its cards
announces one page `guard-<n>.html` that it must emit; a provider emits
exactly the pages its own cards announce, and any other name is refused.
When the Site holds a guard page, `rr.css` also holds the guard map grid
(`layout.stylesheet(..., guard=True)`): a Rule column, a layer column and one
column per case family, with the same pills and full-width evidence rows as
the map page. A Site without a guard page gets the same `rr.css` as before.

## Privacy rule

Record text reaches markup only through `text.h`, `text.pre` and
`text.criterion`. All of them call `redact.redact` first and then `maphtml.esc`;
`criterion` redacts the whole text before it reads the spans, and shows the
text without markup when a delimiter would split private text out of the
redaction. `text.py` is the only module that calls `maphtml.esc`.

The Redaction is an allowlist (Requirement 15). Text is read as chunks (runs
of characters other than space and LF) and atoms (runs of `[A-Za-z0-9_]`). A
chunk with a character outside printable ASCII and four symbols is replaced
whole. A chunk with `/`, `\` or `~` passes only as a path of the Tracked_List
(the drilled repository's `git ls-tree` at base_commit, from the
Privacy_Sidecar that `python -m redrabbit.tracked` writes beside the record),
and is `<path>` otherwise; a chunk with an address is `<email>`. An atom passes
only as a number, a recorded or computed digest, an exact generated guard rule
label (`R01`, `R02`, ... for the rule positions in this build), a name of the tracked source or the patches, a
Python or pytest word, a word of the vendored list or a word of the builder's
own strings; anything else is `<redacted>`. Hexadecimal atoms of at least twelve
characters, including all-digit and all-letter values, need exact digest provenance;
identifiers, generator words and tracked paths cannot override this rule. Quoted
local parts and dotted names after `@` are treated as addresses even when their
words are identifiers. A credit line holds `credit` anywhere inside an atom, in
any case, or a character the redaction cannot show. Digits on that line or the
adjacent lines are `<credits>`; a path chunk with a digit is `<path>`.
No atom of a Login_Name passes, not even inside a tracked
path. The limit: a chunk that holds a path is replaced whole, so text between
two paths on one line can be swallowed.

The manifest holds each record's location as redacted text (JSON is not
HTML), and the digests of the input bytes unchanged; a kind, a Run_Id or a
sha256 that is not what the build expects stops the build. The Output_Scan
reads the manifest as JSON and checks every decoded key and string, and
asserts three things on its own, without reading the redaction's output: every
atom of every decoded text is allowed, no Known_Private_Value occurs, and no
credit figure occurs within a text node, comment, attribute, JSON string or other
text file. Private values are matched with a cached Aho-Corasick automaton, with
at most one million states and a matching prefix of at most 256 characters per
value. Exceeding the state bound refuses publication. The scan computes the file
hashes itself; it does not trust a digest merely because it appears in the manifest.
