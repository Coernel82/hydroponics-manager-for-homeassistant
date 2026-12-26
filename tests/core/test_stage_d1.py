"""Stage D1: stable phase keys (8), care rule defaults (35), registry ranges (3), crop groups as categories (6), rotation
candidates (19), the household over all greenhouses (20), hiding and showing library records (26), variety registry
values (36) and the confirmation task of a planned start (owner decision 2026-10-26). Pure core."""

import copy
from datetime import UTC, date, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core import schema
from custom_components.hydroponics_manager.core.archive import archive_record, restore_record
from custom_components.hydroponics_manager.core.automation import Measured, derive, plan
from custom_components.hydroponics_manager.core.care_defaults import DEVELOPER_DEFAULT, care_interval
from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.automation import AutomationKind, AutomationSettings, DeliveryMarker
from custom_components.hydroponics_manager.core.model.common import Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType, Spot
from custom_components.hydroponics_manager.core.model.crops import (
    CareRule,
    Crop,
    CropGroup,
    CropVariety,
    DemandUnit,
    FloweringType,
    Phase,
    Quantity,
    RegistryValue,
    SeasonalConditions,
)
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.household import Demand, Household
from custom_components.hydroponics_manager.core.model.planting import (
    Occupancy,
    Planting,
    PlantingEvent,
    PlantingEventKind,
    PlantingStatus,
)
from custom_components.hydroponics_manager.core.model.reminder import Reminder, ReminderTrigger, TriggerKind
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.modules.b_planting_planning import (
    CANDIDATE_DEMAND,
    CANDIDATE_PLANTING_MONTH,
    ROTATION_MAX_OTHER,
)
from custom_components.hydroponics_manager.core.phases import assign_phase_keys, find_phase, normalize_document, phase_key, unique_key
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.registry.schema import validate_registry_document
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.serde import to_dict
from custom_components.hydroponics_manager.core.slotgen import generate_slots
from custom_components.hydroponics_manager.core.status import ResultStatus

T0 = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)


# ---- decision 8: phase keys --------------------------------------------------------------------------------------


def test_phase_key_is_a_stable_slug_and_maps_a_key_to_itself():
    assert phase_key("Seedling") == "seedling"
    assert phase_key("  Blüte  und Frucht ") == "blute_und_frucht"
    assert phase_key("Growing to first harvest") == "to_harvest"  # the built phase of the registry durations
    assert phase_key("Propagation") == "propagation"
    for key in ("seedling", "blute_und_frucht", "to_harvest", "seedling_2"):
        assert phase_key(key) == key  # idempotent: a stored key stays a key
    assert phase_key("***") == "phase"
    assert unique_key("seedling", {"seedling", "seedling_2"}) == "seedling_3"


def test_assign_phase_keys_keeps_keys_on_rename_and_refuses_duplicates():
    stored = (Phase(name="Seedling", key="seedling"), Phase(name="Growing", key="growing"))
    # renamed with the key given, a new phase, and an unchanged one by its name
    keys = assign_phase_keys(stored, [("Keimling", "seedling"), ("Growing", None), ("Blüte", None)])
    assert keys == ["seedling", "growing", "blute"]
    renamed = (Phase(name="Keimling", key="seedling"),)
    assert assign_phase_keys(renamed, [("Keimling", None)]) == ["seedling"]  # a renamed phase keeps its key by name
    assert assign_phase_keys((), [("A", None), ("a", None)]) == ["a", "a_2"]
    with pytest.raises(ValidationFailed) as err:
        assign_phase_keys(stored, [("X", "x"), ("Y", "x")])
    assert err.value.translation_key == "phase_key_duplicate"
    assert find_phase(renamed, "seedling").name == "Keimling"
    assert find_phase(renamed, "keimling").key == "seedling"
    assert find_phase(renamed, "Seedling").key == "seedling"  # an old name reference written as its key
    assert find_phase(renamed, "nope") is None


