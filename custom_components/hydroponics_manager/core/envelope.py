"""Greenhouse envelope: surfaces, floor after EN ISO 13370 and the heat loss H = H_T + H_V (stage W3-D). Pure Python.

Surfaces follow developer decision 2: ``wall_<i>`` for the floor-plan edge i (corner i -> i+1), ``roof_<i>`` for the
roof face above eave edge i, plus ``floor``. Roof faces exist only for the assumed gable of ``core.roof`` (rectangular
plan, ridge along the longer side); a gable-end wall includes its triangle up to the ridge.

* H_T = sum U_i A_i over walls and roof faces (own U wins over the catalogue) + U_floor A_floor.
* Floor: EN ISO 13370, slab on ground, simplified as in the maintainer's planning script: B' = A / (0.5 P),
  d_t = w + lambda (R_si + R_f + R_se); d_t < B': U = 2 lambda / (pi B' + d_t) ln(pi B' / d_t + 1), else
  U = lambda / (0.457 B' + d_t). The edge insulation is not credited (named in the assumptions).
* H_V = 0.34 Wh/(m3 K) * n * V (EN 12831); n from the infiltration class (a range, ANSI/ASAE EP406.4) or the user's own
  n(v) = n0 + c * v. The wind term needs c, which has no sourced value (it stays unknown unless the user sets it).
* V = plan area * eave height + the gable prism.

Missing input never gets a replacement: the part is ``None`` and named in ``missing``; the totals are then unknown.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .envelope_catalogue import (
    AIR_HEAT_CAPACITY,
    INSULATION_CONDUCTIVITY_MAX,
    LAYER_HEAT_CAPACITY,
    GROUND_CONDUCTIVITY_UNKNOWN_SOIL,
    INFILTRATION_CLASSES,
    MATERIALS,
    FLOOR_PRESET_ALIASES,
    FLOOR_PRESETS,
    R_SE,
    R_SI_DOWN,
    SOLID_WALL,
)
from .model.greenhouse import FaceGlazing, FloorBuildUp, FloorLayer, GlazedArea, Greenhouse
from .roof import gable_roof
from .status import Result, ResultStatus
from .texts import note

__all__ = [
    "Envelope",
    "HeatCapacity",
    "HeatCapacityRow",
    "SolarFaceRow",
    "heat_capacity_estimate",
    "solar_face_rows",
    "EnvelopeSurface",
    "FloorResult",
    "Range",
    "SurfaceGeometry",
    "compute_envelope",
    "exit_surface",
    "floor_result",
    "greenhouse_volume",
    "infiltration_rows",
    "material_rows",
    "floor_preset_build_up",
    "face_extents",
    "surface_geometry",
    "surface_transmissions",
    "u_slab_on_ground",
]

_EPS = 1e-9
ENVELOPE_ASSUMPTIONS = (
    note("envelope.steady_state_heat_loss_h"),
    note("envelope.u_values_walls_roof_manufacturer"),
)


@dataclass(frozen=True, slots=True)
class Range:
    """A value range; ``low == high`` for a single value, ``None`` = that bound is unknown."""

    low: float | None
    high: float | None


@dataclass(frozen=True, slots=True)
class SurfaceGeometry:
    """One plane of the shell in greenhouse coordinates (m); ``normal`` points outwards (unit vector)."""

    key: str
    kind: str  # wall | roof
    edge: int
    area_m2: float
    tilt_deg: float  # 90 = vertical
    normal: tuple[float, float, float]
    point: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class EnvelopeSurface:
    key: str
    kind: str  # wall | roof | floor
    edge: int | None
    area_m2: float | None
    tilt_deg: float | None
    azimuth_deg: float | None  # compass direction of the outward normal (walls and roof faces)
    material: str | None
    material_kind: str | None
    light_transmission: float | None
    light_origin: str | None  # own | catalogue | None
    u_value: float | None
    u_origin: str | None  # own | catalogue | floor_iso13370 | None
    ua_w_per_k: float | None
    missing: str | None  # not_set | u_value_missing | light_unknown | floor_not_set | ... or None
    glazed_areas: tuple[GlazedArea, ...] = ()  # stage P4R: glazed rectangles inside the face (empty = not set)


@dataclass(frozen=True, slots=True)
class FloorLayerRow:
    name: str
    name_key: str
    thickness_mm: float | None
    conductivity: float | None
    r_value: float | None  # as entered
    resistance: float | None  # used, m2 K/W
    counted: bool
    below_heating_plane: bool
    origin: str


@dataclass(frozen=True, slots=True)
class FloorResult:
    layers: tuple[FloorLayerRow, ...]
    area_m2: float | None
    perimeter_m: float | None
    characteristic_dimension_m: float | None
    ground_conductivity: float | None
    ground_conductivity_origin: str  # own | standard
    wall_thickness_m: float | None
    r_total: float | None
    u_whole: float | None
    r_below_heating_plane: float | None
    u_below_heating_plane: float | None
    origin: str
    assumptions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Infiltration:
    infiltration_class: str | None
    origin: str | None  # class | own | None
    air_changes: Range | None  # 1/h
    source_row: str | None
    source: str | None
    n0: float | None
    wind_coefficient: float | None
    wind_speed_m_s: float | None
    wind_source: str  # sensor | weather_entity | given | none


@dataclass(frozen=True, slots=True)
class Envelope:
    surfaces: tuple[EnvelopeSurface, ...]
    floor: FloorResult | None
    volume_m3: float | None
    infiltration: Infiltration
    h_t: float | None  # W/K
    h_v: Range | None  # W/K
    h_total: Range | None  # W/K
    h_user: float | None  # Greenhouse.heat_loss_coefficient
    h_used: Range | None
    h_used_origin: str | None  # user | envelope | None
    glazed_area_m2: float | None
    light_transmission_mean: float | None  # area-weighted over walls and roof faces
    missing: tuple[tuple[str, str], ...] = field(default_factory=tuple)  # (item, reason)


# -- geometry ------------------------------------------------------------------------------------------------------


def _plan_area(plan: tuple[tuple[float, float], ...]) -> float:
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(plan, (*plan[1:], plan[0]), strict=True)) / 2


def _perimeter(plan: tuple[tuple[float, float], ...]) -> float:
    return sum(math.dist(a, b) for a, b in zip(plan, (*plan[1:], plan[0]), strict=True))


def _compass(greenhouse: Greenhouse, nx: float, ny: float) -> float:
    """Compass azimuth of a plan direction (``compass_angle - plan angle``, see module K)."""
    return (greenhouse.compass_angle - math.degrees(math.atan2(ny, nx))) % 360.0


#: The text of a ``missing`` reason code (the code itself stays in ``missing`` for the panel).
_MISSING_REASON_TEXTS = {
    "not_set": "envelope.missing_not_set",
    "u_value_missing": "envelope.missing_u_value_missing",
    "u_unknown": "envelope.missing_u_unknown",
    "not_rectangular": "envelope.missing_not_rectangular",
    "floor_not_set": "envelope.missing_floor_not_set",
    "floor_incomplete": "envelope.missing_floor_incomplete",
    "not_derivable": "envelope.missing_not_derivable",
    "light_unknown": "envelope.missing_light_unknown",
}


def face_extents(greenhouse: Greenhouse) -> dict[str, tuple[float, float]]:
    """Width (along the plan edge) and greatest height (up the wall, or up the slope of a roof face) of every face, in m.

    The frame of ``GlazedArea``: a gable-end wall counts up to the ridge. Empty when the faces cannot be derived.
    """
    plan = greenhouse.floor_plan
    geometry, _ = surface_geometry(greenhouse)
    eave = greenhouse.eave_height
    if not geometry or eave is None:
        return {}
    ridge = greenhouse.ridge_height
    gable = gable_roof(greenhouse) if ridge is not None else None
    rise = (ridge - eave) if ridge is not None else 0.0
    extents: dict[str, tuple[float, float]] = {}
    for face in geometry:
        (x1, y1), (x2, y2) = plan[face.edge], plan[(face.edge + 1) % len(plan)]
        length = math.hypot(x2 - x1, y2 - y1)
        if face.kind == "wall":
            is_eave = gable is not None and (abs(y2 - y1) < _EPS if gable.ridge_axis == "x" else abs(x2 - x1) < _EPS)
            extents[face.key] = (length, eave + (rise if gable is not None and not is_eave else 0.0))
        elif gable is not None:
            half = (gable.depth if gable.ridge_axis == "x" else gable.width) / 2
            extents[face.key] = (length, math.hypot(half, rise))
    return extents


def surface_geometry(greenhouse: Greenhouse) -> tuple[list[SurfaceGeometry], list[tuple[str, str]]]:
    """Walls per plan edge and the gable's roof faces; the second list names what cannot be derived."""
    plan = greenhouse.floor_plan
    missing: list[tuple[str, str]] = []
    if len(plan) < 3:  # noqa: PLR2004
        return [], [("floor_plan", "not_set")]
    eave, ridge = greenhouse.eave_height, greenhouse.ridge_height
    if eave is None:
        missing.append(("eave_height", "not_set"))
    if ridge is None:
        missing.append(("ridge_height", "not_set"))
    if eave is None:
        return [], missing
    sign = 1.0 if _plan_area(plan) > 0 else -1.0
    gable = gable_roof(greenhouse) if ridge is not None else None
    if gable is None and ridge is not None:
        missing.append(("roof", "not_rectangular"))
    rise = (ridge - eave) if ridge is not None else 0.0
    surfaces: list[SurfaceGeometry] = []
    for i, ((x1, y1), (x2, y2)) in enumerate(zip(plan, (*plan[1:], plan[0]), strict=True)):
        length = math.hypot(x2 - x1, y2 - y1)
        if length < _EPS:
            continue
        nx, ny = sign * (y2 - y1) / length, -sign * (x2 - x1) / length
        along_x = abs(y2 - y1) < _EPS
        is_eave = gable is not None and (along_x if gable.ridge_axis == "x" else abs(x2 - x1) < _EPS)
        area = length * eave
        if gable is not None and not is_eave:
            area += 0.5 * length * rise  # gable-end triangle up to the ridge
        surfaces.append(SurfaceGeometry(f"wall_{i}", "wall", i, area, 90.0, (nx, ny, 0.0), (x1, y1, 0.0)))
        if gable is not None and is_eave:
            half = (gable.depth if gable.ridge_axis == "x" else gable.width) / 2
            slope = math.hypot(half, rise)
            normal = (nx * rise / slope, ny * rise / slope, half / slope)
            tilt = math.degrees(math.atan2(rise, half))
            surfaces.append(SurfaceGeometry(f"roof_{i}", "roof", i, length * slope, tilt, normal, (x1, y1, eave)))
    return surfaces, missing


