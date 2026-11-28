"""The runbook must not disclose a local user's Sample B path."""

from pathlib import Path
import re


def test_planter_runbook_uses_portable_sample_b_path():
    readme = Path(__file__).resolve().parents[1] / "acceptance-planter-sample-b" / "README.md"
    text = readme.read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z]:[/\\]Users[/\\][^/\\\s]+", text, re.IGNORECASE)
    assert text.count('--repo "<sample B repo>"') == 3
