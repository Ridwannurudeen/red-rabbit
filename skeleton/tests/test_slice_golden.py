"""Golden files for the text and HTML maps, and the palette contrast check.

Feature: slice. Validates: Requirements 13.3, 15.4, 15.5.
"""

from __future__ import annotations

from html.parser import HTMLParser
from pathlib import Path

from redrabbit import maphtml, maptext
from redrabbit.records import (
    CodeRabbit,
    DrillRecord,
    GateAnswer,
    Promise,
    ReviewerSettings,
)

FIXTURES = Path(__file__).parent / "fixtures" / "slice"
TEXT_GOLDEN = FIXTURES / "promise-map.golden.txt"
HTML_GOLDEN = FIXTURES / "promise-map.golden.html"

_DIFF = (
    "--- a/src/app.py\n"
    "+++ b/src/app.py\n"
    "@@ -1,2 +1,2 @@\n"
    "-    return a < b and ok\n"
    "+    return a <= b && ok  # <script>alert(1)</script> & more\n"
)


def _answer(gate: str, verdict: str, seed: int, reason: str = "") -> GateAnswer:
    return GateAnswer(
        verdict=verdict,  # type: ignore[arg-type]
        gate=gate,
        exit_code=1 if verdict == "CAUGHT" else 0,
        stdout_excerpt="out <b> & text" if gate == "examples" else "",
        reason=reason,
        detail={"seed": seed},
    )


def make_record(hostile: bool) -> DrillRecord:
    crit2 = "Reject <script>alert(1)</script> & bad input" if hostile else "Reject bad input"
    patch = _DIFF if hostile else "--- a/x\n+++ b/x\n@@ -1 +1 @@\n-a\n+b\n"
    rabbits = [
        CodeRabbit("r1", "1.1", patch, "ab12", "flip a comparison", "", "planted"),
        CodeRabbit("r2", "1.2", patch, "cd34", "drop a check", "", "planted"),
    ]
    answers = {
        ("r1", "examples", 0): _answer("examples", "CAUGHT", 0, "1 failed"),
        ("r1", "full", 0): _answer("full", "CAUGHT", 0, "1 failed"),
        ("r2", "examples", 0): _answer("examples", "ESCAPED", 0, "all passed"),
        ("r2", "full", 0): _answer("full", "CAUGHT", 0, "property failed"),
    }
    return DrillRecord(
        base_commit="0123456789abcdef0123456789abcdef01234567",
        spec_file=".kiro/specs/demo/requirements.md",
        spec_hash="f" * 64,
        rabbits=rabbits,  # type: ignore[arg-type]
        answers=answers,
        baseline_answers={},
        worktree_paths=[],
        planted_count=2,
        started_at="2025-01-02T03:04:05+00:00",
        ended_at="2025-01-02T03:05:05+00:00",
        commands=[],
        python_version="3.12.0",
        pytest_version="8.0.0",
        hypothesis_version="6.150.0",
        git_version="2.45.0",
        reviewer_answers_present=False,
        reviewer_settings=ReviewerSettings(
            agent_name="rr-reviewer",
            agent_config={},
            trust_tools=["read_file"],
            launch_args=[],
            timeout_seconds=60.0,
        ),
        criteria=[
            Promise("1.1", "Accept valid input", 3),
            Promise("1.2", crit2, 4),
        ],
    )


def test_text_map_matches_golden() -> None:
    actual = maptext.render_text(make_record(hostile=False)).encode("utf-8")
    assert actual == TEXT_GOLDEN.read_bytes()


def test_html_map_matches_golden() -> None:
    actual = maphtml.render_html(make_record(hostile=True)).encode("utf-8")
    assert actual == HTML_GOLDEN.read_bytes()


def test_golden_files_are_lf_utf8_without_bom() -> None:
    for path in (TEXT_GOLDEN, HTML_GOLDEN):
        data = path.read_bytes()
        assert b"\r" not in data
        assert not data.startswith(b"\xef\xbb\xbf")
        data.decode("utf-8")


class _Tags(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs) -> None:  # noqa: ANN001
        self.tags.append(tag)

    def handle_data(self, data: str) -> None:
        self.text.append(data)


def test_html_has_no_script_element_and_shows_hostile_text() -> None:
    page = maphtml.render_html(make_record(hostile=True))
    parser = _Tags()
    parser.feed(page)
    assert "script" not in parser.tags
    joined = "".join(parser.text)
    assert "<script>alert(1)</script> & bad input" in joined
    assert "<script>" not in page


def test_both_palettes_reach_4_5_to_1() -> None:
    for pal in (maphtml.PALETTE_LIGHT, maphtml.PALETTE_DARK):
        assert maphtml.contrast_ratio(pal.fg, pal.bg) >= 4.5