def greenhouse_volume(greenhouse: Greenhouse) -> float | None:
    """Air volume (m3): plan area times eave height plus the gable prism; ``None`` without heights or gable."""
    plan = greenhouse.floor_plan
    if len(plan) < 3 or greenhouse.eave_height is None or greenhouse.ridge_height is None:  # noqa: PLR2004
        return None
    area = abs(_plan_area(plan))
    rise = greenhouse.ridge_height - greenhouse.eave_height
    if rise < _EPS:
        return area * greenhouse.eave_height
    gable = gable_roof(greenhouse)
    if gable is None:
        return None
    return area * greenhouse.eave_height + 0.5 * area * rise


def exit_surface(greenhouse: Greenhouse, origin: tuple[float, float, float], direction: tuple[float, float, float]) -> str | None:
    """Key of the wall or roof face through which a ray from inside the shell leaves it (convex gable house only)."""
    surfaces, missing = surface_geometry(greenhouse)
    if not surfaces or any(item == "roof" for item, _ in missing) or greenhouse.ridge_height is None:
        return None
    best: tuple[float, str] | None = None
    for s in surfaces:
        denom = sum(n * d for n, d in zip(s.normal, direction, strict=True))
        if denom <= _EPS:
            continue
        t = sum(n * (p - o) for n, p, o in zip(s.normal, s.point, origin, strict=True)) / denom
        if best is None or t < best[0]:
            best = (t, s.key)
    return None if best is None else best[1]


