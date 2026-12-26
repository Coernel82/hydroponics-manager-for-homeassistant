"""Temperature conflicts and the compromise temperature of one greenhouse air (stage TC, pure, no Home Assistant, no numpy).

In this model the thermal model is one air volume per greenhouse (``climate_check.greenhouse_thermal``), so every crop that stands
in a greenhouse during the same time shares one air temperature. ``HeatingZone`` is a heat consumer, not an air unit.

**What a crop says.** From the registry (own value first, variety first; see ``core/crop_values``), whole-crop values only:
the optimum range by day (``DAY_TEMPERATURE_OPTIMUM``, else ``AIR_TEMPERATURE_OPTIMUM``, named), the optimum range by night
(``NIGHT_TEMPERATURE_OPTIMUM``; ``AIR_TEMPERATURE_OPTIMUM`` is not used for the night, it states no day/night split), the lower
limit (growth minimum ``AIR_TEMPERATURE_MIN_GROWTH``: growth stops below it) and the upper limit (``HEAT_STRESS_MAX``: the crop does
poorly above it). A side a crop does not state does not constrain it and is named, never assumed.

**Impossible.** Only sourced hard limits make a combination impossible: the highest lower limit of the crops is above the lowest
upper limit, so no air temperature suits all of them. Where a limit is a range of sources, the lenient end is read (lowest minimum,
highest heat limit), so "impossible" holds even in the reading most favourable to the plants. Disjoint optimum ranges alone are
never impossible, they are a compromise.

**The compromise temperature (a proposal only).** Per channel (day, night) the value with the smallest largest absolute deviation (K)
from the optimum ranges of the crops (the midpoint of their intersection, or of the gap between the highest lower and the lowest
upper bound), moved into the interval between the hard limits where they are known. Absolute kelvin, not percent: a percent of a
degree Celsius has no meaning. Nothing is written to a heating zone or a set point.

**The status.** ``ok`` = every deviation is 0; ``compromise`` = the worst deviation is at most the strong limit; ``strong_compromise``
= above it (a warning only, ``STRONG_COMPROMISE_KELVIN`` is a developer default, changeable like the nutrient limits);
``impossible`` = the hard limits contradict; ``unknown`` = no crop states a value.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from .errors import DomainError
from .crop_values import climate_values, effective_crop
from .model.assistant import NutrientCompromiseSettings
from .model.container import Slot, Spot
from .model.crops import Crop, CropVariety, Quantity
from .model.greenhouse import HeatingZone
from .model.planting import Occupancy, Planting, PlantingStatus
from .nutrient_compromise import DEVELOPER_DEFAULT, minimax_absolute
from .repository import Repository
from .texts import Note, note

__all__ = [
    "STATUS_COMPROMISE",
    "STATUS_IMPOSSIBLE",
    "STATUS_OK",
    "STATUS_STRONG",
    "STATUS_UNKNOWN",
    "STRONG_COMPROMISE_KELVIN",
    "ChannelResult",
    "TemperatureReport",
    "ZoneTargets",
    "greenhouse_report",
    "TemperatureCompromise",
    "TemperatureNeeds",
    "greenhouse_crops",
    "strong_limit_of",
    "temperature_compromise",
    "temperature_needs",
    "temperature_with_new",
]

STATUS_OK = "ok"
STATUS_COMPROMISE = "compromise"
STATUS_STRONG = "strong_compromise"
STATUS_IMPOSSIBLE = "impossible"
STATUS_UNKNOWN = "unknown"

#: Developer default (NOT a sourced value): the worst deviation (K) of a crop from its optimum range above which a compromise is
#: "strong". Reason: a few kelvin off the optimum is where growth rate and quality visibly suffer for most crops; the user changes
#: it with ``set_nutrient_compromise_settings`` (``temperature_strong_kelvin``).
STRONG_COMPROMISE_KELVIN = 3.0
_EPS = 1e-9


def strong_limit_of(glob: Repository | None) -> tuple[float, str]:
    """The strong limit in kelvin and where it comes from (``own`` or ``developer default``)."""
    if glob is not None:
        for record in glob.list(NutrientCompromiseSettings):
            if isinstance(record, NutrientCompromiseSettings) and not record.archived and record.temperature_strong_kelvin is not None:
                return record.temperature_strong_kelvin, "own"
    return STRONG_COMPROMISE_KELVIN, DEVELOPER_DEFAULT


# ---- what a crop says --------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TemperatureNeeds:
    """The temperature statements of a crop (degC; ``None`` = no source). ``count`` is the number of plantings."""

    crop_id: str
    day: tuple[float, float] | None = None
    day_origin: str = ""
    night: tuple[float, float] | None = None
    lower: float | None = None
    upper: float | None = None
    count: int = 1
    variety_id: str | None = None

    @property
    def states_anything(self) -> bool:
        return any(v is not None for v in (self.day, self.night, self.lower, self.upper))


def _pair(minimum: float | None, maximum: float | None) -> tuple[float, float] | None:
    if minimum is None and maximum is None:
        return None
    low = minimum if minimum is not None else maximum
    high = maximum if maximum is not None else minimum
    return (min(low, high), max(low, high))  # type: ignore[type-var]


def _whole(values: dict, quantity: Quantity):  # noqa: ANN202
    """The whole-crop origin of a quantity (no stage), else ``None``: a stage value does not describe the whole stay."""
    return next((o for o in values.get(quantity, ()) if not o.field.partition(".")[2]), None)


def temperature_needs(glob: Repository, crop: Crop, variety: CropVariety | str | None = None, count: int = 1) -> TemperatureNeeds:
    """The temperature statements of a crop from the registry and its own values (own first, variety first)."""
    values = climate_values(glob, crop, variety)
    day, origin = None, ""
    for quantity in (Quantity.DAY_TEMPERATURE_OPTIMUM, Quantity.AIR_TEMPERATURE_OPTIMUM):
        found = _whole(values, quantity)
        if found is not None and _pair(found.minimum, found.maximum) is not None:
            day, origin = _pair(found.minimum, found.maximum), quantity.value
            break
    night_origin = _whole(values, Quantity.NIGHT_TEMPERATURE_OPTIMUM)
    night = _pair(night_origin.minimum, night_origin.maximum) if night_origin is not None else None
    lower = effective_crop(glob, crop, variety).crop.climate.air_temperature_min  # own value first, else the registry value
    heat = _whole(values, Quantity.HEAT_STRESS_MAX)
    # a heat limit that is a range of sources: the lenient end (highest), so a block holds in the reading most favourable to the plant
    ends = [v for v in (heat.minimum, heat.maximum) if v is not None] if heat is not None else []
    upper = max(ends) if ends else None
    return TemperatureNeeds(crop.id, day, origin, night, lower, upper, count, variety if isinstance(variety, str) else getattr(variety, "id", None))


# ---- the compromise -------------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ChannelResult:
    """The proposal of one channel (``day`` or ``night``): the value, how far the crops are from it and what shaped it."""

    channel: str
    value: float
    worst_kelvin: float
    overlap: bool  # the optimum ranges have a common part
    clamped: bool  # the value was moved by a hard limit
    deviations: tuple[tuple[str, float], ...]  # (crop id, K outside its optimum range), every crop that states the channel
    unstated: tuple[str, ...]  # crops without an optimum range for this channel


@dataclass(frozen=True, slots=True)
class TemperatureCompromise:
    """The result for one greenhouse air. ``day``/``night`` are ``None`` without a statement or when impossible."""

    status: str
    day: ChannelResult | None
    night: ChannelResult | None
    worst_kelvin: float
    strong_kelvin: float
    lower: float | None  # highest lower limit (degC) and the crop that sets it
    lower_crop: str | None
    upper: float | None  # lowest upper limit (degC) and the crop that sets it
    upper_crop: str | None
    #: crops without a growth minimum / without a heat limit: the check of that side is incomplete (named, never "no conflict")
    lower_unknown: tuple[str, ...]
    upper_unknown: tuple[str, ...]
    crops: tuple[str, ...]
    notes: tuple[Note, ...] = ()

    @property
    def impossible(self) -> bool:
        return self.status == STATUS_IMPOSSIBLE

    @property
    def complete(self) -> bool:
        """Every crop states both hard limits, so "possible" rests on data, not on a gap."""
        return not self.lower_unknown and not self.upper_unknown


def _deviation(value: float, low: float, high: float) -> float:
    return low - value if value < low else value - high if value > high else 0.0


def _channel(name: str, ranges: list[tuple[str, tuple[float, float]]], unstated: list[str], lo: float | None, hi: float | None) -> ChannelResult | None:
    if not ranges:
        return None
    value, _, overlap = minimax_absolute([r for _, r in ranges])
    clamped = False
    if lo is not None and value < lo:
        value, clamped = lo, True
    if hi is not None and value > hi:
        value, clamped = hi, True
    deviations = tuple((cid, _deviation(value, *r)) for cid, r in ranges)
    return ChannelResult(name, value, max(d for _, d in deviations), overlap, clamped, deviations, tuple(unstated))


def temperature_compromise(crops: Sequence[TemperatureNeeds], strong_kelvin: float = STRONG_COMPROMISE_KELVIN) -> TemperatureCompromise:  # noqa: C901
    """Conflict check and compromise temperature of the crops that share one greenhouse air (see the module docstring)."""
    known = [c for c in crops if c.states_anything]
    ids = tuple(dict.fromkeys(c.crop_id for c in crops))
    lows = [(c.lower, c.crop_id) for c in known if c.lower is not None]
    highs = [(c.upper, c.crop_id) for c in known if c.upper is not None]
    lower, lower_crop = max(lows, default=(None, None))
    upper, upper_crop = min(highs, default=(None, None))
    lower_unknown = tuple(dict.fromkeys(c.crop_id for c in crops if c.lower is None))
    upper_unknown = tuple(dict.fromkeys(c.crop_id for c in crops if c.upper is None))
    if not known:
        return TemperatureCompromise(STATUS_UNKNOWN, None, None, 0.0, strong_kelvin, None, None, None, None, lower_unknown, upper_unknown, ids)
    if lower is not None and upper is not None and lower > upper + _EPS:
        notes = (note("temperature_compromise.impossible", lower=lower, lower_crop=lower_crop, upper=upper, upper_crop=upper_crop),)
        return TemperatureCompromise(
            STATUS_IMPOSSIBLE, None, None, 0.0, strong_kelvin, lower, lower_crop, upper, upper_crop, lower_unknown, upper_unknown, ids, notes
        )  # fmt: skip
    day = _channel(
        "day", [(c.crop_id, c.day) for c in known if c.day is not None], [c.crop_id for c in known if c.day is None], lower, upper
    )
    night = _channel(
        "night", [(c.crop_id, c.night) for c in known if c.night is not None], [c.crop_id for c in known if c.night is None], lower, upper
    )
    worst = max((r.worst_kelvin for r in (day, night) if r is not None), default=0.0)
    status = STATUS_OK if worst <= _EPS else STATUS_COMPROMISE if worst <= strong_kelvin + _EPS else STATUS_STRONG
    notes: list[Note] = [note("temperature_compromise.rule", strong=strong_kelvin)]
    if day is None and night is None:
        notes.append(note("temperature_compromise.no_optimum"))
    if lower_unknown:
        notes.append(note("temperature_compromise.limit_unknown", side="lower", crops=", ".join(lower_unknown)))
    if upper_unknown:
        notes.append(note("temperature_compromise.limit_unknown", side="upper", crops=", ".join(upper_unknown)))
    return TemperatureCompromise(
        status, day, night, worst, strong_kelvin, lower, lower_crop, upper, upper_crop, lower_unknown, upper_unknown, ids, tuple(notes)
    )  # fmt: skip


# ---- the crops of a greenhouse --------------------------------------------------------------------------------------------


def _crop(glob: Repository | None, crop_id: str) -> Crop | None:
    """The crop, or ``None`` for an unknown id (a planting of a crop that is not in the registry is left out, never guessed)."""
    if glob is None:
        return None
    try:
        crop = glob.get(Crop, crop_id)
    except DomainError:
        return None
    return crop if isinstance(crop, Crop) else None


def greenhouse_crops(  # noqa: PLR0913
    entry_repo: Repository,
    glob: Repository,
    greenhouse_id: str,
    start: datetime,
    end: datetime | None,
    *,
    exclude_planting_ids: Iterable[str] = (),
) -> list[TemperatureNeeds]:
    """The needs of the crops (active and planned plantings) that stand in the greenhouse at any time in ``[start, end)``.

    ``end`` ``None`` = to the open end. A crop of the registry is read once per (crop, variety); its ``count`` is the number
    of plantings.
    """
    spots = {s.id for s in entry_repo.list(Spot) if isinstance(s, Spot) and not s.archived and s.greenhouse_id == greenhouse_id}
    slots = {s.id for s in entry_repo.list(Slot) if isinstance(s, Slot) and s.spot_id in spots}
    skip = set(exclude_planting_ids)
    plantings = {
        p.id: p for p in entry_repo.list(Planting)
        if isinstance(p, Planting) and not p.archived and p.status in (PlantingStatus.ACTIVE, PlantingStatus.PLANNED) and p.id not in skip
    }  # fmt: skip
    groups: dict[tuple[str, str | None], set[str]] = {}
    for occ in entry_repo.list(Occupancy):
        if not isinstance(occ, Occupancy) or occ.archived or occ.slot_id not in slots or occ.planting_id not in plantings:
            continue
        planting = plantings[occ.planting_id]
        occ_end = occ.end or planting.planned_end
        if occ.start is None or (end is not None and occ.start >= end) or (occ_end is not None and occ_end <= start):
            continue
        groups.setdefault((planting.crop_id, planting.variety), set()).add(planting.id)
    found: list[TemperatureNeeds] = []
    for (crop_id, variety_id), ids in sorted(groups.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        crop = _crop(glob, crop_id)
        if crop is not None:
            found.append(temperature_needs(glob, crop, variety_id, len(ids)))
    return found


def temperature_with_new(  # noqa: PLR0913
    entry_repo: Repository,
    glob: Repository,
    greenhouse_id: str,
    start: datetime,
    end: datetime | None,
    crop_id: str,
    variety_id: str | None,
    *,
    exclude_after: Iterable[str] = (),
    exclude_before: Iterable[str] = (),
    strong_kelvin: float | None = None,
) -> tuple[TemperatureCompromise | None, TemperatureCompromise | None]:
    """``(before, after)``: the result for the greenhouse with the crops standing there during ``[start, end)``, and with the new
    crop added. ``before`` is ``None`` without another crop, both are ``None`` for an unknown crop. ``exclude_before`` and
    ``exclude_after`` leave plantings out of the two populations (a moved planting is part of ``before`` when it already stands
    in this greenhouse, so a conflict it is already part of is not caused by the move)."""
    crop = _crop(glob, crop_id)
    if crop is None:
        return None, None
    limit = strong_kelvin if strong_kelvin is not None else strong_limit_of(glob)[0]
    before_crops = greenhouse_crops(entry_repo, glob, greenhouse_id, start, end, exclude_planting_ids=exclude_before)
    after_crops = greenhouse_crops(entry_repo, glob, greenhouse_id, start, end, exclude_planting_ids=exclude_after)
    new = temperature_needs(glob, crop, variety_id)
    merged = [
        dataclasses.replace(c, count=c.count + 1) if (c.crop_id, c.variety_id) == (new.crop_id, new.variety_id) else c
        for c in after_crops
    ]
    if not any((c.crop_id, c.variety_id) == (new.crop_id, new.variety_id) for c in after_crops):
        merged.append(new)
    before = temperature_compromise(before_crops, limit) if before_crops else None
    return before, temperature_compromise(merged, limit)


# ---- the report of a greenhouse --------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ZoneTargets:
    """The current limits of a heating zone, shown next to the proposal (the proposal never changes them)."""

    zone_id: str
    name: str
    minimum: float | None
    target: float | None


@dataclass(frozen=True, slots=True)
class TemperatureReport:
    """The temperature compromise of one greenhouse for a time window: the result, the crops it rests on and the zone targets."""

    greenhouse_id: str
    window_start: datetime
    window_end: datetime | None
    result: TemperatureCompromise
    needs: tuple[TemperatureNeeds, ...]
    zones: tuple[ZoneTargets, ...]
    notes: tuple[Note, ...]


def greenhouse_report(
    entry_repo: Repository, glob: Repository, greenhouse_id: str, start: datetime, end: datetime | None
) -> TemperatureReport:
    """The conflict check and the proposal for the crops standing in the greenhouse during ``[start, end)`` (read-only)."""
    needs = greenhouse_crops(entry_repo, glob, greenhouse_id, start, end)
    result = temperature_compromise(needs, strong_limit_of(glob)[0])
    zones = tuple(
        ZoneTargets(z.id, z.name, z.min_temperature, z.target_temperature)
        for z in entry_repo.list(HeatingZone)
        if isinstance(z, HeatingZone) and not z.archived and z.greenhouse_id == greenhouse_id
    )
    notes: list[Note] = list(result.notes)
    for channel in (result.day, result.night):
        if channel is not None:
            notes.append(note(
                "temperature_compromise.proposal", channel=channel.channel, value=channel.value, kelvin=channel.worst_kelvin,
                clamped=note("temperature_compromise.clamped") if channel.clamped else "",
            ))  # fmt: skip
    unchecked = tuple(dict.fromkeys((*result.lower_unknown, *result.upper_unknown)))
    if unchecked and not result.impossible and result.status != STATUS_UNKNOWN:
        notes.append(note("temperature_compromise.not_checked", crops=", ".join(unchecked)))
    notes.extend(
        note(
            "temperature_compromise.zone_target", zone=z.name or z.zone_id,
            minimum="-" if z.minimum is None else f"{z.minimum:g}", target="-" if z.target is None else f"{z.target:g}",
        )
        for z in zones
    )  # fmt: skip
    if not needs:
        notes.append(note("temperature_compromise.no_plantings"))
    return TemperatureReport(greenhouse_id, start, end, result, tuple(needs), zones, tuple(notes))
