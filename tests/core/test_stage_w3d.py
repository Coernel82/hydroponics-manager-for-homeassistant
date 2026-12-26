"""Stage W3-D: greenhouse envelope (surfaces, floor after EN ISO 13370, H = H_T + H_V), module K transmission, calibration."""

import math
from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core.envelope import (
    compute_envelope,
    exit_surface,
    floor_result,
    greenhouse_volume,
    floor_preset_build_up,
    surface_geometry,
    surface_transmissions,
    u_slab_on_ground,
)
from custom_components.hydroponics_manager.core.envelope_calibration import calibrate
from custom_components.hydroponics_manager.core.envelope_catalogue import (
    INFILTRATION_CLASSES,
    MATERIALS,
    SOLID_WALL,
    TWIN_WALL_UNKNOWN,
    WIND_COEFFICIENT,
)
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import SeriesPoint
from custom_components.hydroponics_manager.core.model.greenhouse import FaceGlazing, FloorBuildUp, FloorLayer, Greenhouse
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.status import ResultStatus

PLAN = ((0.0, 0.0), (4.1, 0.0), (4.1, 3.1), (0.0, 3.1))
FACES = ("wall_0", "roof_0", "wall_1", "wall_2", "roof_2", "wall_3")


def _house(**changes):
    base = {"name": "GH", "floor_plan": PLAN, "eave_height": 2.0, "ridge_height": 2.6, "compass_angle": 126.0}
    return Greenhouse(**{**base, **changes})


def _full(material="pc_twin_16", **changes):
    glazing = {k: FaceGlazing(material=material) for k in FACES}
    return _house(**{"glazing": glazing, "floor": floor_preset_build_up("very_well_insulated"), "infiltration_class": "tight", **changes})


# -- catalogue -----------------------------------------------------------------------------------------------------


def test_catalogue_values_are_sourced_or_unknown():
    for m in MATERIALS.values():
        if m.key == TWIN_WALL_UNKNOWN:
            assert m.light_transmission is None and m.u_value is None
            continue
        assert m.source.startswith("https://") or m.evidence == "physics", m.key
        assert m.evidence in ("read_original", "physics"), m.key
        assert m.light_transmission is None or 0 <= m.light_transmission <= 1
    assert MATERIALS[SOLID_WALL].u_value is None and MATERIALS[SOLID_WALL].light_transmission == 0.0
    assert {k for k in MATERIALS if k.startswith("pc_twin_")} == {f"pc_twin_{t}" for t in (4, 6, 8, 10, 16)}
    assert (MATERIALS["pc_twin_10"].light_transmission, MATERIALS["pc_twin_10"].u_value) == (0.79, 2.9)
    assert WIND_COEFFICIENT.value is None  # no sourced coefficient


def test_extended_glazing_catalogue_values():
    expected = {  # key: (tau, U vertical, g or None)
        "polyclear_10_4wall": (0.68, 2.5, 0.65), "skylux_top_x5_16": (0.64, 2.0, 0.61), "skylux_top_x6_16": (0.62, 1.9, 0.61),
        "skylux_top_x6_25": (0.61, 1.5, 0.61), "skylux_top_x6_32": (0.60, 1.4, 0.61),
        "pc_triple_8": (0.76, 3.0, None), "pc_triple_10": (0.76, 2.7, None),
        "pc_xlite_16": (0.60, 2.1, 0.61), "pc_xlite_20": (0.60, 1.85, 0.65), "pc_xlite_25": (0.60, 1.7, 0.65),
        "pc_xlite_32": (0.58, 1.6, 0.66), "pc_xlite_35": (0.57, 1.5, 0.59),
        "pc_7wall_16": (0.64, 1.75, None), "pc_7wall_20": (0.62, 1.55, None), "pc_7wall_25": (0.60, 1.39, None),
        "makrolon_2_10": (0.80, 3.0, 0.75), "makrolon_5x_16": (0.70, 2.0, 0.62),
        "toughened_glass_4": (0.90, 5.8, 0.87), "float_glass_3": (0.91, 5.8, 0.89), "float_glass_6": (0.90, 5.7, 0.87),
    }  # fmt: skip
    for key, (tau, u, g) in expected.items():
        m = MATERIALS[key]
        assert (m.light_transmission, m.u_value, m.g_value) == (tau, u, g), key
        assert m.evidence == "read_original" and m.source.startswith("https://") and m.note, key
        assert bool(m.g_basis) == (g is not None), key  # no g, no g basis
    assert MATERIALS["makrolon_2_10"].kind == "twin_wall" and "3,3" in MATERIALS["makrolon_2_10"].note
    assert MATERIALS["toughened_glass_4"].kind == "glass" and MATERIALS["toughened_glass_4"].u_basis == "DIN EN 673 ('Ug-Wert')"
    assert "Makrolon-multi-UV-3-16-20" in MATERIALS["polyclear_16"].note
    for key, u in (("pe_film_double", 4.0), ("pe_film_double_ir", 2.8)):
        film = MATERIALS[key]
        assert film.kind == "film" and film.light_transmission is None and film.g_value is None and film.u_value == u, key
        assert "ASAE" in film.u_basis and "no source" in film.note, key
    # a face without a known transmission stays unknown (no invented value, no crash)
    result = compute_envelope(_full("pe_film_double"))
    assert result.value.light_transmission_mean is None and result.value.glazed_area_m2 is not None


