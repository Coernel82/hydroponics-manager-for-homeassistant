"""Open-Meteo irradiance adapter: URL, azimuth conversion, parsing and failure handling (no network)."""

from datetime import UTC, datetime

from custom_components.hydroponics_manager.core.interfaces import IrradianceForecastSource
from custom_components.hydroponics_manager.core.open_meteo import ATTRIBUTION, OpenMeteoIrradiance
from custom_components.hydroponics_manager.core.status import ResultStatus

START = datetime(2026, 6, 1, 0, tzinfo=UTC)
END = datetime(2026, 6, 1, 3, tzinfo=UTC)
DOC = {"hourly": {"time": ["2026-06-01T00:00", "2026-06-01T01:00", "2026-06-01T02:00", "2026-06-01T03:00", "2026-06-01T04:00"],
                  "global_tilted_irradiance": [0.0, 12.5, None, 80.0, 99.0]}}


def test_it_is_an_irradiance_forecast_source():
    assert isinstance(OpenMeteoIrradiance(lambda url: DOC), IrradianceForecastSource)


def test_compass_azimuth_is_converted_to_the_open_meteo_convention():
    urls = {az: OpenMeteoIrradiance.build_url(50.0, 8.0, 30, az, START, END) for az in (0, 90, 180, 270)}
    assert "azimuth=-180" in urls[0] and "azimuth=-90" in urls[90] and "azimuth=0&" in urls[180] and "azimuth=90&" in urls[270]
    assert "tilt=30" in urls[0] and "hourly=global_tilted_irradiance" in urls[0]


def test_points_inside_the_window_gaps_stay_gaps():
    result = OpenMeteoIrradiance(lambda url: DOC).forecast(50.0, 8.0, 30, 180, START, END)
    assert result.status is ResultStatus.ESTIMATED
    assert [(p.time.hour, p.value) for p in result.value] == [(1, 12.5), (3, 80.0)]  # hour 2 had no value, hour 4 is outside
    assert any(ATTRIBUTION in a for a in result.assumptions)


def test_failures_and_bad_input_give_unknown():
    def broken(url):
        raise TimeoutError

    assert OpenMeteoIrradiance(broken).forecast(50.0, 8.0, 30, 180, START, END).status is ResultStatus.UNKNOWN
    assert OpenMeteoIrradiance(lambda url: {}).forecast(50.0, 8.0, 30, 180, START, END).status is ResultStatus.UNKNOWN
    assert OpenMeteoIrradiance(lambda url: DOC).forecast(95.0, 8.0, 30, 180, START, END).status is ResultStatus.UNKNOWN
    assert OpenMeteoIrradiance(lambda url: DOC).forecast(50.0, 8.0, 120, 180, START, END).status is ResultStatus.UNKNOWN
    assert OpenMeteoIrradiance(lambda url: DOC).forecast(50.0, 8.0, 30, 180, END, START).status is ResultStatus.UNKNOWN
