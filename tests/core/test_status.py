from custom_components.hydroponics_manager.core.status import Result, ResultStatus, combine, combine_status


def test_worst_input_wins():
    r = combine(1, [Result.valid(1), Result.estimated(2, ["assumed x"]), Result.unknown("no sensor")])
    assert r.status is ResultStatus.UNKNOWN
    assert r.value is None


def test_not_implemented_becomes_unknown_with_origin():
    status, _, causes = combine_status([Result.valid(1), Result.not_implemented("K_shading")])
    assert status is ResultStatus.UNKNOWN
    assert "not_implemented:K_shading" in causes


def test_contradictory_beats_unknown():
    r = combine(1, [Result.unknown("a"), Result.contradictory("b")])
    assert r.status is ResultStatus.CONTRADICTORY


def test_estimated_keeps_value_and_assumptions():
    r = combine(5, [Result.estimated(1, ["preset transmission"])])
    assert r.status is ResultStatus.ESTIMATED
    assert r.value == 5
    assert r.assumptions == ("preset transmission",)


def test_only_valid_and_estimated_allow_control():
    assert Result.valid(1).allows_control
    assert Result.estimated(1, ["a"]).allows_control
    for r in (Result.unknown("x"), Result.not_implemented("x"), Result.contradictory("x")):
        assert not r.allows_control


def test_no_inputs_is_valid():
    assert combine_status([])[0] is ResultStatus.VALID
