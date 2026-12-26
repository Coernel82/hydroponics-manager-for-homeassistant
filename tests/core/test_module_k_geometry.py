"""Module K (geometry and shading): synthetic 4 m x 6 m greenhouse with hand-computed expectations."""

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces, SunPosition
from custom_components.hydroponics_manager.core.model.common import BodyShape
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.greenhouse import FaceGlazing, Greenhouse, HorizonProfile
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.k_geometry_shading import (
    SiteLocation,
    interpolate_horizon,
    sun_direction,
)
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

NOON = datetime(2026, 6, 21, 12, tzinfo=UTC)
PLAN = ((0.0, 0.0), (6.0, 0.0), (6.0, 4.0), (0.0, 4.0))


class FakeSun:
    """Sun at a fixed position, or a simple daily course (by UTC hour) if ``course`` is set."""

    def __init__(self, azimuth=180.0, elevation=45.0, course=False):
        self.azimuth, self.elevation, self.course = azimuth, elevation, course

    def position(self, when, latitude, longitude, elevation_m):
        if self.course:
            up = 6 <= when.hour < 18
            return Result.valid(SunPosition(self.azimuth, self.elevation if up else -10.0))
        return Result.valid(SunPosition(self.azimuth, self.elevation))


class World:
    def __init__(self, sun=None, compass=0.0, horizon=None):
        self.entry, self.glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
        hz = self.entry.add(HorizonProfile(name="h", points=horizon)) if horizon else None
        self.gh = self.entry.add(
            Greenhouse(
                name="G", floor_plan=PLAN, eave_height=2.0, ridge_height=3.0, compass_angle=compass,
                horizon_profile_id=hz.id if hz else None, glazing={"wall_0": FaceGlazing(), "roof_a": FaceGlazing()},
            )
        )
        self.spot = self.entry.add(Spot(name="S", greenhouse_id=self.gh.id, x=3.0, y=2.0))
        self.slot = self.entry.add(Slot(spot_id=self.spot.id, x=3.0, y=2.0, z=0.5))
        interfaces = Interfaces(sun_position=sun or FakeSun())
        self.module = ALL_MODULES["K"](ModuleContext(repository=self.entry, interfaces=interfaces, global_repository=self.glob))
        self.module.set_location(SiteLocation(50.0, 10.0, 100.0, UTC))

    def obstacle(self, x, y, height, shape=BodyShape.CYLINDER, heading=0.0, **dims):
        ctype = self.glob.add(ContainerType(name="o", body_shape=shape, body_height=height, **dims))
        return self.entry.add(Spot(name="O", greenhouse_id=self.gh.id, container_type_id=ctype.id, x=x, y=y, heading=heading))


def test_sun_direction_and_compass_rotation():
    # x-axis points north: a sun in the south shines towards -x.
    dx, dy, dz = sun_direction(180.0, 45.0, 0.0)
    assert dx == pytest.approx(-(2**-0.5)) and dy == pytest.approx(0.0, abs=1e-12) and dz == pytest.approx(2**-0.5)
    # x-axis points east (90): a sun in the east shines towards +x.
    assert sun_direction(90.0, 45.0, 90.0)[0] == pytest.approx(2**-0.5)
    # x-axis points north: a sun in the east is towards -y (y is left of x, i.e. west).
    assert sun_direction(90.0, 0.0, 0.0)[1] == pytest.approx(-1.0)


def test_interpolate_horizon_is_circular():
    pts = ((90.0, 10.0), (270.0, 30.0))
    assert interpolate_horizon(pts, 180.0) == pytest.approx(20.0)
    assert interpolate_horizon(pts, 0.0) == pytest.approx(20.0)  # between 270 and 90 over north
    assert interpolate_horizon(pts, 90.0) == pytest.approx(10.0)
    assert interpolate_horizon(((0.0, 5.0),), 123.0) == 5.0


def test_open_slot_is_sunlit_and_estimated_with_assumptions():
    w = World()
    r = w.module.sunlit_fraction(w.slot.id, NOON)
    assert r.status is ResultStatus.ESTIMATED and r.value == 1.0
    assert any("frame bars" in a for a in r.assumptions)
    assert any("flat horizon" in a for a in r.assumptions)


def test_night_is_zero():
    w = World(sun=FakeSun(elevation=-5.0))
    assert w.module.sunlit_fraction(w.slot.id, NOON).value == 0.0
    assert w.module.sunlit_fraction("nope", NOON).status is ResultStatus.UNKNOWN


