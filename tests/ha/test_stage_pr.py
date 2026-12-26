"""Stage PR (planning remainders) in the Home Assistant layer: demand purpose, own crop attributes and propagation phase,
season mode creation and setpoints, planting windows with the climate check, reminder escalation and ``update_reminder``.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Open-Meteo is answered by ``aioclient_mock``
(no network); nothing is switched (mock services for ``light``/``switch`` must stay uncalled).
"""

import math
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]


def _watch_switching(hass: HomeAssistant) -> list[Any]:
    calls: list[Any] = []
    for domain, name in (("light", "turn_on"), ("light", "turn_off"), ("switch", "turn_on"), ("switch", "turn_off")):
        calls += async_mock_service(hass, domain, name)
    return calls


async def _crop_row(call_service: Call, name: str) -> dict[str, Any]:
    library = await call_service("list_library", {}, response=True)
    return next(c for g in library["groups"] for c in g["crops"] if c["name"] == name)


async def _make_crop(call_service: Call, name: str = "Chili", sci: str = "Capsicum annuum") -> str:
    return (await call_service("create_crop", {"name": name, "scientific_name": sci}, response=True))["crop_id"]


# -- 1. demand purpose ------------------------------------------------------------------------------------------------------


async def test_a_demand_for_preserving_is_a_separate_demand_beside_fresh_use(call_service: Call) -> None:
    await _make_crop(call_service, "Bench basil", "Ocimum basilicum")
    fresh = await call_service("set_demand", {"crop": "Bench basil", "amount_per_person_per_week": 1.0, "unit": "kg"}, response=True)
    kept = await call_service(
        "set_demand", {"crop": "Bench basil", "amount_per_person_per_week": 2.0, "unit": "kg", "purpose": "preserving"}, response=True
    )
    assert kept["demand_id"] != fresh["demand_id"] and kept["replaced"] is False
    again = await call_service(
        "set_demand", {"crop": "Bench basil", "amount_per_person_per_week": 3.0, "unit": "kg", "purpose": "preserving"}, response=True
    )
    assert again["demand_id"] == kept["demand_id"] and again["replaced"] is True  # same purpose: corrected, not added
    with pytest.raises(ServiceValidationError):
        await call_service("set_demand", {"crop": "Bench basil", "amount_per_person_per_week": 1.0, "unit": "kg", "purpose": "nope"})
    sharing = await call_service(
        "set_demand", {"crop": "Bench basil", "amount_per_person_per_week": 1.0, "unit": "kg", "purpose": "sharing"}, response=True
    )
    assert sharing["demand_id"] not in (fresh["demand_id"], kept["demand_id"])


# -- 6. own crop attributes -------------------------------------------------------------------------------------------------


async def test_own_crop_attributes_carry_the_provenance_user_and_can_be_cleared(call_service: Call) -> None:
    await _make_crop(call_service)
    out = await call_service(
        "set_crop_attributes",
        {"crop": "Chili", "category": "spice", "harvest_mode": "continuous", "light_class": "high", "name_de": "Chili", "name_en": "Chilli"},
        response=True,
    )
    assert out["set"] == ["category", "harvest_mode", "light_class", "name_de", "name_en"]
    row = await _crop_row(call_service, "Chili")
    assert (row["category"], row["harvest_mode"], row["light_class"], row["user_name_de"], row["user_name_en"]) == (
        "spice", "continuous", "high", "Chili", "Chilli")
    assert set(row["provenance"].values()) == {"user"} and set(row["provenance"]) == {
        "category", "harvest_mode", "light_class", "name_de", "name_en"}
    await call_service("set_crop_attributes", {"crop": "Chili", "clear": ["light_class", "name_en"]})
    row = await _crop_row(call_service, "Chili")
    assert row["light_class"] is None and row["user_name_en"] == "" and "light_class" not in row["provenance"]
    assert row["category"] == "spice"  # untouched


async def test_crop_attributes_refuse_nothing_to_do_bad_values_and_set_and_clear(call_service: Call) -> None:
    await _make_crop(call_service)
    with pytest.raises(ServiceValidationError):
        await call_service("set_crop_attributes", {"crop": "Chili"})
    with pytest.raises(ServiceValidationError):
        await call_service("set_crop_attributes", {"crop": "Chili", "light_class": "extreme"})
    with pytest.raises(ServiceValidationError):
        await call_service("set_crop_attributes", {"crop": "Chili", "category": "spice", "clear": ["category"]})


