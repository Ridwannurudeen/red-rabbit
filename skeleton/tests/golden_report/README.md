# golden_report

The files in this folder are the stored output of `skeleton/tests/test_report_golden.py`: the index page, the map page, the hardener page, the spot page, the how page, the stylesheet and the site manifest, each built from a small fixed record.

The test compares the freshly built bytes with these files, byte for byte. A difference fails the test.

Regenerate a file by hand only, and only after a person has read the difference and agrees that the new output is right. Run the build that the test names for that file, write its output here, and review the change before you commit it. No test and no tool writes to this folder.

Files are UTF-8 with no byte order mark and LF line endings.
