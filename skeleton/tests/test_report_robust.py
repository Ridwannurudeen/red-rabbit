"""Malformed drill records must be refused before rendering."""

import json
from pathlib import Path

import pytest

from _report_site import StubProvider
from redrabbit.inputs import InputError
from redrabbit.report import build, cli
from redrabbit.report.plan import SitePlan


@pytest.fixture
def drill_data():
    path = Path(__file__).resolve().parents[2] / "apps/line/exhibit-self/results-before/drill-record.json"
    data = json.loads(path.read_bytes())
    entry = data["answers"][0]
    entry.pop("arm", None)
    entry["gate"] = "reviewer"
    entry["answer"].pop("arm", None)
    entry["answer"].update(gate="reviewer", durations=[], stdout_excerpt="",
                           stderr_excerpt="", reason="", detail={"reply_form": "marker"})
    return data


@pytest.mark.parametrize("field,value", [
    ("reply_form", {}), ("reply_line", {"bad": "text"}), ("agent_line", []),
])
@pytest.mark.parametrize("baseline", [False, True])
def test_reply_fields_are_checked_before_build(tmp_path, capsys, drill_data, field, value, baseline):
    answer = drill_data["answers"][0]["answer"]
    answer["detail"][field] = value
    if baseline:
        drill_data["baseline_answers"][0]["answer"] = answer
        drill_data["answers"] = []
    path = tmp_path / "drill.json"
    path.write_text(json.dumps(drill_data), encoding="utf-8")
    with pytest.raises(InputError, match=rf"--drill drill.json: .*{field}"):
        source, privacy = cli._load_drill(str(path), 1)
        build.build_site(SitePlan(title="Report", drills=(source,), privacy=privacy))
    assert cli.main(["--out", str(tmp_path / "site"), "--drill", str(path), "--check"]) == cli.EXIT_USAGE
    assert "error: --drill drill.json:" in capsys.readouterr().err
    assert not (tmp_path / "site").exists()


@pytest.mark.parametrize("field", ["duration_seconds", "durations", "timeout_seconds"])
@pytest.mark.parametrize("value", [10**400, -1, float("inf"), float("nan"), True, "1"])
def test_invalid_durations_are_clean_refusals(tmp_path, capsys, drill_data, field, value):
    if field == "timeout_seconds":
        drill_data["reviewer_settings"] = dict(agent_name="reviewer", agent_config={}, trust_tools=[],
                                               launch_args=[], model=None, timeout_seconds=value)
    else:
        drill_data["answers"][0]["answer"][field] = [value] if field == "durations" else value
    path = tmp_path / "drill.json"
    path.write_text(json.dumps(drill_data), encoding="utf-8")
    with pytest.raises(InputError, match=rf"--drill drill.json: .*{field}"):
        cli._load_drill(str(path), 1)
    assert cli.main(["--out", str(tmp_path / "site"), "--drill", str(path), "--check"]) == cli.EXIT_USAGE
    captured = capsys.readouterr()
    assert "Traceback" not in captured.err and captured.out == ""


@pytest.mark.parametrize("path", [
    (key,) for key in ("spec_file", "base_commit", "started_at", "python_version",
                       "pytest_version", "hypothesis_version", "git_version", "not_tested")
] + [
    ("criteria", 0, key) for key in ("id", "text")
] + [
    ("rabbits", 0, key) for key in ("rabbit_id", "promise_id", "claim", "patch", "situation")
] + [
    ("answers", 0, key) for key in ("rabbit_id", "gate", "seed")
] + [
    ("answers", 0, "answer", key) for key in ("verdict", "reason", "stdout_excerpt", "stderr_excerpt")
])
def test_renderer_fields_reject_wrong_types(tmp_path, drill_data, path):
    target = drill_data
    for part in path[:-1]:
        target = target[part]
    target[path[-1]] = []
    record = tmp_path / "drill.json"
    record.write_text(json.dumps(drill_data), encoding="utf-8")
    with pytest.raises(InputError, match="--drill drill.json:"):
        cli._load_drill(str(record), 1)


@pytest.mark.parametrize("value", [None, "recorded reply"])
def test_optional_reply_text_still_builds(tmp_path, drill_data, value):
    drill_data["answers"][0]["answer"]["detail"] = dict.fromkeys(
        ("reply_form", "reply_line", "agent_line"), value)
    path = tmp_path / "drill.json"
    path.write_text(json.dumps(drill_data), encoding="utf-8")
    source, privacy = cli._load_drill(str(path), 1)
    assert "map-1.html" in build.build_site(SitePlan(title="Report", drills=(source,), privacy=privacy)).files


@pytest.mark.parametrize("escape", [r"\ud800", r"\udfff"])
def test_build_refuses_lone_surrogate_in_rendered_text(escape):
    class RecordProvider(StubProvider):
        def pages(self, ctx):
            return {self.page_name: json.loads(f'"{escape}"')}

    with pytest.raises(ValueError, match="unpaired surrogate"):
        build.build_site(SitePlan(title="Report", providers=(RecordProvider(),)))


@pytest.mark.parametrize("value", [True, "1", {}, -1])
def test_modern_test_count_is_checked(tmp_path, drill_data, value):
    drill_data["answers"][0]["answer"]["detail"]["tests_executed"] = value
    path = tmp_path / "drill.json"
    path.write_text(json.dumps(drill_data), encoding="utf-8")
    with pytest.raises(InputError, match="tests_executed"):
        cli._load_drill(str(path), 1)


def test_legacy_baseline_test_count_is_nonnegative(tmp_path, drill_data):
    answer = drill_data["baseline_answers"][0]["answer"]
    answer["arm"] = answer.pop("gate")
    answer.update(answer.pop("detail"))
    answer["tests_executed"] = -1
    path = tmp_path / "drill.json"
    path.write_text(json.dumps(drill_data), encoding="utf-8")
    with pytest.raises(InputError, match="tests_executed"):
        cli._load_drill(str(path), 1)
