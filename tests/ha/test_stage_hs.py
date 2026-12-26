"""Stage HS (heat system V1 capture) in the Home Assistant layer: edit services of the collector types, arrays, storages and
consumers, the horizon profile, the electric auxiliary heaters (capture only), the new measured quantities, the collector yield
with Open-Meteo, and the energy and cost of the heaters.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. Open-Meteo is answered by ``aioclient_mock``
(no network); the history is answered by a patched ``HistorySource.read``. Nothing is ever switched: mock services of the
``light``, ``switch``, ``climate`` and ``water_heater`` domains (and the generic ones) must stay uncalled after every call.
"""

from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.hydroponics_manager.core.interfaces import SeriesPoint
from custom_components.hydroponics_manager.core.status import Result
from custom_components.hydroponics_manager.core.units import convert
from custom_components.hydroponics_manager.ha import timeseries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

type Call = Callable[..., Awaitable[Any]]

#: Every way a heater (or a light) could be switched or set; the list collects the calls and must stay empty.
_SWITCHING = (
    ("light", "turn_on"), ("light", "turn_off"), ("switch", "turn_on"), ("switch", "turn_off"),
    ("climate", "set_temperature"), ("climate", "set_hvac_mode"), ("climate", "turn_on"), ("climate", "turn_off"),
    ("water_heater", "set_temperature"), ("water_heater", "turn_on"), ("water_heater", "turn_off"),
    ("homeassistant", "turn_on"), ("homeassistant", "turn_off"), ("input_boolean", "turn_on"), ("input_boolean", "turn_off"),
)


def _watch_switching(hass: HomeAssistant) -> list[Any]:
    calls: list[Any] = []
    for domain, name in _SWITCHING:
        calls += async_mock_service(hass, domain, name)
    return calls


async def _listed(call_service: Call, entry: MockConfigEntry) -> dict[str, Any]:
    return await call_service("list_heat_system", {"entry_id": entry.entry_id}, response=True)


# -- collector types: the incidence angle modifier ----------------------------------------------------------------------------


async def test_update_collector_type_sets_the_modifiers_and_nothing_else(heat_system: MockConfigEntry, call_service: Call) -> None:
    created = await call_service("create_collector_type", {"name": "Test flat", "design": "flat_plate", "eta0": 0.7}, response=True)
    type_id = created["collector_type_id"]
    await call_service(
        "update_collector_type",
        {
            "collector_type": "Test flat", "a1": 3.5, "iam_longitudinal": 0.95, "iam_transversal": 0.9, "iam_diffuse": 0.85,
            "iam_biaxial": [
                {"longitudinal_deg": 0, "transversal_deg": 0, "factor": 1.0},
                {"longitudinal_deg": 60, "transversal_deg": 0, "factor": 0.8},
            ],
            "source": "Synthetic test certificate",
        },
    )
    row = next(t for t in (await _listed(call_service, heat_system))["collector_types"] if t["id"] == type_id)
    assert row["eta0"] == 0.7 and row["a1"] == 3.5 and row["a2"] is None  # a field left out stays; a2 was never set
    assert (row["iam_longitudinal"], row["iam_transversal"], row["iam_diffuse"]) == (0.95, 0.9, 0.85)
    assert len(row["iam_biaxial"]) == 2 and row["source"] == "Synthetic test certificate"
    await call_service("update_collector_type", {"collector_type": type_id, "clear": ["iam_biaxial", "iam_diffuse"]})
    row = next(t for t in (await _listed(call_service, heat_system))["collector_types"] if t["id"] == type_id)
    assert row["iam_biaxial"] == [] and row["iam_diffuse"] is None and row["iam_longitudinal"] == 0.95


async def test_update_collector_type_refuses_nothing_to_change_a_conflict_and_a_repeated_angle_pair(
    heat_system: MockConfigEntry, call_service: Call
) -> None:
    await call_service("create_collector_type", {"name": "Test flat", "design": "flat_plate"})
    with pytest.raises(ServiceValidationError) as empty:
        await call_service("update_collector_type", {"collector_type": "Test flat"})
    assert empty.value.translation_key == "heat_update_empty"
    with pytest.raises(ServiceValidationError) as both:
        await call_service("update_collector_type", {"collector_type": "Test flat", "eta0": 0.7, "clear": ["eta0"]})
    assert both.value.translation_key == "value_set_and_cleared"
    point = {"longitudinal_deg": 10, "transversal_deg": 10, "factor": 0.9}
    with pytest.raises(ServiceValidationError) as twice:
        await call_service("update_collector_type", {"collector_type": "Test flat", "iam_biaxial": [point, point]})
    assert twice.value.translation_key == "heat_iam_duplicate_angles"


