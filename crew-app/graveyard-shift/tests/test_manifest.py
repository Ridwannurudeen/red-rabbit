"""R1, R2, R10: the manifest, cron, permissions and the package as a whole."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parent.parent

# Fields documented in the part of the manifest reference that was read (see REPORT.md).
DOCUMENTED = {
    "name", "version", "displayName", "description", "agents", "skills", "sops", "mcpServers",
    "crons", "ui", "contributes", "permissions", "backend", "minKiroCrewVersion", "tags",
    "highlights", "useCases", "iconPath", "screenshots",
}
USED = {"name", "version", "displayName", "description", "agents", "skills", "mcpServers", "crons", "ui", "permissions"}


@pytest.fixture(scope="module")
def manifest() -> dict:
    with open(APP / "app.json", encoding="utf-8") as fh:
        return json.load(fh)


def test_only_documented_fields(manifest):
    assert set(manifest) <= DOCUMENTED
    assert set(manifest) == USED


def test_required_fields(manifest):
    assert re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)*", manifest["name"])
    assert re.fullmatch(r"\d+\.\d+\.\d+", manifest["version"])
    assert manifest["displayName"].strip()
    assert manifest["description"].strip()


def test_listed_paths_exist(manifest):
    for agent in manifest["agents"]:
        assert (APP / agent).is_file()
    for skill in manifest["skills"]:
        assert (APP / skill / "SKILL.md").is_file()
    for srv in manifest["mcpServers"].values():
        assert (APP / srv["args"][0]).is_file()
    # ui/dist/index.mjs is built by the owner, so only its source folder must exist.
    assert (APP / "ui" / "src" / "index.tsx").is_file()
    assert manifest["ui"]["entry"] == "ui/dist/index.mjs"
    assert (APP / "ui" / "package.json").is_file()


def test_one_agent_one_skill_one_cron(manifest):
    assert len(manifest["agents"]) == 1
    assert len(manifest["skills"]) == 1
    assert len(manifest["crons"]) == 1


def test_cron_and_permissions(manifest):
    assert manifest["permissions"] == {"cron": True}
    cron = manifest["crons"][0]
    assert set(cron) <= {"name", "message", "every", "cron_expr"}
    assert cron["name"] and cron["message"]
    assert ("every" in cron) != ("cron_expr" in cron)
    fields = cron["cron_expr"].split()
    assert len(fields) == 5
    assert fields[2:] == ["*", "*", "*"], "nightly: fixed minute and hour, every day"
    assert "run_nightly" in cron["message"]


def test_agent_file(manifest):
    with open(APP / manifest["agents"][0], encoding="utf-8") as fh:
        agent = json.load(fh)
    assert agent["name"] and agent["description"] and agent["prompt"]
    allowed = set(agent["allowedTools"])
    assert allowed == {f"@graveyard-shift/{t}" for t in ("latest_report", "list_nights", "get_night", "check_config")}
    assert not any("run_nightly" in a for a in allowed)
    assert "*" not in "".join(allowed)


def test_skill_front_matter():
    text = (APP / "skills" / "read-the-report" / "SKILL.md").read_text(encoding="utf-8")
    m = re.match(r"---\nname: ([a-z0-9-]+)\ndescription: (.+)\n---\n", text)
    assert m and m.group(1) == "read-the-report"


PACKAGE_FILES = (
    [APP / "app.json", APP / "server.py"]
    + sorted((APP / "agents").glob("*.json"))
    + sorted((APP / "skills").rglob("*.md"))
    + sorted((APP / "graveyard_shift").glob("*.py"))
    + sorted((APP / "ui" / "src").glob("*"))
)


def test_no_approval_bypass_anywhere():
    banned = re.compile(
        r"approval_mode|approvalMode|auto[_-]?approve|trust[_-]?all|--yolo|dangerously|bypass", re.IGNORECASE
    )
    for path in PACKAGE_FILES:
        text = path.read_text(encoding="utf-8")
        hit = banned.search(text)
        assert hit is None, (path.name, hit and hit.group(0))


def test_no_local_path_or_user_name_in_any_file():
    pattern = re.compile("|".join(["gu" + "dma", "One" + "Drive", "red-rabbit-" + "driver", "GITHUB" + "-FILES"]), re.IGNORECASE)
    for path in APP.rglob("*"):
        if path.is_file() and ".git" not in path.parts and "__pycache__" not in path.parts and ".hypothesis" not in path.parts and path.suffix != ".pyc":
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            assert not pattern.search(text), path.name


def test_local_path_scan_ignores_hypothesis_storage(tmp_path, monkeypatch):
    import sys

    cache = tmp_path / ".hypothesis" / "constants" / "cache"
    cache.parent.mkdir(parents=True)
    cache.write_text(str(APP / ("One" + "Drive") / "test.py"), encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "APP", tmp_path)
    test_no_local_path_or_user_name_in_any_file()
    (tmp_path / "leak.txt").write_text(cache.read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(AssertionError):
        test_no_local_path_or_user_name_in_any_file()


def test_package_does_not_import_redrabbit_or_use_third_party():
    for path in sorted((APP / "graveyard_shift").glob("*.py")) + [APP / "server.py"]:
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(?:from|import)\s+redrabbit\b", text, re.MULTILINE), path.name
        assert "skeleton" not in text.lower()


def test_runtime_imports_are_standard_library_only():
    import ast
    import sys

    for path in sorted((APP / "graveyard_shift").glob("*.py")) + [APP / "server.py"]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name.split(".")[0] for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0:
                names = [(node.module or "").split(".")[0]]
            else:
                continue
            for n in names:
                assert n in sys.stdlib_module_names or n == "graveyard_shift", (path.name, n)


def test_tests_do_not_import_redrabbit_from_the_host_tree():
    for path in (APP / "tests").glob("*.py"):
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"^\s*(?:from|import)\s+redrabbit\b", text, re.MULTILINE), path.name
