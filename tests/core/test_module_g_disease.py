"""Module G disease_risk on a fake time series source."""

from datetime import UTC, datetime, timedelta

from custom_components.hydroponics_manager.core.disease_defaults import DEFAULTS, RULES
from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import Circuit, MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
START = NOW - timedelta(hours=24)


class FakeSource:
    """Returns the points of the entity inside the window plus the value in force at the start."""

    def __init__(self, series):
        self.series = series

    def read(self, entity_id, start, end):
        if entity_id not in self.series:
            return Result.unknown(f"{entity_id} unavailable")
        pts = self.series[entity_id]
        inside = [p for p in pts if start <= p.time < end]
        before = [p for p in pts if p.time < start]
        if before:
            inside.insert(0, SeriesPoint(start, max(before, key=lambda p: p.time).value))
        return Result.valid(tuple(inside))


def const(value, from_h=24, to_h=0):
    """Samples every hour from ``from_h`` to ``to_h`` hours before NOW."""
    return [SeriesPoint(NOW - timedelta(hours=h), value) for h in range(from_h, to_h, -1)]


def world(series, *, sensors=("air", "rh", "sol"), overrides=None, circuit=False):
    repo = Repository(ENTRY_KINDS)
    gh = repo.add(Greenhouse(name="gh", disease_thresholds=overrides or {}))
    quantities = {
        "air": (MeasuredQuantity.AIR_TEMPERATURE, "sensor.air"),
        "rh": (MeasuredQuantity.AIR_HUMIDITY, "sensor.rh"),
        "sol": (MeasuredQuantity.SOLUTION_TEMPERATURE, "sensor.sol"),
    }
    c = repo.add(Circuit(name="c", greenhouse_id=gh.id)) if circuit else None
    for key in sensors:
        q, entity = quantities[key]
        kwargs = {"scope_kind": "circuit", "scope_id": c.id} if (circuit and key == "sol") else {}
        repo.add(SensorAssignment(name=key, quantity=q, entity_id=entity, **kwargs))
    module = ALL_MODULES["G"](ModuleContext(repository=repo, interfaces=Interfaces(time_series_source=FakeSource(series))))
    return module, gh


def finding(result, rule):
    return next(f for f in result.value.findings if f.rule == rule)


def test_no_repository_is_unknown():
    module = ALL_MODULES["G"](ModuleContext(repository=None, interfaces=Interfaces()))
    assert module.disease_risk("x", NOW).status is ResultStatus.UNKNOWN


def test_no_sensors_is_unknown_and_names_quantities():
    module, gh = world({}, sensors=())
    result = module.disease_risk(gh.id, NOW)
    assert result.status is ResultStatus.UNKNOWN
    text = " ".join(result.causes)
    assert "air_humidity" in text and "solution_temperature" in text


def test_dry_air_and_cool_solution_give_level_none():
    module, gh = world({"sensor.air": const(22), "sensor.rh": const(60), "sensor.sol": const(18)})
    result = module.disease_risk(gh.id, NOW)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.level == "none"
    assert result.value.fired == ()
    assert result.value.basis == "rule of thumb"
    assert all(f.state == "not_fired" for f in result.value.findings)
    assert result.value.snapshot["air_vpd_kpa"] > result.value.snapshot["leaf_vpd_kpa"]


def test_long_high_humidity_fires_watch_and_high_with_provenance():
    module, gh = world({"sensor.air": const(15), "sensor.rh": const(93), "sensor.sol": const(18)})
    result = module.disease_risk(gh.id, NOW)
    assert result.value.level == "high"
    watch = finding(result, "rh_high_watch")
    assert watch.state == "fired"
    assert watch.value == 93 and watch.threshold == 85 and watch.hours_longest >= 4
    kinds = {p[0]: p for p in watch.provenance}
    assert kinds["rh_high_watch.threshold"][1] == "sourced_rule_of_thumb"
    assert kinds["rh_high_watch.threshold"][2] == "not_conclusively_checkable"
    assert kinds["rh_high_watch.hours"][1] == "developer_default"
    assert finding(result, "rh_high_high").state == "fired"


def test_short_spell_does_not_fire():
    # humid for 2 h only, dry otherwise
    rh = const(60, 24, 12) + const(95, 12, 10) + const(60, 10, 0)
    module, gh = world({"sensor.air": const(15), "sensor.rh": rh, "sensor.sol": const(18)})
    assert finding(module.disease_risk(gh.id, NOW), "rh_high_watch").state == "not_fired"


def test_override_threshold_and_severity():
    overrides = {"rh_high_watch.threshold": 97.0, "rh_high_high.threshold": 98.0, "vpd_low_watch.severity": 2.0}
    module, gh = world({"sensor.air": const(22), "sensor.rh": const(93), "sensor.sol": const(18)}, overrides=overrides)
    result = module.disease_risk(gh.id, NOW)
    f = finding(result, "rh_high_watch")
    assert f.state == "not_fired" and f.threshold == 97
    assert dict((p[0], p[1]) for p in f.provenance)["rh_high_watch.threshold"] == "user_override"
    assert finding(result, "vpd_low_watch").severity == "high"
    assert DEFAULTS["rh_high_watch.threshold"].value == 85  # defaults untouched


def test_bad_override_is_ignored_and_named():
    module, gh = world(
        {"sensor.air": const(22), "sensor.rh": const(60), "sensor.sol": const(18)},
        overrides={"rh_high_watch.severity": 7.0, "nonsense": 1.0},
    )
    result = module.disease_risk(gh.id, NOW)
    assert finding(result, "rh_high_watch").severity == "watch"
    assert any("nonsense" in a for a in result.assumptions)
    assert any("rh_high_watch.severity" in a for a in result.assumptions)