# -- floor ---------------------------------------------------------------------------------------------------------


def u_slab_on_ground(r_floor: float, area: float, perimeter: float, ground_conductivity: float, wall_thickness: float) -> tuple[float, float]:
    """U (W/(m2 K)) of a slab on ground after EN ISO 13370 (simplified) and the characteristic dimension B' (m)."""
    b = area / (0.5 * perimeter)
    d_t = wall_thickness + ground_conductivity * (R_SI_DOWN.value + r_floor + R_SE.value)  # type: ignore[operator]
    if d_t < b:
        u = 2 * ground_conductivity / (math.pi * b + d_t) * math.log(math.pi * b / d_t + 1)
    else:
        u = ground_conductivity / (0.457 * b + d_t)
    return u, b


def _layer_resistance(layer: FloorLayer) -> float | None:
    if layer.r_value is not None:
        return layer.r_value
    if layer.conductivity is not None and layer.thickness_mm is not None:
        return layer.thickness_mm / 1000.0 / layer.conductivity
    return None


def floor_result(greenhouse: Greenhouse, floor: FloorBuildUp) -> FloorResult:
    """The floor's resistances and U values (whole build-up and below the heating plane)."""
    plan = greenhouse.floor_plan
    area = floor.slab_area_m2 if floor.slab_area_m2 is not None else (abs(_plan_area(plan)) if len(plan) >= 3 else None)  # noqa: PLR2004
    perimeter = floor.slab_perimeter_m if floor.slab_perimeter_m is not None else (_perimeter(plan) if len(plan) >= 3 else None)  # noqa: PLR2004
    own_lambda = floor.ground_conductivity is not None
    lam = floor.ground_conductivity if own_lambda else GROUND_CONDUCTIVITY_UNKNOWN_SOIL.value
    rows: list[FloorLayerRow] = []
    not_counted: list[str] = []
    for i, layer in enumerate(floor.layers):
        r = _layer_resistance(layer)
        below = floor.heated_layer_index is not None and i < floor.heated_layer_index
        if r is None:
            not_counted.append(layer.name or f"layer {i + 1}")
        rows.append(FloorLayerRow(layer.name, layer.name_key, layer.thickness_mm, layer.conductivity, layer.r_value, r, r is not None, below, layer.origin))
    r_total = sum(row.resistance for row in rows if row.resistance is not None) if rows else None
    r_below = (
        sum(row.resistance for row in rows if row.below_heating_plane and row.resistance is not None)
        if floor.heated_layer_index is not None else None
    )  # fmt: skip
    assumptions = [
        note("envelope.en_iso_13370_simplified_slab"),
        note("envelope.r_si_r_se_m2", r_si_down=R_SI_DOWN.value, r_se=R_SE.value),
        note("envelope.vertical_edge_insulation_not_credited"),
    ]
    if not own_lambda:
        assumptions.append(note("envelope.ground_conductivity_w_m_k", lam=lam))
    if not_counted:
        assumptions.append(note("envelope.layers_without_conductivity_not_counted", layers=", ".join(not_counted)))
    if floor.slab_area_m2 is None:
        assumptions.append(note("envelope.slab_area_perimeter_from_floor"))
    u_whole = u_below = b = None
    if area and perimeter and lam and floor.wall_thickness_m is not None and r_total is not None:
        u_whole, b = u_slab_on_ground(r_total, area, perimeter, lam, floor.wall_thickness_m)
        if r_below is not None:
            u_below, _ = u_slab_on_ground(r_below, area, perimeter, lam, floor.wall_thickness_m)
    return FloorResult(
        layers=tuple(rows), area_m2=area, perimeter_m=perimeter, characteristic_dimension_m=b, ground_conductivity=lam,
        ground_conductivity_origin="own" if own_lambda else "standard", wall_thickness_m=floor.wall_thickness_m,
        r_total=r_total, u_whole=u_whole, r_below_heating_plane=r_below, u_below_heating_plane=u_below,
        origin=floor.origin, assumptions=tuple(assumptions),
    )  # fmt: skip


