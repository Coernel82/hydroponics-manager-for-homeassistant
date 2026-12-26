"""Stage W3-A: astronomy (Moon after Meeus, the Sun's equatorial state), sky phase, sun path, weather categories, display
options and the scene of the isometric view.

Reference values: Jean Meeus, "Astronomical Algorithms", 2nd ed. (1998), examples 12.a, 13.b, 25.a, 47.a and 48.a.
Locations are synthetic (round numbers) or the ones of the book's examples; no real site data.
"""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core import astronomy
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.assistant import AssistantPlan, PlanItem, PlanSet, SlotBooking
from custom_components.hydroponics_manager.core.model.circuit import Circuit
from custom_components.hydroponics_manager.core.model.common import BodyShape, Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop, CropVariety
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.lighting import AssignmentKind, GrowLight, LightZone, SpectrumPreset
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.model.scene import CHOICE_OPTIONS, DISPLAY_OPTIONS, SceneSettings
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.roof import gable_roof, roof_height_at
from custom_components.hydroponics_manager.core.scene import build_scene, display_options, scene_settings
from custom_components.hydroponics_manager.core.serde import to_dict
from custom_components.hydroponics_manager.core.sky import (
    MOON_PATH_STEP_MINUTES,
    SUN_PATH_STEP_MINUTES,
    finite_number,
    moon_path,
    sky_phase,
    sun_path,
    weather_category,
)
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.status import ResultStatus
from custom_components.hydroponics_manager.core.sun import NoaaSunPosition, julian_day, solar_coordinates

#: Meeus example 47.a and 48.a: 1992 April 12, 0h TD.
JDE_47A = 2448724.5


# ---- Moon: Meeus example 47.a ----------------------------------------------------------------------------------------


def test_moon_position_matches_meeus_example_47a():
    moon = astronomy.moon_ecliptic(JDE_47A)
    # the sums of the periodic terms (book: -1127527, -3229126, -16590875): every term of tables 47.A/47.B counts
    assert moon.sum_l == pytest.approx(-1127527, abs=1)
    assert moon.sum_b == pytest.approx(-3229126, abs=1)
    assert moon.sum_r == pytest.approx(-16590875, abs=1)
    assert moon.longitude == pytest.approx(133.162655, abs=1e-6)
    assert moon.latitude == pytest.approx(-3.229126, abs=1e-6)
    assert moon.distance_km == pytest.approx(368409.7, abs=0.1)
    assert moon.parallax == pytest.approx(0.991990, abs=1e-6)


def test_apparent_moon_equatorial_matches_meeus_example_47a():
    moon = astronomy.moon_ecliptic(JDE_47A)
    dpsi, _deps, eps = astronomy.nutation(JDE_47A)
    # low-accuracy nutation (Meeus ch. 22: "accurate to 0.5 arc seconds") against the book's full series
    assert dpsi == pytest.approx(0.004610, abs=0.00015)
    assert eps == pytest.approx(23.440636, abs=0.00015)
    ra, dec = astronomy._ecliptic_to_equatorial(moon.longitude + dpsi, moon.latitude, eps)  # noqa: SLF001
    assert ra == pytest.approx(134.688470, abs=0.0002)
    assert dec == pytest.approx(13.768368, abs=0.0002)


# ---- Moon: Meeus example 48.a ----------------------------------------------------------------------------------------


def test_illuminated_fraction_and_bright_limb_match_meeus_example_48a():
    # the book's inputs: Moon alpha, delta, Delta (km); Sun alpha0, delta0, R (km)
    phase = astronomy.moon_illumination(134.688470, 13.768368, 368410.0, 20.6579, 8.6964, 149971520.0)
    assert phase.elongation == pytest.approx(110.7929, abs=0.0005)
    assert phase.phase_angle == pytest.approx(69.0756, abs=0.0005)
    assert phase.illuminated_fraction == pytest.approx(0.6786, abs=0.00005)
    assert phase.bright_limb_angle == pytest.approx(285.0, abs=0.05)


