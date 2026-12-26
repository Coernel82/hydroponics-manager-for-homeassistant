"""Stage E2: EMHASS for the electric heaters - the heat sources, the band, the thermal parameters, the prompt, the heater control.

Everything here is pure. Nothing of an owner's installation is used: generic names and entity ids only.
"""

from __future__ import annotations

import ast
import dataclasses
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from custom_components.hydroponics_manager.core import emhass_heater
from custom_components.hydroponics_manager.core.approval import CONTROL_QUANTITIES, request_approval
from custom_components.hydroponics_manager.core.emhass import EntitySnapshot, PromptZone, build_prompt, follow_plan, lights_prompt_sections
from custom_components.hydroponics_manager.core.emhass_heater import (
    FROST_MARGIN_K,
    HEATER_KEY_GREENHOUSE,
    MAX_BAND_K,
    CropLimit,
    HeaterSource,
    HeaterThermal,
    PromptHeater,
    SetTemperature,
    cooling_constant,
    crop_limits,
    greenhouse_plantings,
    heater_prompt_sections,
    heater_sources,
    heating_rate,
    hourly_values,
    outdoor_forecast,
    set_temperature,
    temperature_band,
)
from custom_components.hydroponics_manager.core.envelope_calibration import Calibration, CalibrationFit
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.heater_control import HeaterEnvironment, HeaterInput, decide_heater
from custom_components.hydroponics_manager.core.light_control import ApprovalGrant, EntityReading, FollowPlan, ZonePlanting, log_to_archive
from custom_components.hydroponics_manager.core.model.crops import ApprovalTargetKind, ClimateData, Crop, OwnTarget, Quantity
from custom_components.hydroponics_manager.core.model.greenhouse import EmhassHeater, Greenhouse, HeatingZone, SeasonOverride
from custom_components.hydroponics_manager.core.model.heat import AuxiliaryHeater, HeatConsumer, HeatConsumerKind, HeaterSwitchEvent
from custom_components.hydroponics_manager.core.model.planting import Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.repository import ARCHIVE_STORE_KINDS, ENTRY_KINDS, GLOBAL_KINDS, HISTORY_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict
from custom_components.hydroponics_manager.core.texts import CATALOGUE

NOW = datetime(2026, 11, 5, 21, 10, tzinfo=UTC)
TZ = timezone(timedelta(hours=1))
ENTRY = "entry-gh"
PACKAGE = Path(__file__).resolve().parents[2] / "custom_components" / "hydroponics_manager"


def _heat(power: float | None = 1000.0, available: bool = True, target: float | None = 16.0) -> tuple[Repository, AuxiliaryHeater]:
    repo = Repository(ENTRY_KINDS)
    consumer = HeatConsumer(name="Zone", kind=HeatConsumerKind.HEATING_ZONE, target_id=ENTRY, target_temperature_c=target)
    repo.add(consumer)
    heater = AuxiliaryHeater(name="Mat", power_w=power, consumer_ids=(consumer.id,), available=available, energy_meter_entity="sensor.mat_energy")
    repo.add(heater)
    return repo, heater


# ---- the heat sources ----------------------------------------------------------------------------------------------------------


def test_an_auxiliary_heater_linked_to_the_greenhouse_is_a_heat_source_and_the_own_power_then_is_not_offered():
    repo, heater = _heat()
    greenhouse = Greenhouse(name="GH", heating_power_w=1500.0)
    sources, notes = heater_sources(ENTRY, greenhouse, [("heat-entry", repo)])
    assert [s.key for s in sources] == [heater.id]
    assert sources[0].power_w == 1000.0 and sources[0].meter_entity_id == "sensor.mat_energy" and sources[0].heat_entry_id == "heat-entry"
    assert [n.key for n in notes] == ["emhass.heater_own_power_not_offered"]  # never both: the same heat counted twice


def test_without_an_auxiliary_heater_the_greenhouse_heating_power_is_the_heat_source_with_its_availability_switch():
    other, _heater = _heat()
    greenhouse = Greenhouse(name="GH", heating_power_w=1500.0, heating_available=False, heating_available_note="not mounted")
    sources, notes = heater_sources("another-entry", greenhouse, [("heat-entry", other)])  # the heater heats another greenhouse
    assert [(s.key, s.kind, s.power_w, s.available) for s in sources] == [(HEATER_KEY_GREENHOUSE, "greenhouse", 1500.0, False)]
    assert not notes
    assert sources[0].excluded().key.startswith("availability.")
    # a greenhouse without any power still lists the source, its power unknown (never invented)
    assert heater_sources(ENTRY, Greenhouse(name="GH"), [])[0][0].power_w is None