def test_infiltration_classes_follow_ep406_rows():
    assert [(c.low, c.high) for c in INFILTRATION_CLASSES.values()] == [(0.5, 1.0), (0.75, 1.5), (1.0, 2.0), (2.0, 4.0), (4.0, None)]


# -- surfaces ------------------------------------------------------------------------------------------------------


def test_surfaces_of_the_owners_gable():
    geometry, missing = surface_geometry(_house())
    assert missing == []
    by_key = {s.key: s for s in geometry}
    assert list(by_key) == list(FACES)
    assert by_key["wall_0"].area_m2 == pytest.approx(4.1 * 2.0)
    assert by_key["wall_1"].area_m2 == pytest.approx(3.1 * 2.0 + 0.5 * 3.1 * 0.6)  # gable end with its triangle
    assert by_key["roof_0"].area_m2 == pytest.approx(4.1 * math.hypot(1.55, 0.6))
    assert by_key["roof_0"].tilt_deg == pytest.approx(math.degrees(math.atan2(0.6, 1.55)))
    assert greenhouse_volume(_house()) == pytest.approx(4.1 * 3.1 * 2.0 + 0.5 * 4.1 * 3.1 * 0.6)


def test_surfaces_clockwise_plan_and_compass_of_the_walls():
    clockwise = _house(floor_plan=tuple(reversed(PLAN)))
    walls = {s.key: s for s in surface_geometry(clockwise)[0] if s.kind == "wall"}
    assert len(walls) == 4 and all(abs(math.hypot(*s.normal[:2]) - 1) < 1e-9 for s in walls.values())
    env = compute_envelope(_house()).value
    azimuth = {s.key: s.azimuth_deg for s in env.surfaces if s.kind == "wall"}
    assert azimuth["wall_0"] == pytest.approx(216.0)  # outward -y, x-axis at compass 126
    assert azimuth["wall_2"] == pytest.approx(36.0)


def test_non_rectangular_plan_has_walls_but_no_roof():
    house = _house(floor_plan=((0, 0), (4, 0), (4, 3), (2, 4), (0, 3)))
    geometry, missing = surface_geometry(house)
    assert all(s.kind == "wall" for s in geometry) and ("roof", "not_rectangular") in missing
    assert greenhouse_volume(house) is None


def test_without_eave_nothing_is_derived():
    geometry, missing = surface_geometry(_house(eave_height=None))
    assert geometry == [] and ("eave_height", "not_set") in missing


# -- floor (EN ISO 13370) ------------------------------------------------------------------------------------------


def test_iso13370_against_the_owners_planning_numbers():
    area, perimeter = 4.134 * 3.144, 2 * (4.134 + 3.144)
    u, b = u_slab_on_ground(3.96, area, perimeter, 2.0, 0.10)
    assert u == pytest.approx(0.216, abs=0.0005)
    assert b == pytest.approx(area / (0.5 * perimeter))
    floor = floor_result(_house(), floor_preset_build_up("very_well_insulated"))
    assert floor.r_below_heating_plane == pytest.approx(3.96, abs=0.01)
    assert floor.u_below_heating_plane == pytest.approx(0.216, abs=0.0005)
    assert floor.r_total == pytest.approx(4.05, abs=0.01)
    assert floor.u_whole == pytest.approx(0.212, abs=0.0005)
    assert floor.area_m2 == pytest.approx(13.0, abs=0.01)
    assert [r.counted for r in floor.layers].count(False) == 2  # gravel and the PE film
    assert any("not counted" in a for a in floor.assumptions)
    assert floor.ground_conductivity_origin == "standard"


