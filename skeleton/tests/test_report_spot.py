"""The spot the rabbit modules, page and command inputs (tasks 3.5, 3.6 and 3.7).

The pure parts (``parse_patch``, ``build_round``, the page) run on fixed texts and on generated
patches. The tests that read a real git repository build it under the system temp folder with
``_report_support.make_repo``: repo-local identity, no global git configuration, no network.
"""

from __future__ import annotations

import base64
import hashlib
import html as html_lib
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path

import pytest
from hypothesis import example, given, settings, strategies as st

from _report_g3 import (
    CRITERIA,
    OPS_PATH,
    PATCH_R1,
    fake_blob,
    ops_lines,
    ops_patch,
    ops_text,
    rounds_of,
    spot_drill_dict,
    write_rabbit_folder,
)
from _report_site import drill_source
from _report_strategies import base_texts, file_paths, hostile_text, make_patch, patch_cases
from _report_support import (
    answer_dict,
    answer_entry,
    code_rabbit_dict,
    drill_record_bytes,
    make_drill_dict,
    make_repo,
    run_git,
    temp_folder,
)
from redrabbit import maphtml
from redrabbit.report import build, cli, gitblob, scan, spotpage
from redrabbit.report.plan import SitePlan, SpotInput
from redrabbit.report.privacyfile import privacy_of_spot
from redrabbit.report.redact import redact
from redrabbit.report.shell import script_source
from redrabbit.report.spot import FilePatch, Hunk, Round, Skip, build_round, candidates, option_order_is_a, parse_patch
from redrabbit.report.text import criterion, h

NEW_FILE_PATCH = (
    "diff --git a/docs/new.txt b/docs/new.txt\n"
    "new file mode 100644\n"
    "--- /dev/null\n"
    "+++ b/docs/new.txt\n"
    "@@ -0,0 +1,3 @@\n"
    "+one\n"
    "+two\n"
    "+three\n"
)
DELETED_FILE_PATCH = (
    "diff --git a/old.txt b/old.txt\n"
    "deleted file mode 100644\n"
    "--- a/old.txt\n"
    "+++ /dev/null\n"
    "@@ -1,2 +0,0 @@\n"
    "-a\n"
    "-b\n"
)
BINARY_PATCH = "diff --git a/img.bin b/img.bin\nindex 1..2 100644\nBinary files a/img.bin and b/img.bin differ\n"


@pytest.fixture
def tmp():
    with temp_folder("rr-spot-") as path:
        yield path


# ---------------------------------------------------------------------------
# parse_patch
# ---------------------------------------------------------------------------


def test_parse_patch_one_file_one_hunk():
    (file,) = parse_patch(PATCH_R1)
    assert (file.path, file.old_path) == (OPS_PATH, OPS_PATH)
    (hunk,) = file.hunks
    assert (hunk.old_start, hunk.old_len, hunk.new_start, hunk.new_len) == (2, 7, 2, 7)
    assert [t for t, _ in hunk.lines].count("-") == 1 and [t for t, _ in hunk.lines].count("+") == 1
    assert hunk.after() == ("    return a + 1", "", "def op2(a, b):", "    return a - 2", "", "def op3(a, b):",
                            "    return a + 3")


def test_parse_patch_several_files_in_order():
    other = ops_patch(1, "    return a * 1", path="src/other.py")
    files = parse_patch(PATCH_R1 + other)
    assert [f.path for f in files] == [OPS_PATH, "src/other.py"]
    two_hunks = (
        "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n"
        "@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n"
        "@@ -20,3 +20,3 @@\n x\n-y\n+Y\n z\n"
    )
    (file,) = parse_patch(two_hunks)
    assert [(h.old_start, h.new_start) for h in file.hunks] == [(1, 1), (20, 20)]


def test_parse_patch_skips_new_deleted_and_binary_files():
    files = parse_patch(NEW_FILE_PATCH + DELETED_FILE_PATCH + BINARY_PATCH + PATCH_R1)
    assert [f.path for f in files] == [OPS_PATH]
    assert parse_patch(NEW_FILE_PATCH) == () and parse_patch(DELETED_FILE_PATCH) == () and parse_patch(BINARY_PATCH) == ()


def test_parse_patch_skips_the_no_newline_marker():
    patch = (
        "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n"
        "@@ -1,3 +1,3 @@\n a\n b\n-c\n\\ No newline at end of file\n+C\n\\ No newline at end of file\n"
    )
    (file,) = parse_patch(patch)
    assert file.hunks[0].lines == ((" ", "a"), (" ", "b"), ("-", "c"), ("+", "C"))


def test_parse_patch_reads_a_rename_with_a_hunk_and_a_plain_unified_diff():
    renamed = (
        "diff --git a/old.py b/new.py\nsimilarity index 90%\nrename from old.py\nrename to new.py\n"
        "--- a/old.py\n+++ b/new.py\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n"
    )
    (file,) = parse_patch(renamed)
    assert (file.path, file.old_path) == ("new.py", "old.py")
    plain = "--- a/x.py\n+++ b/x.py\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n--- a/y.py\n+++ b/y.py\n@@ -1 +1 @@\n-q\n+Q\n"
    assert [(f.path, f.hunks[0].old_len) for f in parse_patch(plain)] == [("x.py", 3), ("y.py", 1)]