def test_cylinder_shade_hand_computed():
    # Ray from (3,2,0.5) towards -x rising at 45 deg: at the cylinder (x 1.25..1.75) it is at z 1.75..2.25.
    w = World()
    w.obstacle(1.5, 2.0, 2.5, body_diameter=0.5)
    assert w.module.sunlit_fraction(w.slot.id, NOON).value == 0.0
    w2 = World()
    w2.obstacle(1.5, 2.0, 1.5, body_diameter=0.5)  # top at 1.5 < 1.75: the ray passes over it
    assert w2.module.sunlit_fraction(w2.slot.id, NOON).value == 1.0
    w3 = World()
    w3.obstacle(1.5, 3.5, 2.5, body_diameter=0.5)  # beside the ray (y 3.25..3.75 vs ray y=2)
    assert w3.module.sunlit_fraction(w3.slot.id, NOON).value == 1.0
    w4 = World()
    w4.obstacle(4.5, 2.0, 2.5, body_diameter=0.5)  # behind the slot (the sun side is -x)
    assert w4.module.sunlit_fraction(w4.slot.id, NOON).value == 1.0


def test_box_shade_and_heading():
    # Box 1.0 (length) x 0.2 (width) at (1.5, 2), height 2.5: the ray at y=2 passes through it for both headings.
    for heading in (0.0, 90.0):
        w = World()
        w.obstacle(1.5, 2.0, 2.5, shape=BodyShape.BOX, heading=heading, body_length=1.0, body_width=0.2)
        assert w.module.sunlit_fraction(w.slot.id, NOON).value == 0.0
    # Centre y=2.9: heading 90 puts the length along y (y 2.4..3.4), heading 0 the width (y 2.8..3.0): both miss y=2.
    for heading in (0.0, 90.0):
        w = World()
        w.obstacle(1.5, 2.9, 2.5, shape=BodyShape.BOX, heading=heading, body_length=1.0, body_width=0.2)
        assert w.module.sunlit_fraction(w.slot.id, NOON).value == 1.0
    # Centre y=2.4, heading 90: length along y spans 1.9..2.9 and hits y=2; heading 0 spans 2.3..2.5 and misses.
    w = World()
    w.obstacle(1.5, 2.4, 2.5, shape=BodyShape.BOX, heading=90.0, body_length=1.0, body_width=0.2)
    assert w.module.sunlit_fraction(w.slot.id, NOON).value == 0.0
    w = World()
    w.obstacle(1.5, 2.4, 2.5, shape=BodyShape.BOX, heading=0.0, body_length=1.0, body_width=0.2)
    assert w.module.sunlit_fraction(w.slot.id, NOON).value == 1.0


def test_compass_angle_rotates_the_scene():
    # x-axis points east; the sun in the east shines towards +x, so the obstacle must sit at larger x.
    w = World(sun=FakeSun(azimuth=90.0), compass=90.0)
    w.obstacle(4.5, 2.0, 2.5, body_diameter=0.5)
    assert w.module.sunlit_fraction(w.slot.id, NOON).value == 0.0
    w2 = World(sun=FakeSun(azimuth=90.0), compass=90.0)
    w2.obstacle(1.5, 2.0, 2.5, body_diameter=0.5)
    assert w2.module.sunlit_fraction(w2.slot.id, NOON).value == 1.0


def test_unsized_obstacle_is_named_in_assumptions():
    w = World()
    other = w.entry.add(Spot(name="bare", greenhouse_id=w.gh.id, x=1.5, y=2.0))
    r = w.module.sunlit_fraction(w.slot.id, NOON)
    assert r.value == 1.0 and any(other.id in a for a in r.assumptions)


def test_horizon_profile_blocks_low_sun():
    horizon = ((0.0, 0.0), (180.0, 30.0))  # south horizon 30 deg
    low = World(sun=FakeSun(elevation=25.0), horizon=horizon)
    assert low.module.sunlit_fraction(low.slot.id, NOON).value == 0.0
    high = World(sun=FakeSun(elevation=45.0), horizon=horizon)
    assert high.module.sunlit_fraction(high.slot.id, NOON).value == 1.0


