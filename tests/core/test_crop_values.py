"""Effective crop values (own value first, then the registry), the registry merge and the demand helpers."""

import dataclasses
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from custom_components.hydroponics_manager.core.crop_values import effective_crop, effective_crops
from custom_components.hydroponics_manager.core.demand import demand_suggestions, portion_demand
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.common import EvidenceLevel
from custom_components.hydroponics_manager.core.model.crops import (
    Crop,
    CropVariety,
    DemandUnit,
    FloweringType,
    Phase,
    Quantity,
    RegistryValue,
    TimeReference,
)
from custom_components.hydroponics_manager.core.model.household import Demand, Household
from custom_components.hydroponics_manager.core.model.lighting import LightZone
from custom_components.hydroponics_manager.core.model.container import Slot, Spot
from custom_components.hydroponics_manager.core.model.planting import Harvest, Occupancy, Planting, PlantingStatus
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.registry.merge import refresh_registry_fields
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import to_dict
from custom_components.hydroponics_manager.core.status import ResultStatus

REGISTRY = load_offline_registry()


def _global() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def test_unset_fields_come_from_the_registry_with_their_origin():
    glob = _global()
    tomato = effective_crop(glob, glob.get(Crop, "crop:solanum_lycopersicum"))
    assert tomato.crop.expected_yield_per_plant == pytest.approx((6.7 + 10.4) / 2)  # midpoint of the range
    assert tomato.crop.piece_weight == pytest.approx(0.123)
    assert tomato.crop.seasonal.harvest_months == tuple(range(3, 13))
    origin = tomato.origins["expected_yield_per_plant"]
    assert origin.origin == "registry" and origin.registry_value_ids == ("rv:tomato_yield_per_plant",)
    assert (origin.minimum, origin.maximum, origin.unit) == (6.7, 10.4, "kg")
    assert origin.sources and origin.sources[0].source_id == "source:uf_report_98_11"
    assert "midpoint of the range 6.7 to 10.4 kg" in origin.assumption()
    assert "UF/IFAS report 98-11" in origin.assumption()
    # the per-capita value fills the rule-of-thumb demand with its unit and evidence
    assert tomato.crop.demand_unit is DemandUnit.KG and tomato.crop.demand_evidence_level is EvidenceLevel.OFFICIAL_STATISTICS
    # the stored record is not changed
    assert glob.get(Crop, "crop:solanum_lycopersicum").expected_yield_per_plant is None


def test_own_values_win_field_by_field():
    glob = _global()
    stored = glob.get(Crop, "crop:solanum_lycopersicum")
    glob.update(replace(stored, expected_yield_per_plant=5.0, seasonal=replace(stored.seasonal, harvest_months=(6, 7))))
    tomato = effective_crop(glob, glob.get(Crop, "crop:solanum_lycopersicum"))
    assert tomato.crop.expected_yield_per_plant == 5.0 and tomato.origins["expected_yield_per_plant"].origin == "own"
    assert tomato.crop.seasonal.harvest_months == (6, 7) and tomato.origins["seasonal.harvest_months"].origin == "own"
    assert tomato.crop.piece_weight == pytest.approx(0.123) and tomato.origins["piece_weight"].origin == "registry"
    assert tomato.assumptions("expected_yield_per_plant") == []  # own values are not assumptions


def test_without_registry_value_the_field_stays_unknown():
    glob = _global()
    cucumber = effective_crop(glob, glob.get(Crop, "crop:cucumis_sativus"))
    assert cucumber.crop.piece_weight is None and "piece_weight" not in cucumber.origins  # sources disagree: no choice
    assert effective_crop(glob, glob.get(Crop, "crop:fragaria_ananassa")).crop.seasonal.harvest_months == ()
    own = glob.add(Crop(name="Own", scientific_name="Own crop"))
    assert effective_crop(glob, own).origins == {}


def test_two_registry_values_for_one_scalar_field_choose_nothing():
    glob = _global()
    glob.add(RegistryValue(id="rv:extra", crop_id="crop:solanum_lycopersicum", quantity=Quantity.PIECE_WEIGHT, minimum=0.2, maximum=0.2, unit="kg"))
    assert effective_crop(glob, glob.get(Crop, "crop:solanum_lycopersicum")).crop.piece_weight is None


