"""The redaction page must not widen what the site's redactor allows (spec live-redaction-check, R-2, R-13).

The site allows every word of every string constant of the modules that sit directly in ``redrabbit.report``
(``generator``). The words of the new page script and its texts are feature-only literals and must stay out of it.
"""

from __future__ import annotations

import importlib.util
import pathlib
import sys

from rcsupport import REPO, committed
from redrabbit.report import generator, redactionpage
from redrabbit.report.allow import Privacy

# Words that only the redaction page contains (its script, its texts, its link).
PAGE_ONLY_WORDS = ("source_range", "Wipe", "wipe", "publishable", "profile_version", "output_range", "scrubber",
                   "verifier", "Graveyard", "setSelectionRange", "MAX_LINE_BYTES", "showOutput", "Shortened", "Withheld", "createTextNode")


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


def test_the_allowed_vocabulary_is_exactly_the_one_of_trunk(tmp_path):
    files = generator._module_files()
    trunk_files = []
    for path in files:
        relative = path.resolve().relative_to(REPO).as_posix()
        copy = tmp_path / path.parent.name / path.name
        copy.parent.mkdir(exist_ok=True)
        copy.write_text(committed(relative), encoding="utf-8", newline="")
        trunk_files.append(copy)
    assert generator._strings_of(files) == generator._strings_of(trunk_files)


def test_page_only_words_stay_outside_the_vocabulary():
    atoms, _ = generator._read()
    for word in PAGE_ONLY_WORDS:
        assert word.lower() not in atoms, word
    assert not any(word.lower() in atoms for word in redactionpage.REDACTION_SCRIPT.split() if "_range" in word)


def test_redact_still_replaces_the_words_that_only_the_page_contains():
    from redrabbit.report.redact import redact

    trunk = _trunk_redact()
    for word in PAGE_ONLY_WORDS:
        assert redact(word) == "<redacted>" == trunk.redact(word), word
        text = "A trial note about " + word + " and more."
        assert redact(text) == trunk.redact(text)
        assert not Privacy().allowed(word.lower()), word
