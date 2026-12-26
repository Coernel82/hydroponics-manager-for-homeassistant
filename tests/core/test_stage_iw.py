"""Stage IW: InfluxDB writing of own calculated and forecast values (``core/influx_write.py``, ``ha/influx_write.py``).

Pure checks (they run with the core suite): the prefix rule, the line-protocol escaping, unknown values skipped, the hourly
gate and the no-retry backoff against a fake poster (a fake HTTP server in place of InfluxDB), the climate numbers from a
synthetic forecast, and static checks of the Home Assistant layer's source (the only path, write only, the demo guards).
The aiohttp part runs in ``tests/ha/test_stage_iw.py`` (Linux CI).
"""

from __future__ import annotations

import ast
import asyncio
import re
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import climate_check as cc
from custom_components.hydroponics_manager.core import influx_write as iw
from custom_components.hydroponics_manager.core.climate_model import HourlyDay, HourlyForecast
from custom_components.hydroponics_manager.core.errors import DomainError
from custom_components.hydroponics_manager.core.influx_write import InfluxWriteError, WritePoint, WriteStatus
from custom_components.hydroponics_manager.core.interfaces import DummyTimeSeriesSink
from custom_components.hydroponics_manager.core.model.system import TimeSeriesConnection

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
NOW = datetime(2026, 11, 4, 10, 30, tzinfo=UTC)


def _point(measurement: str = "hydroponics_climate_forecast", **fields: float | None) -> WritePoint:
    return WritePoint(measurement, {"entry_id": "abc", "source": iw.SOURCE_TAG}, fields or {"x": 1.5}, NOW)


# ---- prefix ----------------------------------------------------------------------------------------------------------------


def test_the_default_prefix_is_the_model_default():
    assert iw.DEFAULT_MEASUREMENT_PREFIX == TimeSeriesConnection().measurement_prefix == "hydroponics_"
    assert all(iw.DEFAULT_MEASUREMENT_PREFIX + s for s in iw.MEASUREMENT_SUFFIXES)


@pytest.mark.parametrize("name", ["temperature", "°C", "hydroponics", "hydroponic_x", "Hydroponics_x", "x_hydroponics_y", "hydroponics_", ""])
def test_a_measurement_outside_the_prefix_is_refused(name: str):
    with pytest.raises(DomainError) as error:
        iw.check_measurement(name)
    assert error.value.translation_key == "influx_measurement_prefix"
    with pytest.raises(DomainError):
        iw.line_of(_point(name))
    with pytest.raises(DomainError):
        iw.to_lines([_point(), _point(name)])  # one bad point refuses the whole body: nothing partial is sent


def test_an_empty_prefix_is_refused_and_a_custom_prefix_is_enforced():
    with pytest.raises(DomainError) as error:
        iw.check_measurement("anything", "")
    assert error.value.translation_key == "influx_prefix_empty"
    iw.check_measurement("mine_x", "mine_")
    with pytest.raises(DomainError):
        iw.check_measurement("hydroponics_x", "mine_")


# ---- escaping --------------------------------------------------------------------------------------------------------------


def test_line_protocol_escaping():
    point = WritePoint(
        "hydroponics_a b,c",
        {"k,1 =": "v a,b=c", "empty": "", "back": "x\\y", "tail": "z\\"},
        {"f k,=": 1.25, "text": 'say "hi" \\ there\nnext', "n": 3, "on": True, "off": False, "gone": None, "bad": float("nan"), "inf": float("inf")},
        datetime(2026, 11, 4, 12, 0, tzinfo=UTC),
    )
    line = iw.line_of(point)
    assert line == (
        'hydroponics_a\\ b\\,c,back=x\\y,k\\,1\\ \\==v\\ a\\,b\\=c,tail=z '
        'f\\ k\\,\\==1.25,n=3i,off=false,on=true,text="say \\"hi\\" \\\\ there next" 1793793600'
    )
    assert line.count("\n") == 0 and "None" not in line and "nan" not in line and "inf" not in line


