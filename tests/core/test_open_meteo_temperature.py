"""Open-Meteo daily minimum temperature forecast: URL, parsing and failure handling (canned JSON, no network)."""

from datetime import date

from custom_components.hydroponics_manager.core.open_meteo import ATTRIBUTION, OpenMeteoTemperature
from custom_components.hydroponics_manager.core.status import ResultStatus

DOC = {
    "daily": {
        "time": ["2026-11-10", "2026-11-11", "2026-11-12", "2026-11-13"],
        "temperature_2m_min": [3.4, None, -1.2, 0.0],
    }
}


def test_url_asks_for_daily_minimum_over_the_requested_days():
    url = OpenMeteoTemperature.build_url(50.1, 8.6, date(2026, 11, 10), 4)
    assert "daily=temperature_2m_min" in url
    assert "start_date=2026-11-10" in url and "end_date=2026-11-13" in url and "timezone=auto" in url


def test_parses_pairs_and_leaves_gaps_out():
    result = OpenMeteoTemperature(lambda url: DOC).daily_minimum(50.1, 8.6, date(2026, 11, 10), 4)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value == ((date(2026, 11, 10), 3.4), (date(2026, 11, 12), -1.2), (date(2026, 11, 13), 0.0))
    assert any(ATTRIBUTION in a for a in result.assumptions)


def test_failures_and_bad_input_give_unknown():
    def broken(url):
        raise TimeoutError

    assert OpenMeteoTemperature(broken).daily_minimum(50.1, 8.6, date(2026, 11, 10)).status is ResultStatus.UNKNOWN
    assert OpenMeteoTemperature(lambda url: {}).daily_minimum(50.1, 8.6, date(2026, 11, 10)).status is ResultStatus.UNKNOWN
    empty = {"daily": {"time": ["2026-11-10"], "temperature_2m_min": [None]}}
    assert OpenMeteoTemperature(lambda url: empty).daily_minimum(50.1, 8.6, date(2026, 11, 10)).status is ResultStatus.UNKNOWN
    assert OpenMeteoTemperature(lambda url: DOC).daily_minimum(95.0, 8.6, date(2026, 11, 10)).status is ResultStatus.UNKNOWN
    assert OpenMeteoTemperature(lambda url: DOC).daily_minimum(50.1, 8.6, date(2026, 11, 10), 40).status is ResultStatus.UNKNOWN
