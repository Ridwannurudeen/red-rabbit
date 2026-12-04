"""The live drill page ``drill.html`` (Requirements 11, 12 and 14.3).

Most checks read the committed ``docs/``, which CI keeps byte-equal to the builder output. The last
test runs the CI site command twice in a child process: once into a temporary folder, to compare
``drill.html`` byte for byte, and once with ``--check`` on ``docs/``. No test starts kiro-cli or
contacts a network host. The service limits are read from the text of the service's config file,
because the engine never imports from ``apps/``.
"""

from __future__ import annotations

import base64
import hashlib
import html
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from redrabbit.report import allow, layout2, livepage, shell
from redrabbit.report.drillscript import DRILL_SCRIPT
from redrabbit.report.plan import LiveInput, LivePromise
from redrabbit.report.text import NumberLedger

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
CONFIG = ROOT / "apps" / "livedrill" / "livedrill" / "config.py"
PIN = "51296d916ca671e0e1fbe711e9657ae0b956eec3"
PAGES = ("index.html", "line.html", "drill.html", "guard.html", "cachetools.html", "how.html")
PROMISES = ("AC-1", "AC-2", "AC-3", "AC-4", "AC-6", "AC-7")
SCRIPT_RE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", re.S)
TEXTAREA_RE = re.compile(r'<textarea hidden readonly tabindex="-1" id="(rr-(?:src|rab)-AC-[0-9]+)"[^>]*>(.*?)</textarea>', re.S)