def test_phases_are_built_from_registry_durations_unless_the_crop_has_own_phases():
    glob = _global()
    lettuce = effective_crop(glob, glob.get(Crop, "crop:lactuca_sativa"))
    assert [(p.name, p.duration_days, p.time_reference) for p in lettuce.crop.phases] == [
        ("Propagation", 11, TimeReference.SOWING),
        ("Growing to first harvest", 24, TimeReference.TRANSPLANTING),
    ]
    stored = glob.get(Crop, "crop:lactuca_sativa")
    glob.update(replace(stored, phases=(Phase(name="Own", duration_days=40),)))
    own = effective_crop(glob, glob.get(Crop, "crop:lactuca_sativa"))
    assert [p.name for p in own.crop.phases] == ["Own"] and own.origins["phases"].origin == "own"
    strawberry = effective_crop(glob, glob.get(Crop, "crop:fragaria_ananassa"))
    assert [(p.name, p.time_reference) for p in strawberry.crop.phases] == [("Growing to first harvest", TimeReference.TRANSPLANTING)]


def test_modules_use_registry_values_and_say_so():
    glob = _global()
    entry = Repository(ENTRY_KINDS)
    context = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob)
    plan = ALL_MODULES["B"](context).plan_backwards("crop:lactuca_sativa", date(2026, 6, 1))
    assert plan.status is ResultStatus.ESTIMATED and plan.value.sow_date == date(2026, 4, 27)  # 35 days before
    assert any("harvest_begin_day from the registry" in a for a in plan.assumptions)
    # yield comparison: expected yield of lettuce from the registry, harvests counted by pieces with the registry piece weight
    spot = entry.add(Spot(name="Bed"))
    slot = entry.add(Slot(spot_id=spot.id, level=0, index=0))
    planting = entry.add(Planting(crop_id="crop:lactuca_sativa", plant_count=2, status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=datetime(2026, 4, 1, tzinfo=UTC)))
    entry.add(Harvest(planting_id=planting.id, piece_count=2, time=datetime(2026, 5, 6, tzinfo=UTC)))
    result = ALL_MODULES["I"](context).yield_comparison("crop:lactuca_sativa", None, 2026)
    assert result.status is ResultStatus.ESTIMATED
    assert result.value.expected_kg_per_plant == pytest.approx(0.156)
    assert result.value.actual_kg_per_plant == pytest.approx(0.163)
    assert any("expected_yield_per_plant from the registry" in a for a in result.assumptions)
    assert any("piece_weight from the registry" in a for a in result.assumptions)


def test_light_zone_conflict_uses_the_registry_dark_period_of_the_variety():
    """Stage D1 (decision 36): the 8 h of the registry hold for day-neutral and everbearing strawberries only."""
    glob = _global()
    entry = Repository(ENTRY_KINDS)
    zone = entry.add(LightZone(name="Zone", dark_phase_hours=6))
    spot = entry.add(Spot(name="Tower", light_zone_id=zone.id))
    slot = entry.add(Slot(spot_id=spot.id, level=0, index=0))
    planting = entry.add(Planting(crop_id="crop:fragaria_ananassa"))  # no variety: the flowering type is not known
    entry.add_occupancy(Occupancy(slot_id=slot.id, planting_id=planting.id, start=datetime(2026, 4, 1, tzinfo=UTC)))
    context = ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob)
    result = ALL_MODULES["E"](context).check_zone_conflicts(zone.id)
    assert result.status is ResultStatus.ESTIMATED and result.value == ()
    assert any("holds only for the flowering types day_neutral, everbearing" in a for a in result.assumptions)
    other = entry.add(Slot(spot_id=spot.id, level=1, index=0))
    albion = entry.add(Planting(crop_id="crop:fragaria_ananassa", variety="variety:strawberry_albion"))  # day-neutral
    entry.add_occupancy(Occupancy(slot_id=other.id, planting_id=albion.id, start=datetime(2026, 4, 1, tzinfo=UTC)))
    result = ALL_MODULES["E"](context).check_zone_conflicts(zone.id)
    assert result.value and result.value[0].reason == "dark_phase_differs"
    assert "variety:strawberry_albion" in result.value[0].crop_ids
    assert any("dark_phase_hours from the registry" in a for a in result.assumptions)


def test_variety_values_replace_the_crop_value_and_flowering_limits_hold():
    """Decision 36: a registry value of the variety wins; a flowering-type limit leaves the field unknown otherwise."""
    glob = _global()
    crop = glob.get(Crop, "crop:fragaria_ananassa")
    plain = effective_crop(glob, crop)
    assert plain.crop.piece_weight == pytest.approx(0.012) and plain.crop.dark_phase_hours is None
    # offline-5 (stage R-int): the strawberry harvest duration of the remontant trials holds for everbearing varieties only
    assert plain.restricted == {"dark_phase_hours": ("day_neutral", "everbearing"), "harvest_duration_days": ("everbearing",)}
    albion = effective_crop(glob, crop, "variety:strawberry_albion")
    assert albion.crop.piece_weight == pytest.approx(0.023) and albion.crop.dark_phase_hours == 8
    assert albion.origins["piece_weight"].variety_id == "variety:strawberry_albion"
    assert any("for the variety variety:strawberry_albion" in a for a in albion.assumptions("piece_weight"))
    short_day = next(
        v for v in glob.list(CropVariety) if v.crop_id == crop.id and v.flowering_type is FloweringType.SHORT_DAY
    )
    june = effective_crop(glob, crop, short_day.id)
    assert june.crop.dark_phase_hours is None and june.crop.piece_weight == pytest.approx(0.012)
    own = dataclasses.replace(crop, piece_weight=0.03)  # the user's own value still wins over every registry value
    assert effective_crop(glob, own, "variety:strawberry_albion").crop.piece_weight == 0.03


