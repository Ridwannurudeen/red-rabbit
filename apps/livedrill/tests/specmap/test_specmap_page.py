"""The live page builder, its one script and the opt-in Line link (spec live-spec-map)."""

from __future__ import annotations

import dataclasses
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from livedrill import specmap
from redrabbit.parser import parse_requirements
from redrabbit.report import linepage
from redrabbit.report.shell import DRILL_NAME, render_v2, script_source
from redrabbit.report.text import NumberLedger


def test_page_shape_and_the_one_claim():
    page = linepage.build_spec_map()
    assert page.name == "spec-map.html" == linepage.SPEC_MAP_NAME
    assert page.connect_self is True and page.script == linepage.SPEC_MAP_SCRIPT
    assert page.body.count("No gates have run on this spec.") == 2  # the intro and the result
    assert page.body.count("<script") == 0
    for ident in ("rr-sm-edit", "rr-sm-run", "rr-sm-state", "rr-sm-size", "rr-sm-result", "rr-sm-list", "rr-sm-warn",
                  "rr-sm-src", "rr-sm-note"):
        assert 'id="%s"' % ident in page.body
    assert 'href="line.html"' in page.body  # the no-script way out
    assert "data-" not in page.body


def test_sample_parses_to_the_promises_the_page_promises():
    ids = [p.id for p in parse_requirements(linepage.SPEC_MAP_SAMPLE).promises]
    assert ids == ["1.1", "1.2", "2.1"]


def test_script_rules():
    script = linepage.SPEC_MAP_SCRIPT
    for banned in ("innerHTML", "outerHTML", "insertAdjacent", "eval(", "Function(", "document.write", "localStorage",
                   "sessionStorage", "indexedDB", "XMLHttpRequest", "WebSocket", "sendBeacon", "location", "</script",
                   "document.cookie", "cache:\"default\""):
        assert banned not in script, banned
    assert re.findall(r"https?:|//[A-Za-z]", script) == []
    assert re.findall(r'"(api/[^"]*)"', script) == ["api/spec/map"]
    assert "textContent" in script
    assert script_source(script).startswith("'sha256-")


def test_script_limits_equal_the_service_limits():
    script = linepage.SPEC_MAP_SCRIPT
    got = dict(re.findall(r"(MAX_BYTES|MAX_LINES|MAX_LINE_BYTES)=(\d+)", script))
    assert got == {"MAX_BYTES": str(specmap.MAX_TEXT_BYTES), "MAX_LINES": str(specmap.MAX_LINES),
                   "MAX_LINE_BYTES": str(specmap.MAX_LINE_BYTES)}
    for status in (400, 413, 422, 502, 503, 504):
        assert re.search(r"\b%d:\"" % status, script), status


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_script_is_valid_javascript(tmp_path):
    path = tmp_path / "s.js"
    path.write_text(linepage.SPEC_MAP_SCRIPT, encoding="utf-8")
    done = subprocess.run(["node", "--check", str(path)], capture_output=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr


def test_page_renders_in_the_frame_once_its_name_is_registered():
    # shell.py is owned by the integration pass, which adds spec-map.html to the script pages; until then
    # the frame is exercised under a name that it already allows.
    page = dataclasses.replace(linepage.build_spec_map(), name=DRILL_NAME)
    html = render_v2(page, (), None)
    assert "connect-src 'self'" in html and script_source(page.script) in html
    assert html.count("<script>") == 1


def _line(spec_map):
    facts = SimpleNamespace(reviewer_caught=1, promises=2, rating_reviewer="STRONG", controls_total=3)
    stubs = {name: (lambda *a, **k: "<p>stub</p>") for name in
             ("_head", "_compare", "_chart", "_compare_view", "_controls", "_drawers")}
    stubs["_tiles"] = lambda *a, **k: '<section class="rr-section" id="rabbits">tiles</section>'
    originals = {name: getattr(linepage, name) for name in stubs}
    try:
        for name, fn in stubs.items():
            setattr(linepage, name, fn)
        exhibit = SimpleNamespace(before=SimpleNamespace(), after=SimpleNamespace(), controls=SimpleNamespace())
        return linepage.build(exhibit, facts, NumberLedger(), None, spec_map=spec_map)
    finally:
        for name, fn in originals.items():
            setattr(linepage, name, fn)


def test_line_link_is_opt_in_and_leaves_the_default_page_unchanged():
    plain, linked = _line(False), _line(True)
    assert "spec-map.html" not in plain.body
    assert linked.body.count('href="spec-map.html"') == 1
    assert linked.body.replace(linked.body[linked.body.index('<p class="rr-muted">Try'):
                                            linked.body.index("No gate runs.</p>") + len("No gate runs.</p>\n")],
                               "") == plain.body
    assert linked.script == plain.script == linepage.LINE_SCRIPT
