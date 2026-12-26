"""Stage W3-A: the services of the isometric view (scene, sky, display options) and the missing data inputs (heights with
``clear``, the body of a container type).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The same behaviour runs on Windows through
the handler harness ``review/s2_backend/t_w3a.py``. States of ``sun.sun`` and of a weather entity are set by hand; no
network, no real site.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


async def _facility(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    await call_service("create_container_type", {"name": "Turm", "layout": "ring", "orientation_model": "radial", "levels": 4,
                                                 "slots_per_level": 2, "level_spacing": 0.25, "ring_radius": 0.12,
                                                 "body_shape": "cylinder", "body_diameter_m": 0.25, "body_height_m": 1.2})
    await call_service("create_spot", {"entry_id": entry_id, "name": "T1", "container_type": "Turm", "x": 1.0, "y": 1.0})
    await call_service("create_circuit", {"entry_id": entry_id, "name": "Kreis"})
    await call_service("create_light_zone", {"entry_id": entry_id, "name": "Zone"})
    await call_service("assign_spot", {"entry_id": entry_id, "spot": "T1", "circuit": "Kreis", "light_zone": "Zone"})
    await call_service("create_grow_light", {"entry_id": entry_id, "name": "Lampe", "entity_id": "light.lampe", "power_w": 40,
                                             "light_zone": "Zone"})


async def test_heights_can_be_cleared(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    await call_service("set_greenhouse_heights", {"entry_id": entry_id, "eave_height_m": 2.0, "ridge_height_m": 2.6})
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_greenhouse_heights", {"entry_id": entry_id, "ridge_height_m": 2.5, "clear": ["ridge_height_m"]})
    assert error.value.translation_key == "value_set_and_cleared"
    await call_service("set_greenhouse_heights", {"entry_id": entry_id, "clear": ["ridge_height_m"]})
    scene = await call_service("greenhouse_scene", {"entry_id": entry_id}, response=True)
    house = scene["value"]["greenhouse"]
    assert house["eave_height_m"] == 2.0 and house["ridge_height_m"] is None and house["roof"] is None
    assert {"item": "greenhouse", "id": house["id"], "field": "ridge_height_m", "reason": "not_set"} in scene["value"]["missing"]


async def test_container_body(greenhouse: MockConfigEntry, call_service: Call) -> None:
    created = await call_service("create_container_type", {"name": "Kiste", "layout": "single", "body_shape": "box"}, response=True)
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_container_body", {"container_type": "Kiste"})
    assert error.value.translation_key == "container_body_update_empty"
    with pytest.raises(ServiceValidationError) as error:
        await call_service("set_container_body", {"container_type": "Kiste", "body_width_m": 0.4, "clear": ["body_width_m"]})
    assert error.value.translation_key == "value_set_and_cleared"
    done = await call_service("set_container_body", {"container_type": "Kiste", "body_length_m": 0.6, "body_width_m": 0.4,
                                                     "body_height_m": 0.3}, response=True)
    assert done == {"container_type_id": created["container_type_id"], "body": {"body_shape": "box", "body_diameter_m": None,
                                                                                 "body_length_m": 0.6, "body_width_m": 0.4, "body_height_m": 0.3}}
    done = await call_service("set_container_body", {"container_type": "Kiste", "clear": ["body_height_m"]}, response=True)
    assert done["body"]["body_height_m"] is None
    inventory = await call_service("list_inventory", {"entry_id": greenhouse.entry_id}, response=True)
    assert next(r for r in inventory["container_types"] if r["name"] == "Kiste")["body"]["body_length_m"] == 0.6


async def test_scene(greenhouse: MockConfigEntry, call_service: Call) -> None:
    await _facility(greenhouse, call_service)
    await call_service("set_greenhouse_heights", {"entry_id": greenhouse.entry_id, "eave_height_m": 2.0, "ridge_height_m": 2.6})
    scene = await call_service("greenhouse_scene", {"entry_id": greenhouse.entry_id}, response=True)
    assert set(scene) - {"assumptions_keys", "causes_keys"} == {"status", "value", "assumptions", "causes", "options", "weather_entity_id"}  # the key forms of the core texts come beside (decision 28)
    value = scene["value"]
    assert value["greenhouse"]["compass_angle"] == 90.0 and value["greenhouse"]["north_heading"] == 270.0
    assert value["greenhouse"]["roof"]["shape"] == "gable"
    assert len(value["slots"]) == 8 and all(slot["state"] == "free" for slot in value["slots"])
    spot = value["spots"][0]
    assert spot["circuit_id"] == value["circuits"][0]["id"] and spot["light_zone_id"] == value["light_zones"][0]["id"]
    assert value["lights"][0]["spot_ids"] == [spot["id"]] and value["lights"][0]["covers"] == "spots"
    assert value["container_types"][0]["body"]["complete"] is True
    await call_service("create_crop", {"name": "Hoch", "scientific_name": "Planta alta", "growth_height_m": 0.6})
    await call_service("plant", {"entry_id": greenhouse.entry_id, "crop": "Hoch", "spot": "T1", "start_event": "transplanting",
                                 "start": "2020-01-01T08:00:00+00:00"})
    value = (await call_service("greenhouse_scene", {"entry_id": greenhouse.entry_id}, response=True))["value"]
    states = {(s["level"], s["index"]): s["state"] for s in value["slots"]}
    assert states[(0, 0)] == "planted" and states[(1, 0)] == "blocked" and states[(2, 0)] == "blocked" and states[(0, 1)] == "free"


async def test_sky_prefers_sun_entity_and_maps_the_weather(hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    sky = await call_service("sky_state", {"entry_id": entry_id}, response=True)
    assert sky["sun"]["source"] == "calculated" and sky["weather"]["reason"] == "not_assigned"
    assert sky["moon"]["status"] == "estimated" and sky["sun_path"]["status"] == "estimated"
    hass.states.async_set("sun.sun", "above_horizon", {"azimuth": 180.0, "elevation": 3.0})
    hass.states.async_set("weather.home", "snowy-rainy", {"cloud_coverage": 100, "wind_speed": 5, "wind_speed_unit": "m/s"})
    options = await call_service("scene_options", {"entry_id": entry_id, "weather_entity": "weather.home"}, response=True)
    assert options["options"]["weather"] == {"value": True, "origin": "default"} and options["changed"]
    sky = await call_service("sky_state", {"entry_id": entry_id}, response=True)
    assert sky["sun"]["source"] == "sun.sun" and sky["sun"]["elevation"] == 3.0
    assert sky["sky"] == {"phase": "golden_hour", "twilight": "day", "golden_hour": True, "blue_hour": False}
    assert sky["weather"]["category"] == "snow" and sky["weather"]["cloud_coverage"] == 100.0
    sky = await call_service("sky_state", {"entry_id": entry_id, "at": "2026-06-21T12:00:00+00:00"}, response=True)
    assert sky["sun"]["source"] == "calculated" and sky["weather"]["reason"] == "only_current"


async def test_scene_options(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    read = await call_service("scene_options", {"entry_id": entry_id}, response=True)
    assert read["changed"] is False and read["weather_entity_id"] is None
    assert all(v["origin"] == "default" for v in read["options"].values()) and read["options"]["weather"]["value"] is False
    out = await call_service("scene_options", {"entry_id": entry_id, "moon": False, "compass": False}, response=True)
    assert out["options"]["moon"] == {"value": False, "origin": "user"} and out["options"]["compass"]["value"] is False
    out = await call_service("scene_options", {"entry_id": entry_id, "clear": ["moon"]}, response=True)
    assert out["options"]["moon"] == {"value": True, "origin": "default"} and out["options"]["compass"]["value"] is False
    with pytest.raises(ServiceValidationError) as error:
        await call_service("scene_options", {"entry_id": entry_id, "sun": True, "clear": ["sun"]})
    assert error.value.translation_key == "value_set_and_cleared"
    # stage W3-D2: the projection is a choice; perspective is the default (owner decision)
    assert read["options"]["projection"] == {"value": "perspective", "origin": "default"}
    out = await call_service("scene_options", {"entry_id": entry_id, "projection": "isometric"}, response=True)
    assert out["options"]["projection"] == {"value": "isometric", "origin": "user"}
    out = await call_service("scene_options", {"entry_id": entry_id, "clear": ["projection"]}, response=True)
    assert out["options"]["projection"] == {"value": "perspective", "origin": "default"}
