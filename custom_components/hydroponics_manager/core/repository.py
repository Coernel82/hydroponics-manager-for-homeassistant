"""In-memory store of model records (plain Python, no Home Assistant). Persistence is done by the HA layer.

Records are kept in collections keyed by class name. A repository is created with the classes it may hold
(``ENTRY_KINDS`` per greenhouse / heat-system config entry, ``GLOBAL_KINDS`` for the cross-entry store).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from . import schema, serde
from .errors import NotFound, OccupancyOverlap, ValidationFailed
from .model.assistant import AssistantPlan, AssistantStepDone, AssistantWish, ClimateCheckSettings, NutrientCompromiseSettings
from .model.automation import AutomationSettings, DeliveryLog, TaskListState
from .model.circuit import Circuit, CircuitEvent, Fertilizer, PumpValve, Recipe, SensorAssignment, Tank
from .model.common import Record
from .model.container import ContainerType, Slot, Spot
from .model.finance import Expense, FinanceSettings, HarvestUse, Investment, PriceIndexValue, ReferencePrice
from .model.crops import (
    ControlApproval,
    ControlApprovalEvent,
    Crop,
    CropVariety,
    PersonalCropNote,
    Phase,
    RegistryCheckMarks,
    RegistryValue,
    Source,
    SourceValue,
)
from .model.greenhouse import (
    GlazingPreset,
    Greenhouse,
    HeatingZone,
    HorizonProfile,
    PestCount,
    SeasonChecklistRound,
    SeasonMode,
    SeasonModeChange,
)
from .model.heat import AuxiliaryHeater, CollectorArray, CollectorType, HeatConsumer, HeaterSwitchEvent, HeatStorage, HeatSystem
from .model.household import Demand, Household, Scenario, SupplyTarget
from .model.lighting import ControlPlan, GrowLight, GrowLightType, LightSwitchEvent, LightZone
from .model.planting import Harvest, Occupancy, Planting, PlantingEvent, SeedLot, YieldEstimate
from .model.reminder import Reminder
from .model.scene import SceneSettings
from .model.system import ModelState, TimeSeriesConnection
from .model.trust import FeedbackReport, ParticipantKey, TrustStatement

__all__ = ["ARCHIVE_STORE_KINDS", "ENTRY_KINDS", "GLOBAL_KINDS", "HISTORY_KINDS", "Repository"]

#: Cross-entry data (spec 3, "Global"): register, own crops, presets, seed, household, targets, trust.
GLOBAL_KINDS: tuple[type[Record], ...] = (
    Crop, CropVariety, Phase, Source, SourceValue, RegistryValue, PersonalCropNote,
    ContainerType, GrowLightType, CollectorType, GlazingPreset, SeasonMode,
    Fertilizer, Recipe, SeedLot,
    Household, Demand, SupplyTarget, Scenario,
    ParticipantKey, FeedbackReport, TrustStatement,
    AssistantWish, AssistantPlan, AssistantStepDone,  # planting assistant (stage W2-A)
    ClimateCheckSettings,  # climate check of the assistant (stage W3-F2)
    NutrientCompromiseSettings,  # strong limit of the nutrient compromise (stage NC)
    ReferencePrice, PriceIndexValue,  # financial planning: the user's prices and the index cache (stage FIN)
    RegistryCheckMarks,  # the marks of the last register check, beside the source values (stage B2)
)  # fmt: skip

#: Data owned by one greenhouse or heat-system entry.
ENTRY_KINDS: tuple[type[Record], ...] = (
    Greenhouse, HeatingZone, HorizonProfile, PestCount,
    Spot, Slot, Planting, PlantingEvent, Occupancy, Harvest, YieldEstimate,
    Circuit, Tank, CircuitEvent, PumpValve, SensorAssignment, ControlApproval, ControlApprovalEvent,
    LightZone, GrowLight, ControlPlan, LightSwitchEvent,  # the executor log (stage LC)
    HeatSystem, CollectorArray, HeatStorage, HeatConsumer, AuxiliaryHeater,
    HeaterSwitchEvent,  # the heater control log (stage E2)
    ModelState, Reminder, TimeSeriesConnection,
    AutomationSettings, DeliveryLog, SeasonModeChange, SeasonChecklistRound, TaskListState,
    SceneSettings,  # isometric view (stage W3-A)
    Expense, Investment, HarvestUse, FinanceSettings,  # financial planning (stage FIN)
)  # fmt: skip

#: Kinds with history: never deleted, only archived.
HISTORY_KINDS: frozenset[str] = frozenset(
    c.__name__
    for c in (
        Planting, Harvest, PlantingEvent, Occupancy, Spot, CircuitEvent, SeasonModeChange, SeasonChecklistRound,
        AssistantPlan, AssistantStepDone, ControlApproval, ControlApprovalEvent,  # approvals: stage RC, log is append-only
        LightSwitchEvent,  # light control log: stage LC, append-only
        HeaterSwitchEvent,  # heater control log: stage E2, append-only
        ReferencePrice, Expense, Investment, HarvestUse,  # financial records: stage FIN
    )  # fmt: skip
)

#: History kinds whose older lines may move into a separate archive store (stage LC2: the light switch log grows with every
#: call). They are never deleted: ``Repository.move_to_archive_store`` hands them over only after the archive store holds them.
ARCHIVE_STORE_KINDS: frozenset[str] = frozenset({LightSwitchEvent.__name__, HeaterSwitchEvent.__name__})  # stage E2: the heater log too


class Repository:
    """Keyed in-memory store with archive semantics, reference-checked delete and occupancy rules.

    The demo (stage W3-C2) is a separate world of repositories (``core/demo.py``); a repository knows nothing of it.
    """

    def __init__(self, kinds: Iterable[type[Record]]) -> None:
        """Create an empty store for ``kinds``."""
        self._kinds: dict[str, type[Record]] = {c.__name__: c for c in kinds}
        self._data: dict[str, dict[str, Record]] = {name: {} for name in self._kinds}
        self._unknown: list[dict[str, Any]] = []

    # ---- basic access -------------------------------------------------------------------------

    @property
    def kinds(self) -> tuple[type[Record], ...]:
        """The allowed classes."""
        return tuple(self._kinds.values())

    def _bucket(self, cls: type[Record]) -> dict[str, Record]:
        try:
            return self._data[cls.__name__]
        except KeyError:
            raise ValidationFailed("kind_not_allowed", kind=cls.__name__) from None

    def add(self, record: Record) -> Record:
        """Store a new record; its id must be unused. Occupancies are checked for overlap."""
        if isinstance(record, Occupancy):
            return self.add_occupancy(record)
        return self._insert(record)

    def _insert(self, record: Record) -> Record:
        bucket = self._bucket(type(record))
        if not record.id or record.id in bucket:
            raise ValidationFailed("id_not_new", kind=type(record).__name__, id=record.id)
        validate = getattr(record, "validate", None)
        if validate is not None:
            validate()
        bucket[record.id] = record
        return record

    def records(self) -> list[Record]:
        """Every record of every kind, archived ones included."""
        return [r for bucket in self._data.values() for r in bucket.values()]

    def get(self, cls: type[Record], record_id: str) -> Record:
        """Return the record or raise NotFound."""
        try:
            return self._bucket(cls)[record_id]
        except KeyError:
            raise NotFound("not_found", kind=cls.__name__, id=record_id) from None

    def list(self, cls: type[Record], include_archived: bool = False) -> list[Record]:  # noqa: A003, FBT001, FBT002
        """Return the records of a kind in insertion order; archived ones only on request."""
        return [r for r in self._bucket(cls).values() if include_archived or not r.archived]

    def update(self, record: Record) -> Record:
        """Replace the stored record with the same id. Occupancies are checked for overlap."""
        bucket = self._bucket(type(record))
        if record.id not in bucket:
            raise NotFound("not_found", kind=type(record).__name__, id=record.id)
        validate = getattr(record, "validate", None)
        if validate is not None:
            validate()
        if isinstance(record, Occupancy):
            self._check_overlap(record, ignore_id=record.id)
        bucket[record.id] = record
        return record

    def archive(self, cls: type[Record], record_id: str) -> Record:
        """Mark a record archived (idempotent)."""
        record = self.get(cls, record_id)
        record.archived = True
        return record

    def check_unarchive(self, cls: type[Record], record_id: str) -> None:
        """Raise ``OccupancyOverlap`` if un-archiving the record would put two active occupancies into one slot."""
        record = self.get(cls, record_id)
        if isinstance(record, Occupancy) and record.archived:
            self._check_overlap(dataclasses.replace(record, archived=False), ignore_id=record.id)

    def unarchive(self, cls: type[Record], record_id: str) -> Record:
        """Make an archived record active again (idempotent). Occupancies are checked for overlap first."""
        self.check_unarchive(cls, record_id)
        record = self.get(cls, record_id)
        record.archived = False
        return record

    def references_to(self, record_id: str) -> list[tuple[str, str]]:
        """Return ``(kind, id)`` of all other records holding ``record_id`` in a field (nested values included)."""
        found: list[tuple[str, str]] = []
        for name, bucket in self._data.items():
            for other in bucket.values():
                if other.id != record_id and any(
                    _holds(getattr(other, f.name), record_id) for f in dataclasses.fields(other) if f.name != "id"
                ):
                    found.append((name, other.id))
        return found

    def active_referrers(self, record_id: str) -> list[Record]:
        """Return the non-archived records (other than ``record_id`` itself) holding ``record_id`` in a field."""
        return [
            other
            for bucket in self._data.values()
            for other in bucket.values()
            if not other.archived and other.id != record_id
            and any(_holds(getattr(other, f.name), record_id) for f in dataclasses.fields(other) if f.name != "id")
        ]  # fmt: skip

    def move_to_archive_store(self, cls: type[Record], record_ids: Iterable[str]) -> list[Record]:
        """Take log lines out of this repository because an archive store holds them now (stage LC2); never a delete.

        Only the kinds in ``ARCHIVE_STORE_KINDS`` (append-only logs that grow without end) may leave this way, and the caller must
        have saved them in their archive store first: the lines are kept there, never lost. Returns the records taken out.
        """
        if cls.__name__ not in ARCHIVE_STORE_KINDS:
            raise ValidationFailed("history_record_use_archive", kind=cls.__name__, id=",".join(record_ids))
        bucket = self._bucket(cls)
        return [bucket.pop(record_id) for record_id in list(record_ids) if record_id in bucket]

    def delete(self, cls: type[Record], record_id: str) -> None:
        """Delete an unreferenced record of a non-history kind; otherwise raise ValidationFailed."""
        self.get(cls, record_id)
        if cls.__name__ in HISTORY_KINDS:
            raise ValidationFailed("history_record_use_archive", kind=cls.__name__, id=record_id)
        refs = self.references_to(record_id)
        if refs:
            first_kind, first_id = refs[0]
            raise ValidationFailed(
                "still_referenced", kind=cls.__name__, id=record_id, count=len(refs),
                first_kind=first_kind, first_id=first_id,
            )  # fmt: skip
        del self._bucket(cls)[record_id]

    # ---- occupancy ----------------------------------------------------------------------------

    def _occupancies(self) -> dict[str, Record]:
        return self._data.get(Occupancy.__name__, {})

    def _check_overlap(self, occupancy: Occupancy, ignore_id: str | None = None) -> None:
        if occupancy.archived:
            return
        for other in self._occupancies().values():
            if (
                other.id != ignore_id
                and not other.archived
                and other.slot_id == occupancy.slot_id  # type: ignore[attr-defined]
                and occupancy.overlaps(other)  # type: ignore[arg-type]
            ):
                raise OccupancyOverlap(
                    "occupancy_overlap", slot_id=occupancy.slot_id, planting_id=occupancy.planting_id,
                    other_id=other.id,
                )  # fmt: skip

    def add_occupancy(self, occupancy: Occupancy) -> Occupancy:
        """Add an occupancy; intervals are half-open ``[start, end)`` (back-to-back is fine, end None = open)."""
        if occupancy.start is None:
            raise ValidationFailed("occupancy_needs_start")
        if not occupancy.slot_id or not occupancy.planting_id:
            raise ValidationFailed("occupancy_needs_slot_and_planting")
        occupancy.validate()
        if occupancy.id in self._bucket(Occupancy):
            raise ValidationFailed("id_not_new", kind="Occupancy", id=occupancy.id)
        self._check_overlap(occupancy)
        self._bucket(Occupancy)[occupancy.id] = occupancy
        return occupancy

    def move_planting(self, planting_id: str, new_slot_id: str, at: datetime) -> Occupancy:
        """Transplant: close the open occupancy of the planting at ``at`` and open one in ``new_slot_id``. Atomic."""
        current = [
            o for o in self._occupancies().values()
            if o.planting_id == planting_id and o.end is None and not o.archived  # type: ignore[attr-defined]
        ]  # fmt: skip
        if not current:
            raise NotFound("no_open_occupancy", planting_id=planting_id)
        old: Occupancy = current[0]  # type: ignore[assignment]
        if old.slot_id == new_slot_id:
            raise ValidationFailed("same_slot", slot_id=new_slot_id)
        if old.start is not None and at <= old.start:
            raise ValidationFailed("move_not_after_start", planting_id=planting_id)
        closed = dataclasses.replace(old, end=at)
        new = Occupancy(slot_id=new_slot_id, planting_id=planting_id, start=at)
        self._check_overlap(new, ignore_id=old.id)  # nothing is changed before this passes
        self._bucket(Occupancy)[old.id] = closed
        self._bucket(Occupancy)[new.id] = new
        return new

    # ---- documents ----------------------------------------------------------------------------

    def to_document(self) -> dict[str, Any]:
        """Serialise to a JSON-compatible, schema-stamped document (unknown records are passed through)."""
        records = {name: [serde.to_dict(r) for r in bucket.values()] for name, bucket in self._data.items() if bucket}
        return schema.stamp({"records": records, "unknown": [dict(u) for u in self._unknown]})

    @classmethod
    def from_document(cls, document: dict[str, Any], kinds: Iterable[type[Record]]) -> Repository:
        """Load a document: migrate, build records, keep unknown classes, validate occupancy overlaps.

        Raises ValueError (from ``schema.migrate``) if the document is newer than supported.
        """
        document = schema.migrate(document)
        repo = cls(kinds)
        entries = list((document.get("records") or {}).items())
        entries += [(u["kind"], u["data"]) for u in document.get("unknown") or []]  # may be known to this reader
        for name, items in entries:
            kind = repo._kinds.get(name)  # noqa: SLF001
            if kind is None:
                repo._unknown.append({"kind": name, "data": list(items)})  # noqa: SLF001
                continue
            for item in items:
                record = serde.from_dict(kind, item)
                if record.id in repo._data[name]:  # noqa: SLF001
                    raise ValidationFailed("id_not_new", kind=name, id=record.id)
                repo._data[name][record.id] = record  # noqa: SLF001
        repo._validate_occupancies()  # noqa: SLF001
        return repo

    def _validate_occupancies(self) -> None:
        by_slot: dict[str, list[Occupancy]] = {}
        for occ in self._occupancies().values():
            if not occ.archived:
                by_slot.setdefault(occ.slot_id, []).append(occ)  # type: ignore[attr-defined]
        for slot_id, items in by_slot.items():
            for i, first in enumerate(items):
                for second in items[i + 1 :]:
                    if first.overlaps(second):
                        raise OccupancyOverlap("occupancy_overlap", slot_id=slot_id, other_id=second.id)


def _holds(value: Any, record_id: str) -> bool:
    if isinstance(value, str):
        return value == record_id
    if isinstance(value, list | tuple | set | frozenset):
        return any(_holds(v, record_id) for v in value)
    if isinstance(value, dict):
        return any(_holds(v, record_id) for v in value.values())
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return any(_holds(getattr(value, f.name), record_id) for f in dataclasses.fields(value))
    return False