def test_full_chain_of_example_48a_with_the_low_accuracy_sun():
    sun = solar_coordinates(JDE_47A)
    assert sun.right_ascension == pytest.approx(20.6579, abs=0.001)
    assert sun.declination == pytest.approx(8.6964, abs=0.001)
    assert sun.distance_au == pytest.approx(1.0024977, abs=1e-5)
    moon = astronomy.moon_ecliptic(JDE_47A)
    dpsi, _deps, eps = astronomy.nutation(JDE_47A)
    ra, dec = astronomy._ecliptic_to_equatorial(moon.longitude + dpsi, moon.latitude, eps)  # noqa: SLF001
    phase = astronomy.moon_illumination(ra, dec, moon.distance_km, sun.right_ascension, sun.declination, sun.distance_au * astronomy.ASTRONOMICAL_UNIT_KM)
    assert phase.illuminated_fraction == pytest.approx(0.6786, abs=0.0002)
    assert phase.bright_limb_angle == pytest.approx(285.0, abs=0.1)


# ---- Sun, sidereal time, horizontal coordinates ----------------------------------------------------------------------


def test_solar_coordinates_match_meeus_example_25a():
    sun = solar_coordinates(2448908.5)  # 1992 October 13, 0h TD
    assert sun.apparent_longitude == pytest.approx(199.90895, abs=0.00002)
    assert sun.right_ascension == pytest.approx(198.38083, abs=0.00002)
    assert sun.declination == pytest.approx(-7.78507, abs=0.00002)
    assert sun.distance_au == pytest.approx(0.99766, abs=0.00001)


def test_julian_day_and_sidereal_time_match_meeus_examples_7a_and_12a():
    assert julian_day(datetime(1957, 10, 4, 19, 26, 24, tzinfo=UTC)) == pytest.approx(2436116.31, abs=1e-6)  # example 7.a
    # example 12.a: 1987 April 10, 0h UT, apparent sidereal time 13h10m46.1351s = 197.692230 deg
    assert astronomy.sidereal_time(2446895.5) == pytest.approx(197.692230, abs=0.0001)


def test_horizontal_coordinates_match_meeus_example_13b():
    # Venus seen from the US Naval Observatory: alpha 347.3193375, delta -6.719892, longitude 77 03 56 W (east-positive
    # here), latitude 38 55 17 N, local hour angle H 64.352133 -> A 68.0337 (from south), h 15.1249. The sidereal time
    # is given so that the function finds the book's H (the conversion is tested, sidereal time in example 12.a).
    lon = -(77 + 3 / 60 + 56 / 3600)
    lat = 38 + 55 / 60 + 17 / 3600
    sidereal = (64.352133 - lon + 347.3193375) % 360
    azimuth, elevation, hour = astronomy.equatorial_to_horizontal(347.3193375, -6.719892, lat, lon, sidereal)
    assert hour == pytest.approx(64.352133, abs=1e-9)
    assert elevation == pytest.approx(15.1249, abs=1e-4)
    assert azimuth == pytest.approx(68.0337 + 180.0, abs=1e-4)  # compass azimuth from north


def test_parallactic_angle_signs():
    assert astronomy.parallactic_angle(0.0, 50.0, 10.0) == pytest.approx(0.0, abs=1e-9)  # on the meridian
    assert astronomy.parallactic_angle(30.0, 50.0, 10.0) > 0  # west of the meridian
    assert astronomy.parallactic_angle(-30.0, 50.0, 10.0) < 0  # east of it


# ---- Moon for an observer --------------------------------------------------------------------------------------------


def test_moon_state_for_a_synthetic_observer():
    when = datetime(1992, 4, 12, tzinfo=UTC)
    result = astronomy.moon_state(when, 50.0, 10.0)
    assert result.status is ResultStatus.ESTIMATED
    assert any("Meeus" in a for a in result.assumptions)
    moon = result.value
    assert moon.illuminated_fraction == pytest.approx(0.6786, abs=0.001)  # TD taken as UT: the Moon moves ~0.01 deg
    assert moon.waxing  # between the new Moon of 1992 April 3 and the full Moon of April 17
    assert 0 <= moon.azimuth < 360 and -90 <= moon.elevation <= 90
    # the observer sees the Moon lower than the Earth's centre, by at most the horizontal parallax
    assert 0 <= moon.geocentric_elevation - moon.elevation <= 0.992
    assert moon.bright_limb_zenith_angle == pytest.approx((moon.bright_limb_angle - moon.parallactic_angle) % 360)