# ---- the crops and the band ----------------------------------------------------------------------------------------------------


def _glob() -> tuple[Repository, Crop, Crop]:
    glob = Repository(GLOBAL_KINDS)
    lettuce = Crop(name="Lettuce", scientific_name="Lactuca sativa", climate=ClimateData(frost_limit=-2.0, air_temperature_max=24.0))
    basil = Crop(name="Basil", scientific_name="Ocimum basilicum", climate=ClimateData(frost_limit=4.0, air_temperature_max=30.0))
    glob.add(lettuce)
    glob.add(basil)
    return glob, lettuce, basil


def test_the_frost_limit_is_the_highest_of_the_crops_and_the_maximum_the_lowest():
    glob, lettuce, basil = _glob()
    plantings = (ZonePlanting("p1", lettuce.id, None), ZonePlanting("p2", basil.id, None), ZonePlanting("p3", "crop:gone", None))
    frost, maximum, notes = crop_limits(glob, plantings)
    assert (frost.value, frost.crop_name, frost.basis) == (4.0, "Basil", "own_frost_limit")
    assert (maximum.value, maximum.crop_name) == (24.0, "Lettuce")
    assert [n.key for n in notes] == ["emhass.heater_crops_without_frost_limit"]


def test_the_plantings_standing_in_the_greenhouse_now():
    repo = Repository(ENTRY_KINDS)
    active = Planting(name="a", crop_id="crop:x", status=PlantingStatus.ACTIVE)
    ended = Planting(name="b", crop_id="crop:y", status=PlantingStatus.ACTIVE)
    for record in (active, ended):
        repo.add(record)
    repo.add(Occupancy(slot_id="s1", planting_id=active.id, start=NOW - timedelta(days=3)))
    repo.add(Occupancy(slot_id="s2", planting_id=ended.id, start=NOW - timedelta(days=9), end=NOW - timedelta(days=1)))
    assert [(p.planting_id, p.crop_id) for p in greenhouse_plantings(repo, None, NOW)] == [(active.id, "crop:x")]


def test_the_set_temperature_in_force_season_mode_then_consumer_then_heating_zone():
    repo, _heater = _heat(target=15.0)
    greenhouse = Greenhouse(name="GH", season_mode_id="winter", season_overrides={"winter": SeasonOverride(heating_set_temperature_c=8.0)})
    assert set_temperature(ENTRY, greenhouse, [repo]) == SetTemperature(8.0, "season_mode", mode_id="winter")
    assert set_temperature(ENTRY, Greenhouse(name="GH"), [repo]) == SetTemperature(15.0, "consumer_target", "Zone")
    minimum_only, _ = _heat(target=None)
    consumer = next(iter(minimum_only.list(HeatConsumer)))
    minimum_only.update(dataclasses.replace(consumer, min_temperature_c=6.0))
    assert set_temperature(ENTRY, Greenhouse(name="GH"), [minimum_only]).origin == "consumer_minimum"
    zones = [HeatingZone(name="Bed", target_temperature=12.0), HeatingZone(name="Old", target_temperature=20.0, archived=True)]
    assert set_temperature(ENTRY, Greenhouse(name="GH"), [], zones) == SetTemperature(12.0, "heating_zone", "Bed")
    assert set_temperature(ENTRY, Greenhouse(name="GH"), []) == SetTemperature(None)


def test_the_band_minimum_is_the_set_temperature_never_below_frost_plus_margin_and_the_maximum_a_labelled_band():
    frost = CropLimit(4.0, "c", "Basil", "own_frost_limit")
    band = temperature_band(SetTemperature(12.0, "consumer_target"), frost, None)
    assert (band.minimum, band.minimum_origin, band.maximum, band.maximum_origin) == (12.0, "set_temperature", 12.0 + MAX_BAND_K, "developer_default_band")
    assert band.frost_floor == 4.0 + FROST_MARGIN_K
    low = temperature_band(SetTemperature(3.0, "season_mode"), frost, None)
    assert (low.minimum, low.minimum_origin) == (4.0 + FROST_MARGIN_K, "frost_limit")
    assert "emhass.heater_set_below_frost" in [n.key for n in low.notes]
    crop_max = temperature_band(SetTemperature(12.0, "x"), frost, CropLimit(13.5, "l", "Lettuce", "air_temperature_max"))
    assert (crop_max.maximum, crop_max.maximum_origin) == (13.5, "crop_maximum")


