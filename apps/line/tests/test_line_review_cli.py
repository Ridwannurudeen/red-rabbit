"""Regressions for CLI error output and exit status handling."""

import pytest

from line import cli


@pytest.mark.parametrize(
    ("argv", "usage_prefix"),
    [
        ([], "usage: line "),
        (["drill"], "usage: line drill "),
        (["acceptance"], "usage: line acceptance "),
        (["acceptance", "check", "--plant-exit", "bad"], "usage: line acceptance check "),
    ],
)
def test_refusal_has_failing_command_usage_and_one_error_line(argv, usage_prefix, capsys):
    assert cli.main(argv) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith(usage_prefix)
    assert sum(line.startswith("line: error: ") for line in captured.err.splitlines()) == 1
    assert "\nsubcommands:" not in captured.err


@pytest.mark.parametrize(
    ("code", "expected"),
    [(None, 0), (0, 0), (2, 2), (-1, -1), ("failure", 1), (object(), 1)],
)
def test_system_exit_status_matches_python(code, expected, monkeypatch):
    def exit_run(argv):
        raise SystemExit(code)

    monkeypatch.setattr(cli, "run", exit_run)
    assert cli.main([]) == expected


def test_keyboard_interrupt_propagates(monkeypatch):
    def interrupt_run(argv):
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "run", interrupt_run)
    with pytest.raises(KeyboardInterrupt):
        cli.main([])
