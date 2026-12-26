"""Stage P2 service actions: planting start events and planned dates, yield estimate, circuit events, probe calibration,
rotation, supply gaps and the self-sufficiency breakdown.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI or the live instance.
"""

import dataclasses
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingEvent
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]


def _iso(days: float) -> str:
    return (dt_util.utcnow() + timedelta(days=days)).isoformat()


async def _plant(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str, **data: Any) -> dict[str, Any]:
    await call_service("create_spot", {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id}, response=True)
    return await call_service("plant", {"entry_id": greenhouse.entry_id, "spot": "Tower 1", **data}, response=True)


async def test_plant_with_a_sowing_writes_the_event_and_planned_dates(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A past sowing is active with an actual sowing event; the registry gives the planned dates of lettuce."""
    planted = await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(-5), start_event="sowing", plant_count=4)
    assert planted["status"] == "active"
    assert planted["planned"]["planned_sowing"] is not None
    assert planted["planned"]["planned_first_harvest"] is not None
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    row = next(p for p in inventory["plantings"] if p["id"] == planted["planting_id"])
    assert [(e["kind"], e["origin"]) for e in row["events"]] == [("sowing", "actual")]
    assert row["start_event"] == "sowing" and row["plant_count"] == 4


async def test_future_planting_is_planned_and_can_be_cancelled(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A future start is stored as planned, writes no event (a plan) and can still be cancelled."""
    planted = await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(10), start_event="transplanting")
    assert planted["status"] == "planned"
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    row = next(p for p in inventory["plantings"] if p["id"] == planted["planting_id"])
    assert row["status"] == "planned" and row["events"] == []
    result = await call_service("cancel_planting", {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}, response=True)
    assert result["status"] == "cancelled"


async def test_planting_dates_set_clear_and_derive(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> None:
    """Planned dates can be set, cleared and derived; the calendar shows a planned end as free from (planned)."""
    planted = await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(-1), start_event="sowing")
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    out = await call_service("set_planting_dates", {**args, "planned_end": _iso(60)}, response=True)
    assert out["planned"]["planned_end"] is not None
    calendar = await call_service("year_calendar", {"entry_id": greenhouse.entry_id}, response=True)
    row = next(e for e in calendar["value"] if e["planting_id"] == planted["planting_id"])
    assert row["free_from_planned"] is True
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_planting_dates", {**args, "planned_end": _iso(60), "clear": ["planned_end"]})
    assert error.value.translation_key == "planting_dates_set_and_cleared"
    out = await call_service("set_planting_dates", {**args, "clear": ["planned_end"]}, response=True)
    assert out["planned"]["planned_end"] is None
    out = await call_service("set_planting_dates", {**args, "derive": True}, response=True)
    assert out["planned"]["planned_first_harvest"] is not None