def _page(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


def _digest(body: str) -> str:
    return base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode("ascii")


def _csp(page: str) -> str:
    match = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">', page)
    assert match is not None
    return match.group(1)


def _git_show(path: str) -> str:
    done = subprocess.run(["git", "-c", "core.autocrlf=false", "-C", str(ROOT), "show", f"{PIN}:{path}"],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    if done.returncode != 0:
        pytest.skip("the exhibit pin is not in this clone's history")
    return done.stdout


# ---------------------------------------------------------------------------
# The page and the navigation


def test_every_page_links_to_drill_html_as_drill_it():
    for name in PAGES:
        page = _page(name)
        current = ' aria-current="page"' if name == "drill.html" else ""
        assert f'<a href="drill.html"{current}>Drill it</a>' in page, name


def test_the_picker_lists_the_six_promises_with_their_spec_titles():
    page = _page("drill.html")
    options = re.findall(r'<option value="(AC-[0-9]+)"[^>]*>(.*?)</option>', page)
    assert tuple(value for value, _ in options) == PROMISES
    for value, label in options:
        assert label.startswith(value + " ") and len(label) > len(value) + 3
        assert f'id="rr-pt-{value}"' in page


# ---------------------------------------------------------------------------
# The one inline script and the policy


def test_drill_html_holds_exactly_one_inline_script_and_the_csp_allows_it():
    page = _page("drill.html")
    assert page.count("<script") == 1
    bodies = SCRIPT_RE.findall(page)
    assert bodies == [DRILL_SCRIPT]
    csp = _csp(page)
    assert f"script-src 'sha256-{_digest(DRILL_SCRIPT)}'" in csp
    assert csp.endswith("; connect-src 'self'")
    assert csp.count("connect-src") == 1


def test_only_drill_html_adds_connect_src():
    for name in PAGES:
        if name != "drill.html":
            assert "connect-src" not in _csp(_page(name)), name


def test_the_shell_refuses_connect_src_without_a_script_or_on_another_page():
    with pytest.raises(ValueError):
        shell.csp(None, connect_self=True)
    page = shell.Page(name=shell.LINE_NAME, title="t", body="<p>x</p>", script="1", connect_self=True)
    with pytest.raises(ValueError):
        shell.render_v2(page, (), None, ("a", "b"))


def test_the_script_holds_no_url_eval_innerhtml_storage_or_document_write():
    for banned in ("eval(", "innerHTML", "outerHTML", "insertAdjacentHTML", "localStorage", "sessionStorage",
                   "indexedDB", "document.cookie", "document.write", "new Function", "://", "XMLHttpRequest",
                   "importScripts", "WebSocket", "sendBeacon", "window.open", "location"):
        assert banned not in DRILL_SCRIPT, banned
    strings = re.findall(r'"([^"\\]*(?:\\.[^"\\]*)*)"', DRILL_SCRIPT)
    with_slash = {s for s in strings if "/" in s}
    assert with_slash == {"api/drill", "application/json"}  # the one URL and the request's media type
    assert DRILL_SCRIPT.count("fetch(") == 1 and "fetch(ENDPOINT," in DRILL_SCRIPT


def test_the_script_limits_and_label_equal_the_service_config():
    config = CONFIG.read_text(encoding="utf-8")

    def value(name: str) -> str:
        match = re.search(rf"^{name} = (.+)$", config, re.M)
        assert match is not None, name
        return match.group(1).strip()

    assert f"MAX_LINES={value('MAX_SOURCE_LINES')}," in DRILL_SCRIPT
    assert f"MAX_BYTES={value('MAX_SOURCE_BYTES')}," in DRILL_SCRIPT
    assert value("LIVE_LABEL").strip('"') in DRILL_SCRIPT
    wait = int(re.search(r"WAIT_MS=([0-9]+)", DRILL_SCRIPT).group(1))
    assert wait > float(value("RUN_TIMEOUT_SECONDS")) * 1000


def test_the_diff_that_ran_is_built_from_the_text_that_was_sent():
    # The service returns no diff (fix round R1, item 2); the page renders the captured ``sent``
    # string, so a later edit in the editor cannot change what is shown for that run.
    assert "ans.diff" not in DRILL_SCRIPT
    assert "body.appendChild(diffBlock(p,sent));" in DRILL_SCRIPT
    assert "show(o,p,sent)" in DRILL_SCRIPT and "var p=pick.value,sent=ed.value" in DRILL_SCRIPT
    assert "First assertion error" not in DRILL_SCRIPT and "\"Diagnostic\"" in DRILL_SCRIPT


def test_the_script_writes_service_text_only_with_text_content():
    # Each element is made by ``el``, which sets ``textContent``; class names come from fixed strings.
    assert "textContent=" in DRILL_SCRIPT
    assert ".className=cls" in DRILL_SCRIPT
    assert "setAttribute(\"aria-busy\"" in DRILL_SCRIPT
    assert DRILL_SCRIPT.count("setAttribute(") == 1


# ---------------------------------------------------------------------------
# The pinned functions and the recorded figures


def test_the_hidden_texts_are_the_pinned_functions_and_the_recorded_rabbits():
    page = _page("drill.html")
    found = {ident: html.unescape(text).replace(livepage.BACKSLASH, "\\")
             for ident, text in TEXTAREA_RE.findall(page)}
    assert sorted(found) == sorted([f"rr-src-{p}" for p in PROMISES] + [f"rr-rab-{p}" for p in PROMISES])
    parser = _git_show(livepage.PARSER_PATH)
    for promise in PROMISES:
        pinned, recorded = found[f"rr-src-{promise}"], found[f"rr-rab-{promise}"]
        assert pinned in parser, promise
        assert pinned.startswith("def ") and recorded.startswith("def ")
        assert pinned != recorded, promise
        name = re.search(rf'id="rr-fnname-{promise}">(.*?)</code>', page).group(1)
        assert pinned.startswith(f"def {name}("), promise


def test_the_recorded_table_shows_the_verdicts_of_the_three_records():
    import json

    def verdicts(rel: str, gate: str) -> dict[str, str]:
        record = json.loads((ROOT / "apps" / "line" / "exhibit-self" / rel / "drill-record.json").read_text(encoding="utf-8"))
        by_rabbit = {r["rabbit_id"]: r["promise_id"] for r in record["rabbits"]}
        out = {}
        for answer in record["answers"]:
            if answer["gate"] == gate and answer["seed"] == 0 and answer["rabbit_id"] in by_rabbit:
                out[by_rabbit[answer["rabbit_id"]]] = answer["answer"]["verdict"]
        return out

    page = _page("drill.html")
    columns = (verdicts("results-before", "full"), verdicts("results-after", "full"), verdicts("results-reviewer", "reviewer"))
    for promise in PROMISES:
        row = re.search(rf'<tr class="rr-rec-row" id="rr-rec-{promise}">(.*?)</tr>', page, re.S).group(1)
        shown = re.findall(r"(CAUGHT|ESCAPED|DID NOT RUN|DID_NOT_RUN)", row)
        assert [s.replace(" ", "_") for s in shown] == [c[promise] for c in columns], promise
    assert "Recorded: the committed drill records, not a live run." in page


# ---------------------------------------------------------------------------
# Escaping and the encoding of the hidden texts


def _fake_promise(**over: str) -> LivePromise:
    base = dict(promise_id="AC-1", spec_text="1. WHEN <b>x</b> & \"y\", THE parser SHALL work.",
                rabbit_id="rabbit-1", function="_scan", path=livepage.PARSER_PATH,
                pinned='def _scan(a):\n    return "</textarea><script>alert(1)</script>" + "\\t"\n',
                recorded="def _scan(a):\n    return '<img src=x>'\n", before="CAUGHT", after="CAUGHT", reviewer="ESCAPED")
    base.update(over)
    return LivePromise(**base)


class _Exhibit:
    pass


def test_every_text_of_the_page_is_html_escaped():
    live = LiveInput(pin=PIN, promises=(_fake_promise(),))
    with allow.using(livepage.privacy_of(live)):
        page = livepage.build(_Exhibit(), live, NumberLedger())  # type: ignore[arg-type]
    for raw in ("<script", "<img src=x>", "<b>x</b>"):
        assert raw not in page.body, raw
    assert page.body.count("</textarea>") == page.body.count("<textarea") == 3  # two hidden texts and the editor
    assert "&lt;img src=x&gt;" in page.body  # the recorded text, escaped and kept
    quote = page.body[page.body.index("<blockquote>"):page.body.index("</blockquote>")]
    assert "&lt;" in quote and "<b>" not in quote  # the spec text
    # The chunk with a slash is not a tracked path, so the Redaction shows it as a token, escaped.
    assert "&quot;&lt;&lt;path&gt;&gt;&quot;" in page.body
    assert "\\" not in page.body
    assert page.script == DRILL_SCRIPT and page.connect_self is True and page.name == "drill.html"


def test_the_backslash_encoding_is_one_to_one_and_refuses_the_marker():
    text = 'x = "\\t\\n" + r"\\d"'
    encoded = livepage.encode_text(text)
    assert "\\" not in encoded
    assert encoded.replace(livepage.BACKSLASH, "\\") == text
    with pytest.raises(livepage.LiveInputError):
        livepage.encode_text("a " + livepage.BACKSLASH)
    assert 'split("' + livepage.BACKSLASH + '").join("\\\\")' in DRILL_SCRIPT


# ---------------------------------------------------------------------------
# Without JavaScript, and no external request


def test_the_javascript_off_text_links_to_the_records_and_codespaces():
    page = _page("drill.html")
    nojs = re.search(r'<p class="rr-nojs[^"]*" id="nojs">(.*?)</p>', page, re.S).group(1)
    text = re.sub(r"<[^>]+>", "", nojs)
    assert text.startswith("The live drill needs JavaScript.")
    assert '<a href="line.html">recorded results</a>' in nojs
    assert '<a href="drill.html#codespaces">Codespaces</a>' in nojs
    assert 'id="codespaces"' in page
    assert '<section class="rr-section rr-jsonly" id="drill"' in page
    css = layout2.stylesheet()
    assert re.search(r"(?m)^\.rr-jsonly \{\n  display: none;\n\}", css)
    assert re.search(r"(?m)^\.rr-js \.rr-nojs \{\n  display: none;\n\}", css)


def test_no_band_beneath_the_stats_on_drill_html():
    # Fix round R1, item 7: the header keeps no bottom margin and the first section has no second
    # rule and a small top padding, at both widths; the fallback and the steps stay in place.
    page = _page("drill.html")
    head = page.index('<header class="rr-dossier-head rr-drill-head">')
    first = page.index('<section class="rr-section rr-drill-first" id="how"')
    assert head < page.index('id="nojs"') < first
    css = layout2.stylesheet()
    assert re.search(r"(?m)^\.rr-dossier-head\.rr-drill-head \{\n  margin-bottom: 0;\n\}", css)
    assert re.search(r"(?m)^\.rr-section\.rr-drill-first \{\n  padding-top: var\(--rr-s4\);\n  border-top: 0;\n\}", css)
    small = css[css.index("@media (max-width: 640px)"):]
    assert ".rr-section.rr-drill-first {\n    padding-top: var(--rr-s4);\n  }" in small
    assert page.count("rr-drill-first") == 1 and all("rr-drill-" not in _page(n) for n in ("index.html", "how.html"))
    assert 'd.documentElement.classList.add("rr-js")' in DRILL_SCRIPT


def test_drill_html_makes_no_external_request():
    page = _page("drill.html")
    for banned in ("src=", "<img", "<iframe", "<object", "<embed", "@import", "url(", "<link rel=\"preload",
                   "<link rel=\"prefetch"):
        assert banned not in page, banned
    links = re.findall(r"<link [^>]*>", page)
    assert links == ['<link rel="stylesheet" href="rr.css">', '<link rel="icon" type="image/svg+xml" href="favicon.svg">']
    absolute = re.findall(r'href="(https?:[^"]*)"', page)
    assert absolute == ["https://github.com/Ridwannurudeen/red-rabbit"]  # the nav's Repo link, as on every page
    assert "default-src 'none'" in _csp(page)


# ---------------------------------------------------------------------------
# The builder output is byte-exact


CI_ARGS = (
    "--drill", "apps/line/exhibit-self/results-before/drill-record.json",
    "--drill", "apps/line/exhibit-self/results-after/drill-record.json",
    "--drill", "apps/line/exhibit-self/results-reviewer/drill-record.json",
    "--drill", "apps/line/exhibit-self/results-controls/drill-record.json",
    "--drill", "apps/line/exhibit-cachetools/results/drill-record.json",
    "--drill", "apps/line/exhibit-cachetools/results-reviewer/drill-record.json",
    "--drill", "apps/line/exhibit-cachetools/results-reviewer-2/drill-record.json",
    "--guard", "apps/guarddrill/exhibit-guard/results/before-record.json",
    "--guard", "apps/guarddrill/exhibit-guard/results/after-record.json",
    "--repo-url", "https://github.com/Ridwannurudeen/red-rabbit",
    "--site-v2", "--spot", "apps/line/exhibit-self/results-before/drill-record.json",
    "--rabbits", "apps/line/exhibit-self", "--repo", ".", "--controls", "apps/line/exhibit-self/controls",
    "--spot-ref", PIN,
)


def _site(out: str, *extra: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(str(ROOT / p) for p in ("skeleton", "apps/guarddrill", "apps/line"))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return subprocess.run([sys.executable, "-m", "guarddrill.report", "--out", out, *CI_ARGS, *extra],
                          cwd=ROOT, env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=600)


def test_the_ci_site_command_rebuilds_drill_html_byte_exact_and_check_exits_0(tmp_path: Path):
    _git_show(livepage.PARSER_PATH)  # skips where the pin is not in the history
    built = _site(str(tmp_path / "site"))
    assert built.returncode == 0, built.stderr
    assert (tmp_path / "site" / "drill.html").read_bytes() == (DOCS / "drill.html").read_bytes()
    checked = _site("docs", "--check")
    assert checked.returncode == 0, checked.stderr


# ---------------------------------------------------------------------------
# Codespaces (Requirement 13)


def test_the_dev_container_is_python_3_12_and_builds_the_venv_from_requirements_dev():
    import json

    spec = json.loads((ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))
    assert "python:1-3.12" in spec["image"]
    assert spec["postCreateCommand"] == "python -m venv .venv && .venv/bin/python -m pip install -r requirements-dev.txt"
    assert (ROOT / "requirements-dev.txt").read_text(encoding="utf-8").split() == ["pytest", "hypothesis==6.150.0"]


def test_the_how_page_and_the_readme_hold_the_codespaces_commands():
    how = _page("how.html")
    section = how[how.index('<section class="rr-section" id="codespaces"'):]
    section = section[:section.index("</section>")]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "## Try it in Codespaces" in readme
    assert "](https://codespaces.new/Ridwannurudeen/red-rabbit)" in readme
    for _what, command in livepage.CODESPACES_COMMANDS:
        path = command.split()[-1]
        listed = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--error-unmatch", "--", path],
                                capture_output=True, encoding="utf-8", errors="replace", timeout=60)
        assert listed.returncode == 0, path  # the privacy record lists it as tracked, so it must be
        assert html.escape(command, quote=True) in section
        assert html.escape(command, quote=True) in _page("drill.html")
        assert command in readme
    assert '<a href="how.html#rebuild">' in section
    assert "--check" in readme and "http" not in re.sub(r'href="https://github.com/Ridwannurudeen/red-rabbit[^"]*"', "", section)