async def test_a_shipped_collector_type_can_be_edited_and_values_stay_unset_until_entered(heat_system: MockConfigEntry, call_service: Call) -> None:
    before = next(t for t in (await _listed(call_service, heat_system))["collector_types"] if t["id"] == "preset:collector_generic")
    assert before["eta0"] is None and before["iam_longitudinal"] is None and before["iam_diffuse"] is None
    await call_service("update_collector_type", {"collector_type": "preset:collector_generic", "iam_diffuse": 0.9})
    after = next(t for t in (await _listed(call_service, heat_system))["collector_types"] if t["id"] == "preset:collector_generic")
    assert after["iam_diffuse"] == 0.9 and after["eta0"] is None and after["a1"] is None


# -- collector arrays and the horizon profile ---------------------------------------------------------------------------------


async def test_update_collector_array_and_horizon_profile(heat_system: MockConfigEntry, call_service: Call) -> None:
    entry_id = heat_system.entry_id
    await call_service("create_collector_type", {"name": "Test flat", "design": "flat_plate"})
    await call_service("create_collector_array", {"entry_id": entry_id, "name": "Roof"})
    profile = await call_service(
        "set_horizon_profile",
        {"entry_id": entry_id, "name": "Hedge", "array": "Roof", "points": [
            {"azimuth_deg": 180, "elevation_deg": 12}, {"azimuth_deg": 90, "elevation_deg": 5},
        ]},
        response=True,
    )
    assert profile["created"] is True and profile["points"] == 2
    listed = await _listed(call_service, heat_system)
    assert [p["points"] for p in listed["horizon_profiles"]] == [[[90.0, 5.0], [180.0, 12.0]]]  # sorted by azimuth
    assert listed["collector_arrays"][0]["horizon_profile_id"] == profile["horizon_profile_id"]
    # the same name replaces the points
    again = await call_service(
        "set_horizon_profile", {"entry_id": entry_id, "name": "hedge", "points": [{"azimuth_deg": 270, "elevation_deg": 8}]}, response=True
    )
    assert again["created"] is False and again["horizon_profile_id"] == profile["horizon_profile_id"]
    await call_service(
        "update_collector_array",
        {"entry_id": entry_id, "array": "Roof", "name": "South roof", "collector_type": "Test flat", "area_m2": 4.5, "azimuth_deg": 190, "tilt_deg": 35},
    )
    row = (await _listed(call_service, heat_system))["collector_arrays"][0]
    assert (row["name"], row["area_m2"], row["azimuth_deg"], row["tilt_deg"]) == ("South roof", 4.5, 190.0, 35.0)
    assert row["collector_type_id"] is not None
    # a profile that an array uses cannot be archived; once the array lets go it can
    with pytest.raises(ServiceValidationError):
        await call_service("archive_record", {"entry_id": entry_id, "kind": "horizon_profile", "record": "Hedge"})
    await call_service("update_collector_array", {"entry_id": entry_id, "array": "South roof", "clear": ["horizon_profile", "azimuth_deg"]})
    row = (await _listed(call_service, heat_system))["collector_arrays"][0]
    assert row["horizon_profile_id"] is None and row["azimuth_deg"] is None
    await call_service("archive_record", {"entry_id": entry_id, "kind": "horizon_profile", "record": "Hedge"})
    assert (await _listed(call_service, heat_system))["horizon_profiles"] == []


async def test_a_horizon_profile_refuses_two_points_with_one_azimuth_and_an_empty_update(heat_system: MockConfigEntry, call_service: Call) -> None:
    entry_id = heat_system.entry_id
    with pytest.raises(ServiceValidationError) as twice:
        await call_service(
            "set_horizon_profile",
            {"entry_id": entry_id, "name": "Bad", "points": [{"azimuth_deg": 90, "elevation_deg": 5}, {"azimuth_deg": 90, "elevation_deg": 7}]},
        )
    assert twice.value.translation_key == "heat_horizon_duplicate_azimuth"
    await call_service("create_collector_array", {"entry_id": entry_id, "name": "Roof"})
    with pytest.raises(ServiceValidationError) as empty:
        await call_service("update_collector_array", {"entry_id": entry_id, "array": "Roof"})
    assert empty.value.translation_key == "heat_update_empty"