def test_moon_waxes_and_wanes_over_a_month():
    start = datetime(2026, 1, 1, tzinfo=UTC)
    states = [astronomy.moon_state(start + timedelta(hours=12 * i), 0.0, 0.0).value for i in range(60)]
    fractions = [s.illuminated_fraction for s in states]
    assert min(fractions) < 0.02 and max(fractions) > 0.98
    for a, b in zip(states, states[1:], strict=False):  # the fraction grows while waxing and falls while waning
        if a.waxing and b.waxing:
            assert b.illuminated_fraction >= a.illuminated_fraction - 1e-9
        if not a.waxing and not b.waxing:
            assert b.illuminated_fraction <= a.illuminated_fraction + 1e-9


def test_moon_state_refuses_bad_input():
    assert astronomy.moon_state(datetime(2026, 1, 1), 50.0, 10.0).status is ResultStatus.UNKNOWN  # noqa: DTZ001
    assert astronomy.moon_state(datetime(2026, 1, 1, tzinfo=UTC), 95.0, 10.0).status is ResultStatus.UNKNOWN
    assert astronomy.moon_state(datetime(2026, 1, 1, tzinfo=UTC), 50.0, float("nan")).status is ResultStatus.UNKNOWN


# ---- Sky phase -------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("elevation", "phase", "twilight", "golden", "blue"),
    [
        (30.0, "day", "day", False, False),
        (6.0, "day", "day", False, False),
        (5.99, "golden_hour", "day", True, False),
        (0.0, "golden_hour", "day", True, False),
        (-0.1, "golden_hour", "civil", True, False),
        (-4.0, "golden_hour", "civil", True, False),
        (-4.01, "blue_hour", "civil", False, True),
        (-6.0, "blue_hour", "civil", False, True),
        (-6.01, "nautical_twilight", "nautical", False, False),
        (-12.0, "nautical_twilight", "nautical", False, False),
        (-12.01, "astronomical_twilight", "astronomical", False, False),
        (-18.0, "astronomical_twilight", "astronomical", False, False),
        (-18.01, "night", "night", False, False),
        (-60.0, "night", "night", False, False),
    ],
)
def test_sky_phase_bands(elevation, phase, twilight, golden, blue):
    result = sky_phase(elevation)
    assert (result.phase, result.twilight, result.golden_hour, result.blue_hour) == (phase, twilight, golden, blue)


# ---- Sun path --------------------------------------------------------------------------------------------------------

PLUS_ONE = timezone(timedelta(hours=1))


def test_sun_path_runs_from_sunrise_to_sunset():
    result = sun_path(NoaaSunPosition(), date(2026, 6, 21), 50.0, 10.0, 0.0, PLUS_ONE)
    assert result.status is ResultStatus.ESTIMATED
    path = result.value
    assert path.polar is None and path.sunrise < path.sunset
    assert path.points[0].elevation == 0.0 and path.points[-1].elevation == 0.0
    assert path.points[0].time == path.sunrise and path.points[-1].time == path.sunset
    assert all(p.elevation > 0 for p in path.points[1:-1])
    assert [p.time for p in path.points] == sorted(p.time for p in path.points)
    # about 16 hours of day at 50 deg north at midsummer, the Sun rising in the north-east and setting in the north-west
    assert 15.5 < (path.sunset - path.sunrise).total_seconds() / 3600 < 16.8
    assert 30 < path.points[0].azimuth < 70 and 290 < path.points[-1].azimuth < 330
    steps = {(b.time - a.time) for a, b in zip(path.points[1:-2], path.points[2:-1], strict=False)}
    assert steps == {timedelta(minutes=SUN_PATH_STEP_MINUTES)}