def test_iso13370_other_branch_and_own_ground():
    u, b = u_slab_on_ground(0.0, 100.0, 40.0, 2.0, 0.1)  # d_t < B'
    d_t = 0.1 + 2.0 * (0.17 + 0.04)
    assert u == pytest.approx(2 * 2.0 / (math.pi * b + d_t) * math.log(math.pi * b / d_t + 1))
    floor = floor_result(_house(), FloorBuildUp(layers=(FloorLayer(name="a", thickness_mm=100, conductivity=0.05),), wall_thickness_m=0.1, ground_conductivity=1.5))
    assert floor.ground_conductivity_origin == "own" and floor.u_whole is not None
    assert floor.r_below_heating_plane is None  # no heated layer
    no_wall = floor_result(_house(), FloorBuildUp(layers=(FloorLayer(name="a", thickness_mm=100, conductivity=0.05),)))
    assert no_wall.u_whole is None  # w is not set: never a replacement


def test_floor_validation():
    with pytest.raises(ValidationFailed):
        FloorBuildUp(layers=(FloorLayer(name="a", thickness_mm=10),), heated_layer_index=3).validate()
    with pytest.raises(ValidationFailed):
        _house(floor=FloorBuildUp(layers=(FloorLayer(name="a", thickness_mm=-1),))).validate()
    with pytest.raises(ValidationFailed):
        _house(infiltration_class="drafty").validate()
    with pytest.raises(ValidationFailed):
        _house(glazing={"wall_0": FaceGlazing(material="unobtainium")}).validate()
    with pytest.raises(ValidationFailed):
        _house(glazing={"wall_0": FaceGlazing(light_transmission=1.2)}).validate()
    _full().validate()


# -- totals --------------------------------------------------------------------------------------------------------


def test_full_envelope_gives_a_range():
    result = compute_envelope(_full())
    env = result.value
    assert result.status is ResultStatus.ESTIMATED
    areas = sum(s.area_m2 for s in env.surfaces if s.kind != "floor")
    floor_ua = next(s.ua_w_per_k for s in env.surfaces if s.kind == "floor")
    assert env.h_t == pytest.approx(areas * 2.8 + floor_ua)
    volume = greenhouse_volume(_house())
    assert (env.h_v.low, env.h_v.high) == pytest.approx((0.34 * volume * 0.75, 0.34 * volume * 1.5))
    assert (env.h_total.low, env.h_total.high) == pytest.approx((env.h_t + env.h_v.low, env.h_t + env.h_v.high))
    assert env.h_used == env.h_total and env.h_used_origin == "envelope"
    assert env.light_transmission_mean == pytest.approx(0.77)
    assert any("EP406.4" in a for a in result.assumptions)


def test_unknown_material_and_missing_parts_make_h_unknown():
    result = compute_envelope(_full(material=TWIN_WALL_UNKNOWN))
    assert result.status is ResultStatus.UNKNOWN and result.value.h_t is None and result.value.h_total is None
    assert all(s.missing == "u_unknown" for s in result.value.surfaces if s.kind != "floor")
    bare = compute_envelope(_house()).value
    assert ("floor", "floor_not_set") in bare.missing and ("infiltration_class", "not_set") in bare.missing
    assert {s.missing for s in bare.surfaces if s.kind != "floor"} == {"not_set"}


def test_solid_wall_needs_its_own_u_and_own_values_win():
    house = _full()
    house.glazing["wall_2"] = FaceGlazing(material=SOLID_WALL)
    env = compute_envelope(house).value
    row = next(s for s in env.surfaces if s.key == "wall_2")
    assert row.missing == "u_value_missing" and env.h_t is None
    house.glazing["wall_2"] = FaceGlazing(material=SOLID_WALL, u_value=0.3)
    house.glazing["wall_0"] = FaceGlazing(material="pc_twin_16", light_transmission=0.7)
    env = compute_envelope(house).value
    row = next(s for s in env.surfaces if s.key == "wall_2")
    assert (row.u_value, row.u_origin, row.light_transmission) == (0.3, "own", 0.0)
    assert next(s for s in env.surfaces if s.key == "wall_0").light_origin == "own"
    assert env.h_t is not None


def test_open_class_own_n0_wind_and_own_h():
    env = compute_envelope(_full(infiltration_class="visible_gaps")).value
    assert env.h_v.high is None and env.h_total.high is None and env.h_total.low is not None
    own = compute_envelope(_full(infiltration_n0=0.6, infiltration_wind_coefficient=0.1), wind_speed_m_s=3.0, wind_source="sensor").value
    k = 0.34 * own.volume_m3
    assert (own.h_v.low, own.h_v.high) == pytest.approx((k * 0.9, k * 0.9))
    assert own.infiltration.origin == "own" and own.infiltration.wind_source == "sensor"
    no_wind = compute_envelope(_full(infiltration_n0=0.6, infiltration_wind_coefficient=0.1)).value
    assert no_wind.h_v.low == pytest.approx(k * 0.6) and no_wind.h_v.high is None  # c * v >= 0, v unknown
    user = compute_envelope(_full(heat_loss_coefficient=99.0)).value
    assert (user.h_used.low, user.h_used_origin) == (99.0, "user")


