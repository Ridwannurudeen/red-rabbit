# Tasks: Map your own spec (live)

- [x] 1. Write requirements, design and tasks _Requirements: all_
- [x] 2. Criteria-only projection in `mapview.py` _Requirements: M-7_
- [x] 3. `specmap.py`: validation, limited worker, JSON result, handler _Requirements: M-1..M-6, M-11_
- [x] 4. Page builder, one script, opt-in Line link _Requirements: M-8, M-9_
- [x] 5. Tests: unit, property, record parity, page _Requirements: M-1..M-10_
- [x] 6. Run each test file on Windows and in WSL; write REPORT.md
- [x] 7. Fix round 1: wall-time deadline independent of pipe I/O (single-slot test with a payload over the pipe buffer) _Requirements: M-6_
- [x] 8. Fix round 1: count worker stdout while reading, kill and reap at the 128 KiB cap (flooding-worker test) _Requirements: M-5_
- [x] 9. Fix round 1: bound JSON nesting before decoding with `wire.loads_strict` (deep-nesting test) _Requirements: M-3_
- [x] 10. Fix round 1: record parity reads spec and expected record from committed blobs and fails when either is unreadable _Requirements: M-10_
- [x] 11. Fix round 2: cleanup protection starts right after spawn in `_supervise`; join only started helpers (setup-failure test) _Requirements: M-6_
- [x] 12. Fix round 2: reject non-int ordinals and source or warning lines outside the submitted document with 502 (true, 1.0, out-of-range tests) _Requirements: M-3, M-5_
- [x] 13. Fix round 3: kill-and-reap guarantee in `map_text` in a try/finally around the whole `_supervise` call (MemoryError-after-spawn test) _Requirements: M-6_
