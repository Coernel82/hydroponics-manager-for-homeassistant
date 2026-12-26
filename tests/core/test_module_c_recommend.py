"""Module C: season mode recommendation with synthetic forecast, DLI and sensor data (no network)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.crops import ClimateData, Crop
from custom_components.hydroponics_manager.core.model.greenhouse import (
    Greenhouse,
    SeasonCondition,
    SeasonMode,
    SeasonRules,
)
from custom_components.hydroponics_manager.core.model.planting import Planting, PlantingStatus
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.presets.loader import load_presets
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.season_defaults import DEVELOPER_DEFAULT, USER
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

MAIN, TRANSITION, OVERWINTERING, PAUSE = (
    "preset:season_main",
    "preset:season_transition",
    "preset:season_overwintering",
    "preset:season_pause",
)
NOW = datetime(2026, 11, 10, 12, 0, tzinfo=UTC)
TODAY = NOW.date()


def days(*values: float, start: date = TODAY) -> list[tuple[date, float]]:
    return [(start + timedelta(days=i), v) for i, v in enumerate(values)]


class FakeSource:
    def __init__(self, points=None, result=None):
        self.points, self.result = points or [], result

    def read(self, entity_id, start, end):
        if self.result is not None:
            return self.result
        return Result.valid(tuple(p for p in self.points if start <= p.time < end))


def make_world(current=MAIN, crop_min=5.0, planting=True, source=None, outdoor_sensor=False):
    repo, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    for mode in load_presets()["season_modes"]:
        glob.add(mode)
    greenhouse = repo.add(Greenhouse(name="GH", season_mode_id=current))
    if planting:
        crop = glob.add(Crop(scientific_name="Lactuca sativa", climate=ClimateData(air_temperature_min=crop_min)))
        repo.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE))
    if outdoor_sensor:
        repo.add(
            SensorAssignment(
                quantity=MeasuredQuantity.OUTDOOR_TEMPERATURE,
                entity_id="sensor.outdoor",
                scope_kind="greenhouse",
                scope_id=greenhouse.id,
            )
        )
    interfaces = Interfaces(time_series_source=source) if source is not None else Interfaces()
    module = ALL_MODULES["C"](ModuleContext(repository=repo, interfaces=interfaces, global_repository=glob))
    return module, repo, greenhouse


def recommend(module, greenhouse, **kwargs):
    return module.recommend_season_mode(greenhouse.id, NOW, **kwargs)


def test_mild_weather_keeps_the_main_season():
    module, _, gh = make_world(current=MAIN, crop_min=5.0)  # required = 5 + 2 K margin = 7 degC
    result = recommend(
        module, gh, forecast_min_temperature=days(*[8.0] * 7), daylight_dli=days(*[15.0] * 7), dli_target=10.0,
        lamp_dli_capacity=5.0,
    )  # fmt: skip
    assert result.status is ResultStatus.ESTIMATED and result.assumptions
    assert result.value.season_mode_id == MAIN and not result.value.changed
    assert result.value.margin_k == 2.0 and result.value.margin_provenance == DEVELOPER_DEFAULT
    assert all(e.passed is not None for e in result.value.evaluations)
    assert {e.provenance for e in result.value.evaluations} == {DEVELOPER_DEFAULT}


def test_frost_on_two_days_recommends_overwintering_and_lists_the_rule():
    module, _, gh = make_world(current=MAIN)
    result = recommend(
        module, gh, forecast_min_temperature=days(-3, -1, 2, 3, 4, 5, 6), daylight_dli=days(*[15.0] * 7),
        dli_target=10.0, lamp_dli_capacity=5.0,
    )  # fmt: skip
    assert result.value.season_mode_id == OVERWINTERING and result.value.changed
    frost = next(e for e in result.value.evaluations if e.mode_id == OVERWINTERING and e.signal == "forecast_min_temperature_c")
    assert (frost.value, frost.threshold, frost.min_days, frost.passed) == (2.0, 0.0, 2, True)
    assert any("minimum dwell not enforced" in a for a in result.assumptions)  # change time unknown


def test_one_frost_day_is_not_enough():
    module, _, gh = make_world(current=MAIN)
    result = recommend(
        module, gh, forecast_min_temperature=days(-3, 4, 4, 4, 4, 4, 4), daylight_dli=days(*[15.0] * 7), dli_target=10.0,
        lamp_dli_capacity=5.0,
    )  # fmt: skip
    assert result.value.season_mode_id != OVERWINTERING


def test_unfillable_light_gap_recommends_overwintering_even_without_frost():
    module, _, gh = make_world(current=MAIN)
    result = recommend(
        module, gh, forecast_min_temperature=days(*[6.0] * 7), daylight_dli=days(*[2.0] * 7), dli_target=10.0,
        lamp_dli_capacity=4.0,
    )  # fmt: skip
    assert result.value.season_mode_id == OVERWINTERING  # 10 - 2 - 4 = 4 mol/m2/d short


def test_light_gap_that_lamps_can_fill_is_only_a_transition():
    module, _, gh = make_world(current=MAIN)
    result = recommend(
        module, gh, forecast_min_temperature=days(*[12.0] * 7), daylight_dli=days(*[6.0] * 7), dli_target=10.0,
        lamp_dli_capacity=6.0,
    )  # fmt: skip
    assert result.value.season_mode_id == TRANSITION


def test_cold_but_frost_free_forecast_is_a_transition_by_required_minimum():
    module, _, gh = make_world(current=MAIN, crop_min=8.0)  # required 10 degC
    result = recommend(
        module, gh, forecast_min_temperature=days(*[6.0] * 7), daylight_dli=days(*[15.0] * 7), dli_target=10.0,
        lamp_dli_capacity=5.0,
    )  # fmt: skip
    assert result.value.season_mode_id == TRANSITION
    margin = next(e for e in result.value.evaluations if e.signal == "forecast_min_margin_k")
    assert margin.value == pytest.approx(-4.0) and margin.passed is True


def test_dwell_holds_the_change_back_and_expires():
    module, _, gh = make_world(current=MAIN)
    inputs = {
        "forecast_min_temperature": days(-3, -1, 2, 3, 4, 5, 6), "daylight_dli": days(*[15.0] * 7),
        "dli_target": 10.0, "lamp_dli_capacity": 5.0,
    }  # fmt: skip
    held = recommend(module, gh, mode_changed_at=NOW - timedelta(days=1), **inputs)
    assert held.value.season_mode_id == MAIN and held.value.pending_mode_id == OVERWINTERING and not held.value.changed
    assert any("dwell" in r for r in held.value.reasons)
    free = recommend(module, gh, mode_changed_at=NOW - timedelta(days=4), **inputs)
    assert free.value.season_mode_id == OVERWINTERING and free.value.pending_mode_id is None
    assert not any("dwell not enforced" in a for a in free.assumptions)


def test_hysteresis_overwintering_is_kept_until_the_exit_threshold_is_met():
    module, _, gh = make_world(current=OVERWINTERING)
    common = {"daylight_dli": days(*[15.0] * 7), "dli_target": 10.0, "lamp_dli_capacity": 5.0}
    # no frost any more (enter condition false) but the daily minimum is below the 1 degC exit threshold
    kept = recommend(module, gh, forecast_min_temperature=days(*[0.5] * 7), **common)
    assert kept.value.season_mode_id == OVERWINTERING and not kept.value.changed
    left = recommend(module, gh, forecast_min_temperature=days(*[9.0] * 7), **common)
    assert left.value.season_mode_id == MAIN and left.value.changed


def test_leaving_overwintering_lands_in_transition_when_heat_is_still_needed():
    module, _, gh = make_world(current=OVERWINTERING, crop_min=8.0)  # required 10 degC
    result = recommend(
        module, gh, forecast_min_temperature=days(*[3.0] * 7), daylight_dli=days(*[15.0] * 7), dli_target=10.0,
        lamp_dli_capacity=5.0,
    )  # fmt: skip
    assert result.value.season_mode_id == TRANSITION


def test_pause_only_without_planned_crops_and_from_overwintering():
    frost = days(-3, -2, -1, 0, -1, -2, -3)
    common = {"daylight_dli": days(*[15.0] * 7), "dli_target": 10.0, "lamp_dli_capacity": 5.0}
    module, _, gh = make_world(current=OVERWINTERING, planting=False)
    assert recommend(module, gh, forecast_min_temperature=frost, **common).value.season_mode_id == PAUSE
    module, _, gh = make_world(current=OVERWINTERING, planting=True)
    assert recommend(module, gh, forecast_min_temperature=frost, **common).value.season_mode_id == OVERWINTERING
    module, _, gh = make_world(current=MAIN, planting=False)  # not from overwintering: pause is not entered directly
    assert recommend(module, gh, forecast_min_temperature=frost, **common).value.season_mode_id == OVERWINTERING


def test_pause_is_left_when_crops_are_planned():
    module, repo, gh = make_world(current=PAUSE, planting=False)
    frost = days(-3, -2, -1, 0, -1, -2, -3)
    common = {"daylight_dli": days(*[15.0] * 7), "dli_target": 10.0, "lamp_dli_capacity": 5.0}
    assert recommend(module, gh, forecast_min_temperature=frost, **common).value.season_mode_id == PAUSE
    repo.add(Planting(crop_id="x", status=PlantingStatus.PLANNED))
    assert recommend(module, gh, forecast_min_temperature=frost, **common).value.season_mode_id == OVERWINTERING


def test_no_inputs_is_unknown_and_names_the_missing_input():
    module, _, gh = make_world(current=MAIN)
    result = recommend(module, gh)
    assert result.status is ResultStatus.UNKNOWN and result.value is None
    assert "forecast_min_temperature" in result.causes[0]


def test_incomplete_forecast_cannot_disprove_frost():
    module, _, gh = make_world(current=MAIN, planting=False)
    result = recommend(module, gh, forecast_min_temperature=days(4, 4, 4))  # 3 of 7 days, nothing else known
    assert result.status is ResultStatus.UNKNOWN


def test_undecided_conditions_are_named_in_an_estimate():
    module, _, gh = make_world(current=OVERWINTERING, planting=False)  # no crop: required minimum unknown
    result = recommend(
        module, gh, forecast_min_temperature=days(*[9.0] * 7), daylight_dli=days(*[15.0] * 7), dli_target=10.0,
        lamp_dli_capacity=5.0,
    )  # fmt: skip
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.season_mode_id == MAIN
    assert any("forecast_min_margin_k" in a and "air_temperature_min" in a for a in result.assumptions)


def test_user_rules_override_defaults_and_carry_user_provenance():
    module, repo, gh = make_world(current=MAIN)
    glob = module.context.global_repository
    mode = glob.get(SeasonMode, OVERWINTERING)
    mode.rules = SeasonRules(
        enter_conditions=(
            SeasonCondition(signal="forecast_min_temperature_c", aggregate="min", window_days=3, comparator="<", threshold=5.0),
        ),
        enter_combine="all",
    )
    glob.update(mode)
    result = recommend(module, gh, forecast_min_temperature=days(4.0, 9.0, 9.0, 9.0, 9.0, 9.0, 9.0))
    assert result.value.season_mode_id == OVERWINTERING
    fired = [e for e in result.value.evaluations if e.mode_id == OVERWINTERING]
    assert len(fired) == 1 and fired[0].provenance == USER and fired[0].threshold == 5.0


def test_user_margin_replaces_the_default_margin():
    module, repo, gh = make_world(current=MAIN, crop_min=5.0)
    glob = module.context.global_repository
    mode = glob.get(SeasonMode, MAIN)
    mode.rules = SeasonRules(required_margin_k=4.0)
    glob.update(mode)
    result = recommend(
        module, gh, forecast_min_temperature=days(*[8.0] * 7), daylight_dli=days(*[15.0] * 7), dli_target=10.0,
        lamp_dli_capacity=5.0,
    )  # fmt: skip
    assert result.value.margin_k == 4.0 and result.value.margin_provenance == USER
    assert result.value.season_mode_id == TRANSITION  # 8 - (5 + 4) = -1 K


def test_outdoor_sensor_signal_uses_the_assignment_and_reports_a_missing_one():
    points = [SeriesPoint(NOW.replace(hour=12) - timedelta(days=d), 2.0) for d in range(1, 4)]
    module, repo, gh = make_world(current=MAIN, source=FakeSource(points), outdoor_sensor=True)
    glob = module.context.global_repository
    mode = glob.get(SeasonMode, OVERWINTERING)
    mode.rules = SeasonRules(
        enter_conditions=(
            SeasonCondition(signal="outdoor_temperature_mean_c", aggregate="mean", window_days=3, comparator="<", threshold=5.0),
        ),
    )
    glob.update(mode)
    result = recommend(module, gh)
    assert result.value.season_mode_id == OVERWINTERING
    assert result.value.evaluations[0].value == pytest.approx(2.0)

    module, repo, gh = make_world(current=MAIN, source=FakeSource(points), outdoor_sensor=False)
    glob = module.context.global_repository
    mode = glob.get(SeasonMode, OVERWINTERING)
    mode.rules = SeasonRules(
        enter_conditions=(
            SeasonCondition(signal="outdoor_temperature_mean_c", aggregate="mean", window_days=3, comparator="<", threshold=5.0),
        ),
    )
    glob.update(mode)
    missing = recommend(module, gh)
    assert missing.status is ResultStatus.UNKNOWN and "outdoor_temperature" in missing.causes[0]


def test_bad_input_and_probe():
    module, _, gh = make_world()
    assert module.recommend_season_mode(gh.id, datetime(2026, 11, 10)).status is ResultStatus.UNKNOWN  # naive
    assert module.recommend_season_mode("nope", NOW).status is ResultStatus.UNKNOWN


def test_season_rules_survive_a_serde_round_trip():
    mode = SeasonMode(
        id="m1",
        name="custom",
        rules=SeasonRules(
            enter_conditions=(SeasonCondition(signal="forecast_min_temperature_c", threshold=1.5, comparator="<="),),
            min_dwell_days=5.0,
        ),
    )
    clone = from_dict(SeasonMode, to_dict(mode))
    assert clone == mode
    assert from_dict(SeasonMode, to_dict(SeasonMode(id="m2"))).rules is None