def test_greenhouse_round_trip_and_older_dict():
    house = _full(infiltration_n0=0.5, effective_heat_capacity_wh_per_k=400.0)
    back = from_dict(Greenhouse, to_dict(house))
    assert back == house
    old = to_dict(_house())
    for key in ("floor", "infiltration_class", "infiltration_n0", "infiltration_wind_coefficient", "effective_heat_capacity_wh_per_k"):
        old.pop(key)
    assert from_dict(Greenhouse, old).floor is None


# -- module K exit surface -----------------------------------------------------------------------------------------


def test_exit_surface_and_transmissions():
    house = _full()
    assert exit_surface(house, (2.0, 1.0, 1.0), (0.0, 0.0, 1.0)) == "roof_0"
    assert exit_surface(house, (2.0, 2.0, 1.0), (0.0, 0.0, 1.0)) == "roof_2"
    assert exit_surface(house, (2.0, 1.5, 1.0), (0.0, -1.0, 0.1)) == "wall_0"
    assert exit_surface(house, (2.0, 1.5, 1.0), (1.0, 0.0, 0.1)) == "wall_1"
    assert exit_surface(house, (2.0, 1.5, 1.0), (-1.0, 0.0, 0.1)) == "wall_3"
    assert set(surface_transmissions(house).values()) == {0.77}
    assert exit_surface(_house(floor_plan=((0, 0), (4, 0), (4, 3), (2, 4), (0, 3))), (2, 1, 1), (0, 0, 1)) is None


# -- calibration ---------------------------------------------------------------------------------------------------

START = datetime(2026, 10, 1, 12, tzinfo=UTC)
WINDS = (0.5, 1.0, 2.0, 3.0, 4.0, 5.0, 1.5, 2.5)


def _is_dark(t):
    return 6 * 60 <= ((t - START).total_seconds() / 60) % 1440 < 18 * 60


def _nights(capacity=500.0, h0=120.0, per_wind=10.0, heating_on_night=None):
    inside, outside, wind, heat = [], [], [], []
    for d, v in enumerate(WINDS):
        t0 = START + timedelta(days=d)
        temp = 20.0
        for m in range(0, 1440, 5):
            t = t0 + timedelta(minutes=m)
            tout = 5 + 2 * math.sin(m / 300)
            on = d == heating_on_night
            if 360 <= m < 1080 and not on:
                temp += -(h0 + per_wind * v) / capacity * (temp - tout) * (5 / 60)
            elif not 360 <= m < 1080:
                temp = 20.0
            inside.append(SeriesPoint(t, round(temp, 2)))
            outside.append(SeriesPoint(t, tout))
            wind.append(SeriesPoint(t, v))
            heat.append(SeriesPoint(t, 1.0 if on else 0.0))
    return inside, outside, wind, heat


def _run(**kwargs):
    inside, outside, wind, heat = _nights(heating_on_night=kwargs.pop("heating_on_night", None))
    args = {"wind": wind, "heating": heat}
    args.update(kwargs)
    return calibrate(inside, outside, START, START + timedelta(days=len(WINDS)), is_dark=_is_dark, zone=UTC, **args)


def test_calibration_fits_decay_and_wind():
    result = _run(h_t=100.0, volume_m3=29.2, heat_capacity_wh_per_k=500.0)
    cal = result.value
    assert result.status is ResultStatus.ESTIMATED and cal.nights_used == 8
    assert cal.fit.wind_used and cal.fit.r2 > 0.99
    assert cal.fit.a_per_h == pytest.approx(120 / 500, rel=0.03)
    assert cal.fit.b_per_h_per_m_s == pytest.approx(10 / 500, rel=0.05)
    assert cal.h_eff_w_per_k == pytest.approx(120, rel=0.03) and cal.h_eff_se is not None
    air = 0.34 * 29.2
    assert cal.n0_per_h == pytest.approx((120 - 100) / air, rel=0.15)
    assert cal.wind_coefficient == pytest.approx(10 / air, rel=0.05)
    assert all(n.heating == "off" and n.r2 > 0.99 for n in cal.nights)


