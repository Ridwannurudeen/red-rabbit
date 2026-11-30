"""Well-formedness checks for the cachetools exhibit (apps/line/exhibit-cachetools).

No cachetools code or test is run. The git checks read blobs of a local clone with
``--git-dir`` and write only into a temporary folder. Set ``RR_CACHETOOLS_CLONE`` to
the clone folder. When it is unset, or the configured clone or its blobs are
missing, the checks that need them skip and the parse-only checks still run.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from redrabbit.manifest import parse_manifest
from redrabbit.parser import parse_requirements

ROOT = Path(__file__).resolve().parents[3]
EXHIBIT = ROOT / "apps" / "line" / "exhibit-cachetools"
SPEC = EXHIBIT / "spec" / "requirements.md"
MANIFEST = EXHIBIT / "rabbits.json"
README = EXHIBIT / "README.md"

PINNED = "eba200635273fe45b67e669b84cb45f995b27c24"
EXPECTED = {
    "1.1": ("ct-rabbit-1.diff", ("src/cachetools/__init__.py",), "v7.1.4"),
    "2.1": ("ct-rabbit-2.diff", ("src/cachetools/__init__.py",), "v7.1.6"),
    "3.1": ("ct-rabbit-3.diff", ("src/cachetools/__init__.py",), "v7.2.0"),
    "4.1": ("ct-rabbit-4.diff", ("src/cachetools/_cached.py",), "v7.2.2"),
}


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def _git(args, cwd=None, env_extra=None, stdout=None):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    env["GIT_CONFIG_PARAMETERS"] = "'safe.bareRepository=explicit' 'core.fsmonitor='"
    env["GIT_NO_LAZY_FETCH"] = "1"  # never fetch missing blobs: no network
    return subprocess.run(
        ["git", *args],
        cwd=None if cwd is None else str(cwd),
        shell=False,
        stdin=subprocess.DEVNULL,
        stdout=stdout if stdout is not None else subprocess.PIPE,
        stderr=subprocess.PIPE,
        encoding="utf-8",
        errors="replace",
        env=env,
    )


def _clone_git_dir() -> Path | None:
    given = os.environ.get("RR_CACHETOOLS_CLONE")
    return Path(given) / ".git" if given else None


def _blob_available(git_dir: Path, rev: str, path: str) -> bool:
    return _git(["--git-dir", str(git_dir), "cat-file", "-e", f"{rev}:{path}"]).returncode == 0


def _diff_files(diff_text: str) -> list[str]:
    return re.findall(r"^diff --git a/(\S+) b/\1$", diff_text, flags=re.MULTILINE)


def _check_shape(diff_text: str) -> list[str]:
    """Parse-only check: header lines present and every hunk's line counts add up."""
    problems: list[str] = []
    lines = diff_text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines or not lines[0].startswith("diff --git a/"):
        return ["does not start with a 'diff --git' header"]
    i = 0
    hunks = 0
    while i < len(lines):
        m = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[i])
        if not m:
            i += 1
            continue
        hunks += 1
        old_n = int(m.group(2) if m.group(2) is not None else 1)
        new_n = int(m.group(4) if m.group(4) is not None else 1)
        i += 1
        while (old_n > 0 or new_n > 0) and i < len(lines):
            tag = lines[i][:1]
            if tag == " " or lines[i] == "":
                old_n -= 1
                new_n -= 1
            elif tag == "-":
                old_n -= 1
            elif tag == "+":
                new_n -= 1
            elif tag == "\\":
                pass
            else:
                break
            i += 1
        if old_n != 0 or new_n != 0:
            problems.append(f"hunk {hunks} line counts do not match its header")
    if hunks == 0:
        problems.append("has no hunk")
    if not re.search(r"^--- a/\S+$", diff_text, flags=re.MULTILINE):
        problems.append("has no '--- a/' line")
    if not re.search(r"^\+\+\+ b/\S+$", diff_text, flags=re.MULTILINE):
        problems.append("has no '+++ b/' line")
    return problems


def _manifest_entries():
    text = _read(MANIFEST)
    spec = parse_requirements(_read(SPEC))
    diff_names = sorted(p.name for p in EXHIBIT.glob("*.diff"))
    return parse_manifest(text, diff_names, [p.id for p in spec.promises])


@pytest.mark.parametrize("given", [None, "", "provided-clone"])
def test_clone_lookup_uses_only_the_environment_without_filesystem_probes(given, monkeypatch):
    if given is None:
        monkeypatch.delenv("RR_CACHETOOLS_CLONE", raising=False)
    else:
        monkeypatch.setenv("RR_CACHETOOLS_CLONE", given)

    def reject_probe(_path):
        pytest.fail("clone lookup must leave filesystem reads to git")

    monkeypatch.setattr(Path, "is_dir", reject_probe)
    expected = Path(given) / ".git" if given else None
    assert _clone_git_dir() == expected