def test_refresh_keeps_user_fields_and_takes_registry_owned_fields():
    shipped = to_dict(next(c for c in REGISTRY.crops if c.id == "crop:fragaria_ananassa"))
    stored = {**shipped, "scientific_name": "Fragaria x ananassa", "common_names_de": ["Erdbeere"], "growth_height_m": -0.3,
              "care_rules": [{"key": "mine", "text": "own rule", "interval_days": 3, "source_id": None, "note": ""}]}  # fmt: skip
    merged = refresh_registry_fields("Crop", stored, shipped)
    assert merged["growth_height_m"] == -0.3  # set by the user
    assert merged["scientific_name"] == "Fragaria × ananassa" and "Gartenerdbeere" in merged["common_names_de"]
    assert [r["key"] for r in merged["care_rules"]][-1] == "mine" and len(merged["care_rules"]) == len(shipped["care_rules"]) + 1
    assert refresh_registry_fields("Demand", {"id": "x"}, {"id": "x", "name": "y"}) == {"id": "x"}


def test_demand_suggestions_from_registry_values():
    glob = _global()
    result = demand_suggestions(glob, 2, ["crop:solanum_lycopersicum", "crop:ocimum_basilicum"])
    assert result.status is ResultStatus.ESTIMATED
    tomato, basil = result.value
    assert tomato.kg_per_person_week == pytest.approx(27.6 * 7 / 365.25, abs=1e-4)
    assert tomato.kg_per_week == pytest.approx(2 * tomato.kg_per_person_week)
    assert tomato.per_capita.sources[0].source_id == "source:bmel_4040500"
    assert tomato.portion_kg == pytest.approx(0.11) and tomato.harvest_months == tuple(range(3, 13))
    assert basil.kg_per_person_week is None and basil.portion_kg == pytest.approx(0.004) and basil.harvest_months == ()
    unknown_persons = demand_suggestions(glob, None, ["crop:solanum_lycopersicum"])
    assert unknown_persons.value[0].kg_per_week is None
    assert demand_suggestions(glob, 2, ["crop:nope"]).status is ResultStatus.UNKNOWN


def test_portion_calculator():
    result = portion_demand(0.11, 3.5, 2, (6, 7), 2026)
    value = result.value
    assert value.kg_per_person_week == pytest.approx(0.385)
    assert value.kg_per_week == pytest.approx(0.77)
    assert value.weeks == pytest.approx(61 / 7)
    assert value.kg_in_months == pytest.approx(0.77 * 61 / 7)
    whole_year = portion_demand(0.1, 1, None, (), 2024).value
    assert whole_year.weeks == pytest.approx(366 / 7) and whole_year.kg_per_week is None
    assert portion_demand(0.1, 1, 1, (13,), 2026).status is ResultStatus.UNKNOWN
    assert portion_demand(-0.1, 1, 1, (), 2026).status is ResultStatus.UNKNOWN


def test_suggested_demand_reaches_the_self_sufficiency_balance():
    """The stored demand is per person and week; module I multiplies it by the household persons."""
    glob = _global()
    glob.add(Household(name="H", person_count=2))
    per_person = demand_suggestions(glob, 2, ["crop:solanum_lycopersicum"]).value[0].kg_per_person_week
    glob.add(Demand(crop_id="crop:solanum_lycopersicum", amount_per_person_per_week=per_person, unit=DemandUnit.KG, months=(7,)))
    context = ModuleContext(repository=Repository(ENTRY_KINDS), interfaces=Interfaces(), global_repository=glob)
    result = ALL_MODULES["I"](context).balance(2026, 7, None, [], [])
    assert result.value.demand_kg == pytest.approx(2 * per_person * 31 / 7)


def test_effective_crops_covers_every_registry_crop():
    glob = _global()
    crops = effective_crops(glob)
    assert set(crops) == {c.id for c in REGISTRY.crops}
    assert all(c.crop.validate() is None for c in crops.values())