def test_parse_patch_keeps_blank_context_lines_and_crlf_files():
    patch = "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1,3 +1,3 @@\n a\n\n-c\n+C\n"  # a bare empty line is context
    assert parse_patch(patch)[0].hunks[0].after() == ("a", "", "C")
    crlf = "diff --git a/f b/f\r\n--- a/f\r\n+++ b/f\r\n@@ -1,2 +1,2 @@\r\n a\r\n-b\r\n+B\r\n"
    assert parse_patch(crlf)[0].hunks[0].after() == ("a", "B")


@pytest.mark.parametrize(
    "patch",
    [
        "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ nonsense @@\n a\n",
        "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1,3 +1,3 @@\n a\n-b\n",  # ends early
        "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1,1 +1,2 @@\n-a\n+A\n ctx\n",  # more old lines than counted
        "diff --git a/f b/f\n--- a/f\n+++ b/f\n@@ -1,2 +1,2 @@\n a\n?b\n",  # a bad line tag
        "@@ -1,2 +1,2 @@\n a\n b\n",  # a hunk with no file
    ],
)
def test_parse_patch_raises_on_a_patch_that_does_not_parse_and_build_round_skips_it(patch):
    with pytest.raises(ValueError):
        parse_patch(patch)
    assert build_round("r", patch, fake_blob) == Skip("patch not readable")


def test_parse_patch_of_text_without_a_diff_holds_no_file():
    assert parse_patch("") == () and parse_patch("hello\nworld\n") == ()


# ---------------------------------------------------------------------------
# build_round
# ---------------------------------------------------------------------------


def test_build_round_on_fixed_texts():
    got = build_round("r1", PATCH_R1, fake_blob)
    assert isinstance(got, Round)
    lines = ops_lines()
    assert got.path == OPS_PATH and len(got.rabbit_lines) == len(got.decoy_lines) == 7
    assert got.rabbit_lines[3] == "    return a - 2"
    # The decoy is an unchanged slice of the base file, clear of the changed lines 2 to 8.
    starts = [s for s in range(len(lines) - 6) if tuple(lines[s:s + 7]) == got.decoy_lines]
    assert starts and all(s >= 8 or s + 7 <= 1 for s in starts)
    assert got == build_round("r1", PATCH_R1, fake_blob)  # a pure function
    assert got.rabbit_is_a == (int(hashlib.sha256(b"order:r1").hexdigest()[:2], 16) % 2 == 0)


def test_rename_only_admits_the_committed_blob_path(tmp):
    repo = make_repo(tmp, {"src/mod.py": "a\nb\nc\ndecoy_one\ndecoy_two\ndecoy_three\n"})
    patch = "--- a/src/mod.py\n+++ b/ZqxProbePerson/mod.py\n@@ -1,3 +1,3 @@\n a\n-b\n+patch_only\n c\n"
    got = build_round("r", patch, gitblob.BlobReader(repo.path, repo.base_commit))
    assert isinstance(got, Round)
    privacy = privacy_of_spot(SpotInput(1, (got,)))
    assert "ZqxProbePerson" not in privacy.identifiers
    assert "ZqxProbePerson/mod.py" not in privacy.tracked
    assert got.path == "src/mod.py" and got.path in privacy.tracked
    assert "decoy_one" in privacy.identifiers and "patch_only" not in privacy.identifiers


def test_pure_add_has_no_committed_blob_for_spot():
    patch = "--- /dev/null\n+++ b/ZqxProbePerson/mod.py\n@@ -0,0 +1,3 @@\n+a\n+b\n+c\n"
    assert build_round("r", patch, pytest.fail) == Skip("no hunk of 3 to 40 lines")


def test_the_option_order_depends_on_the_rabbit_id_alone():
    for rabbit_id in ("r1", "r2", "zz", "x" * 40):
        a = build_round(rabbit_id, PATCH_R1, fake_blob)
        b = build_round(rabbit_id, ops_patch(13, "    return a - 5"), fake_blob)
        assert a.rabbit_is_a == b.rabbit_is_a == option_order_is_a(rabbit_id)
    assert {option_order_is_a(f"r{i}") for i in range(20)} == {True, False}


def test_build_round_picks_the_first_file_and_hunk_that_fit():
    big = make_patch("src/big.py", [f"l{i}" for i in range(80)], [f"l{i}" if i != 40 else "X" for i in range(80)])
    # n=3 context: 7 lines. A one-line file change with no context has 1 line and does not fit.
    tiny = "diff --git a/t.py b/t.py\n--- a/t.py\n+++ b/t.py\n@@ -1 +1 @@\n-a\n+A\n"
    got = build_round("rid", NEW_FILE_PATCH + tiny + PATCH_R1 + big, fake_blob)
    assert isinstance(got, Round) and got.path == OPS_PATH


def test_build_round_skips_with_a_reason():
    assert build_round("r", NEW_FILE_PATCH, fake_blob) == Skip("no hunk of 3 to 40 lines")
    tiny = "diff --git a/t.py b/t.py\n--- a/t.py\n+++ b/t.py\n@@ -1 +1 @@\n-a\n+A\n"
    assert build_round("r", tiny, fake_blob) == Skip("no hunk of 3 to 40 lines")
    only_removed = "diff --git a/t.py b/t.py\n--- a/t.py\n+++ b/t.py\n@@ -1,4 +1,3 @@\n a\n-b\n c\n d\n"
    assert build_round("r", only_removed, fake_blob) == Skip("no hunk of 3 to 40 lines")  # no added line
    assert build_round("r", PATCH_R1, lambda path: None) == Skip("source file not readable")
    assert build_round("r", PATCH_R1, lambda path: "short\n") == Skip("no unchanged hunk of the same size")
    big_blob = "".join(f"q{i}\n" for i in range(100))
    edge = "diff --git a/w.py b/w.py\n--- a/w.py\n+++ b/w.py\n@@ -1,40 +1,40 @@\n" + "".join(f" q{i}\n" for i in range(39)) + "-q39\n+y\n"
    assert isinstance(build_round("r", edge, lambda path: big_blob), Round)  # 40 lines after the patch
    long = "diff --git a/w.py b/w.py\n--- a/w.py\n+++ b/w.py\n@@ -1,41 +1,41 @@\n" + "".join(f" q{i}\n" for i in range(40)) + "-q40\n+y\n"
    assert build_round("r", long, lambda path: big_blob) == Skip("no hunk of 3 to 40 lines")  # 41 lines after the patch
    three = "diff --git a/w.py b/w.py\n--- a/w.py\n+++ b/w.py\n@@ -1,3 +1,3 @@\n q0\n-q1\n+y\n q2\n"
    assert isinstance(build_round("r", three, lambda path: big_blob), Round)  # 3 lines after the patch