# -- sensors: the new quantities, storage and array links -----------------------------------------------------------------------


async def test_the_heat_quantities_can_be_assigned_and_a_storage_takes_several_temperature_sensors(
    heat_system: MockConfigEntry, call_service: Call
) -> None:
    entry_id = heat_system.entry_id
    for quantity, entity, unit in (
        ("supply_temperature", "sensor.supply", "°C"), ("return_temperature", "sensor.return", "°C"),
        ("heat_quantity", "sensor.heat_meter", "kWh"), ("energy", "sensor.power_meter", "kWh"), ("flow", "sensor.loop_flow", "l/min"),
    ):
        out = await call_service("assign_sensor", {"entry_id": entry_id, "quantity": quantity, "entity_id": entity, "input_unit": unit}, response=True)
        assert out["entry_id"] == entry_id
    top = await call_service("assign_sensor", {"entry_id": entry_id, "quantity": "storage_temperature", "entity_id": "sensor.top", "input_unit": "°C"}, response=True)
    bottom = await call_service("assign_sensor", {"entry_id": entry_id, "quantity": "storage_temperature", "entity_id": "sensor.bottom", "input_unit": "°C"}, response=True)
    sensors = (await call_service("list_sensors", {"entry_id": entry_id}, response=True))["sensors"]
    stored = sorted(s["entity_id"] for s in sensors if s["quantity"] == "storage_temperature")
    assert stored == ["sensor.bottom", "sensor.top"]  # a second storage sensor does not replace the first
    await call_service("create_heat_storage", {"entry_id": entry_id, "name": "Tank"})
    await call_service(
        "update_heat_storage",
        {"entry_id": entry_id, "storage": "Tank", "volume_l": 300, "loss_coefficient": 2.5,
         "temperature_sensors": [top["assignment_id"], "sensor.bottom"]},
    )
    row = (await _listed(call_service, heat_system))["heat_storages"][0]
    assert row["volume_l"] == 300 and row["loss_coefficient"] == 2.5
    assert row["loss_coefficient_state"]["origin"] == "user"  # entered by the user, not learned
    assert set(row["temperature_sensor_ids"]) == {top["assignment_id"], bottom["assignment_id"]}
    # a sensor of another quantity is refused; clearing sets the values back
    other = await call_service("assign_sensor", {"entry_id": entry_id, "quantity": "outdoor_temperature", "entity_id": "sensor.out", "input_unit": "°C"}, response=True)
    with pytest.raises(ServiceValidationError) as wrong:
        await call_service("update_heat_storage", {"entry_id": entry_id, "storage": "Tank", "temperature_sensors": [other["assignment_id"]]})
    assert wrong.value.translation_key == "heat_sensor_wrong_quantity"
    with pytest.raises(ServiceValidationError) as unknown:
        await call_service("update_heat_storage", {"entry_id": entry_id, "storage": "Tank", "temperature_sensors": ["sensor.nowhere"]})
    assert unknown.value.translation_key == "heat_sensor_unknown"
    await call_service("update_heat_storage", {"entry_id": entry_id, "storage": "Tank", "clear": ["temperature_sensors", "loss_coefficient"]})
    row = (await _listed(call_service, heat_system))["heat_storages"][0]
    assert row["temperature_sensor_ids"] == [] and row["loss_coefficient"] is None and row["loss_coefficient_state"] is None


async def test_an_array_takes_sensor_assignments(heat_system: MockConfigEntry, call_service: Call) -> None:
    entry_id = heat_system.entry_id
    sensor = await call_service("assign_sensor", {"entry_id": entry_id, "quantity": "collector_temperature", "entity_id": "sensor.col", "input_unit": "°C"}, response=True)
    await call_service("create_collector_array", {"entry_id": entry_id, "name": "Roof"})
    await call_service("update_collector_array", {"entry_id": entry_id, "array": "Roof", "sensor_assignment_ids": [sensor["assignment_id"]]})
    assert (await _listed(call_service, heat_system))["collector_arrays"][0]["sensor_assignment_ids"] == [sensor["assignment_id"]]


