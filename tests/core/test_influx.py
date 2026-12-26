"""Stage W3-E: InfluxDB 2 as history source, the pure part (Flux building, CSV parsing, units, rate limit, cache)."""

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.influx import (
    CARRY_IN_LOOKBACK,
    InfluxQueryError,
    RateLimiter,
    TtlCache,
    cache_key,
    coverage_from_rows,
    flux_coverage,
    flux_probe,
    flux_series,
    flux_string,
    flux_time,
    parse_csv,
    parse_time,
    points_from_rows,
    split_entity_id,
)
from custom_components.hydroponics_manager.core.status import ResultStatus

T0 = datetime(2026, 11, 1, 0, 0, tzinfo=UTC)
T1 = datetime(2026, 11, 2, 0, 0, tzinfo=UTC)

# Annotated CSV as InfluxDB 2 answers with all annotations: two tables of the series result, one carry table.
ANNOTATED = (
    "#datatype,string,long,dateTime:RFC3339,double,string\r\n"
    "#group,false,false,false,false,true\r\n"
    "#default,series,,,,\r\n"
    ",result,table,_time,_value,_measurement\r\n"
    ",,0,2026-11-01T06:00:00.123456789Z,12.5,°C\r\n"
    ",,0,2026-11-01T07:00:00Z,13,°C\r\n"
    ",,1,2026-11-01T08:00:00Z,59,°F\r\n"
    "\r\n"
    "#datatype,string,long,dateTime:RFC3339,double,string\r\n"
    "#group,false,false,false,false,true\r\n"
    "#default,carry,,,,\r\n"
    ",result,table,_time,_value,_measurement\r\n"
    ",,2,2026-10-31T22:00:00Z,10,°C\r\n"
    "\r\n"
)

# Plain CSV (no annotations), as with the default dialect of an application/vnd.flux body.
PLAIN = (
    ",result,table,_time,_value,_measurement\r\n"
    ",series,0,2026-11-01T06:00:00Z,40.5,%\r\n"
    ",series,0,2026-11-01T06:30:00Z,41,%\r\n"
    "\r\n"
    ",result,table,_time,_value,_measurement\r\n"
    ",carry,1,2026-10-30T12:00:00Z,39,%\r\n"
)


def test_flux_string_escapes_quote_backslash_and_interpolation() -> None:
    assert flux_string('a"b\\c${d}') == '"a\\"b\\\\c\\${d}"'


def test_flux_time_is_utc_and_needs_a_zone() -> None:
    assert flux_time(datetime(2026, 11, 1, 1, 0, tzinfo=UTC)) == "2026-11-01T01:00:00.000000Z"
    with pytest.raises(ValueError):
        flux_time(datetime(2026, 11, 1))  # noqa: DTZ001


def test_split_entity_id() -> None:
    assert split_entity_id("sensor.gh_temp") == ("sensor", "gh_temp")
    assert split_entity_id("gh_temp") == ("", "gh_temp")


def test_flux_series_raw_has_the_window_and_the_carry_in() -> None:
    flux = flux_series("ha", "sensor.gh_temp", T0, T1)
    assert 'from(bucket: "ha")' in flux
    assert "range(start: 2026-11-01T00:00:00.000000Z, stop: 2026-11-02T00:00:00.000000Z)" in flux
    assert f"range(start: {flux_time(T0 - CARRY_IN_LOOKBACK)}, stop: 2026-11-01T00:00:00.000000Z)" in flux
    assert 'r.entity_id == "gh_temp"' in flux and '(not exists r.domain or r.domain == "sensor")' in flux
    assert 'r._field == "value"' in flux
    assert flux.count("yield(") == 2 and 'yield(name: "carry")' in flux and "|> last()" in flux
    assert "aggregateWindow" not in flux


def test_flux_series_aggregated_is_server_side() -> None:
    flux = flux_series("ha", "sensor.out", T0, T1, every=timedelta(hours=1))
    assert 'aggregateWindow(every: 3600s, fn: mean, createEmpty: false, timeSrc: "_start")' in flux
    assert "carry" not in flux and flux.count("yield(") == 1


def test_flux_coverage_and_probe() -> None:
    flux = flux_coverage("ha", ["sensor.b", "sensor.a", "sensor.a"])
    assert flux.index('"a"') < flux.index('"b"') and flux.count('r.entity_id == "a"') == 2
    assert "|> first()" in flux and "|> last()" in flux and "1970-01-01T00:00:00.000000Z" in flux
    with pytest.raises(ValueError):
        flux_coverage("ha", [])
    assert "limit(n: 1)" in flux_probe("ha") and "range(start: -1m)" in flux_probe("ha")


def test_parse_annotated_csv_with_several_tables_and_defaults() -> None:
    rows = parse_csv(ANNOTATED)
    assert [r["result"] for r in rows] == ["series", "series", "series", "carry"]  # filled from #default
    assert [r["table"] for r in rows] == ["0", "0", "1", "2"]
    assert rows[2]["_measurement"] == "°F" and "" not in rows[0]


def test_parse_plain_csv_and_empty_answers() -> None:
    rows = parse_csv(PLAIN)
    assert len(rows) == 3 and rows[2]["result"] == "carry"
    assert parse_csv("") == []
    assert parse_csv("\r\n") == []
    assert parse_csv(",result,table,_time,_value\r\n") == []  # header only


def test_parse_csv_error_table_raises() -> None:
    with pytest.raises(InfluxQueryError) as error:
        parse_csv("error,reference\r\nfailed to execute query,897\r\n")
    assert error.value.reason == "query_failed"


