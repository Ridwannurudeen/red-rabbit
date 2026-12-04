# Tasks: Redaction check (live)

- [x] 1. Write requirements, design and tasks _Requirements: all_
- [x] 2. Decision spans in `redact.py`, untraced entry points unchanged _Requirements: R-1..R-3_
- [x] 3. Decision spans in `scrub.py`, untraced entry points unchanged _Requirements: R-1, R-2, R-4_
- [x] 4. Public fixture profile _Requirements: R-5_
- [x] 5. `redactioncheck.py`: validation, limited worker, profiles, handler _Requirements: R-6..R-11, R-14_
- [x] 6. Page builder, one script, opt-in how link _Requirements: R-12, R-13_
- [x] 7. Tests: unit, property, per-profile, page _Requirements: R-1..R-14_
- [x] 8. Run each test file on Windows and in WSL; write REPORT.md
- [x] 9. Keep the page script and its words out of the site vocabulary (`report/redactionpage`); default `redact()` and how page equal trunk _Requirements: R-2, R-13_
- [x] 10. `shift-text` reads line ends like the stored-report reader; highlights keep original offsets _Requirements: R-4, R-9_
- [x] 11. Highlights: a dropped `./` is its own change, a typed `[x]` stays outside merged ranges, truncation covers all removed text _Requirements: R-1, R-4_
- [x] 12. The page says unchanged only when the output equals the submitted text _Requirements: R-12_
- [x] 13. Kill and reap the worker from the first line after spawn _Requirements: R-7, R-14_
- [x] 14. Strict reply validator: exact fixture version, findings of the profile, refusal over `[0, len(text))` _Requirements: R-8, R-14_
- [x] 15. One physical-line split for the line count and the line length, in the service and the page _Requirements: R-6, R-12_
- [x] 16. Run the round 1 test files on Windows and in WSL; write REPORT.md