# -- consumers ------------------------------------------------------------------------------------------------------------------


async def test_update_heat_consumer_changes_priority_source_and_kind(
    heat_system: MockConfigEntry, greenhouse: MockConfigEntry, call_service: Call
) -> None:
    entry_id = heat_system.entry_id
    await call_service("create_heat_consumer", {"entry_id": entry_id, "name": "House", "kind": "third_party", "priority": 1})
    await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "priority": 3, "demand_source": "estimate", "target_temperature_c": 21})
    row = (await _listed(call_service, heat_system))["heat_consumers"][0]
    assert (row["priority"], row["demand_source"], row["target_temperature_c"], row["kind"]) == (3, "estimate", 21.0, "third_party")
    with pytest.raises(ServiceValidationError) as zone:  # a heating zone needs its greenhouse
        await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "kind": "heating_zone"})
    assert zone.value.translation_key == "heat_target_required"
    await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "kind": "heating_zone", "target_id": greenhouse.entry_id})
    row = (await _listed(call_service, heat_system))["heat_consumers"][0]
    assert row["kind"] == "heating_zone" and row["target_id"] == greenhouse.entry_id and row["target_name"] == "Test greenhouse"
    # the same zone again is not "taken" by the consumer itself
    await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "target_id": "Test greenhouse", "priority": 2})
    with pytest.raises(ServiceValidationError) as third:  # a third party has no target
        await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "kind": "third_party", "target_id": greenhouse.entry_id})
    assert third.value.translation_key == "heat_target_third_party"
    await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "kind": "third_party"})  # the target is dropped
    row = (await _listed(call_service, heat_system))["heat_consumers"][0]
    assert row["kind"] == "third_party" and row["target_id"] is None
    with pytest.raises(ServiceValidationError):  # a minimum above the target
        await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "min_temperature_c": 30})


# -- auxiliary heaters: capture only --------------------------------------------------------------------------------------------


async def test_auxiliary_heaters_are_captured_listed_updated_archived_and_never_switched(
    hass: HomeAssistant, heat_system: MockConfigEntry, call_service: Call
) -> None:
    switching = _watch_switching(hass)
    entry_id = heat_system.entry_id
    await call_service("create_heat_consumer", {"entry_id": entry_id, "name": "House", "kind": "third_party"})
    created = await call_service(
        "create_auxiliary_heater",
        {"entry_id": entry_id, "name": "Floor mat", "kind": "heat_mat", "entity_id": "switch.floor_mat", "power_w": 1500,
         "consumers": ["House"], "energy_meter_entity": "sensor.floor_mat_energy"},
        response=True,
    )
    heater_id = created["auxiliary_heater_id"]
    listed = (await _listed(call_service, heat_system))["auxiliary_heaters"]
    assert len(listed) == 1 and listed[0]["id"] == heater_id
    assert (listed[0]["entity_id"], listed[0]["power_w"], listed[0]["energy_meter_entity"]) == ("switch.floor_mat", 1500.0, "sensor.floor_mat_energy")
    assert listed[0]["kind"] == "heat_mat" and len(listed[0]["consumer_ids"]) == 1
    await call_service("update_auxiliary_heater", {"entry_id": entry_id, "heater": "Floor mat", "power_w": 1200, "kind": "other", "clear": ["consumers"]})
    row = (await _listed(call_service, heat_system))["auxiliary_heaters"][0]
    assert row["power_w"] == 1200.0 and row["kind"] == "other" and row["consumer_ids"] == []
    with pytest.raises(ServiceValidationError):
        await call_service("update_auxiliary_heater", {"entry_id": entry_id, "heater": "Floor mat"})
    with pytest.raises(vol.Invalid):  # the kind is required (no silent default)
        await call_service("create_auxiliary_heater", {"entry_id": entry_id, "name": "No kind"})
    await call_service("rename_record", {"entry_id": entry_id, "kind": "auxiliary_heater", "record": "Floor mat", "name": "Mat"})
    await call_service("archive_record", {"entry_id": entry_id, "kind": "auxiliary_heater", "record": "Mat"})
    assert (await _listed(call_service, heat_system))["auxiliary_heaters"] == []
    assert switching == []  # capture only: no light, switch, climate or water heater was touched