def test_build_round_refuses_a_path_that_is_not_plain():
    for path in ("../x.py", "/etc/x", "C:/x.py", "a/../b.py", "a\\b.py"):
        patch = f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1,3 +1,3 @@\n a\n-b\n+B\n c\n"
        asked: list[str] = []
        assert build_round("r", patch, lambda p: asked.append(p) or "x\n" * 30) == Skip("no hunk of 3 to 40 lines")
        assert asked == []


def test_a_decoy_never_starts_on_a_blank_line_and_holds_half_non_blank_lines():
    lines = ["", "", "", "", "", "a", "", "", "b", "c", "d", "e", "f", "g", "h", "i", "j", "k"]
    got = candidates(lines, 4, [range(0, 2)])
    assert got and all(lines[s].strip() for s in got)
    assert all(sum(1 for line in lines[s:s + 4] if line.strip()) >= 2 for s in got)
    assert 5 in got  # "a", "", "", "b": starts non-blank and holds two non-blank lines
    assert 6 not in got and 7 not in got  # these start on a blank line
    assert candidates(["x", "", "", "", "y", "", "", "", "z"], 4, []) == []  # one non-blank line of four is below half
    assert candidates(["x", "", "y", "", "z", "", "", ""], 4, []) == [0, 2]  # two of four is exactly half


def test_a_decoy_that_reads_like_the_changed_hunk_is_skipped():
    patch = "diff --git a/f.py b/f.py\n--- a/f.py\n+++ b/f.py\n@@ -1,4 +1,4 @@\n same\n same\n same\n-same\n+same\n"
    got = build_round("r", patch, lambda path: "same\n" * 30)
    assert got == Skip("the unchanged hunk reads the same as the changed one")


# ---------------------------------------------------------------------------
# read_blob on a real repository
# ---------------------------------------------------------------------------


def test_read_blob_reads_the_committed_text_and_none_on_any_failure(tmp):
    repo = make_repo(tmp, {OPS_PATH: ops_text(), "README.md": "hello\n"})
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    # A later edit of the working tree is not what a commit holds.
    (repo.path / OPS_PATH).write_text("changed\n", encoding="utf-8", newline="\n")
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert gitblob.read_blob(repo.path, repo.base_commit, "src/missing.py") is None
    assert gitblob.read_blob(repo.path, "0" * 40, OPS_PATH) is None
    for bad in ("../README.md", "src/../README.md", "/README.md", "", "src\\ops.py", "C:/x", "a//b"):
        assert gitblob.read_blob(repo.path, repo.base_commit, bad) is None, bad
    for bad_commit in ("", "-p", "--output=x", "a b", "x:y"):
        assert gitblob.read_blob(repo.path, bad_commit, OPS_PATH) is None, bad_commit
    assert gitblob.read_blob(tmp / "no-such-folder", repo.base_commit, OPS_PATH) is None


def test_read_blob_is_the_only_process_and_writes_nothing(tmp, monkeypatch):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    before = run_git(repo.path, "status", "--porcelain").stdout
    calls: list[dict] = []
    guard_calls: list[dict] = []
    real = subprocess.Popen
    guarded = gitblob._guard.run_git

    def spy(*args, **kwargs):
        calls.append({"args": args, "kwargs": kwargs})
        return real(*args, **kwargs)

    def guard_spy(*args, **kwargs):
        guard_calls.append(kwargs)
        return guarded(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    monkeypatch.setattr(gitblob._guard, "run_git", guard_spy)
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) == ops_text()
    assert calls and len(calls) == len(guard_calls)
    assert all(kw["timeout"] == 30 and kw["max_output_bytes"] > 0 for kw in guard_calls)
    for call in calls:
        argv, kw = call["args"][0], call["kwargs"]
        assert argv[:2] == ["git", "--no-pager"] and "show" not in argv
        assert kw["shell"] is False and "encoding" not in kw and "text" not in kw
        assert kw["stdout"] == subprocess.PIPE and kw["stderr"] == subprocess.DEVNULL
        assert kw["env"]["GIT_NO_LAZY_FETCH"] == "1"
        assert kw["env"]["GIT_ALLOW_PROTOCOL"] in ("", "none")
    assert run_git(repo.path, "status", "--porcelain").stdout == before


@pytest.mark.parametrize("error", [OSError("no git"), subprocess.TimeoutExpired("git", 30)])
def test_read_blob_returns_none_when_the_call_fails(tmp, monkeypatch, error):
    repo = make_repo(tmp, {OPS_PATH: ops_text()})
    def boom(*a, **k):
        raise error

    monkeypatch.setattr(subprocess, "Popen", boom)
    assert gitblob.read_blob(repo.path, repo.base_commit, OPS_PATH) is None


