"""Module A "Anlagenverwaltung" (facility management), spec section 5 A, lines 462-490.

Stage: V1 (always active). Read-only: the operations look at stored greenhouses, spots and slots
(and the container types in the global store) and never change or control anything. Slot generation
lives in ``core/slotgen.py``; this module is the module-level view on top of it.
Missing or unknown input gives status ``unknown``, never an invented replacement.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import DomainError
from ..model.common import OrientationModel
from ..model.container import ContainerType, Slot, Spot
from ..model.greenhouse import Greenhouse
from ..slotgen import generate_slots
from ..status import Result
from .base import FunctionModule, ModuleInfo, Stage
from ..texts import note


@dataclass(frozen=True, slots=True)
class SlotView:
    """One generated slot with its orientation (compass azimuth, 0 = north, clockwise)."""

    slot_id: str
    spot_id: str
    index: int
    compass_azimuth: float | None


@dataclass(frozen=True, slots=True)
class LayoutDescription:
    """Human-readable layout summary of one container type."""

    container_type_id: str
    layout: str
    orientation_model: str
    slot_count: int


@dataclass(frozen=True, slots=True)
class SlotAzimuth:
    """Compass azimuth of one slot: greenhouse compass angle plus the stored placement angle."""

    slot_id: str
    azimuth_deg: float


class FacilityModule(FunctionModule):
    """Module A: slots, layout description and slot orientation of the stored facility."""

    info = ModuleInfo(
        code="A",
        key="facility",
        stage=Stage.V1,
        always_active=True,
        operations=("list_slots", "describe_layout", "resolve_slot_azimuth"),
    )

    def _find[T](self, cls: type[T], record_id: str, *, global_store: bool = False) -> T | None:
        repo = self.context.global_repository if global_store else self.context.repository
        if repo is None:
            return None
        try:
            record = repo.get(cls, record_id)  # type: ignore[arg-type]
        except DomainError:
            return None
        return None if record.archived else record  # type: ignore[return-value]

    def list_slots(self, greenhouse_id: str, spot_id: str | None = None) -> Result[tuple[SlotView, ...]]:
        """List the active slots of a greenhouse (or of one of its spots) with their stored compass azimuth."""
        if self.context.repository is None or self._find(Greenhouse, greenhouse_id) is None:
            return Result.unknown(note("facility.greenhouse_not_found", greenhouse_id=greenhouse_id))
        spots = {
            s.id: s for s in self.context.repository.list(Spot)
            if isinstance(s, Spot) and s.greenhouse_id == greenhouse_id
        }  # fmt: skip
        if spot_id is not None and spot_id not in spots:
            return Result.unknown(note(
                "facility.spot_not_found_greenhouse",
                spot_id=spot_id,
                greenhouse_id=greenhouse_id,
            ))
        views = tuple(
            SlotView(slot.id, slot.spot_id, slot.index, slot.azimuth)
            for slot in self.context.repository.list(Slot)
            if isinstance(slot, Slot) and slot.spot_id in spots and spot_id in (None, slot.spot_id)
        )  # fmt: skip
        return Result.valid(views)

    def describe_layout(self, container_type_id: str) -> Result[LayoutDescription]:
        """Describe a container type: layout, orientation model and the number of slots it yields."""
        container = self._find(ContainerType, container_type_id, global_store=True)
        if container is None:
            return Result.unknown(note(
                "facility.container_type_not_found",
                container_type_id=container_type_id,
            ))
        try:
            container.validate()
        except DomainError as error:
            return Result.contradictory(note(
                "facility.container_type_invalid",
                container_type_id=container_type_id,
                translation_key=error.translation_key,
            ))
        try:
            count = len(generate_slots(container, Spot(), 0.0))
        except DomainError as error:
            return Result.unknown(note(
                "facility.container_type_cannot_yield_slots",
                container_type_id=container_type_id,
                translation_key=error.translation_key,
            ))
        return Result.valid(
            LayoutDescription(container.id, container.layout.value, container.orientation_model.value, count)
        )

    def resolve_slot_azimuth(self, greenhouse_id: str, slot_id: str) -> Result[SlotAzimuth]:
        """Resolve a slot's compass azimuth from the current compass angle plus the stored placement.

        Recomputed on every call (guiding principle 3), so a corrected compass angle is honoured even though
        ``Slot.azimuth`` is only a cache. Unknown for orientation model "none".
        """
        greenhouse = self._find(Greenhouse, greenhouse_id)
        slot = self._find(Slot, slot_id)
        spot = self._find(Spot, slot.spot_id) if slot is not None else None
        if greenhouse is None or slot is None or spot is None or spot.greenhouse_id != greenhouse.id:
            return Result.unknown(note(
                "facility.slot_not_found_greenhouse",
                slot_id=slot_id,
                greenhouse_id=greenhouse_id,
            ))
        container = self._find(ContainerType, spot.container_type_id, global_store=True)
        if container is None:
            return Result.unknown(note(
                "facility.container_type_not_found",
                container_type_id=spot.container_type_id,
            ))
        if container.orientation_model is OrientationModel.NONE:
            return Result.unknown(note("facility.container_type_has_no_orientation"))
        try:
            fresh = generate_slots(container, spot, greenhouse.compass_angle)
        except DomainError as error:
            return Result.contradictory(note(
                "facility.slots_spot_cannot_generated",
                spot_id=spot.id,
                translation_key=error.translation_key,
            ))
        match = next((s for s in fresh if (s.level, s.index, s.side) == (slot.level, slot.index, slot.side)), None)
        if match is None or match.azimuth is None:
            return Result.contradictory(note(
                "facility.slot_does_not_exist_regenerated",
                slot_id=slot_id,
            ))
        return Result.valid(SlotAzimuth(slot.id, match.azimuth))

    def probe(self) -> dict[str, Result]:
        """Call every operation with neutral input."""
        return {
            "list_slots": self.list_slots("probe"),
            "describe_layout": self.describe_layout("probe"),
            "resolve_slot_azimuth": self.resolve_slot_azimuth("probe", "probe"),
        }

