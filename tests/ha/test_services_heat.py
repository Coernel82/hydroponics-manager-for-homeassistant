"""Service actions that build the heat system (module L): collector type, array, storage and consumers.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI or the live instance.
Stage D3 (deliberately changed): ``design`` and ``kind`` are required (developer decision 24), so every call names them;
a heating zone is a greenhouse entry (decision 25), so the consumers here without a greenhouse are third parties.
"""

import dataclasses
from collections.abc import Awaitable, Callable
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.heat import HeatConsumer
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def test_build_and_list_heat_system(heat_system: MockConfigEntry, call_service: Call) -> None:
    """Members are created, linked to the heat system and listed; unset numbers stay empty."""
    ctype = await call_service("create_collector_type", {"name": "Test collector", "design": "flat_plate", "eta0": 0.8}, response=True)
    array = await call_service(
        "create_collector_array",
        {"entry_id": heat_system.entry_id, "name": "Roof", "collector_type": "Test collector", "area_m2": 4.0},
        response=True,
    )
    storage = await call_service(
        "create_heat_storage", {"entry_id": heat_system.entry_id, "name": "Tank", "volume_l": 300}, response=True
    )
    consumer = await call_service(
        "create_heat_consumer", {"entry_id": heat_system.entry_id, "name": "House", "kind": "third_party", "priority": 1}, response=True
    )
    listed = await call_service("list_heat_system", {"entry_id": heat_system.entry_id}, response=True)
    assert [a["id"] for a in listed["collector_arrays"]] == [array["collector_array_id"]]
    assert listed["collector_arrays"][0]["collector_type_id"] == ctype["collector_type_id"]
    assert listed["collector_arrays"][0]["tilt_deg"] is None
    assert [s["id"] for s in listed["heat_storages"]] == [storage["heat_storage_id"]]
    assert [c["id"] for c in listed["heat_consumers"]] == [consumer["heat_consumer_id"]]
    assert listed["heat_consumers"][0]["heat_loss_coefficient_w_per_k"] is None
    assert listed["heat_consumers"][0]["target_name"] is None
    assert any(t["name"] == "Test collector" for t in listed["collector_types"])


async def test_design_and_kind_are_required(heat_system: MockConfigEntry, call_service: Call) -> None:
    """Developer decision 24: a collector type without its design and a consumer without its kind are refused."""
    with pytest.raises(vol.Invalid):
        await call_service("create_collector_type", {"name": "No design"})
    with pytest.raises(vol.Invalid):
        await call_service("create_heat_consumer", {"entry_id": heat_system.entry_id, "name": "No kind"})


async def test_consumer_minimum_above_target_is_rejected(heat_system: MockConfigEntry, call_service: Call) -> None:
    """A minimum temperature above the target temperature is a validation error."""
    with pytest.raises(ServiceValidationError):
        await call_service(
            "create_heat_consumer",
            {"entry_id": heat_system.entry_id, "name": "x", "kind": "third_party", "min_temperature_c": 20, "target_temperature_c": 10},
        )


