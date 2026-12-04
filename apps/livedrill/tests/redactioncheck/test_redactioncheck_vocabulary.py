"""The redaction page must not widen what the site's redactor allows (spec live-redaction-check, R-2, R-13).

The site allows every word of every string constant of the modules that sit directly in ``redrabbit.report``
(``generator``). The words of the new page script and its texts are feature-only literals and must stay out of it.
"""

from __future__ import annotations

import importlib.util
import json
import pathlib
import sys

from rcsupport import REPO, committed
from redrabbit.report import generator, howpage2
from redrabbit.report.allow import Privacy

# Words that only the redaction page contains (its script, its texts, its link).
PAGE_ONLY_WORDS = ("source_range", "Wipe", "wipe", "publishable", "profile_version", "output_range", "scrubber",
                   "verifier", "Graveyard", "setSelectionRange", "inLen", "showOutput", "Shortened", "Withheld", "outLen")


def _trunk_redact():
    name = "redrabbit.report._redact_at_trunk"
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader=None))
    module.__package__ = "redrabbit.report"
    sys.modules[name] = module
    try:
        exec(compile(committed("skeleton/redrabbit/report/redact.py"), "redact_at_trunk.py", "exec"), module.__dict__)
    finally:
        sys.modules.pop(name, None)
    return module


FIXTURE = pathlib.Path(__file__).with_name("vocabulary-d3ddd1a.json")


def test_the_allowed_vocabulary_is_exactly_the_recorded_one():
    """Both sets of today's generator strings equal the ones recorded from d3ddd1a, after the reviewed site logo
    vocabulary change. A new module or string then shows as a reviewable difference of the fixture."""
    recorded = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert recorded["commit"] == "d3ddd1af7b61c10a263d25efebbe4bef89381a0c"
    atoms, characters = generator._strings_of(generator._module_files())
    assert sorted(atoms) == recorded["atoms"]
    assert sorted(characters) == recorded["characters"]
    assert (len(atoms), len(characters)) == (1854, 14)


def test_page_only_words_stay_outside_the_vocabulary():
    atoms, _ = generator._read()
    for word in PAGE_ONLY_WORDS:
        assert word.lower() not in atoms, word
    assert not any(word.lower() in atoms for word in howpage2.REDACTION_SCRIPT.split() if "_range" in word)


def test_redact_still_replaces_the_words_that_only_the_page_contains():
    from redrabbit.report.redact import redact

    trunk = _trunk_redact()
    for word in PAGE_ONLY_WORDS:
        assert redact(word) == "<redacted>" == trunk.redact(word), word
        text = "A trial note about " + word + " and more."
        assert redact(text) == trunk.redact(text)
        assert not Privacy().allowed(word.lower()), word


def test_the_words_that_two_modules_share_are_admitted_through_those_modules():
    from redrabbit.report import linepage, ctdrillscript
    from redrabbit.report.redact import redact

    report = pathlib.Path(linepage.__file__).parent
    from_line, _ = generator._strings_of([report / "linepage.py"])
    from_script, _ = generator._strings_of([report / "ctdrillscript.py"])
    assert "max_line_bytes" in from_line
    assert "createtextnode" in from_script
    for word in ("MAX_LINE_BYTES", "createTextNode"):
        assert redact(word) == word
