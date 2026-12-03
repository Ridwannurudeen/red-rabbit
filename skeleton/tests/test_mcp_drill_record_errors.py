"""The drill tool's record errors must not expose exception details to callers."""

import json

import pytest

from redrabbit.mcpserver.jobs import JobInfo
from redrabbit.mcpserver.linetools import _finish_drill


@pytest.mark.parametrize(("exit_code", "message"), [
    (3, "cannot read the red baseline notice from the drill record"),
    (0, "the drill ended with code 0 but its record is unusable"),
])
def test_record_error_only_reports_exception_class(tmp_path, exit_code, message):
    record_path = tmp_path / "missing-record.json"
    info = JobInfo("test", "drill", str(tmp_path), str(record_path))
    result = _finish_drill(info, exit_code, "")
    assert result.is_error
    assert json.loads(result.text)["error"] == f"{message}: InputError"
