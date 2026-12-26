"""Stage R3: the verified research run LUECKEN in the offline registry (offline-9) and the frost gate it feeds.

Only values with the verdict ``verified`` are source values (ids ``sv:r2_lk<index>_...``; the marker ``r2`` stays for all
groups). Values with a context never form a registry value; rows whose table pairing was inferred from a scrambled PDF
text layer stay source values. New quantities: ``frost_tolerance_min`` (a numeric frost limit that the frost gate of the
climate check reads) and ``frost_kill_temperature`` (information only, never a switching point). The import tool is
``tools/import_research.py``; this test reads only the verdict file (JSON).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import date
from pathlib import Path

from custom_components.hydroponics_manager.core import climate_check as cc
from custom_components.hydroponics_manager.core.crop_values import CLIMATE_QUANTITIES
from custom_components.hydroponics_manager.core.model.crops import Crop, CropTraitKind, Quantity, ValueContext
from custom_components.hydroponics_manager.core.registry.loader import load_offline_registry
from custom_components.hydroponics_manager.core.repository import GLOBAL_KINDS, Repository

REGISTRY = load_offline_registry()
SVS = {v.id: v for v in REGISTRY.source_values}
SOURCES = {s.id: s for s in REGISTRY.sources}
LK_SVS = [v for v in REGISTRY.source_values if v.id.startswith("sv:r2_lk")]
LK_RVS = [v for v in REGISTRY.registry_values if v.registry_version == "offline-9"]
LK_ID = re.compile(r"^sv:r2_lk(\d{3})_")
VERDICTS = json.loads(
    (Path(__file__).resolve().parents[2] / "docs" / "research" / "incoming" / "hm_research_LUECKEN.verdicts.json").read_text(encoding="utf-8")
)
FROST = {  # crop -> (lowest, highest) of the NCSU damage range of hardened plants, degC (degF original, rounded to 0.1)
    "crop:lactuca_sativa": (-6.7, -3.9), "crop:spinacia_oleracea": (-13.3, -11.1), "crop:brassica_oleracea_sabellica": (-12.2, -9.4),
    "crop:beta_vulgaris_vulgaris": (-9.4, -3.9), "crop:pisum_sativum": (-7.8, -3.9),
}  # fmt: skip


def _glob() -> Repository:
    glob = Repository(GLOBAL_KINDS)
    for item in (*REGISTRY.crops, *REGISTRY.varieties, *REGISTRY.sources, *REGISTRY.source_values, *REGISTRY.registry_values):
        glob.add(item.__class__(**{f: getattr(item, f) for f in item.__dataclass_fields__}))
    return glob


def test_version_and_counts():
    assert REGISTRY.version == "offline-11"  # stage R4 (TOLERANZ) came after; the LUECKEN values keep offline-9
    assert len(LK_SVS) == 160 and len(REGISTRY.crops) == 49 and len(REGISTRY.sources) == 272  # 235 after R3, 3 sources of stage R4, 34 of the temperature groups (TC-R)
    assert len(REGISTRY.source_values) == 1578 and len(REGISTRY.registry_values) == 567  # 1404 source values after R3, 46 of stage R4, 128 of TC-R
    formed = [v for v in LK_RVS if v.id.startswith("rv:r2_")]
    assert len(formed) == 23 and len(LK_RVS) - len(formed) == 9  # 25 formed, two of them widened later by the temperature groups (TC-R, offline-11): 23 formed, 9 existing registry values widened by span
    assert sum(1 for v in VERDICTS if v["verdict"] == "verified") == 160 == len(LK_SVS)
    assert Counter(v["verdict"] for v in VERDICTS) == {"verified": 160, "not_checked": 51, "unreachable": 12}


def test_only_verified_values_with_a_checked_source_are_imported():
    imported = set()
    for value in LK_SVS:
        index = int(LK_ID.match(value.id).group(1))  # type: ignore[union-attr]
        verdict = VERDICTS[index]
        assert verdict["value_index"] == index and verdict["verdict"] == "verified", value.id
        imported.add(index)
        assert {"source_checked", "taken_over"} <= {m.value for m in value.validation_marks}, value.id
        assert "Verification 2026-11-04:" in value.note and value.unit, value.id
        assert SOURCES[value.source_id].url.startswith("https://"), value.id
    assert imported == {v["value_index"] for v in VERDICTS if v["verdict"] == "verified"}


def test_context_values_and_inferred_table_rows_form_no_registry_value():
    used = {i for rv in REGISTRY.registry_values for i in rv.source_value_ids}
    flagged = {v.id for v in LK_SVS if v.context}
    assert len(flagged) == 66 and not flagged & used
    contexts = Counter(c for v in LK_SVS if v.context for c in v.context)
    assert contexts[ValueContext.EXPERIMENT_SETTING] and contexts[ValueContext.OBSERVED_CONDITION] and contexts[ValueContext.MICROGREENS]
    assert contexts[ValueContext.SOIL_CULTURE] == 2 and contexts[ValueContext.EXPERIMENT_RESULT]
    inferred = [v for v in LK_SVS if int(LK_ID.match(v.id).group(1)) in (*range(87, 106), 155, 156, 157)]  # type: ignore[union-attr]
    assert len(inferred) == 22 and not any(v.id in used for v in inferred)
    assert all("Not used for a registry value" in v.note for v in inferred)
    first = next(v for v in LK_SVS if v.id.startswith("sv:r2_lk035_"))  # peppermint harvest-day EC of a NaCl trial
    assert set(first.context) == {ValueContext.OBSERVED_CONDITION, ValueContext.EXPERIMENT_SETTING}
    mizuna = next(v for v in LK_SVS if v.id.startswith("sv:r2_lk177_"))
    assert set(mizuna.context) == {ValueContext.MICROGREENS, ValueContext.EXPERIMENT_SETTING}
    for sv in LK_SVS:  # recommendation that is not what the quantity means: source value only
        if int(LK_ID.match(sv.id).group(1)) in (31, 61, 62, 135, 136):  # type: ignore[union-attr]
            assert sv.id not in used and "Not used for a registry value" in sv.note, sv.id


def test_registry_values_span_their_sources_never_average():
    for value in LK_RVS:
        sources = [SVS[i] for i in value.source_value_ids]
        assert any(not s.context for s in sources), value.id
        if value.registry_version == "offline-9" and len(sources) > 1 and not value.id.startswith("rv:r2_"):
            assert "not an average" in value.rationale, value.id
        known = [s for s in sources if s.id.startswith("sv:r2_lk") and s.minimum is not None and s.maximum is not None]  # the new sources
        if known:
            assert value.minimum <= min(s.minimum for s in known) + 1e-9 and value.maximum >= max(s.maximum for s in known) - 1e-9, value.id
    anethum = next(v for v in REGISTRY.registry_values if v.id == "rv:anethum_graveolens_harvest_begin_day")
    assert (anethum.minimum, anethum.maximum) == (42.0, 56.0) and "Stage R3: widened" in anethum.rationale


def test_no_lk_value_repeats_an_r2_value():
    keys = Counter(
        (v.source_id, v.crop_id, v.quantity, v.minimum, v.maximum, v.stage, v.system, v.variety)
        for v in REGISTRY.source_values if v.id.startswith("sv:r2_")
    )  # fmt: skip
    lk = {(v.source_id, v.crop_id, v.quantity, v.minimum, v.maximum, v.stage, v.system, v.variety) for v in LK_SVS}
    assert not [k for k in lk if keys[k] > 1]


def test_frost_tolerance_min_is_a_registry_value_per_crop():
    assert Quantity.FROST_TOLERANCE_MIN in CLIMATE_QUANTITIES and Quantity.FROST_KILL_TEMPERATURE not in CLIMATE_QUANTITIES
    values = {v.crop_id: v for v in REGISTRY.registry_values if v.quantity is Quantity.FROST_TOLERANCE_MIN}
    assert {c: (v.minimum, v.maximum) for c, v in values.items()} == FROST
    for value in values.values():
        assert value.unit == "degC" and value.growing_method == "" and value.registry_version == "offline-9", value.id
        sv = SVS[value.source_value_ids[0]]
        assert sv.original_unit == "degF" and not sv.context and "ncsu" in SOURCES[sv.source_id].url, value.id


def test_frost_kill_temperature_is_information_only():
    kill = [v for v in LK_SVS if v.quantity is Quantity.FROST_KILL_TEMPERATURE]
    assert len(kill) == 5 and all(v.unit == "degC" for v in kill)
    assert not any(v.quantity is Quantity.FROST_KILL_TEMPERATURE for v in REGISTRY.registry_values)
    bean = next(v for v in kill if v.crop_id == "crop:phaseolus_vulgaris")
    assert (bean.minimum, bean.maximum) == (-3.5, -3.25) and ValueContext.EXPERIMENT_RESULT in bean.context


def test_crops_with_a_sourced_frost_limit_are_gated_by_it():
    glob = _glob()
    for crop_id, limit in FROST.items():
        needs = cc.crop_needs(glob, glob.get(Crop, crop_id))
        assert needs.frost_limit == limit and needs.frost_gate == limit, crop_id
        assert needs.tender is True and needs.frost_basis == "frost_tolerance_min" and needs.known(False), crop_id
        assert "frost" not in needs.unchecked(False) and "frost" not in needs.unchecked(True), crop_id
        gates = {g.code: g for g in cc._gates(needs, cc.StartWindow(date(2027, 1, 15), 40), cc.CLIMATE_DEFAULTS)}
        assert (gates["frost"].lenient, gates["frost"].strict, gates["frost"].days) == (*limit, 40), crop_id
    tomato = cc.crop_needs(glob, glob.get(Crop, "crop:solanum_lycopersicum"))  # a tender crop keeps the 0 degC gate
    assert tomato.frost_limit is None and tomato.frost_gate == (0.0, 0.0)
    coriander = cc.crop_needs(glob, glob.get(Crop, "crop:coriandrum_sativum"))  # no sourced limit: still "frost not checked"
    assert coriander.frost_gate is None and "frost" in coriander.unchecked(False)


def test_the_kill_temperature_never_changes_the_gate():
    glob = _glob()
    bean = cc.crop_needs(glob, glob.get(Crop, "crop:phaseolus_vulgaris"))
    assert bean.tender is True and bean.frost_limit is None and bean.frost_gate == (0.0, 0.0)  # frost sensitive: 0 degC, not -3.5
    needs = cc.CropNeeds("crop:x", tender=True, frost_limit=(-6.7, -3.9))
    assert cc._gates(needs, cc.StartWindow(date(2027, 1, 15), 10), cc.CLIMATE_DEFAULTS)[0].strict == -3.9
    assert cc.CropNeeds("crop:y", tender=False).frost_gate is None  # a hardy class alone carries no number


def test_traits_of_the_checked_sources():
    r3 = [(c.id, t) for c in REGISTRY.crops for t in c.traits if "NCSU: frost-sensitive" in t.note or t.source_id.startswith("source:r2_lk_src_")]
    sensitive = {c for c, t in r3 if t.kind is CropTraitKind.FROST_SENSITIVITY}
    assert sensitive == {
        "crop:ocimum_basilicum", "crop:solanum_lycopersicum", "crop:capsicum_annuum", "crop:cucumis_sativus", "crop:phaseolus_vulgaris",
        "crop:solanum_melongena", "crop:cucurbita_pepo", "crop:cucumis_melo",
    }  # fmt: skip
    peppermint = {(t.kind, t.value) for c, t in r3 if c == "crop:mentha_piperita"}
    assert (CropTraitKind.LIFE_CYCLE, "perennial") in peppermint and (CropTraitKind.GROWING_SYSTEM, "raft") in peppermint
    assert len(r3) == 12