def _old_documents():
    """A global and an entry document as written by 0.1.34: phases without keys, references by phase name."""
    glob = {
        "schema_version": 1,
        "records": {
            "Crop": [{"id": "c1", "name": "Tomato", "scientific_name": "S", "phases": [
                {"id": "p1", "name": "Seedling", "duration_days": 14}, {"id": "p2", "name": "Fruiting"},
                {"id": "p3", "name": "seedling"},
            ]}],
            "CropVariety": [{"id": "v1", "name": "Dwarf", "crop_id": "c1", "phases": [{"id": "p4", "name": "Blüte"}]}],
            "Recipe": [{"id": "r1", "name": "Main Fruiting", "circuit_id": "x", "phase_id": "Fruiting"},
                       {"id": "r2", "name": "Main", "circuit_id": "x", "phase_id": None}],
        },
    }  # fmt: skip
    entry = {
        "schema_version": 1,
        "records": {
            "PlantingEvent": [
                {"id": "e1", "planting_id": "x", "kind": "phase_change", "phase_id": "Fruiting", "time": T0.isoformat()},
                {"id": "e2", "planting_id": "x", "kind": "sowing", "phase_id": None, "time": T0.isoformat()},
            ],
            "Reminder": [{"id": "m1", "name": "Pollinate", "trigger": {"kind": "phase", "crop_id": "c1", "phase_id": "Fruiting", "care_rule": "pollination"}}],
        },
    }  # fmt: skip
    return glob, entry


def test_normalization_turns_phase_names_into_keys_and_is_idempotent():
    glob, entry = _old_documents()
    before = copy.deepcopy(glob)
    migrated = schema.migrate(glob)
    assert glob == before  # the input is not changed
    phases = migrated["records"]["Crop"][0]["phases"]
    assert [p["key"] for p in phases] == ["seedling", "fruiting", "seedling_2"]
    assert migrated["records"]["CropVariety"][0]["phases"][0]["key"] == "blute"
    assert [r["phase_id"] for r in migrated["records"]["Recipe"]] == ["fruiting", None]
    assert schema.migrate(migrated) == migrated  # idempotent: runs on every load
    moved = schema.migrate(entry)
    assert moved["records"]["PlantingEvent"][0]["phase_id"] == "fruiting"
    assert moved["records"]["PlantingEvent"][1]["phase_id"] is None
    assert moved["records"]["Reminder"][0]["trigger"]["phase_id"] == "fruiting"
    assert schema.migrate(moved) == moved
    assert normalize_document({"schema_version": 1}) == {"schema_version": 1}
    # loaded through the repository, the references and the phase keys meet again
    entry_repo = Repository.from_document(entry, ENTRY_KINDS)
    glob_repo = Repository.from_document(glob, GLOBAL_KINDS)
    crop = glob_repo.get(Crop, "c1")
    reminder = entry_repo.get(Reminder, "m1")
    assert find_phase(crop.phases, reminder.trigger.phase_id).name == "Fruiting"


