from guarddrill.passmark import evaluate_ide_trials, load_ide_trials


def _good():
    return [
        {"exit_code": c, "ide_result": "not blocked" if c == 0 else "blocked"}
        for c in (0, 1, 2, 3, 127)
    ]


def test_default_file_not_confirmed():
    trials = load_ide_trials()
    assert [t["exit_code"] for t in trials] == [0, 1, 2, 3, 127]
    assert all(t["ide_result"] == "not recorded" for t in trials)
    state = evaluate_ide_trials(trials)
    assert state.confirmed is False and state.findings == ()


def test_all_matching_confirms():
    assert evaluate_ide_trials(_good()).confirmed is True


def test_mismatch_names_exit_code_and_stays_unconfirmed():
    trials = _good()
    trials[3]["ide_result"] = "not blocked"
    state = evaluate_ide_trials(trials)
    assert state.confirmed is False
    assert len(state.findings) == 1 and "exit code 3" in state.findings[0]


def test_structure_rules():
    dup = _good()
    dup[4]["exit_code"] = 3
    assert evaluate_ide_trials(dup).confirmed is False
    missing = _good()
    missing[2]["exit_code"] = 4
    assert evaluate_ide_trials(missing).confirmed is False
    assert evaluate_ide_trials(_good()[:4]).confirmed is False
    assert evaluate_ide_trials(None).confirmed is False