def test_moon_path_keeps_only_the_parts_above_the_horizon():
    start = datetime(2026, 11, 3, 12, 0, tzinfo=UTC)
    result = moon_path(start, 51.0, 10.0)
    assert result.status is ResultStatus.ESTIMATED
    path = result.value
    assert path.end - path.start == timedelta(hours=24) and path.segments
    for segment in path.segments:
        assert all(p.elevation >= 0 for p in segment)
        assert [p.time for p in segment] == sorted(p.time for p in segment)
        assert all(a.time < b.time for a, b in zip(segment, segment[1:], strict=False))
    inner = {b.time - a.time for seg in path.segments for a, b in zip(seg[1:-1], seg[2:-1], strict=False)}
    assert inner <= {timedelta(minutes=MOON_PATH_STEP_MINUTES)}
    # the points agree with the moon position code at the same time
    first = path.segments[-1][-1]
    assert abs(first.elevation - astronomy.moon_state(first.time, 51.0, 10.0).value.elevation) < 1e-9


def test_moon_path_without_usable_input_is_not_invented():
    assert moon_path(datetime(2026, 11, 3, 12, 0), 51.0, 10.0).value is None  # naive time
    assert moon_path(datetime(2026, 11, 3, 12, 0, tzinfo=UTC), 120.0, 10.0).value is None  # latitude out of range


def test_sun_path_at_the_equator_on_the_equinox_lasts_about_twelve_hours():
    path = sun_path(NoaaSunPosition(), date(2026, 3, 20), 0.0, 0.0, 0.0, UTC).value
    assert 11.8 < (path.sunset - path.sunrise).total_seconds() / 3600 < 12.3


def test_sun_path_polar_day_and_night():
    day = sun_path(NoaaSunPosition(), date(2026, 6, 21), 80.0, 0.0, 0.0, UTC).value
    assert day.polar == "day" and day.sunrise is None and day.sunset is None and day.points
    night = sun_path(NoaaSunPosition(), date(2026, 12, 21), 80.0, 0.0, 0.0, UTC).value
    assert night.polar == "night" and night.points == () and night.sunrise is None


def test_sun_path_without_a_working_source_is_not_invented():
    class Broken:
        def position(self, when, latitude, longitude, elevation_m):
            from custom_components.hydroponics_manager.core.status import Result

            from custom_components.hydroponics_manager.core.texts import Note

            return Result.unknown(Note("test.no_sun", None, "no sun"))

    result = sun_path(Broken(), date(2026, 6, 21), 50.0, 10.0, 0.0, UTC)
    assert result.status is ResultStatus.UNKNOWN and result.value is None


# ---- Weather ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("condition", "category"),
    [
        ("sunny", "clear"), ("clear-night", "clear"), ("partlycloudy", "partly_cloudy"), ("cloudy", "cloudy"),
        ("rainy", "rain"), ("pouring", "rain"), ("hail", "rain"), ("snowy", "snow"), ("snowy-rainy", "snow"),
        ("fog", "fog"), ("lightning", "thunder"), ("lightning-rainy", "thunder"), ("windy", "wind"),
        ("windy-variant", "wind"), ("exceptional", "unknown"), ("unavailable", "unknown"), (None, "unknown"), ("", "unknown"),
    ],
)  # fmt: skip
def test_weather_categories(condition, category):
    assert weather_category(condition) == category


def test_finite_number():
    assert finite_number(3) == 3.0 and finite_number("4.5") == 4.5
    assert finite_number(None) is None and finite_number("x") is None and finite_number(True) is None
    assert finite_number(float("inf")) is None


# ---- Display options -------------------------------------------------------------------------------------------------


def test_display_options_defaults_and_user_values():
    defaults = display_options(None)
    assert set(defaults) == set(DISPLAY_OPTIONS) | set(CHOICE_OPTIONS)
    assert all(v == {"value": True, "origin": "default"} for k, v in defaults.items() if k in DISPLAY_OPTIONS and k != "weather")
    # stage W3-D2 (owner decision 2026-11-03): the picture is drawn in perspective unless the user chose isometric
    assert defaults["projection"] == {"value": "perspective", "origin": "default"}
    assert defaults["weather"] == {"value": False, "origin": "default"}  # no weather entity yet
    settings = SceneSettings(options={"moon": False}, weather_entity_id="weather.home")
    options = display_options(settings)
    assert options["weather"] == {"value": True, "origin": "default"}
    assert options["moon"] == {"value": False, "origin": "user"}
    settings.validate()
    chosen = display_options(SceneSettings(options={"projection": "isometric"}))
    assert chosen["projection"] == {"value": "isometric", "origin": "user"}


