"""Regressions for the spot builder and page review findings."""

from __future__ import annotations

import re
import time

import pytest

from _report_g3 import PATCH_R1, fake_blob, rounds_of, spot_drill_dict
from _report_site import drill_source
from redrabbit.report import scan, spotpage
from redrabbit.report.plan import SpotInput
from redrabbit.report.redact import redact
from redrabbit.report.spot import Round, Skip, build_round, candidates, parse_patch
from redrabbit.report.text import NumberLedger


def test_candidate_search_handles_a_hostile_line_and_hunk_count_in_linear_time():
    lines = ["x"] * 50_000
    forbidden = [range(45_000 + i, 45_001 + i) for i in range(4_000)]
    started = time.perf_counter()
    got = candidates(lines, 40, forbidden)
    elapsed = time.perf_counter() - started
    assert got == list(range(44_961)) + list(range(49_000, 49_961))
    assert elapsed < 3, f"50,000 lines and 4,000 hunks took {elapsed:.3f} seconds"


def test_candidate_search_strips_each_line_once_and_clamps_forbidden_ranges():
    class CountedLine(str):
        calls = 0

        def strip(self, *args, **kwargs):
            CountedLine.calls += 1
            return super().strip(*args, **kwargs)

    lines = [CountedLine("x" if i % 3 else " ") for i in range(2_000)]
    forbidden = [range(-10, 5), range(500, 900), range(1_995, 2_100), range(10, 10)]
    expected = [
        start
        for start in range(len(lines) - 39)
        if start % 3
        and not any(r.start < start + 40 and start < r.stop for r in forbidden if r)
        and sum(i % 3 != 0 for i in range(start, start + 40)) >= 20
    ]
    assert candidates(lines, 40, forbidden) == expected
    assert CountedLine.calls <= len(lines)


def test_every_section_for_the_same_base_file_forbids_its_old_lines():
    blob = "".join(f"l{i}\n" for i in range(10))
    patch = (
        "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n"
        "@@ -1,3 +1,3 @@\n l0\n-l1\n+L1\n l2\n"
        "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n"
        "@@ -5,3 +5,3 @@\n l4\n-l5\n+L5\n l6\n"
    )
    got = build_round("r", patch, lambda path: blob if path == "f.py" else None)
    assert isinstance(got, Round)
    assert got.rabbit_lines == ("l0", "L1", "l2")
    assert got.decoy_lines == ("l7", "l8", "l9")


@pytest.mark.parametrize("kind", ["deleted", "binary"])
def test_unselectable_sections_still_forbid_every_old_line_of_the_same_file(kind):
    first = (
        "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n"
        "@@ -1,3 +1,3 @@\n l0\n-l1\n+L1\n l2\n"
    )
    if kind == "deleted":
        last = (
            "diff --git a/f.py b/f.py\ndeleted file mode 100644\n--- a/f.py\n+++ /dev/null\n"
            "@@ -1,10 +0,0 @@\n" + "".join(f"-l{i}\n" for i in range(10))
        )
    else:
        last = (
            "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n"
            "Binary files a/f.py and b/f.py differ\n@@ -1,10 +1,10 @@\n"
            + "".join(f" l{i}\n" if i != 5 else "-l5\n+L5\n" for i in range(10))
        )
    assert parse_patch(first + last) == parse_patch(first)
    blob = "".join(f"l{i}\n" for i in range(10))
    assert build_round("r", first + last, lambda path: blob) == Skip("no unchanged hunk of the same size")


@pytest.mark.parametrize(
    "prefix",
    [
        "diff --git a/a.bin b/a.bin\nBinary files a/a.bin and b/a.bin differ\n",
        "diff --git a/a.bin b/a.bin\nGIT binary patch\nliteral 0\nHcmV?d00001\n",
        "--- a/empty.py\n+++ b/empty.py\n",
    ],
)
def test_a_plain_diff_starts_a_new_file_after_a_hunkless_section(prefix):
    plain = "--- a/real.py\n+++ b/real.py\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n"
    (file,) = parse_patch(prefix + plain)
    assert (file.path, file.old_path) == ("real.py", "real.py")
    assert file.hunks[0].after() == ("a", "B", "c")


