# Sign-off of the escapes

Maintainer fills this file after the acceptance run. Read each rabbit that escaped a gate (its diff in the plant folder, its Clause_Quote and the Promise text) and write one line per escape, in this form:

```
<rabbit id>: real bug | equivalent mutant | wrong clause, <date>, <name>
```

Choose exactly one of the three results, write the date as `YYYY-MM-DD` and sign with the name `Maintainer`.

`check_acceptance.py` counts only a line of this form with one result, a date and the name Maintainer. An escape with no such line is listed as `unsigned`.

## Signed escapes

(none yet)