def test_scene_settings_validation():
    SceneSettings(options={"stars": True}).validate()  # stage 3D: "stars" is a display option now
    with pytest.raises(ValidationFailed):
        SceneSettings(options={"constellations": True}).validate()
    with pytest.raises(ValidationFailed):
        SceneSettings(options={"sun": 1}).validate()
    with pytest.raises(ValidationFailed):
        SceneSettings(weather_entity_id="sensor.weather").validate()
    # stage W3-D2: the projection is a choice, not a switch
    SceneSettings(options={"projection": "isometric"}).validate()
    SceneSettings(options={"projection": "perspective"}).validate()
    SceneSettings(options={"projection": "realistic"}).validate()  # stage 3D
    for bad in ("oblique", True, None):
        with pytest.raises(ValidationFailed):
            SceneSettings(options={"projection": bad}).validate()


# ---- Roof ------------------------------------------------------------------------------------------------------------


def test_gable_roof_axis_and_height():
    wide = Greenhouse(floor_plan=((0, 0), (4, 0), (4, 3), (0, 3)), eave_height=2.0, ridge_height=2.6)
    assert gable_roof(wide).ridge_axis == "x"
    assert roof_height_at(wide, 2.0, 1.5) == pytest.approx(2.6)
    assert roof_height_at(wide, 2.0, 0.0) == pytest.approx(2.0)
    assert roof_height_at(wide, 5.0, 1.0) is None
    deep = Greenhouse(floor_plan=((0, 0), (3, 0), (3, 4), (0, 4)))
    assert gable_roof(deep).ridge_axis == "y" and roof_height_at(deep, 1.0, 1.0) is None  # no heights
    assert gable_roof(Greenhouse(floor_plan=((0, 0), (4, 0), (2, 3)))) is None


# ---- Scene -----------------------------------------------------------------------------------------------------------

NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)


def _world():
    """A 4 x 3 m greenhouse turned to 126 deg, a ring tower (no body size) with four levels of one slot, one bucket."""
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    gh = entry.add(Greenhouse(name="GH", compass_angle=126.0, floor_plan=((0, 0), (4, 0), (4, 3), (0, 3))))
    tower = glob.add(ContainerType(name="Tower", layout=Layout.RING, orientation_model=OrientationModel.RADIAL, levels=4,
                                   slots_per_level=1, level_spacing=0.25, ring_radius=0.1))  # fmt: skip
    bucket = glob.add(ContainerType(name="Bucket", layout=Layout.SINGLE, body_shape=BodyShape.CYLINDER, body_diameter=0.3, body_height=0.35))
    circuit = entry.add(Circuit(name="Loop"))
    zone = entry.add(LightZone(name="Zone", greenhouse_id=gh.id))
    spot = entry.add(Spot(name="T1", container_type_id=tower.id, greenhouse_id=gh.id, x=1.0, y=1.0, circuit_id=circuit.id, light_zone_id=zone.id))
    pail = entry.add(Spot(name="B1", container_type_id=bucket.id, greenhouse_id=gh.id, x=3.0, y=1.0))
    slots = {}
    for container, place in ((tower, spot), (bucket, pail)):
        for slot in generate_slots(container, place, gh.compass_angle):
            entry.add(slot)
            slots.setdefault(place.name, []).append(slot)
    lamp = entry.add(GrowLight(name="Lamp", entity_id="light.lamp", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id,
                               power_w=50.0, spectrum_preset=SpectrumPreset.FULL_SPECTRUM))  # fmt: skip
    entry.update(LightZone(id=zone.id, name="Zone", greenhouse_id=gh.id, grow_light_ids=(lamp.id,)))
    own = entry.add(GrowLight(name="Own", entity_id="light.own", assignment_kind=AssignmentKind.SPOT, assignment_id=pail.id, power_w=20.0))
    return entry, glob, gh, slots, {"tower": tower, "bucket": bucket, "zone": zone, "lamp": lamp, "own": own, "circuit": circuit, "spot": spot, "pail": pail}


