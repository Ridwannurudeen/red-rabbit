# ESCAPES: planted changes the test gates failed to catch

Four planted changes escaped both gates (the `examples` arm with 26 tests and the `full` arm with 28 tests). Each card states the promise the change breaks, the one-line change, the diff hunk, the input that sets the two apart, and the two outputs. The two planted changes the gates did catch are listed at the end.

## sc-rabbit-1 (AC-1)

Promise. One promise per numbered criterion: "it SHALL never split a criterion across multiple promises".

Change. `_scan` treats an indented numbered line as the start of a new criterion.

Diff, from `sc-rabbit-1.diff`:

```
-        if line[0] not in " \t":
+        if line[0] not in " \t" or _CRITERION_START_RE.match(line.lstrip(" \t")):
             if _BOUNDARY_RE.match(line):
                 flush()
                 index += 1
                 continue
-            match = _CRITERION_RE.match(line) if _CRITERION_START_RE.match(line) else None
+            body = line.lstrip(" \t")
+            match = _CRITERION_RE.match(body) if _CRITERION_START_RE.match(body) else None
             flush()
```

Input:

```
## Acceptance Criteria
1. a
   2. b
```

Clean output: one promise with id `1`, whose text is `1. a` plus the indented line.

Planted output: two promises with ids `1` and `2`.

All 28 tests stayed green.

## sc-rabbit-2 (AC-2)

Promise. A bracket label becomes the id: "the parser SHALL use that label verbatim as the promise id".

Change. `_legacy_id` returns the bracket label upper-cased instead of as written.

Diff, from `sc-rabbit-2.diff`:

```
 def _legacy_id(label: str | None, number: str) -> str:
-    return label or number
+    return label.upper() if label else number
```

Input:

```
## Acceptance Criteria
1. **[ac-1]** a
```

Clean output: promise id `ac-1`.

Planted output: promise id `AC-1`.

All 28 tests stayed green.

## sc-rabbit-3 (AC-3)

Promise. Promise text is "reproduced verbatim with no normalisation, trimming, or reformatting".

Change. `flush` strips trailing whitespace from the last line of the promise text.

Diff, from `sc-rabbit-3.diff`:

```
             *head, (last, _) = current_lines
-            body = "".join(line + ending for line, ending in head) + last
+            body = "".join(line + ending for line, ending in head) + last.rstrip()
```

Input:

```
## Acceptance Criteria
1. a  
```

(The line `1. a` ends with two spaces.)

Clean output: text `1. a` followed by two trailing spaces.

Planted output: text `1. a` with the two spaces removed.

All 28 tests stayed green.

## sc-rabbit-5 (AC-6)

Promise. Unparseable lines must not vanish: "it SHALL never silently discard any line from the Acceptance Criteria section".

Change. `_scan` drops an indented line that belongs to no criterion without adding a `ParseWarning`.

Diff, from `sc-rabbit-5.diff`:

```
         if current_id is None:
-            result.warnings.append(
-                ParseWarning(
-                    message=f"Indented line outside any criterion: {line!r}",
-                    lines=[number],
-                )
-            )
             index += 1
             continue
```

Input:

```
## Acceptance Criteria
  stray
1. a
```

Clean output: one promise and one warning.

Planted output: one promise and no warning.

All 28 tests stayed green.

## Caught planted changes

### sc-rabbit-4 (AC-4), caught

Promise. The parser SHALL "record the 1-based line number in the source file at which that criterion begins".

Change. `_scan` records the 0-based line index as the source line.

Input: `## Acceptance Criteria`, then `1. a`. The clean module records source line 2; the planted module records source line 1.

The AC-4 tests read the recorded source line, so they fail on the planted module. Both gates caught this one.

### sc-rabbit-6 (AC-7), caught

Promise. "the parser SHALL return an empty promise list and one `ParseWarning`".

Change. `parse_requirements` returns an empty promise list with no `ParseWarning` when the file has no Acceptance Criteria section.

Input: `# T`. The clean module returns no promise and one warning; the planted module returns no promise and no warning.

The AC-7 tests assert the warning is present, so they fail on the planted module. Both gates caught this one.
