# Tasks: Break the guard (live)

- [x] 1. Write requirements, design and tasks _Requirements: all_
- [x] 2. Extract `decide_kiro` and `HostFacts` in `_guard.py`; run the hook regression files _Requirements: G-1, G-2, G-3_
- [x] 3. Fixture `guardfixture.py` with `FixtureFacts` _Requirements: G-4_
- [x] 4. `guardlive.py`: validation, handler, evidence _Requirements: G-5, G-6, G-7, G-8_
- [x] 5. Page builder, one script, challenge cards, opt-in link in `guardsite.py` _Requirements: G-9, G-10_
- [x] 6. Tests: unit, property, acceptance, records, page, adapter _Requirements: G-1..G-11_
- [x] 7. Run each test file on Windows and in WSL; write REPORT.md
- [x] 8. Fix round 1: the fixture lookup refuses a dot component after a file or in a directory that cannot be searched (ENOTDIR, EACCES), with parity cases in the POSIX sweep _Requirements: G-4_
- [x] 9. Fix round 1: the fixture lookup enforces the 255-byte name limit (ENAMETOOLONG, UTF-8 bytes), with parity cases at 255 and 256 bytes _Requirements: G-4_
- [x] 10. Fix round 1: guardlive decides only paths of the published fixture vocabulary; any other spelling gets the fixed 422 _Requirements: G-5, G-7_
- [x] 11. Fix round 2: the published vocabulary is derived from the tree, its absolute link targets and the examples, so it equals the page data (the displayed network link target is decided as read.network); size tests assert the over-limit error from validate_body _Requirements: G-5, G-7_