def test_dew_point_margin_condensation():
    # 15 degC at 100 % RH: dew point equals air temperature, the leaf is 2 K below it
    module, gh = world({"sensor.air": const(15), "sensor.rh": const(100), "sensor.sol": const(18)})
    result = module.disease_risk(gh.id, NOW)
    assert finding(result, "dew_condensation_high").state == "fired"
    assert finding(result, "vpd_low_high").state == "fired"


def test_zero_leaf_offset_override_changes_margin():
    series = {"sensor.air": const(20), "sensor.rh": const(95), "sensor.sol": const(18)}
    module0, gh0 = world(series)
    with_offset = finding(module0.disease_risk(gh0.id, NOW), "dew_condensation_watch")
    assert with_offset.state == "fired"  # 20 - 2 - 19.2 < 0
    module, gh = world(series, overrides={"leaf_air_offset_k": 0.0})
    assert finding(module.disease_risk(gh.id, NOW), "dew_condensation_watch").state == "not_fired"


def test_high_vpd_fires_stress():
    module, gh = world({"sensor.air": const(32), "sensor.rh": const(30), "sensor.sol": const(18)})
    f = finding(module.disease_risk(gh.id, NOW), "vpd_high_watch")
    assert f.state == "fired" and f.category == "stress"


def test_warm_solution_fires_and_circuit_scope():
    series = {"sensor.air": const(22), "sensor.rh": const(60), "sensor.sol": const(26)}
    module, gh = world(series, circuit=True)
    result = module.disease_risk(gh.id, NOW)
    f = finding(result, "solution_temp_high")
    assert f.state == "fired" and "sensor.sol" in f.scope
    assert result.value.level == "high"


def test_missing_solution_sensor_is_unknown_rule_not_no_risk():
    module, gh = world({"sensor.air": const(22), "sensor.rh": const(60)}, sensors=("air", "rh"))
    result = module.disease_risk(gh.id, NOW)
    f = finding(result, "solution_temp_high")
    assert f.state == "unknown" and "solution_temperature" in f.missing
    assert any("solution_temp_high" in u for u in result.value.unknown)
    assert result.status is ResultStatus.ESTIMATED


def test_missing_humidity_only_solution_rules_run():
    module, gh = world({"sensor.air": const(22), "sensor.sol": const(26)}, sensors=("air", "sol"))
    result = module.disease_risk(gh.id, NOW)
    assert finding(result, "rh_high_watch").state == "unknown"
    assert "air_humidity" in finding(result, "vpd_low_high").missing
    assert finding(result, "solution_temp_high").state == "fired"


def test_too_little_data_is_unknown_not_clear():
    # only 2 h of humidity data in the window
    series = {"sensor.air": const(15, 2), "sensor.rh": const(50, 2), "sensor.sol": const(18)}
    module, gh = world(series)
    f = finding(module.disease_risk(gh.id, NOW), "rh_high_watch")
    assert f.state == "unknown" and "2.0 h" in f.missing


def test_source_failure_is_unknown():
    module, gh = world({})
    result = module.disease_risk(gh.id, NOW)
    assert result.status is ResultStatus.UNKNOWN


def test_every_rule_has_complete_defaults():
    for spec in RULES:
        for field_name in ("threshold", "hours", "severity"):
            assert f"{spec.key}.{field_name}" in DEFAULTS
    assert all(
        d.provenance_kind in ("sourced_rule_of_thumb", "developer_default") for d in DEFAULTS.values()
    )


def test_a_circuit_whose_solution_sensor_fails_is_unknown_not_dropped():
    repo = Repository(ENTRY_KINDS)
    gh = repo.add(Greenhouse(name="gh"))
    c1 = repo.add(Circuit(name="c1", greenhouse_id=gh.id))
    c2 = repo.add(Circuit(name="c2", greenhouse_id=gh.id))
    c3 = repo.add(Circuit(name="c3", greenhouse_id=gh.id))  # no sensor at all, no greenhouse-wide one
    repo.add(SensorAssignment(name="air", quantity=MeasuredQuantity.AIR_TEMPERATURE, entity_id="sensor.air"))
    repo.add(SensorAssignment(name="rh", quantity=MeasuredQuantity.AIR_HUMIDITY, entity_id="sensor.rh"))
    for circuit, entity in ((c1, "sensor.sol1"), (c2, "sensor.sol2")):
        repo.add(SensorAssignment(name=entity, quantity=MeasuredQuantity.SOLUTION_TEMPERATURE, entity_id=entity,
                                  scope_kind="circuit", scope_id=circuit.id))
    series = {"sensor.air": const(22), "sensor.rh": const(60), "sensor.sol1": const(18)}  # sensor.sol2 unavailable
    module = ALL_MODULES["G"](ModuleContext(repository=repo, interfaces=Interfaces(time_series_source=FakeSource(series))))
    result = module.disease_risk(gh.id, NOW)
    states = {f.scope: f.state for f in result.value.findings if f.rule == "solution_temp_high"}
    assert states[f"{c1.id} (sensor.sol1)"] == "not_fired"
    assert states[f"{c2.id} (sensor.sol2)"] == "unknown" and states[c3.id] == "unknown"
    assert any(c2.id in u and "sensor.sol2" in u for u in result.value.unknown)
    assert any(c3.id in u for u in result.value.unknown)
