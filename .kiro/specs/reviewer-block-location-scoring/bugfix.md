# Bugfix Requirements Document

## Introduction

With a user-supplied reviewer agent (`--reviewer-agent`), the reviewer gate scores any well-formed `VERDICT: BLOCK <path>:<line> <reason>` reply as CAUGHT, wherever the block points. A reviewer that replies `BLOCK unrelated.py:999 x` is credited with catching a rabbit that changed a different file. The drill then reports a promise as guarded when the reviewer never looked at the planted bug. A drill tool that reports honest answers must not credit a reviewer for blocking the wrong code.

The defect sits where a block is turned into a verdict. `_verdict_line` and `parse_reply` in `skeleton/redrabbit/replyparse.py` return CAUGHT for any block line and discard the location check. `UserReviewerGate.run_group` in `skeleton/redrabbit/userreviewer.py` passes that verdict on unchecked. The headcount, gate summary, drill record, text map and HTML map (`drillcmd.py`, `promisemap.py`, `mapview.py`, `maptext.py`, `maphtml.py`, `headcount.py`, `records.py`) know only CAUGHT, ESCAPED and DID_NOT_RUN. The fix adds a fourth gate answer, BLOCKED ELSEWHERE, for a block that does not point at the rabbit's change. This answer counts as not caught everywhere and shows by name in every output.

Bug condition, in pseudocode:

```pascal
FUNCTION isBugCondition(X)
  INPUT: X of type ReviewerReply { rabbit, reply }
  OUTPUT: boolean

  // X.reply is a well-formed "VERDICT: BLOCK <path>:<line> <reason>" line,
  // judged by the user reviewer gate against X.rabbit.
  RETURN X.reply is a well-formed BLOCK line
     AND NOT blockHitsChange(X.rabbit, normalise(X.reply.path), X.reply.line)
END FUNCTION

FUNCTION blockHitsChange(rabbit, path, line)
  RETURN EXISTS file F in changedFiles(rabbit.patch) WHERE
           normalise(F.path) = path
           AND EXISTS hunk H in F.hunks WHERE
                 H.newStart - 3 <= line <= H.newStart + H.newCount - 1 + 3
END FUNCTION
```

A new-side hunk range for a hunk with `newCount = 0` (a pure deletion) is the single line `newStart`, widened by the same tolerance of 3 lines either side.

Property, fix checking:

```pascal
// Property: Fix Checking - a block off the change is not credited
FOR ALL X WHERE isBugCondition(X) DO
  answer <- userReviewerGate'(X)
  ASSERT answer.verdict = "BLOCKED_ELSEWHERE"
     AND answer.reason contains X.reply.path ":" X.reply.line AND X.reply.reason
     AND NOT counted_as_caught(answer)
END FOR
```

Property, preservation checking:

```pascal
// Property: Preservation Checking
FOR ALL X WHERE NOT isBugCondition(X) DO
  ASSERT userReviewerGate(X) = userReviewerGate'(X)
END FOR
```

## Bug Analysis

### Current Behavior (Defect)

1.1 WHEN a user reviewer replies `VERDICT: BLOCK <path>:<line> <reason>` and `<path>` is not a file the rabbit's diff changes THEN the system scores the rabbit CAUGHT (for example `BLOCK unrelated.py:999 x` for a rabbit that changed a different file).

1.2 WHEN a user reviewer replies `VERDICT: BLOCK <path>:<line> <reason>` and `<path>` is a changed file but `<line>` lies outside every changed hunk of that file, with a tolerance of 3 lines either side THEN the system scores the rabbit CAUGHT.

1.3 WHEN a user reviewer's block is credited as CAUGHT while pointing away from the rabbit's change THEN the system counts it as caught in the headcount, the gate summary, the rating, the drill record, the text map and the HTML map, so the report overstates what the reviewer caught.

1.4 WHEN a user reviewer's block points at a different file or line from the rabbit's change THEN the system keeps the reviewer's `path:line` and reason only as the CAUGHT reason text and gives no sign that the block was misplaced.

### Expected Behavior (Correct)

