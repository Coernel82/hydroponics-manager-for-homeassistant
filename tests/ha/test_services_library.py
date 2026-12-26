"""Stage P1 in the HA layer: crop details with registry values, own crop values, crop notes, demand suggestions."""

from collections.abc import Awaitable, Callable
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def test_library_lists_names_months_and_traits(greenhouse: MockConfigEntry, call_service: Call) -> None:
    library = await call_service("list_library", {}, response=True)
    crops = {c["id"]: c for g in library["groups"] for c in g["crops"]}
    assert len([c for c in crops.values() if c["from_registry"]]) == 49  # 34 up to offline-7, 15 new in offline-8 (stage R2)
    strawberry = crops["crop:fragaria_ananassa"]
    assert strawberry["common_names_de"][0] == "Erdbeere"
    assert strawberry["harvest_months"] == [] and strawberry["harvest_months_origin"] is None  # unknown: all months open
    assert crops["crop:solanum_lycopersicum"]["harvest_months"] == list(range(3, 13))
    albion = next(v for v in strawberry["varieties"] if v["name"] == "Albion")
    assert albion["flowering_type"] == "day_neutral" and albion["trait_sources"]["flowering_type"]["source"]


async def test_crop_details_name_the_origin_of_every_value(greenhouse: MockConfigEntry, call_service: Call) -> None:
    details = await call_service("crop_details", {"crop": "Tomate"}, response=True)
    values = {v["field"]: v for v in details["values"]}
    assert values["expected_yield_per_plant"]["origin"] == "registry"
    assert values["expected_yield_per_plant"]["registry"]["sources"][0]["source_id"] == "source:uf_report_98_11"
    assert values["total_growth_days"]["origin"] is None and values["total_growth_days"]["value"] is None
    assert any(sv["picked_by"] == [] for sv in details["source_values"])  # values not chosen are listed too
    assert details["crop"]["registry_note"]


async def test_own_crop_values_win_and_can_be_cleared(greenhouse: MockConfigEntry, call_service: Call) -> None:
    await call_service("set_crop_values", {"crop": "crop:solanum_lycopersicum", "piece_weight": 0.2, "harvest_months": [6, 7]}, response=True)
    values = {v["field"]: v for v in (await call_service("crop_details", {"crop": "crop:solanum_lycopersicum"}, response=True))["values"]}
    assert (values["piece_weight"]["value"], values["piece_weight"]["origin"]) == (0.2, "own")
    assert values["harvest_months"]["value"] == [6, 7]
    await call_service("set_crop_values", {"crop": "crop:solanum_lycopersicum", "clear": ["piece_weight", "harvest_months"]}, response=True)
    values = {v["field"]: v for v in (await call_service("crop_details", {"crop": "crop:solanum_lycopersicum"}, response=True))["values"]}
    assert values["piece_weight"]["origin"] == "registry" and values["harvest_months"]["origin"] == "registry"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_values", {"crop": "crop:solanum_lycopersicum"}, response=True)
    assert error.value.translation_key == "crop_values_missing"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_values", {"crop": "crop:solanum_lycopersicum", "piece_weight": 0.1, "clear": ["piece_weight"]}, response=True)
    assert error.value.translation_key == "crop_value_set_and_cleared"