def test_the_timestamp_is_explicit_utc_seconds_and_needs_a_zone():
    assert iw.line_of(_point(x=1.0)).endswith(f" {int(NOW.timestamp())}")
    naive = WritePoint("hydroponics_x", {}, {"x": 1.0}, datetime(2026, 11, 4, 10, 0))
    with pytest.raises(ValueError, match="time zone"):
        iw.line_of(naive)
    plus_two = datetime(2026, 11, 4, 12, 30, tzinfo=timezone_plus_two())
    assert iw.line_of(WritePoint("hydroponics_x", {}, {"x": 1.0}, plus_two)).endswith(f" {int(NOW.timestamp())}")


def timezone_plus_two():
    from datetime import timezone  # noqa: PLC0415

    return timezone(timedelta(hours=2))


def test_floats_keep_their_value_exactly():
    assert " x=0.1 " in iw.line_of(_point(x=0.1))
    assert " x=-3.5 " in iw.line_of(_point(x=-3.5))
    assert " x=0.0 " in iw.line_of(_point(x=0.0))  # a known zero is a value


# ---- unknown values are skipped --------------------------------------------------------------------------------------------


def test_unknown_values_are_skipped_never_written_as_zero():
    assert iw.line_of(_point(x=None)) is None
    assert iw.to_lines([_point(x=None), _point(x=float("nan"))]) == ""
    both = iw.line_of(_point(a=1.0, b=None))
    assert " a=1.0 " in both and "b=" not in both
    assert iw.yield_point("e", "h", NOW, None) is None
    assert iw.yield_point("e", "h", NOW, float("nan")) is None
    assert iw.sufficiency_point("e", 2026, None, None, NOW) is None
    only = iw.sufficiency_point("e", 2026, 40.0, None, NOW)
    assert only is not None and "surplus" not in iw.line_of(only)


def test_the_points_are_labelled_and_never_carry_the_entry_id_or_a_name():
    entry_id = "01HZSECRETENTRYID"
    forecast = iw.yield_point(entry_id, "heat-entry", NOW, 3.2)
    assert forecast is not None
    suff = iw.sufficiency_point(entry_id, 2026, 55.0, 4.0, NOW)
    assert suff is not None
    for point in (forecast, suff):
        assert point.tags["source"] == "hydroponics_manager" and point.tags["kind"] in ("forecast", "calculated")
        assert point.tags["entry_id"] == iw.entry_tag(entry_id) != entry_id
        text = iw.line_of(point)
        assert entry_id not in text and "heat-entry" not in text
    assert forecast.measurement == "hydroponics_collector_yield_forecast" and forecast.fields == {"energy_kwh": 3.2}
    assert suff.measurement == "hydroponics_self_sufficiency_forecast"
    assert suff.fields == {"covered_percent": 55.0, "surplus_percent": 4.0} and suff.time == NOW.replace(minute=0)


# ---- climate numbers -------------------------------------------------------------------------------------------------------


def _day(mean: float) -> HourlyDay:
    import math  # noqa: PLC0415

    dark = (0.0,) * 24
    return HourlyDay(tuple(round(mean - 4 * math.cos(2 * math.pi * (h - 4) / 24), 3) for h in range(24)), dark, dark, dark)


def _thermal(low: float | None = 20.0, high: float | None = 40.0) -> cc.GreenhouseThermal:
    return cc.GreenhouseThermal(low, high, "own", cc.Heating())


def test_climate_rows_from_the_forecast_days_with_both_ends_of_h():
    today = date(2026, 11, 4)
    context = cc.ClimateContext(cc.ClimateInputs(forecast=HourlyForecast(today, tuple(_day(2.0 + i) for i in range(5)))), {})
    rows = iw.climate_rows(context, _thermal(), today, 10.0)
    assert len(rows) == iw.CLIMATE_DAYS * 2
    assert {r.bound for r in rows} == {"pessimistic", "optimistic"}
    assert [r.day for r in rows][::2] == [today + timedelta(days=i) for i in range(iw.CLIMATE_DAYS)]
    for row in rows:
        assert row.inside.maximum is not None and row.inside.minimum <= row.inside.mean <= row.inside.maximum
    zone = UTC
    points = iw.climate_points("entry", rows, zone)
    assert {p.measurement for p in points} == {"hydroponics_climate_forecast"}
    assert all(p.tags["kind"] == "calculated" and set(p.fields) == {"inside_min_c", "inside_mean_c", "inside_max_c"} for p in points)
    assert points[0].time == datetime(2026, 11, 4, tzinfo=UTC)


