"""Module G disease_risk: maximum hold of readings (stale sensors) and the night filter."""

from datetime import UTC, datetime, timedelta

from custom_components.hydroponics_manager.core.disease_defaults import DEFAULTS
from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.night import night_hours_for
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result

NOW = datetime(2026, 6, 10, 12, 0, tzinfo=UTC)
START = NOW - timedelta(hours=24)


class FakeSource:
    def __init__(self, series):
        self.series = series

    def read(self, entity_id, start, end):
        if entity_id not in self.series:
            return Result.unknown(f"{entity_id} unavailable")
        return Result.valid(tuple(p for p in self.series[entity_id] if start <= p.time < end))


def const(value, from_h=24, to_h=0):
    return [SeriesPoint(NOW - timedelta(hours=h), value) for h in range(from_h, to_h, -1)]


def world(series, overrides=None):
    repo = Repository(ENTRY_KINDS)
    gh = repo.add(Greenhouse(name="gh", disease_thresholds=overrides or {}))
    for name, q, entity in (
        ("air", MeasuredQuantity.AIR_TEMPERATURE, "sensor.air"),
        ("rh", MeasuredQuantity.AIR_HUMIDITY, "sensor.rh"),
        ("sol", MeasuredQuantity.SOLUTION_TEMPERATURE, "sensor.sol"),
    ):
        repo.add(SensorAssignment(name=name, quantity=q, entity_id=entity))
    module = ALL_MODULES["G"](ModuleContext(repository=repo, interfaces=Interfaces(time_series_source=FakeSource(series))))
    return module, gh


def finding(result, rule):
    return next(f for f in result.value.findings if f.rule == rule)


def night_2000_to_0600(t):
    return t.hour >= 20 or t.hour < 6


# ---------------------------------------------------------------------------------------------------------------------
# Maximum hold (stale sensors)


def test_max_hold_default_is_labelled_developer_default():
    d = DEFAULTS["max_hold_minutes"]
    assert d.value == 90 and d.provenance_kind == "developer_default" and d.unit == "min"


def test_stuck_sensor_does_not_count_as_continuous():
    # one humidity reading 24 h ago and nothing since: the old behaviour held it for the whole day
    series = {"sensor.air": const(15), "sensor.rh": [SeriesPoint(START, 93)], "sensor.sol": const(18)}
    module, gh = world(series)
    result = module.disease_risk(gh.id, NOW)
    f = finding(result, "rh_high_watch")
    assert f.state == "unknown"
    assert f.hours_covered == 1.5
    assert "sensor.rh" in f.missing and "90 min" in f.missing
    assert any("sensor.rh" in s for s in result.value.stale)
    assert any("sensor.rh" in a and "counts as missing" in a for a in result.assumptions)
    assert not any("sensor.air" in s for s in result.value.stale)


def test_gap_in_the_middle_breaks_the_run():
    rh = [SeriesPoint(START, 93)] + [SeriesPoint(NOW - timedelta(hours=h), 93) for h in range(10, 0, -1)]
    module, gh = world({"sensor.air": const(15), "sensor.rh": rh, "sensor.sol": const(18)})
    result = module.disease_risk(gh.id, NOW)
    f = finding(result, "rh_high_watch")
    assert f.state == "fired"
    assert f.hours_longest == 10.0  # the first 1.5 h run is separate; the gap is not bridged
    assert f.hours_covered == 11.5
    assert len(result.value.stale) == 1 and "12.5 h" in result.value.stale[0]


def test_max_hold_override_restores_long_hold():
    series = {"sensor.air": const(15), "sensor.rh": [SeriesPoint(START, 93)], "sensor.sol": const(18)}
    module, gh = world(series, overrides={"max_hold_minutes": 1440.0})
    result = module.disease_risk(gh.id, NOW)
    assert finding(result, "rh_high_watch").state == "fired"
    assert result.value.stale == ()
    assert any("1440 min" in a and "user_override" in a for a in result.assumptions)


def test_bad_max_hold_override_is_ignored_and_named():
    module, gh = world(
        {"sensor.air": const(22), "sensor.rh": const(60), "sensor.sol": const(18)}, overrides={"max_hold_minutes": 0.0}
    )
    result = module.disease_risk(gh.id, NOW)
    assert any("max_hold_minutes" in a and "positive" in a for a in result.assumptions)
    assert any("90 min" in a for a in result.assumptions)


def test_stale_sensor_snapshot_has_no_old_values():
    series = {"sensor.air": const(15), "sensor.rh": const(93, 24, 6), "sensor.sol": const(18)}
    module, gh = world(series)
    result = module.disease_risk(gh.id, NOW)
    assert "air_humidity_percent" not in result.value.snapshot
    assert "solution_temperature_c" in result.value.snapshot


