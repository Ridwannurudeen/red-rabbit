"""Regressions for mode-only patch sections."""

from __future__ import annotations

import pytest

from redrabbit.report import spot


@pytest.mark.parametrize("mode", ["new file mode", "deleted file mode"])
@pytest.mark.parametrize("path", ["empty.py", "real.py"])
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_a_mode_only_section_does_not_classify_the_next_plain_diff(mode, path, newline):
    prefix = f"diff --git a/{path} b/{path}\n{mode} 100644\nindex 0000000..1234567\n"
    plain = "--- a/real.py\n+++ b/real.py\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n"
    patch = (prefix + plain).replace("\n", newline)
    assert spot.parse_patch(patch) == spot.parse_patch(plain)
    files, forbidden = spot._parse_patch(patch)
    assert [file.path for file in files] == ["real.py"]
    assert forbidden == {"real.py": [range(0, 3)]}
    round_ = spot.build_round("r", patch, lambda path: "a\nb\nc\nx\ny\nz\n")
    assert isinstance(round_, spot.Round)
    assert round_.rabbit_lines == ("a", "B", "c")
    assert round_.decoy_lines == ("x", "y", "z")


@pytest.mark.parametrize("mode", ["new file mode", "deleted file mode"])
def test_real_new_and_deleted_sections_keep_their_classification_and_old_ranges(mode):
    if mode == "new file mode":
        old, new = "/dev/null", "b/real.py"
        hunk = "@@ -0,0 +1,3 @@\n+a\n+b\n+c\n"
        forbidden = {"/dev/null": [range(-1, -1)]}
    else:
        old, new = "a/real.py", "/dev/null"
        hunk = "@@ -1,3 +0,0 @@\n-a\n-b\n-c\n"
        forbidden = {"real.py": [range(0, 3)]}
    patch = f"diff --git a/real.py b/real.py\n{mode} 100644\n--- {old}\n+++ {new}\n{hunk}"
    assert spot._parse_patch(patch) == ((), forbidden)
    assert spot.build_round("r", patch, lambda path: "a\nb\nc\nx\ny\nz\n") == spot.Skip("no hunk of 3 to 40 lines")