@pytest.mark.parametrize(
    "lines",
    [
        ('s = """Credits (32.50', 'of 50 covered in plan)"""', "after = 1"),
        ("before = 1", "credits:", "42.50", "after = 2"),
        ("before = 1", "42.50", "credits used", "after = 2"),
        ("before = 1", "42.50 of", "50 credits", "after = 2"),
        ("before = 1", "42.50 /", "50 credits used", "after = 2"),
    ],
)
def test_an_option_redacts_multiline_private_text_before_numbering(lines):
    ledger = NumberLedger()
    block = spotpage._block(lines, ledger)
    redacted_lines = redact("\n".join(lines)).split("\n")
    numbers = re.findall(r'<span class="rr-ln">\s*(\d+)</span>', block)
    assert numbers == [str(i) for i in range(1, len(redacted_lines) + 1)]
    assert ledger.entries() == tuple((i, "line number in a block") for i in range(1, len(redacted_lines) + 1))
    assert "32.50" not in block and "42.50" not in block and "50 credits" not in block
    assert "&lt;credits&gt;" in block
    assert scan.violations({"spot.html": block.encode("utf-8")}) == []


def test_synthetic_line_numbers_cannot_be_redacted_as_credit_figures():
    lines = ("before", "credits used", "of 5 credits", "/ 10 credits used", "after")
    block = spotpage._block(lines, NumberLedger())
    assert re.findall(r'<span class="rr-ln">\s*(\d+)</span>', block) == ["1", "2", "3", "4", "5"]
    # The record digits on a credit line are <credits> (Requirement 15.3); the line numbers are not.
    assert "credits used" in block and "of &lt;credits&gt; credits" in block
    assert scan.violations({"spot.html": block.encode("utf-8")}) == []


def test_slash_gate_and_template_punctuation_remain_distinct_text_nodes():
    data = spot_drill_dict()
    data["answers"][0]["gate"] = "/"
    data["answers"][0]["answer"]["gate"] = "/"
    source = drill_source(data)
    page = spotpage.build(SpotInput(1, rounds_of(data)), source, NumberLedger()).body
    # Under the allowlist a bare "/" is a path chunk and shows as <path> (Requirement 15.2).
    assert "<span>&lt;path&gt;</span>: <span>ESCAPED</span>" in page
    assert scan.violations({"spot.html": page.encode("utf-8")}) == []


def test_an_unanswered_round_keeps_the_real_clause_and_says_no_gate_answered():
    data = spot_drill_dict()
    data["answers"] = []
    source = drill_source(data)
    rnd = build_round("r1", PATCH_R1, fake_blob)
    assert isinstance(rnd, Round)
    page = spotpage.build(SpotInput(1, (rnd,)), source, NumberLedger()).body
    assert "Operation two adds <strong>two</strong> to its argument." in page
    assert "(not in spec)" not in page
    assert "<p>no gate answered</p>" in page
    assert "<ul>\n</ul>" not in page


@pytest.mark.parametrize("promise_id", ["AC-99", ""])
def test_an_unanswered_unknown_promise_is_not_a_real_clause(promise_id):
    data = spot_drill_dict()
    data["answers"] = []
    data["rabbits"][0]["promise_id"] = promise_id
    source = drill_source(data)
    rnd = build_round("r1", PATCH_R1, fake_blob)
    assert isinstance(rnd, Round)
    page = spotpage.build(SpotInput(1, (rnd,)), source, NumberLedger()).body
    assert "<blockquote>(not in spec)</blockquote>" in page
    assert "<p>no gate answered</p>" in page