# ---------------------------------------------------------------------------------------------------------------------
# Night filter


def test_night_flags_have_defaults_and_provenance():
    for key in ("rh_high_watch", "rh_high_high", "dew_margin_watch", "dew_condensation_watch"):
        d = DEFAULTS[f"{key}.night_only"]
        assert d.value == 1.0 and d.provenance_kind == "developer_default"
    assert DEFAULTS["vpd_low_watch.night_only"].value == 0.0
    # Stage D3, developer decision 10 (deliberately changed): the long condensation rule counts every hour by default,
    # because a summer night can be shorter than its sourced 8 h hold; the hold itself stays sourced.
    dew = DEFAULTS["dew_condensation_high.night_only"]
    assert dew.value == 0.0 and dew.provenance_kind == "developer_default" and "8 h hold" in dew.note
    hold = DEFAULTS["dew_condensation_high.hours"]
    assert hold.value == 8.0 and hold.provenance_kind == "sourced_rule_of_thumb"


def test_without_night_definition_all_hours_count_and_it_is_stated():
    module, gh = world({"sensor.air": const(15), "sensor.rh": const(93), "sensor.sol": const(18)})
    result = module.disease_risk(gh.id, NOW)
    f = finding(result, "rh_high_watch")
    assert f.hours_longest == 24 and not f.night_only_applied
    assert any("no night definition" in a for a in result.assumptions)
    assert any("night only but no night definition" in a for a in result.assumptions)


def test_night_filter_counts_only_night_hours():
    module, gh = world({"sensor.air": const(15), "sensor.rh": const(93), "sensor.sol": const(18)})
    result = module.disease_risk(gh.id, NOW, night_2000_to_0600)
    f = finding(result, "rh_high_watch")
    assert f.state == "fired" and f.night_only_applied
    assert f.hours_longest == 10 and f.hours_covered == 10  # 20:00 .. 06:00 is one continuous night
    assert any(p[0] == "rh_high_watch.night_only" and p[1] == "developer_default" for p in f.provenance)
    assert any("night_only count only night hours" in a for a in result.assumptions)
    # solution temperature has no night flag and still sees the whole day
    assert finding(result, "solution_temp_high").hours_covered == 24


def test_daytime_humidity_is_ignored_when_night_only():
    # humid from 12:00 to 22:00 the day before (night starts at 20:00), dry otherwise
    rh = const(93, 24, 14) + const(50, 14, 0)
    series = {"sensor.air": const(15), "sensor.rh": rh, "sensor.sol": const(18)}
    module, gh = world(series)
    assert finding(module.disease_risk(gh.id, NOW), "rh_high_watch").state == "fired"
    f = finding(module.disease_risk(gh.id, NOW, night_2000_to_0600), "rh_high_watch")
    assert f.state == "not_fired"  # only 2 h of the humid spell fall into the night


def test_night_only_override_zero_counts_all_hours():
    module, gh = world(
        {"sensor.air": const(15), "sensor.rh": const(93), "sensor.sol": const(18)},
        overrides={"rh_high_watch.night_only": 0.0},
    )
    result = module.disease_risk(gh.id, NOW, night_2000_to_0600)
    f = finding(result, "rh_high_watch")
    assert f.hours_longest == 24 and not f.night_only_applied
    assert dict((p[0], p[1]) for p in f.provenance)["rh_high_watch.night_only"] == "user_override"
    assert finding(result, "rh_high_high").night_only_applied


def test_night_only_override_one_turns_a_day_rule_to_night():
    module, gh = world(
        {"sensor.air": const(32), "sensor.rh": const(30), "sensor.sol": const(18)},
        overrides={"vpd_high_watch.night_only": 1.0},
    )
    f = finding(module.disease_risk(gh.id, NOW, night_2000_to_0600), "vpd_high_watch")
    assert f.night_only_applied and f.hours_covered == 10


def test_bad_night_only_overrides_are_ignored_and_named():
    module, gh = world(
        {"sensor.air": const(22), "sensor.rh": const(60), "sensor.sol": const(18)},
        overrides={"rh_high_watch.night_only": 0.5, "solution_temp_high.night_only": 1.0},
    )
    result = module.disease_risk(gh.id, NOW, night_2000_to_0600)
    assert any("rh_high_watch.night_only" in a for a in result.assumptions)
    assert any("solution_temp_high.night_only" in a and "unknown" in a for a in result.assumptions)
    assert finding(result, "rh_high_watch").night_only_applied  # the default 1 stays


def test_too_little_night_data_is_unknown_not_clear():
    # humidity only known for the last 3 h of the day, all of it daytime
    series = {"sensor.air": const(15), "sensor.rh": const(50, 3), "sensor.sol": const(18)}
    module, gh = world(series)
    f = finding(module.disease_risk(gh.id, NOW, night_2000_to_0600), "rh_high_watch")
    assert f.state == "unknown" and "night" in f.missing


