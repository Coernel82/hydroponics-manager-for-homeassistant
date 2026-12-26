"""Fixed test data for the registry checker (spec lines 423-428), as plain data.

Each case is a dict:

- ``id``, ``description``, ``variant`` (``with_group`` / ``without_group`` / ``with_context`` /
  ``without_context``), ``synthetic`` (True = abstract logic case that does not come from the spec);
- ``crops``, ``sources``, ``source_values``: dict forms of the model objects (``core/model/crops.py``);
- ``context``: None (nothing known beyond the values) or ``{"time_references": {value_id: reference}}``;
  when set, the test also hands the case's sources to the checker;
- ``schema_valid`` (default True): the case forms a structurally valid registry document;
- ``expected``: what the implemented checker must report. Per value id under ``values``:
  ``marks`` (exact set, optional), ``absent_marks`` (must not appear), ``notes`` (exact, optional),
  ``computed`` (interval per name, optional). ``confirmations``: list of
  ``{"value_ids": [...], "independent_count": n}``. ``basis_after_import``: value id -> basis string
  that must survive registry import (round trip through the loader).

Numbers of the real cases are the ones quoted in the spec research table. Synthetic cases use abstract
values (quantity ``other``, unit ``x``) so that no pH/EC/PPFD numbers are invented.
"""

from __future__ import annotations

from typing import Any

DLI_UNIT = "mol/m2/d"
PPFD_UNIT = "umol/m2/s"


def _crop(crop_id: str, scientific_name: str) -> dict[str, Any]:
    return {"id": crop_id, "name": scientific_name, "scientific_name": scientific_name}


def _source(source_id: str, name: str, origin: str | None = None, kind: str | None = None) -> dict[str, Any]:
    return {"id": source_id, "name": name, "origin_source_id": origin, "kind": kind}


def _sv(value_id: str, crop_id: str, quantity: str, minimum: float, maximum: float, unit: str, **extra: Any) -> dict[str, Any]:
    value: dict[str, Any] = {
        "id": value_id,
        "crop_id": crop_id,
        "quantity": quantity,
        "minimum": minimum,
        "maximum": maximum,
        "unit": unit,
        "original_minimum": minimum,
        "original_maximum": maximum,
        "original_unit": unit,
    }
    value.update(extra)
    return value


def _group(group_id: str) -> dict[str, Any]:
    return {"group_id": group_id, "context": "stated by the source as one programme", "lighting": "constant"}


# --- strawberry: PPFD 400-600, 14-16 h, DLI 17-25 ----------------------------------------------

_STRAWBERRY = "crop:fragaria_ananassa"
_SIMPLEHYDROPONIC = "src:simplehydroponic"


def _strawberry(group: bool) -> list[dict[str, Any]]:
    extra: dict[str, Any] = {"source_id": _SIMPLEHYDROPONIC}
    if group:
        extra["parameter_group"] = _group("strawberry_light_programme")
    return [
        _sv("sv:strawberry_ppfd", _STRAWBERRY, "ppfd", 400, 600, PPFD_UNIT, **extra),
        _sv("sv:strawberry_hours", _STRAWBERRY, "photoperiod", 14, 16, "h", **extra),
        _sv("sv:strawberry_dli", _STRAWBERRY, "dli", 17, 25, DLI_UNIT, **extra),
    ]


_STRAWBERRY_IDS = ("sv:strawberry_ppfd", "sv:strawberry_hours", "sv:strawberry_dli")

# --- asplenium: PPFD 20-40, 24 h, DLI 5-15 (test case only, not a crop) --------------------------

_ASPLENIUM = "crop:asplenium"
_PLANTLIGHTDB = "src:plantlightdb"


def _asplenium(group: bool) -> list[dict[str, Any]]:
    extra: dict[str, Any] = {"source_id": _PLANTLIGHTDB}
    if group:
        extra["parameter_group"] = _group("asplenium_light_programme")
    return [
        _sv("sv:asplenium_ppfd", _ASPLENIUM, "ppfd", 20, 40, PPFD_UNIT, **extra),
        _sv("sv:asplenium_hours", _ASPLENIUM, "photoperiod", 24, 24, "h", **extra),
        _sv("sv:asplenium_dli", _ASPLENIUM, "dli", 5, 15, DLI_UNIT, **extra),
    ]