def floor_preset_build_up(preset: str) -> FloorBuildUp:
    """A floor preset (``very_well_insulated``; the old key ``owner_plan`` is an alias), applied only on the user's click."""
    key = FLOOR_PRESET_ALIASES.get(preset, preset)
    plan = FLOOR_PRESETS[key]
    length, width = plan["slab_length_m"], plan["slab_width_m"]  # type: ignore[index]
    layers = tuple(
        FloorLayer(name=name, name_key=name_key, thickness_mm=t, conductivity=lam, r_value=r, origin=key)
        for name_key, name, t, lam, r in plan["layers"]  # type: ignore[union-attr,misc]
    )
    return FloorBuildUp(
        layers=layers, heated_layer_index=plan["heated_layer_index"], wall_thickness_m=plan["wall_thickness_m"],  # type: ignore[arg-type]
        ground_conductivity=None, slab_area_m2=round(length * width, 4),  # type: ignore[operator]
        slab_perimeter_m=round(2 * (length + width), 4), origin=key,  # type: ignore[operator]
    )  # fmt: skip


# -- surfaces and totals -------------------------------------------------------------------------------------------


def _surface_values(glazing: FaceGlazing | None) -> tuple[str | None, str | None, float | None, str | None, float | None, str | None]:
    """(material, kind, light, light origin, U, U origin) of one surface: own values win over the catalogue."""
    if glazing is None:
        return None, None, None, None, None, None
    material = MATERIALS.get(glazing.material or "")
    light, light_origin = (glazing.light_transmission, "own") if glazing.light_transmission is not None else (
        (material.light_transmission, "catalogue") if material is not None and material.light_transmission is not None else (None, None)
    )  # fmt: skip
    u, u_origin = (glazing.u_value, "own") if glazing.u_value is not None else (
        (material.u_value, "catalogue") if material is not None and material.u_value is not None else (None, None)
    )  # fmt: skip
    return glazing.material, material.kind if material else None, light, light_origin, u, u_origin