def test_read_blob_returns_none_for_output_above_the_cap(tmp, monkeypatch):
    repo = make_repo(tmp, {"above.py": "x" * 11, "exact.py": "x" * 10})
    monkeypatch.setattr(gitblob, "MAX_CHARS", 10)
    assert gitblob.read_blob(repo.path, repo.base_commit, "above.py") is None
    assert gitblob.read_blob(repo.path, repo.base_commit, "exact.py") == "x" * 10


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------


def spot_site(d: dict | None = None, rounds=None):
    d = spot_drill_dict() if d is None else d
    drill = drill_source(d)
    spot = SpotInput(drill_n=1, rounds=rounds_of(d) if rounds is None else rounds)
    return build.build_site(SitePlan(title="T", drills=(drill,), spot=spot)), drill, spot


def page_text(files, name="spot.html") -> str:
    return files.files[name].decode("utf-8")


def test_the_script_between_the_tags_is_spot_script_and_its_hash_is_in_the_csp():
    files, *_ = spot_site()
    page = page_text(files)
    assert page.count("<script") == 1 and page.count("</script>") == 1
    inner = page[page.index("<script>") + len("<script>"):page.index("</script>")]
    assert inner == spotpage.SPOT_SCRIPT
    digest = base64.b64encode(hashlib.sha256(inner.encode("utf-8")).digest()).decode("ascii")
    assert f"script-src 'sha256-{digest}'" in page
    assert spotpage.script_hash() == "sha256-" + digest
    assert script_source(inner) == f"'sha256-{digest}'"
    assert page.endswith("</script>\n</body>\n</html>\n")  # no newline or indent added around the script
    for name, data in files.files.items():
        assert (b"<script" in data) == (name == "spot.html"), name


def test_spot_script_is_small_and_makes_no_request():
    script = spotpage.SPOT_SCRIPT
    assert len(script.encode("utf-8")) <= 1000
    for word in ("fetch", "XMLHttpRequest", "eval", "innerHTML", "document.write", "location", "http", "</script",
                 "localStorage", "sessionStorage", "cookie", "import(", "WebSocket", "sendBeacon", "Function("):
        assert word not in script
    assert "10" in script and script.count("<output") == 0 and 'createElement("output")' in script


def test_the_spot_page_and_the_site_pass_the_output_scan():
    files, *_ = spot_site()
    assert scan.violations(files.files) == []
    with_base = build.build_site(SitePlan(title="T", base_url="/rr/", drills=(drill_source(spot_drill_dict()),),
                                          spot=SpotInput(1, rounds_of(spot_drill_dict()))))
    assert scan.violations(with_base.files, base_url="/rr/") == []


def test_the_page_states_how_the_options_read_and_the_question():
    page = page_text(spot_site()[0])
    assert "Option A and option B show the file as it reads. The diff is shown on the reveal." in page
    assert page.count("Which one is the rabbit?") == 2
    assert page.count('<details class="rr-reveal">') == 2


def test_the_index_and_every_page_link_to_the_spot_page():
    files, *_ = spot_site()
    assert 'href="spot.html"' in page_text(files, "index.html")
    for name in ("map-1.html", "how.html", "spot.html"):
        assert 'href="spot.html"' in page_text(files, name)  # the header navigation
    assert 'href="spot.html"' not in page_text(build.build_site(SitePlan(title="T", drills=(drill_source(spot_drill_dict()),))), "index.html")


def test_the_reveal_holds_the_answer_the_diff_the_claim_the_criterion_and_each_gate_verdict():
    d = spot_drill_dict()
    files, drill, spot = spot_site(d)
    page = page_text(files)
    for k, rnd in enumerate(spot.rounds, start=1):
        start = page.index(f'<section id="round-{k}">')
        section = page[start:page.index("</section>", start)]
        reveal = section[section.index('<details class="rr-reveal">'):]
        assert ("The rabbit is Option A." if rnd.rabbit_is_a else "The rabbit is Option B.") in reveal
        rabbit = next(r for r in d["rabbits"] if r["rabbit_id"] == rnd.rabbit_id)
        assert maphtml.esc(rabbit["patch"]) in reveal and maphtml.esc(rabbit["claim"]) in reveal
        crit = dict(CRITERIA)[rabbit["promise_id"]]
        assert rabbit["promise_id"] in reveal and ("<strong>two</strong>" in reveal or "<code>five</code>" in reveal), crit
        for entry in d["answers"]:
            if entry["rabbit_id"] == rnd.rabbit_id:
                cls = ' class="rr-cell--escaped"' if entry["answer"]["verdict"] == "ESCAPED" else ""
                assert f"<li{cls}><span>{entry['gate']}</span>: <span>{entry['answer']['verdict']}</span></li>" in reveal


