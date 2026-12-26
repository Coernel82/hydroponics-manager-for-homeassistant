"""Archive records the user created by mistake (archive, never delete); refuse while active records still use them.

Only the kinds in ``ARCHIVE_KINDS`` can be archived this way. A record is "still used" by a non-archived record that
holds its id, except history (harvests, events, ended occupancies and plantings) and attached data that belongs to it
(registry values, notes). Parts of the record are archived along with it (the slots of a spot, the varieties of a crop,
the control plan of a light zone or grow light). A record listed as a member by a parent (a grow light in its light zone,
a variety in ``Crop.varieties``, a sensor assignment or pump in its circuit) leaves that list instead of being blocked by it.

Stage A1: a few kinds are presets that other records only read values from (``_READ_ONLY_USERS``): a grow light type used by
a grow light. Such a type is archived although lights still use it; the lights keep its id and still read its values (the
lighting module resolves archived types), while pick lists and new assignments leave it out.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence
from datetime import datetime

from .errors import NotFound, ValidationFailed
from .model.circuit import Circuit, CircuitEvent, Fertilizer, PumpValve, Recipe, SensorAssignment, Tank
from .model.common import Record
from .model.container import ContainerType, Slot, Spot
from .model.crops import Crop, CropVariety
from .model.heat import AuxiliaryHeater, CollectorArray, CollectorType, HeatConsumer, HeatStorage
from .model.finance import Expense, HarvestUse, Investment, ReferencePrice
from .model.greenhouse import HorizonProfile
from .model.household import Demand, SupplyTarget
from .model.lighting import ControlPlan, GrowLight, GrowLightType, LightZone
from .model.planting import Occupancy, Planting, PlantingStatus
from .model.reminder import Reminder
from .repository import GLOBAL_KINDS, Repository, _holds

__all__ = ["ARCHIVE_KINDS", "GLOBAL_ARCHIVE_KINDS", "RESTORE_KINDS", "archive_record", "blocking_referrers", "restore_record"]

#: Archivable kinds: service key -> record class.
ARCHIVE_KINDS: dict[str, type[Record]] = {
    "spot": Spot,
    "container_type": ContainerType,
    "circuit": Circuit,
    "light_zone": LightZone,
    "grow_light": GrowLight,
    "fertilizer": Fertilizer,
    "recipe": Recipe,
    "tank": Tank,
    "valve": PumpValve,
    "reminder": Reminder,
    "demand": Demand,
    "supply_target": SupplyTarget,
    "crop": Crop,
    "variety": CropVariety,
    "sensor_assignment": SensorAssignment,
    "circuit_event": CircuitEvent,  # a dosing, tank change or refill entered by mistake (it leaves the stock and advice)
    "collector_type": CollectorType,
    "collector_array": CollectorArray,
    "heat_storage": HeatStorage,
    "heat_consumer": HeatConsumer,
    "auxiliary_heater": AuxiliaryHeater,  # stage HS
    "horizon_profile": HorizonProfile,  # stage HS
    "grow_light_type": GrowLightType,  # stage A1: archived even while lights use it (``_READ_ONLY_USERS``)
    "reference_price": ReferencePrice,  # stage FIN: financial records (history, archived, never deleted)
    "expense": Expense,
    "investment": Investment,
    "harvest_use": HarvestUse,
}

#: Archived kind -> referring kinds that only read its values: they do not block archiving and keep the id (stage A1).
_READ_ONLY_USERS: dict[str, frozenset[str]] = {"GrowLightType": frozenset({"GrowLight"})}

#: Kinds that live in the global (cross-entry) store.
GLOBAL_ARCHIVE_KINDS: frozenset[str] = frozenset(key for key, cls in ARCHIVE_KINDS.items() if cls in GLOBAL_KINDS)

#: Referring kinds that never block: history and data attached to the record. ``HeatSystem`` lists its members; the
#: listing skips archived members.
_NEVER_BLOCKING = frozenset(
    {
        "Harvest", "PlantingEvent", "CircuitEvent", "YieldEstimate", "RegistryValue", "SourceValue", "PersonalCropNote",
        "ModelState", "FeedbackReport", "TrustStatement", "HeatSystem",
        "Expense", "Investment", "HarvestUse",  # stage FIN: a purchase that names what it bought is history
    }
)  # fmt: skip


#: Parent kind -> fields that list member ids. Holding an id only there does not block; the archived member leaves the list.
_MEMBER_FIELDS: dict[str, tuple[str, ...]] = {
    "LightZone": ("grow_light_ids",),
    "Crop": ("varieties",),
    "Circuit": ("sensor_assignment_ids", "dosing_pump_ids", "refill_valve_id"),
    "CollectorArray": ("sensor_assignment_ids",),
    # stage HS: a consumer or a sensor assignment that is archived leaves the lists of the heater and the storage
    "AuxiliaryHeater": ("consumer_ids",),
    "HeatStorage": ("temperature_sensor_ids",),
}


def _holds_outside_member_fields(other: Record, record_id: str) -> bool:
    members = _MEMBER_FIELDS.get(type(other).__name__, ())
    return any(
        _holds(getattr(other, f.name), record_id) for f in dataclasses.fields(other) if f.name != "id" and f.name not in members
    )


def _without_member(parent: Record, record_id: str) -> Record | None:
    """``parent`` with ``record_id`` removed from its member fields; ``None`` if it does not list it."""
    changes: dict[str, object] = {}
    for name in _MEMBER_FIELDS.get(type(parent).__name__, ()):
        value = getattr(parent, name)
        if isinstance(value, tuple) and record_id in value:
            changes[name] = tuple(i for i in value if i != record_id)
        elif value == record_id:
            changes[name] = None
    return dataclasses.replace(parent, **changes) if changes else None


def _blocks(other: Record, record_id: str, now: datetime) -> bool:
    if type(other).__name__ in _NEVER_BLOCKING or not _holds_outside_member_fields(other, record_id):
        return False
    if isinstance(other, Planting):  # an ended or cancelled planting is history
        return other.status in (PlantingStatus.PLANNED, PlantingStatus.ACTIVE)
    if isinstance(other, Occupancy):  # a closed occupancy is history
        return other.end is None or other.end > now
    return True


def blocking_referrers(record_id: str, repositories: Sequence[Repository], now: datetime, *, skip: frozenset[str] = frozenset()) -> list[Record]:
    """Active records in ``repositories`` that still use ``record_id``; ids in ``skip`` (parts archived along) are ignored."""
    return [
        other
        for repo in repositories
        for other in repo.active_referrers(record_id)
        if other.id not in skip and _blocks(other, record_id, now)
    ]


def _describe(record: Record, repositories: Sequence[Repository]) -> tuple[str, str]:
    """Kind and name of a blocking record for the message; an occupancy is named by its planting."""
    if isinstance(record, Occupancy):
        for repo in repositories:
            try:
                planting = repo.get(Planting, record.planting_id)
            except (NotFound, ValidationFailed):  # not in this store
                continue
            return "Planting", planting.name or planting.id
    return type(record).__name__, record.name or record.id


def _parts(record: Record, repository: Repository) -> list[Record]:
    """Records archived together with ``record`` (they belong to it)."""
    if isinstance(record, Spot):
        return [s for s in repository.list(Slot) if isinstance(s, Slot) and s.spot_id == record.id]
    if isinstance(record, Crop):
        return [v for v in repository.list(CropVariety) if isinstance(v, CropVariety) and v.crop_id == record.id]
    if isinstance(record, LightZone | GrowLight):
        return [p for p in repository.list(ControlPlan) if isinstance(p, ControlPlan) and p.target_id == record.id]
    return []


def archive_record(
    kind: str, record_id: str, repository: Repository, others: Sequence[Repository], now: datetime
) -> list[Record]:
    """Archive the record of ``kind`` (key of ``ARCHIVE_KINDS``) and its parts; return everything archived.

    ``repository`` holds the record; ``others`` are all further repositories whose records may use it (the global store
    for an entry record, every entry for a global record). Nothing changes when the record is still used: then
    ``ValidationFailed('still_referenced')`` names the count and the first user.
    """
    cls = ARCHIVE_KINDS[kind]
    record = repository.get(cls, record_id)
    if record.archived:
        return []
    parts = _parts(record, repository)
    part_ids = frozenset(p.id for p in parts)
    everything = [repository, *others]
    readers = _READ_ONLY_USERS.get(cls.__name__, frozenset())
    blocking = [b for b in blocking_referrers(record.id, everything, now, skip=part_ids) if type(b).__name__ not in readers]
    for part in parts:  # a slot is used by its occupancies, a variety by its plantings
        blocking += blocking_referrers(part.id, everything, now, skip=part_ids | {record.id})
    if blocking:
        first_kind, first_name = _describe(blocking[0], everything)
        raise ValidationFailed(
            "still_referenced", kind=cls.__name__, id=record.name or record.id, count=len(blocking),
            first_kind=first_kind, first_id=first_name,
        )  # fmt: skip
    for repo in everything:  # the record and its parts leave the member lists of their parents
        for item in (record, *parts):
            for parent in repo.active_referrers(item.id):
                if parent.id not in part_ids and (changed := _without_member(parent, item.id)) is not None:
                    repo.update(changed)
    archived = [*parts, record]
    for item in archived:
        changes: dict[str, object] = {"archived": True}
        if isinstance(item, CropVariety) and isinstance(record, Crop):
            changes["archived_with_crop"] = True  # restoring the crop restores exactly these varieties
        repository.update(dataclasses.replace(item, **changes))
    return [repository.get(type(item), item.id) for item in archived]


#: Kinds that can be restored (made active again) after archiving: the library, so that a hidden registry crop can be
#: shown again (developer decision 26). Other kinds have history and links (slots, occupancies) and stay archived.
RESTORE_KINDS: dict[str, type[Record]] = {"crop": Crop, "variety": CropVariety}


def restore_record(kind: str, record_id: str, repository: Repository) -> list[Record]:
    """Make an archived crop (with the varieties archived along with it) or variety active again; return what changed.

    A variety of a crop that is still archived stays archived (``ValidationFailed("restore_crop_archived")``). Names are
    checked by the caller (crop names must stay unique, variety names within their crop). Idempotent for active records.
    """
    cls = RESTORE_KINDS[kind]
    record = repository.get(cls, record_id)
    if not record.archived:
        return []
    restored: list[Record] = []
    if isinstance(record, CropVariety):
        crop = repository.get(Crop, record.crop_id)
        if crop.archived:
            raise ValidationFailed("restore_crop_archived", variety=record.name, crop=crop.name)
        restored.append(dataclasses.replace(record, archived=False, archived_with_crop=False))
    else:
        parts = [
            v for v in repository.list(CropVariety, include_archived=True)
            if isinstance(v, CropVariety) and v.crop_id == record.id and v.archived and v.archived_with_crop
        ]  # fmt: skip
        restored += [dataclasses.replace(v, archived=False, archived_with_crop=False) for v in parts]
        members = tuple(dict.fromkeys((*record.varieties, *(v.id for v in parts))))  # type: ignore[attr-defined]
        restored.append(dataclasses.replace(record, archived=False, varieties=members))
    for item in restored:
        repository.update(item)
    return [repository.get(type(item), item.id) for item in restored]