def surface_transmissions(greenhouse: Greenhouse) -> dict[str, float | None]:
    """Light transmission per wall and roof face (own value, else catalogue, else ``None``) for module K."""
    surfaces, _ = surface_geometry(greenhouse)
    return {s.key: _surface_values(greenhouse.glazing.get(s.key))[2] for s in surfaces}


def _infiltration(greenhouse: Greenhouse, wind: float | None, wind_source: str) -> Infiltration:
    klass = INFILTRATION_CLASSES.get(greenhouse.infiltration_class or "")
    c = greenhouse.infiltration_wind_coefficient
    extra_low = c * wind if c is not None and wind is not None else 0.0
    extra_high: float | None = c * wind if c is not None and wind is not None else (None if c is not None else 0.0)
    if greenhouse.infiltration_n0 is not None:
        n0 = greenhouse.infiltration_n0
        high = n0 + extra_high if extra_high is not None else None
        return Infiltration(klass.key if klass else None, "own", Range(n0 + extra_low, high), None, None, n0, c, wind, wind_source)
    if klass is None:
        return Infiltration(None, None, None, None, None, None, c, wind, wind_source)
    high = klass.high + extra_high if klass.high is not None and extra_high is not None else None
    return Infiltration(
        klass.key, "class", Range(klass.low + extra_low, high), klass.source_row, klass.source, None, c, wind, wind_source
    )


