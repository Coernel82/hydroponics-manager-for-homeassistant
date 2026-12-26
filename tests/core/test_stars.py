"""Stage 3D: the bright star catalogue and the star positions of the realistic view (core only, no Home Assistant)."""

import math
import re
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core.astronomy import equatorial_to_horizontal, sidereal_time
from custom_components.hydroponics_manager.core.status import ResultStatus
from custom_components.hydroponics_manager.core.stars import (
    CATALOGUE_FILE,
    catalogue_info,
    catalogue_stars,
    precess_from_j2000,
    star_positions,
)
from custom_components.hydroponics_manager.core.sun import J2000, julian_day

POLARIS_HR = 424
SIRIUS_HR = 2491
VEGA_HR = 7001


def _star(hr: int):
    return next(s for s in catalogue_stars() if s.hr == hr)


def _row(result, hr: int):
    return next((s for s in result.value.stars if s.id == f"HR{hr}"), None)


# ---- the data file -----------------------------------------------------------------------------------------------------


def test_the_data_file_holds_about_five_hundred_stars_sorted_by_magnitude_with_unique_ids():
    stars = catalogue_stars()
    info = catalogue_info()
    assert 450 <= len(stars) <= 550
    assert info["count"] == len(stars)
    magnitudes = [s.magnitude for s in stars]
    assert magnitudes == sorted(magnitudes)
    assert magnitudes[0] < -1.0  # Sirius leads
    assert len({s.hr for s in stars}) == len(stars)
    assert all(0.0 <= s.right_ascension < 360.0 and -90.0 <= s.declination <= 90.0 for s in stars)
    assert all(s.bv is None or -0.5 < s.bv < 2.5 for s in stars)
    assert sum(1 for s in stars if s.bv is None) < 10
    assert sum(1 for s in stars if s.name) > 100
    assert _star(SIRIUS_HR).name == "Sirius" and _star(POLARIS_HR).name == "Polaris" and _star(VEGA_HR).name == "Vega"


def test_the_selection_rule_is_met_exactly():
    info = catalogue_info()
    limit = float(re.search(r"V <= ([\d.]+)", info["selection_rule"]).group(1))
    assert all(s.magnitude <= limit for s in catalogue_stars())
    assert max(s.magnitude for s in catalogue_stars()) == limit
    assert f"N = {len(catalogue_stars())}" in info["selection_rule"]


def test_the_licence_and_provenance_are_stored_next_to_the_data():
    info = catalogue_info()
    for field in ("catalogue", "edition", "source_url", "download_url", "licence", "licence_url", "licence_statement",
                  "licence_file_verbatim", "licence_file_url", "share_alike_note", "changes", "accessed", "selection_rule", "epoch"):
        assert isinstance(info[field], str) and info[field].strip(), field
    assert info["licence"] == "CC BY-SA 4.0"
    assert "Creative Commons Attribution-ShareAlike 4.0" in info["licence_statement"]
    assert "Creative Commons Attribution-ShareAlike 4.0 International License" in info["licence_file_verbatim"]
    assert info["licence_url"].startswith("http") and info["source_url"].startswith("https://")
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", info["accessed"])
    assert re.fullmatch(r"[0-9a-f]{64}", info["source_sha256"])
    assert info["epoch"] == "J2000.0" and info["equinox"] == "J2000.0"
    assert CATALOGUE_FILE.stat().st_size < 40_000


# ---- precession ----------------------------------------------------------------------------------------------------------


def test_precession_is_the_identity_at_j2000():
    assert precess_from_j2000(123.4, -45.6, J2000) == pytest.approx((123.4, -45.6), abs=1e-9)


def test_precession_moves_the_right_ascension_of_an_equatorial_star_by_about_a_third_of_a_degree_in_26_years():
    star = min(catalogue_stars(), key=lambda s: abs(s.declination))
    assert abs(star.declination) < 1.0
    jd = J2000 + 26 * 365.25
    ra, _dec = precess_from_j2000(star.right_ascension, star.declination, jd)
    shift = (ra - star.right_ascension + 180.0) % 360.0 - 180.0
    # general precession in right ascension near the equator: about 46.1 arc seconds a year = 0.01281 degree a year
    assert shift == pytest.approx(26 * 46.1 / 3600.0, abs=0.02)
    assert 0.30 < shift < 0.40