@pytest.mark.parametrize(
    "env_extra",
    [None, {"GIT_CONFIG_PARAMETERS": "'safe.bareRepository=all'", "GIT_NO_LAZY_FETCH": "0"}],
)
def test_git_calls_enforce_the_strict_profile_and_disable_lazy_fetch(env_extra, monkeypatch):
    monkeypatch.setattr(
        os,
        "environ",
        {**os.environ, "GIT_CONFIG_PARAMETERS": "'safe.bareRepository=all'", "GIT_NO_LAZY_FETCH": "0"},
    )

    def run(args, **kwargs):
        assert args == ["git", "--version"]
        assert kwargs["env"]["GIT_CONFIG_PARAMETERS"] == "'safe.bareRepository=explicit' 'core.fsmonitor='"
        assert kwargs["env"]["GIT_NO_LAZY_FETCH"] == "1"
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert _git(["--version"], env_extra=env_extra).returncode == 0


# --- the spec -----------------------------------------------------------------------


def test_spec_parses_with_the_drill_parser():
    result = parse_requirements(_read(SPEC))
    assert result.warnings == []
    assert [p.id for p in result.promises] == list(EXPECTED)


def test_every_criterion_is_ears_and_quotes_its_promise():
    result = parse_requirements(_read(SPEC))
    for promise in result.promises:
        first = promise.text.split("\n", 1)[0]
        assert re.search(r"\bWHEN\b.*\bTHE\b.*\bSHALL\b", first), promise.id
        assert "Documented promise (tag " + EXPECTED[promise.id][2] + ")" in promise.text, promise.id
        assert re.search(r"`docs/index\.rst:\d+-\d+`", promise.text), promise.id


def test_replacement_criterion_excludes_a_full_size_reserve():
    promises = {p.id: p.text for p in parse_requirements(_read(SPEC)).promises}
    first = promises["2.1"].split("\n", 1)[0]
    assert "currsize - old_value_size + new_value_size <= maxsize" in first
    assert "without calling `popitem()` or evicting any other entry" in first


# --- the manifest -------------------------------------------------------------------


def test_manifest_is_accepted_by_the_drill_and_maps_one_rabbit_per_criterion():
    entries = _manifest_entries()
    assert {e.criterion: e.diff for e in entries} == {k: v[0] for k, v in EXPECTED.items()}
    assert len(entries) == len({e.criterion for e in entries}) == len({e.diff for e in entries}) == 4


def test_manifest_has_only_the_known_keys():
    data = json.loads(_read(MANIFEST))
    assert set(data) == {"rabbits"}
    for entry in data["rabbits"]:
        assert set(entry) == {"criterion", "description", "diff"}


# --- the diffs ----------------------------------------------------------------------


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_diff_shape_and_target_files(criterion):
    name, files, _tag = EXPECTED[criterion]
    text = _read(EXHIBIT / name)
    assert "\r" not in text
    assert _check_shape(text) == []
    assert tuple(_diff_files(text)) == files


@pytest.mark.parametrize("criterion", sorted(EXPECTED))
def test_diff_applies_cleanly_to_the_pinned_commit(criterion, tmp_path):
    git_dir = _clone_git_dir()
    if git_dir is None:
        pytest.skip("no local cachetools clone")
    name, files, _tag = EXPECTED[criterion]
    if _git(["--git-dir", str(git_dir), "cat-file", "-e", f"{PINNED}^{{commit}}"]).returncode != 0:
        pytest.skip("pinned commit is not in the local clone")
    diff_path = EXHIBIT / name
    text = _read(diff_path)
    for rel in files:
        if not _blob_available(git_dir, PINNED, rel):
            pytest.skip(f"clone has no blob for {rel} at the pinned commit")
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as out:
            proc = _git(["--git-dir", str(git_dir), "cat-file", "blob", f"{PINNED}:{rel}"], stdout=out)
        assert proc.returncode == 0, proc.stderr
        blob = _git(["--git-dir", str(git_dir), "rev-parse", f"{PINNED}:{rel}"]).stdout.strip()
        index = re.search(r"^index ([0-9a-f]+)\.\.([0-9a-f]+)", text, flags=re.MULTILINE)
        assert index is not None and blob.startswith(index.group(1)), "diff base blob is not the pinned blob"
    check = _git(["apply", "--check", str(diff_path)], cwd=tmp_path)
    assert check.returncode == 0, check.stderr