def test_failing_night_callback_gives_unknown_rule():
    def broken(_t):
        raise RuntimeError("no position")

    module, gh = world({"sensor.air": const(15), "sensor.rh": const(93), "sensor.sol": const(18)})
    f = finding(module.disease_risk(gh.id, NOW, broken), "rh_high_watch")
    assert f.state == "unknown" and "night definition failed" in f.missing


def test_real_sun_night_for_berlin_in_june():
    module, gh = world({"sensor.air": const(15), "sensor.rh": const(93), "sensor.sol": const(18)})
    f = finding(module.disease_risk(gh.id, NOW, night_hours_for(52.5, 13.4)), "rh_high_watch")
    assert f.state == "fired" and 6.5 < f.hours_longest < 9.0


# ---------------------------------------------------------------------------------------------------------------------
# A run hidden by gaps or cut by the window start is never "no risk"


def _every(value, minutes, now, hours=24):
    t, out = now - timedelta(hours=hours), []
    while t < now:
        out.append(SeriesPoint(t, value))
        t += timedelta(minutes=minutes)
    return out


def test_gaps_that_could_hide_a_run_give_unknown_not_clear():
    # 95 % all day, but one reading every 100 min (90 min hold): every reading is a hit, the gaps could be too
    series = {"sensor.air": _every(15.0, 10, NOW), "sensor.rh": _every(95.0, 100, NOW), "sensor.sol": _every(18.0, 10, NOW)}
    module, gh = world(series)
    result = module.disease_risk(gh.id, NOW)
    f = finding(result, "rh_high_high")
    assert f.state == "unknown" and "cannot be ruled out" in f.missing
    assert result.value.level != "none" or f"rh_high_high [greenhouse]: {f.missing}" in result.value.unknown


def test_a_run_that_began_before_the_window_counts_in_full():
    # saturated air for two days; called at midnight, the window start cuts the previous night, the readings do not.
    # Stage D3 (decision 10): the rule counts every hour by default now, so the night-only count is set explicitly to
    # keep testing the cut night run.
    night = night_hours_for(52.5, 13.4)
    when = datetime(2026, 4, 15, 0, 0, tzinfo=UTC)
    series = {k: _every(v, 10, when, hours=48) for k, v in (("sensor.air", 15.0), ("sensor.rh", 99.0), ("sensor.sol", 18.0))}
    module, gh = world(series, overrides={"dew_condensation_high.night_only": 1.0})
    f = finding(module.disease_risk(gh.id, when, night), "dew_condensation_high")
    assert f.state == "fired" and f.night_only_applied and f.hours_longest >= 8


def test_a_night_shorter_than_the_dwell_time_names_the_night_only_override():
    # Stage D3 (decision 10): only with the night-only count switched on again by the user.
    night = night_hours_for(52.5, 13.4)
    when = datetime(2026, 6, 21, 12, 0, tzinfo=UTC)  # about 7.4 h of night at 52.5 N
    series = {k: _every(v, 10, when, hours=48) for k, v in (("sensor.air", 15.0), ("sensor.rh", 99.0), ("sensor.sol", 18.0))}
    module, gh = world(series, overrides={"dew_condensation_high.night_only": 1.0})
    f = finding(module.disease_risk(gh.id, when, night), "dew_condensation_high")
    assert f.state == "unknown"
    assert "shorter than the 8 h" in f.missing and "dew_condensation_high.night_only" in f.missing


def test_the_condensation_rule_decides_at_midsummer_by_default():
    # Stage D3 (decision 10): with the default (all hours) the 8 h rule can decide around the summer solstice, where the
    # night is shorter than the hold; the provenance names the developer default.
    night = night_hours_for(52.5, 13.4)
    when = datetime(2026, 6, 21, 12, 0, tzinfo=UTC)
    series = {k: _every(v, 10, when, hours=48) for k, v in (("sensor.air", 15.0), ("sensor.rh", 99.0), ("sensor.sol", 18.0))}
    module, gh = world(series)
    f = finding(module.disease_risk(gh.id, when, night), "dew_condensation_high")
    assert f.state == "fired" and not f.night_only_applied and f.hours_longest >= 8
    assert dict((p[0], p[1]) for p in f.provenance)["dew_condensation_high.night_only"] == "developer_default"
    # a dry midsummer day is "not fired", not unknown
    dry = {k: _every(v, 10, when, hours=48) for k, v in (("sensor.air", 22.0), ("sensor.rh", 50.0), ("sensor.sol", 18.0))}
    module, gh = world(dry)
    assert finding(module.disease_risk(gh.id, when, night), "dew_condensation_high").state == "not_fired"