def test_precession_moves_the_pole_star_towards_the_pole():
    polaris = _star(POLARIS_HR)
    _ra, dec = precess_from_j2000(polaris.right_ascension, polaris.declination, J2000 + 26 * 365.25)
    # first order: d(dec) = n cos(alpha) per year with n = 20.04 arc seconds a year; Polaris is still approaching the pole
    expected = 26 * 20.0431 * math.cos(math.radians(polaris.right_ascension)) / 3600.0
    assert dec - polaris.declination == pytest.approx(expected, abs=0.01)


# ---- positions ------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("latitude", [20.0, 35.0, 51.0, 60.0])
def test_the_elevation_of_polaris_is_the_latitude_within_a_degree_at_any_time_of_the_day(latitude):
    for hour in (0, 3, 6, 9, 12, 15, 18, 21):
        for day in ((2026, 11, 4), (2026, 6, 21), (2027, 2, 1)):
            result = star_positions(datetime(*day, hour, 17, tzinfo=UTC), latitude, 8.0)
            assert result.status is ResultStatus.ESTIMATED
            polaris = _row(result, POLARIS_HR)
            assert polaris is not None
            assert abs(polaris.elevation - latitude) < 1.0
            offset = (polaris.azimuth + 180.0) % 360.0 - 180.0
            assert abs(offset) < 3.0  # within three degrees of north (the pole is 0.7 degree away; at 60 degrees that is 1.4 in azimuth)


@pytest.mark.parametrize(
    ("hr", "when", "latitude", "longitude"),
    [
        (SIRIUS_HR, datetime(2026, 11, 4, 22, 0, tzinfo=UTC), 51.0, 10.0),
        (VEGA_HR, datetime(2026, 7, 15, 3, 30, tzinfo=UTC), 51.0, 10.0),
        (SIRIUS_HR, datetime(2025, 1, 10, 1, 15, tzinfo=UTC), -33.9, 151.2),
    ],
)
def test_a_bright_star_matches_an_independent_hand_computation(hr, when, latitude, longitude):
    star = _star(hr)
    # 1. Days since J2000.0 (2000-01-01 12:00 UT) by plain datetime arithmetic, not by the Julian day of the code.
    du = (when - datetime(2000, 1, 1, 12, tzinfo=UTC)).total_seconds() / 86400.0
    t = du / 36525.0
    # 2. Earth rotation angle (IAU 2000, Capitaine et al.) and Greenwich mean sidereal time = ERA + accumulated precession
    #    (IAU 2006 series in arc seconds), instead of the series of Meeus eq. 12.4 used by the code.
    era = 360.0 * ((0.7790572732640 + 1.00273781191135448 * du) % 1.0)
    gmst = (era + (0.014506 + 4612.156534 * t + 1.3915817 * t * t - 0.00000044 * t**3) / 3600.0) % 360.0
    # 3. First-order precession from J2000.0 with the annual rates m = 46.1244 and n = 20.0431 arc seconds a year, evaluated at the
    #    mean position (the rigorous rotation of the code is the thing under test).
    years = du / 365.25
    m, n = 46.1244 / 3600.0, 20.0431 / 3600.0
    alpha0, delta0 = math.radians(star.right_ascension), math.radians(star.declination)
    d_alpha = (m + n * math.sin(alpha0) * math.tan(delta0)) * years
    d_delta = n * math.cos(alpha0) * years
    mid_alpha = alpha0 + math.radians(d_alpha) / 2
    d_alpha = (m + n * math.sin(mid_alpha) * math.tan(delta0 + math.radians(d_delta) / 2)) * years
    d_delta = n * math.cos(mid_alpha) * years
    alpha = math.radians(star.right_ascension + d_alpha)
    delta = math.radians(star.declination + d_delta)
    # 4. Hour angle (east longitude), then the star's unit vector in the frame (meridian, west, north pole) and its dot products
    #    with the local up, south and west directions.
    hour = math.radians(gmst + longitude) - alpha
    phi = math.radians(latitude)
    x, y, z = math.cos(delta) * math.cos(hour), math.cos(delta) * math.sin(hour), math.sin(delta)
    up = math.cos(phi) * x + math.sin(phi) * z
    south = math.sin(phi) * x - math.cos(phi) * z
    west = y
    expected_elevation = math.degrees(math.asin(up))
    expected_azimuth = math.degrees(math.atan2(-west, -south)) % 360.0
    result = star_positions(when, latitude, longitude)
    row = _row(result, hr)
    if expected_elevation <= 0:
        assert row is None
        return
    assert row is not None
    assert row.elevation == pytest.approx(expected_elevation, abs=0.02)
    assert abs((row.azimuth - expected_azimuth + 180.0) % 360.0 - 180.0) < 0.02


