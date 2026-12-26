"""Recording circuit events by hand (pure, no Home Assistant): dosing, tank change, refill and probe calibration.

Circuit events are the source of truth for the tank state: the fertilizer stock subtracts the dosed amounts (module D
``fertilizer_stock``), the tank change advice counts from the last tank change and the top-up trigger adds the refills
since then (``advise_tank_change``), and the probe calibration state reads ``SensorAssignment.calibrated_at``
(``probe_calibration``). Only events that have happened are recorded: a time in the future is refused.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime

from .errors import ValidationFailed
from .model.circuit import CircuitEvent, CircuitEventKind, EventSource, MeasuredQuantity, SensorAssignment

__all__ = ["RECORDABLE_KINDS", "new_circuit_event", "calibrate"]

#: Circuit event kinds the user records with ``new_circuit_event`` (a calibration goes through ``calibrate``).
RECORDABLE_KINDS = (CircuitEventKind.DOSING, CircuitEventKind.TANK_CHANGE, CircuitEventKind.REFILL)


def new_circuit_event(
    kind: CircuitEventKind,
    circuit_id: str,
    time: datetime,
    now: datetime,
    *,
    water_l: float | None = None,
    fertilizer_ml: dict[str, float] | None = None,
    values_after: dict[str, float] | None = None,
    note: str = "",
) -> CircuitEvent:
    """A validated manual circuit event (not stored yet).

    A dosing needs at least one fertilizer amount, a refill a water amount; a tank change may carry the water and the
    fertilizer of the fresh solution and the pH/EC measured afterwards. The amounts of every kind are subtracted from the
    fertilizer stock.
    """
    if kind not in RECORDABLE_KINDS:
        raise ValidationFailed("kind_not_allowed", kind=str(kind))
    if time > now:
        raise ValidationFailed("event_in_future", time=time.isoformat())
    amounts = {k: v for k, v in (fertilizer_ml or {}).items() if v}
    if kind is CircuitEventKind.DOSING and not amounts:
        raise ValidationFailed("dosing_needs_fertilizer")
    if kind is CircuitEventKind.REFILL and not water_l:
        raise ValidationFailed("refill_needs_water")
    event = CircuitEvent(
        circuit_id=circuit_id,
        kind=kind,
        time=time,
        water_l=water_l,
        fertilizer_ml=amounts,
        values_after=dict(values_after or {}),
        source=EventSource.MANUAL,
        note=note,
    )
    event.validate()
    return event


def calibrate(
    assignment: SensorAssignment, time: datetime, now: datetime, interval_days: float | None = None, note: str = ""
) -> tuple[SensorAssignment, CircuitEvent | None]:
    """The sensor with ``calibrated_at`` set to ``time`` (and its own interval, if given) and the calibration event.

    Only pH and EC probes are calibrated here. The event belongs to the circuit of the sensor; a sensor that is not
    assigned to a circuit gets no event (its ``calibrated_at`` is the record). A calibration older than the stored one
    keeps the newer date.
    """
    if assignment.quantity not in (MeasuredQuantity.PH, MeasuredQuantity.EC):
        raise ValidationFailed("calibration_not_supported", quantity=assignment.quantity.value)
    if time > now:
        raise ValidationFailed("event_in_future", time=time.isoformat())
    latest = time if assignment.calibrated_at is None or time > assignment.calibrated_at else assignment.calibrated_at
    changes: dict[str, object] = {"calibrated_at": latest}
    if interval_days is not None:
        changes["calibration_interval_days"] = interval_days
    updated = dataclasses.replace(assignment, **changes)
    updated.validate()
    event = None
    if assignment.scope_kind == "circuit" and assignment.scope_id:
        event = CircuitEvent(
            circuit_id=assignment.scope_id,
            kind=CircuitEventKind.CALIBRATION,
            time=time,
            source=EventSource.MANUAL,
            note=note or f"{assignment.quantity.value} {assignment.entity_id}",
        )
        event.validate()
    return updated, event