def _scene(entry, glob, gh, now=NOW, entry_id="e1"):
    context = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob)
    return build_scene(context, gh.id, entry_id, now)


def test_scene_geometry_north_and_missing_values():
    entry, glob, gh, _slots, things = _world()
    result = _scene(entry, glob, gh)
    assert result.status is ResultStatus.ESTIMATED
    scene = result.value
    house = scene.greenhouse
    assert (house.width_m, house.depth_m, house.compass_angle) == (4.0, 3.0, 126.0)
    assert house.eave_height_m is None and house.ridge_height_m is None and house.roof is None
    assert house.north_heading == pytest.approx(234.0)
    # north = the heading -compass_angle, plan direction (cos h, -sin h) = (cos c, sin c)
    assert house.north_vector == pytest.approx((-0.587785, 0.809017), abs=1e-6)
    missing = {(m.item, m.id, m.field, m.reason) for m in scene.missing}
    assert ("greenhouse", gh.id, "eave_height_m", "not_set") in missing
    assert ("greenhouse", gh.id, "ridge_height_m", "not_set") in missing
    assert ("container_type", things["tower"].id, "body_diameter_m", "not_set") in missing
    assert ("container_type", things["tower"].id, "body_height_m", "not_set") in missing
    assert not any(m[1] == things["bucket"].id for m in missing)
    tower = next(c for c in scene.container_types if c.id == things["tower"].id)
    assert tower.body.shape == "cylinder" and tower.body.diameter_m is None and not tower.body.complete
    bucket = next(c for c in scene.container_types if c.id == things["bucket"].id)
    assert (bucket.body.diameter_m, bucket.body.height_m, bucket.body.complete) == (0.3, 0.35, True)
    # with the heights the gable is reported (assumed) and the house values are complete
    entry.update(Greenhouse(id=gh.id, name="GH", compass_angle=126.0, floor_plan=gh.floor_plan, eave_height=2.0, ridge_height=2.6))
    scene = _scene(entry, glob, gh).value
    assert scene.greenhouse.roof is not None and scene.greenhouse.roof.ridge_axis == "x" and scene.greenhouse.roof.assumed
    assert not any(m.item == "greenhouse" for m in scene.missing)


def test_scene_spots_lights_and_circuits():
    entry, glob, gh, slots, things = _world()
    scene = _scene(entry, glob, gh).value
    tower = next(s for s in scene.spots if s.name == "T1")
    assert tower.circuit_id == things["circuit"].id and tower.light_zone_id == things["zone"].id and len(tower.slot_ids) == 4
    zone = scene.light_zones[0]
    assert zone.light_ids == (things["lamp"].id,) and zone.spot_ids == (things["spot"].id,)
    lamp = next(g for g in scene.lights if g.id == things["lamp"].id)
    assert (lamp.covers, lamp.spot_ids, lamp.spectrum_preset, lamp.light_zone_id) == ("spots", (things["spot"].id,), "full_spectrum", things["zone"].id)
    own = next(g for g in scene.lights if g.id == things["own"].id)
    assert (own.covers, own.spot_ids, own.light_zone_id, own.spectrum_preset) == ("spots", (things["pail"].id,), None, None)
    assert scene.circuits[0].spot_ids == (things["spot"].id,)
    # slot coordinates come from the slot generator (the tower's slots stand above each other at the radius)
    tower_slots = [s for s in scene.slots if s.spot_id == things["spot"].id]
    assert [s.z for s in tower_slots] == pytest.approx([0.0, 0.25, 0.5, 0.75])
    assert all(s.state == "free" and s.planting is None and s.booking is None for s in scene.slots)
    assert to_dict(scene)["greenhouse"]["north_vector"] == pytest.approx([-0.587785, 0.809017], abs=1e-6)


