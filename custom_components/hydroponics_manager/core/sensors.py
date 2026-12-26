"""Generic sensor assignments: which Home Assistant entity delivers which quantity, and where it applies.

Nothing is hardcoded: every measured quantity of the software (air temperature, humidity, solution temperature, PAR, ...)
is mapped to an entity in the setup. A sensor with a scope (circuit, light zone, heat system) wins over a greenhouse-wide
one. Raw values are converted to internal units at the boundary by the time-series source (``core/units.py``).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable

from .model.circuit import MeasuredQuantity, SensorAssignment
from .repository import Repository

__all__ = ["HEAT_SYSTEM_SCOPE", "SCOPE_KINDS", "find_assignment", "move_heat_assignments"]

SCOPE_KINDS = ("greenhouse", "circuit", "light_zone", "heat_system")
#: Scope of a sensor of a heat system. Since stage D3 (developer decision 27) such an assignment lives in the store of the
#: heat-system entry, next to the heat system it belongs to, not in a greenhouse store.
HEAT_SYSTEM_SCOPE = "heat_system"


def move_heat_assignments(
    source: Repository, resolve: Callable[[str], tuple[str, Repository] | None]
) -> list[tuple[str, str]]:
    """Move the active heat-system sensor assignments out of a greenhouse store (stage D3, developer decision 27).

    Before stage D3 such an assignment was stored in the store of the greenhouse entry the call named. ``resolve`` maps
    its stored scope (the heat system id the panel sent, or what a call named) to the heat system id and the store of
    its heat-system entry, or ``None`` when that is not known now (the entry is not loaded, or no heat system matches):
    then the assignment stays where it is and a later run tries again.

    A moved assignment keeps its id (references to it stay valid) and is added to the heat-system store with the heat
    system id as its scope; the original in the greenhouse store is archived, never deleted. When the heat-system store
    already has an active assignment of the same quantity for that heat system (made later through the heat-system
    entry, or moved there from another greenhouse first), that one stays and the original is only archived: one active
    assignment per quantity and place, as a new assignment replaces an older one. Archived originals are never touched
    again, so a second run changes nothing. Returns ``(assignment id, heat system id)`` of every assignment handled.
    """
    handled: list[tuple[str, str]] = []
    for assignment in source.list(SensorAssignment):
        if not isinstance(assignment, SensorAssignment) or assignment.scope_kind != HEAT_SYSTEM_SCOPE:
            continue
        target = resolve(assignment.scope_id or "")
        if target is None:
            continue
        system_id, store = target
        known = {a.id for a in store.list(SensorAssignment, include_archived=True)}
        taken = any(
            isinstance(a, SensorAssignment) and a.quantity is assignment.quantity
            and a.scope_kind == HEAT_SYSTEM_SCOPE and a.scope_id == system_id
            for a in store.list(SensorAssignment)
        )  # fmt: skip
        if assignment.id not in known and not taken:
            store.add(dataclasses.replace(assignment, scope_id=system_id))
        source.update(dataclasses.replace(assignment, archived=True))
        handled.append((assignment.id, system_id))
    return handled


def find_assignment(
    repo: Repository, quantity: MeasuredQuantity, scope_kind: str | None = None, scope_id: str | None = None
) -> SensorAssignment | None:
    """Return the active assignment for ``quantity`` at the scope, else the greenhouse-wide one, else ``None``."""
    assignments = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment) and a.quantity is quantity]
    if scope_kind and scope_id:
        for a in assignments:
            if a.scope_kind == scope_kind and a.scope_id == scope_id:
                return a
    return next((a for a in assignments if a.scope_kind in (None, "greenhouse")), None)
