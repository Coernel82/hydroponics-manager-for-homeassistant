"""Crop conditions from registry quantities that no gate used before (stage NR, pure): root zone, VPD, plants per m2.

Each check compares a current reading with a sourced range and says ``not_checked`` (with a keyed reason) when the range or the
reading is missing; nothing is assumed. Only registry values (without a context) form a range; source values that exist but
were not adopted (trial settings, contradictory ones) are counted and named, never used as a limit.

- Root zone (``root_zone_temperature_min`` / ``_optimum`` / ``_max``): the solution temperature of the circuit against the
  range. A minimum and a maximum are ranges lenient..strict as for planting out; the optimum is the band the crop likes.
- VPD (``vpd``): the air VPD from the air temperature and humidity of the greenhouse against the crop's range.
- Plants per m2 (``plants_per_m2``): information for the planner, with the growing method the source names.
"""

from __future__ import annotations

from dataclasses import dataclass

from .crop_values import SourceRef, registry_values_of, source_ref
from .errors import DomainError
from .model.crops import Crop, Quantity, RegistryValue, Source, SourceValue
from .repository import Repository
from .texts import Note, note

__all__ = [
    "STATE_BORDERLINE",
    "STATE_NOT_CHECKED",
    "STATE_OK",
    "STATE_TOO_COLD",
    "STATE_TOO_HIGH",
    "STATE_TOO_LOW",
    "STATE_TOO_WARM",
    "ConditionCheck",
    "PlantsPerM2",
    "plants_per_m2",
    "root_zone_check",
    "vpd_check",
]

STATE_OK = "ok"
STATE_BORDERLINE = "borderline"
STATE_TOO_COLD = "too_cold"
STATE_TOO_WARM = "too_warm"
STATE_TOO_LOW = "too_low"
STATE_TOO_HIGH = "too_high"
STATE_NOT_CHECKED = "not_checked"


@dataclass(frozen=True, slots=True)
class ConditionCheck:
    """One checked condition: the reading, the sourced range, the state and the reasons (``not_checked`` names why)."""

    kind: str  # "root_zone" or "vpd"
    state: str
    value: float | None
    unit: str
    minimum: float | None = None  # the band the crop likes (optimum), or the sourced range
    maximum: float | None = None
    reasons: tuple[Note, ...] = ()
    sources: tuple[SourceRef, ...] = ()


@dataclass(frozen=True, slots=True)
class PlantsPerM2:
    """A registry value for plants per m2 with the growing method the source names (``""`` = none named)."""

    minimum: float | None
    maximum: float | None
    method: str
    registry_value_id: str
    sources: tuple[SourceRef, ...]


def _applies(value: RegistryValue, variety_id: str | None) -> bool:
    return value.phase_id is None and (value.variety_id is None or value.variety_id == variety_id)


def _refs(glob: Repository, value: RegistryValue) -> tuple[SourceRef, ...]:
    refs: list[SourceRef] = []
    for sv_id in value.source_value_ids:
        try:
            sv = glob.get(SourceValue, sv_id)
        except DomainError:
            continue
        if not isinstance(sv, SourceValue):
            continue
        source = None
        if sv.source_id:
            try:
                found = glob.get(Source, sv.source_id)
                source = found if isinstance(found, Source) else None
            except DomainError:
                source = None
        refs.append(source_ref(sv, source))
    return tuple(refs)


def _unpicked(glob: Repository, crop_id: str, quantities: tuple[Quantity, ...]) -> int:
    """Source values of the crop for these quantities (not adopted as registry values: they carry a context)."""
    return sum(1 for s in glob.list(SourceValue) if isinstance(s, SourceValue) and s.crop_id == crop_id and s.quantity in quantities)


def _values(glob: Repository, crop_id: str, variety_id: str | None, quantity: Quantity) -> list[RegistryValue]:
    own = [v for v in registry_values_of(glob, crop_id) if v.quantity is quantity and _applies(v, variety_id) and v.variety_id]
    return own or [v for v in registry_values_of(glob, crop_id) if v.quantity is quantity and _applies(v, variety_id)]


def _not_checked(kind: str, unit: str, value: float | None, *reasons: Note) -> ConditionCheck:
    return ConditionCheck(kind, STATE_NOT_CHECKED, value, unit, reasons=tuple(reasons))


def _own_root_zone(glob: Repository, crop_id: str) -> tuple[float | None, float | None]:
    """The user's own root-zone limits of the crop (``Crop.climate``, stage B2); ``None`` = not set."""
    try:
        crop = glob.get(Crop, crop_id)
    except DomainError:
        return None, None
    if not isinstance(crop, Crop):
        return None, None
    return crop.climate.root_zone_temperature_min, crop.climate.root_zone_temperature_max


