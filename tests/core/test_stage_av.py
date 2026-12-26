"""Stage AV: availability switch per heat source (owner decision 2026-11-04), core part.

A collector array, auxiliary heater, heat storage or the greenhouse's own heating power can be marked as not available
(for example not mounted yet). Every calculation leaves such a source out and says so with a keyed note, never a silent
zero; the mark is information only. Synthetic numbers only.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import climate_check as cc
from custom_components.hydroponics_manager.core.availability import KINDS, excluded_note, excluded_notes, is_available
from custom_components.hydroponics_manager.core.interfaces import Interfaces, SeriesPoint
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.heat import (
    AuxiliaryHeater,
    CollectorArray,
    CollectorType,
    HeatConsumer,
    HeatConsumerKind,
    HeatStorage,
    HeatSystem,
)
from custom_components.hydroponics_manager.core.modules import ModuleContext
from custom_components.hydroponics_manager.core.modules.l_heat_energy import HeatEnergyModule
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.status import Result, ResultStatus
from custom_components.hydroponics_manager.core.technology import build_schematic
from custom_components.hydroponics_manager.core.texts import CATALOGUE, Note
from tests.core.test_stage_w3f2 import seasonal

PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"
NOT_MOUNTED = "not mounted yet"

# --- model and notes --------------------------------------------------------------------------------------------------


def test_a_source_is_available_unless_marked_and_an_old_record_without_the_field_is_available():
    for cls in (CollectorArray, AuxiliaryHeater, HeatStorage):
        record = cls(name="X")
        assert record.available is True and record.available_note is None and record.available_changed_at is None
        old = to_dict(record)
        for key in ("available", "available_note", "available_changed_at"):
            del old[key]  # a record stored before stage AV
        assert from_dict(cls, old).available is True
        stamp = datetime(2026, 11, 4, 9, tzinfo=UTC)
        marked = cls(name="X", available=False, available_note=NOT_MOUNTED, available_changed_at=stamp)
        again = from_dict(cls, to_dict(marked))
        assert (again.available, again.available_note, again.available_changed_at) == (False, NOT_MOUNTED, stamp)
        assert is_available(record) and not is_available(marked)
    greenhouse = Greenhouse(name="GH")
    assert greenhouse.heating_available is True
    old = to_dict(greenhouse)
    for key in ("heating_available", "heating_available_note", "heating_available_changed_at"):
        del old[key]
    assert from_dict(Greenhouse, old).heating_available is True


def test_the_excluded_note_is_keyed_names_the_source_and_carries_the_users_note():
    for kind, key in KINDS.items():
        assert key in CATALOGUE
        found = excluded_note(kind, "Roof", NOT_MOUNTED)
        assert isinstance(found, Note) and found.key == key
        assert "Roof" in found and NOT_MOUNTED in found and "not available" in found and "not calculated" in found
        assert NOT_MOUNTED not in excluded_note(kind, "Roof", None)
    records = [CollectorArray(name="A"), CollectorArray(name="B", available=False, available_note=NOT_MOUNTED)]
    assert [n.params["name"] for n in excluded_notes("collector_array", records)] == ["B"]


# --- climate check: no heating power ----------------------------------------------------------------------------------


def _zone_repo(*heaters: AuxiliaryHeater, power_limit_w: float | None = None):
    repo = Repository(ENTRY_KINDS)
    zone = repo.add(HeatConsumer(name="Zone", kind=HeatConsumerKind.HEATING_ZONE, target_id="gh1", target_temperature_c=12.0, power_limit_w=power_limit_w))
    for heater in heaters:
        repo.add(dataclasses.replace(heater, consumer_ids=(zone.id,)))
    return repo


def test_an_unavailable_heater_gives_no_heating_power_and_the_check_says_so():
    repo = _zone_repo(AuxiliaryHeater(name="DEVImat", power_w=1500.0, available=False, available_note=NOT_MOUNTED))
    found = cc.heating_for("gh1", [repo])
    assert found.state == "unavailable" and found.power_w is None and found.cap_c is None
    assert [n.key for n in found.excluded] == ["availability.auxiliary_heater_excluded"]
    assert "DEVImat" in found.excluded[0] and NOT_MOUNTED in found.excluded[0]


def test_only_the_available_heaters_count_and_the_unavailable_one_is_still_named():
    repo = _zone_repo(
        AuxiliaryHeater(name="Fan", power_w=2000.0),
        AuxiliaryHeater(name="DEVImat", power_w=1500.0, available=False),
    )
    found = cc.heating_for("gh1", [repo])
    assert (found.state, found.power_w, found.power_origin) == ("set", 2000.0, "auxiliary_heaters")
    assert [n.params["name"] for n in found.excluded] == ["DEVImat"]


def test_the_greenhouses_own_heating_power_can_be_marked_as_not_available():
    repo = Repository(ENTRY_KINDS)
    on = Greenhouse(name="GH", heating_power_w=1500.0, heating_power_note="DEVImat data sheet")
    assert cc.heating_for("gh1", [repo], on).state == "set"
    off = Greenhouse(name="GH", heating_power_w=1500.0, heating_available=False, heating_available_note=NOT_MOUNTED)
    found = cc.heating_for("gh1", [repo], off)
    assert found.state == "unavailable" and found.power_w is None
    assert [n.key for n in found.excluded] == ["availability.greenhouse_heating_excluded"]
    # without a power there is nothing to exclude: the mark alone changes nothing
    bare = Greenhouse(name="GH", heating_available=False)
    assert cc.heating_for("gh1", [repo], bare).state == "none" and not cc.heating_for("gh1", [repo], bare).excluded


def test_the_verdict_is_computed_as_if_the_heating_were_absent_and_names_the_left_out_source():
    needs = cc.CropNeeds("crop:x", tender=True)
    window = cc.StartWindow(date(2026, 11, 3), 30)
    heated = cc.GreenhouseThermal(100.0, 120.0, "envelope", cc.Heating("set", 2500.0))
    with_heat = cc.verdict(needs, window, cc.ClimateContext(cc.ClimateInputs(climatology=seasonal()), {"gh": heated}), "gh", date(2027, 11, 3))
    assert with_heat.earliest_heated == date(2026, 11, 3)
    # the same house, the heating marked as not available
    gh = Greenhouse(name="GH", heating_power_w=2500.0, heating_available=False, heating_available_note=NOT_MOUNTED)
    thermal = cc.GreenhouseThermal(100.0, 120.0, "envelope", cc.heating_for("gh", [Repository(ENTRY_KINDS)], gh))
    found = cc.verdict(needs, window, cc.ClimateContext(cc.ClimateInputs(climatology=seasonal()), {"gh": thermal}), "gh", date(2027, 11, 3))
    assert found.heating == "unavailable" and found.heating_power_w is None
    assert found.earliest_heated is None  # nothing is faked
    assert found.earliest == with_heat.earliest and found.status == with_heat.status  # the unheated answer is the same
    assert found.needed_power_w == with_heat.needed_power_w and found.needed_power_w
    assert [n.key for n in found.heating_excluded] == ["availability.greenhouse_heating_excluded"]


# --- collector yield, distribution, demand ----------------------------------------------------------------------------


def _module(repo: Repository, interfaces: Interfaces | None = None) -> HeatEnergyModule:
    return HeatEnergyModule(ModuleContext(repository=repo, interfaces=interfaces or Interfaces(), global_repository=Repository(GLOBAL_KINDS)))


def test_the_yield_of_an_unavailable_array_is_not_computed_and_says_so():
    repo, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    ctype = glob.add(CollectorType(eta0=0.8, a1=4.0, a2=0.01))
    array = repo.add(CollectorArray(name="Roof 1", collector_type_id=ctype.id, area_m2=2.0, tilt_deg=30.0, azimuth_deg=180.0, available=False, available_note=NOT_MOUNTED))
    repo.add(HeatSystem(name="HS", collector_array_ids=(array.id,)))
    module = HeatEnergyModule(ModuleContext(repository=repo, interfaces=Interfaces(), global_repository=glob))
    t1 = datetime(2026, 6, 1, 12, tzinfo=UTC)
    result = module.collector_yield(array.id, t1 - timedelta(hours=1), t1, latitude=50.0, longitude=8.0)
    assert result.status is ResultStatus.UNKNOWN and result.value is None  # never a number such as 0 kWh
    assert result.causes[0].key == "availability.collector_array_excluded" and "Roof 1" in result.causes[0]


def _system():
    repo = Repository(ENTRY_KINDS)
    one = repo.add(CollectorArray(name="Roof 1"))
    two = repo.add(CollectorArray(name="Roof 2"))
    storage = repo.add(HeatStorage(name="Buffer"))
    zone = repo.add(HeatConsumer(name="Zone", priority=1))
    mat = repo.add(AuxiliaryHeater(name="DEVImat", consumer_ids=(zone.id,)))
    system = repo.add(HeatSystem(name="HS", collector_array_ids=(one.id, two.id), heat_storage_ids=(storage.id,), heat_consumer_ids=(zone.id,), auxiliary_heater_ids=(mat.id,)))
    return repo, system, (one, two), storage, zone, mat


def _mark(repo: Repository, record, note: str | None = NOT_MOUNTED):
    return repo.update(dataclasses.replace(record, available=False, available_note=note))


def test_the_distribution_names_every_source_left_out():
    repo, system, (one, two), storage, zone, mat = _system()
    _mark(repo, one)
    _mark(repo, storage)
    _mark(repo, mat)
    now = datetime(2026, 11, 4, tzinfo=UTC)
    result = _module(repo).distribute_by_priority(system.id, now, now, available_kwh=5.0, demand_kwh={zone.id: 8.0})
    assert result.status is ResultStatus.ESTIMATED
    keys = [a.key for a in result.assumptions]
    assert keys.count("availability.collector_array_excluded") == 1 and "availability.heat_storage_excluded" in keys
    assert "availability.auxiliary_heater_excluded" in keys
    assert "availability.all_collectors_unavailable" not in keys
    assert result.value.allocated_kwh[zone.id] == pytest.approx(5.0)  # the given heat stays (one array is still there)


def test_with_every_collector_array_unavailable_the_solar_heat_is_zero_and_said_so():
    repo, system, (one, two), storage, zone, mat = _system()
    _mark(repo, one)
    _mark(repo, two)
    now = datetime(2026, 11, 4, tzinfo=UTC)
    result = _module(repo).distribute_by_priority(system.id, now, now, available_kwh=5.0, demand_kwh={zone.id: 8.0})
    assert result.value.allocated_kwh[zone.id] == pytest.approx(0.0) and result.value.uncovered_kwh[zone.id] == pytest.approx(8.0)
    assert "availability.all_collectors_unavailable" in [a.key for a in result.assumptions]
    assert [a.key for a in result.assumptions].count("availability.collector_array_excluded") == 2


def test_the_heat_demand_names_the_unavailable_heater_that_serves_the_consumer():
    repo, system, _, _, zone, mat = _system()
    repo.update(dataclasses.replace(zone, target_temperature_c=20.0))
    _mark(repo, mat)
    now = datetime(2026, 11, 4, tzinfo=UTC)
    result = _module(repo).heat_demand(zone.id, now, now + timedelta(hours=2), ua_w_per_k=50.0, outdoor_temps_c=[5.0, 5.0], solar_gains_w=[0.0, 0.0])
    assert result.status is ResultStatus.ESTIMATED and result.value.kwh == pytest.approx(0.05 * 15 * 2)  # the need itself is unchanged
    assert "availability.auxiliary_heater_excluded" in [a.key for a in result.assumptions]


# --- energy and cost ---------------------------------------------------------------------------------------------------


class _Series:
    def __init__(self, series):
        self.series = series

    def read(self, entity_id, start, end):
        return Result.valid(tuple(SeriesPoint(t, v) for t, v in self.series[entity_id]))


D0 = datetime(2026, 6, 1, tzinfo=UTC)


def _energy(heaters_available: dict[str, bool]):
    repo = Repository(ENTRY_KINDS)
    zone = repo.add(HeatConsumer(name="Zone"))
    series = {"sensor.mat": [(D0, 10.0), (D0 + timedelta(hours=6), 12.0)], "sensor.fan": [(D0, 1.0), (D0 + timedelta(hours=6), 2.0)]}
    mat = repo.add(AuxiliaryHeater(name="Mat", consumer_ids=(zone.id,), energy_meter_entity="sensor.mat", available=heaters_available["mat"], available_note=NOT_MOUNTED))
    bare = repo.add(AuxiliaryHeater(name="DEVImat", consumer_ids=(zone.id,), available=heaters_available["bare"], available_note=NOT_MOUNTED))
    system = repo.add(HeatSystem(name="HS", heat_consumer_ids=(zone.id,), auxiliary_heater_ids=(mat.id, bare.id)))
    module = _module(repo, Interfaces(time_series_source=_Series(series)))
    return module.auxiliary_energy(system.id, D0, D0 + timedelta(days=1), prices={mat.id: 0.5}), mat, bare


def test_the_energy_of_an_unavailable_heater_shows_its_metered_history_but_marks_it():
    result, mat, bare = _energy({"mat": False, "bare": True})
    rows = {r.heater_id: r for r in result.value.heaters}
    assert rows[mat.id].kwh == pytest.approx(2.0) and rows[mat.id].available is False  # the metered history is real and shown
    assert rows[mat.id].causes[-1].key == "availability.heater_history_only"
    assert "availability.heater_history_only" in [a.key for a in result.assumptions]


def test_an_unavailable_heater_without_a_meter_history_is_left_out_of_the_totals_not_an_unknown():
    result, mat, bare = _energy({"mat": True, "bare": False})
    rows = {r.heater_id: r for r in result.value.heaters}
    assert rows[bare.id].kwh is None and rows[bare.id].available is False
    assert rows[bare.id].causes[0].key == "availability.heater_left_out_of_totals"
    assert result.value.total_kwh == pytest.approx(2.0) and result.value.total_cost == pytest.approx(1.0)  # the totals do not turn unknown
    assert result.value.consumers[0].kwh == pytest.approx(2.0)  # nor does the consumer's sum
    keys = [a.key for a in result.assumptions]
    assert "availability.heater_left_out_of_totals" in keys and "heat.some_heaters_unknown" not in keys
    # the same heater available and without a meter would spoil the total, as before
    spoiled, _, _ = _energy({"mat": True, "bare": True})
    assert spoiled.value.total_kwh is None


# --- schematic -----------------------------------------------------------------------------------------------------------


def test_an_unavailable_source_is_a_grey_not_available_node_with_idle_edges():
    repo = Repository(ENTRY_KINDS)
    heat = Repository(ENTRY_KINDS)
    array = heat.add(CollectorArray(name="Roof", available=False, available_note=NOT_MOUNTED))
    storage = heat.add(HeatStorage(name="Buffer"))
    consumer = heat.add(HeatConsumer(name="Zone"))
    mat = heat.add(AuxiliaryHeater(name="Mat", entity_id="switch.mat", consumer_ids=(consumer.id,), available=False))
    heat.add(HeatSystem(name="HS", collector_array_ids=(array.id,), heat_storage_ids=(storage.id,), heat_consumer_ids=(consumer.id,), auxiliary_heater_ids=(mat.id,)))
    from custom_components.hydroponics_manager.core.technology import LiveState  # noqa: PLC0415

    result = build_schematic(repo, [heat], "gh1", {"switch.mat": LiveState("on")})
    nodes = {n["id"]: n for n in result["nodes"]}
    roof, heater = nodes[f"heat:{array.id}"], nodes[f"heat:{mat.id}"]
    assert roof["state"] == "unavailable" and roof["reason"] == "marked_unavailable" and roof["available"] is False
    assert roof["available_note"] == NOT_MOUNTED
    assert heater["state"] == "unavailable"  # the live "on" does not hide the mark
    assert nodes[f"heat:{storage.id}"]["state"] == "ok" and "available" not in nodes[f"heat:{storage.id}"]
    edges = {(e["from"], e["to"]): e["flow"] for e in result["edges"]}
    assert edges[(roof["id"], f"heat:{storage.id}")] == "none" and edges[(heater["id"], f"heat:{consumer.id}")] == "none"


# --- service wiring (static) -----------------------------------------------------------------------------------------------


def test_the_service_is_registered_and_documented_in_yaml_and_both_languages():
    services = (PACKAGE / "ha" / "services" / "__init__.py").read_text(encoding="utf-8")
    assert "(SERVICE_SET_HEAT_SOURCE_AVAILABLE, _async_set_heat_source_available, SET_HEAT_SOURCE_AVAILABLE_SCHEMA" in services
    assert "set_heat_source_available:" in (PACKAGE / "services.yaml").read_text(encoding="utf-8")
    for lang in ("de", "en"):
        data = json.loads((PACKAGE / "translations" / f"{lang}.json").read_text(encoding="utf-8"))
        service = data["services"]["set_heat_source_available"]
        assert {"entry_id", "kind", "source", "available", "note"} <= set(service["fields"])
        assert set(data["selector"]["heat_source_kind"]["options"]) == set(KINDS)
        for key in ("availability_source_required", "availability_heating_power_missing"):
            assert data["exceptions"][key]["message"]


def test_the_left_out_notes_keep_their_keys_on_the_wire_for_the_panel():
    from custom_components.hydroponics_manager.core.texts import keyed  # noqa: PLC0415

    heating = cc.Heating("unavailable", excluded=(excluded_note("heat_storage", "Buffer", NOT_MOUNTED),))
    wire = keyed({"heating": to_dict(heating)})["heating"]
    assert wire["excluded_keys"][0]["key"] == "availability.heat_storage_excluded"
    assert wire["excluded_keys"][0]["params"] == {"name": "Buffer", "reason": f" ({NOT_MOUNTED})"}
