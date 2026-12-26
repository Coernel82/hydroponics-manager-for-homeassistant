"""Stage D3: dimming of grow lights (decision 7) and heat-system sensors in their own entry (decision 27).

The dew rule default (decision 10) is tested in ``test_module_g_disease_hold_night.py``.
"""

import dataclasses
from datetime import UTC, datetime

import pytest

from custom_components.hydroponics_manager.core.disease_defaults import DEFAULTS
from custom_components.hydroponics_manager.core.errors import NotFound, ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.circuit import MeasuredQuantity, SensorAssignment
from custom_components.hydroponics_manager.core.model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    LightZone,
    PlanKind,
    SpectrumShares,
    TimeWindow,
)
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.sensors import HEAT_SYSTEM_SCOPE, find_assignment, move_heat_assignments
from custom_components.hydroponics_manager.core.status import ResultStatus

NOON = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


# ---- decision 7: dimmable lights -------------------------------------------------------------------------------------


def test_dim_settings_need_a_dimmable_light():
    repo = Repository(ENTRY_KINDS)
    with pytest.raises(ValidationFailed) as error:
        repo.add(GrowLight(name="L", entity_id="switch.l", dim_entity_id="number.l_dim"))
    assert error.value.translation_key == "dim_settings_need_dimmable"
    with pytest.raises(ValidationFailed):
        repo.add(GrowLight(name="L", entity_id="switch.l", min_dim_percent=20.0))
    light = repo.add(GrowLight(name="L", entity_id="light.l", dimmable=True, dim_entity_id="light.l", min_dim_percent=20.0))
    assert repo.get(GrowLight, light.id).min_dim_percent == 20.0
    # switching dimming off without clearing both is refused, nothing is changed
    light.dimmable = False
    with pytest.raises(ValidationFailed):
        repo.update(light)


def test_light_values_are_checked():
    with pytest.raises(ValidationFailed) as error:
        GrowLight(name="L", standby_w=-1.0).validate()
    assert error.value.translation_key == "value_negative"
    GrowLight(name="L", standby_w=0.0).validate()  # no standby draw is a real value
    with pytest.raises(ValidationFailed) as error:
        GrowLight(name="L", dimmable=True, min_dim_percent=120.0).validate()
    assert error.value.translation_key == "dim_level_invalid"
    with pytest.raises(ValidationFailed) as error:
        GrowLight(name="L", spectrum_shares=SpectrumShares(blue=0.5, red=0.6)).validate()
    assert error.value.translation_key == "spectrum_shares_invalid"


def _zone_plan(entry, setpoints, **light):
    zone = entry.add(LightZone(name="Z"))
    lamp = entry.add(GrowLight(name="L", entity_id="light.l", assignment_kind=AssignmentKind.LIGHT_ZONE, assignment_id=zone.id, **light))
    plan = entry.add(
        ControlPlan(
            target_kind=ControlTargetKind.LIGHT_ZONE, target_id=zone.id, kind=PlanKind.SCHEDULE,
            time_windows=(TimeWindow(start_minute=360, end_minute=1200),), setpoints=setpoints,
        )
    )
    zone.grow_light_ids, zone.control_plan_id = (lamp.id,), plan.id
    return lamp, plan


def test_a_plan_below_the_minimum_dim_level_is_unknown():
    entry = Repository(ENTRY_KINDS)
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=Repository(GLOBAL_KINDS)))
    lamp, plan = _zone_plan(entry, {"dim_percent": 10.0}, dimmable=True, dim_entity_id="number.dim", min_dim_percent=20.0)
    low = module.evaluate_plan(lamp.id, NOON)
    assert low.status is ResultStatus.UNKNOWN and "below the minimum dim level 20" in low.causes[0]
    plan.setpoints = {"dim_percent": 20.0}  # at the minimum: decided
    at_min = module.evaluate_plan(lamp.id, NOON)
    assert at_min.value.on and at_min.value.dim_percent == 20.0
    plan.setpoints = {"dim_percent": 60.0}
    assert module.evaluate_plan(lamp.id, NOON).value.dim_percent == 60.0
    # outside the windows the light is off: no dim level is needed
    assert module.evaluate_plan(lamp.id, datetime(2026, 5, 1, 22, 0, tzinfo=UTC)).value.dim_percent == 0.0


def test_a_dimmable_light_without_a_minimum_follows_any_level():
    entry = Repository(ENTRY_KINDS)
    module = ALL_MODULES["E"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=Repository(GLOBAL_KINDS)))
    lamp, _plan = _zone_plan(entry, {"dim_percent": 5.0}, dimmable=True)
    assert module.evaluate_plan(lamp.id, NOON).value.dim_percent == 5.0