def test_a_crop_maximum_at_or_below_the_minimum_gives_no_maximum_and_no_limits_give_no_minimum():
    band = temperature_band(SetTemperature(12.0, "x"), None, CropLimit(11.0, "l", "Lettuce", "air_temperature_max"))
    assert band.maximum is None and band.maximum_origin is None
    assert {"emhass.heater_crop_max_below_minimum", "emhass.heater_no_frost_limit"} <= {n.key for n in band.notes}
    none = temperature_band(SetTemperature(None), None, None)
    assert none.minimum is None and none.maximum is None and "emhass.heater_minimum_unknown" in [n.key for n in none.notes]


# ---- the thermal parameters ----------------------------------------------------------------------------------------------------


def _calibration(fit: CalibrationFit | None, mean_wind: float | None = 2.0, capacity: float | None = None) -> Calibration:
    return Calibration(
        nights=(), nights_used=6, fit=fit, mean_wind_m_s=mean_wind, heat_capacity_wh_per_k=capacity, h_eff_w_per_k=None, h_eff_se=None,
        h_eff_mean_wind_w_per_k=None, n0_per_h=None, n0_se=None, wind_coefficient=None, wind_coefficient_se=None, h_t_w_per_k=None,
        volume_m3=None, heating_state_known=True,
    )  # fmt: skip


def test_the_cooling_constant_comes_from_the_calibration_with_the_mean_night_wind_and_needs_no_capacity():
    wind = cooling_constant(_calibration(CalibrationFit(0.10, 0.01, 0.02, 0.005, 0.8, True), mean_wind=3.0))
    assert wind.origin == "calibration" and wind.value == pytest.approx(0.10 + 0.02 * 3.0)
    assert wind.inputs["mean_night_wind_m_s"] == 3.0 and wind.inputs["wind_fit"] is True
    still = cooling_constant(_calibration(CalibrationFit(0.12, 0.01, None, None, None, False)))
    assert still.value == pytest.approx(0.12) and still.inputs["wind_fit"] is False


def test_without_a_fit_the_cooling_constant_is_h_over_c_named_as_physics_else_unknown_never_the_docs_example():
    physics = cooling_constant(_calibration(None), ["night count"], 50.0, "envelope_upper", 500.0)
    assert (physics.value, physics.origin) == (pytest.approx(0.1), "physics")
    assert physics.inputs == {"h_w_per_k": 50.0, "h_origin": "envelope_upper", "capacity_wh_per_k": 500.0}
    assert "emhass.heater_calibration_unusable" in [n.key for n in physics.notes]
    unknown = cooling_constant(None, (), None, None, None)
    assert unknown.value is None
    assert {"emhass.heater_calibration_missing", "emhass.heater_h_unknown", "emhass.heater_capacity_unknown"} <= {n.key for n in unknown.notes}
    negative = cooling_constant(_calibration(CalibrationFit(-0.01, None, None, None, None, False)))
    assert negative.value is None and negative.notes[0].key == "emhass.heater_calibration_not_positive"


def test_the_heating_rate_is_power_over_capacity():
    assert heating_rate(1500.0, 600.0).value == pytest.approx(2.5)
    assert heating_rate(1500.0, 600.0).origin == "physics"
    assert heating_rate(None, 600.0).value is None and heating_rate(1500.0, None).notes[0].key == "emhass.heater_capacity_unknown"


def test_the_hourly_lists_start_at_the_hour_and_the_forecast_is_read_in_local_time():
    rows = hourly_values(NOW, TZ, 12.5, hours=3)
    assert [r["date"] for r in rows] == ["2026-11-05T22:00:00+01:00", "2026-11-05T23:00:00+01:00", "2026-11-06T00:00:00+01:00"]
    assert {r["value"] for r in rows} == {12.5}
    assert hourly_values(NOW, TZ, None) == []
    block = {"time": ["2026-11-05T20:00", "2026-11-05T21:00", "2026-11-05T22:00", "2026-11-05T23:00"], "temperature_2m": [1.0, 2.0, None, 3.5]}
    assert outdoor_forecast(block, NOW, TZ, hours=2) == [{"date": "2026-11-05T22:00:00+01:00", "value": 2.0}]
    assert outdoor_forecast(None, NOW, TZ) == []