async def test_archiving_a_consumer_takes_it_out_of_the_heater(heat_system: MockConfigEntry, call_service: Call) -> None:
    entry_id = heat_system.entry_id
    await call_service("create_heat_consumer", {"entry_id": entry_id, "name": "House", "kind": "third_party"})
    await call_service("create_auxiliary_heater", {"entry_id": entry_id, "name": "Mat", "kind": "heat_mat", "consumers": ["House"]})
    await call_service("archive_record", {"entry_id": entry_id, "kind": "heat_consumer", "record": "House"})
    assert (await _listed(call_service, heat_system))["auxiliary_heaters"][0]["consumer_ids"] == []


# -- collector yield -------------------------------------------------------------------------------------------------------------


def _open_meteo(aioclient_mock: AiohttpClientMocker, day: date) -> None:
    """One document for the tilted irradiance and the hourly weather: sun from 17:00 to 21:00 UTC (local noon in the test zone)."""
    times, gti, dni, dhi, ghi, temp = [], [], [], [], [], []
    for offset in range(48):
        stamp = datetime(day.year, day.month, day.day, tzinfo=UTC) + timedelta(hours=offset)
        sunny = 17 <= stamp.hour <= 21 and offset < 24
        times.append(stamp.strftime("%Y-%m-%dT%H:%M"))
        gti.append(700.0 if sunny else 0.0)
        dni.append(800.0 if sunny else 0.0)
        dhi.append(100.0 if sunny else 0.0)
        ghi.append(600.0 if sunny else 0.0)
        temp.append(22.0)
    aioclient_mock.get(
        "https://api.open-meteo.com/v1/forecast",
        json={"hourly": {"time": times, "global_tilted_irradiance": gti, "direct_normal_irradiance": dni, "diffuse_radiation": dhi,
                         "shortwave_radiation": ghi, "temperature_2m": temp}},
    )


async def _yield_setup(call_service: Call, entry_id: str, **type_values: Any) -> None:
    await call_service("create_collector_type", {"name": "Test flat", "design": "flat_plate", "eta0": 0.8, "a1": 4.0, "a2": 0.01, **type_values})
    await call_service(
        "create_collector_array",
        {"entry_id": entry_id, "name": "Roof", "collector_type": "Test flat", "area_m2": 2.0, "azimuth_deg": 180, "tilt_deg": 30},
    )


