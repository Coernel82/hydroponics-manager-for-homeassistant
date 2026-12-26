"""Built-in presets: load via serde, unique keys, no invented technical numbers, override semantics."""

from __future__ import annotations

import copy
import dataclasses
import json
from typing import Any

import pytest

from custom_components.hydroponics_manager.core.errors import ValidationFailed
from custom_components.hydroponics_manager.core.model.common import Layout, OrientationModel
from custom_components.hydroponics_manager.core.model.container import ContainerType
from custom_components.hydroponics_manager.core.model.greenhouse import GlazingKind, GlazingPreset, SeasonMode
from custom_components.hydroponics_manager.core.model.heat import CollectorType
from custom_components.hydroponics_manager.core.model.lighting import GrowLightType
from custom_components.hydroponics_manager.core.presets.loader import (
    PRESET_FILES,
    PRESETS_DIR,
    load_presets,
    merge_presets,
)
from custom_components.hydroponics_manager.core.serde import to_dict


@pytest.fixture(name="presets")
def presets_fixture() -> dict[str, list[Any]]:
    return load_presets()


def test_all_categories_load_via_serde(presets):
    assert set(presets) == set(PRESET_FILES)
    expected_types = {
        "container_types": ContainerType,
        "grow_light_types": GrowLightType,
        "collector_types": CollectorType,
        "glazing_presets": GlazingPreset,
        "season_modes": SeasonMode,
    }
    for category, cls in expected_types.items():
        assert presets[category], category
        assert all(type(item) is cls for item in presets[category]), category


def test_keys_are_stable_prefixed_and_unique(presets):
    keys = [item.id for items in presets.values() for item in items]
    assert len(keys) == len(set(keys))
    assert all(key.startswith("preset:") for key in keys)
    assert {"preset:tower", "preset:wall", "preset:bucket"} <= set(keys)


def test_container_type_examples(presets):
    by_id = {c.id: c for c in presets["container_types"]}
    tower, wall, bucket = by_id["preset:tower"], by_id["preset:wall"], by_id["preset:bucket"]
    assert (tower.layout, tower.orientation_model) == (Layout.RING, OrientationModel.RADIAL)
    assert (wall.layout, wall.orientation_model, wall.sides) == (Layout.GRID, OrientationModel.PLANAR, 2)
    assert (bucket.layout, bucket.orientation_model) == (Layout.SINGLE, OrientationModel.NONE)
    assert "preset:propagation_tray" in by_id
    bucket.validate()
    # Ring and grid templates have no counts yet: they must be completed before use (nothing is invented).
    for incomplete in (tower, wall, by_id["preset:propagation_tray"]):
        with pytest.raises(ValidationFailed):
            incomplete.validate()


def test_container_presets_carry_no_technical_numbers(presets):
    for container in presets["container_types"]:
        numbers = {
            key: value
            for key, value in to_dict(container).items()
            if isinstance(value, int | float) and not isinstance(value, bool)
        }
        allowed = {"sides": 2} if container.id == "preset:wall" else {}
        assert numbers == allowed, container.id


def test_grow_light_and_collector_types_are_all_unset(presets):
    for item in presets["grow_light_types"]:
        for field in dataclasses.fields(item):
            if field.name not in {"id", "name", "archived", "demo", "manufacturer", "model"}:
                assert getattr(item, field.name) is None, field.name
        assert item.manufacturer == item.model == ""
    for item in presets["collector_types"]:
        if item.id != "preset:collector_generic":
            assert item.source != "none", item.id  # stage R4: the AKOTEC presets carry certified values and name their source (test_stage_r4)
            continue
        assert item.source == "none"
        assert item.iam_biaxial == ()
        for field in dataclasses.fields(item):
            if field.name not in {"id", "name", "archived", "demo", "design", "source", "iam_biaxial"}:
                assert getattr(item, field.name) is None, field.name


def test_glazing_presets_have_no_transmissions(presets):
    kinds = {g.kind for g in presets["glazing_presets"]}
    assert kinds == {GlazingKind.GLASS, GlazingKind.DOUBLE_WALL_SHEET, GlazingKind.FILM}
    for glazing in presets["glazing_presets"]:
        assert glazing.par_transmission is None
        assert glazing.solar_transmittance is None
        glazing.validate()