async def test_the_registry_names_are_never_overwritten_by_own_display_names(call_service: Call) -> None:
    library = await call_service("list_library", {}, response=True)
    shipped = next(c for g in library["groups"] for c in g["crops"] if c["from_registry"])
    await call_service("set_crop_attributes", {"crop": shipped["id"], "name_de": "Mein Name", "category": "own"})
    row = await _crop_row(call_service, shipped["name"])
    assert row["common_names_de"] == shipped["common_names_de"] and row["scientific_name"] == shipped["scientific_name"]
    assert row["user_name_de"] == "Mein Name"


async def test_set_crop_phases_keeps_the_time_reference_of_a_stored_phase(call_service: Call) -> None:
    await _make_crop(call_service)
    await call_service(
        "set_crop_phases",
        {"crop": "Chili", "phases": [{"name": "Seedling", "duration_days": 20, "time_reference": "germination"},
                                     {"name": "Growing", "duration_days": 90, "time_reference": "transplanting"}]},
    )
    await call_service("set_crop_phases", {"crop": "Chili", "phases": [{"name": "Seedling", "duration_days": 25}, {"name": "Growing"}]})
    details = await call_service("crop_details", {"crop": "Chili"}, response=True)
    assert [(p["name"], p["time_reference"]) for p in details["phases"]] == [("Seedling", "germination"), ("Growing", "transplanting")]


# -- 2. propagation phase and backward planning -----------------------------------------------------------------------------


async def test_an_own_propagation_phase_gives_the_backward_planning_a_transplant_date(
    greenhouse: MockConfigEntry, call_service: Call
) -> None:
    await _make_crop(call_service)
    await call_service("set_crop_values", {"crop": "Chili", "harvest_begin_day": 120})
    args = {"entry_id": greenhouse.entry_id, "crop": "Chili", "harvest_week_start": "2026-08-03"}
    before = await call_service("plan_backwards", args, response=True)
    assert before["value"]["sow_date"] == "2026-04-05" and before["value"]["transplant_date"] is None
    out = await call_service("set_crop_propagation", {"crop": "Chili", "duration_days": 42}, response=True)
    assert out["duration_days"] == 42 and out["time_reference"] == "sowing"
    after = await call_service("plan_backwards", args, response=True)
    assert after["value"]["transplant_date"] == "2026-05-17"
    assert (await _crop_row(call_service, "Chili"))["provenance"]["propagation"] == "user"
    await call_service("set_crop_propagation", {"crop": "Chili", "time_reference": "germination"})
    assert (await call_service("plan_backwards", args, response=True))["value"]["transplant_date"] is None  # unknown, not guessed
    await call_service("set_crop_propagation", {"crop": "Chili", "clear": True})
    assert (await call_service("plan_backwards", args, response=True))["value"]["transplant_date"] is None
    with pytest.raises(ServiceValidationError):
        await call_service("set_crop_propagation", {"crop": "Chili"})  # nothing stored and nothing given


# -- 3. season mode setpoints -----------------------------------------------------------------------------------------------


async def test_a_season_mode_is_created_from_a_preset_with_setpoints_and_changed_later(call_service: Call) -> None:
    out = await call_service(
        "create_season_mode",
        {"name": "Cold frame", "from_preset": "preset:season_main", "air_temperature_min": 5, "air_temperature_max": 25,
         "light_hours_target": 12, "ventilation_note": "open the vents above 22"},
        response=True,
    )
    assert out["from_preset"] == "preset:season_main"
    rules = await call_service("list_season_rules", {}, response=True)
    rows = {m["name"]: m for m in rules["modes"]}
    assert rows["Cold frame"]["air_temperature_min"] == 5 and rows["Cold frame"]["custom"] is True
    assert rows["Main season"]["air_temperature_min"] is None and rows["Main season"]["light_hours_target"] is None  # nothing shipped
    await call_service("set_season_mode_setpoints", {"season_mode": "Cold frame", "air_temperature_max": 28, "clear": ["ventilation_note"]})
    await call_service("set_season_mode_setpoints", {"season_mode": "preset:season_pause", "air_temperature_min": 3, "setpoint_source": "own"})
    rows = {m["name"]: m for m in (await call_service("list_season_rules", {}, response=True))["modes"]}
    assert rows["Cold frame"]["air_temperature_max"] == 28 and rows["Cold frame"]["ventilation_note"] == ""
    assert rows["Pause"]["air_temperature_min"] == 3 and rows["Pause"]["setpoint_source"] == "own"
    with pytest.raises(ServiceValidationError):
        await call_service("create_season_mode", {"name": "cold frame"})  # name taken
    with pytest.raises(ServiceValidationError):
        await call_service("set_season_mode_setpoints", {"season_mode": "Cold frame"})
    with pytest.raises(ServiceValidationError):
        await call_service("set_season_mode_setpoints", {"season_mode": "Cold frame", "air_temperature_min": 30, "air_temperature_max": 10})