def test_climate_rows_are_empty_without_a_forecast_or_with_unknown_h():
    today = date(2026, 11, 4)
    assert iw.climate_rows(cc.ClimateContext(cc.ClimateInputs(), {}), _thermal(), today, 10.0) == []
    context = cc.ClimateContext(cc.ClimateInputs(forecast=HourlyForecast(today, (_day(5.0),))), {})
    assert iw.climate_rows(context, _thermal(None, None), today, 10.0) == []
    only_low = iw.climate_rows(context, _thermal(20.0, None), today, 10.0)
    assert {r.bound for r in only_low} == {"optimistic"}
    assert iw.climate_rows(context, cc.GreenhouseThermal.field_conditions(), today, 10.0) == []


# ---- the gate, the backoff and the single request ---------------------------------------------------------------------------


class FakePoster:
    """Stands in for InfluxDB's ``/api/v2/write``: records every body; answers with the queued errors."""

    def __init__(self, *errors: str | None) -> None:
        self.bodies: list[str] = []
        self._errors = list(errors)

    async def __call__(self, body: str) -> None:
        self.bodies.append(body)
        error = self._errors.pop(0) if self._errors else None
        if error:
            raise InfluxWriteError(error, "HTTP 500")


def _run(poster: FakePoster, points: list[WritePoint], status: WriteStatus, when: datetime = NOW) -> str:
    return asyncio.run(iw.write_points(poster, points, status, when))


def test_a_good_write_is_one_request_with_all_lines():
    poster, status = FakePoster(), WriteStatus()
    assert _run(poster, [_point(x=1.0), _point("hydroponics_other", y=2.0)], status) == "written"
    assert len(poster.bodies) == 1 and poster.bodies[0].count("\n") == 1
    assert (status.writes, status.points, status.failures, status.last_error, status.last_write) == (1, 2, 0, None, NOW)
    assert status.measurements == {"hydroponics_climate_forecast", "hydroponics_other"}


def test_an_http_error_is_reported_and_not_retried_before_the_next_hour():
    poster, status = FakePoster("write_failed"), WriteStatus()
    assert _run(poster, [_point()], status) == "failed"
    assert len(poster.bodies) == 1 and status.last_error == "write_failed" and status.failures == 1 and status.writes == 0
    assert status.last_write is None and not status.refused
    for minutes in (1, 15, 29):  # the scheduler ticks every 15 minutes: still the same clock hour, no new attempt
        assert not status.due(NOW + timedelta(minutes=minutes))
    assert status.next_not_before() == datetime(2026, 11, 4, 11, 0, tzinfo=UTC)
    assert status.due(datetime(2026, 11, 4, 11, 0, tzinfo=UTC))
    assert _run(poster, [_point()], status, datetime(2026, 11, 4, 11, 0, 5, tzinfo=UTC)) == "written"  # the next hour tries again
    assert len(poster.bodies) == 2 and status.last_error is None and status.failures == 1 and status.writes == 1


def test_a_refused_token_latches_and_is_reported():
    poster, status = FakePoster("unauthorized"), WriteStatus()
    assert _run(poster, [_point()], status) == "refused"
    assert status.refused and status.last_error == "unauthorized"


def test_nothing_known_sends_nothing_but_uses_up_the_hour():
    poster, status = FakePoster(), WriteStatus()
    assert _run(poster, [_point(x=None)], status) == "nothing"
    assert poster.bodies == [] and status.last_skipped == "nothing_known" and status.writes == 0 and not status.due(NOW)


def test_a_point_against_the_prefix_rule_sends_nothing():
    poster, status = FakePoster(), WriteStatus()
    with pytest.raises(DomainError):
        _run(poster, [_point(), _point("cpu_load", x=1.0)], status)
    assert poster.bodies == []