def test_a_star_on_the_meridian_stands_at_ninety_degrees_minus_the_distance_in_latitude():
    sirius = _star(SIRIUS_HR)
    when = datetime(2026, 11, 4, 12, 0, tzinfo=UTC)
    jd = julian_day(when)
    ra, dec = precess_from_j2000(sirius.right_ascension, sirius.declination, jd)
    longitude = (ra - sidereal_time(jd) + 180.0) % 360.0 - 180.0  # the site whose local sidereal time equals the right ascension
    latitude = 40.0
    row = _row(star_positions(when, latitude, longitude), SIRIUS_HR)
    assert row.elevation == pytest.approx(90.0 - abs(latitude - dec), abs=1e-3)
    assert row.azimuth == pytest.approx(180.0, abs=1e-3)  # culminating south of the zenith
    _az, elevation, hour = equatorial_to_horizontal(ra, dec, latitude, longitude, sidereal_time(jd))
    assert hour == pytest.approx(0.0, abs=1e-6) and elevation == pytest.approx(row.elevation, abs=1e-3)


def test_only_stars_above_the_horizon_are_listed_brightest_first_and_polaris_is_not_seen_from_the_south():
    result = star_positions(datetime(2026, 11, 4, 22, 0, tzinfo=UTC), 51.0, 10.0)
    assert result.value.count == len(result.value.stars)
    assert 150 < result.value.count < 350
    assert all(s.elevation > 0.0 for s in result.value.stars)
    magnitudes = [s.magnitude for s in result.value.stars]
    assert magnitudes == sorted(magnitudes)
    assert all(0.0 <= s.azimuth < 360.0 for s in result.value.stars)
    south = star_positions(datetime(2026, 11, 4, 22, 0, tzinfo=UTC), -51.0, 10.0)
    assert _row(south, POLARIS_HR) is None


def test_a_star_that_never_rises_at_the_site_is_never_listed():
    """Rigil Kentaurus (declination about -61 degrees) stays below the horizon at 51 degrees north all day."""
    star = _star(5459)
    assert star.declination < -39.0 - 1.0
    for hour in range(0, 24, 2):
        assert _row(star_positions(datetime(2026, 11, 4, hour, 0, tzinfo=UTC), 51.0, 10.0), 5459) is None


def test_limit_magnitude_keeps_only_the_brighter_stars():
    when = datetime(2026, 11, 4, 22, 0, tzinfo=UTC)
    everything = star_positions(when, 51.0, 10.0).value
    bright = star_positions(when, 51.0, 10.0, limit_magnitude=2.0).value
    assert 0 < bright.count < everything.count
    assert all(s.magnitude <= 2.0 for s in bright.stars)
    assert {s.id for s in bright.stars} == {s.id for s in everything.stars if s.magnitude <= 2.0}


def test_the_result_is_estimated_with_named_assumptions_and_the_same_for_any_time_zone():
    when = datetime(2026, 11, 4, 22, 0, tzinfo=UTC)
    result = star_positions(when, 51.0, 10.0)
    keys = [a.key for a in result.assumptions]
    assert "stars.catalogue_subset" in keys and "stars.precession_meeus_rigorous" in keys
    assert "stars.nutation_aberration_left_out" in keys and "stars.proper_motion_left_out" in keys
    assert "shading.no_atmospheric_refraction_correction_geo" in keys and "stars.below_horizon_not_listed" in keys
    local = star_positions(when.astimezone(timezone(timedelta(hours=5))), 51.0, 10.0)
    assert local.value == result.value


def test_missing_or_invalid_input_gives_unknown_never_a_default():
    when = datetime(2026, 11, 4, 22, 0, tzinfo=UTC)
    for args in ((None, 10.0), (51.0, None), (None, None)):
        result = star_positions(when, *args)
        assert result.status is ResultStatus.UNKNOWN and result.value is None
        assert result.causes[0].key == "stars.site_not_set"
    assert star_positions(datetime(2026, 11, 4, 22, 0), 51.0, 10.0).status is ResultStatus.UNKNOWN  # naive time
    assert star_positions(when, 91.0, 10.0).status is ResultStatus.UNKNOWN
    assert star_positions(when, 51.0, float("nan")).status is ResultStatus.UNKNOWN
    assert star_positions(when, 51.0, 10.0, limit_magnitude=float("inf")).status is ResultStatus.UNKNOWN
