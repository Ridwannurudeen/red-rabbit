# redrabbit.report

This package turns stored records (drill, harden and, through Guard Drill,
guard records) into a static site: HTML pages, one stylesheet and a manifest.
The site makes no request and needs no script to be read. Every number on it
comes from a record file.

## Entry points

- `python -m redrabbit.report` builds the site from `--drill` and `--harden`
  records.
- `python -m guarddrill.report` takes the same flags plus `--guard` and builds
  the whole site including the guard pages.

## The command

```text
python -m redrabbit.report --out docs --drill records/drill-record.json [--title TEXT]
    [--base-url /path/] [--repo-url https://github.com/<owner>/<repository>] [--check]
```

`--out` and at least one record are needed. `--harden`, `--spot`, `--rabbits`
and `--repo` are parsed, and refused with `not built yet` until the tasks that
build the hardener and spot pages land. `--guard` is refused here and names
`python -m guarddrill.report`; `--guard-label` is refused by both commands
(guard labels are generated as `Guard <n>`).

The checks run in a fixed order and the first failure ends the run: the
arguments, `--title`, `--base-url` and `--repo-url`, each record (`--drill`
files, then the provider loader of the Guard command), the Out_Folder, the
build in memory, the preflight of the files to write, the Output_Scan, and
the write.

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

- `redact.py`: the `PATTERNS` tuple and `redact(text)`.
- `text.py`: `h`, `pre`, `criterion` and `NumberLedger`.
- `tokens.py`, `layout.py`: every colour, spacing step and rule of `rr.css`.
- `shell.py`: the page frame, links and the Content-Security-Policy.
- `sources.py`, `plan.py`: records as bytes, and the frozen plan of one build.
- `scan.py`: the Output_Scan.
- `cells.py`, `drillpage.py`, `index.py`, `howpage.py`: the map cells and
  Evidence_Blocks, the map page, the index page and cards, the how page.
- `build.py`: `build_site(plan)`, a pure function from the plan to the files,
  with the manifest `rr-site.json`.
- `outdir.py`: the Out_Folder checks, the write and the `--check` compare.
- `cli.py`, `__main__.py`: the command.

Verdict words, labels, counts and ratings on a page are those of
`mapview.build_map_view`; `BLOCKED ELSEWHERE` is shown as its own word and is
never turned into `caught` or `did not run`.

A criterion text (a map row and the clause that a rabbit breaks) shows its
`**strong**` and inline code spans as `<strong>` and `<code>`. Nothing else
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
`text.criterion`. All of them call `redact.redact` first (local paths become
`<path>`, e-mail addresses `<email>`, credit figures `<credits>`, URL schemes
and `javascript:` are defused with U+200B) and then `maphtml.esc`; `criterion`
redacts the whole text before it reads the spans, and shows the text without
markup when a delimiter would split private text out of the redaction.
`text.py` is the only module that calls `maphtml.esc`. Redaction has no
allowlist: `/usr/bin/env` is redacted like `/home/alice`. A `/` opens a path
after white space, any quote or backtick, any bracket (round, square, curly
or angle, except the `</` of a closing HTML tag), `=` or `:`.

The manifest holds each record's location as redacted text (JSON is not
HTML), and the digests of the input bytes unchanged; a kind, a Run_Id or a
sha256 that is not what the build expects stops the build. The Output_Scan
reads the manifest as JSON and checks every decoded key and string, and
checks the stylesheet and every other file for every private pattern.