def test_documented_quotes_appear_in_the_docs_at_the_tag_checked():
    git_dir = _clone_git_dir()
    if git_dir is None:
        pytest.skip("no local cachetools clone")
    text = _read(SPEC)
    blocks = re.split(r"^### Requirement ", text, flags=re.MULTILINE)[1:]
    assert len(blocks) == 4
    for block in blocks:
        tag = re.search(r"\(tag (v\d+\.\d+\.\d+)\)", block).group(1)
        if not _blob_available(git_dir, tag, "docs/index.rst"):
            pytest.skip(f"clone has no docs blob at {tag}")
        proc = _git(["--git-dir", str(git_dir), "show", f"{tag}:docs/index.rst"])
        assert proc.returncode == 0, proc.stderr
        doc_lines = proc.stdout.split("\n")
        quotes = re.findall(r'"([^"]+)" \(`docs/index\.rst:(\d+)-(\d+)`\)', block)
        assert quotes, block[:40]
        for quote, start, end in quotes:
            window = " ".join(doc_lines[int(start) - 1 : int(end)])
            assert " ".join(quote.split()) in " ".join(window.split()), (tag, quote)


def test_readme_names_the_pinned_commit_and_the_upstream():
    text = _read(README)
    assert PINNED in text
    assert "https://github.com/tkem/cachetools" in text
    assert "MIT" in text
    assert "python -m redrabbit drill" in text
    assert "<cachetools-checkout>" in text
    for name in ("ct-rabbit-%d.diff" % n for n in range(1, 5)):
        assert name in text


def test_readme_commits_the_src_path_config_and_checks_checkout_imports():
    text = _read(README)
    assert "[pytest]" in text
    assert "pythonpath = src" in text
    assert "add .kiro/specs/cachetools-docs/requirements.md pytest.ini" in text
    assert "no cachetools installed" in text
    assert "find_spec('cachetools') is None" in text
    assert "cachetools.__file__" in text
    assert "is_relative_to(root / 'src')" in text
    assert '$env:PYTHONPATH = "skeleton;apps/guarddrill"' in text
    assert 'export PYTHONPATH="skeleton:apps/guarddrill"' in text


def test_readme_predicts_catches_from_named_upstream_regressions():
    text = _read(README)
    assert "All four rabbits are expected **CAUGHT**" in text
    assert "no Hypothesis tests" in text
    assert "same test suite" in text
    for node_id in (
        "tests/test_tlru.py::TLRUCacheTest::test_overwrite_existing_with_expired",
        "tests/test_fifo.py::FIFOCacheTest::test_getsizeof_replace_grow",
        "tests/test_rr.py::RRCacheTest::test_rr_popitem_empty_custom_choice",
        "tests/test_cached.py::CacheWrapperTest::test_stacked_decorators",
    ):
        assert node_id in text


# --- no local paths -----------------------------------------------------------------

_FORBIDDEN = [
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"),
    re.compile(r"[\\/](?:Users|home|root)(?:[\\/]|$)", re.IGNORECASE),
    re.compile(r"~[\\/]"),
    re.compile("One" + "Drive", re.IGNORECASE),
]


@pytest.mark.parametrize(
    "parts, separator",
    [
        (("Q:", "project", "file.txt"), "/"),
        (("Q:", "project", "file.txt"), "\\"),
        (("", "Users", "example", "file.txt"), "/"),
        (("", "uSeRs", "example", "file.txt"), "\\"),
        (("", "home", "example", "file.txt"), "/"),
        (("", "root", "file.txt"), "/"),
        (("~", "file.txt"), "/"),
        (("~", "file.txt"), "\\"),
        (("One", "Drive"), ""),
    ],
)
def test_privacy_patterns_reject_absolute_drive_and_home_paths(parts, separator):
    text = separator.join(parts)
    assert any(pattern.search(text) for pattern in _FORBIDDEN)


@pytest.mark.parametrize(
    "text",
    [
        "src/cachetools/__init__.py",
        "https://github.com/tkem/cachetools",
        "<cachetools-checkout>",
    ],
)
def test_privacy_patterns_allow_relative_paths_and_upstream_links(text):
    assert all(pattern.search(text) is None for pattern in _FORBIDDEN)


def test_no_file_holds_an_absolute_drive_or_home_path():
    files = [p for p in EXHIBIT.rglob("*") if p.is_file()] + [Path(__file__)]
    assert len(files) >= 8
    for path in files:
        text = _read(path)
        for pattern in _FORBIDDEN:
            assert pattern.search(text) is None, f"{path.name}: {pattern.pattern}"