def test_scene_slot_states():
    entry, glob, gh, slots, things = _world()
    tall = glob.add(Crop(name="Tall", scientific_name="T", growth_height_m=0.6))
    variety = glob.add(CropVariety(name="Red", crop_id=tall.id))
    low = slots["T1"]
    planted = entry.add(Planting(crop_id=tall.id, variety=variety.id, status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=low[0].id, planting_id=planted.id, start=datetime(2026, 5, 1, tzinfo=UTC)))
    waiting = entry.add(Planting(crop_id=tall.id, status=PlantingStatus.PLANNED))
    entry.add_occupancy(Occupancy(slot_id=low[3].id, planting_id=waiting.id, start=datetime(2026, 5, 30, tzinfo=UTC)))
    later = entry.add(Planting(crop_id=tall.id, status=PlantingStatus.PLANNED))
    entry.add_occupancy(Occupancy(slot_id=slots["B1"][0].id, planting_id=later.id, start=datetime(2026, 7, 1, tzinfo=UTC)))
    scene = _scene(entry, glob, gh).value
    by_id = {s.id: s for s in scene.slots}
    first = by_id[low[0].id]
    assert first.state == "planted" and first.planting.crop == "Tall" and first.planting.variety == "Red"
    assert first.planting.id == planted.id and not first.planting.awaiting_confirmation
    # the planting reaches z 0 .. 0.6: the two slots above it in the column (0.25, 0.5) stay free for it
    assert by_id[low[1].id].state == "blocked" and by_id[low[1].id].blocked_by == planted.id
    assert by_id[low[2].id].state == "blocked"
    assert by_id[low[3].id].state == "awaiting_confirmation" and by_id[low[3].id].planting.id == waiting.id
    booked = by_id[slots["B1"][0].id]
    assert booked.state == "booked" and booked.planting is None
    assert booked.booking.planting.id == later.id and not booked.booking.pending
    assert booked.booking.start == datetime(2026, 7, 1, tzinfo=UTC)
    # module B decides the blocked slots: the scene gives the same list
    blocked = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob)).growth_blocked_slots(NOW)
    assert {b.slot_id for b in blocked.value} == {s.id for s in scene.slots if s.state == "blocked"}


def test_scene_pending_booking_of_the_assistant_plan():
    entry, glob, gh, slots, _things = _world()
    crop = glob.add(Crop(name="Herb", scientific_name="H"))
    slot = slots["B1"][0]
    planned = PlanSet(index=0, start=datetime(2026, 8, 1, tzinfo=UTC), bookings=(SlotBooking(entry_id="e1", slot_id=slot.id, planting_id=None),))
    glob.add(AssistantPlan(items=(PlanItem(wish_id="w", crop_id=crop.id, sets=(planned,)),)))
    scene = _scene(entry, glob, gh).value
    row = next(s for s in scene.slots if s.id == slot.id)
    assert row.state == "booked" and row.booking.pending and row.booking.planting is None
    assert row.booking.crop == "Herb" and row.booking.start == datetime(2026, 8, 1, tzinfo=UTC)
    # another entry's booking is not this greenhouse's
    other = _scene(entry, glob, gh, entry_id="other").value
    assert next(s for s in other.slots if s.id == slot.id).state == "free"


def test_scene_settings_record_is_found_and_unknown_inputs():
    entry, glob, gh, _slots, _things = _world()
    assert scene_settings(entry) is None
    entry.add(SceneSettings(greenhouse_id=gh.id, options={"sun": False}))
    assert scene_settings(entry).options == {"sun": False}
    context = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob)
    assert build_scene(context, "nope", "e1", NOW).status is ResultStatus.UNKNOWN
    assert build_scene(context, gh.id, "e1", datetime(2026, 1, 1)).status is ResultStatus.UNKNOWN  # noqa: DTZ001
    # a spot whose container type is gone: named, never guessed
    entry.add(Spot(name="Lost", container_type_id="ct:gone", greenhouse_id=gh.id))
    scene = build_scene(context, gh.id, "e1", NOW).value
    assert any(m.item == "container_type" and m.id == "ct:gone" and m.reason == "not_found" for m in scene.missing)
