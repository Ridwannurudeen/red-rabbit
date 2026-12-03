# guarddrill.report

The Guard Drill pages of the hosted report. They turn one stored Guard_Record
into one static page, `guard-<n>.html`, inside the shell of `redrabbit.report`.
They read a record file and nothing else: no scanner, guard, replay, Kiro,
sandbox or network is started.

## Command

The design defines the command as:

```
python -m guarddrill.report --out <folder> --guard <guard-drill-record.json> [--guard <...>] [other report flags]
```

It takes every flag of `python -m redrabbit.report` plus the repeatable
`--guard`.

`cli.py` parses the `--guard` values once (`parse_known_args`) and passes every
other argument to `redrabbit.report.cli.main` together with a loader closure. The
skeleton calls the loader at step 3 of its check order, which reads each
Guard_Record, builds one `GuardProvider` per record and labels it `Guard 1`,
`Guard 2`, and so on. A record that cannot be read or decoded exits with code 2
and names the argument, the file and the path of the faulty key; nothing is
written. `--guard-label` is refused with exit code 2 on both commands, because
labels are generated as `Guard <n>`.

## Modules

- `guardsite.py`: `GuardPairProvider(before, after)` for `--site-v2` (Requirement 23.13). Two
  `--guard` records (before, after) give one page, `guard.html`: the probe `P-RULES-DEL` before
  and after, the holes still open and the exit code of `guarddrill.compare.compare`, and "Crack
  the Hook", which lists only the probes the records hold and shows their recorded CLI and IDE
  words. Its one script is checked by the scan byte for byte.
- `guardview.py`: `build_guard_view(record, label)` builds the Guard_View. Every
  count comes from `guardmap._contributions`, the function that
  `guardmap.render_map` counts with, so the page and the text table agree.
  Layer ratings come from `redrabbit.promisemap.gate_rating`, called as
  `ratings.py` calls it.
- `guardpage.py`: the page markup from a Guard_View.
- `provider.py`: `GuardProvider`, with its `SourceInfo`, its index `Card` and
  its page.

## The label rule

A guard is named `Guard <n>`, with `n` the 1-based position of the `--guard`
argument. The label is generated. No record field and no flag sets it, and the
project name is never shown.

## What the page shows

The page is laid out like the promise map of `redrabbit.report`, with the same
shell, tokens and classes, so it reads as part of the same site.

- A header strip: start time, HEAD, platform, the isolation backend and
  self-test result, and whether the IDE reading is confirmed.
- "Verdict by layer": one card per discovered layer, as the map page has one
  per gate: the rating, the CLI count of each Outcome word, and what the record
  holds as execution evidence for the layer (see below). A layer with a LET
  THROUGH case links to its first LET THROUGH cell.
- The guard map: Rules as rows (`R01`, `R02`, ...) with the layer and the
  event, capability or git hook name of the Rule, and one column for each case
  family of `guardmap.COLUMNS`. A cell shows the Outcome words with their
  counts in a pill, or `-` when the Rule has no case in that family. A pill
  opens a full-width row with one entry per case: a heading chosen by the case
  kind, the forbidden action in fixed words chosen by the recorded family and
  kind, the family and kind, the CLI word, the IDE word, the layer that decided
  (or `No decision recorded`) and whether the case came from a replay or a live
  session. On a narrow desktop window the map scrolls sideways; on a phone it
  stacks.
- Colour: a cell that holds LET THROUGH carries the accent class, and nothing
  else does. Other words differ by the form of the pill: only HELD or ALLOWED
  is a solid outline, only NOT DECIDED a dashed one, only DID NOT RUN a dotted
  one, any other mix (a BLOCKED control included) a plain outline.
- The cases whose CLI and IDE words differ, and the label
  `per documentation, not confirmed` when the IDE reading is not confirmed.
- The legend, and the fixed note on how each layer's readings are made.

### Attribution

A case is counted under the Rule of its row, using the CLI and IDE words that
the record holds for that Rule (an `also` attribution carries its own words).
"Layer that decided" names the layer of the Rule that the record shows as
deciding the entry: the first contribution (the entry's own Rule, then each
`also` attribution, in recorded order) whose recorded word under the reading is
HELD, LET THROUGH, ALLOWED or BLOCKED. A bound Rule that was NOT DECIDED does not
decide, and a deciding `also` attribution names its own layer. A binder refusal,
DID NOT RUN, NOT DECIDED with no deciding `also` and a deliberate config-absent
probe show `No decision recorded`. When the two readings support different
answers, each reading is stated by itself. Nothing is recomputed.
Layer lines count the CLI words of every case whose Rule exists, over all
families. A case in a family outside `guardmap.COLUMNS` has no table cell and
still counts in its layer line, as it does in `ratings.py`.

### Discovered and executed

A discovered layer is not a run. The index card lists only the layers with
recorded execution evidence: a recorded word other than DID NOT RUN under either
reading, which means a gate answered, even when no Rule decided. A binder refusal
records DID NOT RUN, so it is not evidence. The page still lists every discovered
layer, with its count and rating, and says what the record holds for it:

- `a rule of this layer decided`: a case names the layer as the layer that
  decided, under either reading;
- `probe answers only (the guard configuration was removed on purpose or
  absent), and no rule of this layer decided`: every gate answer of the layer is
  a deliberate probe or ran with the configuration absent, by the entry's flag
  or by the `layer_evidence` of a matching engine answer;
- `a gate answered, and no rule of this layer decided`: any other answer;
- `none recorded`.

A page with no Rule rows says `No rules recorded`, whatever the findings hold.

## What the page leaves out, and why

The page never shows the project name, `guard_file`, `rule_id`, `command`,
`matcher`, a hook payload, a `reason`, a `deciding_step`, a Finding message, a
note, an engine command or the `claim` of an engine rabbit. The claim is built by
the binder from the case id, the first line of the case note (the shipped notes
hold literal commands) and the raw rule id, then cut at 400 characters, so it is
not safe narrative; the page uses fixed wording chosen by the recorded family and
kind instead. Row headings and case metadata are shown only when they are values
of the native vocabularies (hook events, capability or captured tool names, git
hook names, case families, kinds and sources). Anything else appears as a fixed
neutral word. The Guard_View has no field for the private values, so they are
never read into the page. Record text that does appear (the label, the dates,
the platform and the isolation line) passes through `text.h`: local paths,
e-mail addresses and credit figures are replaced and the result is escaped.
