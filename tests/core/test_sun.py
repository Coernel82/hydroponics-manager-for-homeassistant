"""NoaaSunPosition against well-known synthetic situations (no real site data)."""

from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core.interfaces import SunPositionSource
from custom_components.hydroponics_manager.core.status import ResultStatus
from custom_components.hydroponics_manager.core.sun import NoaaSunPosition

TOL = 0.6
SUN = NoaaSunPosition()


def _pos(when, lat, lon):
    r = SUN.position(when, lat, lon, 0.0)
    assert r.status is ResultStatus.ESTIMATED
    return r.value


def _day_scan(day, lat, lon):
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return [(start + timedelta(minutes=m), _pos(start + timedelta(minutes=m), lat, lon)) for m in range(0, 1440)]


def test_implements_interface_and_names_assumptions():
    assert isinstance(SUN, SunPositionSource)
    r = SUN.position(datetime(2026, 6, 21, 12, tzinfo=UTC), 50.0, 10.0, 100.0)
    assert r.status is ResultStatus.ESTIMATED
    assert any("NOAA" in a and "accuracy" in a for a in r.assumptions)
    assert any("refraction" in a for a in r.assumptions)


def test_equator_equinox_noon_is_overhead():
    scan = _day_scan(datetime(2026, 3, 20), 0.0, 0.0)
    best = max(scan, key=lambda x: x[1].elevation)[1]
    assert best.elevation == pytest.approx(90.0, abs=TOL)


def test_mid_latitude_solstice_noon():
    scan = _day_scan(datetime(2026, 6, 21), 50.0, 0.0)
    best = max(scan, key=lambda x: x[1].elevation)[1]
    assert best.elevation == pytest.approx(90 - 50 + 23.44, abs=TOL)
    assert best.azimuth == pytest.approx(180.0, abs=TOL)


def test_southern_hemisphere_noon_sun_is_north():
    scan = _day_scan(datetime(2026, 6, 21), -35.0, 0.0)
    best = max(scan, key=lambda x: x[1].elevation)[1]
    assert best.elevation == pytest.approx(90 - 35 - 23.44, abs=TOL)
    assert min(best.azimuth, 360 - best.azimuth) == pytest.approx(0.0, abs=TOL)


def test_midnight_is_below_horizon():
    assert _pos(datetime(2026, 6, 21, 0, tzinfo=UTC), 50.0, 0.0).elevation < 0
    assert _pos(datetime(2026, 12, 21, 0, tzinfo=UTC), 50.0, 0.0).elevation < 0


def test_east_in_the_morning_west_in_the_evening_at_the_equinox():
    scan = _day_scan(datetime(2026, 3, 20), 50.0, 0.0)
    rise = next(p for (_, p), (_, q) in zip(scan[1:], scan) if p.elevation >= 0 > q.elevation)
    sets = next(q for (_, p), (_, q) in zip(scan[1:], scan) if p.elevation < 0 <= q.elevation)
    assert rise.azimuth == pytest.approx(90.0, abs=TOL + 1.0)
    assert sets.azimuth == pytest.approx(270.0, abs=TOL + 1.0)
    morning = _pos(datetime(2026, 3, 20, 9, tzinfo=UTC), 50.0, 0.0)
    evening = _pos(datetime(2026, 3, 20, 15, tzinfo=UTC), 50.0, 0.0)
    assert 90 < morning.azimuth < 180 and 180 < evening.azimuth < 270


def test_other_time_zone_gives_same_position():
    utc = datetime(2026, 6, 21, 10, 30, tzinfo=UTC)
    local = utc.astimezone(timezone(timedelta(hours=2)))
    a, b = _pos(utc, 50.0, 10.0), _pos(local, 50.0, 10.0)
    assert a == b


def test_azimuth_is_in_compass_range():
    for h in range(24):
        az = _pos(datetime(2026, 9, 1, h, tzinfo=UTC), 40.0, -20.0).azimuth
        assert 0.0 <= az < 360.0


@pytest.mark.parametrize("lat,lon", [(91.0, 0.0), (-90.5, 0.0), (0.0, 180.5), (0.0, -181.0), (float("nan"), 0.0)])
def test_out_of_range_is_unknown(lat, lon):
    r = SUN.position(datetime(2026, 6, 21, 12, tzinfo=UTC), lat, lon, 0.0)
    assert r.status is ResultStatus.UNKNOWN and r.causes


def test_naive_datetime_is_unknown():
    r = SUN.position(datetime(2026, 6, 21, 12), 50.0, 10.0, 0.0)
    assert r.status is ResultStatus.UNKNOWN and "time-zone" in r.causes[0]