def test_parse_time_nanoseconds_and_zone() -> None:
    assert parse_time("2026-11-01T06:00:00.123456789Z") == datetime(2026, 11, 1, 6, 0, 0, 123456, tzinfo=UTC)
    assert parse_time("2026-11-01T06:00:00Z") == datetime(2026, 11, 1, 6, tzinfo=UTC)
    assert parse_time("2026-11-01T06:00:00.5+01:00") == datetime(2026, 11, 1, 5, 0, 0, 500000, tzinfo=UTC)


def test_points_convert_each_measurement_and_carry_in_at_start() -> None:
    result = points_from_rows(parse_csv(ANNOTATED), T0, T1, "°C", "temperature")
    assert result.status is ResultStatus.VALID
    values = [(p.time, round(p.value, 6)) for p in result.value]
    assert values[0] == (T0, 10.0)  # the carry-in value, stamped at the start like the recorder source
    assert values[1][1] == 12.5 and values[2][1] == 13.0
    assert values[3][1] == 15.0  # 59 °F in its own measurement is converted with that unit


def test_points_humidity_plain_csv() -> None:
    result = points_from_rows(parse_csv(PLAIN), T0, T1, "%", "humidity")
    assert [p.value for p in result.value] == [39.0, 40.5, 41.0]


def test_points_unknown_measurement_is_unknown() -> None:
    rows = [{"result": "series", "_time": "2026-11-01T06:00:00Z", "_value": "1", "_measurement": "sensor.no_unit"}]
    result = points_from_rows(rows, T0, T1, "°C", "temperature")
    assert result.status is ResultStatus.UNKNOWN and "no unit of temperature" in result.causes[0]


def test_points_ec_ppm_uses_the_assignment_scale() -> None:
    rows = [{"result": "series", "_time": "2026-11-01T06:00:00Z", "_value": "700", "_measurement": "ppm"}]
    assert points_from_rows(rows, T0, T1, "ppm500", "ec").value[0].value == pytest.approx(1.4)


def test_points_skip_non_numeric_as_estimated_and_empty_is_valid() -> None:
    rows = [
        {"result": "series", "_time": "2026-11-01T06:00:00Z", "_value": "x", "_measurement": "%"},
        {"result": "series", "_time": "2026-11-01T07:00:00Z", "_value": "50", "_measurement": "%"},
        {"result": "series", "_time": "2026-11-02T07:00:00Z", "_value": "51", "_measurement": "%"},  # after the end
    ]
    result = points_from_rows(rows, T0, T1, "%", "humidity")
    assert result.status is ResultStatus.ESTIMATED and [p.value for p in result.value] == [50.0]
    assert points_from_rows([], T0, T1, "%", "humidity").value == ()


def test_points_carry_is_not_doubled_when_a_value_lies_at_the_start() -> None:
    rows = [
        {"result": "carry", "_time": "2026-10-31T12:00:00Z", "_value": "1", "_measurement": "L"},
        {"result": "series", "_time": "2026-11-01T00:00:00Z", "_value": "2", "_measurement": "L"},
    ]
    assert [p.value for p in points_from_rows(rows, T0, T1, "L", "volume").value] == [2.0]


def test_coverage_rows_with_and_without_domain_tag() -> None:
    rows = [
        {"result": "first", "_time": "2025-01-01T00:00:00Z", "_measurement": "°C", "entity_id": "a", "domain": "sensor"},
        {"result": "last", "_time": "2026-11-01T00:00:00Z", "_measurement": "°C", "entity_id": "a", "domain": "sensor"},
        {"result": "first", "_time": "2026-01-01T00:00:00Z", "_measurement": "%", "entity_id": "b"},
        {"result": "last", "_time": "2026-10-01T00:00:00Z", "_measurement": "%", "entity_id": "b"},
        {"result": "first", "_time": "2026-01-01T00:00:00Z", "_measurement": "%", "entity_id": "a", "domain": "binary_sensor"},
    ]
    cov = coverage_from_rows(rows, ["sensor.a", "sensor.b", "sensor.c"])
    assert set(cov) == {"sensor.a", "sensor.b"}
    assert cov["sensor.a"].first == datetime(2025, 1, 1, tzinfo=UTC) and cov["sensor.a"].measurements == ("°C",)
    assert cov["sensor.b"].last == datetime(2026, 10, 1, tzinfo=UTC)


def test_rate_limiter_sliding_minute() -> None:
    now = [0.0]
    limiter = RateLimiter(3, lambda: now[0])
    assert [limiter.admit() for _ in range(4)] == [True, True, True, False]
    now[0] = 59.9
    assert not limiter.admit()
    now[0] = 60.0
    assert limiter.admit()


def test_ttl_cache_expiry_and_size() -> None:
    now = [0.0]
    cache: TtlCache[str, int] = TtlCache(10.0, 2, lambda: now[0])
    cache.put("a", 1)
    cache.put("b", 2)
    cache.put("c", 3)
    assert cache.get("a") is None and cache.get("b") == 2  # the oldest left
    now[0] = 10.0
    assert cache.get("b") is None


def test_cache_key_rounds_to_the_minute() -> None:
    a = cache_key("sensor.x", T0 + timedelta(seconds=5), T1 + timedelta(seconds=7), None)
    b = cache_key("sensor.x", T0 + timedelta(seconds=50), T1 + timedelta(seconds=58), None)
    assert a == b != cache_key("sensor.x", T0, T1, timedelta(hours=1))
