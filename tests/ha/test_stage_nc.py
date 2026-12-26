"""Stage NC: the nutrient compromise per tank as services (``nutrient_grouping``, ``set_nutrient_compromise_settings``).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Both services only read or set the one limit.
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

TOMATO = "crop:solanum_lycopersicum"
CUCUMBER = "crop:cucumis_sativus"


async def _two_crops_on_one_circuit(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> dict[str, str]:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_circuit", {**gh, "name": "Main"}, response=True)
    await call_service("create_spot", {**gh, "name": "Tower 1", "container_type": tower_type_id})
    await call_service("assign_spot", {**gh, "spot": "Tower 1", "circuit": "Main"})
    start = (dt_util.utcnow() - timedelta(days=3)).isoformat()
    for index, crop in enumerate((TOMATO, CUCUMBER)):
        await call_service(
            "plant", {**gh, "crop": crop, "spot": "Tower 1", "slot_index": index, "level": 0, "start_event": "transplanting", "start": start}, response=True
        )
    return gh


async def test_the_grouping_names_tanks_circuits_crops_and_the_strong_limit(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    gh = await _two_crops_on_one_circuit(greenhouse, call_service, tower_type_id)
    result = await call_service("nutrient_grouping", gh, response=True)
    assert result["status"] == "estimated"
    view = result["value"]
    assert view["tanks"] == 1 and view["tanks_from"] == "circuits" and view["circuits"] == 1
    assert view["strong_percent"] == 20.0 and view["strong_origin"] == "developer default"
    assert {c["crop_id"] for c in view["crops"]} == {TOMATO, CUCUMBER}
    # With the first phase and no stage hint a crop may have no recipe (then it is listed as unknown, never guessed): only the
    # structure is asserted here, the numbers are covered by tests/core/test_stage_nc.py.
    assert view["suggested"]["method"] in ("exact", "singletons", "none") and len(view["suggested"]["groups"]) <= 1
    assert "not_tolerated_percent" in view and view["not_tolerated_origin"] == "developer default" and "warnings" in view
    (current,) = view["current"]
    assert current["name"] == "Main" and set(current["keys"]) == {c["key"] for c in view["crops"]}
    # planning: "what if I had 2 tanks"
    two = (await call_service("nutrient_grouping", {**gh, "tanks": 2}, response=True))["value"]
    assert two["tanks"] == 2 and two["tanks_from"] == "given" and len(two["suggested"]["groups"]) <= 2
    assert two["suggested"]["worst_percent"] == 0.0  # as many tanks as crops: no deviation
    # named crops replace the crops of the plantings
    named = (await call_service("nutrient_grouping", {**gh, "crops": [TOMATO]}, response=True))["value"]
    assert [c["crop_id"] for c in named["crops"]] == [TOMATO]
    with pytest.raises(Exception):  # noqa: B017, PT011 - schema error type belongs to the validation library
        await call_service("nutrient_grouping", {**gh, "tanks": 0}, response=True)


async def test_the_proposal_for_a_circuit_keeps_its_keys_and_adds_the_compromise(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    gh = await _two_crops_on_one_circuit(greenhouse, call_service, tower_type_id)
    proposal = await call_service("propose_nutrient_recipe", {**gh, "circuit": "Main", "stage": "vegetative"}, response=True)
    value = proposal["value"]
    for key in ("chosen", "chosen_crop_id", "conflict", "element_conflicts", "against_others", "reasons", "causes"):
        assert key in value  # the keys the panel reads stay
    if value["conflict"]:
        assert value["chosen"]["kind"] == "compromise" and value["compromise"]["status"] in ("ok", "compromise", "strong_compromise")
        assert value["alternative_single_recipe"] is None or value["alternative_single_recipe"]["recipe"]["kind"] != "compromise"


async def test_the_strong_limit_can_be_set_and_cleared(greenhouse: MockConfigEntry, call_service: Call) -> None:
    default = await call_service("set_nutrient_compromise_settings", {}, response=True)
    assert default["strong_percent"] == 20.0 and default["origin"] == "developer default"
    own = await call_service("set_nutrient_compromise_settings", {"strong_percent": 12.5}, response=True)
    assert own["strong_percent"] == 12.5 and own["origin"] == "own"
    view = await call_service("nutrient_grouping", {"entry_id": greenhouse.entry_id, "crops": [TOMATO]}, response=True)
    assert view["value"]["strong_percent"] == 12.5 and view["value"]["strong_origin"] == "own"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_nutrient_compromise_settings", {"strong_percent": 10, "clear": True}, response=True)
    assert error.value.translation_key == "value_set_and_cleared"
    tolerated = await call_service("set_nutrient_compromise_settings", {"not_tolerated_percent": 55}, response=True)
    assert tolerated["not_tolerated_percent"] == 55.0 and tolerated["not_tolerated_origin"] == "own" and tolerated["strong_percent"] == 12.5
    cleared = await call_service("set_nutrient_compromise_settings", {"clear": True}, response=True)
    assert cleared["strong_percent"] == 20.0 and cleared["origin"] == "developer default"
    assert cleared["not_tolerated_percent"] == 40.0 and cleared["not_tolerated_origin"] == "developer default"
