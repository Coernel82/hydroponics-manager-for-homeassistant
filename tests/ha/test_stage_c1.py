"""Stage C1 in the Home Assistant layer: the demand of a heat consumer from a heat meter, a profile or an estimate (service
``heat_demand`` with local days), the demand inputs of ``create_heat_consumer`` / ``update_heat_consumer``, and the sensor
assignments of the heat system in ``list_heat_system`` (the panel links them to a collector array).

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The pure parts are in ``tests/core/test_stage_c1.py``.
The history is answered by a patched ``HistorySource.read`` (as in ``test_stage_hs.py``).
"""

from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.core.interfaces import SeriesPoint
from custom_components.hydroponics_manager.core.status import Result
from custom_components.hydroponics_manager.core.units import convert
from custom_components.hydroponics_manager.ha import timeseries
from homeassistant.core import HomeAssistant

type Call = Callable[..., Awaitable[Any]]


@pytest.fixture
def meter_history(monkeypatch: pytest.MonkeyPatch) -> dict[str, list[tuple[timedelta, float]]]:
    """Scripted meter readings per entity as (offset from the start of the period, value); only an assigned entity (here the
    transient assignment built from the entity's unit) is answered, like the real source."""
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


async def _consumer(call_service: Call, entry: MockConfigEntry, name: str) -> dict[str, Any]:
    listed = await call_service("list_heat_system", {"entry_id": entry.entry_id}, response=True)
    return next(c for c in listed["heat_consumers"] if c["name"] == name)


async def test_an_estimated_and_a_profiled_demand_over_local_days(heat_system: MockConfigEntry, call_service: Call) -> None:
    entry_id = heat_system.entry_id
    await call_service(
        "create_heat_consumer",
        {"entry_id": entry_id, "name": "House", "kind": "third_party", "demand_source": "estimate", "demand_estimate_kwh_per_day": 8},
    )
    out = await call_service("heat_demand", {"entry_id": entry_id, "consumer": "House", "day": "2026-11-01", "days": 3}, response=True)
    assert out["status"] == "estimated" and out["value"]["kwh"] == pytest.approx(24.0)
    assert out["demand_source"] == "estimate" and out["period"]["start"] < out["period"]["end"]
    assert "heat.demand_from_estimate" in {n["key"] for n in out["assumptions_keys"]}
    # a profile: 12 months, an empty month stays unset; the series of the model are not needed
    profile = [30, 28, 20, 10, None, None, None, None, 5, 12, 10, 20]
    await call_service(
        "update_heat_consumer",
        {"entry_id": entry_id, "consumer": "House", "demand_source": "profile", "demand_profile_kwh_per_day": profile},
    )
    row = await _consumer(call_service, heat_system, "House")
    assert row["demand_profile_kwh_per_day"] == profile and row["demand_estimate_kwh_per_day"] == 8
    nov = await call_service("heat_demand", {"entry_id": entry_id, "consumer": "House", "day": "2026-11-29", "days": 3}, response=True)
    assert nov["value"]["kwh"] == pytest.approx(2 * 10 + 20)
    summer = await call_service("heat_demand", {"entry_id": entry_id, "consumer": "House", "day": "2026-07-01", "days": 2}, response=True)
    assert summer["status"] == "unknown" and summer["causes_keys"][0]["key"] == "heat.demand_profile_month_missing"
    # clearing the profile: unknown again, never 0
    await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "clear": ["demand_profile_kwh_per_day"]})
    assert (await _consumer(call_service, heat_system, "House"))["demand_profile_kwh_per_day"] == []
    gone = await call_service("heat_demand", {"entry_id": entry_id, "consumer": "House"}, response=True)
    assert gone["status"] == "unknown" and gone["causes_keys"][0]["key"] == "heat.demand_profile_not_set"