_ASPLENIUM_IDS = ("sv:asplenium_ppfd", "sv:asplenium_hours", "sv:asplenium_dli")

# --- blueberry: 1536 vs 1095 days ----------------------------------------------------------------

_BLUEBERRY = "crop:vaccinium_corymbosum"
_TRULEAF = "src:truleaf"


def _blueberry() -> list[dict[str, Any]]:
    return [
        _sv("sv:blueberry_total_growth", _BLUEBERRY, "other", 1536, 1536, "d", source_id=_TRULEAF,
            note="total growth time as stated in the data record"),
        _sv("sv:blueberry_text", _BLUEBERRY, "other", 1095, 1095, "d", source_id=_TRULEAF,
            note="total growth time as stated in the running text"),
    ]


# --- broad bean (Ackerbohne), Borgmann table view vs filter view ---------------------------------

_BROAD_BEAN = "crop:vicia_faba"
_BORGMANN = "src:borgmann"


def _broad_bean(context: bool) -> list[dict[str, Any]]:
    extra: dict[str, Any] = {"source_id": _BORGMANN}
    ph_extra = dict(extra)
    ec_extra = dict(extra)
    if context:  # the same, explicitly stated conditions on both views
        common = {"growing_method": "hydroponic", "medium": "nutrient solution"}
        ph_extra.update(common, basis="ph_nutrient_solution")
        ec_extra.update(common, basis="ec_total")
    return [
        _sv("sv:bean_ph_table", _BROAD_BEAN, "ph", 6.0, 6.5, "pH", note="table view", **ph_extra),
        _sv("sv:bean_ph_filter", _BROAD_BEAN, "ph", 5.5, 6.5, "pH", note="filter view", **ph_extra),
        _sv("sv:bean_ec_table", _BROAD_BEAN, "ec", 1.8, 2.2, "mS/cm", note="table view", **ec_extra),
        _sv("sv:bean_ec_filter", _BROAD_BEAN, "ec", 1.5, 2.0, "mS/cm", note="filter view", **ec_extra),
    ]


_BROAD_BEAN_IDS = ("sv:bean_ph_table", "sv:bean_ph_filter", "sv:bean_ec_table", "sv:bean_ec_filter")

# --- Cornell lettuce: EC is an addition to the source water --------------------------------------

_LETTUCE = "crop:lactuca_sativa"
_CORNELL = "src:cornell_cea"


def _cornell() -> list[dict[str, Any]]:
    common: dict[str, Any] = {
        "source_id": _CORNELL,
        "growing_method": "hydroponic",
        "medium": "nutrient solution",
        "evidence_level": "university_extension",
        "validation_marks": ["taken_over"],
    }
    return [
        _sv("sv:cornell_lettuce_ec", _LETTUCE, "ec", 1.15, 1.25, "mS/cm",
            basis="ec_addition_to_source_water", note="in addition to the EC of the source water", **common),
        _sv("sv:cornell_lettuce_ph", _LETTUCE, "ph", 5.6, 6.0, "pH", basis="ph_nutrient_solution", **common),
        _sv("sv:cornell_lettuce_dli", _LETTUCE, "dli", 17, 17, DLI_UNIT, **common),
    ]


def _case(case_id: str, description: str, variant: str, **rest: Any) -> dict[str, Any]:
    return {
        "id": case_id,
        "description": description,
        "variant": variant,
        "synthetic": False,
        "context": None,
        "schema_valid": True,
        **rest,
    }