def test_write_reasons_of_the_http_answers():
    assert iw.write_reason(401, "") == iw.write_reason(403, "") == "unauthorized"
    assert iw.write_reason(404, '{"message":"bucket not found"}') == "bucket_not_found"
    assert iw.write_reason(404, '{"message":"organization name not found"}') == "org_not_found"
    assert iw.write_reason(422, "unprocessable") == iw.write_reason(400, "") == "rejected"
    assert iw.write_reason(500, "") == iw.write_reason(503, "") == "write_failed"


def test_the_sink_interface_dummy_is_unchanged():
    result = DummyTimeSeriesSink().write("hydroponics_x", ())
    assert result.value is None and result.status.value == "not_implemented"


# ---- the Home Assistant layer, read as text -------------------------------------------------------------------------------


def _source(*parts: str) -> str:
    return PACKAGE.joinpath(*parts).read_text(encoding="utf-8")


def test_the_only_influxdb_path_the_writer_can_call_is_the_write_endpoint():
    source = _source("ha", "influx_write.py")
    assert set(re.findall(r"/api/v\d[\w/\-]*", source)) == {"/api/v2/write"}
    assert 'WRITE_PATH = "/api/v2/write"' in source
    assert source.count("session.post(") == 1
    for forbidden in ("session.get(", "session.delete(", "session.put(", "session.patch(", "session.request(", ".delete(", "/delete", "/query", "/buckets", "/orgs", "/authorizations"):
        assert forbidden not in source, forbidden
    # the writer never sends a Flux query or a delete predicate
    assert not re.search(r"\bflux\b", source.lower()) and "predicate" not in source.lower()
    # core: no network code at all
    tree = ast.parse(_source("core", "influx_write.py"))
    imported = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imported |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and not n.level}
    assert not imported & {"aiohttp", "homeassistant", "requests", "urllib", "http", "socket"}, imported


def test_the_demo_never_writes_guards():
    writer = _source("ha", "influx_write.py")
    assert "WORLD.get() is not None" in writer and "active_worlds(hass)" in writer and "data.demo is not None" in writer and "data.is_demo" in writer
    assert writer.index("demo_active(hass, entry)") < writer.index("async_collect(hass, entry, now, writer.prefix, unscoped)")
    # the demo world's own code knows nothing about writing
    for part in (("core", "demo.py"), ("ha", "world.py")):
        text = _source(*part)
        assert "influx_write" not in text and "api/v2/write" not in text and "InfluxWriter" not in text
    # the scheduler step is the only caller and sits in the scheduler tick, after the reminders
    automation = _source("ha", "automation.py")
    assert automation.count("async_write_influx(hass, entry)") == 1


def test_the_switch_is_off_by_default_and_nothing_is_collected_without_it():
    const = _source("const.py")
    assert 'CONF_INFLUXDB_WRITE: Final = "influxdb_write"' in const
    flow = _source("config_flow.py")
    assert "vol.Optional(CONF_INFLUXDB_WRITE, default=False)" in flow and "user_input.get(CONF_INFLUXDB_WRITE, False)" in flow
    setup = _source("__init__.py")
    assert "entry.options.get(CONF_INFLUXDB_WRITE, False)" in setup
    writer = _source("ha", "influx_write.py")
    # the disabled check comes before any collection or request
    step = writer[writer.index("async def async_write_influx"):]
    assert step.index("not writer.enabled") < step.index("async_collect(")
    assert "if not self.enabled:" in writer


def test_the_token_never_reaches_a_log_or_a_status():
    writer = _source("ha", "influx_write.py")
    for line in writer.splitlines():
        if "LOGGER" in line:
            assert "token" not in line.lower().replace("the token", "").replace("refused the token", ""), line
    status = _source("ha", "services", "sensors.py")
    func = next(n for n in ast.parse(status).body if isinstance(n, ast.AsyncFunctionDef) and n.name == "_async_influx_write_status")
    code = ast.unparse(func.body[1:])  # without the docstring
    assert "token" not in code.lower() and ".url" not in code
