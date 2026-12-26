"""EMHASS step 2 (stage E2): an electric heater of the greenhouse as an EMHASS thermal deferrable load. Pure, no Home Assistant.

Owner decisions of 2026-11-05: the electric floor heating mat of the greenhouse (and any other electric heat source of it) is offered
to EMHASS as a thermal deferrable load. The integration never calls EMHASS and never edits its configuration: it publishes, per
heater with an EMHASS setting, the thermal parameters EMHASS needs (``def_load_config[N].thermal_config``) and adds a heater section to
the prompt. Nothing is switched by default; the heater control (``core/heater_control.py``) is a separate, gated stage.

EMHASS thermal model (docs v0.18.8, ``thermal_model.md``; the source ``src/emhass/optimization.py`` of the clone of 2026-11-05):
``T[k+1] = T[k] + S * P[k] * heating_rate * dt / P_nom - cooling_constant * dt * (T[k] - T_out[k])``, so ``heating_rate`` is K/h at
nominal power and ``cooling_constant`` 1/h. Where the numbers come from here (never the docs' example values 5.0 and 0.1):

- ``cooling_constant``: the night-cooling calibration (``core/envelope_calibration.py``) fits ``k = H / C`` (1/h) per night and
  ``k = a + b * v`` over the nights. With a wind fit the constant is ``a + b * v_mean`` with ``v_mean`` the mean night wind of the fitted
  nights (developer decision of stage E2: EMHASS takes one constant per run, the integration has no wind forecast of its own, and the
  mean of the measured nights is a value from data; ``a`` alone would be the still-air rate and too low); without a wind fit it is the
  mean ``a`` of the nights. The calibration needs no heat capacity for this. Without a usable fit: the physics derivation ``H / C`` with
  H the user's own heat loss coefficient or the upper end of the envelope's ``H_T + H_V`` (the pessimistic end: more cooling, so the plan
  heats rather too much than too little) and C the user's effective heat capacity. Else unknown.
- ``heating_rate``: ``P_nom / C`` (the heater's nominal electric power, a resistive heater turns all of it into heat in the room, over
  the same effective heat capacity C the calibration uses). Without P or C unknown.
- ``thermal_inertia``: left out. The calibration fits a single-node decay and gives no lag; EMHASS then uses its default 0 (no lag).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, tzinfo
from typing import Any

from .availability import excluded_note, is_available
from .climate_check import crop_needs
from .crop_values import effective_crop
from .emhass import PromptSection
from .envelope_calibration import Calibration
from .light_control import ZonePlanting
from .model.crops import Crop
from .model.greenhouse import Greenhouse, HeatingZone
from .model.heat import AuxiliaryHeater, HeatConsumer, HeatConsumerKind
from .model.planting import Occupancy, Planting, PlantingStatus
from .nutrient_recipes import _phase_of
from .repository import Repository
from .season_overrides import heating_setpoint
from .texts import Note, note

__all__ = [
    "CALIBRATION_DAYS",
    "CALIBRATION_REFRESH",
    "FALLBACK_HYSTERESIS_K",
    "FROST_MARGIN_K",
    "HEATER_KEY_GREENHOUSE",
    "HORIZON_HOURS",
    "MAX_BAND_K",
    "Band",
    "CropLimit",
    "Derived",
    "HeaterSource",
    "HeaterThermal",
    "PromptHeater",
    "SetTemperature",
    "cooling_constant",
    "crop_limits",
    "greenhouse_plantings",
    "heater_prompt_sections",
    "heater_sources",
    "heating_rate",
    "hourly_values",
    "outdoor_forecast",
    "parameter_rows",
    "set_temperature",
    "temperature_band",
]

#: The key of the greenhouse's own heating power (``Greenhouse.heating_power_w``) as a heat source; an auxiliary heater uses its id.
HEATER_KEY_GREENHOUSE = "greenhouse"
#: Developer default (not a sourced value): the heater control switches the heater on below the frost limit plus this margin, and the
#: minimum temperature given to EMHASS is never below it, so the plan keeps away from the point where the frost rule overrides it.
FROST_MARGIN_K = 1.0
#: Developer default: the maximum temperature given to EMHASS lies this far above the minimum (the band EMHASS may float in), unless
#: a crop standing in the greenhouse has a lower maximum air temperature.
MAX_BAND_K = 3.0
#: Developer default: without a followed plan the heater control switches on below the minimum and off from the minimum plus this
#: hysteresis on (never above the maximum); in between it keeps the state.
FALLBACK_HYSTERESIS_K = 1.0
#: Developer default: the hours of the published minimum, maximum and outdoor lists (an EMHASS horizon is usually 24 to 48 h).
HORIZON_HOURS = 48
#: Developer default: the night-cooling calibration behind the cooling constant reads this many days back (the default of the
#: service ``envelope_calibration``) ...
CALIBRATION_DAYS = 30
#: ... and is computed again at most this often (it reads weeks of history of three sensors).
CALIBRATION_REFRESH = timedelta(hours=6)

_SENSE = "heat"


def parameter_rows() -> list[dict[str, object]]:
    """The developer defaults of the heater part with their unit and provenance (shown in the panel)."""
    return [
        {"key": "heater_frost_margin", "value": FROST_MARGIN_K, "unit": "K", "source": "developer default"},
        {"key": "heater_max_band", "value": MAX_BAND_K, "unit": "K", "source": "developer default"},
        {"key": "heater_fallback_hysteresis", "value": FALLBACK_HYSTERESIS_K, "unit": "K", "source": "developer default"},
        {"key": "heater_horizon", "value": HORIZON_HOURS, "unit": "h", "source": "developer default"},
        {"key": "heater_calibration_days", "value": CALIBRATION_DAYS, "unit": "d", "source": "developer default"},
        {"key": "heater_calibration_refresh", "value": CALIBRATION_REFRESH.total_seconds() / 3600, "unit": "h", "source": "developer default"},
    ]


# ---- the heat sources of a greenhouse ----------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HeaterSource:
    """An electric heat source of a greenhouse: the greenhouse's own heating power or an auxiliary heater of a heat system.

    ``power_w``: the nominal electric power (the user's value from the data sheet; ``None`` = not set). ``available``: the availability
    switch of the source (stage AV). ``meter_entity_id``: the electric energy meter of an auxiliary heater (``None`` = none; the
    greenhouse's own heating power has no meter field). ``entity_id``: the entity captured with an auxiliary heater (stage HS).
    """

    key: str
    name: str
    kind: str  # greenhouse | auxiliary_heater
    power_w: float | None
    available: bool
    available_note: str | None = None
    meter_entity_id: str | None = None
    entity_id: str | None = None
    heat_entry_id: str | None = None

    def excluded(self) -> Note:
        """The note that the source is marked as not available."""
        return excluded_note("auxiliary_heater" if self.kind == "auxiliary_heater" else "greenhouse_heating", self.name, self.available_note)

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer."""
        return {
            "key": self.key, "name": self.name, "kind": self.kind, "power_w": self.power_w, "available": self.available,
            "available_note": self.available_note, "meter_entity_id": self.meter_entity_id, "entity_id": self.entity_id,
            "heat_entry_id": self.heat_entry_id,
        }  # fmt: skip


def heater_sources(
    entry_id: str, greenhouse: Greenhouse | None, heat_repos: Iterable[tuple[str, Repository]]
) -> tuple[list[HeaterSource], list[Note]]:
    """The electric heat sources of the greenhouse entry ``entry_id`` and notes on them.

    The auxiliary heaters of every heat system (``(entry id, repository)``) linked to a heat consumer of kind heating zone whose target
    is this greenhouse entry. The greenhouse's own heating power is a heat source only when no auxiliary heater heats the greenhouse:
    it is the fallback of the climate check (``climate_check.heating_for``), and offering both would count the same heat twice.
    """
    found: list[HeaterSource] = []
    seen: set[str] = set()
    for heat_entry_id, repo in heat_repos:
        consumers = {
            c.id for c in repo.list(HeatConsumer)
            if isinstance(c, HeatConsumer) and not c.archived and c.kind is HeatConsumerKind.HEATING_ZONE and c.target_id == entry_id
        }  # fmt: skip
        if not consumers:
            continue
        for heater in repo.list(AuxiliaryHeater):
            if not isinstance(heater, AuxiliaryHeater) or heater.archived or heater.id in seen or not consumers & set(heater.consumer_ids):
                continue
            seen.add(heater.id)
            found.append(HeaterSource(
                key=heater.id, name=heater.name, kind="auxiliary_heater", power_w=heater.power_w, available=is_available(heater),
                available_note=heater.available_note, meter_entity_id=heater.energy_meter_entity, entity_id=heater.entity_id,
                heat_entry_id=heat_entry_id,
            ))  # fmt: skip
    notes: list[Note] = []
    if greenhouse is None:
        return found, notes
    if found:
        if greenhouse.heating_power_w:
            notes.append(note("emhass.heater_own_power_not_offered", names=", ".join(h.name for h in found)))
        return found, notes
    found.append(HeaterSource(
        key=HEATER_KEY_GREENHOUSE, name=greenhouse.name, kind="greenhouse", power_w=greenhouse.heating_power_w,
        available=greenhouse.heating_available is not False, available_note=greenhouse.heating_available_note,
    ))  # fmt: skip
    return found, notes


# ---- the crops standing in the greenhouse --------------------------------------------------------------------------------------


def greenhouse_plantings(repo: Repository, glob: Repository | None, when: datetime) -> tuple[ZonePlanting, ...]:
    """The plantings standing in the greenhouse at ``when`` with the key of their phase (as the light control reads a zone).

    Counted are active plantings and planned ones that already hold a slot (more plantings to cover is the stricter check); the
    phase is the last recorded phase change up to ``when``, else the first phase of the crop (``None`` when neither is known).
    """
    plantings = {
        p.id: p for p in repo.list(Planting)
        if isinstance(p, Planting) and not p.archived and p.status in (PlantingStatus.ACTIVE, PlantingStatus.PLANNED)
    }  # fmt: skip
    found: dict[str, ZonePlanting] = {}
    for occ in repo.list(Occupancy):
        if not isinstance(occ, Occupancy) or occ.archived or occ.planting_id not in plantings or occ.planting_id in found:
            continue
        if not occ.contains(when):
            continue
        planting = plantings[occ.planting_id]
        phase = _phase_of([repo], glob, planting, when) if glob is not None else None
        found[planting.id] = ZonePlanting(planting.id, planting.crop_id, phase)
    return tuple(found.values())


@dataclass(frozen=True, slots=True)
class CropLimit:
    """A temperature limit of one crop standing in the greenhouse: the value (degC), the crop and where the value comes from."""

    value: float
    crop_id: str
    crop_name: str
    basis: str  # the frost basis of ``CropNeeds`` (own_frost_limit, frost_tolerance_min, plant_out_frost_rule ...) or air_temperature_max

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer and the sensor attributes."""
        return {"value": self.value, "crop_id": self.crop_id, "crop_name": self.crop_name, "basis": self.basis}


def crop_limits(
    glob: Repository, plantings: Iterable[ZonePlanting], varieties: Mapping[str, str | None] | None = None
) -> tuple[CropLimit | None, CropLimit | None, list[Note]]:
    """The frost limit and the maximum air temperature of the crops standing in the greenhouse.

    Frost limit: the highest strict (cautious) frost gate of the crops (``climate_check.crop_needs``: the user's own frost limit, a
    sourced ``frost_tolerance_min``, or 0 degC for a crop planted out after the last frost or frost-sensitive); a crop without a frost
    gate (hardy, or nothing known) gives none. Maximum: the lowest ``air_temperature_max`` of the crops (own value, else the registry).
    ``varieties`` maps a planting id to its variety. Notes name the crops without a frost gate.
    """
    crops = {c.id: c for c in glob.list(Crop) if isinstance(c, Crop)}
    frost: CropLimit | None = None
    maximum: CropLimit | None = None
    notes: list[Note] = []
    unknown: list[str] = []
    seen: set[tuple[str, str | None]] = set()
    for planting in plantings:
        variety = (varieties or {}).get(planting.planting_id)
        if (planting.crop_id, variety) in seen:
            continue
        seen.add((planting.crop_id, variety))
        crop = crops.get(planting.crop_id)
        if crop is None:
            unknown.append(planting.crop_id)
            continue
        needs = crop_needs(glob, crop, variety)
        gate = needs.frost_gate
        if gate is not None and (frost is None or gate[1] > frost.value):
            frost = CropLimit(gate[1], crop.id, crop.name, needs.frost_basis or "frost")
        elif gate is None:
            unknown.append(crop.name)
        top = effective_crop(glob, crop, variety).crop.climate.air_temperature_max
        if top is not None and (maximum is None or top < maximum.value):
            maximum = CropLimit(float(top), crop.id, crop.name, "air_temperature_max")
    if unknown:
        notes.append(note("emhass.heater_crops_without_frost_limit", crops=", ".join(sorted(dict.fromkeys(unknown)))))
    return frost, maximum, notes


# ---- the temperatures --------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SetTemperature:
    """The heating set temperature in force (degC) and its origin: ``season_mode`` (stage Q, ``mode_id``), ``consumer_target`` /
    ``consumer_minimum`` (the heat consumer of the greenhouse in a heat system, ``name``) or ``heating_zone`` (a heating zone record of
    the greenhouse, ``name``). ``value`` None = none set."""

    value: float | None
    origin: str | None = None
    name: str | None = None
    mode_id: str | None = None

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer and the sensor attributes."""
        return {"value": self.value, "origin": self.origin, "name": self.name, "mode_id": self.mode_id}


def set_temperature(
    entry_id: str, greenhouse: Greenhouse | None, heat_repos: Iterable[Repository], zones: Iterable[HeatingZone] = ()
) -> SetTemperature:
    """The heating set temperature in force: the season mode's override first (stage Q), else the target (else the minimum) of the
    heat consumer that heats the greenhouse (the same reading as ``climate_check.heating_for``, read here directly so that a heat
    source marked as not available does not hide the set temperature), else the highest target of the greenhouse's heating zones."""
    override = heating_setpoint(greenhouse)
    if override is not None:
        return SetTemperature(override.value, "season_mode", mode_id=override.mode_id)
    for repo in heat_repos:
        for consumer in repo.list(HeatConsumer):
            if not isinstance(consumer, HeatConsumer) or consumer.archived:
                continue
            if consumer.kind is not HeatConsumerKind.HEATING_ZONE or consumer.target_id != entry_id:
                continue
            if consumer.target_temperature_c is not None:
                return SetTemperature(consumer.target_temperature_c, "consumer_target", consumer.name)
            if consumer.min_temperature_c is not None:
                return SetTemperature(consumer.min_temperature_c, "consumer_minimum", consumer.name)
    targets = [z for z in zones if isinstance(z, HeatingZone) and not z.archived and z.target_temperature is not None]
    if targets:
        best = max(targets, key=lambda z: z.target_temperature)  # type: ignore[arg-type, return-value]
        return SetTemperature(best.target_temperature, "heating_zone", best.name)
    return SetTemperature(None)


@dataclass(frozen=True, slots=True)
class Band:
    """The temperature band of a heater (degC): ``minimum`` = the set temperature in force, never below the frost limit plus
    ``FROST_MARGIN_K``; ``maximum`` = ``minimum + MAX_BAND_K`` unless a crop's maximum air temperature is lower. ``frost_floor`` = the
    frost limit plus the margin (the heater control is on below it). ``None`` = not known (``notes`` say why)."""

    minimum: float | None
    maximum: float | None
    minimum_origin: str | None
    maximum_origin: str | None
    frost: CropLimit | None
    frost_floor: float | None
    set_point: SetTemperature
    crop_maximum: CropLimit | None
    notes: tuple[Note, ...] = ()
    #: Stage C2: no crop stands in the greenhouse, so there is no frost floor and the integration gives no frost protection.
    no_crop: bool = False

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer and the sensor attributes."""
        return {
            "minimum": self.minimum, "maximum": self.maximum, "minimum_origin": self.minimum_origin, "maximum_origin": self.maximum_origin,
            "frost_limit": self.frost.as_dict() if self.frost else None, "frost_floor": self.frost_floor,
            "set_temperature": self.set_point.as_dict(), "crop_maximum": self.crop_maximum.as_dict() if self.crop_maximum else None,
            "notes": list(self.notes), "no_crop": self.no_crop,
        }  # fmt: skip


def temperature_band(
    set_point: SetTemperature, frost: CropLimit | None, crop_maximum: CropLimit | None, *, margin: float = FROST_MARGIN_K,
    band: float = MAX_BAND_K, no_crop: bool = False,
) -> Band:
    """The band of a heater from the set temperature, the frost limit and the crops' maximum (see ``Band``).

    A crop maximum at or below the minimum gives no maximum (contradictory: the heater could not keep both), named, never the default
    band instead. ``no_crop`` (stage C2): no crop stands in the greenhouse; the band then says plainly that the integration gives no
    frost protection (the rule itself is unchanged: an owner question is pending).
    """
    notes: list[Note] = []
    floor = frost.value + margin if frost is not None else None
    if frost is None:
        notes.append(note("emhass.heater_no_crop_no_frost_protection" if no_crop else "emhass.heater_no_frost_limit"))
    candidates = [(v, o) for v, o in ((set_point.value, "set_temperature"), (floor, "frost_limit")) if v is not None]
    if not candidates:
        notes.append(note("emhass.heater_minimum_unknown"))
        return Band(None, None, None, None, frost, floor, set_point, crop_maximum, tuple(notes), no_crop)
    minimum, origin = max(candidates, key=lambda c: c[0])
    if origin == "frost_limit" and set_point.value is not None:
        notes.append(note("emhass.heater_set_below_frost", set=set_point.value, floor=round(minimum, 2)))
    maximum: float | None = minimum + band
    max_origin: str | None = "developer_default_band"
    if crop_maximum is not None and crop_maximum.value < maximum:
        if crop_maximum.value <= minimum:
            notes.append(note("emhass.heater_crop_max_below_minimum", crop=crop_maximum.crop_name, maximum=crop_maximum.value, minimum=round(minimum, 2)))
            maximum, max_origin = None, None
        else:
            maximum, max_origin = crop_maximum.value, "crop_maximum"
    return Band(minimum, maximum, origin, max_origin, frost, floor, set_point, crop_maximum, tuple(notes), no_crop)


def _hour_start(moment: datetime, tz: tzinfo) -> datetime:
    local = moment.astimezone(tz)
    return local.replace(minute=0, second=0, microsecond=0)


def hourly_values(now: datetime, tz: tzinfo, value: float | None, hours: int = HORIZON_HOURS) -> list[dict[str, object]]:
    """``hours`` rows ``{"date": ISO time with offset, "value": degC}`` from the start of the current hour (empty when ``value`` is not
    known). The automation resamples them to its own EMHASS step."""
    if value is None:
        return []
    start = _hour_start(now, tz)
    return [{"date": (start + timedelta(hours=i)).astimezone(tz).isoformat(), "value": round(value, 2)} for i in range(hours)]


def outdoor_forecast(block: Mapping[str, Any] | None, now: datetime, tz: tzinfo, hours: int = HORIZON_HOURS) -> list[dict[str, object]]:
    """The hourly 2 m air temperature of an Open-Meteo answer (``hourly`` block, UTC hours as with ``timezone=GMT``) from the start of
    the current hour on, as rows ``{"date": local ISO time with offset, "value": degC}``; hours without a value are left out."""
    if not block:
        return []
    start = _hour_start(now, tz).astimezone(UTC)
    end = start + timedelta(hours=hours)
    rows: list[dict[str, object]] = []
    for stamp, value in zip(block.get("time") or (), block.get("temperature_2m") or (), strict=False):
        try:
            moment = datetime.fromisoformat(str(stamp))
        except ValueError:
            continue
        moment = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
        if not start <= moment < end or not isinstance(value, int | float) or isinstance(value, bool) or not math.isfinite(value):
            continue
        rows.append({"date": moment.astimezone(tz).isoformat(), "value": round(float(value), 2)})
    return rows


# ---- the thermal parameters --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Derived:
    """A derived parameter: ``value`` (``None`` = not known), ``origin`` (``calibration`` or ``physics``) and the inputs it was
    computed from (named, so the panel and the prompt can say where it comes from); ``notes`` say why a value is missing."""

    value: float | None
    origin: str | None = None
    inputs: Mapping[str, object] = field(default_factory=dict)
    notes: tuple[Note, ...] = ()

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer and the sensor attributes."""
        return {
            "value": round(self.value, 5) if self.value is not None else None, "origin": self.origin, "inputs": dict(self.inputs),
            "notes": list(self.notes),
        }  # fmt: skip


def cooling_constant(
    calibration: Calibration | None,
    calibration_causes: Sequence[Note] = (),
    h_w_per_k: float | None = None,
    h_origin: str | None = None,
    capacity_wh_per_k: float | None = None,
) -> Derived:
    """EMHASS ``cooling_constant`` (1/h): the calibration's fit first, else ``H / C``, else unknown (see the module docstring).

    ``h_w_per_k`` is the heat loss coefficient to use (the user's own, or the upper end of the envelope's range) with its origin.
    """
    notes: list[Note] = []
    fit = calibration.fit if calibration is not None else None
    if fit is not None:
        if fit.wind_used and fit.b_per_h_per_m_s is not None and calibration is not None and calibration.mean_wind_m_s is not None:
            value = fit.a_per_h + fit.b_per_h_per_m_s * calibration.mean_wind_m_s
            inputs: dict[str, object] = {
                "a_per_h": round(fit.a_per_h, 5), "b_per_h_per_m_s": round(fit.b_per_h_per_m_s, 5),
                "mean_night_wind_m_s": round(calibration.mean_wind_m_s, 2), "nights_used": calibration.nights_used, "wind_fit": True,
            }  # fmt: skip
        else:
            value = fit.a_per_h
            inputs = {"a_per_h": round(fit.a_per_h, 5), "nights_used": calibration.nights_used if calibration else None, "wind_fit": False}
        if value > 0:
            return Derived(value, "calibration", inputs)
        notes.append(note("emhass.heater_calibration_not_positive", value=round(value, 5)))
    elif calibration_causes:
        notes.append(note("emhass.heater_calibration_unusable", causes=list(calibration_causes)))
    else:
        notes.append(note("emhass.heater_calibration_missing"))
    if h_w_per_k is None:
        notes.append(note("emhass.heater_h_unknown"))
    if capacity_wh_per_k is None:
        notes.append(note("emhass.heater_capacity_unknown"))
    if h_w_per_k is None or capacity_wh_per_k is None or capacity_wh_per_k <= 0 or h_w_per_k <= 0:
        return Derived(None, None, {}, tuple(notes))
    inputs = {"h_w_per_k": round(h_w_per_k, 2), "h_origin": h_origin, "capacity_wh_per_k": capacity_wh_per_k}
    return Derived(h_w_per_k / capacity_wh_per_k, "physics", inputs, tuple(notes))


def heating_rate(power_w: float | None, capacity_wh_per_k: float | None) -> Derived:
    """EMHASS ``heating_rate`` (K/h at nominal power): ``P_nom / C``; unknown without P or C."""
    notes: list[Note] = []
    if power_w is None:
        notes.append(note("emhass.heater_power_unknown"))
    if capacity_wh_per_k is None:
        notes.append(note("emhass.heater_capacity_unknown"))
    if notes or not power_w or not capacity_wh_per_k or power_w <= 0 or capacity_wh_per_k <= 0:
        return Derived(None, None, {}, tuple(notes))
    return Derived(power_w / capacity_wh_per_k, "physics", {"power_w": power_w, "capacity_wh_per_k": capacity_wh_per_k})


@dataclass(frozen=True, slots=True)
class HeaterThermal:
    """What a heater offers to EMHASS now: the thermal parameters with their origin, the start temperature, the band and the hourly
    lists. ``usable``: every value EMHASS needs is known and the heat source is available."""

    key: str
    name: str
    computed_at: datetime
    source: HeaterSource
    heating_rate: Derived
    cooling_constant: Derived
    start_temperature: float | None
    start_entity_id: str | None
    start_origin: str | None  # heater | greenhouse_air (the greenhouse-wide air temperature, when the heater has no sensor of its own)
    band: Band
    min_temperatures: tuple[Mapping[str, object], ...] = ()
    max_temperatures: tuple[Mapping[str, object], ...] = ()
    outdoor_temperatures: tuple[Mapping[str, object], ...] = ()
    notes: tuple[Note, ...] = ()

    def reason(self) -> Note | None:
        """Why the heater offers no usable thermal load now (``None`` = usable), the first missing input."""
        if not self.source.available:
            return self.source.excluded()
        if self.source.power_w is None:
            return note("emhass.heater_power_unknown")
        for derived in (self.heating_rate, self.cooling_constant):
            if derived.value is None:
                return next(iter(derived.notes), None) or note("emhass.heater_parameter_unknown")
        if self.start_temperature is None:
            return next((n for n in self.notes if n.key.startswith("emhass.heater_start")), None) or note("emhass.heater_start_unknown")
        if self.band.minimum is None:
            return next((n for n in self.band.notes if n.key == "emhass.heater_minimum_unknown"), None) or note("emhass.heater_minimum_unknown")
        if self.band.maximum is None:  # the only way: a crop maximum at or below the minimum
            return next((n for n in self.band.notes if n.key == "emhass.heater_crop_max_below_minimum"), None) or note("emhass.heater_minimum_unknown")
        return None

    @property
    def usable(self) -> bool:
        """True when ``reason`` is ``None``."""
        return self.reason() is None

    def as_dict(self) -> dict[str, object]:
        """Plain data for a service answer and the sensor attributes."""
        reason = self.reason()
        return {
            "key": self.key, "name": self.name, "computed_at": self.computed_at.isoformat(), "source": self.source.as_dict(),
            "nominal_power_w": self.source.power_w, "sense": _SENSE,
            "heating_rate": self.heating_rate.as_dict(), "cooling_constant": self.cooling_constant.as_dict(),
            "start_temperature": self.start_temperature, "start_entity_id": self.start_entity_id, "start_origin": self.start_origin,
            "band": self.band.as_dict(), "min_temperatures": [dict(r) for r in self.min_temperatures],
            "max_temperatures": [dict(r) for r in self.max_temperatures],
            "outdoor_temperature_forecast": [dict(r) for r in self.outdoor_temperatures],
            "thermal_inertia": None, "status": "ok" if reason is None else reason.key.rpartition(".")[2], "reason": reason,
            "notes": list(self.notes),
        }  # fmt: skip


# ---- the prompt --------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PromptHeater:
    """One heater as the prompt shows it (plain data; the HA layer fills in the entity ids it knows)."""

    name: str
    load_index: int
    follow: bool
    sensor_entity_id: str | None  # the integration's heater sensor (None = not created yet)
    plan_entity_id: str | None
    status_entity_id: str | None
    control_entity_id: str | None
    nominal_power_w: float | None
    reason: str | None = None  # why the heater offers no usable thermal load (English), None = usable
    no_crop: bool = False  # stage C2: no crop stands in the greenhouse, so the integration gives no frost protection


def heater_prompt_sections(heaters: Sequence[PromptHeater]) -> list[PromptSection]:
    """The sections of step 2 (stage E2): each electric heater of the greenhouse as a thermal deferrable load."""
    if not heaters:
        return []
    usable = [h for h in heaters if h.reason is None]
    unusable = [h for h in heaters if h.reason is not None]
    general = PromptSection("Electric heaters as thermal loads (Hydroponics Manager integration)", (
        "Each heater below is one deferrable load with a THERMAL model: EMHASS keeps the predicted temperature inside a band",
        "and chooses the cheapest steps to heat. Use `def_load_config[N].thermal_config` (since EMHASS v0.10.4) with",
        "`min_temperatures` / `max_temperatures`. Do NOT use `thermal_battery` (it is the heat-pump / storage-tank model with a COP,",
        "not a resistive heater) and do NOT use the legacy `desired_temperatures` / `overshoot_temperature` / `penalty_factor`.",
        "",
        "The integration publishes, per heater, a sensor whose STATE is the minimum temperature in force now (degC) and whose",
        "attributes are:",
        "- `nominal_power_w`: the heater's nominal electric power (W).",
        "- `heating_rate` (K/h at nominal power) and `cooling_constant` (1/h) as numbers, with `heating_rate_origin` /",
        "  `cooling_constant_origin` (calibration = fitted from measured nights, physics = derived from the envelope and the",
        "  heat capacity). They can change; never copy them into the automation.",
        "- `start_temperature` (degC): the measured temperature now.",
        "- `min_temperatures` / `max_temperatures`: one row per hour, {\"date\": ISO time with offset, \"value\": degC}.",
        "- `outdoor_temperature_forecast`: the greenhouse's hourly Open-Meteo forecast in the same row form.",
        "- `status`: `ok` or the reason why the heater offers no usable thermal load.",
        "",
        "Per heater, at its index N, set:",
        "- def_load_config[N] = {\"thermal_config\": {\"heating_rate\": ..., \"cooling_constant\": ..., \"start_temperature\": ...,",
        "  \"sense\": \"heat\", \"min_temperatures\": [...], \"max_temperatures\": [...]}} (all read from the sensor; no",
        "  `thermal_inertia`: the integration has no measured lag, EMHASS then uses its default 0). Keep `{}` at the indices of",
        "  my other loads unless they already have a configuration.",
        "- nominal_power_of_deferrable_loads[N] = attribute `nominal_power_w`.",
        "- operating_hours_of_each_deferrable_load[N] = 0 and start_timesteps / end_timesteps_of_each_deferrable_load[N] = 0:",
        "  EMHASS skips the energy (operating hours) constraint for a load with `thermal_config` and keeps it active from the",
        "  temperature constraints alone (EMHASS `optimization.py`: \"Skip this constraint for special load types ... Thermal loads",
        "  (controlled by temperature targets)\" and \"Thermal loads ... are always active since they're driven by temperature",
        "  constraints, not operating timesteps\"), while operating hours above 0 would still enter its time-window check.",
        "- treat_deferrable_load_as_semi_cont[N] = true (the heater is either off or on at nominal power);",
        "  set_deferrable_load_single_constant[N] = false.",
        "- def_current_state[N] = whether the heater is on now (the control entity is 'on', or a climate entity's hvac mode is 'heat').",
        "",
        "Lists: resample the hourly rows to MY `optimization_time_step` (each step takes the value of the hour it starts in) and",
        "pass exactly `prediction_horizon` values without null. If the rows end early, repeat the last value. EMHASS fills a list",
        "that is too short (or a null in it) with 18.0 degC for the minimum and 26.0 degC for the maximum (`_pad_temp_array` in",
        "`optimization.py`): values that do not belong to this greenhouse, so never let that happen. EMHASS does not check the",
        "first step against the band (it is pinned to `start_temperature`).",
        "",
        "Outdoor temperature: if my EMHASS weather forecast method is `open-meteo`, EMHASS fetches `outdoor_temperature_forecast`",
        "itself; otherwise pass the attribute `outdoor_temperature_forecast` resampled the same way. It is ONE runtime key for all",
        "thermal loads: if I already pass it for another load, keep mine and ask me.",
        "",
        "Publishing: call `publish-data` with a `def_load_config` that has `{\"thermal_config\": {}}` at index N, otherwise EMHASS",
        "does not publish the predicted temperature (`sensor.temp_predictedN`). The plan is `sensor.p_deferrableN` as for the",
        "other loads.",
        "",
        "Protection is done by the integration itself (its heater control is off unless I release it): below the frost limit of",
        "the crops plus a margin the heater is on, above the maximum it is off, whatever the plan says. If the heater sensor's",
        "status is not `ok`, leave `def_load_config[N]` as `{}` and pass 0 operating hours at N for that run.",
    ))  # fmt: skip
    rows: list[str] = []
    for heater in usable:
        rows += [
            f"Heater '{heater.name}': deferrable load index N = {heater.load_index}",
            f"- heater sensor of the integration: {heater.sensor_entity_id or 'not created yet (reload the integration after saving the setting)'}",
            "- nominal power now: " + ("not known" if heater.nominal_power_w is None else f"{heater.nominal_power_w:g} W")
            + " (read it from the sensor, it can change)",
            f"- EMHASS plan sensor the integration reads: {heater.plan_entity_id or 'not assigned yet'}"
            + (f"; status sensor: {heater.status_entity_id}" if heater.status_entity_id else "; status sensor: not assigned (optional)"),
            f"- control entity (for def_current_state): {heater.control_entity_id or 'not chosen yet'}",
            f"- follow mode in the integration: {'on' if heater.follow else 'off (the plan is shown but not followed yet)'}",
            *(
                ["- frost protection by the integration: NONE now. No crop stands in the greenhouse, and the frost floor comes from",
                 "  the crops standing in it; the minimum is the set temperature alone. Do not assume a frost floor for this heater."]
                if heater.no_crop else []
            ),
            "",
        ]
    if not usable:
        rows.append("No heater offers a usable thermal load yet.")
    sections = [general, PromptSection("Heaters with a thermal load", tuple(rows))]
    if unusable:
        sections.append(PromptSection("Heaters without a usable thermal load (do not add them as thermal loads yet)", tuple(
            f"- '{h.name}' (index {h.load_index}): {h.reason}" for h in unusable
        )))  # fmt: skip
    return sections