def test_calibration_without_capacity_or_heating_sensor_stays_unknown():
    no_c = _run(h_t=100.0, volume_m3=29.2)
    assert no_c.status is ResultStatus.UNKNOWN and no_c.value.fit is not None and no_c.value.h_eff_w_per_k is None
    assert any("heat capacity" in c for c in no_c.causes)
    no_heat = _run(heating=None, heat_capacity_wh_per_k=500.0)
    assert no_heat.status is ResultStatus.UNKNOWN and no_heat.value.nights_used == 0
    assert {n.reason for n in no_heat.value.nights} == {"heating_unknown"}
    included = _run(heating=None, heat_capacity_wh_per_k=500.0, include_unknown_heating=True)
    assert included.value.nights_used == 8 and any("unknown heating" in a for a in included.assumptions)


def test_calibration_excludes_heated_nights_and_works_without_wind():
    heated = _run(heating_on_night=2, heat_capacity_wh_per_k=500.0)
    reasons = {n.night: n.reason for n in heated.value.nights}
    assert list(reasons.values()).count("heating_on") == 1 and heated.value.nights_used == 7
    no_wind = _run(wind=None, heat_capacity_wh_per_k=500.0)
    assert not no_wind.value.fit.wind_used and no_wind.value.fit.b_per_h_per_m_s is None
    assert no_wind.value.wind_coefficient is None and no_wind.value.fit.a_se is not None


def test_calibration_with_too_few_nights():
    inside, outside, wind, heat = _nights()
    result = calibrate(inside, outside, START, START + timedelta(days=2), is_dark=_is_dark, zone=UTC, wind=wind, heating=heat, heat_capacity_wh_per_k=500.0)
    assert result.status is ResultStatus.UNKNOWN and result.value.fit is None
    assert any("usable nights" in c for c in result.causes)


def test_module_k_daily_transmitted_value():
    """The weighted and transmitted daily values of module K for a slot in the full envelope."""
    from custom_components.hydroponics_manager.core.interfaces import Interfaces
    from custom_components.hydroponics_manager.core.model.container import Slot, Spot
    from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
    from custom_components.hydroponics_manager.core.modules.k_geometry_shading import SiteLocation
    from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, Repository
    from custom_components.hydroponics_manager.core.sun import NoaaSunPosition

    repo = Repository(ENTRY_KINDS)
    house = repo.add(_full())
    spot = repo.add(Spot(name="s", greenhouse_id=house.id, x=2.0, y=1.5))
    slot = repo.add(Slot(spot_id=spot.id, x=2.0, y=1.5, z=0.5))
    module = ALL_MODULES["K"](ModuleContext(repository=repo, interfaces=Interfaces(sun_position=NoaaSunPosition())))
    module.set_location(SiteLocation(52.0, 9.0, 100.0, UTC))
    result = module.relative_daily_sunlight(slot.id, date(2026, 6, 21))
    value = result.value
    assert value.weighted_fraction == pytest.approx(1.0)  # nothing shades the slot
    assert value.transmitted_fraction == pytest.approx(0.77)
    assert sum(value.surface_shares.values()) == pytest.approx(1.0)
    house.glazing["wall_0"] = FaceGlazing(material=TWIN_WALL_UNKNOWN)
    house.glazing["roof_0"] = FaceGlazing(material=TWIN_WALL_UNKNOWN)
    unknown = module.relative_daily_sunlight(slot.id, date(2026, 6, 21))
    assert unknown.value.transmitted_fraction is None and any("light transmission unknown" in a for a in unknown.assumptions)
    assert unknown.value.daily_fraction == value.daily_fraction  # the geometric value is unchanged


def test_polyclear_16_and_floor_preset_alias():
    from custom_components.hydroponics_manager.core.envelope_catalogue import FLOOR_PRESET_ALIASES, MATERIALS
    from custom_components.hydroponics_manager.core.model.greenhouse import FloorBuildUp, FloorLayer

    m = MATERIALS["polyclear_16"]
    assert (m.kind, m.light_transmission, m.u_value) == ("twin_wall", 0.74, 2.2)
    assert FLOOR_PRESET_ALIASES == {"owner_plan": "very_well_insulated"}
    floor = floor_preset_build_up("owner_plan")
    assert floor.origin == "very_well_insulated" and all(layer.name_key for layer in floor.layers)
    assert FloorBuildUp(origin="owner_plan").origin == "very_well_insulated"
    assert FloorLayer(name="x", origin="owner_plan").origin == "very_well_insulated"
    result = compute_envelope(_full("polyclear_16"))
    assert result.value.light_transmission_mean == pytest.approx(0.74)