def compute_envelope(  # noqa: C901, PLR0912
    greenhouse: Greenhouse, *, wind_speed_m_s: float | None = None, wind_source: str = "none"
) -> Result[Envelope]:
    """Surfaces, floor, volume, infiltration and H. Always returns the table; status unknown when H is unknown."""
    geometry, missing = surface_geometry(greenhouse)
    rows: list[EnvelopeSurface] = []
    assumptions = list(ENVELOPE_ASSUMPTIONS)
    h_t: float | None = 0.0
    glazed = light_sum = 0.0
    light_known = True
    for s in geometry:
        material, kind, light, light_origin, u, u_origin = _surface_values(greenhouse.glazing.get(s.key))
        reason = None
        if material is None and u is None:
            reason = "not_set"
        elif u is None:
            reason = "u_value_missing" if material == SOLID_WALL else "u_unknown"
        elif light is None:
            reason = "light_unknown"
        ua = u * s.area_m2 if u is not None else None
        if ua is None:
            h_t = None
        elif h_t is not None:
            h_t += ua
        if kind != "solid" or light is None:
            glazed += s.area_m2
            if light is None:
                light_known = False
            else:
                light_sum += light * s.area_m2
        rows.append(EnvelopeSurface(
            s.key, s.kind, s.edge, s.area_m2, s.tilt_deg, _compass(greenhouse, s.normal[0], s.normal[1]), material, kind,
            light, light_origin, u, u_origin, ua, reason,
            glazed_areas=face.glazed_areas if (face := greenhouse.glazing.get(s.key)) is not None else (),
        ))  # fmt: skip
        if reason in ("not_set", "u_value_missing", "u_unknown"):
            missing.append((s.key, reason))
    if not geometry:
        h_t = None
    floor = floor_result(greenhouse, greenhouse.floor) if greenhouse.floor is not None else None
    floor_u = floor.u_whole if floor is not None else None
    floor_area = floor.area_m2 if floor is not None else (abs(_plan_area(greenhouse.floor_plan)) if len(greenhouse.floor_plan) >= 3 else None)  # noqa: PLR2004
    floor_ua = floor_u * floor_area if floor_u is not None and floor_area is not None else None
    floor_reason = None if floor_ua is not None else ("floor_not_set" if floor is None else "floor_incomplete")
    if floor_reason:
        missing.append(("floor", floor_reason))
        h_t = None
    elif h_t is not None:
        h_t += floor_ua  # type: ignore[operator]
    rows.append(EnvelopeSurface(
        "floor", "floor", None, floor_area, 0.0, None, None, None, None, None, floor_u,
        "floor_iso13370" if floor_u is not None else None, floor_ua, floor_reason,
    ))  # fmt: skip
    if floor is not None:
        assumptions.extend(floor.assumptions)
        assumptions.append(note("envelope.floor_s_u_whole_build"))
    volume = greenhouse_volume(greenhouse)
    if volume is None:
        missing.append(("volume", "not_derivable"))
    infiltration = _infiltration(greenhouse, wind_speed_m_s, wind_source)
    if infiltration.air_changes is None:
        missing.append(("infiltration_class", "not_set"))
    h_v = None
    if volume is not None and infiltration.air_changes is not None:
        k = AIR_HEAT_CAPACITY.value * volume  # type: ignore[operator]
        n = infiltration.air_changes
        h_v = Range(k * n.low if n.low is not None else None, k * n.high if n.high is not None else None)
        assumptions.append(note("envelope.h_v_wh_m3_k", air_heat_capacity=AIR_HEAT_CAPACITY.value))
        if infiltration.wind_coefficient is None:
            assumptions.append(note("envelope.wind_dependence_infiltration_not_include"))
        elif infiltration.wind_speed_m_s is None:
            assumptions.append(note("envelope.wind_speed_unknown_upper_bound"))
        if infiltration.origin == "class":
            assumptions.append(note(
                "envelope.infiltration_class_ansi_asae_ep406",
                infiltration_class=infiltration.infiltration_class,
                source_row=infiltration.source_row,
            ))
    h_total = None
    if h_t is not None and h_v is not None and h_v.low is not None:
        h_total = Range(h_t + h_v.low, h_t + h_v.high if h_v.high is not None else None)
    if greenhouse.heat_loss_coefficient is not None:
        h_used, used_origin = Range(greenhouse.heat_loss_coefficient, greenhouse.heat_loss_coefficient), "user"
    else:
        h_used, used_origin = h_total, ("envelope" if h_total is not None else None)
    value = Envelope(
        surfaces=tuple(rows), floor=floor, volume_m3=volume, infiltration=infiltration, h_t=h_t, h_v=h_v, h_total=h_total,
        h_user=greenhouse.heat_loss_coefficient, h_used=h_used, h_used_origin=used_origin,
        glazed_area_m2=glazed if geometry else None,
        light_transmission_mean=light_sum / glazed if light_known and glazed > 0 else None,
        missing=tuple(dict.fromkeys(missing)),
    )  # fmt: skip
    if h_total is None:
        causes = tuple(note(_MISSING_REASON_TEXTS.get(reason, "envelope.missing_other"), item=item, reason=reason) for item, reason in value.missing) or (
            note("envelope.heat_loss_not_computable"),
        )
        return Result(value, ResultStatus.UNKNOWN, tuple(dict.fromkeys(assumptions)), causes)
    return Result.estimated(value, tuple(dict.fromkeys(assumptions)))


