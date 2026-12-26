"""Import the verified ChatGPT research into the offline registry (stages R2, R3 and R4).

Run with the HA venv (PyYAML): ``.venv\\Scripts\\python.exe tools\\import_research.py [--check]``. It reads the seven files
``docs/research/incoming/hm_research_<GROUP>.yaml`` with their ``*.verdicts.json`` (list of ``{source_id, value_index,
verdict, note}``; ``value_index`` = position in ``values``) and writes ``core/registry/offline/registry.json`` (registry
``offline-10``: registry values that only the five groups of stage R2 formed or widened keep ``offline-8``; those the group
LUECKEN of stage R3 formed or widened say ``offline-9``, those the group TOLERANZ of stage R4 formed or widened ``offline-10``).
``--check`` only prints what it would import. A later run (more
verdicts, another group) starts from the registry before R2: ``--base FILE`` names it (``git show 5bebd7f^:custom_components/
hydroponics_manager/core/registry/offline/registry.json > base.json``, identical to the file at 2454476); the R2/R3 records
(ids with ``r2``) are rebuilt from it. Without ``--base`` the current file is the base, which works only while no registry
value has been widened by R2 (the tool refuses otherwise). Ids of imported source values are ``sv:r2_<prefix><index>_...``
(the marker ``r2`` stays for all groups; prefix ``lk`` = LUECKEN, ``tz`` = TOLERANZ).

Group TOLERANZ (stage R4) also has ``rules`` (mixing rules for A/B concentrates) and ``equipment`` (collector certificates): they are
not plant registry data. The tool writes the verified ones to ``core/presets/mixing_rules.json`` and
``core/presets/collector_certificates.json`` (loaders: ``core/mixing_rules.py``, ``core/presets/loader.py``). Rows with the crop
"general" are assigned to the crops the source names (``GENERAL_CROPS``) or held (``held_general``). Tolerance values
(``TOLERANCE_QUANTITIES``) of the basis soil extract (FAO ECe) are source values only (context soil culture): ECe is not the EC of a
nutrient solution.

Rules (owner's stage R2 brief):

1. Only values with the verdict ``verified`` are imported as source values (marks ``source_checked`` + ``taken_over``; the
   research's quote, place, comment and confidence and the verification note go into the note, its stage and system into
   ``stage`` / ``system``). ``mismatch``, ``not_checked`` and ``unreachable`` stay out (they stay in the incoming files for a
   later run). One exception the owner allowed: the cucumber DLI "30 or greater" is imported as a lower bound only
   (``maximum`` None, mark ``deviating``), it forms no registry value.
2. A value the verification (or the research itself) names an experiment setting or result, an observed condition,
   microgreens only, soil culture or a self-contradictory source gets that ``context``; such values never form a registry
   value. Registry values are formed only from values without a context, as the range spanning their sources (never an
   average), with a rationale; an existing registry value of the same key is widened to span the new sources (its own
   sources stay), except where ``KEEP_EXISTING`` says why not.
3. Sources are matched to the registry's sources by URL first; a value already in the registry (same source, crop,
   quantity and range) is not imported twice.
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from custom_components.hydroponics_manager.core.model.common import EvidenceLevel, ValidationMark  # noqa: E402
from custom_components.hydroponics_manager.core.model.crops import (  # noqa: E402
    NUTRIENT_QUANTITIES,
    TOLERANCE_QUANTITIES,
    Crop,
    CropGroup,
    CropTrait,
    CropTraitKind,
    CropVariety,
    HydroponicSuitability,
    ParameterGroup,
    Quantity,
    RegistryValue,
    Source,
    SourceKind,
    SourceValue,
    SystemRating,
    ValueBasis,
    ValueContext,
    ValueProvenance,
)
from custom_components.hydroponics_manager.core.registry.loader import OFFLINE_REGISTRY_PATH, load_registry_document  # noqa: E402
from custom_components.hydroponics_manager.core.serde import to_dict  # noqa: E402

VERSION = "offline-11"  # stage TC-R (groups TEMPERATUR2_*)
R2_VERSION = "offline-8"  # the registry values the five groups of stage R2 formed or widened
#: The release (and stage) that a registry value formed or widened by the source values of a group says; the groups of stage R2 say R2_VERSION.
VERSION_OF_PREFIX = {"lk": ("offline-9", "R3"), "tz": ("offline-10", "R4"), "tk": ("offline-11", "TC"), "tb": ("offline-11", "TC"), "tf": ("offline-11", "TC")}
CHECKED_ON = "2026-11-03"  # the spot check of the verdicts (stage R2)
CHECKED_ON_BY_GROUP = {"LUECKEN": "2026-11-04", "TOLERANZ": "2026-11-04", "TEMPERATUR2_KRAEUTER": "2026-11-20", "TEMPERATUR2_BLATT": "2026-11-20", "TEMPERATUR2_FRUCHT": "2026-11-20"}  # the verdicts of these groups were made a day later
INCOMING = ROOT / "docs" / "research" / "incoming"
GROUPS = ("FRUCHTGEMUESE", "BLATTGEMUESE", "KRAEUTER", "WURZEL_ZWIEBEL", "NEUE_KULTUREN", "LUECKEN", "TOLERANZ",
          "TEMPERATUR2_KRAEUTER", "TEMPERATUR2_BLATT", "TEMPERATUR2_FRUCHT")
PREFIX = {"FRUCHTGEMUESE": "fg", "BLATTGEMUESE": "bg", "KRAEUTER": "kr", "WURZEL_ZWIEBEL": "wz", "NEUE_KULTUREN": "nk",
          "LUECKEN": "lk", "TOLERANZ": "tz", "TEMPERATUR2_KRAEUTER": "tk", "TEMPERATUR2_BLATT": "tb", "TEMPERATUR2_FRUCHT": "tf"}

# --- crops --------------------------------------------------------------------------------------------------------------

CROP_IDS = {
    "Lactuca sativa": "crop:lactuca_sativa", "Ocimum basilicum": "crop:ocimum_basilicum",
    "Solanum lycopersicum": "crop:solanum_lycopersicum", "Fragaria × ananassa": "crop:fragaria_ananassa",
    "Allium cepa": "crop:allium_cepa", "Allium fistulosum": "crop:allium_fistulosum",
    "Allium schoenoprasum": "crop:allium_schoenoprasum", "Anethum graveolens": "crop:anethum_graveolens",
    "Beta vulgaris subsp. vulgaris": "crop:beta_vulgaris_vulgaris", "Brassica juncea": "crop:brassica_juncea",
    "Brassica oleracea var. sabellica": "crop:brassica_oleracea_sabellica",
    "Brassica rapa subsp. chinensis": "crop:brassica_rapa_chinensis", "Capsicum annuum": "crop:capsicum_annuum",
    "Capsicum chinense": "crop:capsicum_chinense", "Coriandrum sativum": "crop:coriandrum_sativum",
    "Cucumis sativus": "crop:cucumis_sativus", "Diplotaxis tenuifolia": "crop:diplotaxis_tenuifolia",
    "Eruca vesicaria subsp. sativa": "crop:eruca_vesicaria_sativa", "Fragaria vesca": "crop:fragaria_vesca",
    "Lepidium sativum": "crop:lepidium_sativum", "Melissa officinalis": "crop:melissa_officinalis",
    "Mentha × piperita": "crop:mentha_piperita", "Mentha spicata": "crop:mentha_spicata",
    "Origanum majorana": "crop:origanum_majorana", "Origanum vulgare": "crop:origanum_vulgare",
    "Petroselinum crispum": "crop:petroselinum_crispum", "Phaseolus vulgaris": "crop:phaseolus_vulgaris",
    "Raphanus sativus": "crop:raphanus_sativus", "Salvia officinalis": "crop:salvia_officinalis",
    "Salvia rosmarinus": "crop:salvia_rosmarinus", "Solanum melongena": "crop:solanum_melongena",
    "Spinacia oleracea": "crop:spinacia_oleracea", "Thymus vulgaris": "crop:thymus_vulgaris",
    "Valerianella locusta": "crop:valerianella_locusta",
    # stage TC-R (groups TEMPERATUR2_*): names as the research files spell them
    "Anthriscus cerefolium": "crop:anthriscus_cerefolium", "Apium graveolens var. dulce": "crop:apium_graveolens_dulce",
    "Brassica oleracea var. italica": "crop:brassica_oleracea_italica", "Cichorium endivia": "crop:cichorium_endivia",
    "Cucumis melo": "crop:cucumis_melo", "Cucurbita pepo": "crop:cucurbita_pepo", "Fragaria x ananassa": "crop:fragaria_ananassa",
    "Helianthus annuus": "crop:helianthus_annuus", "Ipomoea aquatica": "crop:ipomoea_aquatica", "Mentha x piperita": "crop:mentha_piperita",
    "Nasturtium officinale": "crop:nasturtium_officinale", "Pisum sativum": "crop:pisum_sativum", "Zingiber officinale": "crop:zingiber_officinale",
}  # fmt: skip

_WD = "Scientific name and common names: Wikidata {qid} (CC0), queried 2026-11-03 (labels and aliases){extra}. Group set by use (maintainer). "
_TAIL = "Technical values live in the source values and registry values of this release; the crop entry itself stays without numbers."
#: New crops of NEUE_KULTUREN: scientific name -> (id, English display name, group, German names, English names, note).
NEW_CROPS: dict[str, tuple[str, str, CropGroup, tuple[str, ...], tuple[str, ...], str]] = {
    "Cucurbita pepo": (
        "crop:cucurbita_pepo", "Zucchini", CropGroup.VEGETABLE, ("Zucchini", "Gartenkürbis"), ("zucchini", "field pumpkin"),
        _WD.format(qid="Q7229863", extra="; Wikidata labels the species only by its scientific name (German alias "
                   "'Gartenkürbis', English alias 'field pumpkin'); 'Zucchini' is the name of the research file and of the DLR "
                   "source title 'Zucchini (Cucurbita pepo L.)', the same word in English"),
    ),
    "Cucumis melo": (
        "crop:cucumis_melo", "Melon", CropGroup.FRUIT, ("Zuckermelone",), ("melon", "muskmelon"), _WD.format(qid="Q81602", extra=""),
    ),
    "Pisum sativum": (
        "crop:pisum_sativum", "Pea", CropGroup.VEGETABLE, ("Erbse", "Gartenerbse"), ("pea",),
        _WD.format(qid="Q25237", extra="") + "Sourced values cover pea shoots as microgreens and garden (soil) peas. ",
    ),
    "Brassica oleracea var. gongylodes": (
        "crop:brassica_oleracea_gongylodes", "Kohlrabi", CropGroup.VEGETABLE, ("Kohlrabi",), ("kohlrabi",),
        _WD.format(qid="Q147202", extra=""),
    ),
    "Brassica rapa var. nipposinica": (
        "crop:brassica_rapa_nipposinica", "Mizuna", CropGroup.VEGETABLE, ("Mizuna",), ("mizuna",),
        _WD.format(qid="Q1010571", extra="; German and English alias 'Mizuna'"),
    ),
    "Brassica rapa subsp. narinosa": (
        "crop:brassica_rapa_narinosa", "Tatsoi", CropGroup.VEGETABLE, ("Tatsoi",), ("tatsoi",),
        "Scientific name and common names: Wikidata Q50912335 (CC0) for the scientific name, queried 2026-11-03; it has no "
        "German or English common name, so 'Tatsoi' comes from the research file (also the name the LVG Heidelberg trial uses). "
        "Group set by use (maintainer). ",
    ),
    "Cichorium endivia": (
        "crop:cichorium_endivia", "Endive", CropGroup.VEGETABLE, ("Endivie",), ("endive",), _WD.format(qid="Q178547", extra=""),
    ),
    "Apium graveolens var. dulce": (
        "crop:apium_graveolens_dulce", "Celery", CropGroup.VEGETABLE, ("Bleichsellerie", "Staudensellerie", "Stangensellerie"),
        ("celery",), _WD.format(qid="Q1815126", extra=""),
    ),
    "Anthriscus cerefolium": (
        "crop:anthriscus_cerefolium", "Chervil", CropGroup.HERB, ("Echter Kerbel", "Kerbel"), ("garden chervil", "chervil"),
        _WD.format(qid="Q218462", extra=""),
    ),
    "Nasturtium officinale": (
        "crop:nasturtium_officinale", "Watercress", CropGroup.VEGETABLE, ("Echte Brunnenkresse", "Brunnenkresse"), ("watercress",),
        _WD.format(qid="Q150452", extra=""),
    ),
    "Physalis peruviana": (
        "crop:physalis_peruviana", "Cape gooseberry", CropGroup.FRUIT, ("Kapstachelbeere", "Andenbeere", "Physalis"),
        ("Cape gooseberry", "physalis"), _WD.format(qid="Q165227", extra=""),
    ),
    "Brassica oleracea var. italica": (
        "crop:brassica_oleracea_italica", "Broccoli", CropGroup.VEGETABLE, ("Brokkoli",), ("broccoli",),
        _WD.format(qid="Q47722", extra="") + "Added for microgreens: every sourced value holds for microgreens only (not for "
        "heads). ",
    ),
    "Helianthus annuus": (
        "crop:helianthus_annuus", "Sunflower", CropGroup.VEGETABLE, ("Sonnenblume",), ("common sunflower", "sunflower"),
        _WD.format(qid="Q171497", extra="") + "Added for microgreens: every sourced value holds for microgreens only. ",
    ),
    "Zingiber officinale": (
        "crop:zingiber_officinale", "Ginger", CropGroup.HERB, ("Ingwer",), ("ginger",), _WD.format(qid="Q35625", extra=""),
    ),
    "Ipomoea aquatica": (
        "crop:ipomoea_aquatica", "Water spinach", CropGroup.VEGETABLE, ("Wasserspinat",), ("water spinach", "kangkong"),
        _WD.format(qid="Q272754", extra="") + "No research value of it could be checked yet (source unreachable). ",
    ),
}  # fmt: skip
CROP_IDS.update({name: spec[0] for name, spec in NEW_CROPS.items()})
#: Fruiting crops: their vegetative-stage pH/EC is not the crop-wide target (stage-specific values stay source values).
FRUITING = {
    "crop:solanum_lycopersicum", "crop:capsicum_annuum", "crop:capsicum_chinense", "crop:cucumis_sativus", "crop:solanum_melongena",
    "crop:fragaria_ananassa", "crop:fragaria_vesca", "crop:phaseolus_vulgaris", "crop:cucurbita_pepo", "crop:cucumis_melo",
    "crop:physalis_peruviana", "crop:pisum_sativum",
}  # fmt: skip

# --- quantities and units -------------------------------------------------------------------------------------------------

QUANTITIES: dict[str, Quantity] = {
    "ec": Quantity.EC, "ph": Quantity.PH, "dli": Quantity.DLI, "ppfd": Quantity.PPFD, "photoperiod": Quantity.PHOTOPERIOD,
    "dark_period": Quantity.DARK_PERIOD, "humidity": Quantity.HUMIDITY, "vpd": Quantity.VPD,
    "air_temperature_min_growth": Quantity.AIR_TEMPERATURE_MIN_GROWTH, "air_temperature_optimum": Quantity.AIR_TEMPERATURE_OPTIMUM, "day_temperature_optimum": Quantity.DAY_TEMPERATURE_OPTIMUM,
    "night_temperature_optimum": Quantity.NIGHT_TEMPERATURE_OPTIMUM, "plant_out_night_min": Quantity.PLANT_OUT_NIGHT_MIN,
    "heat_stress_max": Quantity.HEAT_STRESS_MAX, "germination_temperature_min": Quantity.GERMINATION_TEMPERATURE_MIN,
    "germination_temperature_optimum": Quantity.GERMINATION_TEMPERATURE_OPTIMUM,
    "root_zone_temperature_min": Quantity.ROOT_ZONE_TEMPERATURE_MIN,
    "root_zone_temperature_optimum": Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM,
    "root_zone_temperature_max": Quantity.ROOT_ZONE_TEMPERATURE_MAX, "germination_days": Quantity.GERMINATION_DAYS,
    "propagation_duration": Quantity.PROPAGATION_DURATION, "transplant_to_harvest": Quantity.TRANSPLANT_TO_HARVEST,
    "harvest_begin_day": Quantity.HARVEST_BEGIN_DAY, "harvest_duration": Quantity.HARVEST_DURATION,
    "total_growth_days": Quantity.TOTAL_GROWTH_DAYS, "regrowth_interval": Quantity.REGROWTH_INTERVAL,
    "succession_interval": Quantity.SUCCESSION_INTERVAL, "productive_years": Quantity.PRODUCTIVE_YEARS,
    "plant_spacing": Quantity.PLANT_SPACING, "plants_per_m2": Quantity.PLANTS_PER_M2, "plants_per_slot": Quantity.PLANTS_PER_SLOT,
    "seeds_per_cell": Quantity.SEEDS_PER_CELL, "plant_height": Quantity.PLANT_HEIGHT, "yield_per_plant": Quantity.YIELD_PER_PLANT,
    "yield_per_area": Quantity.YIELD_PER_AREA, "piece_weight": Quantity.PIECE_WEIGHT,
    "harvest_months_field": Quantity.HARVEST_MONTHS, "harvest_months_greenhouse": Quantity.HARVEST_MONTHS,
    "per_capita_consumption": Quantity.PER_CAPITA_CONSUMPTION, "frost_tolerance_min": Quantity.FROST_TOLERANCE_MIN,
    "frost_kill_temperature": Quantity.FROST_KILL_TEMPERATURE,
    **{q.value: q for q in TOLERANCE_QUANTITIES},
    **{q.value: q for q in NUTRIENT_QUANTITIES},  # the research writes nutrient_N, nutrient_Ca ...: looked up in lower case
}  # fmt: skip
UNITS: dict[Quantity, str] = {Quantity.EC: "mS/cm", Quantity.PH: "pH", Quantity.DLI: "mol/m2/d", Quantity.PPFD: "umol/m2/s",
    Quantity.PHOTOPERIOD: "h", Quantity.DARK_PERIOD: "h", Quantity.HUMIDITY: "%", Quantity.VPD: "kPa",
    Quantity.PLANT_SPACING: "m", Quantity.PLANT_HEIGHT: "m", Quantity.PLANTS_PER_M2: "plants/m2", Quantity.PLANTS_PER_SLOT: "plants",
    Quantity.SEEDS_PER_CELL: "seeds", Quantity.YIELD_PER_PLANT: "kg", Quantity.PIECE_WEIGHT: "kg", Quantity.YIELD_PER_AREA: "kg/m2",
    Quantity.HARVEST_MONTHS: "month", Quantity.PER_CAPITA_CONSUMPTION: "kg/person/week", Quantity.PRODUCTIVE_YEARS: "a",
    Quantity.OTHER: "m",
    Quantity.EC_THRESHOLD: "mS/cm", Quantity.EC_DAMAGE: "mS/cm", Quantity.EC_SLOPE: "%/(mS/cm)", Quantity.PH_TOLERANCE_MIN: "pH",
    Quantity.PH_TOLERANCE_MAX: "pH", Quantity.NH4_SHARE_MAX: "%",
    **{q: "mg/L" for q in NUTRIENT_QUANTITIES},
    **{q: "mg/L" for q in TOLERANCE_QUANTITIES if q.value.endswith("_max") and q.value.startswith("nutrient_")}}  # fmt: skip
TEMPERATURES = {
    Quantity.AIR_TEMPERATURE_MIN_GROWTH, Quantity.AIR_TEMPERATURE_OPTIMUM, Quantity.DAY_TEMPERATURE_OPTIMUM, Quantity.NIGHT_TEMPERATURE_OPTIMUM,
    Quantity.PLANT_OUT_NIGHT_MIN, Quantity.HEAT_STRESS_MAX, Quantity.GERMINATION_TEMPERATURE_MIN,
    Quantity.GERMINATION_TEMPERATURE_OPTIMUM, Quantity.ROOT_ZONE_TEMPERATURE_MIN, Quantity.ROOT_ZONE_TEMPERATURE_OPTIMUM,
    Quantity.ROOT_ZONE_TEMPERATURE_MAX, Quantity.FROST_TOLERANCE_MIN, Quantity.FROST_KILL_TEMPERATURE,
}  # fmt: skip
DAYS = {Quantity.GERMINATION_DAYS, Quantity.PROPAGATION_DURATION, Quantity.TRANSPLANT_TO_HARVEST, Quantity.HARVEST_BEGIN_DAY,
        Quantity.HARVEST_DURATION, Quantity.TOTAL_GROWTH_DAYS, Quantity.REGROWTH_INTERVAL, Quantity.SUCCESSION_INTERVAL}  # fmt: skip
#: Original units of the research files -> the registry's ASCII spelling.
ORIGINAL_UNITS = {
    "°C": "degC", "°F": "degF", "mS/cm": "mS/cm", "dS/m": "dS/m", "µS/cm": "uS/cm", "mS": "mS (as printed)", "pH": "pH",
    "ppm": "ppm", "ppm mg/L": "ppm", "mg/L": "mg/L", "mM": "mmol/L", "µM": "umol/L", "meq/L NO3−": "meq/L nitrate",
    "mol/m²/d": "mol/m2/d", "µmol/m²/s": "umol/m2/s", "h": "h", "% rF": "%", "Tage": "d", "Wochen": "weeks", "Monat": "month",
    "Monate": "month", "Jahre": "a", "m": "m", "cm": "cm", "inch": "in", "ft": "ft", "g": "g", "kg": "kg", "lb/Pflanze": "lb",
    "g/m²": "g/m2", "kg/m²": "kg/m2", "t/ha": "t/ha", "Pflanzen/m²": "plants/m2", "m × m": "m x m (spacing)",
    "Pflanzen/Pflanzplatz": "plants", "Samen/Zelle": "seeds", "Samen/Topf": "seeds", "Samen/Netztopf": "seeds", "Korn/EPT": "seeds",
    "kg/Person/Jahr": "kg/person/year", "% per dS/m": "%/(dS/m)", "% je mS/cm": "%/(mS/cm)", "% RH": "%",
}  # fmt: skip
STAGE_KEYS = {"seedling": "transplant_production", "vegetative": "vegetative", "flowering_fruiting": "flowering_fruiting",
              "planting_out": "planting_out", "whole_crop": "", None: ""}  # fmt: skip

# --- classification (from the verification notes; see the module docstring) ---------------------------------------------

E_SET, E_RES, OBS = ValueContext.EXPERIMENT_SETTING, ValueContext.EXPERIMENT_RESULT, ValueContext.OBSERVED_CONDITION
MICRO, SOIL, INCONS = ValueContext.MICROGREENS, ValueContext.SOIL_CULTURE, ValueContext.SOURCE_INCONSISTENT


def _r(first: int, last: int) -> range:
    return range(first, last + 1)


CONTEXT: dict[str, list[tuple[range | tuple[int, ...], tuple[ValueContext, ...]]]] = {
    "FRUCHTGEMUESE": [((177, 178), (OBS,)), (_r(179, 181), (E_RES,))],  # Illinois observation planting, no optimum
    "BLATTGEMUESE": [
        ((70,), (INCONS,)), ((71,), (INCONS,)), ((73,), (INCONS,)),  # Cornell spinach: water temperature and harvest day
        ((80, 81, 86), (E_SET,)), (_r(82, 85), (E_RES,)),  # mustard light trial: Hoagland settings, best tested light
        (_r(87, 101), (MICRO, E_SET)),  # mustard microgreens trial
        (_r(110, 127), (E_SET,)),  # Frontiers dosing framework (kale, pak choi): trial recipe and light
        ((128, 129), (E_RES,)), (_r(130, 132), (E_SET,)),  # pak choi EC trial
        (_r(135, 140), (E_SET,)), (_r(141, 143), (E_RES,)),  # wild rocket plasma trial
        (_r(154, 156), (OBS,)), (_r(157, 158), (E_RES,)),  # rocket floating trial: observed ranges, cycle lengths
        ((163, 164), (E_SET,)), (_r(165, 168), (E_RES,)),  # cress salinity trial
    ],
    "KRAEUTER": [
        (_r(59, 72), (E_SET,)), ((73, 74), (E_RES,)),  # Currey/Litvin
        (_r(101, 105), (E_RES,)),  # Givens: DWC solution temperature
        (_r(106, 110), (E_SET,)),  # Chrysargyris
        (_r(114, 130), (E_SET,)), ((131, 132), (OBS,)), ((133, 134), (E_SET,)),  # Ciriello
    ],
    "WURZEL_ZWIEBEL": [((26, 27, 28, 29), (E_SET,)), ((30,), (E_RES,)), (_r(31, 37), (E_SET,))],  # Takei radish trial
    "NEUE_KULTUREN": [
        (_r(30, 39), (E_RES,)),  # LVG melon trial
        (_r(40, 44), (SOIL,)),  # USU and MSU garden peas
        (_r(76, 83), (E_RES, SOIL)), ((84, 85), (E_SET, SOIL)),  # LVG Asian salads, cold foil house in soil
        (_r(86, 89), (SOIL,)),  # endive, field soil culture
        (_r(122, 127), (E_SET,)), ((128,), (OBS,)), (_r(129, 131), (E_SET,)),  # Phong watercress trial
        ((138, 139), (E_RES,)),  # Kratky watercress ratoon results
        (_r(141, 158), (MICRO,)),  # USU microgreens
        (_r(159, 162), (E_SET,)), (_r(163, 169), (E_RES,)), ((170,), (E_RES, INCONS)),  # LWG ginger trial
    ],
    # Stage R3, from the verification notes of 2026-11-04 (index = position in ``values`` of the LUECKEN file)
    "LUECKEN": [
        ((29,), (E_RES, E_SET)),  # bean seedlings: 50 % died in a growth-chamber experiment
        ((33,), (E_RES,)),  # peppermint EC 1.4: the authors' conclusion of a hydroponic experiment
        ((34,), (E_SET,)), ((35,), (OBS, E_SET)), ((36, 37), (OBS,)),  # floating peppermint trial: control EC, harvest-day EC, pH course
        (_r(38, 50), (E_SET,)), ((51,), (OBS,)),  # trial base solution; observed greenhouse humidity
        (_r(52, 54), (E_SET,)),  # trial density, rooting weeks and cultivation days of the same trial (53 carries no mark of its own)
        ((56, 57), (E_RES,)),  # control fresh weight and height ("observed, control")
        ((73,), (OBS,)), ((74, 75), (E_SET,)),  # LED peppermint: natural DLI of the stock plants, growth-room photoperiod
        ((120, 122), (SOIL,)),  # soil pH of the field
        (_r(130, 132), (E_SET,)), ((158,), (E_SET,)),  # trial design densities (FiBL, LVG endive plots)
        (_r(138, 152), (E_SET,)),  # reduced-potassium chard trial, control treatment K200
        ((153, 154), (E_RES,)),  # its fresh weights (observed)
        ((159,), (OBS,)), (_r(160, 162), (E_RES,)),  # endive trial: harvest dates, single cultivars' head weights
        ((173,), (E_RES,)), (_r(174, 176), (E_SET,)),  # radish plant factory: fastest growth at 150, 24 h irradiation
        (_r(177, 182), (MICRO, E_SET)), ((210,), (MICRO, OBS)),  # Cornell mizuna microgreens
    ],
    # Stage R4, from the verification notes of 2026-11-04 (index = position in ``values`` of the TOLERANZ file)
    "TOLERANZ": [
        (_r(0, 31), (SOIL,)),  # FAO ECe table: soil saturation extract, observed field and pot yield data (not a solution EC)
        ((35,), (E_RES, OBS)),  # romaine lettuce ebb-and-flow trial: a tested level, "not a threshold"
        ((39,), (E_SET,)), (_r(53, 58), (E_SET,)),  # pH and base solution of the Frontiers lettuce and endive trials
    ],
}
#: Rows of the research file with the crop "general" -> the crops the source itself names (stage R4). A row that is not listed is held
#: (``held_general``): no crop of the registry is the source's subject, and a crop would be invented.
_FRUITING_THREE = ("crop:solanum_lycopersicum", "crop:capsicum_annuum", "crop:cucumis_sativus")  # W 844-C: tomatoes, peppers and cucumbers
GENERAL_CROPS: dict[tuple[str, int], tuple[tuple[str, ...], str]] = {
    ("TOLERANZ", 38): (_FRUITING_THREE, "The source states it for fruiting crops and is titled 'Tomatoes, Peppers and Cucumbers': assigned to those three crops."),
    ("TOLERANZ", 40): (_FRUITING_THREE, "The source states it for most fruiting crops and is titled 'Tomatoes, Peppers and Cucumbers': assigned to those three crops."),
    ("TOLERANZ", 39): (("crop:lactuca_sativa",), "The trial grew romaine lettuce (and endive): assigned to lettuce."),
    **{("TOLERANZ", i): (("crop:lactuca_sativa",), "The source is the Cornell hydroponic lettuce handbook (recipe) or a romaine lettuce trial: assigned to lettuce.")
       for i in range(41, 59)},
}  # fmt: skip
#: Tolerance quantities of an EC basis and of a pH basis (their ``basis`` decides whether they may form a limit).
_EC_TOLERANCE = (Quantity.EC_THRESHOLD, Quantity.EC_SLOPE, Quantity.EC_DAMAGE)
_PH_TOLERANCE = (Quantity.PH_TOLERANCE_MIN, Quantity.PH_TOLERANCE_MAX)

#: Values imported as source values that form no registry value although they have no context (reason in the note).
SOURCE_ONLY: dict[tuple[str, int], str] = {
    ("FRUCHTGEMUESE", 135): "one or two plants per 5 to 8 gal container, not a statement per planting slot",
    ("FRUCHTGEMUESE", 151): "a lower bound ('30 or greater', no unit printed): imported as a minimum only",
    ("FRUCHTGEMUESE", 153): "the period of the source's yield example, not a harvest duration",
    ("FRUCHTGEMUESE", 182): "contradicts the BLE figure for the same marketing year that the registry already uses (27.6 kg)",
    ("FRUCHTGEMUESE", 219): "root environment (slab) EC, not the EC of the solution fed",
    ("FRUCHTGEMUESE", 220): "root environment (slab) pH, not the pH of the solution fed",
    ("BLATTGEMUESE", 72): "the protocol's days until floating, not days to emergence",
    ("BLATTGEMUESE", 181): "stated for the variety 'Verte de Cambrai' only (no variety record)",
    ("NEUE_KULTUREN", 102): "the shortest time the source names ('as short as 6 weeks'), not a typical one",
    ("FRUCHTGEMUESE", 176): "a desired fruit size for the market, not the average piece weight",
    # stage R3
    ("LUECKEN", 31): "reduced fruiting above 30 degC in a greenhouse, stated as an effect, not a damage threshold",
    ("LUECKEN", 61): "a hardening temperature after rooting (practice recommendation), not a physiological optimum",
    ("LUECKEN", 62): "a hardening temperature after rooting (practice recommendation), not a physiological optimum",
    ("LUECKEN", 135): "a recommended upper limit for the culture, not a damage threshold",
    ("LUECKEN", 136): "the note leaves open which side of the 60 x 50 cm planting distance is the spacing in the row",
    **{("LUECKEN", i): "the row of the source table is paired by column order (scrambled PDF text layer); days depend on the stated germination temperature, so no registry value"
       for i in (87, 88, 89, 90, 91, 92, 93, 94, 95, 96)},
    **{("LUECKEN", i): "the row of the source table is paired by column order (scrambled PDF text layer)" for i in (97, 98, 99, 100, 101, 102, 103, 104, 105)},
    **{("LUECKEN", i): "the crop-to-value pairing of the source table is inferred from row order (scrambled PDF text layer)" for i in (155, 156, 157)},
}
#: Values whose research quantity is not the registry quantity (row spacing is not the spacing in the row).
ROW_SPACING = {("FRUCHTGEMUESE", 175), ("FRUCHTGEMUESE", 187), ("LUECKEN", 64)}
#: The lower-bound exception of rule 1 (verdict ``mismatch``).
LOWER_BOUND = {("FRUCHTGEMUESE", 151)}
#: Verified values the source states as a minimum ("at least"): imported with an open maximum.
MINIMUM_ONLY = {("FRUCHTGEMUESE", 134)}
#: Quantities whose registry values stay source values in this registry (precedent of stage R-int: too context dependent).
NO_REGISTRY = {Quantity.YIELD_PER_AREA, Quantity.PLANT_HEIGHT, Quantity.SEEDS_PER_CELL, Quantity.OTHER,
               Quantity.FROST_KILL_TEMPERATURE}  # the kill temperature is information only (never a switching point)
#: Owner decisions for a growth minimum whose checked sources differ (a threshold is never a range): crop id -> the value taken.
OWNER_MIN_GROWTH = {"crop:brassica_oleracea_italica": 4.4, "crop:cucumis_melo": 15.6}  # broccoli: 3 (EcoCrop) and 4.4 (Utah); melon: 9 and 15.6; owner 2026-11-20: the higher value
#: Registry quantities whose existing value is not widened: quantity -> (reason, mark the new value ``deviating``).
KEEP_EXISTING = {
    # a single threshold (``test_stage_w3f1``), never a midpoint of a range
    Quantity.AIR_TEMPERATURE_MIN_GROWTH: ("a single threshold, the registry keeps its own value", True),
    # the registry holds the BLE statistic of the newest marketing year; the research pages round the same figure
    Quantity.PER_CAPITA_CONSUMPTION: ("the registry keeps the unrounded BLE figure; this page states it rounded", False),
    # a whole number of harvest years: 'ein oder meist zwei Jahre' (commercial field) agrees with the two years of the garden
    # sources as the usual case; a span 1 to 2 would be used by its midpoint 1.5, which is no harvest year count
    Quantity.PRODUCTIVE_YEARS: ("a whole number of harvest years; 'mostly two' agrees with the registry's two years", False),
}
#: Research sources that are a registry source under another URL (same publication of the same publisher).
SOURCE_ALIASES = {
    "fg_src_uf_tomato": "source:uf_cv216",  # EDIS CV216; the registry reads it at ask.ifas.ufl.edu
    "tz_src_cornell_lettuce_2013": "source:r2_bg_src_cornell_lettuce",  # the same Cornell CEA lettuce handbook under its older host name
}
#: Quantities with one registry value per crop (crop fields, phases, read by key ``growing_method`` elsewhere).
CROP_WIDE = {
    Quantity.YIELD_PER_PLANT, Quantity.PIECE_WEIGHT, Quantity.HARVEST_BEGIN_DAY, Quantity.HARVEST_DURATION,
    Quantity.TOTAL_GROWTH_DAYS, Quantity.DARK_PERIOD, Quantity.PER_CAPITA_CONSUMPTION, Quantity.PRODUCTIVE_YEARS,
    Quantity.REGROWTH_INTERVAL, Quantity.SUCCESSION_INTERVAL, Quantity.PLANT_SPACING, Quantity.AIR_TEMPERATURE_MIN_GROWTH,
    Quantity.PROPAGATION_DURATION, Quantity.TRANSPLANT_TO_HARVEST, Quantity.GERMINATION_DAYS, Quantity.PLANTS_PER_M2,
    Quantity.GERMINATION_TEMPERATURE_MIN, Quantity.GERMINATION_TEMPERATURE_OPTIMUM, Quantity.HEAT_STRESS_MAX,
    Quantity.FROST_TOLERANCE_MIN,
}  # fmt: skip

#: Recipe names by research source id (nutrient values; the parameter group context).
RECIPES = {
    "fg_src_uf_tomato": "UF/IFAS tomato nutrient solution (Hochmuth, HS796 / CV216)",
    "fg_src_aces_tomato": "Alabama Extension table of nutrient solution ranges (Mills and Jones; Hochmuth)",
    "fg_src_uf_pepper": "UF/IFAS bell pepper nutrient solution (HS1113)",
    "fg_src_aces_cucumber": "Alabama Extension table of nutrient solution ranges (Mills and Jones; Papadopoulos)",
    "fg_src_intech_nft_2017": "Castellane and Araujo (1995), NFT solutions (IntechOpen table 7)",
    "bg_src_cornell_lettuce": "Cornell CEA lettuce final fertilizer solution",
    "tz_src_cornell_lettuce_2013": "Cornell CEA lettuce final fertilizer solution",
    "tz_src_frontiers_baby_leaf_2021": "Basic nutrient solution of the romaine lettuce and endive trials (Frontiers in Plant Science 2021, before the NaCl/EC treatments)",
    "bg_src_cornell_spinach": "Cornell CEA baby spinach final fertilizer solution",
    "bg_src_mustard_micro": "Modified Hoagland solution of a microgreens trial",
    "bg_src_brassica_dosing": "Steiner-ratio trial solution (nutrient dosing framework)",
    "kr_src_chrysargyris_2019": "Trial solution of Chrysargyris et al. 2019 (DFT spearmint)",
    "kr_src_ciriello_2021": "Modified Hoagland solution of Ciriello et al. 2021 (floating raft basil)",
    "wz_src_takei_2014": "Trial solution of Takei et al. 2014 (DFT radish)",
    "lk_src_peppermint_float": "Base solution of a floating-system peppermint trial with NaCl treatments (Table 1)",
    "lk_src_chard_low_k": "Control solution K200 of a reduced-potassium trial (D'Imperio et al., Agronomy; floating baby leaf)",
    "lk_src_egro_microgreens": "Subirrigation with Jack's 21-5-20 at 150 ppm N (Cornell e-GRO microgreens trial)",
}

# --- traits (source with a verified value; research value text -> trait) -------------------------------------------------

T = CropTraitKind
NCSU = "NCSU: frost-sensitive crop; the source reports damage at 31 to 32 degF (-0.6 to 0 degC), no damage-free lower limit."
#: (group, research trait index) -> list of (kind, value, rating, variety, scope, note).
TRAITS: dict[tuple[str, int], list[tuple[CropTraitKind, str, SystemRating | None, str | None, str, str]]] = {
    ("FRUCHTGEMUESE", 0): [(T.SUPPORT, "trellis", None, None, "", "Staked tomatoes trained to one stem; sucker at least once a week.")],
    ("FRUCHTGEMUESE", 1): [
        (T.POLLINATION, "assisted", None, None, "", "Self-fertile; in the greenhouse vibrate the flower clusters (the source: three times a week)."),
        (T.POLLINATION, "insects", None, None, "", "Self-fertile; bumblebees as the alternative to vibrating."),
    ],
    ("FRUCHTGEMUESE", 5): [
        (T.DAY_LENGTH_RESPONSE, "short_day", None, None, "June-bearing varieties", "June-bearing varieties are short-day plants."),
        (T.DAY_LENGTH_RESPONSE, "neutral", None, None, "day-neutral varieties", "Day-neutral varieties are recommended for greenhouses."),
    ],
    ("FRUCHTGEMUESE", 6): [(T.GROWING_SYSTEM, "tower", SystemRating.TESTED, None, "", "Vertical stack system with perlite in a high tunnel; observations, no optimum.")],
    ("FRUCHTGEMUESE", 7): [(T.GROWING_SYSTEM, "tower", SystemRating.TESTED, "Albion", "", "Grown in the vertical stack observation planting; widely used in hydroponics (US trial).")],
    ("FRUCHTGEMUESE", 8): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", "'frostempfindliche' crop; keep field and unheated greenhouse crops frost-free.")],
    ("FRUCHTGEMUESE", 9): [(T.GROWING_SYSTEM, "slab", SystemRating.SUITED, None, "", "German commercial substrate culture in containers or bags of rockwool, perlite or coir with drip irrigation.")],
    ("FRUCHTGEMUESE", 10): [(T.FROST_SENSITIVITY, "moderate", None, None, "", "The planted perennial is winter-hardy ('winterfest'); recorded as moderate: no statement for containers that freeze through.")],
    ("FRUCHTGEMUESE", 14): [(T.GROWING_SYSTEM, "gutter", SystemRating.TESTED, None, "", "NFT is one of the systems the guidelines describe for tomato experiments (with substrate and other water cultures).")],
    ("FRUCHTGEMUESE", 22): [
        (T.RECOMMENDATION, "hobby", None, "Alexandria", "", "Clump-forming everbearing wild strawberry recommended for the garden (Bavarian garden academy)."),
        (T.RECOMMENDATION, "hobby", None, "Rügen", "", "Clump-forming everbearing wild strawberry recommended for the garden (Bavarian garden academy)."),
    ],
    ("FRUCHTGEMUESE", 23): [(T.POLLINATION, "not_needed", None, None, "parthenocarpic greenhouse types", "Parthenocarpic types need no pollination; seeded types need pollen transfer.")],
    ("BLATTGEMUESE", 2): [(T.DAY_LENGTH_RESPONSE, "long_day", None, None, "", "Long days (and heat, drought) promote bolting.")],
    ("BLATTGEMUESE", 3): [(T.DAY_LENGTH_RESPONSE, "long_day", None, None, "", "Long, warm summer days promote flowering.")],
    ("BLATTGEMUESE", 4): [(T.DAY_LENGTH_RESPONSE, "long_day", None, None, "", "Cold and long days (over 12 hours) can trigger bolting.")],
    ("BLATTGEMUESE", 5): [(T.RECOMMENDATION, "hobby", None, "Joi Choi", "", "Bolting-resistant pak choi named by the Bavarian garden academy (soil culture).")],
    ("BLATTGEMUESE", 8): [(T.LIFE_CYCLE, "annual", None, None, "", "'annual'.")],
    ("BLATTGEMUESE", 9): [(T.FROST_SENSITIVITY, "moderate", None, None, "", "'tolerates frost'; no frost limit in degrees.")],
    ("BLATTGEMUESE", 10): [(T.DAY_LENGTH_RESPONSE, "long_day", None, None, "", "Long days, high temperatures or dry soil promote flower stalks.")],
    ("BLATTGEMUESE", 12): [(T.RECOMMENDATION, "protected", None, "Gala", "", "Rosette-forming, late-bolting corn salad; grown and harvested all year in the greenhouse and the field (state horticulture school).")],
    ("BLATTGEMUESE", 14): [(T.FROST_SENSITIVITY, "hardy", None, None, "", "'hardy biennials'; no statement for unprotected hydroponic containers.")],
    ("BLATTGEMUESE", 15): [(T.FROST_SENSITIVITY, "moderate", None, None, "", "Described as winter-hardy, but the last harvest should come before the first heavy freeze.")],
    ("KRAEUTER", 2): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", "'bereits leichter Frost schadet' (light frost already harms it).")],
    ("KRAEUTER", 3): [(T.PLANT_OUT_FROST_RULE, "after_last_frost", None, None, "", "Plant out 'wenn keine Nachtfröste mehr zu erwarten sind' (when no night frosts are expected).")],
    ("KRAEUTER", 4): [
        (T.PROPAGATION, "seed", None, None, "", "Light germinator ('Lichtkeimer'): do not cover the seed."),
        (T.PROPAGATION, "cuttings", None, None, "", "Cuttings root as well."),
    ],
    ("KRAEUTER", 6): [(T.FROST_SENSITIVITY, "hardy", None, None, "", "'hardy perennial' in the established field planting; no statement for roots in hydroponic containers.")],
    ("KRAEUTER", 11): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", "Frost-sensitive ('Frostempfindlichkeit'); in Germany usually grown as an annual outdoors.")],
    ("KRAEUTER", 12): [
        (T.PROPAGATION, "seed", None, None, "", "Light germinator ('Lichtkeimer')."),
        (T.PROPAGATION, "cuttings", None, None, "", "Cuttings of overwintered plants."),
        (T.PROPAGATION, "division", None, None, "", "Division of overwintered plants."),
    ],
    ("KRAEUTER", 20): [(T.PROPAGATION, "cuttings", None, None, "", "Tip cuttings in a well-drained rooting medium are preferred (seed is erratic).")],
    ("KRAEUTER", 21): [(T.LIFE_CYCLE, "perennial", None, None, "", "'perennial evergreen shrub'.")],
    ("KRAEUTER", 22): [(T.FROST_SENSITIVITY, "hardy", None, None, "", "'frost and drought-tolerant' outdoors; roots in hydroponics need their own protection.")],
    ("KRAEUTER", 23): [(T.LIFE_CYCLE, "perennial", None, None, "", "'evergreen perennial', woody subshrub.")],
    ("WURZEL_ZWIEBEL", 2): [(T.FROST_SENSITIVITY, "hardy", None, None, "", "'can withstand heavy spring frosts' (established field plants).")],
    ("WURZEL_ZWIEBEL", 3): [(T.LIFE_CYCLE, "biennial", None, None, "", "'biennials', grown as an annual for bulbs.")],
    ("WURZEL_ZWIEBEL", 4): [(T.FROST_SENSITIVITY, "hardy", None, None, "", "'withstand heavy frosts' in spring and autumn (field plants).")],
    ("WURZEL_ZWIEBEL", 5): [(T.PROPAGATION, "seed", None, None, "", "'grown from seed' (sown directly).")],
    ("NEUE_KULTUREN", 0): [(T.POLLINATION, "not_needed", None, None, "parthenocarpic varieties", "'Parthenokarpe (jungfernfrüchtige) Sorten brauchen keine Bestäubung'; other varieties need pollen transfer.")],
    ("NEUE_KULTUREN", 1): [(T.RECOMMENDATION, "hobby", None, "Partenon", "", "Green, parthenocarpic zucchini named by the DLR garden academy.")],
    ("NEUE_KULTUREN", 2): [
        (T.RECOMMENDATION, "hobby", None, "Black Forest", "", "Climbing zucchini named by the DLR garden academy."),
        (T.SUPPORT, "trellis", None, "Black Forest", "", "Climbing habit: grown up a trellis."),
    ],
    ("NEUE_KULTUREN", 5): [(T.RECOMMENDATION, "protected", None, "Albizu", "", "Galia type; earliest harvest and the highest yield in the German rockwool trial (LVG Heidelberg 2024).")],
    ("NEUE_KULTUREN", 6): [(T.RECOMMENDATION, "protected", None, "Impero", "", "Harper type; tested in the same German rockwool trial, later than Albizu.")],
    ("NEUE_KULTUREN", 7): [(T.FROST_SENSITIVITY, "moderate", None, None, "", "'frost tolerant' crop (garden peas).")],
    ("NEUE_KULTUREN", 8): [
        (T.GROWING_SYSTEM, "raft", SystemRating.SUITED, None, "", "FAO: float systems for this group of crops including kohlrabi."),
        (T.GROWING_SYSTEM, "gutter", SystemRating.SUITED, None, "", "FAO: NFT for this group of crops including kohlrabi."),
    ],
    ("NEUE_KULTUREN", 9): [(T.GROWING_SYSTEM, "hydroponic", SystemRating.SUITED, None, "", "FAO names endive among the crops grown successfully without soil.")],
    ("NEUE_KULTUREN", 14): [(T.RECOMMENDATION, "protected", None, "Tatsoi (ReinSaat)", "", "High yield in the German frost-free foil house trial (LVG Heidelberg 2014, baby leaf in soil).")],
    ("NEUE_KULTUREN", 15): [(T.RECOMMENDATION, "protected", None, "Mandovi", "", "Tested in the German protected baby-leaf trial (LVG Heidelberg 2014, in soil).")],
    ("NEUE_KULTUREN", 20): [(T.GROWING_SYSTEM, "hydroponic", SystemRating.SUITED, None, "", "Year-round hydroponic greenhouse production is described; no system named.")],
    ("NEUE_KULTUREN", 21): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", "'susceptible to frost'.")],
    ("NEUE_KULTUREN", 22): [(T.LIFE_CYCLE, "annual", None, None, "", "'Annual' herb.")],
    ("NEUE_KULTUREN", 26): [(T.LIFE_CYCLE, "perennial", None, None, "", "'aquatic perennial plant'.")],
    ("NEUE_KULTUREN", 27): [(T.GROWING_SYSTEM, "raft", SystemRating.SUITED, None, "non-circulating (Kratky)", "Non-circulating culture after Kratky, with an air gap or a floating cover.")],
    ("NEUE_KULTUREN", 30): [(T.GROWING_SYSTEM, "table", SystemRating.SUITED, None, "microgreens", "Microgreens on a hydroponic mat or coir in flat trays.")],
    ("NEUE_KULTUREN", 31): [(T.GROWING_SYSTEM, "table", SystemRating.SUITED, None, "microgreens", "Microgreens on a hydroponic mat or coir in flat trays.")],
    ("NEUE_KULTUREN", 32): [(T.GROWING_SYSTEM, "table", SystemRating.SUITED, None, "microgreens", "Pea shoots as microgreens on a hydroponic mat or coir in flat trays.")],
    ("NEUE_KULTUREN", 33): [(T.GROWING_SYSTEM, "raft", SystemRating.TESTED, None, "", "Deep water culture with harvest crates filled with coir, wood fibre-perlite or expanded clay (trial).")],
    ("NEUE_KULTUREN", 34): [(T.PROPAGATION, "division", None, None, "", "Vegetative: rhizome pieces with buds ('Teilstücke').")],
    # stage R3. The hardiness statements of the cold-tunnel advice (LK Oberoesterreich, indices 8-15: 'Frosthaerte unter -12 degC' and
    # 'bis -5 degC', no damage-free limit, no stage, no duration) and of the FAO notes are not mapped: a class would need a threshold
    # of our own; the numbers are candidates for a later frost_tolerance_min run. The peppermint plant-out rule (index 21, a frost-free
    # hardening phase) is no plant-out-after-last-frost rule and stays unmapped as well.
    ("LUECKEN", 0): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 1): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 2): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 3): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 4): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 5): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 6): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 7): [(T.FROST_SENSITIVITY, "sensitive", None, None, "", NCSU)],
    ("LUECKEN", 18): [
        (T.PROPAGATION, "cuttings", None, None, "", "Rooted tip cuttings (generative propagation is not possible)."),
        (T.PROPAGATION, "division", None, None, "", "Divided runners (stolons)."),
    ],
    ("LUECKEN", 19): [(T.LIFE_CYCLE, "perennial", None, None, "", "'frostharte, ausdauernde Staude': perennial with runners.")],
    ("LUECKEN", 20): [(T.GROWING_SYSTEM, "raft", SystemRating.TESTED, None, "", "Floating system in a greenhouse (peppermint trial with NaCl treatments).")],
}
#: New varieties: (crop id, name) -> (hydroponic suitability or None, research source id, note).
VARIETIES: dict[tuple[str, str], tuple[HydroponicSuitability | None, str, str]] = {
    ("crop:fragaria_vesca", "Alexandria"): (None, "fg_src_lwg_strawberry", "Everbearing wild strawberry (Monatserdbeere)."),
    ("crop:fragaria_vesca", "Rügen"): (None, "fg_src_lwg_strawberry", "Everbearing wild strawberry (Monatserdbeere)."),
    ("crop:brassica_rapa_chinensis", "Joi Choi"): (None, "bg_src_lwg_pak", "F1 hybrid, bolting-resistant."),
    ("crop:valerianella_locusta", "Gala"): (None, "bg_src_sfg_cornsalad", "Rosette-forming, late-bolting."),
    ("crop:cucurbita_pepo", "Partenon"): (None, "nk_src_dlr_zucchini", "Green-fruited, parthenocarpic."),
    ("crop:cucurbita_pepo", "Black Forest"): (None, "nk_src_dlr_zucchini", "Climbing habit."),
    ("crop:cucumis_melo", "Albizu"): (HydroponicSuitability.TESTED, "nk_src_lvg_melon_2024", "F1, Galia type; rockwool trial."),
    ("crop:cucumis_melo", "Impero"): (HydroponicSuitability.TESTED, "nk_src_lvg_melon_2024", "F1, Harper type; rockwool trial."),
    ("crop:brassica_rapa_narinosa", "Tatsoi (ReinSaat)"): (None, "nk_src_lvg_asia_2014", "Seed origin ReinSaat."),
    ("crop:brassica_rapa_nipposinica", "Mandovi"): (None, "nk_src_lvg_asia_2014", "Seed origin Hild."),
}
#: Variety registry values: (group, value index) -> variety name (a statement for one variety that has a record).
VARIETY_VALUES = {("BLATTGEMUESE", 183): "Gala"}

# --- helpers --------------------------------------------------------------------------------------------------------------


def _version_key(text: str) -> list[tuple[int, int, str]]:
    """Natural order of release names: offline-10 is after offline-9."""
    return [(0, int(part), "") if part.isdigit() else (1, 0, part) for part in re.split(r"(\d+)", text)]


def _release_of(source_value_id: str) -> tuple[str, str]:
    """(release, stage label) a registry value says when it is formed or widened by this source value."""
    match = re.match(r"sv:r2_([a-z]{2})\d{3}_", source_value_id)
    return VERSION_OF_PREFIX.get(match.group(1) if match else "", (R2_VERSION, "R2"))


#: Stage R4: what a mixing rule separates, as nutrient element keys of the products' composition (the anion is named for the hint).
#: Maintainer reading of the rule text: calcium with phosphate (P) and calcium with sulfate (S).
RULE_ELEMENTS = {
    "tz_rule_separate_ca_phosphate": {"key": "ca_phosphate", "first": ["nutrient_ca"], "second": ["nutrient_p"], "second_anion": "phosphate"},
    "tz_rule_separate_ca_sulfate": {"key": "ca_sulfate", "first": ["nutrient_ca"], "second": ["nutrient_s"], "second_anion": "sulfate"},
}
#: What the certificate documents name (the verification: the words "df" and "reflector" are not in them).
CERTIFICATE_NAMES = {"tz_eq_weiser_power_3000_df_reflector": "Weiser Power 3000", "tz_eq_weiser_power_2400_df_no_reflector": "Weiser Power 2400"}
#: Aperture areas of the certificates, from the verification notes (not in the research file): gross areas are the research file's.
CERTIFICATE_APERTURE = {"tz_eq_weiser_power_3000_df_reflector": 4.33, "tz_eq_weiser_power_2400_df_no_reflector": 3.04}
MIXING_RULES_PATH = ROOT / "custom_components" / "hydroponics_manager" / "core" / "presets" / "mixing_rules.json"
CERTIFICATES_PATH = ROOT / "custom_components" / "hydroponics_manager" / "core" / "presets" / "collector_certificates.json"


def _source_record(source: dict[str, Any]) -> dict[str, Any]:
    return {"id": source["id"], "title": source["title"], "publisher": source["publisher"], "year": source.get("year"), "url": source["url"],
            "licence_note": str(source.get("licence_note") or ""), "accessed": str(source.get("accessed") or "")}  # fmt: skip


def _verification(verdicts: list[dict[str, Any]], kind: str, index: int, checked_on: str) -> dict[str, Any]:
    found = [v for v in verdicts if v.get("kind") == kind and v.get("index") == index]
    assert len(found) == 1, (kind, index)
    return {"verdict": found[0]["verdict"], "note": found[0].get("note") or "", "checked_on": checked_on}


def _rule_record(rule: dict[str, Any], verdicts: list[dict[str, Any]], sources: dict[str, Any], index: int, checked_on: str) -> dict[str, Any]:
    meaning = RULE_ELEMENTS[rule["id"]]
    return {
        "id": rule["id"], "key": meaning["key"], "kind": "separate_concentrates", "text_de": str(rule["rule"]).strip(),
        "applies_to": list(rule["applies_to"]), "separate_first": meaning["first"], "separate_second": meaning["second"],
        "second_anion": meaning["second_anion"], "source": _source_record(sources[rule["source"]]), "where": rule.get("where"),
        "quote": str(rule.get("quote") or "").strip(), "verification": _verification(verdicts, "rule", index, checked_on),
    }  # fmt: skip


def _equipment_record(item: dict[str, Any], verdicts: list[dict[str, Any]], sources: dict[str, Any], index: int, checked_on: str) -> dict[str, Any]:
    area = item["reference_area"]
    return {
        "id": item["id"], "product": item["product"], "variant": item["variant"], "certificate": item["certificate"],
        "name_in_document": CERTIFICATE_NAMES[item["id"]], "variant_in_document": False,
        "reference_area_m2": area["value"], "reference_area_kind": area["kind"], "aperture_area_m2": CERTIFICATE_APERTURE[item["id"]],
        "eta0": item["eta0"], "a1": item["a1"], "a2": item["a2"], "heat_capacity_kj_per_m2k": item["heat_capacity"],
        "iam_transversal": [{"angle_deg": p["angle"], "value": p["value"]} for p in item["iam_transversal"]],
        "iam_longitudinal": [{"angle_deg": p["angle"], "value": p["value"]} for p in item["iam_longitudinal"]],
        "iam_diffuse": item["iam_diffuse"], "source": _source_record(sources[item["source"]]), "where": item.get("where"),
        "quote": str(item.get("quote") or "").strip(), "verification": _verification(verdicts, "equipment", index, checked_on),
    }  # fmt: skip


def _tolerance_trait(trait: dict[str, Any]) -> list[tuple[CropTraitKind, str, SystemRating | None, str | None, str, str]]:
    """The trait entries of a FAO salt tolerance class (stage R4): a class of the soil saturation extract, not of a nutrient solution."""
    value = str(trait["value"]).strip().replace(" ", "_")
    star = str(trait.get("quote") or "").rstrip().endswith("*")
    note = "FAO class of the soil saturation extract (ECe), not a class for nutrient solutions."
    if star:
        note += " Marked with an asterisk in the table (an estimate, no threshold and slope are given)."
    if trait["crop"] == "Beta vulgaris subsp. vulgaris":
        note += " The row is red beet only, not chard."
    return [(CropTraitKind.SALT_TOLERANCE_CLASS, value, None, None, "", note)]


def _norm_url(url: str) -> str:
    url = url.strip().lower().replace("http://", "https://").replace("://www.", "://")
    return url.rstrip("/")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower().replace("ü", "ue").replace("ä", "ae").replace("ö", "oe")).strip("_")


def _f_to_c(value: float) -> float:
    return round((value - 32) * 5 / 9, 1)


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def _context_of(group: str, index: int) -> tuple[ValueContext, ...]:
    for indices, context in CONTEXT.get(group, []):
        if index in indices:
            return context
    return ()


def _source_kind(kind: str) -> SourceKind:
    return {
        "university": SourceKind.UNIVERSITY, "extension": SourceKind.UNIVERSITY, "government": SourceKind.GOVERNMENT,
        "book": SourceKind.TEXTBOOK, "peer_reviewed": SourceKind.JOURNAL, "manufacturer": SourceKind.VENDOR,
        "retailer": SourceKind.VENDOR,
    }[kind]  # fmt: skip


def _evidence(source: dict[str, Any]) -> EvidenceLevel:
    kind = source["kind"]
    if kind in ("university", "extension"):
        return EvidenceLevel.UNIVERSITY_EXTENSION
    if kind == "government":
        statistics = ("BLE", "BZfE", "Bundesinformationszentrum", "Bundeszentrum", "Thünen", "NIST", "IUPAC")
        return EvidenceLevel.OFFICIAL_STATISTICS if any(s in source["publisher"] for s in statistics) else EvidenceLevel.UNIVERSITY_EXTENSION
    if kind == "book":
        return EvidenceLevel.TEXTBOOK
    if kind == "peer_reviewed":
        return EvidenceLevel.STUDY
    return EvidenceLevel.VENDOR


def _internal(quantity: Quantity, value: dict[str, Any]) -> tuple[float | None, float | None, str, float | None, float | None, str, str]:
    """Internal (min, max, unit) and original (min, max, unit) and a conversion note."""
    original = value.get("original") or {}
    o_unit_raw = str(original.get("unit", value.get("unit", "")))
    o_unit = ORIGINAL_UNITS.get(o_unit_raw, o_unit_raw)
    o_min, o_max = _num(original.get("min")), _num(original.get("max"))
    low, high = _num(value.get("min")), _num(value.get("max"))
    note = ""
    if quantity in TEMPERATURES:
        unit = "degC"
        if o_unit == "degF" and o_min is not None and o_max is not None:
            low, high = _f_to_c(o_min), _f_to_c(o_max)
            note = "Converted from degF and rounded to 0.1 degC."
        elif o_min is None:
            o_min, o_max, o_unit = low, high, "degC"
    elif quantity in DAYS:
        unit = "d"
    elif quantity is Quantity.PER_CAPITA_CONSUMPTION:
        unit = "kg/person/week"
        o_min, o_max, o_unit = low, high, "kg/person/year"
        low, high = round(low * 7 / 365.25, 4), round(high * 7 / 365.25, 4)  # type: ignore[operator]
        note = "Converted with 365.25/7 weeks per year."
    else:
        unit = UNITS.get(quantity, str(value.get("unit", "")))
    if quantity in (Quantity.YIELD_PER_PLANT, Quantity.PIECE_WEIGHT, Quantity.YIELD_PER_AREA):
        low, high = (round(v, 3) if v is not None else None for v in (low, high))
    if quantity in (Quantity.PLANT_SPACING, Quantity.PLANT_HEIGHT, Quantity.OTHER):
        low, high = (round(v, 4) if v is not None else None for v in (low, high))
    if quantity is Quantity.HARVEST_MONTHS and (o_min is None or o_max is None):
        o_min, o_max, o_unit = low, high, "month"
        note = f"Months as the source words them: {original.get('min')} to {original.get('max')}."
    if o_min is None and o_max is None:
        o_min, o_max = low, high
    return low, high, unit, o_min, o_max, o_unit or unit, note


def _basis(quantity: Quantity, basis: str | None) -> ValueBasis | None:
    if quantity in _EC_TOLERANCE:  # R4: what the EC was measured in; "solution" = the nutrient solution as fed
        return {"solution": ValueBasis.EC_TOTAL, "drainage": ValueBasis.EC_DRAINAGE, "soil_extract": ValueBasis.EC_SOIL_EXTRACT}.get(str(basis), ValueBasis.EC_UNKNOWN)
    if quantity in _PH_TOLERANCE:  # no silent default: an unknown basis stays None and forms no limit
        return {"nutrient_solution": ValueBasis.PH_NUTRIENT_SOLUTION, "substrate": ValueBasis.PH_SUBSTRATE, "soil": ValueBasis.PH_SOIL}.get(str(basis))
    if quantity is Quantity.EC:
        return {"total": ValueBasis.EC_TOTAL, "addition": ValueBasis.EC_ADDITION_TO_SOURCE_WATER}.get(str(basis), ValueBasis.EC_UNKNOWN)
    if quantity is Quantity.PH:
        return ValueBasis.PH_SOIL if basis == "soil" else ValueBasis.PH_NUTRIENT_SOLUTION
    return None


LIGHT_AND_AIR = {Quantity.DLI, Quantity.PPFD, Quantity.PHOTOPERIOD, Quantity.HUMIDITY, Quantity.VPD}


def _growing_method(quantity: Quantity, value: dict[str, Any], key: str, crop_id: str) -> str:
    """The registry's ``growing_method`` of a source value: the key its registry value is read by (see ``_key_of``).

    Stages: for leaf, herb and root crops the vegetative stage is the production stage, so it counts as the whole crop ("").
    """
    if key == "harvest_months_field":
        return "outdoor"
    if key == "harvest_months_greenhouse":
        return "protected"
    system = value.get("system") or ""
    if quantity in (Quantity.EC, Quantity.PH, *_EC_TOLERANCE, *_PH_TOLERANCE):
        return "soil" if system in ("soil", "field") else "hydroponic"
    if quantity in (Quantity.GERMINATION_TEMPERATURE_MIN, Quantity.GERMINATION_TEMPERATURE_OPTIMUM):
        return "soil" if system in ("soil", "field") else ""
    if quantity is Quantity.FROST_TOLERANCE_MIN:  # one limit of the hardened crop, whatever the stage word of the source
        return ""
    stage = STAGE_KEYS.get(value.get("stage"), "")
    if stage == "vegetative" and crop_id not in FRUITING:
        stage = ""
    if quantity in TEMPERATURES or quantity in NUTRIENT_QUANTITIES or quantity in LIGHT_AND_AIR:
        return stage
    return {"field": "field", "soil": "soil", "greenhouse": "greenhouse"}.get(system, "")


# --- the import -----------------------------------------------------------------------------------------------------------


def _strip_r2(document: dict[str, Any]) -> dict[str, Any]:
    """The registry without the records of an earlier R2 run (ids with the ``r2`` marker); widened registry values reset."""
    doc = json.loads(json.dumps(document))
    doc["source_values"] = [v for v in doc["source_values"] if not v["id"].startswith("sv:r2_")]
    doc["sources"] = [s for s in doc["sources"] if not s["id"].startswith("source:r2_")]
    doc["varieties"] = [v for v in doc["varieties"] if not v["id"].startswith("variety:r2_")]
    doc["crops"] = [c for c in doc["crops"] if not c["id"] in {spec[0] for spec in NEW_CROPS.values()}]
    for crop in doc["crops"]:
        crop["traits"] = [t for t in crop["traits"] if not str(t.get("note", "")).startswith("[R2] ")]
    kept = []
    for value in doc["registry_values"]:
        if value["id"].startswith("rv:r2_"):
            continue
        r2_ids = [i for i in value["source_value_ids"] if i.startswith("sv:r2_")]
        if r2_ids:  # an existing value widened by an earlier run: back to its own sources and range
            raise SystemExit(f"{value['id']}: widened by an earlier R2 run; restore offline-7 first (git) and run again")
        kept.append(value)
    doc["registry_values"] = kept
    return doc


def run(check: bool = False, base: Path | None = None) -> dict[str, Any]:  # noqa: C901, PLR0912, PLR0915
    original = json.loads((base or OFFLINE_REGISTRY_PATH).read_text(encoding="utf-8"))
    doc = _strip_r2(original)
    by_url = {_norm_url(s["url"]): s["id"] for s in doc["sources"] if s.get("url")}
    existing_sv = {(v["source_id"], v["crop_id"], v["quantity"], v["minimum"], v["maximum"]) for v in doc["source_values"]}
    crops = {c["id"]: c for c in doc["crops"]}
    variety_names = {(v["crop_id"], v["name"]) for v in doc["varieties"]}
    #: (crop, quantity) with source values but no registry value before R2: the maintainer chose none (sources disagree)
    unpicked = {(v["crop_id"], v["quantity"]) for v in doc["source_values"]} - {(v["crop_id"], v["quantity"]) for v in doc["registry_values"]}
    stats: dict[str, dict[str, int]] = {}
    new_sources: dict[str, dict[str, Any]] = {}
    new_values: list[tuple[str, int, dict[str, Any], SourceValue]] = []  # (group, index, research row, value)
    source_map: dict[tuple[str, str], str] = {}  # (group, research source id) -> registry source id
    skipped_duplicates: list[str] = []
    run_sv: set[tuple] = set()  # the source values of this run (group TOLERANZ: an alias source may repeat a value of an earlier group)
    held_general: list[str] = []
    rules_out: list[dict[str, Any]] = []
    equipment_out: list[dict[str, Any]] = []

    # new crops first (their traits come below)
    for name, (crop_id, en_name, group, de, en, note) in NEW_CROPS.items():
        crop = Crop(
            id=crop_id, name=en_name, scientific_name=name, group=group, common_names_de=de, common_names_en=en,
            registry_note=note + _TAIL, from_registry=True,
        )  # fmt: skip
        crops[crop_id] = {k: v for k, v in to_dict(crop).items() if not k.startswith("user_")}  # user fields are never registry data
        doc["crops"].append(crops[crop_id])

    for group in GROUPS:
        research = yaml.safe_load((INCOMING / f"hm_research_{group}.yaml").read_text(encoding="utf-8"))
        verdicts = json.loads((INCOMING / f"hm_research_{group}.verdicts.json").read_text(encoding="utf-8"))
        verdict_of = {v["value_index"]: v for v in verdicts if "kind" not in v}  # rules and equipment carry ``kind`` and ``index``
        sources = {s["id"]: s for s in research["sources"]}
        verified_sources = {v["source_id"] for v in verdicts if v["verdict"] == "verified"}
        stat = stats.setdefault(group, defaultdict(int))  # type: ignore[arg-type]
        checked_on = CHECKED_ON_BY_GROUP.get(group, CHECKED_ON)
        missing = {row["crop"] for row in research["values"]} - set(CROP_IDS) - {"general"}
        assert not missing, (group, missing)
        if group == "TOLERANZ":  # rules and equipment are not plant registry data: collected for their own files
            rules_out.extend(_rule_record(r, verdicts, sources, i, checked_on) for i, r in enumerate(research.get("rules") or []))
            equipment_out.extend(_equipment_record(e, verdicts, sources, i, checked_on) for i, e in enumerate(research.get("equipment") or []))
        entries: list[tuple[int, dict[str, Any], str | None]] = []  # (index, research row, crop id; None = held: a general row of no crop)
        for index, row in enumerate(research["values"]):
            if row["crop"] != "general":
                entries.append((index, row, CROP_IDS[row["crop"]]))
            elif (group, index) in GENERAL_CROPS:
                entries.extend((index, row, crop) for crop in GENERAL_CROPS[(group, index)][0])
            else:
                entries.append((index, row, None))

        def source_id(rid: str, group: str = group, sources: dict[str, Any] = sources, checked_on: str = checked_on) -> str:
            if (group, rid) in source_map:
                return source_map[(group, rid)]
            src = sources[rid]
            found = SOURCE_ALIASES.get(rid) or by_url.get(_norm_url(src["url"]))
            if found is None:
                found = f"source:r2_{_slug(rid)}"
                year = f", {src['year']}" if src.get("year") else ""
                record = Source(
                    id=found, name=f"{src['publisher']}: {src['title']}{year}", url=src["url"], kind=_source_kind(src["kind"]),
                    license_note=str(src.get("licence_note") or ""), retrieved_on=src.get("accessed") or checked_on,
                )  # fmt: skip
                data = to_dict(record)
                data["retrieved_on"] = str(src.get("accessed") or checked_on)
                new_sources[found] = data
                by_url[_norm_url(src["url"])] = found
            source_map[(group, rid)] = found
            return found

        for index, row, crop_id in entries:
            verdict = verdict_of[index]
            assert verdict["source_id"] == row["source"], (group, index)
            if verdict["verdict"] != "verified" and (group, index) not in LOWER_BOUND:
                stat["held_" + verdict["verdict"]] += 1
                continue
            if crop_id is None:
                stat["held_general"] += 1
                held_general.append(f"{group}[{index}] {row['quantity']} {row['min']}..{row['max']} ({row['source']})")
                continue
            key = row["quantity"]
            quantity = Quantity.OTHER if (group, index) in ROW_SPACING else QUANTITIES.get(key) or QUANTITIES[key.lower()]
            low, high, unit, o_min, o_max, o_unit, conversion = _internal(quantity, row)
            marks = {ValidationMark.SOURCE_CHECKED, ValidationMark.TAKEN_OVER}
            if (group, index) in LOWER_BOUND or (group, index) in MINIMUM_ONLY:
                high = None
                o_max = None
                marks.add(ValidationMark.DEVIATING)
            if (group, index) == ("FRUCHTGEMUESE", 182):
                marks.add(ValidationMark.CONTRADICTORY)
            src_id = source_id(row["source"])
            if (src_id, crop_id, quantity.value, low, high) in existing_sv or (group == "TOLERANZ" and (src_id, crop_id, quantity.value, low, high) in run_sv):
                skipped_duplicates.append(f"{group}[{index}] {crop_id} {quantity.value} {low}..{high} ({src_id})")
                stat["already_in_registry"] += 1
                continue
            context = _context_of(group, index)
            parts = [f"'{str(row.get('quote') or '').strip()}' ({row.get('where')})."]
            if (group, index) in ROW_SPACING:
                parts.append("Row spacing (between rows), not the spacing in the row.")
            if row.get("comment"):
                parts.append(f"Research note (de): {str(row['comment']).strip()}")
            if conversion:
                parts.append(conversion)
            if verdict.get("note"):
                parts.append(f"Verification {checked_on}: {str(verdict['note']).rstrip('.')}.")
            if (group, index) in MINIMUM_ONLY:
                parts.append("A minimum ('at least'): recorded without a maximum.")
            if (group, index) in LOWER_BOUND:
                parts.append("Verdict 'mismatch' (the research gave 30 to 30): imported as a lower bound only (owner decision).")
            if (group, index) in SOURCE_ONLY:
                parts.append(f"Not used for a registry value: {SOURCE_ONLY[(group, index)]}.")
            parts.append(f"Research confidence: {row.get('confidence')}.")
            # a source value names a variety only where the registry has its record (the library links them)
            variety = row.get("variety")
            if variety and (crop_id, variety) not in variety_names and (crop_id, variety) not in VARIETIES:
                parts.insert(1, f"Variety in the source: {variety}.")
                if quantity in TOLERANCE_QUANTITIES:  # the qualifier of the source's row stays readable for the information note (core/nutrient_circuit)
                    parts.insert(1, f"[scope: {variety}]")
                variety = None
            if (group, index) in GENERAL_CROPS:
                parts.insert(1, f"Research crop 'general'. {GENERAL_CROPS[(group, index)][1]}")
            if quantity in TOLERANCE_QUANTITIES and _basis(quantity, row.get("basis")) is ValueBasis.EC_SOIL_EXTRACT:
                parts.append("Basis: saturated soil extract (FAO ECe); this is not the EC of a nutrient solution and never decides whether a nutrient solution is tolerated.")
            group_record = None
            if quantity in NUTRIENT_QUANTITIES:
                stage = row.get("stage") or ""
                group_record = ParameterGroup(
                    group_id=f"recipe:r2_{_slug(row['source'])}_{crop_id.split(':')[1]}_{stage or 'all'}_{row.get('system') or 'any'}",
                    context=RECIPES.get(row["source"], f"Nutrient solution of {sources[row['source']]['title']}"),
                )
            value = SourceValue(
                id=f"sv:r2_{PREFIX[group]}{index:03d}_{crop_id.split(':')[1]}_{quantity.value}",
                crop_id=crop_id, variety=variety, quantity=quantity, minimum=low, maximum=high, unit=unit,
                original_minimum=o_min, original_maximum=o_max, original_unit=o_unit, basis=_basis(quantity, row.get("basis")),
                growing_method=_growing_method(quantity, row, key, crop_id), parameter_group=group_record, source_id=src_id,
                validation_marks=frozenset(marks), evidence_level=_evidence(sources[row["source"]]), note=" ".join(parts),
                stage=str(row.get("stage") or ""), system=str(row.get("system") or ""), context=context,
                confidence=str(row.get("confidence") or ""),
            )  # fmt: skip
            value.name = value.id
            run_sv.add((src_id, crop_id, quantity.value, low, high))
            new_values.append((group, index, row, value))
            stat["source_values"] += 1
            stat["with_context"] += bool(context)

        # traits
        for t_index, trait in enumerate(research.get("traits") or []):
            entries = _tolerance_trait(trait) if trait["trait"] == "salt_tolerance_class" else TRAITS.get((group, t_index), [])
            if trait["source"] not in verified_sources:
                stat["traits_held"] += 1
                assert not entries, (group, t_index)
                continue
            if not entries:
                stat["traits_not_mapped"] += 1
                print(f"trait not mapped: {group}[{t_index}] {trait['crop']} {trait['trait']}: {trait['value']}")
                continue
            crop = crops[CROP_IDS[trait["crop"]]]
            src_id = source_id(trait["source"])
            if check:
                print(f"trait {group}[{t_index}] {trait['crop']} {trait['trait']} -> {[(e[0].value, e[1], e[3]) for e in entries]}")
            for kind, value_text, rating, variety, scope, note in entries:
                quote = str(trait.get("quote") or "").strip()
                record = CropTrait(
                    kind=kind, value=value_text, rating=rating, variety=variety, scope=scope, source_id=src_id,
                    evidence_level=_evidence(sources[trait["source"]]),
                    note=f"[R2] {note} Quote: '{quote}'. Research trait '{trait['trait']}' (verified source).",
                )  # fmt: skip
                crop["traits"].append(to_dict(record))
                stat["traits"] += 1

    # varieties
    sources_by_rid = {rid: sid for (_g, rid), sid in source_map.items()}
    for (crop_id, name), (suitability, rid, note) in VARIETIES.items():
        provenance = {}
        if suitability is not None:
            provenance["hydroponic_suitability"] = ValueProvenance(
                source_id=sources_by_rid[rid], evidence_level=EvidenceLevel.STUDY,
                note="Grown in a rockwool (soilless) trial in a heated greenhouse (LVG Heidelberg 2024).",
            )
        variety = CropVariety(
            id=f"variety:r2_{crop_id.split(':')[1]}_{_slug(name)}", name=name, crop_id=crop_id, hydroponic_suitability=suitability,
            provenance=provenance, registry_note=f"{note} Named by {sources_by_rid[rid]} (stage R2).", from_registry=True,
        )  # fmt: skip
        doc["varieties"].append(to_dict(variety))

    doc["sources"].extend(new_sources.values())
    for _group, _index, _row, value in new_values:
        data = to_dict(value)
        data["validation_marks"] = sorted(data["validation_marks"])
        doc["source_values"].append(data)

    formed = _form_registry_values(doc, new_values, stats, unpicked)
    doc["version"] = VERSION
    for line in held_general:
        print("held (general row of no crop): " + line)
    load_registry_document(doc)  # validates the whole document (raises on problems)
    if skipped_duplicates:
        print("already in the registry (not imported twice):")
        for line in skipped_duplicates:
            print("  " + line)
    print(f"new sources: {len(new_sources)}; new crops: {len(NEW_CROPS)}; new varieties: {len(VARIETIES)}")
    for group, stat in stats.items():
        print(group, dict(stat))
    for line in formed:
        print(line)
    if not check:
        text = json.dumps(doc, indent=2, ensure_ascii=True) + "\n"
        OFFLINE_REGISTRY_PATH.write_text(text, encoding="utf-8", newline="\n")
    verified_rules = [r for r in rules_out if r["verification"]["verdict"] == "verified"]
    verified_equipment = [e for e in equipment_out if e["verification"]["verdict"] == "verified"]
    print(f"rules: {len(verified_rules)} verified of {len(rules_out)}; equipment: {len(verified_equipment)} verified of {len(equipment_out)}")
    if not check:
        rules_doc = {"schema_version": 1, "registry_version": VERSION, "rules": verified_rules}
        MIXING_RULES_PATH.write_text(json.dumps(rules_doc, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")
        certificates_doc = {"schema_version": 1, "registry_version": VERSION, "datasets": verified_equipment}
        CERTIFICATES_PATH.write_text(json.dumps(certificates_doc, indent=2, ensure_ascii=True) + "\n", encoding="utf-8", newline="\n")
    return doc


def _key_of(crop_id: str, quantity: Quantity, growing_method: str) -> tuple[str, str, str]:
    """(crop, quantity, key) of a registry value.

    Crop-wide quantities have one value per crop; pH and EC one hydroponic value; light and air values one crop-wide value
    (an earlier "hydroponic" or "greenhouse" value counts as crop-wide) and one per stage; temperatures and nutrients one per
    stage; harvest months one protected window.
    """
    if quantity in CROP_WIDE:
        return crop_id, quantity.value, ""
    if quantity in LIGHT_AND_AIR and growing_method in ("hydroponic", "greenhouse"):
        return crop_id, quantity.value, ""
    return crop_id, quantity.value, growing_method


def _eligible(group: str, index: int, value: SourceValue) -> bool:
    """A source value that may form (or widen) a registry value: no context, no exclusion, a whole-crop solution value."""
    if value.context or (group, index) in SOURCE_ONLY or (group, index) in ROW_SPACING or value.quantity in NO_REGISTRY:
        return False
    if value.minimum is None or value.maximum is None:  # an open bound ("at least") forms no registry value
        return False
    if value.variety and (group, index) not in VARIETY_VALUES:
        return False
    if value.quantity is Quantity.HARVEST_MONTHS and value.growing_method == "outdoor":
        return False
    if value.quantity in TOLERANCE_QUANTITIES:  # R4: only a limit measured in the nutrient solution (never soil extract or drainage)
        if value.growing_method == "soil":
            return False
        if value.quantity in _EC_TOLERANCE:
            return value.basis is ValueBasis.EC_TOTAL
        if value.quantity in _PH_TOLERANCE:
            return value.basis is ValueBasis.PH_NUTRIENT_SOLUTION
        return True
    if value.quantity in (Quantity.EC, Quantity.PH):
        if value.basis is ValueBasis.PH_SOIL or value.growing_method == "soil":
            return False
        allowed = {"", "whole_crop"} | ({"vegetative"} if value.crop_id not in FRUITING else set())
        return value.stage in allowed
    return True


def _span_text(values: list[dict[str, Any]], unit: str) -> str:
    parts = []
    for sv in values:
        low, high = sv["minimum"], sv["maximum"]
        parts.append(f"at least {low:g}" if high is None else f"{low:g}" if low == high else f"{low:g} to {high:g}")
    return ", ".join(parts) + f" {unit}"


def _bounds(values: list[dict[str, Any]]) -> tuple[float | None, float | None]:
    """The span of the values; an open bound (None) of one value leaves the span open on that side."""
    lows = [v["minimum"] for v in values]
    highs = [v["maximum"] for v in values]
    low = None if any(x is None for x in lows) else min(lows)
    high = None if any(x is None for x in highs) else max(highs)
    return low, high


def _publisher(name: str) -> str:
    return name.split(":")[0]


def _form_registry_values(  # noqa: C901, PLR0912, PLR0915
    doc: dict[str, Any], new_values: list[tuple[str, int, dict[str, Any], SourceValue]], stats: dict[str, Any],
    unpicked: set[tuple[str, str]],
) -> list[str]:
    """Form or widen the registry values from the eligible new source values; returns report lines.

    Where a crop had source values of a quantity but no registry value before R2, an earlier release chose none on purpose
    (the sources disagree): a new source alone does not overrule that, its value stays a source value.
    """
    sv_by_id = {v["id"]: v for v in doc["source_values"]}
    source_names = {s["id"]: s["name"] for s in doc["sources"]}
    report: list[str] = []
    groups: dict[tuple[str, str, str, str | None], list[tuple[str, int, SourceValue]]] = defaultdict(list)
    for group, index, _row, value in new_values:
        if not _eligible(group, index, value):
            continue
        variety_id = None
        if (group, index) in VARIETY_VALUES:
            variety_id = f"variety:r2_{value.crop_id.split(':')[1]}_{_slug(VARIETY_VALUES[(group, index)])}"
        groups[(*_key_of(value.crop_id, value.quantity, value.growing_method), variety_id)].append((group, index, value))
    existing: dict[tuple[str, str, str, str | None], dict[str, Any]] = {}
    for rv in doc["registry_values"]:
        if rv["phase_id"] is not None or rv.get("flowering_types") or rv["quantity"] == Quantity.CARE_INTERVAL.value:
            continue  # care intervals are keyed by their care rule (no research value has one)
        key = (*_key_of(rv["crop_id"], Quantity(rv["quantity"]), rv["growing_method"]), rv["variety_id"])
        if key in existing:
            raise SystemExit(f"two registry values for one key: {existing[key]['id']}, {rv['id']}")
        existing[key] = rv
    for (crop_id, quantity, key, variety_id), members in sorted(groups.items()):
        q = Quantity(quantity)
        group, first_index = members[0][0], members[0][1]
        ids = [v.id for _g, _i, v in members]
        new_svs = [sv_by_id[i] for i in ids]
        unit = new_svs[0]["unit"]
        names = "; ".join(dict.fromkeys(_publisher(source_names[sv["source_id"]]) for sv in new_svs))
        marks = [_release_of(i) for i in ids]
        version = max((v for v, _ in marks), key=_version_key)
        stage_label = "/".join(sorted({label for _, label in marks}))
        rv = existing.get((crop_id, quantity, key, variety_id))
        if rv is not None:
            if q in KEEP_EXISTING and any((sv["minimum"], sv["maximum"]) != (rv["minimum"], rv["maximum"]) for sv in new_svs):
                reason, deviating = KEEP_EXISTING[q]
                for sv in new_svs:
                    if deviating:
                        sv["validation_marks"] = sorted({*sv["validation_marks"], ValidationMark.DEVIATING.value})
                    sv["note"] += f" Not used for {rv['id']}: {reason}."
                report.append(f"KEEP   {rv['id']} ({rv['minimum']}, {rv['maximum']}); new {_span_text(new_svs, unit)}")
                stats[group]["registry_kept"] = stats[group].get("registry_kept", 0) + 1
                continue
            old_svs = [sv_by_id[i] for i in rv["source_value_ids"]]
            if {sv["unit"] for sv in old_svs} != {unit}:
                raise SystemExit(f"{rv['id']}: unit {[sv['unit'] for sv in old_svs]} vs {unit}")
            before = (rv["minimum"], rv["maximum"])
            rv["minimum"], rv["maximum"] = _bounds([rv, *new_svs])
            rv["source_value_ids"] = [*rv["source_value_ids"], *ids]
            if before == (rv["minimum"], rv["maximum"]):
                change = "range unchanged"
            else:
                change = "before: " + _span_text([{"minimum": before[0], "maximum": before[1]}], unit)
            rv["rationale"] += (
                f" Stage {stage_label}: widened by checked research values ({names}: {_span_text(new_svs, unit)}); {change}. The range spans "
                "the sources, it is not an average."
            )
            if q is Quantity.EC and any(sv["basis"] != rv["basis"] for sv in new_svs):
                rv["basis"] = ValueBasis.EC_UNKNOWN.value
                rv["rationale"] += " The sources state different EC bases: basis unknown."
            rv["registry_version"] = version
            stats[group]["registry_widened"] = stats[group].get("registry_widened", 0) + 1
            report.append(f"WIDEN  {rv['id']} {before} -> ({rv['minimum']}, {rv['maximum']}) by {ids}")
            continue
        if (crop_id, quantity) in unpicked:
            for sv in new_svs:
                sv["note"] += " Not used for a registry value: an earlier release kept the sources of this quantity without one (sources disagree or too few)."
            report.append(f"SKIP   {crop_id} {quantity} {key}: earlier release chose no registry value; new {_span_text(new_svs, unit)}")
            stats[group]["registry_skipped_unpicked"] = stats[group].get("registry_skipped_unpicked", 0) + 1
            continue
        low, high = _bounds(new_svs)
        owner_pick = OWNER_MIN_GROWTH.get(crop_id) if q is Quantity.AIR_TEMPERATURE_MIN_GROWTH else None
        if owner_pick is not None:
            low = high = owner_pick
        if q is Quantity.AIR_TEMPERATURE_MIN_GROWTH and low != high:
            # a single threshold, never a midpoint of a range (``test_stage_w3f1``): sources that differ give no registry value
            for sv in new_svs:
                sv["note"] += " Not used for a registry value: the growth minimum is a single threshold and the checked sources differ."
            report.append(f"SKIP   {crop_id} {quantity} {key}: growth minimum from sources that differ {_span_text(new_svs, unit)}: no registry value")
            stats[group]["registry_skipped_threshold"] = stats[group].get("registry_skipped_threshold", 0) + 1
            continue
        if len(new_svs) == 1:
            rationale = f"One checked source ({names}): {_span_text(new_svs, unit)}."
        elif low == high:
            rationale = f"Checked sources agree ({names}): {_span_text(new_svs, unit)}."
        else:
            rationale = f"Checked sources that differ ({names}: {_span_text(new_svs, unit)}): the range spans them, it is not an average."
        if owner_pick is not None:
            rationale = (f"Checked sources differ ({names}: {_span_text(new_svs, unit)}). Owner decision 2026-11-20: the higher value {owner_pick:g} degC is taken, "
                         "the safe side for a growth minimum.")
        if q is Quantity.HARVEST_MONTHS:
            rationale += " Window for protected cultivation (greenhouse)."
        rationale += {
            "transplant_production": " For raising young plants.", "vegetative": " For the vegetative stage.",
            "flowering_fruiting": " For flowering and fruiting.",
        }.get(key, "")  # fmt: skip
        if q in NUTRIENT_QUANTITIES:
            rationale += " Element target of the nutrient solution; the complete recipes are the parameter groups of the source values."
        basis = new_svs[0]["basis"]
        if q is Quantity.EC and len({sv["basis"] for sv in new_svs}) > 1:
            basis = ValueBasis.EC_UNKNOWN.value
            rationale += " The sources state different EC bases: basis unknown."
        variety_name = VARIETY_VALUES.get((group, first_index)) if variety_id else None
        if variety_name:
            rationale += f" For the variety {variety_name} only."
        if q in CROP_WIDE:
            methods = {sv["growing_method"] for sv in new_svs}
            method = methods.pop() if len(methods) == 1 else ""
        else:
            method = key
        value = RegistryValue(
            id=f"rv:r2_{crop_id.split(':')[1]}_{quantity}" + (f"_{key}" if key else "") + (f"_{_slug(variety_name)}" if variety_name else ""),
            crop_id=crop_id, variety_id=variety_id, growing_method=method, quantity=q, minimum=low, maximum=high, unit=unit,
            basis=ValueBasis(basis) if basis else None, source_value_ids=tuple(ids), rationale=rationale,
            registry_version=version,
        )  # fmt: skip
        value.name = value.id
        doc["registry_values"].append(to_dict(value))
        stats[group]["registry_formed"] = stats[group].get("registry_formed", 0) + 1
        report.append(f"FORM   {value.id} ({low}, {high}) {unit} from {ids}")
    return report


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    arguments = sys.argv[1:]
    run(check="--check" in arguments, base=Path(arguments[arguments.index("--base") + 1]) if "--base" in arguments else None)