async def test_own_care_rules_and_planting_months(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Own care rules follow the registry rules (same key: the own one wins in module F); clearing keeps the registry rules."""
    await call_service(
        "set_crop_values",
        {"crop": "Tomato", "suitable_months": [3, 4], "care_rules": [{"key": "pollination", "text": "Every 2 days", "interval_days": 2}]},
        response=True,
    )
    details = await call_service("crop_details", {"crop": "Tomato"}, response=True)
    assert [(r["key"], r["own"]) for r in details["care_rules"]][-1] == ("pollination", True)
    assert sum(1 for r in details["care_rules"] if not r["own"]) == 6  # offline-5 (stage R-int): leaf removal and topping added
    assert {v["field"]: v for v in details["values"]}["suitable_months"]["value"] == [3, 4]
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_values", {"crop": "Tomato", "care_rules": [{"key": "a", "text": "x"}, {"key": "a", "text": "y"}]}, response=True)
    assert error.value.translation_key == "care_rule_key_duplicate"
    await call_service("set_crop_values", {"crop": "Tomato", "clear": ["care_rules"]}, response=True)
    details = await call_service("crop_details", {"crop": "Tomato"}, response=True)
    assert [r["own"] for r in details["care_rules"]] == [False] * 6


async def test_crop_note_is_stored_and_archived(greenhouse: MockConfigEntry, call_service: Call) -> None:
    out = await call_service("set_crop_note", {"crop": "Basil", "text": "Keep warm"}, response=True)
    assert out["archived"] is False
    assert (await call_service("crop_details", {"crop": "Basil"}, response=True))["note"]["text"] == "Keep warm"
    out = await call_service("set_crop_note", {"crop": "Basil", "text": ""}, response=True)
    assert out["archived"] is True
    assert (await call_service("crop_details", {"crop": "Basil"}, response=True))["note"] is None


async def test_demand_suggestions_and_portion_calculator(greenhouse: MockConfigEntry, call_service: Call) -> None:
    unknown = await call_service("demand_suggestions", {"crop": "Tomato"}, response=True)
    assert unknown["persons"] is None and unknown["suggestions"][0]["kg_per_week"] is None  # no household: unknown, no default
    await call_service("set_household", {"person_count": 2}, response=True)
    out = await call_service("demand_suggestions", {"crop": "Tomato", "portion_g": 110, "portions_per_week": 7, "months": [7]}, response=True)
    row = out["suggestions"][0]
    assert out["persons"] == 2 and out["persons_from"] == "household"
    assert row["kg_per_person_week"] == pytest.approx(27.6 * 7 / 365.25, abs=1e-3)
    assert row["kg_per_week"] == pytest.approx(2 * row["kg_per_person_week"])
    assert out["calculation"]["kg_per_person_week"] == pytest.approx(0.77)
    assert out["calculation"]["kg_in_months"] == pytest.approx(0.77 * 2 * 31 / 7)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("demand_suggestions", {"portion_g": 110}, response=True)
    assert error.value.translation_key == "portion_needs_frequency"


async def test_taken_suggestion_is_stored_as_rule_of_thumb(greenhouse: MockConfigEntry, call_service: Call) -> None:
    await call_service(
        "set_demand",
        {"crop": "Tomato", "amount_per_person_per_week": 0.529, "unit": "kg", "origin": "rule_of_thumb", "evidence_level": "official_statistics"},
        response=True,
    )
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert [d["origin"] for d in inventory["demands"]] == ["rule_of_thumb"]


async def test_crop_details_with_traits_systems_and_sourced_intervals(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Stage R-int: the cultivation facts with their sources, plants per slot by system, sourced care intervals."""
    chives = await call_service("crop_details", {"crop": "Schnittlauch"}, response=True)
    kinds = {(t["kind"], t["value"]) for t in chives["traits"]}
    assert {("propagation", "division"), ("life_cycle", "perennial")} <= kinds
    assert all(t["source"] and t["url"] for t in chives["traits"])
    rules = {r["key"]: r for r in chives["care_rules"]}
    assert (rules["harvest"]["effective_interval_days"], rules["harvest"]["interval_origin"]) == (35.0, "registry")
    assert rules["harvest"]["interval_registry"]["registry_value_ids"] == ["rv:chives_care_harvest"]
    values = {v["field"]: v for v in chives["values"]}
    assert (values["regrowth_interval_days"]["value"], values["regrowth_interval_days"]["unit"]) == (35.0, "d")
    tomato = await call_service("crop_details", {"crop": "crop:solanum_lycopersicum"}, response=True)
    assert {x["system"]: x["value"] for x in tomato["system_values"]} == {"bucket": 2.0, "slab": 2.0}
    assert {r["key"]: r for r in tomato["care_rules"]}["suckering"]["growth_forms"] == ["indeterminate"]
    robin = await call_service("crop_details", {"crop": "crop:solanum_lycopersicum", "variety": "Red Robin"}, response=True)
    assert not any(t["value"] == "bucket" and t["growth_forms"] for t in robin["traits"])  # the bucket trait is for indeterminate tomatoes


async def test_new_crop_values_can_be_set_and_cleared(greenhouse: MockConfigEntry, call_service: Call) -> None:
    """Stage R-int: productive years, regrowth and succession interval, plant spacing are own values like the others."""
    await call_service("set_crop_values", {"crop": "Schnittlauch", "regrowth_interval_days": 21, "plant_spacing_m": 0.2}, response=True)
    values = {v["field"]: v for v in (await call_service("crop_details", {"crop": "Schnittlauch"}, response=True))["values"]}
    assert (values["regrowth_interval_days"]["value"], values["regrowth_interval_days"]["origin"]) == (21.0, "own")
    assert values["plant_spacing_m"]["value"] == 0.2
    await call_service("set_crop_values", {"crop": "Schnittlauch", "clear": ["regrowth_interval_days"]}, response=True)
    values = {v["field"]: v for v in (await call_service("crop_details", {"crop": "Schnittlauch"}, response=True))["values"]}
    assert (values["regrowth_interval_days"]["value"], values["regrowth_interval_days"]["origin"]) == (35.0, "registry")
    with pytest.raises(vol.Invalid):  # the schema refuses a negative value
        await call_service("set_crop_values", {"crop": "Schnittlauch", "plant_spacing_m": -1}, response=True)
