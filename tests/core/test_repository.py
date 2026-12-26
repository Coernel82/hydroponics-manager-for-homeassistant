"""Repository: CRUD, archive, delete rules, occupancy intervals, transplanting, documents and schema."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.hydroponics_manager.core import schema
from custom_components.hydroponics_manager.core.errors import NotFound, OccupancyOverlap, ValidationFailed
from custom_components.hydroponics_manager.core.model.circuit import Circuit
from custom_components.hydroponics_manager.core.model.container import ContainerType, Slot, Spot
from custom_components.hydroponics_manager.core.model.crops import Crop
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.model.planting import Harvest, Occupancy, Planting
from custom_components.hydroponics_manager.core.repository import (
    ENTRY_KINDS,
    GLOBAL_KINDS,
    HISTORY_KINDS,
    Repository,
)

T0 = datetime(2026, 5, 1, tzinfo=UTC)


def day(n):
    return T0 + timedelta(days=n)


@pytest.fixture
def repo():
    return Repository((*ENTRY_KINDS, *GLOBAL_KINDS))


def occ(slot="s1", planting="p1", start=0, end=None):
    return Occupancy(slot_id=slot, planting_id=planting, start=day(start), end=None if end is None else day(end))


def test_kinds_are_disjoint_and_cover_history():
    assert not set(ENTRY_KINDS) & set(GLOBAL_KINDS)
    assert ContainerType in GLOBAL_KINDS
    assert Spot in ENTRY_KINDS
    # history lives in the entries, and since stage W2-A also in the global store (the assistant's plan and steps)
    assert HISTORY_KINDS <= {c.__name__ for c in (*ENTRY_KINDS, *GLOBAL_KINDS)}
    assert {"AssistantPlan", "AssistantStepDone"} <= HISTORY_KINDS


def test_add_get_list_update(repo):
    gh = repo.add(Greenhouse(name="A"))
    assert repo.get(Greenhouse, gh.id) is gh
    assert repo.list(Greenhouse) == [gh]
    gh2 = Greenhouse(id=gh.id, name="B")
    repo.update(gh2)
    assert repo.get(Greenhouse, gh.id).name == "B"


def test_add_duplicate_id_and_unknown_kind(repo):
    gh = repo.add(Greenhouse())
    with pytest.raises(ValidationFailed) as err:
        repo.add(Greenhouse(id=gh.id))
    assert err.value.translation_key == "id_not_new"
    with pytest.raises(ValidationFailed) as err:
        Repository(GLOBAL_KINDS).add(Greenhouse())
    assert err.value.translation_key == "kind_not_allowed"


def test_get_and_update_missing(repo):
    with pytest.raises(NotFound):
        repo.get(Greenhouse, "nope")
    with pytest.raises(NotFound):
        repo.update(Greenhouse(id="nope"))


def test_archive_is_idempotent_and_hides_from_list(repo):
    gh = repo.add(Greenhouse())
    repo.archive(Greenhouse, gh.id)
    repo.archive(Greenhouse, gh.id)
    assert repo.list(Greenhouse) == []
    assert repo.list(Greenhouse, include_archived=True) == [gh]
    assert repo.get(Greenhouse, gh.id).archived
    with pytest.raises(NotFound):
        repo.archive(Greenhouse, "nope")


def test_delete_unreferenced(repo):
    crop = repo.add(Crop(name="Basil", scientific_name="Ocimum basilicum"))
    repo.delete(Crop, crop.id)
    with pytest.raises(NotFound):
        repo.get(Crop, crop.id)


def test_delete_referenced_by_string_and_tuple_field_is_refused(repo):
    gh = repo.add(Greenhouse())
    circuit = repo.add(Circuit(greenhouse_id=gh.id))
    with pytest.raises(ValidationFailed) as err:
        repo.delete(Greenhouse, gh.id)
    assert err.value.translation_key == "still_referenced"
    other = repo.add(Circuit(sensor_assignment_ids=("x", circuit.id)))
    with pytest.raises(ValidationFailed):
        repo.delete(Circuit, circuit.id)
    repo.delete(Circuit, other.id)  # nobody refers to it
    repo.delete(Circuit, circuit.id)
    repo.delete(Greenhouse, gh.id)


def test_history_kinds_cannot_be_deleted(repo):
    spot = repo.add(Spot())
    planting = repo.add(Planting())
    harvest = repo.add(Harvest(planting_id=planting.id))
    for cls, rec in ((Spot, spot), (Planting, planting), (Harvest, harvest)):
        with pytest.raises(ValidationFailed) as err:
            repo.delete(cls, rec.id)
        assert err.value.translation_key == "history_record_use_archive"
    repo.archive(Spot, spot.id)
    assert repo.get(Spot, spot.id).archived


def test_slot_referenced_by_occupancy_cannot_be_deleted(repo):
    slot = repo.add(Slot())
    repo.add_occupancy(occ(slot=slot.id))
    with pytest.raises(ValidationFailed) as err:
        repo.delete(Slot, slot.id)
    assert err.value.translation_key == "still_referenced"


# ---- occupancy ---------------------------------------------------------------------------------


def test_overlap_is_refused(repo):
    repo.add_occupancy(occ(start=0, end=10))
    with pytest.raises(OccupancyOverlap) as err:
        repo.add_occupancy(occ(planting="p2", start=5, end=15))
    assert err.value.translation_key == "occupancy_overlap"
    assert err.value.placeholders["slot_id"] == "s1"
    assert len(repo.list(Occupancy)) == 1


def test_adjacent_intervals_are_allowed(repo):
    repo.add_occupancy(occ(start=0, end=10))
    repo.add_occupancy(occ(planting="p2", start=10, end=20))
    repo.add(occ(planting="p3", start=20))  # add() routes occupancies through the check
    assert len(repo.list(Occupancy)) == 3


def test_open_end_blocks_later_and_is_blocked_by_earlier(repo):
    repo.add_occupancy(occ(start=10))
    with pytest.raises(OccupancyOverlap):
        repo.add_occupancy(occ(planting="p2", start=50, end=60))
    with pytest.raises(OccupancyOverlap):
        repo.add_occupancy(occ(planting="p2", start=0, end=11))
    repo.add_occupancy(occ(planting="p2", start=0, end=10))


def test_second_open_end_overlaps(repo):
    repo.add_occupancy(occ(start=0))
    with pytest.raises(OccupancyOverlap):
        repo.add_occupancy(occ(planting="p2", start=100))


def test_different_slots_are_independent(repo):
    repo.add_occupancy(occ(slot="s1", start=0, end=10))
    repo.add_occupancy(occ(slot="s2", planting="p2", start=0, end=10))


def test_archived_occupancy_does_not_block(repo):
    first = repo.add_occupancy(occ(start=0, end=10))
    repo.archive(Occupancy, first.id)
    repo.add_occupancy(occ(planting="p2", start=5, end=8))


def test_update_occupancy_checks_overlap_but_not_against_itself(repo):
    a = repo.add_occupancy(occ(start=0, end=10))
    repo.add_occupancy(occ(planting="p2", start=10, end=20))
    repo.update(Occupancy(id=a.id, slot_id="s1", planting_id="p1", start=day(0), end=day(9)))
    with pytest.raises(OccupancyOverlap):
        repo.update(Occupancy(id=a.id, slot_id="s1", planting_id="p1", start=day(0), end=day(11)))


def test_occupancy_needs_start_and_valid_interval(repo):
    with pytest.raises(ValidationFailed):
        repo.add_occupancy(Occupancy(slot_id="s1", planting_id="p1"))
    with pytest.raises(ValidationFailed):
        repo.add_occupancy(occ(start=5, end=5))


def test_move_planting_closes_and_opens(repo):
    repo.add_occupancy(occ(slot="s1", start=0))
    new = repo.move_planting("p1", "s2", day(7))
    assert new.slot_id == "s2" and new.start == day(7) and new.end is None
    by_slot = {o.slot_id: o for o in repo.list(Occupancy)}
    assert by_slot["s1"].end == day(7)
    assert by_slot["s1"].start == day(0)
    repo.move_planting("p1", "s1", day(9))  # back into the freed slot after the first stay
    assert len(repo.list(Occupancy)) == 3


def test_move_planting_is_atomic_on_conflict(repo):
    repo.add_occupancy(occ(slot="s1", start=0))
    repo.add_occupancy(occ(slot="s2", planting="p2", start=5, end=20))
    before = [(o.id, o.slot_id, o.start, o.end) for o in repo.list(Occupancy)]
    with pytest.raises(OccupancyOverlap):
        repo.move_planting("p1", "s2", day(7))
    assert [(o.id, o.slot_id, o.start, o.end) for o in repo.list(Occupancy)] == before


def test_move_planting_errors(repo):
    with pytest.raises(NotFound):
        repo.move_planting("p1", "s2", day(1))
    repo.add_occupancy(occ(start=5))
    with pytest.raises(ValidationFailed):
        repo.move_planting("p1", "s1", day(6))  # same slot
    with pytest.raises(ValidationFailed):
        repo.move_planting("p1", "s2", day(5))  # not after start


# ---- documents ---------------------------------------------------------------------------------


def populated():
    repo = Repository(ENTRY_KINDS)
    gh = repo.add(Greenhouse(name="Haus"))
    repo.add(Circuit(greenhouse_id=gh.id, volume_l=50.0, sensor_assignment_ids=("a", "b")))
    repo.add_occupancy(occ(start=0, end=3))
    repo.add_occupancy(occ(start=3))
    repo.add(Planting(planned_sowing=day(1)))
    return repo


def test_document_round_trip_is_json_and_lossless():
    repo = populated()
    doc = json.loads(json.dumps(repo.to_document()))
    assert doc["schema_version"] == schema.SCHEMA_VERSION
    loaded = Repository.from_document(doc, ENTRY_KINDS)
    for cls in ENTRY_KINDS:
        assert loaded.list(cls, True) == repo.list(cls, True)
    assert loaded.to_document() == doc


def test_unknown_classes_are_passed_through():
    doc = populated().to_document()
    doc["records"]["FutureThing"] = [{"id": "f1", "name": "x", "novel": 1}]
    narrow = Repository.from_document(doc, [Greenhouse])  # Circuit etc. are unknown for this reader
    assert narrow.list(Greenhouse)[0].name == "Haus"
    out = narrow.to_document()
    kept = {u["kind"] for u in out["unknown"]}
    assert {"FutureThing", "Circuit", "Occupancy", "Planting"} <= kept
    restored = Repository.from_document(out, ENTRY_KINDS)
    assert len(restored.list(Occupancy)) == 2
    assert restored.to_document()["unknown"] == [{"kind": "FutureThing", "data": [{"id": "f1", "name": "x", "novel": 1}]}]


def test_load_rejects_overlapping_occupancies():
    doc = populated().to_document()
    doc["records"]["Occupancy"][0]["end"] = None
    with pytest.raises(OccupancyOverlap):
        Repository.from_document(doc, ENTRY_KINDS)


def test_migration_hook_runs(monkeypatch):
    doc = populated().to_document()
    doc["schema_version"] = 1
    doc["records"]["Greenhouse"][0]["name"] = "old"

    def to_v2(d):
        d["records"]["Greenhouse"][0]["name"] = "migrated"
        return d

    monkeypatch.setattr(schema, "SCHEMA_VERSION", 2)
    monkeypatch.setitem(schema.MIGRATIONS, 1, to_v2)
    loaded = Repository.from_document(doc, ENTRY_KINDS)
    assert loaded.list(Greenhouse)[0].name == "migrated"
    assert loaded.to_document()["schema_version"] == 2


def test_newer_schema_is_rejected():
    doc = populated().to_document()
    doc["schema_version"] = schema.SCHEMA_VERSION + 1
    with pytest.raises(ValueError, match="newer"):
        Repository.from_document(doc, ENTRY_KINDS)


def test_document_without_version_counts_as_one():
    loaded = Repository.from_document({"records": {}}, ENTRY_KINDS)
    assert loaded.list(Greenhouse) == []
