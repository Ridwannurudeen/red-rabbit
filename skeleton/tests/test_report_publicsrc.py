"""Public_Source_Atoms (Requirement 15.11): words of text that the repository already publishes.

The first group reads the committed ``docs/``, which CI keeps byte-equal to the builder output, and fails
on a site that still prints ``<redacted>`` for ordinary words of the specs, the exhibit diffs and the pinned
cachetools source. The second group is the privacy fixture: a fixture spec in a throwaway repository
(under the system temp folder) holds a fake login name, a home path and an email, and none of them may
pass. No test starts kiro-cli or contacts a network host.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from redrabbit.report import allow, publicsrc
from redrabbit.report.redact import redact

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs"
TOKEN = "&lt;redacted&gt;"
# The only places where a page names the token on purpose: the note of the cachetools page and the
# two sentences of the privacy note of the how page.
EXPLAINING = {"cachetools.html": 1, "how.html": 2, "index.html": 0, "line.html": 0}
GIT = ["git", "-c", "core.autocrlf=false", "-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
       "-c", "commit.gpgsign=false"]


def _page(name: str) -> str:
    return (DOCS / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("name", sorted(EXPLAINING))
def test_a_page_holds_no_placeholder_but_the_ones_that_explain_the_rule(name):
    assert _page(name).count(TOKEN) == EXPLAINING[name]


@pytest.mark.parametrize("name,text", [
    ("how.html", "Graveyard Shift has one recorded night"),
    ("how.html", "Kiro Crew"),
    ("index.html", "`_legacy_id` now uppercases bracket labels"),
    ("index.html", "after an unparseable line"),
    ("cachetools.html", "TLRUCache.__setitem__"),
    ("cachetools.html", "index e82200a..5e6f6a1 100644"),
    ("line.html", "(number to line_number)"),
])
def test_the_examples_of_the_site_test_show_their_words(name, text):
    assert text in _page(name)
    assert f"{TOKEN} specs" not in _page(name)


def test_the_example_words_do_not_come_from_the_generator_strings():
    for word in ("graveyard", "unparseable", "uppercases", "tlrucache", "line_number"):
        assert word not in allow.generator.atoms(), word


# -- the privacy fixture ---------------------------------------------------------------------------

LOGIN = "zorbaxlogin"
SPEC = f"""# Requirements of the fixture

The quokka eats marmalade sandwiches. Reviewer {LOGIN} wrote this.
See C:/Users/homefolderperson/Documents/notes.txt and /home/homefolderperson/keys.
Owner homefolderperson approved. Write to mailboxperson@example.com or "mailboxperson"@example.com.
Key ghp_Abcdefghijklmnopqrstuvwxyz0123456789 and abcdef0123456789abcdef0123456789abcdef01 stay out.
The plan costs credits 7301 of 9000.

