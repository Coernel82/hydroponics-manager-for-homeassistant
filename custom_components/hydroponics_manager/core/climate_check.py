"""Climate feasibility of a crop in a greenhouse (stages W3-F2 and W3-F3, pure, no Home Assistant imports).

Question: can the crop be planted out (or sown) in the greenhouse from a start date on, and if not, from when, or with
how much heating power?

**Outside (no invented climate):** the hourly Open-Meteo forecast for its days, beyond it the hourly day-of-year
climatology of the Open-Meteo archive (``core/climate_model.HourlyClimatology``: a typical and a cold scenario day per
calendar day); a day with neither stays unknown.

**Inside (stage W3-F3, ``core/climate_model``):** per day the hourly one-node model with solar gain through the faces
(g x POA), the heat capacity C (own value or the labelled estimate air + floor layers above the insulation; without
it the hourly steady state, the cold end), ventilation above T_vent (the upper end of the crop's day or air optimum,
else ``vent_default_c``) and, where asked, a thermostat with a power limit that holds the requirement under test. Both
ends of H give a range: the pessimistic end uses H high, the optimistic end H low. "Field" conditions (inside =
outside: no envelope, no heating) are a mode of their own (the regression against the open-air experience).

**Gates (when the crop may go into the slot):**

- frost: a crop planted out "after the last frost" (trait ``plant_out_frost_rule``) or frost-sensitive: the cold-scenario
  inside minimum must not fall below 0 degC (a frost day is a minimum below 0 degC) from the start to the first harvest;
  a crop that is not tender but has a sourced numeric frost limit (``frost_tolerance_min``, stage R3, a range of the
  sources: lowest = lenient, highest = cautious end) is gated by that limit instead of 0 degC. ``frost_kill_temperature``
  is information only and never gates;
- planting out (``plant_out_night_min``, a sourced range low..high = permissive..cautious): over ``young_plant_days`` the
  typical-scenario inside night minimum >= high is ``ok``, between low and high ``borderline`` (planting possible, said),
  below low ``too_cold``;
- the soil minimum for planting out is checked only where a root-zone temperature is known (not yet): listed as not checked;
- sown in the slot: the young-plant night minimum of transplant production (``night_temperature_min``, the greenhouse
  seedling value) over ``young_plant_days`` and the germination minimum on the typical inside daily mean over the
  germination days. Planting out never uses the seedling values.

The cardinal growth minimum does not gate: it is information ("growth slow on N days in the first weeks", the typical
inside daily mean below it over ``growth_info_days``).

A day passes a gate when the pessimistic end reaches its strict (cautious) end (``ok``); it is ``too_cold`` when even
the optimistic end misses the lenient end; in between ``borderline``; ``unknown`` without values. A start can be
planted when its whole window is ok or borderline; the earliest such start is the date the planner uses
(without heating, decision 163); with the heating power available (heat system, else the greenhouse's own value) the
check tells from when it would work with heating, and the power needed for the wished start is the smallest that makes
every gate ok at the pessimistic end (bisection, rounded up to 10 W).
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from typing import Any

from .availability import excluded_note, excluded_notes, is_available
from .care_defaults import DEVELOPER_DEFAULT
from .climate_model import (
    COLD,
    TYPICAL,
    HourlyClimatology,
    HourlyDay,
    HourlyForecast,
    HouseModel,
    SolarFace,
    SunTable,
    beam_factors,
    day_index,
    day_key,
    percentile,
    simulate_day,
    simulate_sequence,
)
from .crop_values import climate_values, effective_crop, registry_values_of, traits_for
from .envelope import HeatCapacity, SolarFaceRow, compute_envelope, heat_capacity_estimate, solar_face_rows
from .model.assistant import ClimateCheckSettings
from .model.crops import Crop, CropTraitKind, CropVariety, FrostSensitivity, PlantOutFrostRule, Quantity
from .model.greenhouse import Greenhouse
from .model.heat import AuxiliaryHeater, HeatConsumer, HeatConsumerKind
from .model.planting import Planting, PlantingStatus
from .planting_plan import first_start
from .repository import Repository
from .season_overrides import heating_setpoint
from .texts import note

__all__ = [
    "ARCHIVE_SETTINGS",
    "BORDERLINE",
    "CLIMATE_DEFAULTS",
    "FLOAT_SETTINGS",
    "OK",
    "SETTING_LIMITS",
    "TOO_COLD",
    "UNKNOWN",
    "ClimateContext",
    "ClimateInputs",
    "ClimateSettings",
    "ClimateVerdict",
    "CropNeeds",
    "GreenhouseThermal",
    "Heating",
    "PlantingRisk",
    "StartWindow",
    "WindowCheck",
    "check_window",
    "climate_context",
    "crop_needs",
    "day_key",
    "find_earliest",
    "greenhouse_thermal",
    "growth_info",
    "heating_for",
    "location_hash",
    "needed_power",
    "planting_risks",
    "percentile",
    "settings_of",
    "verdict",
]

OK = "ok"
BORDERLINE = "borderline"
TOO_COLD = "too_cold"
UNKNOWN = "unknown"
_RANK = {OK: 0, BORDERLINE: 1, UNKNOWN: 2, TOO_COLD: 3}
_PLANTABLE = (OK, BORDERLINE)

#: Frost: an inside minimum below 0 degC (the meteorological frost day; water freezes).
FROST_C = 0.0
#: The power search stops at this resolution (W) and rounds up to it.
POWER_STEP_W = 10.0


@dataclass(frozen=True, slots=True)
class ClimateSettings:
    """Behaviour of the climate check: all developer defaults (``CLIMATE_DEFAULTS``), each changeable by the user.

    - ``years``: full calendar years of the archive behind the climatology (recent years, so a warming climate is in it);
    - ``refresh_days``: the archive is fetched again at most every so many days;
    - ``window_days``: +-days around a calendar day whose hours count for it;
    - ``cold_percentile``: the cold scenario's temperature per hour is this percentile (one hour in ten is colder);
    - ``radiation_percentile``: the cold scenario's radiation per hour is this percentile (a dull day);
    - ``young_plant_days``: days after the start in the slot during which the young-plant night limits apply;
    - ``forecast_days``: days of the hourly forecast used before the climatology (the forecast API gives at most 16);
    - ``germination_days``: days of the germination check when the registry names no germination time;
    - ``spin_up_days``: a scenario day is simulated this often before it is recorded (its periodic state);
    - ``vent_default_c``: ventilation temperature when the crop has no sourced day or air optimum;
    - ``growth_info_days``: the first days whose slow growth is counted (information, no gate);
    - ``albedo``: ground reflectance for the reflected part of the irradiance on tilted faces (Open-Meteo uses 0.2).
    """

    years: int = 10
    refresh_days: int = 30
    window_days: int = 7
    cold_percentile: float = 10.0
    radiation_percentile: float = 10.0
    young_plant_days: int = 14
    forecast_days: int = 16
    germination_days: int = 7
    spin_up_days: int = 3
    vent_default_c: float = 25.0
    growth_info_days: int = 28
    albedo: float = 0.2

    def with_overrides(self, overrides: Mapping[str, Any]) -> ClimateSettings:
        """These settings with the given non-``None`` values."""
        return replace(self, **{k: v for k, v in overrides.items() if v is not None and k in SETTING_LIMITS})


#: The developer defaults (labelled ``DEVELOPER_DEFAULT`` wherever they are shown).
CLIMATE_DEFAULTS = ClimateSettings()

#: Allowed range of each setting (inclusive).
SETTING_LIMITS: dict[str, tuple[float, float]] = {
    "years": (1, 40),
    "refresh_days": (1, 365),
    "window_days": (0, 30),
    "cold_percentile": (1, 50),
    "radiation_percentile": (0, 50),
    "young_plant_days": (0, 90),
    "forecast_days": (1, 16),
    "germination_days": (1, 60),
    "spin_up_days": (1, 14),
    "vent_default_c": (10, 40),
    "growth_info_days": (0, 120),
    "albedo": (0, 1),
}
#: Settings that are floats (the others are whole numbers).
FLOAT_SETTINGS = ("cold_percentile", "radiation_percentile", "vent_default_c", "albedo")
#: Settings the stored statistics were built with: a change makes the stored archive stale (fetched again, decision 165).
ARCHIVE_SETTINGS = ("years", "window_days", "cold_percentile", "radiation_percentile")


def settings_of(glob: Repository) -> tuple[ClimateSettings, dict[str, str], ClimateCheckSettings | None]:
    """The effective settings of the household: its own values (``ClimateCheckSettings``) over the developer defaults,
    the origin of each (``own`` or ``developer default``) and the record (``None`` without one)."""
    records = [r for r in glob.list(ClimateCheckSettings) if isinstance(r, ClimateCheckSettings) and not r.archived]
    record = records[0] if records else None
    own = record.overrides() if record is not None else {}
    origins = {name: ("own" if name in own else DEVELOPER_DEFAULT) for name in SETTING_LIMITS}
    return CLIMATE_DEFAULTS.with_overrides(own), origins, record


def location_hash(latitude: float, longitude: float) -> str:
    """A short digest of the site rounded to 0.01 degrees: tells a moved site without keeping the coordinates."""
    return hashlib.sha256(f"{round(latitude, 2):.2f},{round(longitude, 2):.2f}".encode()).hexdigest()[:12]


# ---- outside --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ClimateInputs:
    """The outside data of a check: the hourly forecast, the hourly climatology, the sun table and the settings.

    ``sun`` is built by the caller from the site (memory only; ``None``: no solar gain can be computed, said in the
    causes). ``causes`` name why a part is missing; ``fetched_at`` is the archive's fetch time.
    """

    forecast: HourlyForecast | None = None
    climatology: HourlyClimatology | None = None
    settings: ClimateSettings = CLIMATE_DEFAULTS
    causes: tuple[str, ...] = ()
    fetched_at: datetime | None = None
    settings_origin: Mapping[str, str] = field(default_factory=dict)
    sun: SunTable | None = field(default=None, compare=False, repr=False)

    def outside(self, day: date, scenario: str) -> tuple[HourlyDay | None, str | None]:
        """The outside day of ``day`` in a scenario: the forecast first (for both scenarios), else the climatology."""
        if self.forecast is not None:
            found = self.forecast.day(day)
            if found is not None:
                return found, "forecast"
        if self.climatology is not None:
            found = self.climatology.day(day, scenario)
            if found is not None:
                return found, "climatology"
        return None, None

    @property
    def has_data(self) -> bool:
        """True when any outside value is known."""
        return self.forecast is not None or self.climatology is not None


# ---- the greenhouse: heat loss, heat capacity, solar faces and heating --------------------------------------------------


@dataclass(frozen=True, slots=True)
class Heating:
    """The heating of a greenhouse.

    ``state``: ``none`` (no power known), ``power_missing`` (a heating zone without a power and no own power of the
    greenhouse), ``unavailable`` (stage AV: the only power sources are marked as not available, so the check runs as if the
    heating were absent), ``set``. ``power_origin``: ``consumer``, ``auxiliary_heaters`` (heat system) or ``greenhouse`` (the
    greenhouse's own ``heating_power_w``). ``cap_c``: the set temperature the heat system's zone holds (``None``: the
    thermostat holds the requirement under test); ``cap_origin`` ``target``, ``minimum`` or ``season_mode`` (stage Q: the active
    season mode overrides the set temperature; ``cap_mode_id`` names it).
    """

    state: str = "none"
    power_w: float | None = None
    cap_c: float | None = None
    cap_origin: str | None = None
    consumer_name: str | None = None
    power_origin: str | None = None
    note: str | None = None
    #: Stage AV: keyed notes of the power sources that are marked as not available and were left out.
    excluded: tuple[str, ...] = ()
    cap_mode_id: str | None = None


def heating_for(entry_id: str, heat_repos: Iterable[Repository], greenhouse: Greenhouse | None = None) -> Heating:
    """The heating of the greenhouse entry ``entry_id``: the heat system's zone (developer decision 25) with its power
    (``power_limit_w``, else the sum of its auxiliary heaters); without a power there, the greenhouse's own
    ``heating_power_w`` (stage W3-F3). Stage Q: while the active season mode of the greenhouse overrides the heating set
    temperature, that value is the set temperature (``cap_origin`` ``season_mode``)."""
    found = _heating_for(entry_id, heat_repos, greenhouse)
    override = heating_setpoint(greenhouse)
    if override is not None and found.state in ("set", "power_missing"):
        return replace(found, cap_c=override.value, cap_origin="season_mode", cap_mode_id=override.mode_id)
    return found


def _heating_for(entry_id: str, heat_repos: Iterable[Repository], greenhouse: Greenhouse | None) -> Heating:
    """``heating_for`` without the season mode."""
    found = Heating()
    excluded: list[str] = []
    for repo in heat_repos:
        for consumer in repo.list(HeatConsumer):
            if not isinstance(consumer, HeatConsumer) or consumer.archived:
                continue
            if consumer.kind is not HeatConsumerKind.HEATING_ZONE or consumer.target_id != entry_id:
                continue
            power, origin = consumer.power_limit_w, "consumer"
            if power is None:
                mine = [h for h in repo.list(AuxiliaryHeater) if isinstance(h, AuxiliaryHeater) and not h.archived and consumer.id in h.consumer_ids]
                excluded.extend(excluded_notes("auxiliary_heater", mine))
                heaters = [h.power_w for h in mine if is_available(h) and h.power_w]
                power, origin = (sum(heaters), "auxiliary_heaters") if heaters else (None, None)
            cap, cap_origin = consumer.target_temperature_c, "target"
            if cap is None:
                cap, cap_origin = consumer.min_temperature_c, "minimum"
            found = Heating(
                "set" if power else "power_missing", power or None, cap, cap_origin if cap is not None else None,
                consumer.name, origin,
            )  # fmt: skip
            break
        if found.state != "none":
            break
    if found.state != "set" and greenhouse is not None and greenhouse.heating_power_w:
        if greenhouse.heating_available is not False:
            return Heating(
                "set", greenhouse.heating_power_w, found.cap_c, found.cap_origin, found.consumer_name, "greenhouse",
                greenhouse.heating_power_note, tuple(excluded),
            )  # fmt: skip
        excluded.append(excluded_note("greenhouse_heating", greenhouse.name, greenhouse.heating_available_note))
    if found.state != "set" and excluded:
        # nothing available is left: as if the heating were absent (no thermostat set temperature either), said so
        return Heating("unavailable", None, None, None, found.consumer_name, None, None, tuple(excluded))
    return replace(found, excluded=tuple(excluded)) if excluded else found


@dataclass(frozen=True, slots=True)
class GreenhouseThermal:
    """What the inside temperature needs: H as a range (``None`` = unknown bound), C, the solar faces and the heating.

    ``field``: the open-air mode (inside = outside; no envelope, no heating), used for the reality check.
    """

    h_low: float | None
    h_high: float | None
    h_origin: str | None
    heating: Heating
    causes: tuple[str, ...] = ()
    capacity: HeatCapacity | None = None
    faces: tuple[SolarFaceRow, ...] = ()
    field: bool = False

    @classmethod
    def field_conditions(cls) -> GreenhouseThermal:
        """Open air: inside = outside, no heating."""
        return cls(None, None, "field", Heating(), field=True)

    @property
    def c_wh_per_k(self) -> float | None:
        """C used by the model (``None``: hourly steady state)."""
        return self.capacity.value if self.capacity is not None else None

    def solar(self) -> tuple[tuple[SolarFace, ...], tuple[str, ...]]:
        """The faces with a known g (as model faces) and the keys of the faces without one."""
        known = tuple(SolarFace(f.key, f.g_value * f.area_m2, f.tilt_deg, f.azimuth_deg) for f in self.faces if f.g_value is not None)
        return known, tuple(f.key for f in self.faces if f.g_value is None)


def greenhouse_thermal(greenhouse: Greenhouse | None, entry_id: str, heat_repos: Iterable[Repository]) -> GreenhouseThermal:
    """H of the greenhouse (own value, else the envelope without wind), C, the solar faces and the heating."""
    heating = heating_for(entry_id, heat_repos, greenhouse)
    if greenhouse is None:
        return GreenhouseThermal(None, None, None, heating, ("the greenhouse entry has no greenhouse",))
    env = compute_envelope(greenhouse)
    used = env.value.h_used if env.value is not None else None
    capacity = heat_capacity_estimate(greenhouse)
    faces = solar_face_rows(greenhouse)
    if used is None or used.low is None:
        return GreenhouseThermal(None, None, None, heating, ("the heat loss coefficient H of the greenhouse is unknown",), capacity, faces)
    origin = env.value.h_used_origin if env.value is not None else None
    causes = () if used.high is not None else ("the upper end of H is unknown",)
    return GreenhouseThermal(used.low, used.high, origin, heating, causes, capacity, faces)


@dataclass(frozen=True, slots=True)
class ClimateContext:
    """The outside data, per greenhouse entry its thermal data, and a memo of simulated days (shared, not compared)."""

    inputs: ClimateInputs
    thermals: Mapping[str, GreenhouseThermal]
    memo: dict[Any, Any] = field(default_factory=dict, compare=False, repr=False)

    def thermal(self, entry_id: str | None) -> GreenhouseThermal | None:
        """The thermal data of the entry, else of the first greenhouse."""
        if entry_id is not None and entry_id in self.thermals:
            return self.thermals[entry_id]
        return next(iter(self.thermals.values()), None)


def climate_context(
    inputs: ClimateInputs, entries: Mapping[str, Repository], heat_repos: Sequence[Repository], memo: dict[Any, Any] | None = None
) -> ClimateContext:  # fmt: skip
    """The context of the greenhouse entries (``entries``: entry id -> its store) with the heat systems' stores."""
    thermals: dict[str, GreenhouseThermal] = {}
    for entry_id, repo in entries.items():
        greenhouses = [g for g in repo.list(Greenhouse) if isinstance(g, Greenhouse) and not g.archived]
        if greenhouses:
            thermals[entry_id] = greenhouse_thermal(greenhouses[0], entry_id, heat_repos)
    return ClimateContext(inputs, thermals, memo if memo is not None else {})


# ---- inside, simulated ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Inside:
    """Inside minimum and mean of a day (degC) and where the outside day came from."""

    minimum: float
    mean: float
    source: str
    #: Highest hourly value (stage IW; ``None`` where not simulated).
    maximum: float | None = None


def _house(thermal: GreenhouseThermal, h: float, settings: ClimateSettings) -> HouseModel:
    faces, _unknown = thermal.solar()
    return HouseModel.of(h, thermal.c_wh_per_k, faces, settings.albedo)


def _beam(context: ClimateContext, house: HouseModel, index: int) -> tuple[float, ...]:
    sun = context.inputs.sun
    if sun is None or not house.faces:
        return (0.0,) * 24
    key = ("beam", house.faces, index)
    found = context.memo.get(key)
    if found is None:
        found = context.memo[key] = beam_factors(house.faces, sun, index)
    return found


def inside_day(  # noqa: PLR0913
    context: ClimateContext, thermal: GreenhouseThermal, day: date, scenario: str, h: float | None, vent: float | None,
    setpoint: float | None = None, power: float = 0.0,
) -> Inside | None:  # fmt: skip
    """The inside minimum and mean of ``day`` in a scenario for the H end ``h`` (``None``: unknown)."""
    inputs = context.inputs
    outside, source = inputs.outside(day, scenario)
    if outside is None or source is None:
        return None
    if thermal.field:
        return Inside(outside.min_temp, outside.mean_temp, source, max(outside.temp))
    if h is None or h <= 0:
        return None
    house = _house(thermal, h, inputs.settings)
    if source == "forecast":
        fc = inputs.forecast
        key = ("fc", house, vent, setpoint, power, inputs.settings.spin_up_days)
        results = context.memo.get(key)
        if results is None:
            days = [d for d in fc.days if d is not None]  # type: ignore[union-attr]
            dates = [d for d, x in zip(fc.dates, fc.days, strict=True) if x is not None]  # type: ignore[union-attr]
            beams = [_beam(context, house, day_index(d)) for d in dates]
            sims = simulate_sequence(days, beams, house, vent, setpoint, power, inputs.settings.spin_up_days)
            results = context.memo[key] = dict(zip(dates, sims, strict=True))
        found = results.get(day)
        return Inside(found.minimum, found.mean, source, found.maximum) if found is not None else None
    index = day_index(day)
    key = ("cl", index, scenario, house, vent, setpoint, power, inputs.settings.spin_up_days)
    found = context.memo.get(key)
    if found is None:
        sim = simulate_day(outside, _beam(context, house, index), house, vent, setpoint, power, inputs.settings.spin_up_days)
        found = context.memo[key] = Inside(sim.minimum, sim.mean, source, sim.maximum)
    return found


# ---- the crop ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CropNeeds:
    """Temperature needs of a crop (degC, (lenient, strict) ranges; ``None`` = no source) and their basis.

    ``tender``: ``True`` gated by frost (frost rule "after the last frost", frost-sensitive, or a sourced numeric frost
    limit ``frost_limit``, stage R3), ``False`` not (a hardy frost rule or frost class), ``None`` unknown. ``vent_c``: the ventilation temperature from the crop's optimum.
    """

    crop_id: str
    tender: bool | None = None
    frost_basis: str | None = None
    plant_out_night: tuple[float, float] | None = None
    plant_out_soil: tuple[float, float] | None = None
    raising_night: tuple[float, float] | None = None
    germination_min: tuple[float, float] | None = None
    germination_days: int | None = None
    germination_days_origin: str | None = None
    growth_min: tuple[float, float] | None = None
    vent_c: float | None = None
    vent_origin: str | None = None
    basis: tuple[str, ...] = ()
    #: Sourced numeric frost limit (lenient, strict) in degC of a crop that is not tender (stage R3); ``None`` = none.
    frost_limit: tuple[float, float] | None = None

    @property
    def frost_gate(self) -> tuple[float, float] | None:
        """The (lenient, strict) frost gate: 0 degC for a tender crop, else the sourced limit, else ``None`` (not checked)."""
        if self.tender:
            return self.frost_limit or (FROST_C, FROST_C)
        return None

    def known(self, sown_in_slot: bool) -> bool:  # noqa: FBT001
        """True when a gate of this way of starting is known (a known frost class counts: it says whether frost gates)."""
        if self.tender is not None:
            return True
        if sown_in_slot:
            return self.raising_night is not None or self.germination_min is not None
        return self.plant_out_night is not None

    def unchecked(self, sown_in_slot: bool = False) -> tuple[str, ...]:  # noqa: FBT001, FBT002
        """Codes of the gates without a source or without the data to check them (named, never assumed)."""
        out = []
        if not self.tender:  # no frost gate applies: a hardy/moderate class or no class carries no sourced limit (never an ok)
            out.append("frost")
        if sown_in_slot:
            if self.raising_night is None:
                out.append("raising_night")
            if self.germination_min is None:
                out.append("germination_min")
        else:
            if self.plant_out_night is None:
                out.append("plant_out_night")
            if self.plant_out_soil is not None:
                out.append("plant_out_soil")  # sourced, but no root-zone temperature is known
        return tuple(out)


def _pair(minimum: float | None, maximum: float | None) -> tuple[float, float] | None:
    if minimum is None and maximum is None:
        return None
    low = minimum if minimum is not None else maximum
    high = maximum if maximum is not None else minimum
    return (min(low, high), max(low, high))  # type: ignore[type-var]


def _strictest(origins: Iterable[Any], stage: str | None = None) -> tuple[float, float] | None:
    found = None
    for origin in origins:
        if stage is not None and origin.field.partition(".")[2] != stage:
            continue
        pair = _pair(origin.minimum, origin.maximum)
        if pair is not None and (found is None or pair[1] > found[1]):
            found = pair
    return found


def crop_needs(glob: Repository, crop: Crop, variety: CropVariety | str | None = None) -> CropNeeds:  # noqa: C901
    """The sourced temperature needs of a crop (own value first; see ``core/crop_values``)."""
    effective = effective_crop(glob, crop, variety)
    plant = effective.crop
    basis: list[str] = []
    values = climate_values(glob, crop, variety)
    growth = None
    if plant.climate.air_temperature_min is not None:
        growth = (plant.climate.air_temperature_min, plant.climate.air_temperature_min)
        basis.append(note("climate.growth_minimum_information_only", minimum=growth[1]))
    plant_out = _strictest(values.get(Quantity.PLANT_OUT_NIGHT_MIN, ()))
    if plant_out is not None:
        basis.append(note("climate.planting_out_night_minimum", low=plant_out[0], high=plant_out[1]))
    soil = _strictest(values.get(Quantity.PLANT_OUT_SOIL_MIN, ()))
    raising = _strictest(values.get(Quantity.NIGHT_TEMPERATURE_MIN, ()), "transplant_production") or _strictest(
        o for o in values.get(Quantity.NIGHT_TEMPERATURE_MIN, ()) if o.field.partition(".")[2] != "planting_out"
    )
    germ = _strictest(values.get(Quantity.GERMINATION_TEMPERATURE_MIN, ()))
    days = [
        v.maximum if v.maximum is not None else v.minimum for v in registry_values_of(glob, crop.id)
        if v.quantity is Quantity.GERMINATION_DAYS and v.phase_id is None and v.variety_id is None
        and (v.maximum is not None or v.minimum is not None)
    ]  # fmt: skip
    germ_days, germ_origin = (math.ceil(max(days)), "registry") if days else (None, None)  # type: ignore[type-var]
    rules = {t.value for t in traits_for(plant, kind=CropTraitKind.PLANT_OUT_FROST_RULE)}
    sensitivity = plant.climate.frost_sensitivity
    tender: bool | None = None
    frost_basis = None
    if PlantOutFrostRule.AFTER_LAST_FROST.value in rules:
        tender, frost_basis = True, "plant_out_frost_rule"
    elif sensitivity is FrostSensitivity.SENSITIVE:
        tender, frost_basis = True, "frost_sensitivity"
    elif rules or sensitivity is not None:
        tender, frost_basis = False, "plant_out_frost_rule" if rules else "frost_sensitivity"
    frost_limit = None
    own_limit = plant.climate.frost_limit
    if own_limit is not None:
        # stage B2: the user's own frost limit is the frost gate; it wins over the class, the planting-out rule and a sourced
        # limit (own values first), also where it is below the 0 degC gate of a tender crop
        tender, frost_basis, frost_limit = True, "own_frost_limit", (own_limit, own_limit)
        basis.append(note("climate.own_frost_limit", limit=own_limit))
    elif not tender:  # a tender crop keeps the 0 degC gate (a sourced limit below 0 would loosen it)
        frost_limit = _strictest(values.get(Quantity.FROST_TOLERANCE_MIN, ()))
        if frost_limit is not None:
            tender, frost_basis = True, "frost_tolerance_min"
            # no text key of its own (the panel carries a text per key): the hardy note names the sourced limit as its reason
            basis.append(note("climate.hardy_enough_to_go_out", reason=f"frost_tolerance_min {frost_limit[0]:g} to {frost_limit[1]:g} degC"))
    if tender and frost_limit is None:
        basis.append(note("climate.planted_out_after_last_frost"))
    elif tender is False:
        basis.append(note("climate.hardy_enough_to_go_out", reason=', '.join(sorted(rules)) or sensitivity))
    vent, vent_origin = None, None
    for quantity in (Quantity.DAY_TEMPERATURE_OPTIMUM, Quantity.AIR_TEMPERATURE_OPTIMUM):
        pair = _strictest(values.get(quantity, ()))
        if pair is not None:
            vent, vent_origin = pair[1], quantity.value
            break
    return CropNeeds(
        crop.id, tender, frost_basis, plant_out, soil, raising, germ, germ_days, germ_origin, growth, vent, vent_origin,
        tuple(basis), frost_limit,
    )  # fmt: skip


# ---- the check ------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class StartWindow:
    """What is checked from a start day: the days to the first harvest (``None`` = unknown) and whether it is sown there."""

    start: date
    days_to_first_harvest: int | None
    sown_in_slot: bool = False


@dataclass(frozen=True, slots=True)
class _Gate:
    code: str
    scenario: str
    metric: str  # min | mean
    lenient: float
    strict: float
    days: int


def _gates(needs: CropNeeds, window: StartWindow, settings: ClimateSettings) -> list[_Gate]:
    young = settings.young_plant_days
    harvest = window.days_to_first_harvest if window.days_to_first_harvest is not None else young
    out: list[_Gate] = []
    if needs.frost_gate is not None:
        out.append(_Gate("frost", COLD, "min", *needs.frost_gate, max(harvest, 1)))
    if window.sown_in_slot:
        if needs.raising_night is not None:
            out.append(_Gate("raising_night", TYPICAL, "min", *needs.raising_night, max(young, 1)))
        if needs.germination_min is not None:
            out.append(_Gate("germination_min", TYPICAL, "mean", *needs.germination_min, needs.germination_days or settings.germination_days))
    elif needs.plant_out_night is not None:
        out.append(_Gate("night_min", TYPICAL, "min", *needs.plant_out_night, max(young, 1)))
    return out


def _vent(needs: CropNeeds, settings: ClimateSettings) -> float:
    return needs.vent_c if needs.vent_c is not None else settings.vent_default_c


def _setpoint(gate: _Gate, heating: Heating) -> float:
    return min(gate.strict, heating.cap_c) if heating.cap_c is not None else gate.strict


def _code(gate: _Gate) -> str:
    return f"{gate.code}:{gate.strict:g}" if gate.lenient == gate.strict else f"{gate.code}:{gate.lenient:g}:{gate.strict:g}"


@dataclass(frozen=True, slots=True)
class DayCheck:
    """One day of a window: the gates checked, the outside source and minimum, the inside (pessimistic, optimistic)
    value per gate and the status of the day."""

    day: date
    gates: tuple[str, ...]
    source: str | None
    outside_min: float | None
    inside: tuple[tuple[float | None, float | None], ...]
    status: str
    failing: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class WindowCheck:
    """The check of a start: the status of the window, its days and the failing gates."""

    start: date
    end: date
    status: str
    days: tuple[DayCheck, ...]
    failing: tuple[str, ...]
    causes: tuple[str, ...] = ()


def _pass(value: float, threshold: float) -> bool:
    return value >= threshold - 1e-9


def check_window(  # noqa: C901, PLR0912
    needs: CropNeeds, window: StartWindow, context: ClimateContext, thermal: GreenhouseThermal, power: float = 0.0,
) -> WindowCheck:  # fmt: skip
    """Check every day of the window from ``window.start`` with the heating power ``power`` (0: unheated)."""
    settings = context.inputs.settings
    gates = _gates(needs, window, settings)
    if not gates:
        return WindowCheck(window.start, window.start, UNKNOWN, (), (), ("no temperature requirement of the crop applies",))
    vent = _vent(needs, settings)
    length = max(g.days for g in gates)
    days: list[DayCheck] = []
    causes: list[str] = []
    for offset in range(length):
        day = window.start + timedelta(days=offset)
        active = [g for g in gates if offset < g.days]
        status = OK
        failing: list[str] = []
        insides: list[tuple[float | None, float | None]] = []
        source = None
        outside_min = None
        for gate in active:
            setpoint = _setpoint(gate, thermal.heating) if power > 0 else None
            pess = inside_day(context, thermal, day, gate.scenario, thermal.h_high, vent, setpoint, power)
            opt = inside_day(context, thermal, day, gate.scenario, thermal.h_low, vent, setpoint, power)
            outside, source = context.inputs.outside(day, gate.scenario)
            if outside is not None and outside_min is None:
                outside_min = outside.min_temp
            pick = (lambda r: None if r is None else (r.minimum if gate.metric == "min" else r.mean))  # noqa: E731
            p, o = pick(pess), pick(opt)
            insides.append((p, o))
            if outside is None:
                status = max(status, UNKNOWN, key=_RANK.__getitem__)
                continue
            if p is None and o is None:  # H unknown at both ends: the inside is at least the outside without heating
                floor = outside.min_temp if gate.metric == "min" else outside.mean_temp
                if _pass(floor, gate.strict):
                    continue
                failing.append(_code(gate))
                status = max(status, UNKNOWN, key=_RANK.__getitem__)
                continue
            lower = p if p is not None else o
            if _pass(lower, gate.strict) and p is not None:  # type: ignore[arg-type]
                continue
            failing.append(_code(gate))
            if o is not None and not _pass(o, gate.lenient):
                status = max(status, TOO_COLD, key=_RANK.__getitem__)
            elif p is not None and o is not None:
                status = max(status, BORDERLINE, key=_RANK.__getitem__)
            else:
                status = max(status, UNKNOWN, key=_RANK.__getitem__)
        days.append(DayCheck(day, tuple(g.code for g in active), source, outside_min, tuple(insides), status, tuple(failing)))
    status = max((d.status for d in days), key=_RANK.__getitem__)
    failing_all = tuple(dict.fromkeys(f for d in days for f in d.failing))
    if any(d.source is None for d in days):
        causes.append(note("climate.outside_temperatures_unknown_some_days"))
    return WindowCheck(window.start, days[-1].day, status, tuple(days), failing_all, tuple(causes))


def find_earliest(
    needs: CropNeeds, window: StartWindow, context: ClimateContext, thermal: GreenhouseThermal, last: date, power: float = 0.0,
) -> date | None:  # fmt: skip
    """The first start from ``window.start`` to ``last`` whose whole window can be planted (ok or borderline)."""
    day = window.start
    while day <= last:
        check = check_window(needs, replace(window, start=day), context, thermal, power)
        if check.status in _PLANTABLE:
            return day
        if check.status == UNKNOWN and not check.failing:
            return None  # the data run out: a later start cannot be told either
        # every gate's window begins at the start: a later start up to a blocking day still contains it
        day = max(d.day for d in check.days if d.status not in _PLANTABLE) + timedelta(days=1)
    return None


def _ceil_step(value: float) -> float:
    return float(math.ceil(value / POWER_STEP_W - 1e-9) * POWER_STEP_W)


def needed_power(needs: CropNeeds, window: StartWindow, context: ClimateContext, thermal: GreenhouseThermal) -> float | None:
    """The smallest heating power (W, rounded up to 10 W) that makes every gate of the window ok at the pessimistic end
    (H high), with the thermostat holding each gate's strict value; 0 when no heating is needed, ``None`` unknown."""
    if thermal.field or thermal.h_high is None:
        return None
    settings = context.inputs.settings
    vent = _vent(needs, settings)
    best = 0.0
    tasks: list[tuple[float, date, _Gate]] = []
    for gate in _gates(needs, window, settings):
        for offset in range(gate.days):
            day = window.start + timedelta(days=offset)
            outside, _src = context.inputs.outside(day, gate.scenario)
            if outside is None:
                return None
            upper = thermal.h_high * max(0.0, gate.strict - outside.min_temp)
            tasks.append((upper, day, gate))
    tasks.sort(key=lambda t: -t[0])

    def holds(day: date, gate: _Gate, power: float) -> bool:
        found = inside_day(context, thermal, day, gate.scenario, thermal.h_high, vent, gate.strict if power > 0 else None, power)
        value = None if found is None else (found.minimum if gate.metric == "min" else found.mean)
        return value is not None and _pass(value, gate.strict)

    for upper, day, gate in tasks:
        if upper <= best or holds(day, gate, best):
            continue
        low, high = best, _ceil_step(upper) + POWER_STEP_W
        while high - low > POWER_STEP_W:
            mid = _ceil_step((low + high) / 2)
            mid = mid if low < mid < high else low + POWER_STEP_W
            if holds(day, gate, mid):
                high = mid
            else:
                low = mid
        best = high
    return _ceil_step(best)


def growth_info(needs: CropNeeds, start: date, context: ClimateContext, thermal: GreenhouseThermal) -> tuple[int | None, int]:
    """(days whose typical inside daily mean, pessimistic end, is below the growth minimum, days counted) over the first
    ``growth_info_days`` without heating; ``None`` without a growth minimum or data."""
    days = context.inputs.settings.growth_info_days
    if needs.growth_min is None or days <= 0:
        return None, days
    vent = _vent(needs, context.inputs.settings)
    slow = 0
    for offset in range(days):
        found = inside_day(context, thermal, start + timedelta(days=offset), TYPICAL, thermal.h_high, vent)
        if found is None:
            return None, days
        if found.mean < needs.growth_min[1] - 1e-9:
            slow += 1
    return slow, days


@dataclass(frozen=True, slots=True)
class ClimateVerdict:
    """The compact answer for a planned start (what the planner and the steps carry).

    ``status`` at the requested start without heating; ``earliest`` the first start from the requested one that can be
    planted without heating (what the planner uses, decision 163; ``None``: none within the horizon, or unknown);
    ``earliest_heated`` the same with the heating power available (``None`` without power or when it does not help);
    ``reason`` the first gate that fails at the requested start (``night_min:10:15.6``, ``frost:0``,
    ``raising_night:15.6``, ``germination_min:10``); ``borderline`` the gate that is only borderline at the start used;
    ``needed_power_w`` the power that makes the requested start ok; ``growth_slow_days`` of ``growth_days`` (information).
    """

    status: str
    requested: date
    earliest: date | None
    earliest_heated: date | None
    reason: str | None
    needed_power_w: float | None
    heating: str
    heating_power_w: float | None = None
    heating_origin: str | None = None
    #: Stage AV: keyed notes of the heating power sources marked as not available that the check left out.
    heating_excluded: tuple[str, ...] = ()
    unchecked: tuple[str, ...] = ()
    causes: tuple[str, ...] = ()
    borderline: str | None = None
    growth_slow_days: int | None = None
    growth_days: int = 0
    model: str = "hourly"

    @property
    def shift(self) -> bool:
        """True when the start must move to ``earliest``."""
        return self.status == TOO_COLD and self.earliest is not None and self.earliest > self.requested


def _model(thermal: GreenhouseThermal) -> str:
    if thermal.field:
        return "field"
    return "hourly" if thermal.c_wh_per_k is not None else "steady"


def verdict(  # noqa: C901, PLR0911
    needs: CropNeeds, window: StartWindow, context: ClimateContext | None, entry_id: str | None, horizon_end: date,
    thermal: GreenhouseThermal | None = None,
) -> ClimateVerdict:  # fmt: skip
    """The verdict for a start (``window.start``) in the greenhouse of ``entry_id`` (or ``thermal``; see ``ClimateVerdict``)."""
    if thermal is None and context is not None:
        thermal = context.thermal(entry_id)
    heating = thermal.heating if thermal is not None else Heating()
    base = {
        "heating": heating.state, "heating_power_w": heating.power_w, "heating_origin": heating.power_origin,
        "heating_excluded": heating.excluded, "unchecked": needs.unchecked(window.sown_in_slot),
    }  # fmt: skip
    if context is None or not context.inputs.has_data:
        causes = context.inputs.causes if context is not None and context.inputs.causes else ("no outside temperatures",)
        return ClimateVerdict(UNKNOWN, window.start, None, None, None, None, causes=tuple(causes), **base)  # type: ignore[arg-type]
    if thermal is None:
        return ClimateVerdict(UNKNOWN, window.start, None, None, None, None, causes=(note(
            "climate.no_greenhouse",
        ),), **base)  # type: ignore[arg-type]
    model = _model(thermal)
    slow, slow_days = growth_info(needs, window.start, context, thermal)
    info = {"growth_slow_days": slow, "growth_days": slow_days, "model": model}
    if not needs.known(window.sown_in_slot):
        return ClimateVerdict(
            UNKNOWN, window.start, None, None, None, None, causes=(note(
                "climate.no_temperature_requirement_crop_has",
            ),), **base, **info  # type: ignore[arg-type]
        )  # fmt: skip
    check = check_window(needs, window, context, thermal)
    causes = list(check.causes)
    if not thermal.field and thermal.h_low is None:
        causes.extend(thermal.causes)
    if not _gates(needs, window, context.inputs.settings):  # only a known "no frost gate": nothing to hold
        return ClimateVerdict(OK, window.start, window.start, None, None, 0.0, causes=tuple(causes), **base, **info)  # type: ignore[arg-type]
    reason = check.failing[0] if check.failing else None
    power = heating.power_w if heating.state == "set" and heating.power_w and not thermal.field else 0.0
    if check.status == UNKNOWN and not check.failing:
        return ClimateVerdict(UNKNOWN, window.start, None, None, None, None, causes=tuple(causes) or ("outside temperatures unknown",), **base, **info)  # type: ignore[arg-type]
    if check.status == OK:
        return ClimateVerdict(OK, window.start, window.start, None, None, 0.0, causes=tuple(causes), **base, **info)  # type: ignore[arg-type]
    need = needed_power(needs, window, context, thermal)
    if check.status == BORDERLINE:  # plantable as wished; ``needed_power_w`` tells what makes it safe
        return ClimateVerdict(
            BORDERLINE, window.start, window.start, None, reason, need, causes=tuple(causes), borderline=reason, **base, **info  # type: ignore[arg-type]
        )  # fmt: skip
    earliest = find_earliest(needs, window, context, thermal, horizon_end)
    heated = find_earliest(needs, window, context, thermal, horizon_end, power) if power else None
    if heated is not None and earliest is not None and heated >= earliest:
        heated = None  # the heating does not bring it forward
    borderline = None
    if earliest is not None:
        at = check_window(needs, replace(window, start=earliest), context, thermal)
        borderline = at.failing[0] if at.status == BORDERLINE and at.failing else None
    if earliest is None:
        causes.append(note("climate.no_start_within_horizon_can"))
    return ClimateVerdict(
        check.status, window.start, earliest, heated, reason, need, causes=tuple(causes), borderline=borderline, **base, **info  # type: ignore[arg-type]
    )  # fmt: skip


# ---- existing plantings ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PlantingRisk:
    """A cold day ahead for a planting: the first such day, the kind (``frost``, ``night_min``, ``growth_stops``), the
    threshold, the pessimistic inside minimum (the mean for ``growth_stops``) and the outside minimum (mean)."""

    planting_id: str
    crop_id: str
    day: date
    kind: str
    threshold_c: float
    inside_c: float
    outside_c: float
    days: int


#: ``frost_unchecked``: the crop has no sourced frost limit, so no frost risk can be told (a not-checked note, last).
_KIND_ORDER = ("frost", "night_min", "growth_stops", "frost_unchecked")


def planting_risks(  # noqa: C901, PLR0913
    glob: Repository, repo: Repository, context: ClimateContext, thermal: GreenhouseThermal | None, today: date,
    zone: Any = None,
) -> list[PlantingRisk]:  # fmt: skip
    """Forecast days (not the climatology) whose pessimistic inside value falls below a need of an active planting,
    with the heating as it is (its power, holding the threshold or the zone's set temperature).

    Per planting the most severe kind (frost, then the planting-out night minimum's permissive end while young, then
    the growth minimum: "growth stops") with its first day and the number of such days. Without a forecast: nothing.
    """
    forecast = context.inputs.forecast
    if forecast is None or thermal is None:
        return []
    days = [d for d in forecast.dates if d >= today and forecast.day(d) is not None]
    if not days:
        return []
    heating = thermal.heating
    power = heating.power_w if heating.state == "set" and heating.power_w else 0.0
    out: list[PlantingRisk] = []
    for planting in repo.list(Planting):
        if not isinstance(planting, Planting) or planting.archived or planting.status is not PlantingStatus.ACTIVE:
            continue
        try:
            crop = glob.get(Crop, planting.crop_id)
        except Exception:  # noqa: BLE001 - a planting of a missing crop has no needs
            continue
        if not isinstance(crop, Crop):
            continue
        needs = crop_needs(glob, crop, planting.variety)
        vent = _vent(needs, context.inputs.settings)
        started = first_start(repo, planting.id)
        if started is not None and zone is not None:
            started = started.astimezone(zone)
        start_day = started.date() if started is not None else None
        found: dict[str, list[tuple[date, float, float, float]]] = {}
        for day in days:
            outside = forecast.day(day)
            young = start_day is not None and (day - start_day).days < context.inputs.settings.young_plant_days
            checks: list[tuple[str, float, str]] = []
            if needs.frost_gate is not None:  # the lenient end of a sourced limit (no alarm above the damage range's lowest end)
                checks.append(("frost", needs.frost_gate[0], "min"))
            if needs.plant_out_night is not None and young:
                checks.append(("night_min", needs.plant_out_night[0], "min"))
            if needs.growth_min is not None:
                checks.append(("growth_stops", needs.growth_min[1], "mean"))
            for kind, threshold, metric in checks:
                setpoint = (min(threshold, heating.cap_c) if heating.cap_c is not None else threshold) if power else None
                inside = inside_day(context, thermal, day, COLD, thermal.h_high, vent, setpoint, power)
                if inside is None or outside is None:
                    continue
                value = inside.minimum if metric == "min" else inside.mean
                bad = value < threshold - 1e-9
                if bad:
                    t_out = outside.min_temp if metric == "min" else outside.mean_temp
                    found.setdefault(kind, []).append((day, threshold, value, t_out))
        for kind in _KIND_ORDER:
            if kind in found:
                first = found[kind][0]
                out.append(PlantingRisk(planting.id, crop.id, first[0], kind, first[1], round(first[2], 1), round(first[3], 1), len(found[kind])))
                break
        else:
            if not needs.tender:  # nothing found, but frost was not checked: never a silent "no risk"
                out.append(PlantingRisk(planting.id, crop.id, days[0], "frost_unchecked", FROST_C, FROST_C, FROST_C, 1))
    out.sort(key=lambda r: (_KIND_ORDER.index(r.kind), r.day))
    return out


@dataclass(frozen=True, slots=True)
class ClimateMonth:
    """The climate check of a start on one day of a calendar month (``ok``, ``borderline``, ``too_cold`` or ``unknown``).

    Stage C1: ``season_end`` is the first frost day after the first harvest and before the planned end of the harvest (the
    end of the season for this start), ``harvest_days`` the harvest days before it and ``harvest_days_planned`` the planned
    ones; ``None`` when not checked or no frost ends the season early.
    """

    month: int
    start: date
    status: str
    season_end: date | None = None
    harvest_days: int | None = None
    harvest_days_planned: int | None = None


@dataclass(frozen=True, slots=True)
class ClimateWindows:
    """The climate check of a crop over the next twelve months, for the planting windows of module C (stage PR).

    One start per calendar month (the first day; today for the running month) is checked without heating with the same gates as
    ``verdict`` (``check_window``). ``earliest`` / ``earliest_heated`` / ``reason`` / ``status`` are the verdict for today:
    the first start that can be planted without heating, with the available heating, the first gate that fails today and
    the status today. ``reference`` points to the climate result (service ``climate_check`` for this crop).
    """

    crop_id: str
    months: tuple[ClimateMonth, ...]
    requested: date
    status: str = UNKNOWN
    earliest: date | None = None
    earliest_heated: date | None = None
    reason: str | None = None
    entry_id: str | None = None
    causes: tuple[str, ...] = ()
    reference: str = ""
    #: Stage C1: notes on the end of the season (frost before the planned end of the harvest, or not checked).
    notes: tuple[str, ...] = ()

    @property
    def decided(self) -> bool:
        """True when at least one month has a status other than unknown."""
        return any(m.status != UNKNOWN for m in self.months)


def _season_end(
    needs: CropNeeds, start: date, days_to_first_harvest: int | None, days_to_end: int | None, context: ClimateContext,
    thermal: GreenhouseThermal,
) -> tuple[date, int, int] | None:
    """Stage C1: the first frost day between the first harvest and the planned end of the harvest of a start (the season of this
    start ends there), with the harvest days before it and the planned ones; ``None`` when none is found or it is not checked.

    Only the frost gate of the crop, unheated, on the cold scenario as before the first harvest; a day that is borderline or
    too cold for frost ends the season.
    """
    if needs.frost_gate is None or days_to_first_harvest is None or days_to_end is None or days_to_end <= days_to_first_harvest:
        return None
    frost_only = replace(needs, plant_out_night=None, raising_night=None, germination_min=None)
    first = start + timedelta(days=days_to_first_harvest)
    planned = days_to_end - days_to_first_harvest
    check = check_window(frost_only, StartWindow(first, planned), context, thermal)
    for offset, day in enumerate(check.days):
        if day.status in (BORDERLINE, TOO_COLD) and any(f.startswith("frost") for f in day.failing):
            return day.day, offset, planned
    return None


def climate_windows(  # noqa: PLR0913
    crop_id: str, needs: CropNeeds, context: ClimateContext | None, entry_id: str | None, today: date,
    days_to_first_harvest: int | None, *, sown_in_slot: bool = False, thermal: GreenhouseThermal | None = None,
    days_to_end: int | None = None,
) -> ClimateWindows:
    """The climate check of the next twelve month starts (see ``ClimateWindows``); nothing is invented.

    Without outside data, greenhouse or a temperature requirement of the crop every month is ``unknown``.

    Stage C1, the end of the season: with ``days_to_end`` (the planned end of the harvest, from the harvest duration) a start
    whose window passes is also checked for frost from its first harvest to that end (``_season_end``). When frost ends the
    season before the planned end, the month becomes ``borderline`` (plantable, said: only part of the harvest fits) and names
    the day; it never becomes ``too_cold`` (a frost that ends the harvest does not forbid the start; owner verdict on stage
    W3-F2). The status of today follows the same rule; ``earliest`` and the heated start are the verdict's, unchanged.
    """
    reference = f"climate_check:{crop_id}"
    starts = [date(today.year + (today.month - 1 + i) // 12, (today.month - 1 + i) % 12 + 1, 1) for i in range(12)]
    starts[0] = today
    if context is None or not context.inputs.has_data:
        causes = context.inputs.causes if context is not None and context.inputs.causes else ("no outside temperatures",)
        return ClimateWindows(crop_id, tuple(ClimateMonth(d.month, d, UNKNOWN) for d in starts), today, causes=tuple(causes),
                              entry_id=entry_id, reference=reference)
    if thermal is None:
        thermal = context.thermal(entry_id)
    if thermal is None:
        return ClimateWindows(crop_id, tuple(ClimateMonth(d.month, d, UNKNOWN) for d in starts), today, entry_id=entry_id,
                              causes=(note("climate.no_greenhouse"),), reference=reference)
    window = StartWindow(today, days_to_first_harvest, sown_in_slot)
    if not needs.known(sown_in_slot):
        return ClimateWindows(crop_id, tuple(ClimateMonth(d.month, d, UNKNOWN) for d in starts), today, entry_id=entry_id,
                              causes=(note("climate.no_temperature_requirement_crop_has"),), reference=reference)
    built: list[ClimateMonth] = []
    shortened: list[ClimateMonth] = []
    for d in starts:
        status = check_window(needs, StartWindow(d, days_to_first_harvest, sown_in_slot), context, thermal).status
        month = ClimateMonth(d.month, d, status)
        if status in (OK, BORDERLINE):
            end = _season_end(needs, d, days_to_first_harvest, days_to_end, context, thermal)
            if end is not None:
                month = ClimateMonth(d.month, d, BORDERLINE, end[0], end[1], end[2])
                shortened.append(month)
        built.append(month)
    months = tuple(built)
    found = verdict(needs, window, context, entry_id, today + timedelta(days=365), thermal)
    status_today = found.status
    if status_today == OK and months[0].season_end is not None:
        status_today = BORDERLINE
    notes: list[str] = []
    if needs.frost_gate is None:
        pass  # no frost gate: nothing ends the season by frost here (the frost check is named as not checked elsewhere)
    elif days_to_end is None or days_to_first_harvest is None:
        notes.append(note("climate.season_end_not_checked"))
    else:
        notes.append(note("climate.season_end_checked"))
        for m in shortened:
            notes.append(note(
                "climate.season_ends_early", start=m.start.isoformat(), day=m.season_end.isoformat() if m.season_end else "-",
                days=m.harvest_days, planned=m.harvest_days_planned,
            ))  # fmt: skip
    return ClimateWindows(
        crop_id, months, today, status_today, found.earliest, found.earliest_heated, found.reason, entry_id, tuple(found.causes), reference,
        tuple(notes),
    )  # fmt: skip