async def test_a_passed_planned_start_waits_for_confirmation_and_is_confirmed_back_dated(
    greenhouse: MockConfigEntry,
    call_service: Call,
    tower_type_id: str,
    sensor_state: Callable[[MockConfigEntry, str], str],
) -> None:
    """Owner decision 2026-10-26 (stage D1): nothing flips a planned planting; the user confirms the start, back-dated.

    Before D1 every planting write stored a planned planting whose start had passed as active; that test changed
    deliberately: the planting stays planned, waits for confirmation and refuses harvests until the start is confirmed.
    """
    planted = await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(10), start_event="sowing")
    assert planted["status"] == "planned"
    repo = greenhouse.runtime_data.repository
    occupancy = next(o for o in repo.list(Occupancy) if o.planting_id == planted["planting_id"])
    planned_start = dt_util.utcnow() - timedelta(days=4)
    repo.update(dataclasses.replace(occupancy, start=planned_start))  # time has passed the start
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    await call_service("set_planting_dates", {**args, "planned_end": _iso(60)}, response=True)
    assert repo.get(Planting, planted["planting_id"]).status.value == "planned"  # no automatic flip any more
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    row = next(p for p in inventory["plantings"] if p["id"] == planted["planting_id"])
    assert row["awaiting_confirmation"] is True and row["status"] == "planned"
    tasks = await call_service("upcoming_tasks", {"entry_id": greenhouse.entry_id}, response=True)
    assert "confirm_start" in [t["title_key"] for t in tasks["value"]]
    assert sensor_state(greenhouse, "active_plantings") == "0"  # not started until confirmed (the sensor agrees)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("record_harvest", {**args, "weight_kg": 0.1})
    assert error.value.translation_key == "planting_start_unconfirmed"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("confirm_planting_start", {**args, "at": _iso(1)})
    assert error.value.translation_key == "event_in_future"
    confirmed = await call_service("confirm_planting_start", args, response=True)  # default: the planned start
    assert confirmed["status"] == "active" and confirmed["shift_days"] == 0
    assert sensor_state(greenhouse, "active_plantings") == "1"
    events = [e for e in repo.list(PlantingEvent) if e.planting_id == planted["planting_id"]]
    assert [(e.kind.value, e.origin.value, e.time) for e in events] == [("sowing", "actual", planned_start)]
    with pytest.raises(ServiceValidationError) as error:
        await call_service("confirm_planting_start", args)
    assert error.value.translation_key == "planting_not_planned"


async def test_confirmation_with_a_later_date_moves_the_occupancy_and_the_plan(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """A start confirmed for a later day books the slot from that day and moves the later planned dates with it."""
    planted = await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(10), start_event="sowing")
    repo = greenhouse.runtime_data.repository
    occupancy = next(o for o in repo.list(Occupancy) if o.planting_id == planted["planting_id"])
    planned_start = dt_util.utcnow() - timedelta(days=6)
    repo.update(dataclasses.replace(occupancy, start=planned_start))
    before = repo.get(Planting, planted["planting_id"]).planned_first_harvest
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    real = (planned_start + timedelta(days=2)).isoformat()
    confirmed = await call_service("confirm_planting_start", {**args, "at": real}, response=True)
    assert confirmed["shift_days"] == pytest.approx(2)
    assert repo.get(Planting, planted["planting_id"]).planned_first_harvest == before + timedelta(days=2)
    assert next(o for o in repo.list(Occupancy) if o.planting_id == planted["planting_id"]).start == planned_start + timedelta(days=2)


