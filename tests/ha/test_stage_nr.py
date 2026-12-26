"""Stage NR: nutrient recipes of the registry, the proposal, the fertilizer dose and crop conditions as services.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. All four new services only read; the fertilizer
composition is the one new thing that is stored (``create_fertilizer`` / ``update_fertilizer``).
"""

from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

TOMATO = "crop:solanum_lycopersicum"
UF_VEGETATIVE = "recipe:r2_fg_src_uf_tomato_solanum_lycopersicum_vegetative_any"


async def _circuit_with_tomato(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> dict[str, str]:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_circuit", {**gh, "name": "Main"}, response=True)
    await call_service("create_spot", {**gh, "name": "Tower 1", "container_type": tower_type_id})
    await call_service("assign_spot", {**gh, "spot": "Tower 1", "circuit": "Main"})
    start = (dt_util.utcnow() - timedelta(days=3)).isoformat()
    await call_service(
        "plant", {**gh, "crop": TOMATO, "spot": "Tower 1", "slot_index": 0, "level": 0, "start_event": "transplanting", "start": start}, response=True
    )
    return gh


async def test_composition_is_stored_replaced_and_cleared(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_fertilizer", {"name": "Grow A", "composition": {"n": 80, "k": 120.5}, "composition_basis": "ml"}, response=True)
    row = next(f for f in (await call_service("list_inventory", gh, response=True))["fertilizers"] if f["name"] == "Grow A")
    assert row["composition"] == {"nutrient_n": 80.0, "nutrient_k": 120.5} and row["composition_basis"] == "ml"
    updated = await call_service("update_fertilizer", {"fertilizer": "Grow A", "composition": {"ca": 90}, "composition_basis": "g"}, response=True)
    assert updated["composition"] == {"nutrient_ca": 90.0} and updated["composition_basis"] == "g"  # replaced as a whole
    cleared = await call_service("update_fertilizer", {"fertilizer": "Grow A", "clear": ["composition"]}, response=True)
    assert cleared["composition"] == {} and cleared["composition_basis"] is None
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_fertilizer", {"fertilizer": "Grow A", "composition": {"ca": 90}}, response=True)
    assert error.value.translation_key == "fertilizer_composition_basis_missing"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("update_fertilizer", {"fertilizer": "Grow A", "composition": {"ca": 90}, "composition_basis": "g", "clear": ["composition"]}, response=True)
    assert error.value.translation_key == "fertilizer_value_set_and_cleared"


async def test_recipes_of_one_crop_are_listed_with_kind_and_sources(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    view = await call_service("nutrient_recipes", {**gh, "crop": TOMATO}, response=True)
    assert view["status"] == "estimated"
    (crop,) = view["value"]["crops"]
    entries = crop["proposal"]["entries"]
    assert {e["kind"] for e in entries} == {"recommendation"} and any(e["group_id"] == UF_VEGETATIVE for e in entries)
    uf = next(e for e in entries if e["group_id"] == UF_VEGETATIVE)
    assert uf["sources"] and uf["evidence"] == "university_extension" and uf["elements"][0]["element"] == "nutrient_n"
    basil = await call_service("nutrient_recipes", {**gh, "crop": "crop:ocimum_basilicum", "stage": "vegetative"}, response=True)
    assert basil["value"]["crops"][0]["proposal"]["chosen"]["kind"] == "trial"
    assert any("trial" in text for text in basil["assumptions"])
    with pytest.raises(ServiceValidationError) as error:
        await call_service("nutrient_recipes", gh, response=True)
    assert error.value.translation_key == "nutrient_recipes_target"


async def test_a_circuit_gets_a_proposal_from_its_crops_and_phase(greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str) -> None:
    gh = await _circuit_with_tomato(greenhouse, call_service, tower_type_id)
    proposal = await call_service("propose_nutrient_recipe", {**gh, "circuit": "Main", "stage": "vegetative"}, response=True)
    assert proposal["status"] == "estimated"
    assert proposal["value"]["chosen"]["group_id"] == UF_VEGETATIVE and proposal["value"]["conflict"] is False
    view = await call_service("nutrient_recipes", {**gh, "circuit": "Main", "stage": "vegetative"}, response=True)
    assert view["value"]["current"] is None and view["value"]["current_causes"]  # no stored recipe: said, not invented
    assert any("only shown" in text for text in proposal["assumptions"])
    empty = await call_service("create_circuit", {**gh, "name": "Empty"}, response=True)
    assert empty["circuit_id"]
    none = await call_service("propose_nutrient_recipe", {**gh, "circuit": "Empty"}, response=True)
    assert none["status"] == "unknown" and none["value"] is None


async def test_the_dose_needs_stored_compositions_and_meets_the_recipe(greenhouse: MockConfigEntry, call_service: Call) -> None:
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("create_fertilizer", {"name": "Bare"}, response=True)
    unknown = await call_service("fertilizer_dose", {**gh, "recipe": UF_VEGETATIVE}, response=True)
    assert unknown["status"] == "unknown" and unknown["value"] is None and unknown["causes"]
    await call_service("create_fertilizer", {"name": "Nitrate", "composition": {"n": 100}, "composition_basis": "ml"}, response=True)
    dose = await call_service("fertilizer_dose", {**gh, "recipe": UF_VEGETATIVE}, response=True)
    assert dose["status"] == "estimated"
    (nitrate,) = dose["value"]["fit"]["doses"]
    assert nitrate["name"] == "Nitrate" and nitrate["unit"] == "ml" and nitrate["amount"] == pytest.approx(0.7)  # 70 mg/L N
    elements = {e["element"]: e for e in dose["value"]["fit"]["elements"]}
    assert elements["nutrient_n"]["covered"] and elements["nutrient_n"]["percent"] == pytest.approx(0.0, abs=1e-6)
    assert elements["nutrient_k"]["covered"] is False and elements["nutrient_k"]["percent"] is None  # unknown, never 0
    assert dose["value"]["fit"]["missing"][0][1] == "Bare"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("fertilizer_dose", gh, response=True)
    assert error.value.translation_key == "fertilizer_dose_target"
    missing = await call_service("fertilizer_dose", {**gh, "recipe": "recipe:nope"}, response=True)
    assert missing["status"] == "unknown"


async def test_the_current_recipe_is_computed_from_compositions_and_compared(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str
) -> None:
    gh = await _circuit_with_tomato(greenhouse, call_service, tower_type_id)
    await call_service("create_fertilizer", {"name": "Nitrate", "composition": {"n": 100}, "composition_basis": "ml"}, response=True)
    await call_service("create_recipe", {**gh, "circuit": "Main", "items": [{"fertilizer": "Nitrate", "ml_per_l": 0.77}]}, response=True)
    view = await call_service("nutrient_recipes", {**gh, "circuit": "Main", "stage": "vegetative"}, response=True)
    assert view["value"]["current"]["elements"] == {"nutrient_n": pytest.approx(77.0)}
    (crop,) = view["value"]["crops"]
    deviation = next(d for d in dict(crop["against_current"])[UF_VEGETATIVE] if d["element"] == "nutrient_n")
    assert deviation["percent"] == pytest.approx(10.0)
    # a fertilizer without a composition makes the current recipe unknown, never partial
    await call_service("create_fertilizer", {"name": "Bare"}, response=True)
    await call_service("create_recipe", {**gh, "circuit": "Main", "phase": "", "items": [{"fertilizer": "Bare", "ml_per_l": 1}]}, response=True)
    again = await call_service("nutrient_recipes", {**gh, "circuit": "Main", "stage": "vegetative"}, response=True)
    assert again["value"]["current"] is None or again["value"]["current"]["elements"] == {}


async def test_crop_conditions_are_not_checked_without_ranges_or_readings(
    greenhouse: MockConfigEntry, call_service: Call, tower_type_id: str, hass: HomeAssistant
) -> None:
    gh = await _circuit_with_tomato(greenhouse, call_service, tower_type_id)
    result = await call_service("crop_conditions", {**gh, "circuit": "Main"}, response=True)
    (row,) = result["value"]
    assert row["crop_id"] == TOMATO
    assert row["root_zone"]["state"] == "not_checked" and row["vpd"]["state"] == "not_checked"
    assert row["root_zone"]["reasons"] and row["vpd"]["reasons"]