class _Visible(HTMLParser):
    """The text a reader sees with every ``<details>`` closed: its summary, nothing of its body."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._details = 0
        self._summary = False
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag == "details":
            self._details += 1
        elif tag == "summary":
            self._summary = True

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip -= 1
        elif tag == "details":
            self._details -= 1
        elif tag == "summary":
            self._summary = False

    def handle_data(self, data):
        if not self._skip and (self._details == 0 or self._summary):
            self.out.append(data)


def visible_text(page: str) -> str:
    parser = _Visible()
    parser.feed(page)
    parser.close()
    return "".join(parser.out)


def test_nothing_of_the_answer_is_visible_before_the_reveal():
    d = spot_drill_dict()
    files, _drill, spot = spot_site(d)
    seen = visible_text(page_text(files))
    answers = ["r1", "r2", "subtracts instead of adding", "AC-1", "AC-2", "Operation two", "Operation five",
               "caught", "escaped", "did not run", "ESCAPED", "CAUGHT", "examples", "full", "diff --git", "@@",
               "Show the answer".replace("Show the answer", "The rabbit is")]
    for needle in answers:
        assert needle not in seen, needle
    assert "Show the answer" in seen and seen.count("Which one is the rabbit?") == len(spot.rounds)


def _skeleton(page: str, k: int) -> str:
    """The markup of round ``k`` before its reveal, with the code of each block blanked."""
    start = page.index(f'<section id="round-{k}">')
    head = page[start:page.index('<details class="rr-reveal">', start)]
    head = re.sub(r'<pre class="rr-pre">.*?</pre>', "<pre/>", head, flags=re.S)
    return head.replace(f"round-{k}", "round-N").replace("Round " + str(k), "Round N")


def test_the_markup_before_the_reveal_does_not_say_which_option_is_the_rabbit():
    d = spot_drill_dict()
    files, drill, spot = spot_site(d)
    rnd = spot.rounds[0]
    flipped = Round(rnd.rabbit_id, rnd.path, rnd.rabbit_lines, rnd.decoy_lines, not rnd.rabbit_is_a)
    files2, *_ = spot_site(d, rounds=(flipped,) + spot.rounds[1:])
    a, b = page_text(files), page_text(files2)
    assert _skeleton(a, 1) == _skeleton(b, 1) == _skeleton(a, 2)
    start = a.index('<section id="round-1">')
    assert re.findall(r'id="([^"]*)"', a[start:a.index("</section>", start)]) == [
        "round-1", "round-1-option-a", "round-1-option-b"]
    # The code differs by orientation, and only there: the visible text of the block is the swap.
    assert a != b and visible_text(a).count("Option A") == visible_text(b).count("Option A")


def test_the_page_works_without_a_script_and_the_summary_is_plain_text():
    page = page_text(spot_site()[0])
    without = page[:page.index("<script>")] + page[page.index("</script>") + len("</script>"):]
    assert "<script" not in without and without.count("<summary>Show the answer</summary>") == 2


# ---------------------------------------------------------------------------
# The command: Requirement 11.7 and 11.11
# ---------------------------------------------------------------------------


class SpotWorld:
    """A real repository, a drill record that names its base commit, and the Rabbit_Folder."""

    def __init__(self, tmp: Path, *, files: dict | None = None) -> None:
        self.tmp = tmp
        self.repo = make_repo(tmp, {OPS_PATH: ops_text()} if files is None else files)
        self.d = spot_drill_dict(self.repo.base_commit)
        self.record = tmp / "records" / "drill-record.json"
        self.record.parent.mkdir()
        self.record.write_bytes(drill_record_bytes(self.d))
        self.rabbits = write_rabbit_folder(tmp / "rabbits", self.d)
        self.out = tmp / "site"

    def argv(self, **override) -> list[str]:
        args = {"--out": self.out, "--drill": self.record, "--spot": self.record, "--rabbits": self.rabbits,
                "--repo": self.repo.path}
        args.update(override)
        return [str(x) for pair in args.items() for x in pair]

    def run(self, capsys, **override):
        code = cli.main(self.argv(**override))
        captured = capsys.readouterr()
        return code, captured.out, captured.err

    def refused(self, capsys, **override) -> str:
        before = sorted(p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*") if ".git" not in p.parts)
        code, _out, err = self.run(capsys, **override)
        after = sorted(p.relative_to(self.tmp).as_posix() for p in self.tmp.rglob("*") if ".git" not in p.parts)
        assert code == 2, err
        assert after == before and not self.out.exists()
        return err


def test_a_good_run_writes_the_spot_page_reads_only_guarded_objects_and_leaves_the_repository_alone(tmp, capsys, monkeypatch):
    world = SpotWorld(tmp)
    calls: list[list[str]] = []
    real = subprocess.Popen

    def spy(args, *a, **k):
        calls.append(list(args))
        return real(args, *a, **k)

    status = run_git(world.repo.path, "status", "--porcelain").stdout
    monkeypatch.setattr(subprocess, "Popen", spy)
    code, out, err = world.run(capsys)
    monkeypatch.undo()
    assert (code, err) == (0, "")
    assert out.splitlines()[-1] == "Pages: 4" and "spot.html" in out.splitlines()
    commands = [args[args.index("cat-file"):] for args in calls if "cat-file" in args]
    assert commands.count(["cat-file", "-t", world.repo.base_commit]) == 1
    assert all(args[:2] == ["git", "--no-pager"] and "show" not in args for args in calls)
    assert sum("ls-tree" in args for args in calls) == 2
    assert sum(args[:2] == ["cat-file", "-s"] for args in commands) == 2
    assert sum(args[:2] == ["cat-file", "blob"] for args in commands) == 2
    page = (world.out / "spot.html").read_text(encoding="utf-8")
    assert page.count('<section id="round-') == 2 and OPS_PATH in page
    assert str(tmp) not in page
    assert run_git(world.repo.path, "status", "--porcelain").stdout == status
    assert run_git(world.repo.path, "rev-parse", "HEAD").stdout.strip() == world.repo.base_commit


def test_a_spot_record_that_is_not_one_of_the_drill_records_is_refused_naming_spot(tmp, capsys):
    world = SpotWorld(tmp)
    other = tmp / "records" / "other.json"
    other.write_bytes(drill_record_bytes(spot_drill_dict("1" * 40)))
    assert "--spot other.json" in world.refused(capsys, **{"--spot": other})
    assert "--spot" in world.refused(capsys, **{"--spot": tmp / "records" / "missing.json"})


def test_a_diff_that_differs_from_the_record_is_refused_naming_the_rabbit(tmp, capsys):
    world = SpotWorld(tmp)
    (world.rabbits / "r2.diff").write_bytes((PATCH_R1.replace("a - 2", "a * 2")).encode("utf-8"))
    err = world.refused(capsys)
    assert "'r2'" in err and "--rabbits" in err
    (world.rabbits / "r2.diff").write_bytes(world.d["rabbits"][1]["patch"].encode("utf-8"))
    assert world.run(capsys)[0] == 0


def test_a_rabbit_that_the_record_does_not_hold_is_refused_naming_the_rabbit(tmp, capsys):
    world = SpotWorld(tmp)
    (world.rabbits / "stray.diff").write_bytes(PATCH_R1.encode("utf-8"))
    manifest = (world.rabbits / "rabbits.json").read_text(encoding="utf-8")
    (world.rabbits / "rabbits.json").write_text(
        manifest.replace('"rabbits": [', '"rabbits": [{"diff": "stray.diff", "criterion": "AC-1", "description": "d"},'),
        encoding="utf-8", newline="\n")
    assert "'stray'" in world.refused(capsys)


def test_a_bad_rabbit_folder_or_repo_is_refused_naming_the_argument(tmp, capsys):
    world = SpotWorld(tmp)
    assert "--rabbits" in world.refused(capsys, **{"--rabbits": tmp / "nope"})
    assert "--repo" in world.refused(capsys, **{"--repo": tmp / "nope"})
    (world.rabbits / "rabbits.json").unlink()
    assert "--rabbits" in world.refused(capsys)
    write_rabbit_folder(world.rabbits, world.d)
    (world.rabbits / "rabbits.json").write_text("not json", encoding="utf-8")
    assert "--rabbits" in world.refused(capsys)


def test_when_no_round_can_be_built_the_command_exits_2_and_gives_each_reason(tmp, capsys):
    world = SpotWorld(tmp, files={"README.md": "no source here\n"})
    err = world.refused(capsys)
    assert "'r1': source file not readable" in err and "'r2': source file not readable" in err
    assert "no round could be built" in err


def test_a_rabbit_that_cannot_make_a_round_is_left_out_and_the_others_stay(tmp, capsys):
    d = spot_drill_dict()
    tiny = "diff --git a/src/ops.py b/src/ops.py\n--- a/src/ops.py\n+++ b/src/ops.py\n@@ -2 +2 @@\n-    return a + 1\n+    return a\n"
    d["rabbits"].append(code_rabbit_dict("r3", "AC-3", patch=tiny, claim="tiny"))
    with temp_folder("rr-spot-") as folder:
        repo = make_repo(folder, {OPS_PATH: ops_text()})
        d["base_commit"] = repo.base_commit
        record = folder / "drill.json"
        record.write_bytes(drill_record_bytes(d))
        rabbits = write_rabbit_folder(folder / "rabbits", d)
        out = folder / "site"
        code = cli.main(["--out", str(out), "--drill", str(record), "--spot", str(record), "--rabbits", str(rabbits),
                         "--repo", str(repo.path)])
        capsys.readouterr()
        assert code == 0
        page = (out / "spot.html").read_text(encoding="utf-8")
        assert page.count('<section id="round-') == 2 and "tiny" not in page


# ---------------------------------------------------------------------------
# Property 9
# ---------------------------------------------------------------------------

HUNK_RANGE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@", re.M)


def window_oracle(blob: str, patch: str, length: int, path: str | None = None) -> list[int]:
    """Every start that satisfies Requirement 11.4, computed with sets from the patch text."""
    lines = blob.split("\n")
    if lines[-1] == "":
        lines.pop()
    forbidden: set[int] = set()
    selected = path is None
    for line in patch.split("\n"):
        if line.startswith("--- "):
            selected = path is None or line[4:].split("\t", 1)[0] == "a/" + path
        match = HUNK_RANGE.match(line)
        if match is not None and selected:
            start = int(match.group(1))
            count = 1 if match.group(2) is None else int(match.group(2))
            forbidden |= set(range(start - 1, start - 1 + count))
    out = []
    for s in range(len(lines) - length + 1):
        window = lines[s:s + length]
        if window[0].strip() == "" or forbidden & set(range(s, s + length)):
            continue
        if sum(1 for w in window if w.strip()) >= -(-length // 2):
            out.append(s)
    return out


def after_oracle(patch: str) -> list[str]:
    body = patch.split("@@\n", 1)[1] if "@@\n" in patch else patch.split("@@ ", 1)[1].split("\n", 1)[1]
    after = []
    for line in body.split("\n"):
        if line.startswith(("@@", "diff --git ", "--- ")):
            break
        if line and line[0] in " +":
            after.append(line[1:])
    return after


@given(case=patch_cases(min_lines=24, max_lines=40), rabbit_id=st.text("abcdefgh-0123", min_size=1, max_size=8),
       extra=st.sampled_from(["", NEW_FILE_PATCH, DELETED_FILE_PATCH, BINARY_PATCH]))
@settings(max_examples=100, deadline=None)
def test_property_9_a_decoy_is_a_real_unchanged_slice_of_the_same_file(case, rabbit_id, extra):
    # Feature: report, Property 9: A decoy is a real, unchanged slice of the same file
    patch = extra + case.patch
    got = build_round(rabbit_id, patch, lambda path: case.base_text if path == case.path else None)
    assert got == build_round(rabbit_id, patch, lambda path: case.base_text if path == case.path else None)
    expected_after = after_oracle(case.patch)
    starts = window_oracle(case.base_text, case.patch, len(expected_after))
    lines = case.base_text.split("\n")[:-1]
    if not starts:
        assert got == Skip("no unchanged hunk of the same size")
        return
    index = int(hashlib.sha256(f"decoy:{rabbit_id}:{case.path}".encode("utf-8")).hexdigest(), 16) % len(starts)
    expected_decoy = lines[starts[index]:starts[index] + len(expected_after)]
    if expected_decoy == expected_after:
        assert got == Skip("the unchanged hunk reads the same as the changed one")
        return
    assert isinstance(got, Round)
    assert got.path == case.path and list(got.rabbit_lines) == expected_after
    assert list(got.decoy_lines) == expected_decoy
    assert got.decoy_lines[0].strip() and len(got.decoy_lines) == len(got.rabbit_lines)
    assert got.rabbit_is_a == (int(hashlib.sha256(f"order:{rabbit_id}".encode("utf-8")).hexdigest()[:2], 16) % 2 == 0)


@st.composite
def multi_hunk_spot_cases(draw):
    path = draw(file_paths)
    texts = draw(st.lists(hostile_text(single_line=True), min_size=40, max_size=60))
    old = [f"row{i} {text}" for i, text in enumerate(texts)]
    first = draw(st.integers(0, 3))
    last = draw(st.integers(len(old) - 4, len(old) - 1))
    new = list(old)
    new[first] += " changed first"
    new[last] += " changed last"
    other_path = "other/" + path
    other_new = list(old)
    other_new[len(old) // 2] += " changed other file"
    other = make_patch(other_path, old, other_new)
    if draw(st.booleans()):
        first_new, last_new = list(old), list(old)
        first_new[first] = new[first]
        last_new[last] = new[last]
        patch = make_patch(path, old, first_new) + other + make_patch(path, old, last_new)
    else:
        patch = make_patch(path, old, new) + other
    return path, "\n".join(old) + "\n", patch


@given(case=multi_hunk_spot_cases(), rabbit_id=st.text("abcdefgh-0123", min_size=1, max_size=8))
@settings(max_examples=100, deadline=None)
def test_property_9_every_hunk_of_the_chosen_file_excludes_decoys(case, rabbit_id):
    # Feature: report, Property 9: A decoy is a real, unchanged slice of the same file
    path, blob, patch = case
    got = build_round(rabbit_id, patch, lambda p: blob if p == path else None)
    after = after_oracle(patch)
    starts = window_oracle(blob, patch, len(after), path)
    assert starts
    index = int(hashlib.sha256(f"decoy:{rabbit_id}:{path}".encode("utf-8")).hexdigest(), 16) % len(starts)
    old = blob.split("\n")[:-1]
    expected = tuple(old[starts[index]:starts[index] + len(after)])
    assert isinstance(got, Round)
    assert got.path == path and got.rabbit_lines == tuple(after) and got.decoy_lines == expected
    assert got == build_round(rabbit_id, patch, lambda p: blob if p == path else None)
    assert got.rabbit_is_a == option_order_is_a(rabbit_id)


@given(case=patch_cases(min_lines=24, max_lines=40), a=st.text("abcdef", min_size=1, max_size=6),
       b=st.text("ghijkl", min_size=1, max_size=6))
@settings(max_examples=100, deadline=None)
def test_property_9_the_option_order_is_a_function_of_the_rabbit_id_alone(case, a, b):
    # Feature: report, Property 9: A decoy is a real, unchanged slice of the same file
    other = ops_patch(4, "    return a - 9")
    for rabbit_id in (a, b):
        first = build_round(rabbit_id, case.patch, lambda path: case.base_text)
        second = build_round(rabbit_id, other, fake_blob)
        if isinstance(first, Round) and isinstance(second, Round):
            assert first.rabbit_is_a == second.rabbit_is_a == option_order_is_a(rabbit_id)


@given(case=patch_cases(min_lines=24, max_lines=40))
@settings(max_examples=10, deadline=None)
def test_property_9_with_a_real_repository_the_blob_is_the_committed_text(case):
    # Feature: report, Property 9: A decoy is a real, unchanged slice of the same file
    with temp_folder("rr-blob-") as folder:
        repo = make_repo(folder, {case.path: case.base_text, "README.md": "x\n"})
        assert gitblob.read_blob(repo.path, repo.base_commit, case.path) == case.base_text
        assert gitblob.read_blob(repo.path, repo.base_commit, "src/missing-file.py") is None
        assert gitblob.read_blob(repo.path, "f" * 40, case.path) is None
        assert gitblob.read_blob(repo.path, repo.base_commit, "../" + case.path) is None
        got = build_round("rid", case.patch, lambda path: gitblob.read_blob(repo.path, repo.base_commit, path))
        assert got == build_round("rid", case.patch, lambda path: case.base_text)


# ---------------------------------------------------------------------------
# Property 10
# ---------------------------------------------------------------------------

DISTINCT_ID = st.text("0123456789abcdef", min_size=6, max_size=10).map(lambda s: "zqrabbit" + s)
VERDICT_WORDS = {"CAUGHT": "CAUGHT", "ESCAPED": "ESCAPED", "DID_NOT_RUN": "DID_NOT_RUN",
                 "BLOCKED_ELSEWHERE": "BLOCKED ELSEWHERE"}


@st.composite
def spot_cases(draw):
    path = draw(file_paths)
    texts = draw(st.lists(hostile_text(single_line=True), min_size=24, max_size=40))
    old = [f"row{i} {text}" for i, text in enumerate(texts)]
    base = "\n".join(old) + "\n"
    index = draw(st.integers(0, len(old) - 1))
    new = list(old)
    new[index] += " planted change"
    rabbit_id = draw(DISTINCT_ID)
    answers = []
    gates = draw(st.lists(st.one_of(st.sampled_from(["examples", "full", "reviewer", "unknown-gate", "/"]),
                                  hostile_text(single_line=True)), unique=True, max_size=4))
    for gate in gates:
        for seed in range(draw(st.integers(1, 2))):
            verdict = draw(st.sampled_from(list(VERDICT_WORDS)))
            answers.append(answer_entry(rabbit_id, gate, seed, answer_dict(verdict, gate, seed)))
    d = make_drill_dict(
        criteria=(("AC-1", "CRITERIONTOKEN " + draw(hostile_text())),),
        rabbits=[code_rabbit_dict(rabbit_id, "AC-1", patch=make_patch(path, old, new),
                                 claim="CLAIMTOKEN " + draw(hostile_text(single_line=True)))],
        answers=answers,
    )
    return d, path, base, rabbit_id


def explicit_spot_case(gates: tuple[tuple[str, str], ...]):
    path, rabbit_id = "src/explicit.py", "zqrabbit000000"
    old = [
        '<script>alert(1)</script>', r'C:\Users\alice\x',
        'Credits (32.50', 'of 50 covered in plan)', 'alice@example.com',
        *(f"row{i}" for i in range(5, 24)),
    ]
    new = list(old)
    new[1] += " planted change"
    data = make_drill_dict(
        criteria=(("AC-1", "CRITERIONTOKEN **strong** `code` <img src=x onerror=y> alice@example.com"),),
        rabbits=[code_rabbit_dict(rabbit_id, "AC-1", patch=make_patch(path, old, new),
                                 claim="CLAIMTOKEN <script>alert(1)</script> Credits (1 of 2)")],
        answers=[answer_entry(rabbit_id, gate, 0, answer_dict(verdict, gate, 0)) for gate, verdict in gates],
    )
    return data, path, "\n".join(old) + "\n", rabbit_id


@given(spot_cases())
@example(case=explicit_spot_case((("/", "BLOCKED_ELSEWHERE"),)))
@example(case=explicit_spot_case((("unknown-gate <script>alert(1)</script> alice@example.com", "DID_NOT_RUN"),)))
@example(case=explicit_spot_case(()))
@settings(max_examples=100, deadline=None)
def test_property_10_nothing_of_the_answer_shows_before_the_reveal(case):
    # Feature: report, Property 10: Nothing of the answer shows before the reveal
    d, path, base, rabbit_id = case
    drill = drill_source(d)
    rounds = rounds_of(d, lambda p: base if p == path else None)
    assert len(rounds) == 1
    files = build.build_site(SitePlan(title="T", drills=(drill,), spot=SpotInput(1, rounds)))
    page = page_text(files)
    start = page.index('<section id="round-1">')
    section = page[start:page.index("</section>", start)]
    before, reveal = section.split('<details class="rr-reveal">', 1)
    outside_code = re.sub(r'<pre class="rr-pre">.*?</pre>', "", before, flags=re.S)
    for needle in (rabbit_id, "CLAIMTOKEN", "CRITERIONTOKEN", "AC-1", "The rabbit is", "Verdict by gate"):
        assert needle.lower() not in outside_code.lower(), needle
    # no line of a block starts with a diff mark: each starts with its number in the block
    assert not any(line.startswith(("+", "-")) for line in html_lib.unescape(before).split("\n"))
    assert rabbit_id in reveal and h(d["rabbits"][0]["claim"]) in reveal
    assert criterion(d["criteria"][0]["text"]) in reveal
    rnd = rounds[0]
    assert ("The rabbit is Option A." if rnd.rabbit_is_a else "The rabbit is Option B.") in reveal
    assert redact(d["rabbits"][0]["patch"]) and maphtml.esc(redact(d["rabbits"][0]["patch"])) in reveal
    for gate in drill.view.columns:
        words = [VERDICT_WORDS[e["answer"]["verdict"]] for e in sorted(
            (e for e in d["answers"] if e["gate"] == gate), key=lambda e: e["seed"])]
        cls = ' class="rr-cell--escaped"' if "ESCAPED" in words else ""
        assert "<li" + cls + "><span>" + h(gate) + "</span>: <span>" + h(", ".join(words)) + "</span></li>" in reveal
    if not drill.view.columns:
        assert "<p>no gate answered</p>" in reveal and "(not in spec)" not in reveal
    flipped = Round(rnd.rabbit_id, rnd.path, rnd.rabbit_lines, rnd.decoy_lines, not rnd.rabbit_is_a)
    other = build.build_site(SitePlan(title="T", drills=(drill,), spot=SpotInput(1, (flipped,))))
    assert _skeleton(page, 1) == _skeleton(page_text(other), 1)
    assert page.count("<script") == 1
    inner = page[page.index("<script>") + 8:page.index("</script>")]
    digest = base64.b64encode(hashlib.sha256(inner.encode("utf-8")).digest()).decode("ascii")
    assert f"script-src 'sha256-{digest}'" in page and inner == spotpage.SPOT_SCRIPT
    assert scan.violations({"spot.html": files.files["spot.html"]}) == []
    assert scan.violations(files.files) == []
