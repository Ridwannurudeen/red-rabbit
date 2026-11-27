"""Shell, sources and plan of the report (task 1.3). No process is started except git in make_repo."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
import re
import subprocess

import pytest

from _report_support import make_repo, parse_page, temp_folder
from redrabbit.mapview import build_map_view
from redrabbit.report import plan, shell, sources
from redrabbit.report.shell import NavItem, Page

NAV = (
    NavItem("index.html", "Index"),
    NavItem("map-1.html", "Map <one>"),
)


def _render(body="<h1>T</h1>", script=None, base_url="", nav=NAV, name="map-1.html"):
    page = Page(name=name, title="Title", body=body, script=script)
    return shell.render(page, nav, base_url)


# ---------------------------------------------------------------------------
# Frame
# ---------------------------------------------------------------------------


def test_frame_has_lang_title_landmarks_and_one_stylesheet():
    html = _render()
    parsed = parse_page(html)
    assert '<html lang="en">' in html
    assert html.startswith("<!DOCTYPE html>\n")
    assert len(parsed.tags("title")) == 1
    for tag in ("header", "nav", "main", "footer"):
        assert len(parsed.tags(tag)) == 1
    links = parsed.tags("link")
    assert len(links) == 1
    assert links[0].attrs == {"rel": "stylesheet", "href": "rr.css"}
    assert len(parsed.tags("meta")) == 4
    assert html.endswith("</html>\n") and "\r" not in html


def test_shell_writes_no_h1_base_or_external_resource():
    html = _render(body="<p>x</p>")
    parsed = parse_page(html)
    assert parsed.tags("h1") == []
    for tag in ("base", "script", "img", "iframe", "object", "embed", "form"):
        assert parsed.tags(tag) == []
    assert "http://" not in html and "https://" not in html
    assert "style=" not in html and " on" not in html.replace(" only", "")


def test_body_h1_is_the_only_h1():
    assert len(parse_page(_render()).tags("h1")) == 1


def test_footer_links_to_how_and_nav_links_every_item():
    parsed = parse_page(_render())
    assert parsed.hrefs() == ["rr.css", "index.html", "map-1.html", "how.html"]


def test_nav_label_is_escaped_and_current_page_is_marked():
    html = _render()
    assert "Map &lt;one&gt;" in html
    assert "<one>" not in html
    current = [e for e in parse_page(html).tags("a") if "aria-current" in e.attrs]
    assert [e.attrs["href"] for e in current] == ["map-1.html"]


def test_template_text_holds_no_digit():
    visible = parse_page(_render(body="")).visible_text()
    assert not re.search(r"\d", visible.replace("Map <one>", ""))


# ---------------------------------------------------------------------------
# CSP
# ---------------------------------------------------------------------------

CSP_NO_SCRIPT = "default-src 'none'; style-src 'self' file:; base-uri 'none'; form-action 'none'"


def _csp_of(html: str) -> str:
    meta = [
        e for e in parse_page(html).tags("meta") if e.attrs.get("http-equiv") == "Content-Security-Policy"
    ]
    assert len(meta) == 1
    return str(meta[0].attrs["content"])


def test_csp_without_script_is_exact_and_has_no_script_src():
    html = _render()
    assert _csp_of(html) == CSP_NO_SCRIPT
    assert "script-src" not in html
    assert "<script" not in html


def test_csp_with_script_carries_the_sha256_of_the_exact_bytes():
    script = "var a = 1;"
    html = _render(script=script, name="spot.html")
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    assert _csp_of(html) == CSP_NO_SCRIPT + f"; script-src 'sha256-{digest}'"
    assert "<script>" + script + "</script>" in html
    parsed = parse_page(html)
    assert len(parsed.tags("script")) == 1
    assert parsed.script_text == script


def test_script_hash_covers_non_ascii_utf8_bytes():
    script = "var s = '\u00e9';"
    digest = base64.b64encode(hashlib.sha256(script.encode("utf-8")).digest()).decode("ascii")
    assert shell.script_source(script) == f"'sha256-{digest}'"


def test_script_with_closing_tag_is_refused():
    with pytest.raises(ValueError):
        _render(script="a</SCRIPT>b", name="spot.html")


def test_no_fake_script_constant_in_shell():
    assert not hasattr(shell, "SPOT_SCRIPT")
    assert _render(name="spot.html") .count("<script") == 0


@pytest.mark.parametrize(
    "name", ["map-1.html", "index.html", "how.html", "harden-1.html", "guard-1.html", "spot.html.bak", "xspot.html"]
)
def test_script_on_a_page_other_than_spot_is_refused(name):
    with pytest.raises(ValueError):
        _render(script="var a = 1;", name=name)
    # With no script the same page renders, with no script-src and no script tag.
    html = _render(name=name)
    assert "script-src" not in html and "<script" not in html


def test_spot_page_with_a_script_renders_the_one_script():
    html = _render(script="var a = 1;", name="spot.html")
    assert html.count("<script") == 1 and "script-src 'sha256-" in html
    assert shell.SPOT_NAME == "spot.html"


# ---------------------------------------------------------------------------
# Links
# ---------------------------------------------------------------------------


def test_link_without_and_with_base_url():
    assert shell.link("", "map-1.html") == "map-1.html"
    assert shell.link("/red-rabbit/", "map-1.html") == "/red-rabbit/map-1.html"
    assert shell.link("/", "index.html") == "/index.html"
    assert shell.link("", "map-1.html", "cell-2-1") == "map-1.html#cell-2-1"
    assert shell.link("/a/", "map-1.html", "row-1") == "/a/map-1.html#row-1"


@pytest.mark.parametrize(
    "bad",
    ["//", "///", "//evil.example/", "//evil.example/x/", "a/", "/a", "https://x/", "/a b/", "/a?b/", "/a#b/", "/a\\b/", "/a/\n"],
)
def test_base_url_that_is_not_a_local_prefix_is_refused(bad):
    with pytest.raises(ValueError):
        shell.link(bad, "index.html")
    with pytest.raises(ValueError):
        shell.check_base_url(bad)
    with pytest.raises(ValueError):
        _render(base_url=bad)


@pytest.mark.parametrize("good", ["/", "/a/", "/a/b/", "/a//b/", "/a///b/", "/~user/", "/a.b_c-d/", ""])
def test_base_url_that_is_a_local_prefix_is_accepted(good):
    assert shell.check_base_url(good) == good
    assert shell.link(good, "index.html") == good + "index.html"
    assert not shell.link(good, "index.html").startswith("//")
    html = _render(base_url=good)
    assert 'href="' + good + 'rr.css"' in html


@pytest.mark.parametrize(
    "bad", ["", "../x.html", "a/b.html", "//x", "https://x/y.html", "a:b", "a b.html", ".hidden", "x.html\n", "javascript:x"]
)
def test_link_refuses_a_name_that_is_not_a_flat_file_name(bad):
    with pytest.raises(ValueError):
        shell.link("", bad)


@pytest.mark.parametrize("bad", ["a b", "a\"b", "#x", "x#y", "-x", "javascript:x"])
def test_link_refuses_a_fragment_that_is_not_a_fixed_id(bad):
    with pytest.raises(ValueError):
        shell.link("", "map-1.html", bad)


def test_rendered_links_use_the_base_url():
    parsed = parse_page(_render(base_url="/red-rabbit/"))
    assert parsed.hrefs() == [
        "/red-rabbit/rr.css",
        "/red-rabbit/index.html",
        "/red-rabbit/map-1.html",
        "/red-rabbit/how.html",
    ]


def test_readme_url_is_the_one_exact_exception():
    assert (
        shell.readme_url("https://github.com/acme/red-rabbit")
        == "https://github.com/acme/red-rabbit/blob/main/README.md"
    )
    for bad in (
        "http://github.com/acme/red-rabbit",
        "https://github.com/acme",
        "https://github.com/acme/red-rabbit/",
        "https://github.com/acme/red-rabbit/x",
        "https://github.com.evil.example/acme/red-rabbit",
        "https://evil.example/acme/red-rabbit",
        "//github.com/acme/red-rabbit",
        "https://github.com/acme/red-rabbit\n",
        "",
    ):
        with pytest.raises(ValueError):
            shell.readme_url(bad)


def test_link_never_returns_an_absolute_or_protocol_relative_url():
    for base in ("", "/", "/a/b/"):
        href = shell.link(base, "index.html")
        assert not href.startswith("//") and "://" not in href


# ---------------------------------------------------------------------------
# Sources
# ---------------------------------------------------------------------------


def test_run_id_is_the_first_twelve_hex_of_sha256():
    data = b"abc"
    assert sources.run_id(data) == hashlib.sha256(data).hexdigest()[:12]
    assert len(sources.run_id(b"")) == 12


def test_read_source_hashes_the_original_bytes_outside_a_tree():
    data = b"\xef\xbb\xbf{\r\n  \"a\": 1\r\n}\r\n"
    with temp_folder() as tmp:
        path = tmp / "drill-record.json"
        path.write_bytes(data)
        src = sources.read_source("drill", path)
    assert src.data == data
    assert src.sha256 == hashlib.sha256(data).hexdigest()
    assert src.run_id == src.sha256[:12]
    assert src.location == "held outside the repository"
    assert src.name == "drill-record.json"
    assert src.kind == "drill"


def test_read_source_unknown_kind_and_missing_file():
    with temp_folder() as tmp:
        with pytest.raises(ValueError):
            sources.read_source("other", tmp / "x.json")
        with pytest.raises(sources.InputError) as err:
            sources.read_source("harden", tmp / "missing.json")
    assert "--harden" in str(err.value) and "missing.json" in str(err.value)
    assert str(tmp) not in str(err.value)


def test_repo_relative_inside_and_outside_a_tree_with_a_git_folder():
    with temp_folder() as tmp:
        tree = tmp / "tree"
        (tree / ".git").mkdir(parents=True)
        inner = tree / "apps" / "line"
        inner.mkdir(parents=True)
        record = inner / "drill-record.json"
        record.write_bytes(b"{}")
        loose = tmp / "loose.json"
        loose.write_bytes(b"{}")
        assert sources.repo_relative(record) == "apps/line/drill-record.json"
        assert sources.repo_relative(loose) is None
        assert sources.work_tree_root(record) == tree.resolve()
        assert sources.work_tree_root(inner) == tree.resolve()
        assert sources.work_tree_root(loose) is None
        assert sources.read_source("drill", record).location == "apps/line/drill-record.json"
        assert sources.read_source("drill", loose).location == "held outside the repository"


def test_repo_relative_in_a_real_repository():
    with temp_folder() as tmp:
        info = make_repo(tmp)
        assert sources.repo_relative(info.path / "src" / "app.py") == "src/app.py"
        assert sources.work_tree_root(info.path / "src") == info.path.resolve()


def test_work_tree_root_starts_no_process(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("a process was started")

    with temp_folder() as tmp:
        (tmp / "t" / ".git").mkdir(parents=True)
        (tmp / "t" / "f.json").write_bytes(b"{}")
        monkeypatch.setattr(subprocess, "run", boom)
        monkeypatch.setattr(subprocess, "Popen", boom)
        assert sources.work_tree_root(tmp / "t" / "f.json") == (tmp / "t").resolve()
        assert sources.repo_relative(tmp / "t" / "f.json") == "f.json"


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------


def test_plan_dataclasses_are_frozen():
    info = plan.SourceInfo("drill", "a" * 12, "a" * 64, "x.json", "x.json")
    with pytest.raises(dataclasses.FrozenInstanceError):
        info.kind = "guard"  # type: ignore[misc]
    site = plan.SitePlan(title="T")
    with pytest.raises(dataclasses.FrozenInstanceError):
        site.title = "U"  # type: ignore[misc]
    assert site.drills == () and site.hardens == () and site.providers == () and site.spot is None
    assert site.base_url == "" and site.repo_url is None
    card = plan.Card("drill", "H", (("a", "b"),), "map-1.html")
    with pytest.raises(dataclasses.FrozenInstanceError):
        card.heading = "x"  # type: ignore[misc]


def test_site_files_are_sorted_by_name():
    files = plan.SiteFiles({"rr.css": b"c", ".nojekyll": b"", "index.html": b"i"})
    assert list(files.files) == [".nojekyll", "index.html", "rr.css"]


def test_site_files_owns_an_immutable_copy_of_its_input():
    source = {"rr.css": b"c", "index.html": bytearray(b"i")}
    files = plan.SiteFiles(source)
    # The caller's dict and bytearray can change; the site files cannot.
    source["evil.html"] = b"<script>"
    source["rr.css"] = b"changed"
    source["index.html"][:] = b"X"
    assert dict(files.files) == {"index.html": b"i", "rr.css": b"c"}
    assert all(type(value) is bytes for value in files.files.values())
    assert list(files.files) == ["index.html", "rr.css"]


def test_site_files_mapping_cannot_be_mutated_by_a_caller():
    files = plan.SiteFiles({"index.html": b"i"})
    with pytest.raises(TypeError):
        files.files["x.html"] = b"x"  # type: ignore[index]
    with pytest.raises(TypeError):
        del files.files["index.html"]  # type: ignore[attr-defined]
    with pytest.raises(AttributeError):
        files.files.update({"x.html": b"x"})  # type: ignore[attr-defined]
    with pytest.raises(dataclasses.FrozenInstanceError):
        files.files = {}  # type: ignore[misc]
    assert dict(files.files) == {"index.html": b"i"}


def test_site_files_with_equal_content_are_equal_whatever_the_input_order():
    first = plan.SiteFiles({"b.html": b"b", "a.html": b"a"})
    second = plan.SiteFiles({"a.html": b"a", "b.html": b"b"})
    assert first == second
    assert first.files == {"a.html": b"a", "b.html": b"b"}


def test_site_files_refuse_values_that_are_not_bytes_and_keys_that_are_not_text():
    with pytest.raises(TypeError):
        plan.SiteFiles({"a.html": "text"})  # type: ignore[dict-item]
    with pytest.raises(TypeError):
        plan.SiteFiles({1: b"x"})  # type: ignore[dict-item]


def test_scan_of_site_files_does_not_follow_later_changes_of_the_input():
    from redrabbit.report import scan

    source = {"index.html": b"<p>ok</p>\n"}
    files = plan.SiteFiles(source)
    source["index.html"] = b"<script>x</script>\n"
    source["extra.html"] = b"<iframe></iframe>\n"
    assert scan.violations(files.files) == []


def test_plan_has_no_untyped_any_for_harden_and_spot():
    hints = dataclasses.fields(plan.HardenSource), dataclasses.fields(plan.SpotInput)
    texts = {f.name: str(f.type) for group in hints for f in group}
    assert "Any" not in texts["view"] and "HardenView" in texts["view"]
    assert "Any" not in texts["rounds"] and "Round" in texts["rounds"]
    assert not hasattr(plan, "Any")


def test_drill_source_holds_a_real_map_view():
    from _report_support import drill_record_bytes, make_drill_dict, make_drill_record

    record = make_drill_record()
    data = drill_record_bytes(make_drill_dict())
    with temp_folder() as tmp:
        path = tmp / "drill-record.json"
        path.write_bytes(data)
        src = sources.read_source("drill", path)
    drill = plan.DrillSource(src, record, build_map_view(record), 1)
    assert drill.view.columns and drill.n == 1


def test_provider_protocol_accepts_a_conforming_object():
    class P:
        kind = "guard"

        def sources(self):
            return ()

        def cards(self, ledger):
            return ()

        def pages(self, ctx):
            return {}

    assert isinstance(P(), plan.Provider)
    assert not isinstance(object(), plan.Provider)


def test_modules_are_utf8_without_bom_and_lf():
    for module in (plan, sources, shell):
        raw = open(module.__file__, "rb").read()
        assert not raw.startswith(b"\xef\xbb\xbf")
        assert b"\r" not in raw