```diff
diff --git a/a.py b/a.py
index 1a2b3c4..5d6e7f8 100644
--- a/a.py
+++ b/a.py
```
"""


@pytest.fixture(scope="module")
def fixture_repo():
    with tempfile.TemporaryDirectory(prefix="rr-pubsrc-") as folder:
        repo = Path(folder)
        spec = repo / ".kiro" / "specs" / "fixture"
        spec.mkdir(parents=True)
        (spec / "requirements.md").write_text(SPEC, encoding="utf-8", newline="\n")
        (repo / "private.md").write_text("zebrafishsecret is outside the public folders\n", encoding="utf-8", newline="\n")

        def git(*args):
            done = subprocess.run([*GIT, *args], cwd=folder, capture_output=True, encoding="utf-8", errors="replace",
                                  timeout=60, shell=False)
            assert done.returncode == 0, done.stderr
            return done.stdout.strip()

        git("init", "-q")
        git("add", ".")
        git("commit", "-q", "-m", "fixture")
        yield repo, git("rev-parse", "HEAD")


def _privacy(fixture_repo, **extra):
    repo, commit = fixture_repo
    public = publicsrc.privacy_of(repo, commit, (".kiro/specs",))
    return public.merged(allow.Privacy(logins=frozenset({LOGIN}), **extra))


def test_a_word_of_a_public_spec_passes(fixture_repo):
    privacy = _privacy(fixture_repo)
    assert redact("quokka eats marmalade sandwiches", privacy) == "quokka eats marmalade sandwiches"
    assert redact("quokka", allow.Privacy()) == "<redacted>"


def test_a_file_outside_the_public_paths_adds_no_word(fixture_repo):
    assert redact("zebrafishsecret", _privacy(fixture_repo)) == "<redacted>"


def test_the_index_ids_of_a_public_diff_pass(fixture_repo):
    privacy = _privacy(fixture_repo)
    assert redact("index 1a2b3c4..5d6e7f8 100644", privacy) == "index 1a2b3c4..5d6e7f8 100644"
    assert redact("index 1a2b3c5..5d6e7f8 100644", privacy) == "index <redacted>..5d6e7f8 100644"


def test_a_login_name_stays_refused_even_in_a_public_source(fixture_repo):
    privacy = _privacy(fixture_repo)
    assert LOGIN in publicsrc.public_texts(*fixture_repo, (".kiro/specs",))[0]  # the source does hold it
    assert redact(f"Reviewer {LOGIN} wrote this.", privacy) == "Reviewer <redacted> wrote this."
    assert privacy.allowed("wrote") and not privacy.allowed(LOGIN)


def test_a_home_path_stays_a_path_token_and_its_names_are_not_admitted(fixture_repo):
    privacy = _privacy(fixture_repo)
    assert redact("C:/Users/homefolderperson/Documents/notes.txt", privacy) == "<path>"
    assert redact("/home/homefolderperson/keys", privacy) == "<path>"
    assert redact("homefolderperson", privacy) == "<redacted>"
    assert redact("Owner homefolderperson approved.", privacy) == "Owner <redacted> approved."


def test_an_email_stays_an_email_token_and_its_name_is_not_admitted(fixture_repo):
    privacy = _privacy(fixture_repo)
    assert redact("mailboxperson@example.com", privacy) == "<email>"
    assert redact('"mailboxperson"@example.com', privacy) == "<email>"
    assert redact("mailboxperson", privacy) == "<redacted>"


def test_a_token_and_a_long_hexadecimal_id_stay_refused(fixture_repo):
    privacy = _privacy(fixture_repo)
    assert redact("ghp_Abcdefghijklmnopqrstuvwxyz0123456789", privacy) == "<redacted>"
    assert redact("abcdef0123456789abcdef0123456789abcdef01", privacy) == "<redacted>"


def test_a_credit_figure_stays_a_credit_token(fixture_repo):
    privacy = _privacy(fixture_repo)
    assert redact("The plan costs credits 7301 of 9000.", privacy) == "The plan costs credits <credits> of <credits>."


def test_the_scan_still_refuses_a_known_private_value_that_a_public_source_holds(fixture_repo):
    privacy = _privacy(fixture_repo, private_values=("marmalade sandwiches",))
    assert privacy.private_matcher.any_in(allow.fold("the quokka eats marmalade sandwiches"))


def test_a_missing_pin_adds_nothing(fixture_repo):
    repo, _ = fixture_repo
    assert publicsrc.privacy_of(repo, "1" * 40, (".kiro/specs",)).public_atoms == frozenset()
    assert publicsrc.privacy_of(repo / "absent", publicsrc.PUBLIC_COMMIT).public_atoms == frozenset()
    assert publicsrc.privacy_of(repo, "not a commit").public_atoms == frozenset()


def test_atoms_of_skips_secret_shaped_and_private_chunks():
    atoms, ids = publicsrc.atoms_of("plain word C:/Users/xyzzy/a me@host.test ghp_Abcdefghijklmnopqrstuvwxyz0123 abcdef012345\n")
    assert {"plain", "word"} <= atoms
    assert not atoms & {"xyzzy", "me", "host", "test", "abcdef012345"}
    assert not any(a.startswith("ghp") for a in atoms)
    assert ids == frozenset()
    atoms, _ = publicsrc.atoms_of("Owner xyzzy approved\nsee /home/xyzzy/notes\n")
    assert "approved" in atoms and "xyzzy" not in atoms


def test_the_ci_check_script_stages_the_pinned_commit():
    script = (ROOT / ".devcontainer" / "public-report-check.sh").read_text(encoding="utf-8")
    assert publicsrc.PUBLIC_COMMIT in script