def test_phase_tasks_follow_the_key_after_a_rename():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    crop = glob.add(Crop(id="c", scientific_name="S", phases=(Phase(name="Keimling", key="seedling"),),
                         care_rules=(CareRule(key="water", text="Water", interval_days=3),)))  # fmt: skip
    planting = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE))
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, time=T0, phase_id="seedling"))
    entry.add(Reminder(name="r", trigger=ReminderTrigger(kind=TriggerKind.PHASE, crop_id=crop.id, phase_id="seedling", care_rule="water")))
    module = ALL_MODULES["F"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    assert [t.care_rule for t in module.derive_phase_tasks(planting.id, T0 + timedelta(days=1)).value] == ["water"]


# ---- decision 35: care rule intervals ----------------------------------------------------------------------------


def test_registry_care_rules_without_interval_get_a_labelled_developer_default():
    registry_rule = CareRule(key="pollination", text="t", source_id="source:x")
    assert care_interval("crop:solanum_lycopersicum", registry_rule) == (2.0, DEVELOPER_DEFAULT)
    harvest = CareRule(key="harvest", text="t", source_id="source:x")
    assert care_interval("crop:solanum_lycopersicum", harvest) == (3.0, DEVELOPER_DEFAULT)
    assert care_interval("crop:ocimum_basilicum", harvest) == (7.0, DEVELOPER_DEFAULT)
    assert care_interval("crop:cucumis_sativus", CareRule(key="topping", text="t", source_id="s")) == (None, DEVELOPER_DEFAULT)
    assert care_interval("crop:x", CareRule(key="pollination", text="t", interval_days=1, source_id="s")) == (1, "registry")
    assert care_interval("crop:x", CareRule(key="pollination", text="t")) == (None, None)  # an own rule stays as it is
    assert care_interval("crop:x", CareRule(key="pollination", text="t", interval_days=4)) == (4, "own")


def test_phase_tasks_repeat_with_the_default_interval_and_say_so():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    crop = glob.add(Crop(id="c", scientific_name="S", care_rules=(CareRule(key="pollination", text="t", source_id="s"),)))
    planting = entry.add(Planting(crop_id=crop.id, status=PlantingStatus.ACTIVE))
    entry.add(PlantingEvent(planting_id=planting.id, kind=PlantingEventKind.PHASE_CHANGE, time=T0, phase_id="flowering"))
    entry.add(Reminder(name="r", last_done=T0 + timedelta(days=1),
                       trigger=ReminderTrigger(kind=TriggerKind.PHASE, crop_id=crop.id, phase_id="flowering", care_rule="pollination")))  # fmt: skip
    module = ALL_MODULES["F"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    result = module.derive_phase_tasks(planting.id, T0 + timedelta(days=2))
    assert result.value[0].due == T0 + timedelta(days=3)  # done on day 1 + 2 days
    assert any("developer default" in a for a in result.assumptions)


# ---- module B: ranges (3), groups (6), household (20), rotation (19) --------------------------------------------


def _house(glob=None):
    entry = Repository(ENTRY_KINDS)
    glob = glob or Repository(GLOBAL_KINDS)
    house = entry.add(Greenhouse(name="GH"))
    bucket = next((c for c in glob.list(ContainerType) if c.name == "Bucket"), None) or glob.add(
        ContainerType(name="Bucket", layout=Layout.SINGLE, orientation_model=OrientationModel.NONE)
    )
    slots = []
    for i in range(2):
        spot = entry.add(Spot(name=f"B{i}", container_type_id=bucket.id, greenhouse_id=house.id))
        slot = generate_slots(bucket, spot, 0.0)[0]
        entry.add(slot)
        slots.append(slot)
    return entry, glob, house, slots


def test_tank_ranges_prefer_variety_phase_and_hydroponic_values():
    entry, glob, _, _ = _house()
    glob.add(Crop(id="c", scientific_name="S"))
    glob.add(CropVariety(id="v", name="V", crop_id="c", flowering_type=FloweringType.DAY_NEUTRAL))
    glob.add(RegistryValue(id="soil", crop_id="c", quantity=Quantity.PH, minimum=6.0, maximum=7.0, growing_method="soil"))
    glob.add(RegistryValue(id="hydro", crop_id="c", quantity=Quantity.PH, minimum=5.5, maximum=6.0, growing_method="hydroponic"))
    glob.add(RegistryValue(id="fruit", crop_id="c", quantity=Quantity.PH, minimum=5.8, maximum=6.2, phase_id="c#fruiting"))
    glob.add(RegistryValue(id="var", crop_id="c", quantity=Quantity.EC, minimum=1.0, maximum=1.2, variety_id="v"))
    glob.add(RegistryValue(id="ec", crop_id="c", quantity=Quantity.EC, minimum=2.0, maximum=3.0))
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    notes: list[str] = []
    plain = module._ranges("c", None, None, notes)  # noqa: SLF001
    assert plain == {Quantity.PH: (5.5, 6.0), Quantity.EC: (2.0, 3.0)}  # hydroponic over soil; crop-wide EC
    assert any("hydroponics" in n for n in notes)
    assert module._ranges("c", None, "fruiting")[Quantity.PH] == (5.8, 6.2)  # noqa: SLF001
    assert module._ranges("c", "v", None)[Quantity.EC] == (1.0, 1.2)  # noqa: SLF001


def test_household_counts_the_plantings_of_all_greenhouses_and_names_missing_ones():
    first, glob, _, _ = _house()
    second = Repository(ENTRY_KINDS)
    crop = glob.add(Crop(id="c", scientific_name="S", group=CropGroup.HERB, expected_yield_per_plant=1.0))
    household = glob.add(Household(person_count=1))
    glob.add(Demand(category="herb", amount_per_person_per_week=7.0, unit=DemandUnit.KG, months=(6,)))  # 30 kg in June
    june = datetime(2026, 6, 1, tzinfo=UTC)
    first.add(Planting(crop_id=crop.id, plant_count=6, planned_first_harvest=june))
    second.add(Planting(crop_id=crop.id, plant_count=9, planned_first_harvest=june))
    alone = ALL_MODULES["B"](ModuleContext(repository=first, interfaces=Interfaces(), global_repository=glob))
    assert alone.forecast_self_sufficiency(household.id, 2026).value.percent == pytest.approx(20.0)
    both = ALL_MODULES["B"](
        ModuleContext(
            repository=first, interfaces=Interfaces(), global_repository=glob,
            household_repositories=(second,), household_missing=("Garden",),
        )  # fmt: skip
    )
    result = both.forecast_self_sufficiency(household.id, 2026)
    assert result.value.percent == pytest.approx(50.0)  # 15 kg of 30 kg: both greenhouses count
    assert any("2 greenhouses" in a for a in result.assumptions)
    assert any("not loaded" in a and "Garden" in a for a in result.assumptions)
    breakdown = both.supply_breakdown(2026, "forecast").value
    assert [t.key for t in breakdown.by_category] == ["herb"]  # the category is the crop group (decision 6)


def test_an_unknown_forecast_names_the_greenhouses_that_are_not_loaded():
    """Without any counted planting the forecast is unknown; a greenhouse that is not loaded may hold them: it is named."""
    first, glob, _, _ = _house()
    household = glob.add(Household(person_count=1))
    glob.add(Demand(category="herb", amount_per_person_per_week=1.0, unit=DemandUnit.KG))
    module = ALL_MODULES["B"](
        ModuleContext(repository=first, interfaces=Interfaces(), global_repository=glob, household_missing=("Garden",))
    )
    result = module.forecast_self_sufficiency(household.id, 2026)
    assert result.status is ResultStatus.UNKNOWN
    assert any("not loaded" in c and "Garden" in c for c in result.causes)


def test_rotation_proposes_demanded_crops_first_then_crops_whose_planting_month_fits():
    entry, glob, house, slots = _house()
    demanded = glob.add(Crop(id="d", name="Demanded", scientific_name="D", harvest_begin_day=40))
    glob.add(Demand(crop_id=demanded.id, amount_per_person_per_week=0.5, unit=DemandUnit.KG))
    glob.add(Household(person_count=1))
    # sown in April (free date), the first harvest after 40 days falls in May: a harvest month
    fits = glob.add(Crop(id="f", name="Fits", scientific_name="F", harvest_begin_day=40, seasonal=SeasonalConditions(harvest_months=(5, 6))))
    glob.add(Crop(id="n", name="Never", scientific_name="N", harvest_begin_day=40, seasonal=SeasonalConditions(harvest_months=(1,))))
    glob.add(Crop(id="u", name="Unknown", scientific_name="U"))  # no data: never "fits"
    glob.add(Crop(id="o", name="Own months", scientific_name="O", seasonal=SeasonalConditions(suitable_months=(4,))))
    now = datetime(2026, 4, 1, tzinfo=UTC)
    planting = entry.add(Planting(crop_id=demanded.id, plant_count=1, status=PlantingStatus.ACTIVE, planned_end=now + timedelta(days=5)))
    entry.add_occupancy(Occupancy(slot_id=slots[0].id, planting_id=planting.id, start=T0))
    module = ALL_MODULES["B"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    result = module.rotation_proposals(house.id, now)
    rows = result.value[0].candidates
    assert [(r.crop_id, r.group) for r in rows] == [
        (demanded.id, CANDIDATE_DEMAND), (fits.id, CANDIDATE_PLANTING_MONTH), ("o", CANDIDATE_PLANTING_MONTH),
    ] or [(r.crop_id, r.group) for r in rows] == [
        (demanded.id, CANDIDATE_DEMAND), ("o", CANDIDATE_PLANTING_MONTH), (fits.id, CANDIDATE_PLANTING_MONTH),
    ]
    by_id = {r.crop_id: r for r in rows}
    assert by_id[fits.id].window_basis == "harvest_months" and by_id["o"].window_basis == "planting_months"
    assert any("derived" in a for a in result.assumptions)
    house.heated = True  # every month fits in a heated greenhouse, the others stay capped
    entry.update(house)
    heated = module.rotation_proposals(house.id, now).value[0].candidates
    others = [r for r in heated if r.group == CANDIDATE_PLANTING_MONTH]
    assert len(others) == ROTATION_MAX_OTHER and {"n", "u"} & {r.crop_id for r in others}


# ---- owner decision: the confirmation task ---------------------------------------------------------------------


def test_a_passed_planned_start_becomes_a_confirmation_task_and_message():
    entry, glob, house, slots = _house()
    glob.add(Crop(id="c", name="Lettuce", scientific_name="L"))
    planting = entry.add(Planting(name="Lettuce", crop_id="c", status=PlantingStatus.PLANNED, start_event=PlantingEventKind.SOWING,
                                  planned_sowing=T0, planned_first_harvest=T0 + timedelta(days=40)))  # fmt: skip
    entry.add_occupancy(Occupancy(slot_id=slots[0].id, planting_id=planting.id, start=T0))
    module = ALL_MODULES["J"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    before = module.upcoming_tasks(house.id, 10, T0 - timedelta(days=1)).value
    assert [t.title_key for t in before] == ["planned_sowing", "first_harvest"]
    after = module.upcoming_tasks(house.id, 10, T0 + timedelta(days=2)).value
    assert [t.title_key for t in after] == ["confirm_start", "first_harvest"]  # no second reminder for the same start
    assert after[0].due == T0
    derived = derive(entry, glob, house.id, T0 + timedelta(days=2), UTC, Measured(), "ABCDEFGIJKL")
    confirm = [o for o in derived.occurrences if o.kind == AutomationKind.PLANNED_STEP and o.message_key == "auto_confirm_start"]
    assert len(confirm) == 1 and confirm[0].data["planting"] == "Lettuce" and confirm[0].data["date"] == "2026-03-01"
    assert set(confirm[0].data) >= {"greenhouse", "planting", "date"}  # the placeholders of the message
    # Developer decision 14: reminded until confirmed. The level is the number of days since the planned start, so the
    # scheduler sends it once per new day (same key), not on every run of the same day.
    assert confirm[0].level == 2
    settings = AutomationSettings(enabled=True, default_channels=("notify.phone",))
    day2 = plan(derived, settings, {}, T0 + timedelta(days=2), UTC)
    assert [d.key for d in day2.deliveries if d.message_key == "auto_confirm_start"] == [confirm[0].key]
    sent = {confirm[0].key: DeliveryMarker(kind=AutomationKind.PLANNED_STEP, sent_at=T0 + timedelta(days=2), level=2, targets=("notify.phone",))}
    later_same_day = derive(entry, glob, house.id, T0 + timedelta(days=2, hours=5), UTC, Measured(), "ABCDEFGIJKL")
    assert not [d for d in plan(later_same_day, settings, sent, T0 + timedelta(days=2, hours=5), UTC).deliveries if d.message_key == "auto_confirm_start"]
    next_day = derive(entry, glob, house.id, T0 + timedelta(days=3), UTC, Measured(), "ABCDEFGIJKL")
    again = [d for d in plan(next_day, settings, sent, T0 + timedelta(days=3), UTC).deliveries if d.message_key == "auto_confirm_start"]
    assert len(again) == 1 and again[0].level == 3


# ---- decision 26: hide and show library records -----------------------------------------------------------------


def test_hiding_a_crop_and_showing_it_again_restores_exactly_its_varieties():
    glob = Repository(GLOBAL_KINDS)
    crop = glob.add(Crop(id="crop:x", scientific_name="X", from_registry=True, varieties=("v1", "v2")))
    glob.add(CropVariety(id="v1", name="A", crop_id=crop.id))
    alone = glob.add(CropVariety(id="v2", name="B", crop_id=crop.id))
    archive_record("variety", alone.id, glob, [], T0)  # hidden on its own before
    archived = archive_record("crop", crop.id, glob, [], T0)
    assert {r.id for r in archived} == {"crop:x", "v1"}
    assert glob.get(CropVariety, "v1").archived_with_crop and not glob.get(CropVariety, "v2").archived_with_crop
    with pytest.raises(ValidationFailed) as err:
        restore_record("variety", "v1", glob)
    assert err.value.translation_key == "restore_crop_archived"
    restored = restore_record("crop", crop.id, glob)
    assert {r.id for r in restored} == {"crop:x", "v1"}
    assert not glob.get(Crop, crop.id).archived and glob.get(CropVariety, "v2").archived
    assert "v1" in glob.get(Crop, crop.id).varieties
    assert restore_record("crop", crop.id, glob) == []  # idempotent
    assert [r.id for r in restore_record("variety", "v2", glob)] == ["v2"]


# ---- decision 36: registry release ------------------------------------------------------------------------------


def test_registry_release_has_variety_values_and_the_flowering_limit():
    registry = load_offline_registry()
    # offline-4 brought these values (stage D1); later releases keep them (offline-5: stage R-int)
    assert registry.version.startswith("offline-") and int(registry.version.removeprefix("offline-")) >= 4
    by_id = {v.id: v for v in registry.registry_values}
    assert by_id["rv:strawberry_albion_piece_weight"].variety_id == "variety:strawberry_albion"
    assert by_id["rv:tomato_campari_piece_weight"].minimum == pytest.approx(0.045)
    assert set(by_id["rv:strawberry_dark_period"].flowering_types) == {FloweringType.DAY_NEUTRAL, FloweringType.EVERBEARING}
    document = {"schema_version": 1, "version": "t", "crops": [to_dict(c) for c in registry.crops],
                "varieties": [to_dict(v) for v in registry.varieties], "sources": [to_dict(s) for s in registry.sources],
                "source_values": [to_dict(v) for v in registry.source_values],
                "registry_values": [to_dict(v) for v in registry.registry_values]}  # fmt: skip
    assert validate_registry_document(document) == []
    bad = copy.deepcopy(document)
    value = next(v for v in bad["registry_values"] if v["id"] == "rv:strawberry_albion_piece_weight")
    value["variety_id"] = "variety:tomato_campari"  # a variety of another crop
    value["flowering_types"] = ["day_neutral"]
    codes = {(p.path, p.code) for p in validate_registry_document(bad)}
    index = bad["registry_values"].index(value)
    assert (f"registry_values[{index}].variety_id", "unknown_reference") in codes
    assert (f"registry_values[{index}].flowering_types", "variety_value_with_flowering_types") in codes


def test_planned_dates_and_yield_use_the_variety_values():
    glob = Repository(GLOBAL_KINDS)
    registry = load_offline_registry()
    for item in (*registry.crops, *registry.varieties, *registry.sources, *registry.source_values, *registry.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    entry, glob, house, slots = _house(glob)
    glob.add(Household(person_count=1))
    glob.add(Demand(crop_id="crop:fragaria_ananassa", amount_per_person_per_week=1.0, unit=DemandUnit.PIECE, months=(6,)))
    albion = entry.add(Planting(crop_id="crop:fragaria_ananassa", variety="variety:strawberry_albion", status=PlantingStatus.ACTIVE))
    entry.add_occupancy(Occupancy(slot_id=slots[0].id, planting_id=albion.id, start=T0))
    module = ALL_MODULES["I"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    from custom_components.hydroponics_manager.core.model.planting import Harvest  # noqa: PLC0415

    entry.add(Harvest(planting_id=albion.id, time=datetime(2026, 6, 10, tzinfo=UTC), piece_count=100))
    items, notes = module.actual_items()
    assert items[0][2] == pytest.approx(2.3)  # 100 berries x 23 g of 'Albion', not x 12 g of the crop
    assert any("for the variety variety:strawberry_albion" in n for n in notes)
    assert module.self_sufficiency_actual(2026, 6, None).status is ResultStatus.ESTIMATED
    assert date(2026, 6, 10) == items[0][1]