async def test_the_measured_air_temperature_is_compared_with_the_active_mode_and_nothing_is_switched(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    switched = _watch_switching(hass)
    entry_id = greenhouse.entry_id
    unknown = await call_service("season_setpoints_status", {"entry_id": entry_id}, response=True)
    assert unknown["comparison"]["status"] == "unknown" and unknown["season_mode_id"] is None  # no active mode
    await call_service("create_season_mode", {"name": "Cold frame", "air_temperature_min": 5, "air_temperature_max": 25})
    await call_service("set_season_mode", {"entry_id": entry_id, "season_mode": "Cold frame"})
    no_sensor = await call_service("season_setpoints_status", {"entry_id": entry_id}, response=True)
    assert no_sensor["comparison"]["status"] == "unknown" and no_sensor["comparison"]["causes"]
    hass.states.async_set("sensor.air", "20", {"unit_of_measurement": "°C"})
    await call_service("assign_sensor", {"entry_id": entry_id, "quantity": "air_temperature", "entity_id": "sensor.air"})
    for value, status in (("20", "ok"), ("3", "below"), ("30", "above"), ("unavailable", "unknown")):
        hass.states.async_set("sensor.air", value, {"unit_of_measurement": "°C"})
        out = await call_service("season_setpoints_status", {"entry_id": entry_id}, response=True)
        assert out["comparison"]["status"] == status, value
    assert out["setpoints"]["air_temperature_min"] == 5 and out["note"]
    assert switched == []


# -- 4. planting windows from the climate check -----------------------------------------------------------------------------


def _hourly(first: date, days: int) -> dict[str, list[Any]]:
    times, temps = [], []
    for i in range(days * 24):
        moment = datetime(first.year, first.month, first.day) + timedelta(hours=i)
        mean = 9.0 - 10.0 * math.cos(2 * math.pi * (moment.timetuple().tm_yday - 15) / 365)
        times.append(moment.strftime("%Y-%m-%dT%H:%M"))
        temps.append(round(mean - 4.0 * math.cos(2 * math.pi * (moment.hour - 4) / 24), 2))
    zero = [0.0] * len(times)
    return {"time": times, "temperature_2m": temps, "direct_normal_irradiance": zero, "diffuse_radiation": zero, "shortwave_radiation": zero}


def _mock_climate(aioclient_mock: AiohttpClientMocker) -> None:
    today = datetime.now(UTC).date()
    start = date(today.year - 10, 1, 1)
    aioclient_mock.get(
        "https://archive-api.open-meteo.com/v1/archive", params=None,
        json={"latitude": 1.0, "longitude": 2.0, "elevation": 3.0, "hourly": _hourly(start, (date(today.year, 1, 1) - start).days)},
    )  # fmt: skip
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", params=None, json={"hourly": _hourly(today, 16)})


async def test_entered_months_stay_the_window_and_the_climate_check_sits_beside_them(
    greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get("https://archive-api.open-meteo.com/v1/archive", params=None, status=500)
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", params=None, status=500)
    await _make_crop(call_service)
    await call_service("set_crop_values", {"crop": "Chili", "suitable_months": [5, 6]})
    out = await call_service("planting_windows", {"entry_id": greenhouse.entry_id, "crop": "Chili"}, response=True)
    assert out["status"] == "estimated" and [w["month"] for w in out["value"] if w["suitable"]] == [5, 6]
    assert {w["basis"] for w in out["value"]} == {"planting_months"}
    assert out["climate"]["status"] == "unknown" and len(out["climate"]["months"]) == 12  # no data: unknown, not "suitable"


async def test_a_crop_without_months_and_without_climate_data_stays_unknown(
    greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get("https://archive-api.open-meteo.com/v1/archive", params=None, status=500)
    aioclient_mock.get("https://api.open-meteo.com/v1/forecast", params=None, status=500)
    await _make_crop(call_service)
    out = await call_service("planting_windows", {"entry_id": greenhouse.entry_id, "crop": "Chili"}, response=True)
    assert out["status"] == "unknown" and out["value"] is None and out["causes"]


async def test_a_derived_window_is_labelled_and_refers_to_the_climate_result(
    greenhouse: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    _mock_climate(aioclient_mock)
    out = await call_service("planting_windows", {"entry_id": greenhouse.entry_id, "crop": "crop:fragaria_ananassa"}, response=True)
    assert out["status"] in ("estimated", "unknown")
    if out["status"] == "estimated":  # the shipped strawberry has no planting months: every month comes from the climate check
        assert {w["basis"] for w in out["value"]} == {"climate"}
        assert {w["reference"] for w in out["value"]} == {"climate_check:crop:fragaria_ananassa"}
        assert out["climate"]["reference"] == "climate_check:crop:fragaria_ananassa"


# -- 5. reminders ---------------------------------------------------------------------------------------------------------


async def test_a_reminder_is_created_with_escalation_steps_and_edited_afterwards(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    created = await call_service(
        "create_reminder",
        {"entry_id": entry_id, "name": "Clean filter", "interval_days": 14, "first_due": "2026-06-01T08:00:00+00:00",
         "notify_target": "notify.me",
         "escalation": [{"after_days": 1, "notify_target": "notify.partner"}, {"after_days": 3, "notify_target": "notify.neighbour"}]},
        response=True,
    )
    reminder_id = created["reminder_id"]
    out = await call_service(
        "update_reminder", {"entry_id": entry_id, "reminder": reminder_id, "name": "Filter", "interval_days": 7}, response=True
    )
    assert out["name"] == "Filter" and out["interval_days"] == 7
    assert [(s["after_days"], s["notify_target"]) for s in out["escalation"]] == [(1.0, "notify.partner"), (3.0, "notify.neighbour")]
    out = await call_service(
        "update_reminder", {"entry_id": entry_id, "reminder": reminder_id, "escalation": [{"after_days": 2, "notify_target": "notify.partner"}]},
        response=True,
    )
    assert [s["after_days"] for s in out["escalation"]] == [2.0]
    out = await call_service("update_reminder", {"entry_id": entry_id, "reminder": reminder_id, "clear": ["escalation", "notify_target"]}, response=True)
    assert out["escalation"] == []


async def test_update_reminder_refuses_empty_calls_wrong_kinds_and_bad_steps(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    reminder_id = (
        await call_service("create_reminder", {"entry_id": entry_id, "name": "Tank", "interval_days": 14}, response=True)
    )["reminder_id"]
    with pytest.raises(ServiceValidationError):
        await call_service("update_reminder", {"entry_id": entry_id, "reminder": reminder_id})
    with pytest.raises(ServiceValidationError):
        await call_service("update_reminder", {"entry_id": entry_id, "reminder": reminder_id, "hours_threshold": 100})  # wrong kind
    with pytest.raises(ServiceValidationError):  # not ascending
        await call_service("update_reminder", {"entry_id": entry_id, "reminder": reminder_id, "escalation": [
            {"after_days": 3, "notify_target": "a"}, {"after_days": 1, "notify_target": "b"}]})
    with pytest.raises(ServiceValidationError):
        await call_service("update_reminder", {"entry_id": entry_id, "reminder": reminder_id, "escalation": [{"after_days": 1, "notify_target": "a"}],
                                               "clear": ["escalation"]})


async def test_the_reference_of_an_own_phase_can_be_changed_and_a_registry_phase_cannot(call_service: Call) -> None:
    await _make_crop(call_service)
    with pytest.raises(ServiceValidationError):  # no own phases yet
        await call_service("set_crop_phase_reference", {"crop": "Chili", "phase": "seedling", "time_reference": "germination"})
    await call_service("set_crop_phases", {"crop": "Chili", "phases": [{"name": "Seedling", "duration_days": 20}, {"name": "Growing"}]})
    out = await call_service(
        "set_crop_phase_reference", {"crop": "Chili", "phase": "Seedling", "time_reference": "germination"}, response=True
    )
    assert out["phase"] == "seedling" and out["time_reference"] == "germination"
    details = await call_service("crop_details", {"crop": "Chili"}, response=True)
    assert [(p["key"], p["time_reference"], p["duration_days"]) for p in details["phases"]] == [
        ("seedling", "germination", 20), ("growing", "sowing", None)]  # nothing else of the phases changed
    with pytest.raises(ServiceValidationError):
        await call_service("set_crop_phase_reference", {"crop": "Chili", "phase": "nope", "time_reference": "sowing"})
