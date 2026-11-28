from redrabbit.hardener.gateruns import GateRunRecord


def test_record_preserves_raw_selected_ids_and_old_positional_isolation():
    selected = ("tests/test_a.py::test_one[x::y]", "tests/test_a.py::test_one[x::y]")
    marker = object()
    old = GateRunRecord("full", 0, "r", "CAUGHT", 1, 1, ("failure",), "", ("ran",), marker)
    assert old.isolation is marker
    assert old.selected_test_ids == ()
    recorded = GateRunRecord("full", 0, "r", "CAUGHT", 1, 1, ("failure",), "", ("ran",),
                             marker, selected)
    assert recorded.selected_test_ids == selected


def test_record_holds_the_judge_records_after_the_selected_ids_and_defaults_to_none():
    from redrabbit.hardener.collection import JudgeRecord

    pair = (JudgeRecord(True), JudgeRecord(True))
    plain = GateRunRecord("full", 0, "r", "ESCAPED", 0, 1, (), "")
    assert plain.judge is None
    held = GateRunRecord("full", 0, "r", "ESCAPED", 0, 1, (), "", ("a",), None, ("a",), pair)
    assert held.judge == pair and held.selected_test_ids == ("a",)


def test_per_id_run_validates_its_answer_and_arm():
    import pytest

    from redrabbit.hardener.gateruns import PER_ID_ANSWERS, PerIdRun

    run = GateRunRecord("full", 0, "r", "ESCAPED", 0, 1, (), "")
    assert PER_ID_ANSWERS == ("executed", "not executed", "caught", "no evidence")
    for answer in PER_ID_ANSWERS:
        assert PerIdRun("tests/test_x.py::test_a", "full", 0, answer, "", run).answer == answer
    with pytest.raises(ValueError):
        PerIdRun("tests/test_x.py::test_a", "full", 0, "passed", "", run)
    with pytest.raises(ValueError):
        PerIdRun("tests/test_x.py::test_a", "other", 0, "executed", "", run)