def test_slot_facing_away_is_self_shaded():
    w = World()
    w.slot.azimuth = 0.0  # faces north, the sun is in the south
    assert w.module.sunlit_fraction(w.slot.id, NOON).value == 0.0
    w.slot.azimuth = 180.0
    assert w.module.sunlit_fraction(w.slot.id, NOON).value == 1.0


def test_missing_input_is_unknown_and_named():
    w = World()
    w.gh.ridge_height = None
    r = w.module.sunlit_fraction(w.slot.id, NOON)
    assert r.status is ResultStatus.UNKNOWN and "ridge_height" in r.causes[0]
    w = World()
    w.module.set_location(None)
    r = w.module.sunlit_fraction(w.slot.id, NOON)
    assert r.status is ResultStatus.UNKNOWN and "location" in r.causes[0]
    w = World()
    w.slot.z = None
    assert "slot z" in w.module.sunlit_fraction(w.slot.id, NOON).causes[0]


def test_dummy_sun_source_gives_unknown_not_shade_free():
    w = World()
    w.module.context.interfaces.sun_position = Interfaces().sun_position
    r = w.module.sunlit_fraction(w.slot.id, NOON)
    assert r.status is ResultStatus.UNKNOWN and r.value is None


def test_slot_outside_shell_is_contradictory():
    w = World()
    w.slot.x = 9.0
    assert w.module.sunlit_fraction(w.slot.id, NOON).status is ResultStatus.CONTRADICTORY


def test_calculator_interface():
    w = World()
    calc = w.module.shading_calculator()
    assert calc.sunlit_fraction(w.gh.id, w.slot.id, NOON).value == 1.0
    assert calc.sunlit_fraction("other", w.slot.id, NOON).status is ResultStatus.UNKNOWN


def test_daily_curve_open_and_shaded():
    w = World(sun=FakeSun(course=True))
    r = w.module.relative_daily_sunlight(w.slot.id, date(2026, 6, 21))
    assert r.status is ResultStatus.ESTIMATED
    assert r.value.daily_fraction == 1.0 and len(r.value.curve) == 96
    assert sum(1 for _, f in r.value.curve if f == 1.0) == 48  # 12 h of daylight in 15 min steps
    w2 = World(sun=FakeSun(course=True))
    w2.obstacle(1.5, 2.0, 2.5, body_diameter=0.5)
    assert w2.module.relative_daily_sunlight(w2.slot.id, date(2026, 6, 21)).value.daily_fraction == 0.0


def test_daily_polar_night_is_unknown_and_uses_local_day():
    w = World(sun=FakeSun(elevation=-5.0))
    assert w.module.relative_daily_sunlight(w.slot.id, date(2026, 12, 21)).status is ResultStatus.UNKNOWN
    tz = timezone(timedelta(hours=2))
    w = World(sun=FakeSun(course=True))
    w.module.set_location(SiteLocation(50.0, 10.0, 100.0, tz))
    r = w.module.relative_daily_sunlight(w.slot.id, date(2026, 6, 21))
    assert r.value.curve[0][0] == datetime(2026, 6, 21, 0, tzinfo=tz)


def test_glazing_shading():
    w = World(sun=FakeSun(elevation=25.0), horizon=((0.0, 0.0), (180.0, 30.0)))
    r = w.module.glazing_shading(w.gh.id, NOON)
    assert r.value.sunlit_fraction_by_surface == {"wall_0": 0.0, "roof_a": 0.0}
    w = World(sun=FakeSun(elevation=45.0), horizon=((0.0, 0.0), (180.0, 30.0)))
    assert w.module.glazing_shading(w.gh.id, NOON).value.sunlit_fraction_by_surface == {"wall_0": 1.0, "roof_a": 1.0}
    w.gh.glazing = {}
    assert w.module.glazing_shading(w.gh.id, NOON).status is ResultStatus.UNKNOWN
    assert w.module.glazing_shading("nope", NOON).status is ResultStatus.UNKNOWN


def test_real_noaa_sun_source_works_with_module_k():
    from custom_components.hydroponics_manager.core.sun import NoaaSunPosition

    w = World(sun=NoaaSunPosition())  # site: 50 N, 10 E
    night = w.module.sunlit_fraction(w.slot.id, datetime(2026, 6, 21, 0, tzinfo=UTC))
    assert night.value == 0.0
    noon = w.module.sunlit_fraction(w.slot.id, datetime(2026, 6, 21, 11, 20, tzinfo=UTC))
    assert noon.value is not None and 0.0 < noon.value <= 1.0