# ---- decision 10: the dew rule default (provenance kept) ----------------------------------------------------------------


def test_the_dew_rule_default_is_a_labelled_developer_default():
    flag = DEFAULTS["dew_condensation_high.night_only"]
    assert (flag.value, flag.provenance_kind, flag.source_url) == (0.0, "developer_default", None)


# ---- decision 27: sensors of a heat system move into the heat-system entry ---------------------------------------------


def _heat_sensor(repo, quantity=MeasuredQuantity.OUTDOOR_TEMPERATURE, scope_id="hs-1", entity="sensor.out"):
    return repo.add(
        SensorAssignment(name=f"{quantity.value} {entity}", quantity=quantity, entity_id=entity, input_unit="°C",
                         scope_kind=HEAT_SYSTEM_SCOPE, scope_id=scope_id)
    )  # fmt: skip


def test_heat_sensors_move_with_their_id_and_the_original_is_archived():
    greenhouse, heat = Repository(ENTRY_KINDS), Repository(ENTRY_KINDS)
    outdoor = _heat_sensor(greenhouse)
    air = greenhouse.add(SensorAssignment(name="air", quantity=MeasuredQuantity.AIR_TEMPERATURE, entity_id="sensor.air", input_unit="°C"))
    lost = _heat_sensor(greenhouse, MeasuredQuantity.COLLECTOR_TEMPERATURE, scope_id="unknown-system", entity="sensor.coll")
    targets = {"hs-1": ("hs-1", heat)}
    moved = move_heat_assignments(greenhouse, targets.get)
    assert moved == [(outdoor.id, "hs-1")]
    copy = heat.get(SensorAssignment, outdoor.id)
    assert not copy.archived and copy.scope_id == "hs-1" and copy.entity_id == "sensor.out"
    assert greenhouse.get(SensorAssignment, outdoor.id).archived  # archived, never deleted
    assert not greenhouse.get(SensorAssignment, air.id).archived  # other scopes stay
    assert not greenhouse.get(SensorAssignment, lost.id).archived  # an unknown heat system: stays for a later run
    assert find_assignment(heat, MeasuredQuantity.OUTDOOR_TEMPERATURE, HEAT_SYSTEM_SCOPE, "hs-1").id == outdoor.id
    assert move_heat_assignments(greenhouse, targets.get) == []  # idempotent


def test_a_stored_name_or_entry_reference_is_rewritten_to_the_heat_system_id():
    greenhouse, heat = Repository(ENTRY_KINDS), Repository(ENTRY_KINDS)
    old = _heat_sensor(greenhouse, scope_id="Solar roof")
    move_heat_assignments(greenhouse, {"Solar roof": ("hs-1", heat)}.get)
    assert heat.get(SensorAssignment, old.id).scope_id == "hs-1"


def test_a_newer_assignment_in_the_heat_entry_wins():
    first, second, heat = Repository(ENTRY_KINDS), Repository(ENTRY_KINDS), Repository(ENTRY_KINDS)
    newer = _heat_sensor(heat, entity="sensor.out_new")
    older = _heat_sensor(first, entity="sensor.out_old")
    other = _heat_sensor(second, entity="sensor.out_other")
    resolve = {"hs-1": ("hs-1", heat)}.get
    assert move_heat_assignments(first, resolve) == [(older.id, "hs-1")]
    assert move_heat_assignments(second, resolve) == [(other.id, "hs-1")]
    active = [a for a in heat.list(SensorAssignment) if a.quantity is MeasuredQuantity.OUTDOOR_TEMPERATURE]
    assert [a.id for a in active] == [newer.id]  # one active assignment per quantity and place
    assert first.get(SensorAssignment, older.id).archived and second.get(SensorAssignment, other.id).archived
    with pytest.raises(NotFound):  # the superseded originals were not copied
        heat.get(SensorAssignment, older.id)


def test_an_already_copied_assignment_is_not_added_twice():
    greenhouse, heat = Repository(ENTRY_KINDS), Repository(ENTRY_KINDS)
    old = _heat_sensor(greenhouse)
    heat.add(dataclasses.replace(old))  # a copy was made, but the archived original was not saved
    assert move_heat_assignments(greenhouse, {"hs-1": ("hs-1", heat)}.get) == [(old.id, "hs-1")]
    assert len(heat.list(SensorAssignment, include_archived=True)) == 1 and greenhouse.get(SensorAssignment, old.id).archived