_CROPS_STRAWBERRY = [_crop(_STRAWBERRY, "Fragaria x ananassa")]
_SOURCES_STRAWBERRY = [_source(_SIMPLEHYDROPONIC, "SimpleHydroponic", kind="vendor")]
_CROPS_ASPLENIUM = [_crop(_ASPLENIUM, "Asplenium")]
_SOURCES_ASPLENIUM = [_source(_PLANTLIGHTDB, "Plant Light Database")]
_CROPS_BLUEBERRY = [_crop(_BLUEBERRY, "Vaccinium corymbosum")]
_SOURCES_BLUEBERRY = [_source(_TRULEAF, "Truleaf", kind="vendor")]
_CROPS_BEAN = [_crop(_BROAD_BEAN, "Vicia faba")]
_SOURCES_BEAN = [_source(_BORGMANN, "Borgmann")]
_CROPS_LETTUCE = [_crop(_LETTUCE, "Lactuca sativa")]
_SOURCES_LETTUCE = [_source(_CORNELL, "Cornell CEA", kind="university")]

_NOT_CHECKABLE = {"marks": ["not_conclusively_checkable"], "notes": []}

CASES: list[dict[str, Any]] = [
    # --- strawberry -----------------------------------------------------------------------------
    _case(
        "strawberry_with_group",
        "PPFD 400-600, 14-16 h, DLI 17-25 stated as one programme: computed DLI 20.16-34.56, stated range not fully "
        "inside -> note 'combinations restricted' (not an error of the single values, not contradictory: they overlap)",
        "with_group",
        crops=_CROPS_STRAWBERRY,
        sources=_SOURCES_STRAWBERRY,
        source_values=_strawberry(group=True),
        expected={
            "values": {
                **{
                    value_id: {"marks": [], "notes": ["combinations_restricted"]}
                    for value_id in _STRAWBERRY_IDS
                },
                "sv:strawberry_dli": {
                    "marks": [],
                    "notes": ["combinations_restricted"],
                    "computed": {"dli": (20.16, 34.56)},
                },
            }
        },
    ),
    _case(
        "strawberry_without_group",
        "Same values without a stated parameter group: no programme is constructed from independent ranges",
        "without_group",
        crops=_CROPS_STRAWBERRY,
        sources=_SOURCES_STRAWBERRY,
        source_values=_strawberry(group=False),
        expected={"values": {value_id: dict(_NOT_CHECKABLE) for value_id in _STRAWBERRY_IDS}},
    ),
    # --- asplenium ------------------------------------------------------------------------------
    _case(
        "asplenium_with_group",
        "PPFD 20-40, 24 h, DLI 5-15 as one programme: computed DLI 1.728-3.456, no overlap -> contradictory. "
        "Test case only, not a crop",
        "with_group",
        crops=_CROPS_ASPLENIUM,
        sources=_SOURCES_ASPLENIUM,
        source_values=_asplenium(group=True),
        expected={
            "values": {
                **{value_id: {"marks": ["contradictory"]} for value_id in _ASPLENIUM_IDS},
                "sv:asplenium_dli": {"marks": ["contradictory"], "computed": {"dli": (1.728, 3.456)}},
            }
        },
    ),
    _case(
        "asplenium_without_group",
        "Same values without a stated parameter group -> not conclusively checkable",
        "without_group",
        crops=_CROPS_ASPLENIUM,
        sources=_SOURCES_ASPLENIUM,
        source_values=_asplenium(group=False),
        expected={"values": {value_id: dict(_NOT_CHECKABLE) for value_id in _ASPLENIUM_IDS}},
    ),
    # --- blueberry ------------------------------------------------------------------------------
    _case(
        "blueberry_without_context",
        "1536 vs 1095 days, time reference unclear -> not conclusively checkable",
        "without_context",
        crops=_CROPS_BLUEBERRY,
        sources=_SOURCES_BLUEBERRY,
        source_values=_blueberry(),
        expected={
            "values": {
                "sv:blueberry_total_growth": dict(_NOT_CHECKABLE),
                "sv:blueberry_text": dict(_NOT_CHECKABLE),
            }
        },
    ),
    _case(
        "blueberry_with_context",
        "Time references stated and different (sowing vs transplanting): the difference is explained by context "
        "-> deviating, never contradictory",
        "with_context",
        crops=_CROPS_BLUEBERRY,
        sources=_SOURCES_BLUEBERRY,
        source_values=_blueberry(),
        context={"time_references": {"sv:blueberry_total_growth": "sowing", "sv:blueberry_text": "transplanting"}},
        expected={
            "values": {
                "sv:blueberry_total_growth": {"marks": ["deviating"]},
                "sv:blueberry_text": {"marks": ["deviating"]},
            }
        },
    ),
    # --- broad bean -----------------------------------------------------------------------------
    _case(
        "broad_bean_without_context",
        "Borgmann table vs filter view, different values, no context stated -> deviating (not contradictory)",
        "without_context",
        crops=_CROPS_BEAN,
        sources=_SOURCES_BEAN,
        source_values=_broad_bean(context=False),
        expected={
            "values": {value_id: {"marks": ["deviating"], "absent_marks": ["contradictory"]} for value_id in _BROAD_BEAN_IDS}
        },
    ),
    _case(
        "broad_bean_with_context",
        "Same values with identical stated conditions (method, medium, basis): the ranges overlap, which is neither "
        "equal nor incompatible -> still deviating, not contradictory",
        "with_context",
        crops=_CROPS_BEAN,
        sources=_SOURCES_BEAN,
        source_values=_broad_bean(context=True),
        context={"time_references": {}},
        expected={
            "values": {value_id: {"marks": ["deviating"], "absent_marks": ["contradictory"]} for value_id in _BROAD_BEAN_IDS}
        },
    ),
    # --- Cornell lettuce: EC basis must survive the import ----------------------------------------
    _case(
        "cornell_lettuce_without_context",
        "EC 1.15-1.25 mS/cm 'in addition to source water' must be kept after import and must not be flagged",
        "without_context",
        crops=_CROPS_LETTUCE,
        sources=_SOURCES_LETTUCE,
        source_values=_cornell(),
        expected={
            "values": {"sv:cornell_lettuce_ec": {"absent_marks": ["contradictory", "deviating"]}},
            "basis_after_import": {"sv:cornell_lettuce_ec": "ec_addition_to_source_water"},
        },
    ),
    {
        **_case(
            "cornell_lettuce_with_context",
            "A second value with another EC basis (total) must not be compared with the addition value: "
            "different context -> deviating, never contradictory. SYNTHETIC second value (abstract numbers)",
            "with_context",
            crops=_CROPS_LETTUCE,
            sources=[*_SOURCES_LETTUCE, _source("src:other_vendor", "Other vendor", kind="vendor")],
            source_values=[
                *_cornell(),
                _sv("sv:synthetic_lettuce_ec_total", _LETTUCE, "ec", 8, 9, "mS/cm", basis="ec_total",
                    growing_method="hydroponic", medium="nutrient solution", source_id="src:other_vendor"),
            ],
            context={"time_references": {}},
            expected={
                "values": {
                    "sv:cornell_lettuce_ec": {"marks": ["deviating"], "absent_marks": ["contradictory"]},
                    "sv:synthetic_lettuce_ec_total": {"marks": ["deviating"], "absent_marks": ["contradictory"]},
                },
                "basis_after_import": {
                    "sv:cornell_lettuce_ec": "ec_addition_to_source_water",
                    "sv:synthetic_lettuce_ec_total": "ec_total",
                },
            },
        ),
        "synthetic": True,
    },
    # --- synthetic logic cases (abstract values) --------------------------------------------------
    {
        **_case(
            "synthetic_comparable_context_disjoint",
            "Identical stated context, disjoint ranges -> contradictory (the only way a source comparison yields it)",
            "with_context",
            crops=[_crop("crop:synthetic", "Synthetic crop")],
            sources=[_source("src:a", "Source A"), _source("src:b", "Source B")],
            source_values=[
                _sv("sv:syn_a", "crop:synthetic", "other", 1, 2, "x", source_id="src:a", growing_method="m", medium="m",
                    basis="ec_total"),
                _sv("sv:syn_b", "crop:synthetic", "other", 3, 4, "x", source_id="src:b", growing_method="m", medium="m",
                    basis="ec_total"),
            ],
            context={"time_references": {}},
            expected={"values": {"sv:syn_a": {"marks": ["contradictory"]}, "sv:syn_b": {"marks": ["contradictory"]}}},
        ),
        "synthetic": True,
    },
    {
        **_case(
            "synthetic_consistent_group",
            "Constant PPFD 200 x 10 h x 0.0036 = 7.2: a stated DLI of exactly 7.2 lies inside -> computationally consistent",
            "with_group",
            crops=[_crop("crop:synthetic", "Synthetic crop")],
            sources=[_source("src:a", "Source A")],
            source_values=[
                _sv("sv:syn_ppfd", "crop:synthetic", "ppfd", 200, 200, PPFD_UNIT, source_id="src:a",
                    parameter_group=_group("g")),
                _sv("sv:syn_hours", "crop:synthetic", "photoperiod", 10, 10, "h", source_id="src:a",
                    parameter_group=_group("g")),
                _sv("sv:syn_dli", "crop:synthetic", "dli", 7.2, 7.2, DLI_UNIT, source_id="src:a",
                    parameter_group=_group("g")),
            ],
            expected={
                "values": {
                    "sv:syn_ppfd": {"marks": ["computationally_consistent"], "notes": []},
                    "sv:syn_hours": {"marks": ["computationally_consistent"], "notes": []},
                    "sv:syn_dli": {"marks": ["computationally_consistent"], "notes": [], "computed": {"dli": (7.2, 7.2)}},
                }
            },
        ),
        "synthetic": True,
    },
    {
        **_case(
            "synthetic_range_inverted_unit_missing",
            "Minimum above maximum and a missing unit are reported as notes",
            "without_context",
            crops=[_crop("crop:synthetic", "Synthetic crop")],
            sources=[_source("src:a", "Source A")],
            source_values=[
                _sv("sv:syn_inverted", "crop:synthetic", "other", 5, 2, "x", source_id="src:a"),
                _sv("sv:syn_no_unit", "crop:synthetic", "other", 1, 2, "", source_id="src:a"),
            ],
            schema_valid=False,
            expected={
                "values": {
                    "sv:syn_inverted": {"notes": ["range_min_greater_than_max"]},
                    "sv:syn_no_unit": {"notes": ["unit_unknown"]},
                },
                "schema_problem_codes": ["range_min_greater_than_max"],
            },
        ),
        "synthetic": True,
    },
    {
        **_case(
            "synthetic_independence_shared_origin",
            "Two sources with the same origin (like Rovynel and Oklahoma State) confirm each other once, not twice",
            "with_context",
            crops=[_crop("crop:synthetic", "Synthetic crop")],
            sources=[
                _source("src:origin", "Origin"),
                _source("src:copy", "Copy of origin", origin="src:origin"),
                _source("src:independent", "Independent"),
            ],
            source_values=[
                _sv("sv:syn_origin", "crop:synthetic", "other", 1, 2, "x", source_id="src:origin"),
                _sv("sv:syn_copy", "crop:synthetic", "other", 1, 2, "x", source_id="src:copy"),
            ],
            context={"time_references": {}},
            expected={"confirmations": [{"value_ids": ["sv:syn_origin", "sv:syn_copy"], "independent_count": 1}]},
        ),
        "synthetic": True,
    },
    {
        **_case(
            "synthetic_independence_distinct_origins",
            "Two sources with different origins and equal ranges confirm each other twice",
            "with_context",
            crops=[_crop("crop:synthetic", "Synthetic crop")],
            sources=[_source("src:a", "A"), _source("src:b", "B")],
            source_values=[
                _sv("sv:syn_a", "crop:synthetic", "other", 1, 2, "x", source_id="src:a"),
                _sv("sv:syn_b", "crop:synthetic", "other", 1, 2, "x", source_id="src:b"),
            ],
            context={"time_references": {}},
            expected={"confirmations": [{"value_ids": ["sv:syn_a", "sv:syn_b"], "independent_count": 2}]},
        ),
        "synthetic": True,
    },
]