def material_rows() -> list[dict[str, object]]:
    """The catalogue for pick lists and the panel (values with their provenance)."""
    return [
        {
            "key": m.key, "kind": m.kind, "light_transmission": m.light_transmission, "u_value": m.u_value,
            "product": m.product, "tau_basis": m.tau_basis, "u_basis": m.u_basis, "source": m.source, "evidence": m.evidence,
            "u_source": m.u_source or m.source, "u_evidence": m.u_evidence or m.evidence, "note": m.note,
            "g_value": m.g_value, "g_basis": m.g_basis,
        }  # fmt: skip
        for m in MATERIALS.values()
    ]


def infiltration_rows() -> list[dict[str, object]]:
    """The infiltration classes with their sourced ranges."""
    return [
        {"key": c.key, "low": c.low, "high": c.high, "source_row": c.source_row, "source": c.source, "evidence": c.evidence}
        for c in INFILTRATION_CLASSES.values()
    ]


# -- stage W3-F3: heat capacity and solar faces for the hourly climate model ---------------------------------------


@dataclass(frozen=True, slots=True)
class HeatCapacityRow:
    """One part of the heat capacity estimate (Wh/K); ``counted`` False = left out (``reason``)."""

    part: str
    name_key: str
    thickness_mm: float | None
    area_m2: float | None
    density_kg_m3: float | None
    specific_heat_j_kg_k: float | None
    wh_per_k: float | None
    counted: bool
    reason: str | None = None
    table_row: str | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class HeatCapacity:
    """The effective heat capacity C (Wh/K) the climate check uses: ``own`` (the greenhouse's value), ``estimate``
    (air + the floor layers above the insulation) or ``None`` (unknown: hourly steady state)."""

    value: float | None
    origin: str | None
    rows: tuple[HeatCapacityRow, ...] = ()
    assumptions: tuple[str, ...] = ()


