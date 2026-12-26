"""Greenhouse-level objects: greenhouse, glazing preset, horizon profile, heating zone, season mode, pest count.

Units: m, m2, degC, deg (compass: 0 = north, clockwise). No Home Assistant imports.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import Record

__all__ = [
    "ElectricityPriceSource",
    "EmhassHeater",
    "FaceFrame",
    "FaceGlazing",
    "FloorBuildUp",
    "FloorLayer",
    "GlazedArea",
    "Greenhouse",
    "GlazingKind",
    "GlazingPreset",
    "HeatingZone",
    "HorizonProfile",
    "PestCount",
    "SeasonChangeCriterion",
    "SeasonChecklistRound",
    "SeasonCondition",
    "SeasonCriterionKind",
    "SeasonMode",
    "SeasonModeChange",
    "SeasonOverride",
    "SeasonRules",
]


class GlazingKind(StrEnum):
    """Glazing material class."""

    GLASS = "glass"
    DOUBLE_WALL_SHEET = "double_wall_sheet"
    FILM = "film"


class SeasonCriterionKind(StrEnum):
    """What can trigger a change to a season mode."""

    TEMPERATURE = "temperature"
    FORECAST = "forecast"
    RECOMMENDATION = "recommendation"
    MANUAL = "manual"


@dataclass(slots=True, kw_only=True)
class GlazingPreset(Record):
    """Glazing template (global). Transmissions stay None until a sourced value exists."""

    kind: GlazingKind = GlazingKind.GLASS
    par_transmission: float | None = None  # 0..1, photosynthetically active radiation
    solar_transmittance: float | None = None  # 0..1, total solar energy transmittance (g value)
    source: str = ""

    def validate(self) -> None:
        """Transmissions must lie in 0..1 when set."""
        for key, value in (("par_transmission", self.par_transmission), ("solar_transmittance", self.solar_transmittance)):
            if value is not None and not 0.0 <= value <= 1.0:
                raise ValidationFailed("transmission_out_of_range", field=key, value=value)


@dataclass(slots=True, kw_only=True)
class GlazedArea:
    """A glazed rectangle inside a face, in face coordinates (m).

    Frame of a face (fixed for storage, independent of the view): the origin is the start vertex ``plan[i]`` of the plan edge
    ``i`` the face belongs to (``wall_<i>``, ``roof_<i>``), ``x`` runs along that edge towards ``plan[i + 1]`` and ``y`` runs
    up the face (a wall: vertically from the floor; a roof face: up the slope from the eave). ``(x, y)`` is the lower left
    corner of the rectangle in that frame.
    """

    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0


@dataclass(slots=True, kw_only=True)
class FaceGlazing:
    """Glazing of one greenhouse face: preset reference plus overridable transmissions (None = take preset).

    Stage W3-D (envelope): ``material`` is a key of the sourced catalogue ``core/envelope_catalogue.py``;
    ``u_value`` (W/(m2 K)) and ``light_transmission`` (0..1, visible light) are the user's own values, which win over the
    catalogue (a solid wall needs its own U). ``par_transmission`` stays the input of module E and is not filled from the
    catalogue.
    """

    preset_id: str | None = None
    par_transmission: float | None = None
    solar_transmittance: float | None = None
    material: str | None = None
    u_value: float | None = None
    light_transmission: float | None = None
    #: Stage P4R: position and size of the glazed areas inside the face (rectangles, see ``GlazedArea``); an empty tuple =
    #: not set (the face is drawn glazed as a whole, as before).
    glazed_areas: tuple[GlazedArea, ...] = ()


@dataclass(slots=True, kw_only=True)
class FaceFrame:
    """Frame of one greenhouse face (m)."""

    profile_width: float | None = None
    profile_depth: float | None = None
    bar_spacing: float | None = None


#: Old stored origin keys mapped to the current ones (the floor preset ``owner_plan`` became ``very_well_insulated``).
_LEGACY_ORIGINS = {"owner_plan": "very_well_insulated"}


@dataclass(slots=True, kw_only=True)
class FloorLayer:
    """One layer of the floor build-up (top or bottom order as entered, bottom first by convention).

    ``conductivity`` lambda in W/(m K) or ``r_value`` in m2 K/W; a layer with neither is listed as not counted (for
    example gravel below the slab or a separating film). ``origin`` names where the values come from.
    """

    name: str = ""
    thickness_mm: float | None = None
    conductivity: float | None = None
    r_value: float | None = None
    origin: str = ""
    name_key: str = ""  # key of a preset layer name (the panel translates it); empty for own layers

    def __post_init__(self) -> None:
        self.origin = _LEGACY_ORIGINS.get(self.origin, self.origin)


@dataclass(slots=True, kw_only=True)
class FloorBuildUp:
    """Floor slab on the ground as a layer list (stage W3-D); U after EN ISO 13370 (simplified), computed in core.

    ``heated_layer_index``: index of the layer that holds the heating pipes (underfloor heating); the layers below it
    are "below the heating plane". ``wall_thickness_m`` is w of EN ISO 13370; ``ground_conductivity`` lambda of the soil
    (``None`` = the standard's value for unknown soil, named in the result). ``slab_area_m2``/``slab_perimeter_m``:
    the exposed slab (``None`` = from the floor plan).
    """

    layers: tuple[FloorLayer, ...] = ()
    heated_layer_index: int | None = None
    wall_thickness_m: float | None = None
    ground_conductivity: float | None = None
    slab_area_m2: float | None = None
    slab_perimeter_m: float | None = None
    origin: str = ""

    def __post_init__(self) -> None:
        self.origin = _LEGACY_ORIGINS.get(self.origin, self.origin)

    def validate(self) -> None:
        """Positive thicknesses and conductivities, non-negative R, a heated index inside the list."""
        for layer in self.layers:
            for key, value in (("thickness_mm", layer.thickness_mm), ("conductivity", layer.conductivity)):
                if value is not None and not value > 0:
                    raise ValidationFailed("value_not_positive", field=key, value=value)
            if layer.r_value is not None and layer.r_value < 0:
                raise ValidationFailed("value_not_positive", field="r_value", value=layer.r_value)
        for key, value in (
            ("wall_thickness_m", self.wall_thickness_m), ("ground_conductivity", self.ground_conductivity),
            ("slab_area_m2", self.slab_area_m2), ("slab_perimeter_m", self.slab_perimeter_m),
        ):  # fmt: skip
            if value is not None and not value > 0:
                raise ValidationFailed("value_not_positive", field=key, value=value)
        if self.heated_layer_index is not None and not 0 <= self.heated_layer_index < len(self.layers):
            raise ValidationFailed("heated_layer_out_of_range", value=self.heated_layer_index, count=len(self.layers))


@dataclass(slots=True, kw_only=True)
class ElectricityPriceSource:
    """Electricity price from an HA entity or a fixed value (currency per kWh); both None = not set."""

    entity_id: str | None = None
    fixed_value: float | None = None


@dataclass(slots=True, kw_only=True)
class HorizonProfile(Record):
    """Elevation angle of the surroundings per compass direction, owned by a greenhouse or a collector array."""

    owner_id: str | None = None
    points: tuple[tuple[float, float], ...] = ()  # (azimuth deg compass, elevation deg)

    def validate(self) -> None:
        """Azimuth in 0..360 (exclusive), elevation in -90..90."""
        for azimuth, elevation in self.points:
            if not 0.0 <= azimuth < 360.0:
                raise ValidationFailed("azimuth_out_of_range", value=azimuth)
            if not -90.0 <= elevation <= 90.0:
                raise ValidationFailed("elevation_out_of_range", value=elevation)


@dataclass(slots=True, kw_only=True)
class SeasonOverride:
    """Stage Q (owner decision 2026-11-05, question 7): what one season mode overrides in one greenhouse while it is active.

    Exactly two values; ``None`` = no override, the normal value applies (the heating zone's target temperature, the light
    zone's dark phase). Nothing is shipped: every value is the user's own.
    """

    heating_set_temperature_c: float | None = None  # degC
    photoperiod_h: float | None = None  # h of light per day

    def validate(self) -> None:
        """The photoperiod lies within a day; both values are finite."""
        for name in ("heating_set_temperature_c", "photoperiod_h"):
            value = getattr(self, name)
            if value is not None and not math.isfinite(value):
                raise ValidationFailed("value_out_of_range", field=name, value=value)
        if self.photoperiod_h is not None and not 0 <= self.photoperiod_h <= 24:  # noqa: PLR2004
            raise ValidationFailed("value_out_of_range", field="photoperiod_h", value=self.photoperiod_h)


@dataclass(slots=True, kw_only=True)
class EmhassHeater:
    """Stage E2: an electric heat source of the greenhouse offered to EMHASS as a thermal deferrable load (all chosen by the user).

    Stored per heat source in ``Greenhouse.emhass_heaters``, keyed by the heat source: ``greenhouse`` (the greenhouse's own heating
    power) or the id of an auxiliary heater of a heat system that heats this greenhouse. ``load_index``: the index of the
    deferrable load in the user's EMHASS configuration (nothing assumed). ``follow``: the heater control follows the EMHASS plan
    (default off). ``control_entity_id``: the entity the heater control would switch, a ``switch`` (on/off) or a ``climate``
    entity (``hvac_mode`` heat/off); ``None`` = not chosen, nothing can be switched. The plan, status and start temperature sensors
    are sensor assignments with the scope ``heater`` (quantities ``emhass_plan``, ``emhass_status``, ``heater_temperature``).
    """

    load_index: int = 0
    follow: bool = False
    control_entity_id: str | None = None

    def validate(self) -> None:
        """The index is a whole number from 0 on; the control entity is a switch or a climate entity."""
        if isinstance(self.load_index, bool) or not isinstance(self.load_index, int) or self.load_index < 0:
            raise ValidationFailed("emhass_load_index_invalid", value=self.load_index)
        if self.control_entity_id is not None and self.control_entity_id.partition(".")[0] not in ("switch", "climate"):
            raise ValidationFailed("heater_control_entity_domain", entity=self.control_entity_id)


@dataclass(slots=True, kw_only=True)
class Greenhouse(Record):
    """A greenhouse (one config entry)."""

    floor_plan: tuple[tuple[float, float], ...] = ()  # polygon of (x, y) points in m
    #: Site of the greenhouse; ``None`` = not set (the Home Assistant location is used then). Stored only in Home Assistant.
    latitude: float | None = None  # degrees north
    longitude: float | None = None  # degrees east
    elevation_m: float | None = None  # m above sea level
    timezone: str | None = None  # IANA name, e.g. Europe/Berlin
    eave_height: float | None = None  # m
    ridge_height: float | None = None  # m
    compass_angle: float = 0.0  # deg, compass direction of the x-axis
    glazing: dict[str, FaceGlazing] = field(default_factory=dict)  # per face key
    frames: dict[str, FaceFrame] = field(default_factory=dict)  # per face key
    heating_zone_ids: tuple[str, ...] = ()
    horizon_profile_id: str | None = None
    season_mode_id: str | None = None  # active season mode
    electricity_price: ElectricityPriceSource = field(default_factory=ElectricityPriceSource)
    heat_loss_coefficient: float | None = None  # W/K, the user's own value; wins over the envelope (stage W3-D)
    #: Stage W3-D envelope: floor build-up, infiltration class (key of ``core/envelope_catalogue.INFILTRATION_CLASSES``),
    #: the user's own infiltration n(v) = n0 + c * v (1/h and 1/h per m/s; e.g. taken over from the night-cooling
    #: calibration) and the effective heat capacity (Wh/K) the calibration needs. ``None`` = not set.
    floor: FloorBuildUp | None = None
    infiltration_class: str | None = None
    infiltration_n0: float | None = None
    infiltration_wind_coefficient: float | None = None
    effective_heat_capacity_wh_per_k: float | None = None
    #: Stage W3-F3: heating power (W) available to the greenhouse when no heat system zone states one, and where the
    #: number comes from (the user's note, e.g. the heating mat's data sheet). ``None`` = not set.
    heating_power_w: float | None = None
    heating_power_note: str | None = None
    #: Stage AV: ``False`` = this heating power is marked as not available (not mounted yet); the climate check then
    #: computes as if the heating were absent and says so. Information only. A stored record without it is available.
    heating_available: bool = True
    heating_available_note: str | None = None
    heating_available_changed_at: datetime | None = None
    #: Per-greenhouse overrides of the disease-risk rules (module G), keys like ``rh_high_watch.threshold``; a missing
    #: key means the default of ``core/disease_defaults.py`` applies.
    disease_thresholds: dict[str, float] = field(default_factory=dict)
    #: The greenhouse is heated (set by the user): the harvest months of protected cultivation do not limit it, so every
    #: month can be chosen for a demand and every month counts as a planting month (developer decision 34).
    heated: bool = False
    #: Switch the active season mode by itself when the recommendation names another mode and the minimum dwell of the
    #: active mode is known to have passed (developer decision 31; off by default, set by the user).
    season_auto_switch: bool = False
    #: Stage Q: per season mode id the two values the mode overrides while it is active (``core/season_overrides.py``); a mode
    #: without an entry overrides nothing.
    season_overrides: dict[str, SeasonOverride] = field(default_factory=dict)
    #: Stage E2: per electric heat source (key ``greenhouse`` or an auxiliary heater id) its EMHASS setting; empty = none offered.
    emhass_heaters: dict[str, EmhassHeater] = field(default_factory=dict)

    def validate(self) -> None:
        """Ridge must not be lower than eave; a given site must be a valid position."""
        if self.latitude is not None and not -90.0 <= self.latitude <= 90.0:  # noqa: PLR2004
            raise ValidationFailed("latitude_out_of_range", value=self.latitude)
        if self.longitude is not None and not -180.0 <= self.longitude <= 180.0:  # noqa: PLR2004
            raise ValidationFailed("longitude_out_of_range", value=self.longitude)
        if self.eave_height is not None and self.ridge_height is not None and self.ridge_height < self.eave_height:
            raise ValidationFailed("ridge_below_eave", eave=self.eave_height, ridge=self.ridge_height)
        for override in (self.season_overrides or {}).values():
            override.validate()
        for setting in (self.emhass_heaters or {}).values():
            setting.validate()
        self._validate_envelope()

    def _validate_envelope(self) -> None:
        """Stage W3-D: known material and class keys, U > 0, light in 0..1, n0/c >= 0, capacity > 0, a valid floor."""
        from ..envelope_catalogue import INFILTRATION_CLASSES, MATERIALS  # noqa: PLC0415 - pure data, avoids a cycle

        for face, glazing in self.glazing.items():
            if glazing.material is not None and glazing.material not in MATERIALS:
                raise ValidationFailed("material_unknown", value=glazing.material, field=face)
            if glazing.u_value is not None and not glazing.u_value > 0:
                raise ValidationFailed("value_not_positive", field=f"{face}.u_value", value=glazing.u_value)
            if glazing.light_transmission is not None and not 0.0 <= glazing.light_transmission <= 1.0:
                raise ValidationFailed("transmission_out_of_range", field=f"{face}.light_transmission", value=glazing.light_transmission)
            for area in glazing.glazed_areas:
                if not (math.isfinite(area.x) and math.isfinite(area.y) and area.x >= 0 and area.y >= 0):
                    raise ValidationFailed("glazed_area_invalid", face=face)
                if not (math.isfinite(area.width) and math.isfinite(area.height) and area.width > 0 and area.height > 0):
                    raise ValidationFailed("glazed_area_invalid", face=face)
        if self.infiltration_class is not None and self.infiltration_class not in INFILTRATION_CLASSES:
            raise ValidationFailed("infiltration_class_unknown", value=self.infiltration_class)
        for key, value in (("infiltration_n0", self.infiltration_n0), ("infiltration_wind_coefficient", self.infiltration_wind_coefficient)):
            if value is not None and value < 0:
                raise ValidationFailed("value_not_positive", field=key, value=value)
        for key, value in (
            ("effective_heat_capacity_wh_per_k", self.effective_heat_capacity_wh_per_k),
            ("heat_loss_coefficient", self.heat_loss_coefficient),
            ("heating_power_w", self.heating_power_w),
        ):
            if value is not None and not value > 0:
                raise ValidationFailed("value_not_positive", field=key, value=value)
        if self.floor is not None:
            self.floor.validate()


@dataclass(slots=True, kw_only=True)
class HeatingZone(Record):
    """Heating zone of a greenhouse, defined by an area and/or spots; referenced as heat consumer."""

    greenhouse_id: str = ""
    area: float | None = None  # m2
    spot_ids: tuple[str, ...] = ()
    temperature_entity_id: str | None = None
    min_temperature: float | None = None  # degC
    target_temperature: float | None = None  # degC

    def validate(self) -> None:
        """Minimum temperature must not exceed the target."""
        if (
            self.min_temperature is not None
            and self.target_temperature is not None
            and self.min_temperature > self.target_temperature
        ):
            raise ValidationFailed("min_above_target", min=self.min_temperature, target=self.target_temperature)


@dataclass(slots=True, kw_only=True)
class SeasonChangeCriterion:
    """One criterion for switching to a season mode."""

    kind: SeasonCriterionKind = SeasonCriterionKind.MANUAL
    threshold: float | None = None  # degC for temperature criteria, otherwise unused
    entity_id: str | None = None  # optional source entity


@dataclass(slots=True, kw_only=True)
class SeasonCondition:
    """One condition of a season recommendation (module C), evaluated on daily values of a signal.

    ``signal`` is a key of ``core/season_defaults.py`` (for example ``forecast_min_temperature_c``).
    ``aggregate`` is ``min``, ``max``, ``mean`` or ``days_matching``; the last counts the days of the window whose
    daily value satisfies ``comparator``/``threshold`` and needs ``min_days`` of them. For the other aggregates the
    aggregated value is compared with ``threshold`` (``min_days`` unused). ``comparator``: ``<``, ``<=``, ``>``, ``>=``.
    """

    signal: str = ""
    aggregate: str = "mean"
    window_days: int = 7
    comparator: str = "<"
    threshold: float | None = None
    min_days: int | None = None


@dataclass(slots=True, kw_only=True)
class SeasonRules:
    """Optional user overrides of the recommendation rules of a season mode; unset parts use ``core/season_defaults.py``.

    ``enter_conditions`` decide whether the mode may be entered, ``exit_conditions`` whether it may be left
    (hysteresis: use different thresholds). ``*_combine`` is ``any`` or ``all``. ``enter_from_mode_ids`` restricts the
    modes it can be entered from (empty = any). A higher ``priority`` is preferred. ``fallback`` marks the mode
    recommended when no other mode's enter conditions hold. ``required_margin_k`` is the margin in K added to the
    crops' minimum air temperature.
    """

    enter_conditions: tuple[SeasonCondition, ...] = ()
    exit_conditions: tuple[SeasonCondition, ...] = ()
    enter_combine: str | None = None
    exit_combine: str | None = None
    enter_from_mode_ids: tuple[str, ...] = ()
    priority: int | None = None
    min_dwell_days: float | None = None
    fallback: bool | None = None
    required_margin_k: float | None = None


@dataclass(slots=True, kw_only=True)
class SeasonMode(Record):
    """Season mode template: change criteria and the setpoints it overrides."""

    criteria: tuple[SeasonChangeCriterion, ...] = ()
    setpoints: dict[str, float] = field(default_factory=dict)  # setpoint key -> value in its internal unit
    rules: SeasonRules | None = None  # user overrides of the recommendation rules; None = developer defaults
    # Stage PR: information / comparison values of the mode, all optional and None by default (nothing shipped without a
    # source). They are shown and compared with the measured value; nothing is actuated and nothing is controlled.
    air_temperature_min: float | None = None  # degC
    air_temperature_max: float | None = None  # degC
    light_hours_target: float | None = None  # h of light per day
    ventilation_note: str = ""
    setpoint_source: str = ""  # where the user's values come from ("" = the user's own entry)
    custom: bool = False  # created by the user (not a shipped preset)
    from_preset: str | None = None  # id of the preset a custom mode was started from

    def validate(self) -> None:
        """Setpoints: minimum not above maximum, light hours within a day."""
        lo, hi = self.air_temperature_min, self.air_temperature_max
        if lo is not None and hi is not None and lo > hi:
            raise ValidationFailed("range_min_greater_than_max", field="air_temperature", minimum=lo, maximum=hi)
        if self.light_hours_target is not None and not 0 <= self.light_hours_target <= 24:  # noqa: PLR2004
            raise ValidationFailed("value_out_of_range", field="light_hours_target", value=self.light_hours_target)


@dataclass(slots=True, kw_only=True)
class PestCount(Record):
    """One pest count (e.g. yellow sticky trap)."""

    greenhouse_id: str = ""
    timestamp: datetime | None = None
    location: str = ""
    count: int = 0
    species: str | None = None


@dataclass(slots=True, kw_only=True)
class SeasonModeChange(Record):
    """A switch of the active season mode (``Greenhouse.season_mode_id``), by hand or (``automatic``) by the automatic
    switch after the recommendation (developer decision 31); history, never deleted."""

    greenhouse_id: str = ""
    from_mode_id: str | None = None
    to_mode_id: str = ""
    at: datetime | None = None  # timezone-aware
    automatic: bool = False


@dataclass(slots=True, kw_only=True)
class SeasonChecklistRound(Record):
    """Ticked items of one winter-in (``in``) or winter-out (``out``) checklist round.

    A reset archives the round (kept as history); the next tick starts a new round. ``done`` maps item key -> time.
    """

    greenhouse_id: str = ""
    direction: str = "in"
    started_at: datetime | None = None
    done: dict[str, datetime] = field(default_factory=dict)