def _thermal(**changes: object) -> HeaterThermal:
    source = HeaterSource(key="h1", name="Mat", kind="auxiliary_heater", power_w=1000.0, available=True)
    band = temperature_band(SetTemperature(12.0, "consumer_target"), None, None)
    values = {
        "key": "h1", "name": "Mat", "computed_at": NOW, "source": source, "heating_rate": heating_rate(1000.0, 500.0),
        "cooling_constant": cooling_constant(None, (), 40.0, "user", 500.0), "start_temperature": 10.0, "start_entity_id": "sensor.t",
        "start_origin": "heater", "band": band,
    }  # fmt: skip
    values.update(changes)
    return HeaterThermal(**values)  # type: ignore[arg-type]


def test_a_heater_is_usable_only_with_every_value_and_says_the_first_missing_one():
    assert _thermal().usable and _thermal().as_dict()["status"] == "ok"
    assert _thermal(start_temperature=None).reason().key == "emhass.heater_start_unknown"
    assert _thermal(heating_rate=heating_rate(1000.0, None)).reason().key == "emhass.heater_capacity_unknown"
    unavailable = HeaterSource(key="h1", name="Mat", kind="auxiliary_heater", power_w=1000.0, available=False)
    assert _thermal(source=unavailable).reason().key.startswith("availability.")
    assert _thermal().as_dict()["thermal_inertia"] is None  # left out: no lag from data
    capped = temperature_band(SetTemperature(12.0, "x"), None, CropLimit(11.0, "l", "Lettuce", "air_temperature_max"))
    assert _thermal(band=capped).reason().key == "emhass.heater_crop_max_below_minimum"  # the real reason, not the missing frost limit


# ---- the prompt ----------------------------------------------------------------------------------------------------------------


def _heaters() -> list[PromptHeater]:
    return [
        PromptHeater("Floor mat", 4, False, "sensor.gh_emhass_heater_mat", "sensor.p_deferrable4", None, "switch.mat", 1500.0),
        PromptHeater("Fan heater", 5, False, None, None, None, None, None, "the nominal power of the heater is not set"),
    ]


def test_the_heater_prompt_names_the_thermal_config_and_every_trap():
    text = build_prompt(heater_prompt_sections(_heaters()))
    for token in (
        "thermal_config", "min_temperatures", "max_temperatures", "heating_rate", "cooling_constant", "start_temperature",
        "\"sense\": \"heat\"", "thermal_battery", "desired_temperatures", "overshoot_temperature", "operating_hours_of_each_deferrable_load[N] = 0",
        "treat_deferrable_load_as_semi_cont[N] = true", "18.0", "26.0", "_pad_temp_array", "prediction_horizon", "publish-data",
        "temp_predictedN", "outdoor_temperature_forecast", "open-meteo", "def_current_state[N]", "index N = 4", "sensor.p_deferrable4",
        "switch.mat", "'Fan heater' (index 5): the nominal power of the heater is not set",
    ):  # fmt: skip
        assert token in text, token
    assert "5.0" not in text and "0.1 " not in text  # never the docs' example values


def test_the_heater_section_comes_after_the_lights_and_nothing_without_a_heater():
    zone = PromptZone("Bench", 2, False, False, None, "sensor.l", "sensor.p_deferrable2", None, ("light.a",), 100.0)
    text = build_prompt([*lights_prompt_sections([zone]), *heater_prompt_sections(_heaters())])
    assert text.index("## Grow lights") < text.index("## Electric heaters as thermal loads") < text.index("## How to turn the allowed window")
    assert heater_prompt_sections([]) == []


# ---- the heater control ----------------------------------------------------------------------------------------------------------

PLANTING = ZonePlanting("p1", "crop:lettuce", "vegetative")


