"""Pure parts of the v2 site: the token pairs, the stamps, the rounds and the play script (Requirement 23).

No file is written and no process starts, except reading the committed exhibit records.
"""

from __future__ import annotations

import json
from pathlib import Path

from redrabbit.records import drill_record_from_dict
from redrabbit.report import layout2, tokens2
from redrabbit.report.logo import MARK_URL
from redrabbit.report.playscript import PLAY_SCRIPT
import pytest

from redrabbit.inputs import InputError
from redrabbit.report import cli
from redrabbit.report.controls import load_controls
from redrabbit.report.rounds import card_of, lead_clause, pick_rounds, promise_parts, verify_card
from redrabbit.report.ui import stamp, tone

ROOT = Path(__file__).resolve().parents[2]
SELF = ROOT / "apps" / "line" / "exhibit-self"
CONTROLS = SELF / "results-controls" / "drill-record.json"


def _luminance(hex_colour: str) -> float:
    values = [int(hex_colour[k:k + 2], 16) / 255 for k in (1, 3, 5)]
    linear = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in values]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(a: str, b: str) -> float:
    high, low = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_every_token_pair_meets_its_contrast():
    for text, background, minimum in tokens2.PAIRS:
        ratio = contrast(tokens2.resolve(text), tokens2.resolve(background))
        assert ratio >= minimum, (text, background, round(ratio, 2))


def test_the_palette_is_the_decided_one():
    # Requirement 25.1 amends the palette of Requirements 23.6 and 24.2: dark.
    assert tokens2.COLOURS["--rr-canvas"] == "#0A0A0B"
    assert tokens2.COLOURS["--rr-paper"] == "#111214"  # Requirement 28.1 (site v6)
    assert tokens2.COLOURS["--rr-bad"] == "#FF5A5F"
    assert tokens2.COLOURS["--rr-good"] == "#3DD68C"
    assert tokens2.COLOURS["--rr-wait"] == "#F5B544"
    assert tokens2.COLOURS["--rr-clean"] == "#6CB2FF"
    assert tokens2.COLOURS["--rr-code-bg"] == "#0E131A"


def test_the_stylesheet_names_colours_only_through_tokens():
    css = layout2.stylesheet().replace(MARK_URL, "", 1)  # the logo of the brand mark: a data: URI
    rules = css[css.index("}") + 1:]  # everything after the :root block
    assert "#" not in rules.replace("#play", "")
    for forbidden in ("url(", "@import", "@font-face", "attr(", "prefers-color-scheme"):
        assert forbidden not in css


def test_red_green_and_amber_belong_to_their_words_only():
    for word in ("ESCAPED", "BLIND IN PLACES", "LET THROUGH"):
        assert tone(word) == "bad"
    for word in ("AWAKE", "CAUGHT", "HELD"):
        assert tone(word) == "good"
    for word in ("DID_NOT_RUN", "OPEN"):
        assert tone(word) == "wait"
    assert tone("ALLOWED") == "clean"  # Requirement 24.3: the blue of a clean answer
    assert tone("ESCAPED", clean=True) == "clean" and tone("CAUGHT", clean=True) == "bad"
    for word in ("BLOCKED ELSEWHERE", "unchanged"):
        assert tone(word) == "plain"
    assert "rr-stamp-bad" not in stamp("ESCAPED", neutral=True)
    assert "rr-tilt" in stamp("CAUGHT", tilt=True)


def test_the_lead_clause_does_not_end_at_an_abbreviation():
    _title, clause = promise_parts(
        "2. **[AC-2] Promise id from source label**\n   WHEN a criterion carries a label (e.g. `[AC-3]`) in the source, "
        "the parser SHALL use it; AND WHEN no label is present, it SHALL use the number."
    )
    assert lead_clause(clause) == "WHEN a criterion carries a label (e.g. `[AC-3]`) in the source, the parser SHALL use it"
    assert lead_clause("One sentence. Two sentences.") == "One sentence."


def test_a_control_card_is_the_record_diff_and_checks_against_the_old_side():
    record = drill_record_from_dict(json.loads(CONTROLS.read_text(encoding="utf-8")))
    rabbit = record.rabbits[0]
    card = card_of(rabbit.patch)
    assert card is not None and 0 < len(card.lines) <= 7
    assert any(line.tag != " " for line in card.lines)
    assert verify_card(rabbit.patch, lambda path: None) == "the file is not readable at the commit"
    assert verify_card(rabbit.patch, lambda path: "") == "the old side of the hunk is not the committed code"


def test_the_play_script_is_plain():
    for forbidden in ("innerHTML", "outerHTML", "eval(", "Function(", "localStorage", "sessionStorage", "fetch(",
                      "XMLHttpRequest", "http", "location", "document.write", "</script"):
        assert forbidden not in PLAY_SCRIPT
    assert 'matchMedia("(prefers-reduced-motion: reduce)")' in PLAY_SCRIPT
    assert "if(armed&&!still" in PLAY_SCRIPT  # no timer under reduced motion


def test_a_candidate_whose_card_the_redaction_would_change_is_not_a_round():
    before, reviewer, controls = (cli._load_drill(str(SELF / name / "drill-record.json"), n)[0]
                                  for n, name in enumerate(("results-before", "results-reviewer", "results-controls"), 1))
    clean = load_controls(SELF / "controls", controls.record)
    every = pick_rounds(before, reviewer, controls, clean)
    assert len(every) == 4
    hidden = next(line.text for line in every[0].card.lines if line.tag == "+")
    kept = pick_rounds(before, reviewer, controls, clean, shows=lambda text: hidden not in text)
    assert len(kept) == 4
    assert all(hidden not in "\n".join(line.text for line in r.card.lines) for r in kept)
    with pytest.raises(InputError):
        pick_rounds(before, reviewer, controls, clean, shows=lambda text: False)


@pytest.mark.parametrize("verdict", ["CAUGHT", "DID_NOT_RUN"])
def test_control_selection_is_independent_of_the_reviewer_verdict(verdict):
    before, reviewer, controls = (cli._load_drill(str(SELF / name / "drill-record.json"), n)[0]
                                  for n, name in enumerate(("results-before", "results-reviewer", "results-controls"), 1))
    clean = load_controls(SELF / "controls", controls.record)
    for control in clean:
        controls.record.answers[(control.rabbit_id, "reviewer", 0)].verdict = "ESCAPED"
    original = pick_rounds(before, reviewer, controls, clean)
    chosen = next(r for r in original if r.kind == "clean")
    controls.record.answers[(chosen.rabbit_id, "reviewer", 0)].verdict = verdict

    updated = pick_rounds(before, reviewer, controls, clean)
    assert [r.rabbit_id for r in updated] == [r.rabbit_id for r in original]
    assert next(r for r in updated if r.kind == "clean").reviewer == verdict