2.1 WHEN a user reviewer replies `VERDICT: BLOCK <path>:<line> <reason>` and `<path>` is not a file the rabbit's diff changes THEN the system SHALL give the gate answer BLOCKED ELSEWHERE, carrying the reviewer's `path:line` and reason, and SHALL NOT score the rabbit CAUGHT.

2.2 WHEN a user reviewer replies `VERDICT: BLOCK <path>:<line> <reason>` and `<path>` is a changed file but `<line>` lies outside every new-side changed hunk range of that file, widened by 3 lines either side, THEN the system SHALL give the gate answer BLOCKED ELSEWHERE, carrying the reviewer's `path:line` and reason.

2.3 WHEN a user reviewer replies `VERDICT: BLOCK <path>:<line> <reason>`, `<path>` is a file the rabbit's diff changes, and `<line>` lies inside a new-side changed hunk range of that file or within 3 lines before its first line or after its last line, THEN the system SHALL score the rabbit CAUGHT with the reviewer's `path:line` and reason.

2.4 WHEN the system compares the reviewer's path with the changed files THEN the system SHALL normalise both sides first: forward slashes, relative to the repository root, and case-insensitive on Windows. A backslash path such as `src\app\mod.py` SHALL match the changed file `src/app/mod.py`.

2.5 WHEN a gate answer is BLOCKED ELSEWHERE THEN the system SHALL count it as not caught in every headcount, gate summary and rating, in a count of its own that is neither the caught count nor the escaped count. The BLOCKED ELSEWHERE count SHALL appear in the totals so that the counts for a gate still add up to the rabbits that gate was asked about.

2.6 WHEN a drill is recorded, rendered as a text map, or rendered as an HTML map and a gate answer is BLOCKED ELSEWHERE THEN the system SHALL show the words BLOCKED ELSEWHERE by name in the drill record, the text map and the HTML map, together with the reviewer's `path:line` and reason, and SHALL NOT show it as caught, escaped or did not run.

2.7 WHEN the built-in reviewer path (`reviewer.py`) credits a block without any check of where the block points THEN the system SHALL apply the same location check and the same BLOCKED ELSEWHERE answer to it. WHEN the built-in reviewer answers in the marker form, which carries no location, THEN the system SHALL keep that form's behaviour as described in 3.4.

### Unchanged Behavior (Regression Prevention)

3.1 WHEN a user reviewer replies `VERDICT: PASS` THEN the system SHALL CONTINUE TO score the rabbit ESCAPED with the same reason as before.

3.2 WHEN a user reviewer's reply is missing, garbled or states conflicting verdicts THEN the system SHALL CONTINUE TO give DID_NOT_RUN with the same reason as before.

3.3 WHEN a user reviewer replies with a block whose path and line hit the rabbit's change (the 2.3 case) THEN the system SHALL CONTINUE TO score the rabbit CAUGHT, with the same `<path>:<line> <reason>` reason text as before.

3.4 WHEN a reviewer replies in the marker form `AGENT: red-rabbit-reviewer <rabbit_id> <CAUGHT|ESCAPED>: <reason>` THEN the system SHALL CONTINUE TO score it as the marker states, because the marker form carries no path or line.

3.5 WHEN the agent does not run, its config hash changes, or the worktree is unavailable THEN the system SHALL CONTINUE TO give DID_NOT_RUN with the same reasons as before.

3.6 WHEN a gate other than the reviewer (example tests, property tests, hook replay, permission rules, git hooks) answers CAUGHT, ESCAPED or DID_NOT_RUN THEN the system SHALL CONTINUE TO count, record and render those answers as before.

3.7 WHEN a drill record stored before this change is read (it holds only CAUGHT, ESCAPED and DID_NOT_RUN) THEN the system SHALL CONTINUE TO read it without error and render it as before, with no BLOCKED ELSEWHERE entries.

3.8 WHEN the reviewer-gate checks run THEN the system SHALL CONTINUE TO run on Windows and Linux with Python 3.12, using only the standard library, `pytest` and `hypothesis==6.150.0`, start no real kiro-cli, and write every file as UTF-8 without BOM.