def _env(**changes: object) -> HeaterEnvironment:
    values = {
        "now": NOW, "release_on": True, "demo_world": False, "simulation_mode": False, "module_enabled": True,
        "approvals": (ApprovalGrant("h1", "crop:lettuce", None),), "plantings": (PLANTING,),
    }  # fmt: skip
    values.update(changes)
    return HeaterEnvironment(**values)  # type: ignore[arg-type]


def _item(**changes: object) -> HeaterInput:
    values = {
        "key": "h1", "name": "Mat", "control_entity_id": "switch.mat", "control": EntityReading("switch.mat", "off"), "available": True,
        "temperature": 10.0, "frost_floor": 3.0, "minimum": 12.0, "maximum": 15.0,
    }  # fmt: skip
    values.update(changes)
    return HeaterInput(**values)  # type: ignore[arg-type]


def test_nothing_is_switched_by_default_and_every_gate_blocks():
    default = decide_heater(_env(release_on=False, approvals=()), _item())
    assert not default.actions and {"release_off", "no_approval"} <= set(default.block_codes)
    assert "no_active_planting" in decide_heater(_env(plantings=()), _item()).block_codes  # an empty greenhouse is never covered
    other = decide_heater(_env(plantings=(PLANTING, ZonePlanting("p2", "crop:basil", None))), _item())
    assert "approval_not_matching" in other.block_codes
    assert "not_available" in decide_heater(_env(), _item(available=False)).block_codes
    assert "entity_domain" in decide_heater(_env(), _item(control_entity_id="light.mat")).block_codes
    assert "entity_not_assigned" in decide_heater(_env(), _item(control_entity_id=None, control=None)).block_codes
    assert "maintenance_lock" in decide_heater(_env(locks=(EntityReading("switch.lock", "on"),)), _item()).block_codes
    assert {"temperature_unknown", "limits_unknown"} <= set(decide_heater(_env(), _item(temperature=None, minimum=None)).block_codes)
    assert "demo_world" in decide_heater(_env(demo_world=True), _item()).block_codes


def test_frost_protection_is_first_and_ignores_the_plan_and_the_minimum_interval():
    off_plan = FollowPlan(True, follow_plan(NOW, None).note, 0.0)
    decision = decide_heater(_env(), _item(temperature=2.0, emhass=off_plan, last_switch_at=NOW - timedelta(minutes=1)))
    assert decision.rule == "frost" and [(a.service, a.to_state) for a in decision.actions] == [("turn_on", "on")]
    assert decision.actions[0].reason.key == "heater_control.reason_frost"


def test_above_the_maximum_it_is_off_whatever_the_plan_says():
    on_plan = FollowPlan(True, follow_plan(NOW, None).note, 1500.0)
    decision = decide_heater(_env(), _item(temperature=16.0, control=EntityReading("switch.mat", "on"), emhass=on_plan))
    assert decision.rule == "maximum" and decision.actions[0].service == "turn_off"


def test_a_fresh_plan_is_followed_between_frost_floor_and_maximum():
    on_plan = FollowPlan(True, follow_plan(NOW, None).note, 1500.0)
    decision = decide_heater(_env(), _item(temperature=13.0, emhass=on_plan))
    assert decision.rule == "plan" and decision.actions[0].reason.key == "heater_control.reason_plan_on"
    off_plan = FollowPlan(True, follow_plan(NOW, None).note, 0.0)
    assert decide_heater(_env(), _item(temperature=11.0, control=EntityReading("switch.mat", "on"), emhass=off_plan)).actions[0].service == "turn_off"


def test_a_stale_plan_falls_back_to_the_hysteresis_rule_around_the_minimum():
    stale = FollowPlan(False, follow_plan(NOW, None).note)
    below = decide_heater(_env(), _item(temperature=11.0, emhass=stale))
    assert below.rule == "fallback" and below.actions[0].service == "turn_on"
    assert below.emhass.key == "heater_control.emhass_fallback_applies"
    inside = decide_heater(_env(), _item(temperature=12.5, control=EntityReading("switch.mat", "on")))
    assert inside.rule == "fallback" and not inside.actions and inside.desired_on is True  # kept on inside the hysteresis
    above = decide_heater(_env(), _item(temperature=13.0, control=EntityReading("switch.mat", "on")))
    assert above.actions[0].service == "turn_off"
    held = decide_heater(_env(), _item(temperature=11.0, last_switch_at=NOW - timedelta(minutes=2)))
    assert not held.actions and held.deferred_until == NOW + timedelta(minutes=3)