async def test_a_started_planting_without_history_can_be_cancelled(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """Developer decision 13: a planting entered by mistake is cancelled even after its start, as long as nothing grew."""
    planted = await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(-2), start_event="direct_sowing")
    assert planted["start_event"] == "direct_sowing" and planted["planned"]["planned_transplanting"] is None
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert next(p for p in inventory["plantings"] if p["id"] == planted["planting_id"])["can_cancel"] is True
    assert (await call_service("cancel_planting", args, response=True))["status"] == "cancelled"
    harvested = await call_service(
        "plant", {"entry_id": greenhouse.entry_id, "spot": "Tower 1", "crop": "crop:lactuca_sativa", "start": _iso(-2),
                  "start_event": "sowing", "plant_count": 2}, response=True,
    )  # fmt: skip
    hargs = {"entry_id": greenhouse.entry_id, "planting_id": harvested["planting_id"]}
    await call_service("record_harvest", {**hargs, "weight_kg": 0.1}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("cancel_planting", hargs)
    assert error.value.translation_key == "planting_cancel_refused"


async def test_plant_requires_the_start(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> None:
    """Developer decision 15: ``start_event`` is required (the schema refuses a call without it)."""
    await call_service("create_spot", {"entry_id": greenhouse.entry_id, "name": "Tower 1", "container_type": tower_type_id}, response=True)
    with pytest.raises(vol.Invalid):
        await call_service("plant", {"entry_id": greenhouse.entry_id, "spot": "Tower 1", "crop": "crop:lactuca_sativa"})


async def test_harvest_without_amount_uses_one_yield_estimate(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    """Without weight and pieces the yield estimate is stored once; without a plant count it is refused with the reason."""
    planted = await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(-40), start_event="sowing", plant_count=4)
    args = {"entry_id": greenhouse.entry_id, "planting_id": planted["planting_id"]}
    first = await call_service("record_harvest", args, response=True)
    assert first["estimate_created"] is True and first["estimated_total_yield_kg"] > 0
    second = await call_service("record_harvest", args, response=True)
    assert second["estimate_created"] is False and second["yield_estimate_id"] == first["yield_estimate_id"]


async def test_circuit_events_deduct_stock_and_feed_the_tank_change_advice(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Dosing, tank change and refill are recorded; future events and incomplete ones are refused."""
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main", "volume_l": 80}, response=True)
    await call_service("create_fertilizer", {"name": "Grow A", "stock_ml": 500}, response=True)
    base = {"entry_id": greenhouse.entry_id, "circuit": "Main"}
    await call_service("record_circuit_event", {**base, "kind": "dosing", "fertilizers": [{"fertilizer": "Grow A", "ml": 25}]}, response=True)
    stock = await call_service("fertilizer_stock", {"entry_id": greenhouse.entry_id, "fertilizer": "Grow A"}, response=True)
    assert stock["value"]["remaining_ml"] == 475
    for data, key in (
        ({"kind": "dosing"}, "dosing_needs_fertilizer"),
        ({"kind": "refill"}, "refill_needs_water"),
        ({"kind": "tank_change", "at": _iso(1)}, "event_in_future"),
    ):
        with pytest.raises(ServiceValidationError) as error:
            await call_service("record_circuit_event", {**base, **data})
        assert error.value.translation_key == key
    await call_service("record_circuit_event", {**base, "kind": "tank_change", "water_l": 80, "at": _iso(-30)}, response=True)
    advice = await call_service("advise_tank_change", base, response=True)
    assert advice["status"] == "estimated" and advice["value"]["advice"] == "overdue"


async def test_probe_calibration_is_recorded_and_judged(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """A pH probe is never calibrated first (unknown drift), then overdue after an old calibration."""
    await call_service("create_circuit", {"entry_id": greenhouse.entry_id, "name": "Main"}, response=True)
    assigned = await call_service(
        "assign_sensor",
        {"entry_id": greenhouse.entry_id, "quantity": "ph", "entity_id": "sensor.ph", "scope_kind": "circuit", "scope": "Main", "input_unit": "pH"},
        response=True,
    )
    state = await call_service("probe_calibration", {"entry_id": greenhouse.entry_id}, response=True)
    assert state["value"][0]["state"] == "never"
    out = await call_service(
        "record_calibration", {"entry_id": greenhouse.entry_id, "assignment_id": assigned["assignment_id"], "at": _iso(-40)}, response=True
    )
    assert out["event_id"] is not None
    state = await call_service("probe_calibration", {"entry_id": greenhouse.entry_id}, response=True)
    assert state["value"][0]["state"] == "overdue"


async def test_planning_reads_answer(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> None:
    """Rotation, supply gaps and both breakdowns answer with a result status (no crash without data)."""
    await call_service("set_household", {"person_count": 2}, response=True)
    await call_service("set_demand", {"crop": "crop:lactuca_sativa", "amount_per_person_per_week": 0.3, "unit": "kg"}, response=True)
    await _plant(greenhouse, call_service, tower_type_id, crop="crop:lactuca_sativa", start=_iso(-5), start_event="sowing", plant_count=4)
    entry = {"entry_id": greenhouse.entry_id}
    assert (await call_service("rotation_proposals", entry, response=True))["status"] in ("estimated", "unknown")
    gaps = await call_service("supply_gaps", entry, response=True)
    assert gaps["status"] == "estimated"
    for basis in ("forecast", "actual"):
        result = await call_service("supply_breakdown", {**entry, "basis": basis}, response=True)
        assert result["status"] == "estimated"
