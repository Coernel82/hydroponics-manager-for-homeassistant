"""core/night.py: night from the geometric sun elevation."""

from datetime import UTC, datetime

import pytest

from custom_components.hydroponics_manager.core.night import is_night, night_hours_for

BERLIN = (52.5, 13.4)


def test_midsummer_noon_is_day_and_midnight_is_night():
    assert not is_night(datetime(2026, 6, 21, 11, 0, tzinfo=UTC), *BERLIN)
    assert is_night(datetime(2026, 6, 21, 23, 0, tzinfo=UTC), *BERLIN)  # sun about 14 deg below the horizon


def test_winter_late_afternoon_is_night():
    assert not is_night(datetime(2026, 12, 21, 11, 0, tzinfo=UTC), *BERLIN)
    assert is_night(datetime(2026, 12, 21, 16, 0, tzinfo=UTC), *BERLIN)


def test_naive_time_and_bad_coordinates_raise():
    with pytest.raises(ValueError):
        is_night(datetime(2026, 6, 21, 11, 0), *BERLIN)
    with pytest.raises(ValueError):
        night_hours_for(100.0, 0.0)
    with pytest.raises(ValueError):
        night_hours_for(float("nan"), 0.0)


def test_night_hours_for_returns_predicate():
    pred = night_hours_for(*BERLIN)
    assert pred(datetime(2026, 6, 21, 23, 0, tzinfo=UTC)) is True