async def test_a_profile_needs_twelve_months(heat_system: MockConfigEntry, call_service: Call) -> None:
    with pytest.raises(vol.Invalid):
        await call_service(
            "create_heat_consumer",
            {"entry_id": heat_system.entry_id, "name": "Pool", "kind": "third_party", "demand_profile_kwh_per_day": [1, 2, 3]},
        )


async def test_a_measured_demand_reads_the_heat_meter_from_the_history(
    hass: HomeAssistant, heat_system: MockConfigEntry, call_service: Call, meter_history: dict[str, list[tuple[timedelta, float]]],
) -> None:
    entry_id = heat_system.entry_id
    hass.states.async_set("sensor.house_heat", "1000", {"unit_of_measurement": "kWh"})
    await call_service(
        "create_heat_consumer",
        {"entry_id": entry_id, "name": "House", "kind": "third_party", "demand_source": "measurement", "demand_meter_entity": "sensor.house_heat"},
    )
    meter_history["sensor.house_heat"] = [(timedelta(0), 1000.0), (timedelta(hours=10), 1012.5), (timedelta(hours=20), 1020.0)]
    out = await call_service("heat_demand", {"entry_id": entry_id, "consumer": "House", "day": "2026-11-01"}, response=True)
    assert out["status"] == "estimated" and out["value"]["kwh"] == pytest.approx(20.0)
    assert out["assumptions_keys"][0]["key"] == "heat.demand_from_meter"
    assert out["history_source"] in ("none", "recorder", "influxdb", "mixed")
    # no meter set: unknown with the reason
    await call_service("update_heat_consumer", {"entry_id": entry_id, "consumer": "House", "clear": ["demand_meter_entity"]})
    bare = await call_service("heat_demand", {"entry_id": entry_id, "consumer": "House"}, response=True)
    assert bare["status"] == "unknown" and bare["causes_keys"][0]["key"] == "heat.demand_meter_not_set"


async def test_the_model_source_still_takes_the_hourly_series(heat_system: MockConfigEntry, call_service: Call) -> None:
    entry_id = heat_system.entry_id
    await call_service(
        "create_heat_consumer",
        {"entry_id": entry_id, "name": "Zone", "kind": "third_party", "target_temperature_c": 20, "heat_loss_coefficient_w_per_k": 10},
    )
    out = await call_service(
        "heat_demand", {"entry_id": entry_id, "consumer": "Zone", "outdoor_temps_c": [0, 0], "solar_gains_w": [0, 0]}, response=True
    )
    assert out["value"]["kwh"] == pytest.approx(0.4)
    missing = await call_service("heat_demand", {"entry_id": entry_id, "consumer": "Zone"}, response=True)
    assert missing["status"] == "unknown" and missing["causes_keys"][0]["key"] == "heat.missing_inputs"


async def test_the_heat_system_lists_its_sensors_for_the_array_links(heat_system: MockConfigEntry, call_service: Call) -> None:
    entry_id = heat_system.entry_id
    sensor = await call_service(
        "assign_sensor", {"entry_id": entry_id, "quantity": "collector_temperature", "entity_id": "sensor.col", "input_unit": "°C"}, response=True
    )
    await call_service("create_collector_array", {"entry_id": entry_id, "name": "Roof"})
    listed = await call_service("list_heat_system", {"entry_id": entry_id}, response=True)
    assert {"id": sensor["assignment_id"], "entity_id": "sensor.col", "quantity": "collector_temperature"}.items() <= next(
        s for s in listed["sensor_assignments"] if s["id"] == sensor["assignment_id"]
    ).items()
    await call_service("update_collector_array", {"entry_id": entry_id, "array": "Roof", "sensor_assignment_ids": ["sensor.col"]})
    await call_service("update_collector_array", {"entry_id": entry_id, "array": "Roof", "clear": ["sensors"]})
    listed = await call_service("list_heat_system", {"entry_id": entry_id}, response=True)
    assert listed["collector_arrays"][0]["sensor_assignment_ids"] == []