async def test_heat_services_reject_a_greenhouse_entry(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """The heat-system services only accept a heat-system entry."""
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_heat_storage", {"entry_id": greenhouse.entry_id, "name": "Tank"})
    assert error.value.translation_key == "wrong_entry_type_heat_system"  # the key names the expected entry type


async def test_a_heating_zone_is_a_greenhouse_entry(
    hass: Any, greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    """Developer decision 25: the target of a heating zone is a greenhouse entry (by id or title), required and unique."""
    base = {"entry_id": heat_system.entry_id, "kind": "heating_zone"}
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_heat_consumer", {**base, "name": "Zone"})
    assert error.value.translation_key == "heat_target_required"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_heat_consumer", {**base, "name": "Zone", "target_id": heat_system.entry_id})
    assert error.value.translation_key == "heat_target_not_greenhouse"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_heat_consumer", {**base, "name": "Zone", "target_id": "no such entry"})
    assert error.value.translation_key == "entry_not_found"
    zone = await call_service("create_heat_consumer", {**base, "name": "Zone", "target_id": "test GREENHOUSE"}, response=True)
    stored = heat_system.runtime_data.repository.get(HeatConsumer, zone["heat_consumer_id"])
    assert stored.target_id == greenhouse.entry_id  # the title is resolved, the entry id stored
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_heat_consumer", {**base, "name": "Zone 2", "target_id": greenhouse.entry_id})
    assert error.value.translation_key == "heat_zone_taken"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_heat_consumer", {"entry_id": heat_system.entry_id, "name": "House", "kind": "third_party", "target_id": "x"})
    assert error.value.translation_key == "heat_target_third_party"
    listed = await call_service("list_heat_system", {"entry_id": heat_system.entry_id}, response=True)
    assert [(c["name"], c["target_name"]) for c in listed["heat_consumers"]] == [("Zone", "Test greenhouse")]


async def test_a_heating_zone_uses_the_heat_loss_coefficient_of_its_greenhouse(
    greenhouse: MockConfigEntry, heat_system: MockConfigEntry, call_service: Call
) -> None:
    """Without its own UA a heating zone uses the one of its greenhouse and names it; without any it stays unknown."""
    await call_service(
        "create_heat_consumer",
        {"entry_id": heat_system.entry_id, "name": "Zone", "kind": "heating_zone", "target_id": greenhouse.entry_id, "target_temperature_c": 20},
    )
    args = {"entry_id": heat_system.entry_id, "consumer": "Zone", "outdoor_temps_c": [10], "solar_gains_w": [0]}
    unknown = await call_service("heat_demand", args, response=True)
    assert unknown["status"] == "unknown" and any("Test greenhouse" in c for c in unknown["causes"])
    data = greenhouse.runtime_data
    house = data.repository.get(Greenhouse, data.greenhouse_id)
    data.repository.update(dataclasses.replace(house, heat_loss_coefficient=50.0))
    known = await call_service("heat_demand", args, response=True)
    assert known["status"] == "estimated" and known["value"]["kwh"] == pytest.approx(0.5)
    assert any("Test greenhouse" in a for a in known["assumptions"])


async def test_heat_demand_and_distribution(heat_system: MockConfigEntry, call_service: Call) -> None:
    """Demand needs the consumer's UA and both series; distribution serves low priority numbers first."""
    first = await call_service(
        "create_heat_consumer",
        {"entry_id": heat_system.entry_id, "name": "A", "kind": "third_party", "priority": 1, "target_temperature_c": 20, "heat_loss_coefficient_w_per_k": 10},
        response=True,
    )
    await call_service("create_heat_consumer", {"entry_id": heat_system.entry_id, "name": "B", "kind": "third_party", "priority": 2}, response=True)
    demand = await call_service(
        "heat_demand",
        {"entry_id": heat_system.entry_id, "consumer": "A", "outdoor_temps_c": [10, 10], "solar_gains_w": [0, 0]},
        response=True,
    )
    assert demand["status"] == "estimated"
    assert demand["value"]["kwh"] == pytest.approx(0.2)
    unknown = await call_service(
        "heat_demand", {"entry_id": heat_system.entry_id, "consumer": "B", "outdoor_temps_c": [10], "solar_gains_w": [0]}, response=True
    )
    assert unknown["status"] == "unknown"
    shared = await call_service(
        "distribute_heat",
        {"entry_id": heat_system.entry_id, "available_kwh": 1.0, "demand_kwh": {first["heat_consumer_id"]: 0.6, "B": 0.6}},
        response=True,
    )
    # Stage D3: the keys of the answer are allocated_kwh and uncovered_kwh (the dataclass fields); the test read them
    # under shorter names that the service never returned. The figures are unchanged, and B gets the rest.
    allocated, uncovered = shared["value"]["allocated_kwh"], shared["value"]["uncovered_kwh"]
    assert allocated[first["heat_consumer_id"]] == pytest.approx(0.6)
    assert uncovered[first["heat_consumer_id"]] == pytest.approx(0.0)
    assert sum(allocated.values()) == pytest.approx(1.0)