async def test_collector_yield_uses_the_forecast_irradiance_and_applies_the_modifiers_when_the_type_has_them(
    heat_system: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    entry_id = heat_system.entry_id
    day = date(2026, 6, 1)
    _open_meteo(aioclient_mock, day)
    await _yield_setup(call_service, entry_id)
    plain = await call_service("collector_yield", {"entry_id": entry_id, "day": "2026-06-01", "mean_collector_temp_c": 50}, response=True)
    assert plain["status"] == "estimated" and plain["total_kwh"] is not None and plain["total_kwh"] > 0
    row = plain["arrays"][0]
    assert row["value"]["kwh"] == pytest.approx(plain["total_kwh"])
    keys = {n["key"] for n in row["assumptions_keys"]}
    assert "heat.incidence_angle_modifier_not_applied" in keys and "heat.iam_reason_no_values" in keys  # no modifier values set
    assert plain["attribution"]
    await call_service("update_collector_type", {"collector_type": "Test flat", "iam_longitudinal": 0.9, "iam_transversal": 0.9, "iam_diffuse": 0.8})
    corrected = await call_service("collector_yield", {"entry_id": entry_id, "day": "2026-06-01", "mean_collector_temp_c": 50}, response=True)
    keys = {n["key"] for n in corrected["arrays"][0]["assumptions_keys"]}
    assert "heat.iam_applied" in keys
    assert 0 < corrected["total_kwh"] < plain["total_kwh"]  # modifiers below 1 take yield away
    assert corrected["period"]["start"] < corrected["period"]["end"]


async def test_collector_yield_is_unknown_with_keyed_causes_when_collector_values_are_missing(
    heat_system: MockConfigEntry, call_service: Call, aioclient_mock: AiohttpClientMocker
) -> None:
    entry_id = heat_system.entry_id
    _open_meteo(aioclient_mock, date(2026, 6, 1))
    await call_service("create_collector_type", {"name": "Bare", "design": "flat_plate", "eta0": 0.8})
    await call_service("create_collector_array", {"entry_id": entry_id, "name": "Roof", "collector_type": "Bare", "area_m2": 2.0, "azimuth_deg": 180, "tilt_deg": 30})
    out = await call_service("collector_yield", {"entry_id": entry_id, "day": "2026-06-01", "mean_collector_temp_c": 50}, response=True)
    assert out["status"] == "unknown" and out["total_kwh"] is None
    row = out["arrays"][0]
    assert row["status"] == "unknown" and row["value"] is None
    assert row["causes_keys"][0]["key"] == "heat.missing_inputs"
    assert {m["key"] for m in row["causes_keys"][0]["params"]["missing"]} >= {"heat.input_collector_a1", "heat.input_collector_a2"}
    assert "heat.yield_total_incomplete" in {n["key"] for n in out["assumptions_keys"]}


async def test_collector_yield_without_arrays_and_without_the_weather_service(heat_system: MockConfigEntry, call_service: Call) -> None:
    empty = await call_service("collector_yield", {"entry_id": heat_system.entry_id}, response=True)
    assert empty["status"] == "unknown" and empty["causes_keys"][0]["key"] == "heat.yield_no_arrays"


# -- energy and cost -------------------------------------------------------------------------------------------------------------


@pytest.fixture
def meter_history(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[timedelta, float]]]:
    """Scripted meter readings per entity as (offset from the start of the period, value); read like the real source:
    only an entity with a sensor assignment (here the transient one built from the entity's unit) is answered."""
    script: dict[str, list[tuple[timedelta, float]]] = {}

    def read(self: Any, entity_id: str, start: datetime, end: datetime) -> Result:
        if entity_id not in self._mapping:  # noqa: SLF001
            return Result.unknown(timeseries.note("misc.no_sensor_assignment_with_supported", entity_id=entity_id))
        unit, dimension, _quantity = self._mapping[entity_id]  # noqa: SLF001
        rows = script.get(entity_id, [])
        return Result.valid(tuple(SeriesPoint(start + offset, convert(value, unit, dimension)) for offset, value in rows))

    monkeypatch.setattr(timeseries.HistorySource, "available", property(lambda self: True))
    monkeypatch.setattr(timeseries.HistorySource, "read", read)
    return script


async def test_energy_and_cost_of_a_heater_from_its_meter_and_the_greenhouse_price(
    hass: HomeAssistant, heat_system: MockConfigEntry, greenhouse: MockConfigEntry, call_service: Call,
    meter_history: dict[str, list[tuple[timedelta, float]]],
) -> None:
    switching = _watch_switching(hass)
    entry_id = heat_system.entry_id
    hass.states.async_set("sensor.mat_energy", "100", {"unit_of_measurement": "kWh"})
    hass.states.async_set("sensor.fan_energy", "5", {"unit_of_measurement": "Wh"})
    await call_service("create_heat_consumer", {"entry_id": entry_id, "name": "Greenhouse zone", "kind": "heating_zone", "target_id": greenhouse.entry_id})
    await call_service("create_heat_consumer", {"entry_id": entry_id, "name": "House", "kind": "third_party"})
    await call_service("create_auxiliary_heater", {"entry_id": entry_id, "name": "Mat", "kind": "heat_mat", "consumers": ["Greenhouse zone"], "energy_meter_entity": "sensor.mat_energy"})
    await call_service("create_auxiliary_heater", {"entry_id": entry_id, "name": "Fan", "kind": "fan_heater", "consumers": ["Greenhouse zone", "House"], "energy_meter_entity": "sensor.fan_energy"})
    meter_history["sensor.mat_energy"] = [(timedelta(0), 100.0), (timedelta(hours=3), 102.5)]
    meter_history["sensor.fan_energy"] = [(timedelta(0), 1000.0), (timedelta(hours=5), 3000.0)]  # Wh
    # no price yet: the energy is known, the cost is unknown with a keyed cause
    out = await call_service("heat_energy_cost", {"entry_id": entry_id, "day": "2026-06-01"}, response=True)
    assert out["status"] == "estimated"
    heaters = {h["name"]: h for h in out["value"]["heaters"]}
    assert heaters["Mat"]["kwh"] == pytest.approx(2.5) and heaters["Mat"]["cost"] is None
    assert heaters["Mat"]["cost_causes_keys"][0]["key"] == "heat.no_electricity_price"
    assert heaters["Fan"]["kwh"] == pytest.approx(2.0)  # 2000 Wh read in kWh by the unit of its entity
    await call_service("set_electricity_price", {"entry_id": greenhouse.entry_id, "fixed_value": 0.3})
    out = await call_service("heat_energy_cost", {"entry_id": entry_id, "day": "2026-06-01"}, response=True)
    heaters = {h["name"]: h for h in out["value"]["heaters"]}
    assert heaters["Mat"]["cost"] == pytest.approx(0.75)
    assert heaters["Fan"]["cost"] == pytest.approx(0.6)  # the price of the greenhouse among its consumers; the third party has none
    assert out["value"]["total_kwh"] == pytest.approx(4.5) and out["value"]["total_cost"] == pytest.approx(1.35)
    consumers = {c["name"]: c for c in out["value"]["consumers"]}
    assert consumers["Greenhouse zone"]["kwh"] == pytest.approx(2.5) and consumers["Greenhouse zone"]["cost"] == pytest.approx(0.75)
    assert consumers["Greenhouse zone"]["shared_heater_ids"] == [heaters["Fan"]["heater_id"]]
    assert consumers["House"]["kwh"] is None  # its only heater is shared and not split
    assert "heat.shared_heater_not_split" in {n["key"] for n in out["assumptions_keys"]}
    # a price given in the call wins for every heater
    given = await call_service("heat_energy_cost", {"entry_id": entry_id, "day": "2026-06-01", "price_per_kwh": 0.5}, response=True)
    assert {h["name"]: h["cost"] for h in given["value"]["heaters"]} == {"Mat": pytest.approx(1.25), "Fan": pytest.approx(1.0)}
    assert out["history_source"] in ("none", "recorder", "influxdb", "mixed")
    assert switching == []