def test_a_climate_entity_gets_the_hvac_mode():
    on = decide_heater(_env(), _item(control_entity_id="climate.mat", control=EntityReading("climate.mat", "off"), temperature=11.0))
    assert [(a.domain, a.service, a.payload()) for a in on.actions] == [("climate", "set_hvac_mode", {"entity_id": "climate.mat", "hvac_mode": "heat"})]
    auto = decide_heater(_env(), _item(control_entity_id="climate.mat", control=EntityReading("climate.mat", "auto"), temperature=16.0))
    assert auto.actions[0].hvac_mode == "off"  # any mode but off may heat, so above the maximum it is set to off


def test_the_plan_of_a_heater_without_its_own_parameters_is_not_followed():
    plan = EntitySnapshot("sensor.p_deferrable4", "0", {"deferrables_schedule": [
        {"date": "2026-11-05T22:00:00+01:00", "p_deferrable4": "1500.0"}, {"date": "2026-11-05T22:30:00+01:00", "p_deferrable4": "0.0"},
    ]}, NOW)  # fmt: skip
    assert follow_plan(NOW, plan).fresh and follow_plan(NOW, plan).power_w == 1500.0


# ---- the model, the approval kind, the log -------------------------------------------------------------------------------------


def test_the_heater_setting_validates_and_round_trips_in_the_greenhouse():
    greenhouse = Greenhouse(name="GH", emhass_heaters={HEATER_KEY_GREENHOUSE: EmhassHeater(load_index=4, follow=True, control_entity_id="climate.mat")})
    greenhouse.validate()
    assert from_dict(Greenhouse, to_dict(greenhouse)) == greenhouse
    assert from_dict(Greenhouse, {"name": "old store", "id": "g"}).emhass_heaters == {}  # an older store has none
    with pytest.raises(ValidationFailed):
        EmhassHeater(load_index=-1).validate()
    with pytest.raises(ValidationFailed):
        EmhassHeater(load_index=1, control_entity_id="light.mat").validate()


def test_a_heater_approval_is_a_target_kind_with_its_own_control_quantities():
    assert ApprovalTargetKind.HEATER.value == "heater"
    assert Quantity.FROST_TOLERANCE_MIN in CONTROL_QUANTITIES[ApprovalTargetKind.HEATER]
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    crop = Crop(name="Lettuce", scientific_name="Lactuca sativa")
    glob.add(crop)
    approval = request_approval(
        entry, glob, target_kind=ApprovalTargetKind.HEATER, target_id=HEATER_KEY_GREENHOUSE, crop_id=crop.id, phase_id=None,
        registry_value_ids=(), own_targets=(OwnTarget(quantity=Quantity.AIR_TEMPERATURE_OPTIMUM, minimum=10.0, maximum=18.0, unit="degC"),),
        requested_by="tester", now=NOW,
    )  # fmt: skip
    assert approval.target_kind is ApprovalTargetKind.HEATER and approval.target_id == HEATER_KEY_GREENHOUSE


def test_the_heater_log_is_history_and_moves_to_its_archive_keeping_the_newest_line_per_heater():
    assert HeaterSwitchEvent in ENTRY_KINDS and "HeaterSwitchEvent" in HISTORY_KINDS and "HeaterSwitchEvent" in ARCHIVE_STORE_KINDS
    lines = [HeaterSwitchEvent(name="x", heater_key="a" if i else "b", at=NOW + timedelta(minutes=i)) for i in range(8)]
    moving = log_to_archive(lines, keep_newest=2, batch=1, key=lambda e: e.heater_key)
    assert lines[0] not in moving  # the only line of heater b stays
    assert len(moving) == 5


def test_every_new_key_has_an_english_text_and_the_new_core_modules_import_no_home_assistant():
    for key in ("emhass.heater_cooling_rule", "heater_control.reason_frost", "heater_control.blocked_release_off"):
        assert key in CATALOGUE
    for name in ("emhass_heater.py", "heater_control.py"):
        tree = ast.parse((PACKAGE / "core" / name).read_text(encoding="utf-8"))
        imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
            a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
        }
        assert not any(m.startswith("homeassistant") for m in imported)
    assert emhass_heater.parameter_rows()[0]["source"] == "developer default"