def test_season_modes_have_empty_setpoints(presets):
    keys = {m.id for m in presets["season_modes"]}
    assert keys == {
        "preset:season_main",
        "preset:season_transition",
        "preset:season_overwintering",
        "preset:season_pause",
    }
    for mode in presets["season_modes"]:
        assert mode.setpoints == {}
        assert all(c.threshold is None for c in mode.criteria)


def test_preset_files_contain_no_numbers_except_wall_sides():
    numbers: list[tuple[str, Any]] = []

    def walk(node: Any, where: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                walk(value, f"{where}.{key}")
        elif isinstance(node, list):
            for value in node:
                walk(value, where)
        elif isinstance(node, int | float) and not isinstance(node, bool):
            numbers.append((where, node))

    for filename, _cls in PRESET_FILES.values():
        document = json.loads((PRESETS_DIR / filename).read_text(encoding="utf-8"))
        # stage R4: the sourced collector presets (certified values, source named) are checked in test_stage_r4; the generic one has none
        document["presets"] = [p for p in document["presets"] if p.get("source", "none") == "none"]
        walk(document, filename)
    assert sorted(numbers) == sorted(
        [(f"{name}.schema_version", 1) for name, _ in PRESET_FILES.values()] + [("container_types.json.presets.sides", 2)]
    )


# --- override semantics ------------------------------------------------------------------------------


def test_user_entry_with_same_key_overrides_preset(presets):
    original = copy.deepcopy(presets)
    own_tower = ContainerType(id="preset:tower", name="My tower", layout=Layout.RING, levels=5, slots_per_level=6)
    merged = merge_presets(presets, {"container_types": [own_tower]})
    towers = [c for c in merged["container_types"] if c.id == "preset:tower"]
    assert towers == [own_tower]
    assert [c.id for c in merged["container_types"]] == [c.id for c in presets["container_types"]]  # same position
    assert presets == original  # inputs untouched


def test_other_user_entries_are_appended_and_new_categories_kept(presets):
    mine = ContainerType(id="user_1", name="Mine")
    extra = GlazingPreset(id="user_2", name="Own glazing")
    merged = merge_presets(presets, {"container_types": [mine], "custom_things": [extra]})
    assert merged["container_types"][-1] is mine
    assert len(merged["container_types"]) == len(presets["container_types"]) + 1
    assert merged["custom_things"] == [extra]
    assert merged["glazing_presets"] == presets["glazing_presets"]


def test_overrides_survive_a_preset_update(presets):
    """The merge runs at read time on the freshly shipped presets, so an override stays after an update."""
    user = {"glazing_presets": [GlazingPreset(id="preset:glass", name="My glass", par_transmission=0.5)]}
    old = merge_presets(presets, user)
    updated_builtin = copy.deepcopy(presets)
    updated_builtin["glazing_presets"][0].name = "Glass (renamed by update)"
    new = merge_presets(updated_builtin, user)
    assert [g for g in old["glazing_presets"] if g.id == "preset:glass"][0].name == "My glass"
    assert [g for g in new["glazing_presets"] if g.id == "preset:glass"][0].name == "My glass"
    assert [g for g in new["glazing_presets"] if g.id == "preset:film"] == [
        g for g in updated_builtin["glazing_presets"] if g.id == "preset:film"
    ]


def test_archived_user_override_hides_preset_for_consumers(presets):
    hidden = ContainerType(id="preset:bucket", name="Bucket", archived=True)
    merged = merge_presets(presets, {"container_types": [hidden]})
    visible = [c.id for c in merged["container_types"] if not c.archived]
    assert "preset:bucket" not in visible
    assert "preset:tower" in visible


def test_merge_without_user_entries_returns_builtin_copy(presets):
    merged = merge_presets(presets, {})
    assert merged == presets
    assert merged is not presets
    assert all(merged[k] is not presets[k] for k in presets)
