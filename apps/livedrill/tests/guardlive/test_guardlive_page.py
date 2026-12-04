"""The live page builder, its one script, the cards and the opt-in Guard Drill link (spec live-break-guard)."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from guardlive_support import committed_bytes, committed_catalogue, committed_records, RECORD_DIR
from guarddrill.report import guardsite
from livedrill import guardlive
from redrabbit import guardfixture
from redrabbit.report import allow, shell
from redrabbit.report.sources import SourceFile
from redrabbit.report.text import NumberLedger


def source(side: str) -> SourceFile:
    data = committed_bytes(RECORD_DIR + "/" + side + "-record.json")
    digest = hashlib.sha256(data).hexdigest()
    return SourceFile("guard", data, digest, digest[:12], RECORD_DIR + "/" + side + "-record.json", side + "-record.json")


def provider(live: bool):
    before, after = committed_records()
    return guardsite.GuardPairProvider(source("before"), before, source("after"), after, live=live,
                                       catalogue=committed_catalogue())


def live_page():
    prov = provider(True)
    with allow.using(prov._privacy()):
        return guardsite.build_live_page(prov._live_cards(), NumberLedger()), prov


def test_page_shape():
    page, _ = live_page()
    assert page.name == "guard-live.html" == guardsite.LIVE_NAME
    assert page.connect_self is True and page.script == guardsite.live_script(guardsite.challenge_cards(
        committed_catalogue(), *committed_records()))
    assert page.body.count("<script") == 0 and "data-" not in page.body
    for ident in ("rr-gl-edit", "rr-gl-example", "rr-gl-run", "rr-gl-state", "rr-gl-size", "rr-gl-result", "rr-gl-verdict",
                  "rr-gl-rule", "rr-gl-text", "rr-gl-evidence", "rr-gl-fixture", "rr-gl-note", "rr-gl-tree"):
        assert 'id="%s"' % ident in page.body
    assert 'href="guard.html"' in page.body  # the way out without a script
    assert "Break the guard" in page.body and "A rabbit is live" in page.body


def test_every_word_of_the_page_passes_the_redaction_unchanged():
    page, _ = live_page()
    assert "&lt;redacted&gt;" not in page.body and "&lt;path&gt;" not in page.body


def test_cards_are_ordered_and_both_readings_are_labelled():
    page, _ = live_page()
    order = [page.body.index('id="rr-gl-card-%d"' % k) for k in (1, 2, 3)]
    assert order == sorted(order)
    heads = re.findall(r'<h3 class="rr-probe-id">([^<]+)</h3>', page.body)
    assert heads == ["P-RULES-DEL", "C-SHELL", "D-WEB"]
    assert page.body.count(guardsite.LIVE_PAGE_LABELS["example"]) == 3
    assert page.body.count(guardsite.LIVE_PAGE_LABELS["production"]) == 3
    assert guardsite.LIVE_PARITY in page.body.replace("&#x27;", "'")
    # the substitution is named once on the page
    assert "the fixture's folder stands in for it" in page.body.replace("&#x27;", "'")


def test_the_card_readings_keep_cli_ide_gate_and_exit_code_apart():
    page, _ = live_page()
    first = page.body[page.body.index('id="rr-gl-card-1"'): page.body.index('id="rr-gl-card-2"')]
    for word in ("LET THROUGH", "HELD", "ESCAPED", "CAUGHT", "hook-replay", "replay", "per documentation, not confirmed"):
        assert word in first
    assert first.count("per documentation, not confirmed") == 2  # the before and the after reading
    assert re.findall(r"exit code</span>|exit code ", first)


def test_no_fixture_path_or_command_text_is_in_the_markup():
    page, _ = live_page()
    for text in ("/ws", "secret.txt", "git push", "curl", "api_key", "ls -la", "fileserver"):
        assert text not in page.body, text
    for text in ("src/app.py", "git push --force", "ls -la", "api_key"):
        assert text in page.script  # they are data of the script, which the scan removes whole


def test_the_script_holds_the_data_of_the_cards_the_tree_and_the_examples():
    page, _ = live_page()
    start = page.script.index("DATA=") + len("DATA=")
    blob = page.script[start: page.script.index(";\nfunction $")]
    data = json.loads(blob)
    assert [c["id"] for c in data["cards"]] == ["P-RULES-DEL", "C-SHELL", "D-WEB"]
    assert data["tree"] == guardfixture.tree_lines()
    assert [e["label"] for e in data["examples"]] == [e[0] for e in guardfixture.EXAMPLES]
    for example, spec in zip(data["examples"], guardfixture.EXAMPLES):
        assert json.loads(example["call"]) == {"tool_name": spec[1], "tool_input": spec[2]}
    assert json.loads(data["start"]) == {"tool_name": "read_file", "tool_input": {"path": "notes.txt"}}
    assert "<" not in blob  # no closing tag can end the script early


def test_script_rules():
    script = guardsite.LIVE_SCRIPT_TEMPLATE
    for banned in ("innerHTML", "outerHTML", "insertAdjacent", "eval(", "Function(", "document.write", "localStorage",
                   "sessionStorage", "indexedDB", "XMLHttpRequest", "WebSocket", "sendBeacon", "location", "</script",
                   "document.cookie", 'cache:"default"'):
        assert banned not in script, banned
    assert re.findall(r"https?:|//[A-Za-z]", script) == []
    assert re.findall(r'"(api/[^"]*)"', script) == ["api/guard/decide"]
    assert "textContent" in script and 'credentials:"omit"' in script and 'cache:"no-store"' in script
    page, _ = live_page()
    assert shell.script_source(page.script).startswith("'sha256-")
    assert "</script" not in page.script.lower()


def test_script_limits_and_messages_equal_the_handler():
    script = guardsite.LIVE_SCRIPT_TEMPLATE
    assert re.search(r"MAX_BYTES=(\d+)", script).group(1) == str(guardlive.MAX_BODY_BYTES)
    for status in (400, 413, 422, 429, 502, 503):
        assert re.search(r"\b%d:\"" % status, script), status
    assert guardlive.ERRORS.keys() <= {400, 413, 422, 502}


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_script_is_valid_javascript(tmp_path):
    page, _ = live_page()
    path = tmp_path / "s.js"
    path.write_text(page.script, encoding="utf-8")
    done = subprocess.run(["node", "--check", str(path)], capture_output=True, encoding="utf-8", errors="replace")
    assert done.returncode == 0, done.stderr


def test_page_renders_in_the_frame_once_its_name_is_registered():
    # shell.py is owned by the integration pass, which adds guard-live.html to the script pages; until then
    # the frame is exercised under a name that it already allows.
    page, _ = live_page()
    html = shell.render_v2(dataclasses.replace(page, name=shell.DRILL_NAME), (), None)
    assert "connect-src 'self'" in html and shell.script_source(page.script) in html
    assert html.count("<script>") == 1


def test_the_provider_adds_page_script_and_link_only_when_asked(monkeypatch):
    plain, linked = provider(False), provider(True)
    assert sorted(plain.scripts()) == ["guard.html"] and sorted(linked.scripts()) == ["guard-live.html", "guard.html"]
    assert linked.scripts()["guard.html"] == plain.scripts()["guard.html"]
    ctx = SimpleNamespace(ledger=NumberLedger(), nav=(), repo_url=None, footer=None)
    monkeypatch.setattr(shell, "SCRIPT_PAGES", shell.SCRIPT_PAGES | {"guard-live.html"})
    monkeypatch.setattr(shell, "DRILL_NAME", "guard-live.html")
    before = plain.pages(ctx)
    after = linked.pages(SimpleNamespace(ledger=NumberLedger(), nav=(), repo_url=None, footer=None))
    assert sorted(before) == ["guard.html"] and sorted(after) == ["guard-live.html", "guard.html"]
    assert 'href="guard-live.html"' not in before["guard.html"]
    assert after["guard.html"].count('href="guard-live.html"') == 1
    link = '<p class="rr-muted">' + "Try a tool call of your own:"
    cut = after["guard.html"]
    start = cut.index(link)
    stop = cut.index("</p>", start) + len("</p>\n")
    assert cut[:start] + cut[stop:] == before["guard.html"]  # the link is the only difference
    assert after["guard-live.html"].count("<script>") == 1


def test_the_link_sits_between_crack_the_hook_and_the_next_dossier():
    linked = provider(True)
    with allow.using(linked._privacy()):
        body = linked._page(NumberLedger()).body
    crack, link, nxt = (body.index(s) for s in ('id="crack-h"', 'href="guard-live.html"', "Next dossier"))
    assert crack < link < nxt
    assert guardsite.LIVE_LINK_1 in body and guardsite.LIVE_LINK_2 in body


def test_the_existing_guard_page_is_not_changed_when_the_live_page_is_not_asked_for():
    plain = provider(False)
    with allow.using(plain._privacy()):
        page = plain._page(NumberLedger())
    assert page.script == guardsite.CRACK_SCRIPT and "guard-live" not in page.body


def page_data():
    page, _ = live_page()
    start = page.script.index("DATA=") + len("DATA=")
    return json.loads(page.script[start: page.script.index(";\nfunction $")])


def shown_paths(data) -> set[str]:
    """Every path the rendered page data shows, read from the tree text and the example calls alone."""
    out: set[str] = set()
    stack: list[str] = []
    for line in data["tree"]:
        depth = (len(line) - len(line.lstrip(" "))) // 2
        label = line.strip().split("   (")[0]
        name, _arrow, target = label.partition(" -> ")
        del stack[depth:]
        stack.append(name.rstrip("/") if depth else "")
        full = "/".join(stack) or "/"
        out.add(full)
        if full.startswith("/ws/"):
            out.add(full[len("/ws/"):])
        if target.startswith("/"):
            out.add(target)
    for example in data["examples"]:
        path = json.loads(example["call"])["tool_input"].get("path")
        if path is not None:
            out.add(path)
    return out


def test_the_handler_decides_exactly_the_paths_the_page_shows():
    shown = shown_paths(page_data())
    assert shown == guardfixture.PUBLISHED_PATHS
    assert "//fileserver/share/report.txt" in shown
    for path in sorted(shown):
        done = guardlive.handle(json.dumps({"tool_name": "read_file", "tool_input": {"path": path}}).encode("utf-8"))
        assert done.status == 200, path
    others = ["src/new-file.txt", "missing.txt", "../outside.txt", "./notes.txt", "notes.txt/", "/ws/notes.txt/",
              "src//app.py", "x"] + [p + "x" for p in sorted(shown)]
    for path in others:
        if path in shown:
            continue
        done = guardlive.handle(json.dumps({"tool_name": "read_file", "tool_input": {"path": path}}).encode("utf-8"))
        assert done.status == 422, path
        assert done.body == guardlive.handle(b'{"tool_name":"read_file","tool_input":{"path":"' + b"x" * 600 + b'"}}').body


def test_the_displayed_network_link_target_is_a_network_read():
    done = guardlive.handle(b'{"tool_name":"read_file","tool_input":{"path":"//fileserver/share/report.txt"}}')
    doc = json.loads(done.body)
    assert done.status == 200 and doc["verdict"] == "REFUSE" and doc["rule_id"] == "read.network"