def root_zone_check(glob: Repository, crop_id: str, variety_id: str | None, solution_temperature_c: float | None) -> ConditionCheck:  # noqa: C901, PLR0912
    """The solution temperature against the sourced root-zone range of the crop (see the module docstring).

    Stage B2: the user's own minimum or maximum (``Crop.climate.root_zone_temperature_min`` / ``_max``) replaces the registry
    minimum or maximum (own values first, a single limit, lenient = strict); the registry optimum band still applies.
    """
    quantities = (Quantity.ROOT_ZONE_TEMPERATURE_MIN, Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM, Quantity.ROOT_ZONE_TEMPERATURE_MAX)
    own_min, own_max = _own_root_zone(glob, crop_id)
    low = [] if own_min is not None else _values(glob, crop_id, variety_id, Quantity.ROOT_ZONE_TEMPERATURE_MIN)
    best = _values(glob, crop_id, variety_id, Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM)
    high = [] if own_max is not None else _values(glob, crop_id, variety_id, Quantity.ROOT_ZONE_TEMPERATURE_MAX)
    reasons: list[Note] = []
    if own_min is not None or own_max is not None:
        reasons.append(note(
            "conditions.root_zone_own_limits",
            minimum="-" if own_min is None else f"{own_min:g}", maximum="-" if own_max is None else f"{own_max:g}",
        ))
    if not (low or best or high or own_min is not None or own_max is not None):
        extra = _unpicked(glob, crop_id, quantities)
        reasons.append(note("conditions.root_zone_no_range", crop_id=crop_id, unpicked=extra))
        if solution_temperature_c is None:
            reasons.append(note("conditions.no_reading", what="solution temperature"))
        return _not_checked("root_zone", "degC", solution_temperature_c, *reasons)
    if solution_temperature_c is None:
        return _not_checked("root_zone", "degC", None, *reasons, note("conditions.no_reading", what="solution temperature"))

    def span(values: list[RegistryValue]) -> tuple[float, float] | None:
        lows = [v.minimum for v in values if v.minimum is not None]
        highs = [v.maximum for v in values if v.maximum is not None]
        return (min(lows + highs), max(lows + highs)) if lows or highs else None

    floor = (own_min, own_min) if own_min is not None else span(low)  # floor: (lenient, strict); ceiling: (strict, lenient)
    ceiling = (own_max, own_max) if own_max is not None else span(high)
    optimum = span(best)
    sources = tuple(ref for v in (*low, *best, *high) for ref in _refs(glob, v))
    t = solution_temperature_c
    state = STATE_OK
    if floor is not None and t < floor[0]:
        state = STATE_TOO_COLD
    elif ceiling is not None and t > ceiling[1]:
        state = STATE_TOO_WARM
    elif floor is not None and t < floor[1] or ceiling is not None and t > ceiling[0]:
        state = STATE_BORDERLINE
    elif optimum is not None and not optimum[0] <= t <= optimum[1]:
        state = STATE_BORDERLINE
    if optimum is not None:
        lo, hi = optimum
    else:
        lo = floor[1] if floor is not None else None  # type: ignore[assignment]
        hi = ceiling[0] if ceiling is not None else None  # type: ignore[assignment]
    return ConditionCheck("root_zone", state, t, "degC", lo, hi, tuple(reasons), sources)


def vpd_check(glob: Repository, crop_id: str, variety_id: str | None, vpd_kpa: float | None) -> ConditionCheck:
    """The air VPD against the sourced VPD range of the crop; ``not_checked`` without a range or without humidity and temperature."""
    values = _values(glob, crop_id, variety_id, Quantity.VPD)
    reasons: list[Note] = []
    if not values:
        reasons.append(note("conditions.vpd_no_range", crop_id=crop_id, unpicked=_unpicked(glob, crop_id, (Quantity.VPD,))))
    if vpd_kpa is None:
        reasons.append(note("conditions.no_reading", what="air VPD (air temperature and humidity)"))
    if not values or vpd_kpa is None:
        return _not_checked("vpd", "kPa", vpd_kpa, *reasons)
    lows = [v.minimum for v in values if v.minimum is not None]
    highs = [v.maximum for v in values if v.maximum is not None]
    low = min(lows + highs)
    high = max(lows + highs)
    state = STATE_TOO_LOW if vpd_kpa < low else STATE_TOO_HIGH if vpd_kpa > high else STATE_OK
    return ConditionCheck("vpd", state, vpd_kpa, "kPa", low, high, (), tuple(ref for v in values for ref in _refs(glob, v)))


def plants_per_m2(glob: Repository, crop_id: str, variety_id: str | None) -> list[PlantsPerM2]:
    """The registry values for plants per m2 of a crop (with their growing method), for information in the planner."""
    return [
        PlantsPerM2(v.minimum, v.maximum, v.growing_method, v.id, _refs(glob, v))
        for v in registry_values_of(glob, crop_id)
        if v.quantity is Quantity.PLANTS_PER_M2 and _applies(v, variety_id)
    ]