def heat_capacity_estimate(greenhouse: Greenhouse) -> HeatCapacity:
    """C of a greenhouse: its own value, else air volume x 0.34 Wh/(m3 K) plus the floor layers above the insulation
    (density and specific heat from the table rows of ``LAYER_HEAT_CAPACITY``; a layer without a row is not counted)."""
    if greenhouse.effective_heat_capacity_wh_per_k is not None:
        return HeatCapacity(greenhouse.effective_heat_capacity_wh_per_k, "own")
    volume = greenhouse_volume(greenhouse)
    if volume is None:
        return HeatCapacity(None, None, (), ("air volume unknown: no heat capacity estimate",))
    rows = [HeatCapacityRow(
        "air", "air", None, None, None, None, AIR_HEAT_CAPACITY.value * volume, True,  # type: ignore[operator]
        note=f"{volume:.1f} m3 x {AIR_HEAT_CAPACITY.value} Wh/(m3 K)",
    )]  # fmt: skip
    assumptions = [
        note("envelope.heat_capacity_c_estimated_air"),
    ]
    floor = greenhouse.floor
    if floor is None:
        assumptions.append(note("envelope.no_floor_build_up_only"))
    else:
        area = floor.slab_area_m2 if floor.slab_area_m2 is not None else (abs(_plan_area(greenhouse.floor_plan)) if len(greenhouse.floor_plan) >= 3 else None)  # noqa: PLR2004
        limit = INSULATION_CONDUCTIVITY_MAX.value or 0.0
        top_insulation = max(
            (i for i, layer in enumerate(floor.layers) if layer.conductivity is not None and layer.conductivity <= limit),
            default=None,
        )
        if top_insulation is None:
            assumptions.append(note("envelope.no_insulation_layer_lambda_0"))
        else:
            assumptions.append(
                note("envelope.floor_layers_above_topmost_insulation", limit=limit)
            )
            for layer in floor.layers[top_insulation + 1 :]:
                row = LAYER_HEAT_CAPACITY.get(layer.name_key)
                if row is None or layer.thickness_mm is None or area is None:
                    reason = "no_table_value" if row is None else "thickness_or_area_unknown"
                    rows.append(HeatCapacityRow("floor_layer", layer.name_key, layer.thickness_mm, area, None, None, None, False, reason))
                    continue
                wh = layer.thickness_mm / 1000.0 * area * row.density_kg_m3 * row.specific_heat_j_kg_k / 3600.0
                rows.append(HeatCapacityRow(
                    "floor_layer", layer.name_key, layer.thickness_mm, area, row.density_kg_m3, row.specific_heat_j_kg_k,
                    wh, True, None, row.table_row, row.note,
                ))  # fmt: skip
            if any(not r.counted for r in rows):
                assumptions.append(note("envelope.floor_layers_without_table_value", layers=", ".join(
                    r.name_key or "?" for r in rows if not r.counted
                )))  # fmt: skip
            assumptions.append(note("envelope.density_specific_heat_din_en"))
    total = sum(r.wh_per_k for r in rows if r.counted and r.wh_per_k is not None)
    return HeatCapacity(total, "estimate", tuple(rows), tuple(assumptions))


@dataclass(frozen=True, slots=True)
class SolarFaceRow:
    """A wall or roof face for the solar gain: g (with origin ``catalogue``, ``light_approximation`` or ``None``)."""

    key: str
    area_m2: float
    tilt_deg: float
    azimuth_deg: float
    g_value: float | None
    g_origin: str | None


def solar_face_rows(greenhouse: Greenhouse) -> tuple[SolarFaceRow, ...]:
    """g per wall and roof face: the material's data-sheet g, else its light transmission as an approximation (an own
    light transmission of the face counts as that), a solid wall 0, an unknown material ``None``."""
    geometry, _ = surface_geometry(greenhouse)
    out = []
    for s in geometry:
        glazing = greenhouse.glazing.get(s.key)
        material = MATERIALS.get(glazing.material or "") if glazing is not None else None
        _m, kind, light, _lo, _u, _uo = _surface_values(glazing)
        if kind == "solid":
            g, origin = 0.0, "catalogue"
        elif material is not None and material.g_value is not None and (glazing is None or glazing.light_transmission is None):
            g, origin = material.g_value, "catalogue"
        elif light is not None:
            g, origin = light, "light_approximation"
        else:
            g, origin = None, None
        out.append(SolarFaceRow(s.key, s.area_m2, s.tilt_deg, _compass(greenhouse, s.normal[0], s.normal[1]), g, origin))
    return tuple(out)