async def test_energy_is_unknown_without_a_meter_or_a_history(
    hass: HomeAssistant, heat_system: MockConfigEntry, call_service: Call
) -> None:
    entry_id = heat_system.entry_id
    none = await call_service("heat_energy_cost", {"entry_id": entry_id}, response=True)
    assert none["status"] == "unknown" and none["causes_keys"][0]["key"] == "heat.no_auxiliary_heaters"
    await call_service("create_auxiliary_heater", {"entry_id": entry_id, "name": "Bare", "kind": "other"})
    bare = await call_service("heat_energy_cost", {"entry_id": entry_id}, response=True)
    assert bare["status"] == "unknown" and bare["causes_keys"][0]["key"] == "heat.heater_without_meter"
    await call_service("update_auxiliary_heater", {"entry_id": entry_id, "heater": "Bare", "energy_meter_entity": "sensor.no_history"})
    hass.states.async_set("sensor.no_history", "1", {"unit_of_measurement": "kWh"})
    unavailable = await call_service("heat_energy_cost", {"entry_id": entry_id}, response=True)
    assert unavailable["status"] == "unknown"  # no recorder and no InfluxDB in this test: no history, no guess
    assert unavailable["value"] is None


async def test_set_electricity_price_takes_one_source_and_clear(greenhouse: MockConfigEntry, call_service: Call) -> None:
    entry_id = greenhouse.entry_id
    out = await call_service("set_electricity_price", {"entry_id": entry_id, "price_entity_id": "sensor.price"}, response=True)
    assert out["price_entity_id"] == "sensor.price" and out["fixed_value"] is None
    with pytest.raises(ServiceValidationError) as both:
        await call_service("set_electricity_price", {"entry_id": entry_id, "fixed_value": 0.3, "price_entity_id": "sensor.price"})
    assert both.value.translation_key == "electricity_price_one_source"
    with pytest.raises(ServiceValidationError):
        await call_service("set_electricity_price", {"entry_id": entry_id})
    cleared = await call_service("set_electricity_price", {"entry_id": entry_id, "clear": True}, response=True)
    assert cleared["fixed_value"] is None and cleared["price_entity_id"] is None


async def test_the_new_services_reject_a_greenhouse_entry_where_a_heat_system_is_meant(greenhouse: MockConfigEntry, call_service: Call) -> None:
    with pytest.raises(ServiceValidationError) as error:
        await call_service("create_auxiliary_heater", {"entry_id": greenhouse.entry_id, "name": "Mat", "kind": "heat_mat"})
    assert error.value.translation_key == "wrong_entry_type_heat_system"
