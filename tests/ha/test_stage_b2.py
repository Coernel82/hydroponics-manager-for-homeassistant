"""Stage B2: own climate values, own crop names, stage values and the checker marks as services.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The pure parts are in ``tests/core/test_stage_b2.py``.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

LETTUCE = "crop:lactuca_sativa"


async def test_own_climate_values_are_set_shown_and_cleared(hass: HomeAssistant, call_service: Call) -> None:
    created = await call_service("create_crop", {"name": "Own herb", "scientific_name": "Herba propria"}, response=True)
    crop = created["crop_id"]
    answer = await call_service(
        "set_crop_climate",
        {"crop": crop, "frost_limit": -1.5, "frost_sensitivity": "moderate", "root_zone_temperature_min": 16, "air_temperature_max": 30},
        response=True,
    )
    assert answer["set"] == ["air_temperature_max", "frost_limit", "frost_sensitivity", "root_zone_temperature_min"]
    assert answer["not_read_yet"] == ["air_temperature_max"]
    rows = {r["field"]: r for r in answer["climate"]}
    assert rows["frost_limit"]["own"] == -1.5 and rows["frost_sensitivity"]["origin"] == "own"
    details = await call_service("crop_details", {"crop": crop}, response=True)
    assert details["crop"]["provenance"]["climate.frost_limit"] == "user"
    cleared = await call_service("set_crop_climate", {"crop": crop, "clear": ["frost_limit"]}, response=True)
    assert {r["field"]: r for r in cleared["climate"]}["frost_limit"]["own"] is None
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_climate", {"crop": crop}, response=True)
    assert error.value.translation_key == "crop_climate_missing"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_climate", {"crop": crop, "root_zone_temperature_max": 10}, response=True)
    assert error.value.translation_key == "range_min_greater_than_max"


async def test_own_crop_is_renamed_and_found_by_its_old_name(hass: HomeAssistant, call_service: Call) -> None:
    created = await call_service("create_crop", {"name": "Bush basil", "scientific_name": "Ocimum basilicum var. minimum"}, response=True)
    answer = await call_service(
        "set_crop_names",
        {"crop": created["crop_id"], "scientific_name": "Ocimum minimum", "common_names_de": ["Buschbasilikum", "Griechischer Basilikum"]},
        response=True,
    )
    assert answer["former_scientific_names"] == ["Ocimum basilicum var. minimum"]
    found = await call_service("crop_details", {"crop": "Ocimum basilicum var. minimum"}, response=True)
    assert found["crop"]["id"] == created["crop_id"] and found["crop"]["scientific_name"] == "Ocimum minimum"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_names", {"crop": LETTUCE, "scientific_name": "Lactuca other"}, response=True)
    assert error.value.translation_key == "crop_names_registry_owned"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_crop_names", {"crop": created["crop_id"], "common_names_en": ["lettuce"]}, response=True)
    assert error.value.translation_key == "crop_exists"


async def test_crop_details_list_stage_values_and_checker_marks(hass: HomeAssistant, call_service: Call) -> None:
    before = await call_service("crop_details", {"crop": LETTUCE}, response=True)
    assert before["register_check"]["checked_at"] is None
    assert all(row["checker_marks"] == [] for row in before["source_values"])
    stages = {(r["quantity"], r["stage"]): r for r in before["stage_values"]}
    ec = stages[("ec", "seedling")]  # the seedling EC of the source is an addition to the source water: not built (basis rule)
    assert ec["origin"] == "crop_wide" and ec["note_key"]["key"] == "registry.stage_value_basis_mismatch"
    check = await call_service("check_registry", {}, response=True)
    assert check["checked_at"]
    after = await call_service("crop_details", {"crop": LETTUCE}, response=True)
    assert after["register_check"]["current"] is True
    assert any(row["checker_marks"] for row in after["source_values"])


async def test_a_current_name_wins_over_a_former_name(hass: HomeAssistant, call_service: Call) -> None:
    """The tomato's former name 'Lycopersicon esculentum' still finds it, but not before an own crop that has that name now."""
    found = await call_service("crop_details", {"crop": "Lycopersicon esculentum"}, response=True)
    assert found["crop"]["id"] == "crop:solanum_lycopersicum"
    created = await call_service("create_crop", {"name": "Old tomato", "scientific_name": "Lycopersicon esculentum"}, response=True)
    again = await call_service("crop_details", {"crop": "Lycopersicon esculentum"}, response=True)
    assert again["crop"]["id"] == created["crop_id"]
