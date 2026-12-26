"""Crop catalogue objects: crop, phase, registry/source values, notes, control approval.

Units: temperature degC, EC mS/cm, PPFD umol/m2/s, DLI mol/m2/d, mass kg, durations in days,
day length in hours. ``None`` = not set / unknown. Day marks count from sowing.
No Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import EvidenceLevel, Record, ValidationMark

__all__ = [
    "CROP_VALUE_FIELDS",
    "NUTRIENT_QUANTITIES",
    "TOLERANCE_QUANTITIES",
    "TRAIT_VALUES",
    "SaltToleranceClass",
    "ValueContext",
    "CropGroup",
    "CropTrait",
    "CropTraitKind",
    "CropVariety",
    "FloweringType",
    "GrowingSystem",
    "GrowthForm",
    "HydroponicSuitability",
    "LifeCycle",
    "PollinationNeed",
    "PropagationMethod",
    "Quantity",
    "Recommendation",
    "SupportNeed",
    "SystemRating",
    "ValueBasis",
    "LightClass",
    "HarvestMode",
    "FrostSensitivity",
    "PlantOutFrostRule",
    "DayLengthResponse",
    "TimeReference",
    "PhaseKind",
    "PhaseArrangement",
    "DemandUnit",
    "SourceKind",
    "LicenseStatus",
    "LightingMode",
    "CompanionRelation",
    "ApprovalTargetKind",
    "ValueProvenance",
    "SeasonalConditions",
    "ClimateData",
    "CareRule",
    "CompanionRule",
    "Phase",
    "Crop",
    "Source",
    "ParameterGroup",
    "SourceValue",
    "RegistryCheckMarks",
    "RegistryValue",
    "PersonalCropNote",
    "OwnTarget",
    "ControlApproval",
    "ControlApprovalEvent",
]


class CropGroup(StrEnum):
    """First level of the crop library: group -> crop (type) -> variety."""

    FRUIT = "fruit"
    VEGETABLE = "vegetable"
    HERB = "herb"
    MUSHROOM = "mushroom"


class Quantity(StrEnum):
    """Quantity a source or registry value describes."""

    PH = "ph"
    EC = "ec"
    PPFD = "ppfd"
    DLI = "dli"
    PHOTOPERIOD = "photoperiod"
    TEMPERATURE = "temperature"
    HUMIDITY = "humidity"
    OTHER = "other"
    # Crop values that fill a crop field when the user has not set it (see ``core/crop_values.py``).
    YIELD_PER_PLANT = "yield_per_plant"  # kg per plant over the whole harvest
    PIECE_WEIGHT = "piece_weight"  # kg per harvested piece
    HARVEST_BEGIN_DAY = "harvest_begin_day"  # days from sowing to the first harvest
    HARVEST_DURATION = "harvest_duration"  # days of harvesting
    TOTAL_GROWTH_DAYS = "total_growth_days"  # days from sowing to the end of the crop
    DARK_PERIOD = "dark_period"  # hours of uninterrupted darkness per day
    PROPAGATION_DURATION = "propagation_duration"  # days from sowing to transplanting
    TRANSPLANT_TO_HARVEST = "transplant_to_harvest"  # days from transplanting to the first harvest
    HARVEST_MONTHS = "harvest_months"  # window of harvest months, minimum..maximum (1..12, no wrap-around)
    PER_CAPITA_CONSUMPTION = "per_capita_consumption"  # kg per person and week
    PORTION_SIZE = "portion_size"  # kg per portion
    # Values for the planting assistant (stage R-int); the first four fill crop fields, the others are read by system or
    # care rule (see ``core/crop_values.py``).
    PRODUCTIVE_YEARS = "productive_years"  # years a perennial planting stays productive before it is replaced or renewed
    REGROWTH_INTERVAL = "regrowth_interval"  # days from one cut to the next of a crop that regrows after cutting
    SUCCESSION_INTERVAL = "succession_interval"  # days between two sowings (or plantings) for a continuous harvest
    PLANT_SPACING = "plant_spacing"  # m between two plants in the row
    PLANTS_PER_SLOT = "plants_per_slot"  # plants (or seeds) per planting position; ``growing_method`` names the system
    CARE_INTERVAL = "care_interval"  # days between two rounds of a care task; ``care_rule`` names the care rule
    YIELD_PER_AREA = "yield_per_area"  # kg per m2 over one season (the context is in ``growing_method``)
    PLANT_HEIGHT = "plant_height"  # m, height of the plant as a source states it (not the slot growth height)
    GERMINATION_DAYS = "germination_days"  # days from sowing to emergence
    SEEDS_PER_CELL = "seeds_per_cell"  # seeds sown per raising cell, pot or sowing spot (``growing_method`` names it)
    # Crop temperatures (stage W3-F1), all in degC. Only the first fills a crop field (``climate.air_temperature_min``); the
    # others are read by ``core/crop_values.climate_values``. Day and night appear only where a source states them.
    AIR_TEMPERATURE_MIN_GROWTH = "air_temperature_min_growth"  # cardinal minimum air temperature: growth stops below it
    AIR_TEMPERATURE_OPTIMUM = "air_temperature_optimum"  # optimum air temperature range (no day/night split in the source)
    DAY_TEMPERATURE_OPTIMUM = "day_temperature_optimum"  # optimum day air temperature range (``growing_method`` names the stage)
    NIGHT_TEMPERATURE_MIN = "night_temperature_min"  # minimum night air temperature (``growing_method`` names the stage)
    # Planting-out thresholds (stage W3-F3a), degC, ``growing_method`` is "planting_out". Read by ``climate_values``; they fill no
    # crop field. A range is the span of sources that differ (lowest permissive to highest cautious), never an average.
    PLANT_OUT_NIGHT_MIN = "plant_out_night_min"  # night air temperature the nights should stay above when planting out
    PLANT_OUT_SOIL_MIN = "plant_out_soil_min"  # soil (root zone) temperature at least needed when planting out
    GERMINATION_TEMPERATURE_MIN = "germination_temperature_min"  # minimum temperature for seed germination (soil as a rule)
    # Stage R2 (verified research import). Temperatures in degC, read by ``climate_values`` like the ones above; ``growing_method``
    # names the stage ("" = the whole crop, "transplant_production", "vegetative", "flowering_fruiting").
    GERMINATION_TEMPERATURE_OPTIMUM = "germination_temperature_optimum"  # optimum (or ideal) temperature for seed germination
    NIGHT_TEMPERATURE_OPTIMUM = "night_temperature_optimum"  # optimum night air temperature (a set point, not a minimum)
    HEAT_STRESS_MAX = "heat_stress_max"  # air temperature above which the source reports that the crop does poorly
    ROOT_ZONE_TEMPERATURE_MIN = "root_zone_temperature_min"  # root zone or nutrient solution temperature, minimum
    ROOT_ZONE_TEMPERATURE_OPTIMUM = "root_zone_temperature_optimum"  # root zone or nutrient solution temperature, optimum
    ROOT_ZONE_TEMPERATURE_MAX = "root_zone_temperature_max"  # root zone or nutrient solution temperature, maximum
    # Stage R3 (research run LUECKEN), degC. The first is a numeric frost limit: the frost gate of the climate check reads it. The
    # second is information only (a killing temperature as a database states it) and never a switching point.
    FROST_TOLERANCE_MIN = "frost_tolerance_min"  # air temperature below which hardened plants are usually damaged (range: sources differ)
    FROST_KILL_TEMPERATURE = "frost_kill_temperature"  # temperature that kills the plant or its seedlings (``growing_method`` = stage)
    # Stage R4 (research run TOLERANZ): tolerance and damage quantities. They are limits, not optimum ranges, and each value states its
    # ``basis``: a limit measured in the nutrient solution may decide "not tolerated"; a value for the soil saturation extract (FAO ECe)
    # or the drainage never does (ECe is not the EC of a nutrient solution).
    EC_THRESHOLD = "ec_threshold"  # EC above which the yield starts to fall (mS/cm; with basis ``ec_soil_extract``: ECe of the FAO tables)
    EC_SLOPE = "ec_slope"  # yield loss in % per mS/cm above the threshold
    EC_DAMAGE = "ec_damage"  # EC at which visible damage or a strong yield loss is reported (mS/cm)
    PH_TOLERANCE_MIN = "ph_tolerance_min"  # pH below which deficiency or damage is described (not the optimum range)
    PH_TOLERANCE_MAX = "ph_tolerance_max"  # pH above which deficiency or damage is described (not the optimum range)
    NUTRIENT_B_MAX = "nutrient_b_max"  # toxicity limits in the nutrient solution, mg/L
    NUTRIENT_MN_MAX = "nutrient_mn_max"
    NUTRIENT_ZN_MAX = "nutrient_zn_max"
    NUTRIENT_CU_MAX = "nutrient_cu_max"
    NUTRIENT_NA_MAX = "nutrient_na_max"
    NUTRIENT_CL_MAX = "nutrient_cl_max"
    NH4_SHARE_MAX = "nh4_share_max"  # highest tolerable ammonium share of the total nitrogen, %
    VPD = "vpd"  # vapour pressure deficit, kPa (``humidity`` is the relative humidity in %)
    PLANTS_PER_M2 = "plants_per_m2"  # plants per m2 of growing area
    # Nutrient element targets of the nutrient solution in mg/L (stage R2). A source value belongs to one recipe: its
    # ``parameter_group`` (``group_id`` = one recipe of one source for one crop, stage and system; ``context`` = the recipe
    # name), its ``stage`` and ``system``. ``core/crop_values.nutrient_recipes`` reads the complete recipes.
    NUTRIENT_N = "nutrient_n"  # total nitrogen
    NUTRIENT_NO3_N = "nutrient_no3_n"  # nitrate nitrogen
    NUTRIENT_NH4_N = "nutrient_nh4_n"  # ammonium nitrogen
    NUTRIENT_P = "nutrient_p"
    NUTRIENT_K = "nutrient_k"
    NUTRIENT_CA = "nutrient_ca"
    NUTRIENT_MG = "nutrient_mg"
    NUTRIENT_S = "nutrient_s"
    NUTRIENT_FE = "nutrient_fe"
    NUTRIENT_MN = "nutrient_mn"
    NUTRIENT_ZN = "nutrient_zn"
    NUTRIENT_B = "nutrient_b"
    NUTRIENT_CU = "nutrient_cu"
    NUTRIENT_MO = "nutrient_mo"


#: The nutrient element quantities (mg/L), in the usual order of a recipe table.
NUTRIENT_QUANTITIES: tuple[Quantity, ...] = (
    Quantity.NUTRIENT_N, Quantity.NUTRIENT_NO3_N, Quantity.NUTRIENT_NH4_N, Quantity.NUTRIENT_P, Quantity.NUTRIENT_K,
    Quantity.NUTRIENT_CA, Quantity.NUTRIENT_MG, Quantity.NUTRIENT_S, Quantity.NUTRIENT_FE, Quantity.NUTRIENT_MN,
    Quantity.NUTRIENT_ZN, Quantity.NUTRIENT_B, Quantity.NUTRIENT_CU, Quantity.NUTRIENT_MO,
)  # fmt: skip


#: The tolerance and damage quantities of stage R4 (limits, not recipe targets: they are not nutrient element targets).
TOLERANCE_QUANTITIES: tuple[Quantity, ...] = (
    Quantity.EC_THRESHOLD, Quantity.EC_SLOPE, Quantity.EC_DAMAGE, Quantity.PH_TOLERANCE_MIN, Quantity.PH_TOLERANCE_MAX,
    Quantity.NUTRIENT_B_MAX, Quantity.NUTRIENT_MN_MAX, Quantity.NUTRIENT_ZN_MAX, Quantity.NUTRIENT_CU_MAX,
    Quantity.NUTRIENT_NA_MAX, Quantity.NUTRIENT_CL_MAX, Quantity.NH4_SHARE_MAX,
)  # fmt: skip


class ValueContext(StrEnum):
    """What kind of statement a source value is, where it is not a plain recommendation (stage R2; a value may have several).

    A source value without a context is a recommendation, guide value, typical value or official figure the source states
    for practice. Registry values (the values modules use as targets) are formed only from values without a context.
    """

    EXPERIMENT_SETTING = "experiment_setting"  # a condition a trial held constant (not a recommendation)
    EXPERIMENT_RESULT = "experiment_result"  # a result or best treatment of a trial (not a general recommendation)
    OBSERVED_CONDITION = "observed_condition"  # conditions measured or reported during a study or an observation planting
    MICROGREENS = "microgreens"  # holds for microgreens only, not for the grown crop
    SOIL_CULTURE = "soil_culture"  # soil or field culture, not hydroponics (named so by the verification)
    SOURCE_INCONSISTENT = "source_inconsistent"  # the source contradicts itself on this value


class ValueBasis(StrEnum):
    """What a value refers to (EC: total / addition / unknown; pH: solution / soil)."""

    EC_TOTAL = "ec_total"
    EC_ADDITION_TO_SOURCE_WATER = "ec_addition_to_source_water"
    EC_UNKNOWN = "ec_unknown"
    PH_NUTRIENT_SOLUTION = "ph_nutrient_solution"
    PH_SOIL = "ph_soil"
    # Stage R4: what a tolerance value (``TOLERANCE_QUANTITIES``) was measured in. Only ``EC_TOTAL`` (the solution as fed) and
    # ``PH_NUTRIENT_SOLUTION`` may decide "not tolerated"; the soil saturation extract (ECe) is information only.
    EC_SOIL_EXTRACT = "ec_soil_extract"  # electrical conductivity of the saturated soil extract (ECe), not of a nutrient solution
    EC_DRAINAGE = "ec_drainage"  # EC of the drainage or run-off
    PH_SUBSTRATE = "ph_substrate"


class LightClass(StrEnum):
    """Light demand of a crop."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FrostSensitivity(StrEnum):
    """Frost sensitivity (levels are an assumption, see report)."""

    SENSITIVE = "sensitive"
    MODERATE = "moderate"
    HARDY = "hardy"


class DayLengthResponse(StrEnum):
    """Photoperiodic response."""

    SHORT_DAY = "short_day"
    LONG_DAY = "long_day"
    NEUTRAL = "neutral"


class TimeReference(StrEnum):
    """Event a phase duration counts from."""

    SOWING = "sowing"
    GERMINATION = "germination"
    TRANSPLANTING = "transplanting"


class PhaseKind(StrEnum):
    """One-off or recurring phase."""

    SINGLE = "single"
    RECURRING = "recurring"


class PhaseArrangement(StrEnum):
    """Phase follows the others or runs in parallel."""

    SEQUENTIAL = "sequential"
    PARALLEL = "parallel"


class DemandUnit(StrEnum):
    """Unit of a demand or yield amount."""

    KG = "kg"
    PIECE = "piece"


class SourceKind(StrEnum):
    """Kind of a source."""

    UNIVERSITY = "university"
    TEXTBOOK = "textbook"
    JOURNAL = "journal"
    GOVERNMENT = "government"
    DATABASE = "database"
    VENDOR = "vendor"
    COMMUNITY = "community"


class FloweringType(StrEnum):
    """Flowering behaviour of a variety (strawberries): repeat-flowering types suit year-round hydroponics."""

    DAY_NEUTRAL = "day_neutral"
    EVERBEARING = "everbearing"  # remontant
    SHORT_DAY = "short_day"  # June-bearing, single crop


class GrowthForm(StrEnum):
    """Growth form of a variety (tomatoes)."""

    DETERMINATE = "determinate"
    INDETERMINATE = "indeterminate"
    DWARF = "dwarf"


class HydroponicSuitability(StrEnum):
    """What a source says about a variety in soilless culture."""

    RECOMMENDED = "recommended"  # explicitly recommended or rated for soilless/hydroponic culture
    TESTED = "tested"  # grown in a hydroponic or substrate trial, without a ranking
    NOT_RECOMMENDED = "not_recommended"  # explicitly advised against for protected or soilless culture


class CropTraitKind(StrEnum):
    """What a crop trait states (the values of each kind: ``TRAIT_VALUES``)."""

    PROPAGATION = "propagation"  # how a grower starts the crop
    GROWING_SYSTEM = "growing_system"  # a container or system the source rates the crop (or a variety) for
    SUPPORT = "support"  # the crop needs a support to climb or be tied to
    LIFE_CYCLE = "life_cycle"  # annual, biennial or perennial
    HARVEST_MODE = "harvest_mode"  # one harvest or repeated harvests (picking, cutting, outer leaves)
    POLLINATION = "pollination"  # what fruit set needs
    RECOMMENDATION = "recommendation"  # a variety list recommends the variety for a use
    FROST_SENSITIVITY = "frost_sensitivity"  # hardy, half-hardy ("moderate") or tender ("sensitive"): values of ``FrostSensitivity``
    PLANT_OUT_FROST_RULE = "plant_out_frost_rule"  # when to plant out relative to the last spring frost: ``PlantOutFrostRule``
    DAY_LENGTH_RESPONSE = "day_length_response"  # how day length acts on flowering or bolting: ``DayLengthResponse`` (stage R2)
    SALT_TOLERANCE_CLASS = "salt_tolerance_class"  # FAO class of the soil saturation extract (ECe), not a nutrient solution class (R4)


class PropagationMethod(StrEnum):
    """How a grower starts a crop (trait ``propagation``)."""

    SEED = "seed"  # sown, directly or to raise young plants
    YOUNG_PLANT = "young_plant"  # a young plant, bought or raised (transplant, potted or tray plant)
    FRIGO_PLANT = "frigo_plant"  # a cold-stored bare-root runner plant (strawberries)
    RUNNERS = "runners"  # own runners of healthy mother plants
    DIVISION = "division"
    CUTTINGS = "cuttings"
    LAYERING = "layering"


class GrowingSystem(StrEnum):
    """A container or system a source rates a crop for (trait ``growing_system``)."""

    TOWER = "tower"  # vertical tower (stacked pots or planting pockets)
    BUCKET = "bucket"  # Dutch (Bato) bucket
    GUTTER = "gutter"  # NFT gutter or channel
    TABLE = "table"  # ebb-and-flow table or tray
    RAFT = "raft"  # deep water culture: floating raft or deep flow
    SLAB = "slab"  # substrate slab or bag
    POT = "pot"  # pot, tub, balcony box or hanging basket
    HYDROPONIC = "hydroponic"  # recirculating hydroponics, the source names no system


class SystemRating(StrEnum):
    """How a source rates a crop for a growing system."""

    RECOMMENDED = "recommended"  # among the best options
    SUITED = "suited"  # named as suitable
    TESTED = "tested"  # grown in a trial in this system, without a rating
    PROBLEMATIC = "problematic"  # works only with problems or limits
    NOT_SUITED = "not_suited"


class SupportNeed(StrEnum):
    """What support a crop needs (trait ``support``)."""

    TRELLIS = "trellis"  # trained up a string, wire, stake or trellis


class LifeCycle(StrEnum):
    """Life cycle of a crop (trait ``life_cycle``)."""

    ANNUAL = "annual"
    BIENNIAL = "biennial"
    PERENNIAL = "perennial"


class PollinationNeed(StrEnum):
    """What fruit set needs (trait ``pollination``)."""

    NOT_NEEDED = "not_needed"  # sets fruit without pollination (parthenocarpic)
    AVOID = "avoid"  # pollination spoils the fruit: keep pollinators out
    INSECTS = "insects"  # bees or bumblebees pollinate
    ASSISTED = "assisted"  # by hand: vibrating, brushing or an electric pollinator


class Recommendation(StrEnum):
    """For what a variety list recommends a variety (trait ``recommendation``)."""

    HOBBY = "hobby"  # a variety list for hobby or home gardeners
    PROTECTED = "protected"  # greenhouse or tunnel cultivation
    FORCING = "forcing"  # winter forcing in pots


class HarvestMode(StrEnum):
    """Single harvest or continuous harvesting."""

    SINGLE = "single"
    CONTINUOUS = "continuous"


class PlantOutFrostRule(StrEnum):
    """When a source plants a crop out relative to the last spring frost (trait ``plant_out_frost_rule``; no numbers).

    A source's own margin ("two weeks after", "mid-May") stays in the trait note.
    """

    BEFORE_LAST_FROST = "before_last_frost"  # hardy: may go out before the last frost
    AROUND_LAST_FROST = "around_last_frost"  # around the date of the average last frost
    AFTER_LAST_FROST = "after_last_frost"  # only after the danger of frost has passed


class SaltToleranceClass(StrEnum):
    """Salt tolerance class of a crop (trait ``salt_tolerance_class``), as the FAO tables rate it for the soil saturation extract (ECe)."""

    SENSITIVE = "sensitive"
    MODERATELY_SENSITIVE = "moderately_sensitive"
    MODERATELY_TOLERANT = "moderately_tolerant"
    TOLERANT = "tolerant"


#: Trait kind -> the enum of its values.
TRAIT_VALUES: dict[CropTraitKind, type[StrEnum]] = {
    CropTraitKind.PROPAGATION: PropagationMethod,
    CropTraitKind.GROWING_SYSTEM: GrowingSystem,
    CropTraitKind.SUPPORT: SupportNeed,
    CropTraitKind.LIFE_CYCLE: LifeCycle,
    CropTraitKind.HARVEST_MODE: HarvestMode,
    CropTraitKind.POLLINATION: PollinationNeed,
    CropTraitKind.RECOMMENDATION: Recommendation,
    CropTraitKind.FROST_SENSITIVITY: FrostSensitivity,
    CropTraitKind.PLANT_OUT_FROST_RULE: PlantOutFrostRule,
    CropTraitKind.DAY_LENGTH_RESPONSE: DayLengthResponse,
    CropTraitKind.SALT_TOLERANCE_CLASS: SaltToleranceClass,
}


class LicenseStatus(StrEnum):
    """License clarification of a source."""

    CLARIFIED = "clarified"
    UNCLARIFIED = "unclarified"


class LightingMode(StrEnum):
    """Lighting of a parameter group."""

    CONSTANT = "constant"
    VARIABLE = "variable"


class CompanionRelation(StrEnum):
    """Companion planting relation."""

    GOOD = "good"
    BAD = "bad"


class ApprovalTargetKind(StrEnum):
    """What a control approval applies to."""

    CIRCUIT = "circuit"
    LIGHT_ZONE = "light_zone"
    #: Stage E2: an electric heat source of the greenhouse (target id = its key: ``greenhouse`` or an auxiliary heater id).
    HEATER = "heater"


#: Numeric crop fields the user may set or leave to the registry (all must not be negative).
CROP_VALUE_FIELDS: tuple[str, ...] = (
    "expected_yield_per_plant",
    "piece_weight",
    "portion_size",
    "harvest_begin_day",
    "harvest_duration_days",
    "total_growth_days",
    "dark_phase_hours",
    "demand_per_person_per_week",
    # stage R-int: values for the planting assistant
    "productive_years",
    "regrowth_interval_days",
    "succession_interval_days",
    "plant_spacing_m",
)


def _check_range(key: str, minimum: float | None, maximum: float | None) -> None:
    if minimum is not None and maximum is not None and minimum > maximum:
        raise ValidationFailed("range_min_greater_than_max", field=key, minimum=minimum, maximum=maximum)


@dataclass(slots=True, kw_only=True)
class ValueProvenance:
    """Source and evidence of one crop value (keyed by crop field name)."""

    source_id: str | None = None
    evidence_level: EvidenceLevel = EvidenceLevel.UNSET
    note: str = ""


@dataclass(slots=True, kw_only=True)
class SeasonalConditions:
    """Seasonal conditions; months are 1..12."""

    suitable_months: tuple[int, ...] = ()
    #: Months in which the crop can be harvested in protected cultivation; empty = unknown (all months allowed).
    harvest_months: tuple[int, ...] = ()
    day_length_min: float | None = None  # h
    day_length_max: float | None = None  # h
    temperature_min: float | None = None  # degC
    temperature_max: float | None = None  # degC


@dataclass(slots=True, kw_only=True)
class ClimateData:
    """Climate limits of a crop."""

    air_temperature_min: float | None = None  # degC
    air_temperature_max: float | None = None  # degC
    root_zone_temperature_min: float | None = None  # degC
    root_zone_temperature_max: float | None = None  # degC
    frost_sensitivity: FrostSensitivity | None = None
    day_length_response: DayLengthResponse | None = None
    #: Stage B2: the user's own numeric frost limit (degC, the lowest inside temperature the crop takes); the registry never fills
    #: it (its sourced limit is the registry quantity ``frost_tolerance_min``). Set, it is the frost gate of the climate check.
    frost_limit: float | None = None  # degC


@dataclass(slots=True, kw_only=True)
class CareRule:
    """Care rule as data (e.g. pollination aid, pinching out).

    A registry rule has no interval of its own: a sourced interval is a registry value of the quantity ``care_interval``
    that names the rule key (``RegistryValue.care_rule``), else a labelled developer default applies
    (``core/care_defaults.py``).
    """

    key: str = ""
    text: str = ""
    interval_days: float | None = None
    source_id: str | None = None  # where the rule comes from (registry rules); None for own rules
    note: str = ""  # what the source says beyond the text, e.g. differing frequencies
    #: The rule holds only for varieties of these growth forms (e.g. suckering only for indeterminate tomatoes); empty =
    #: for every variety.
    growth_forms: tuple[GrowthForm, ...] = ()


@dataclass(slots=True, kw_only=True)
class CropTrait:
    """One categorical statement of one source about a crop or one of its varieties (no numbers: those are source values).

    ``value`` is a value of the enum ``TRAIT_VALUES[kind]`` (as text). ``variety`` names the variety the source states it
    for (like ``SourceValue.variety``), ``scope`` the type or use the source means in its own words (e.g. "baby leaf",
    "cherry tomatoes"), ``growth_forms`` limits it to varieties of these growth forms. Statements of different sources
    stay side by side, also when they disagree. Traits come only from the registry (the registry schema checks the value
    against the kind and that only a growing system has a rating).
    """

    kind: CropTraitKind = CropTraitKind.PROPAGATION
    value: str = ""
    rating: SystemRating | None = None  # growing systems only
    variety: str | None = None
    scope: str = ""
    growth_forms: tuple[GrowthForm, ...] = ()
    source_id: str | None = None
    evidence_level: EvidenceLevel = EvidenceLevel.UNSET
    note: str = ""


@dataclass(slots=True, kw_only=True)
class CompanionRule:
    """Companion planting rule towards another crop."""

    other_crop_id: str = ""
    relation: CompanionRelation = CompanionRelation.GOOD
    note: str = ""


@dataclass(slots=True, kw_only=True)
class Phase(Record):
    """Growth phase. Target values are references to registry values (ids).

    ``key`` is the stable key of the phase within its crop (or variety): phase changes, phase reminders and recipes
    refer to it, so renaming the phase keeps those references (see ``core/phases.py``). ``""`` only in data of older
    versions; it is filled from the name when a document is loaded.
    """

    key: str = ""
    duration_days: float | None = None  # None = open
    time_reference: TimeReference = TimeReference.SOWING
    kind: PhaseKind = PhaseKind.SINGLE
    arrangement: PhaseArrangement = PhaseArrangement.SEQUENTIAL
    target_ph_ref: str | None = None
    target_ec_ref: str | None = None
    dli_ref: str | None = None
    temperature_min_ref: str | None = None
    temperature_max_ref: str | None = None
    #: Vertical growth height in m while the phase lasts, signed (positive = up, negative = hanging); None = not set.
    growth_height_m: float | None = None


@dataclass(slots=True, kw_only=True)
class Crop(Record):
    """Crop. ``name`` is the display name; the scientific name is unique but changeable.

    Community statistics are computed and not stored.
    """

    scientific_name: str = ""
    #: First library level (fruit, vegetable, ...); ``None`` = not classified. The crop is the second level, its
    #: ``CropVariety`` records are the third.
    group: CropGroup | None = None
    former_scientific_names: tuple[str, ...] = ()  # synonyms after renaming
    common_names_de: tuple[str, ...] = ()  # first entry = main name
    common_names_en: tuple[str, ...] = ()
    varieties: tuple[str, ...] = ()
    phases: tuple[Phase, ...] = ()
    total_growth_days: float | None = None
    harvest_begin_day: float | None = None  # days from sowing
    harvest_duration_days: float | None = None
    harvest_mode: HarvestMode | None = None
    first_harvest_day: float | None = None  # time mark, days from sowing
    full_yield_day: float | None = None  # time mark, days from sowing
    crop_end_day: float | None = None  # time mark, days from sowing
    expected_yield_per_plant: float | None = None  # kg
    #: Superseded by ``group`` (developer decision 6: the category of demands and supply targets is the crop group).
    #: Kept so that stored data and the registry file still load; not read any more.
    category: str = ""
    piece_weight: float | None = None  # kg
    portion_size: float | None = None  # kg per portion, for the portion calculator of the demand planning
    demand_per_person_per_week: float | None = None  # rule of thumb
    demand_unit: DemandUnit | None = None
    demand_evidence_level: EvidenceLevel = EvidenceLevel.UNSET
    seasonal: SeasonalConditions = field(default_factory=SeasonalConditions)
    light_class: LightClass | None = None
    climate: ClimateData = field(default_factory=ClimateData)
    dark_phase_hours: float | None = None  # h
    #: Vertical growth space in m, signed: positive = grows or climbs up from the slot, negative = hangs down.
    #: ``None`` = not set (unknown, never 0). Used by module B to block neighbouring slots of a column.
    growth_height_m: float | None = None
    base_temperature: float | None = None  # degC, for degree days
    # stage R-int, values for the planting assistant (own value first, else the registry value; None = unknown)
    productive_years: float | None = None  # years a perennial planting stays productive before it is replaced or renewed
    regrowth_interval_days: float | None = None  # days from one cut to the next
    succession_interval_days: float | None = None  # days between two sowings for a continuous harvest
    plant_spacing_m: float | None = None  # m between two plants in the row
    care_rules: tuple[CareRule, ...] = ()
    companion_rules: tuple[CompanionRule, ...] = ()
    #: Categorical facts with their sources (propagation, growing systems, support, life cycle, harvest mode,
    #: pollination, variety recommendations); registry only, no numbers.
    traits: tuple[CropTrait, ...] = ()
    registry_note: str = ""  # read-only for the user
    from_registry: bool = False
    removed_from_registry: bool = False
    provenance: dict[str, ValueProvenance] = field(default_factory=dict)  # by field name
    # Stage PR: the user's own values beside the registry ones (never overwritten by a registry refresh). Provenance "user"
    # sits in ``provenance`` under the field name; ``None`` / ``""`` = not set.
    user_name_de: str = ""
    user_name_en: str = ""
    user_propagation_days: float | None = None  # days of the propagation phase, own value (wins over the registry phase)
    user_propagation_reference: TimeReference | None = None  # what the own propagation duration counts from

    def validate(self) -> None:
        """Check basic rules."""
        if not self.scientific_name.strip():
            raise ValidationFailed("scientific_name_required")
        if self.user_propagation_days is not None and self.user_propagation_days <= 0:
            raise ValidationFailed("value_not_positive", field="user_propagation_days", value=self.user_propagation_days)
        if self.user_propagation_reference is TimeReference.TRANSPLANTING:
            raise ValidationFailed("propagation_reference_invalid", value=TimeReference.TRANSPLANTING.value)
        for key in CROP_VALUE_FIELDS:
            value = getattr(self, key)
            if value is not None and value < 0:
                raise ValidationFailed("value_negative", field=key, value=value)
        if self.dark_phase_hours is not None and self.dark_phase_hours > 24:  # noqa: PLR2004
            raise ValidationFailed("value_out_of_range", field="dark_phase_hours", value=self.dark_phase_hours)
        for month in (*self.seasonal.suitable_months, *self.seasonal.harvest_months):
            if not 1 <= month <= 12:  # noqa: PLR2004
                raise ValidationFailed("month_out_of_range", month=month)
        _check_range("day_length", self.seasonal.day_length_min, self.seasonal.day_length_max)
        _check_range("temperature", self.seasonal.temperature_min, self.seasonal.temperature_max)
        c = self.climate
        _check_range("air_temperature", c.air_temperature_min, c.air_temperature_max)
        _check_range("root_zone_temperature", c.root_zone_temperature_min, c.root_zone_temperature_max)


@dataclass(slots=True, kw_only=True)
class CropVariety(Record):
    """A named variety of a crop (third library level); ``name`` is the variety name, e.g. a tomato cultivar.

    Growth values here replace those of the crop for plantings of this variety: ``phases`` with growth heights if
    given, else ``growth_height_m``. Both ``None``/empty = the variety states nothing and the crop values apply.
    """

    crop_id: str = ""
    growth_habit: str = ""  # free text from the source, e.g. "determinate", "indeterminate", "trailing"
    growth_height_m: float | None = None  # m, signed (positive = up, negative = hanging); None = not set
    phases: tuple[Phase, ...] = ()
    #: Traits for filtering, each with its source in ``provenance`` (keyed by the trait name); None = not stated.
    flowering_type: FloweringType | None = None
    growth_form: GrowthForm | None = None
    hydroponic_suitability: HydroponicSuitability | None = None
    #: The sources disagree on a trait (named in ``provenance``): the trait stays None or carries the majority reading.
    trait_conflicts: tuple[str, ...] = ()
    provenance: dict[str, ValueProvenance] = field(default_factory=dict)
    registry_note: str = ""
    from_registry: bool = False
    removed_from_registry: bool = False
    #: True while the variety is archived because its crop was archived (hidden) with it: restoring the crop restores
    #: exactly these varieties, not one the user had archived on its own before.
    archived_with_crop: bool = False

    def validate(self) -> None:
        """A variety needs a name and its crop."""
        if not self.name.strip():
            raise ValidationFailed("name_required")
        if not self.crop_id:
            raise ValidationFailed("crop_required")


@dataclass(slots=True, kw_only=True)
class Source(Record):
    """Source of values (``name`` is the source name; ``id`` is the identifier)."""

    url: str = ""
    kind: SourceKind | None = None
    origin_source_id: str | None = None  # if derived from another source
    license_status: LicenseStatus = LicenseStatus.UNCLARIFIED
    license_note: str = ""  # the licence or rights statement as found at the source ("" = not recorded)
    license_url: str = ""
    retrieved_on: date | None = None


@dataclass(slots=True, kw_only=True)
class ParameterGroup:
    """Values the source states as one programme, with shared context."""

    group_id: str = ""
    context: str = ""
    lighting: LightingMode | None = None


@dataclass(slots=True, kw_only=True)
class SourceValue(Record):
    """One value from one source; several per quantity stay side by side. Missing = unknown."""

    crop_id: str = ""
    variety: str | None = None
    phase_id: str | None = None
    quantity: Quantity = Quantity.OTHER
    minimum: float | None = None  # internal unit
    maximum: float | None = None
    unit: str = ""  # internal unit of minimum/maximum
    original_minimum: float | None = None  # as stated in the source
    original_maximum: float | None = None
    original_unit: str = ""
    basis: ValueBasis | None = None
    growing_method: str = ""
    medium: str = ""
    #: Quantity ``care_interval``: the key of the care rule of the crop the interval belongs to ("" for other quantities).
    care_rule: str = ""
    parameter_group: ParameterGroup | None = None
    source_id: str | None = None
    source_checked_on: date | None = None  # check date stated by the source
    validation_marks: frozenset[ValidationMark] = frozenset()
    evidence_level: EvidenceLevel = EvidenceLevel.UNSET
    note: str = ""
    #: Stage R2: the stage and the system the source states the value for ("" = not stated). Stage: ``seedling``,
    #: ``vegetative``, ``flowering_fruiting``, ``whole_crop``, ``planting_out``; system: ``tower``, ``dutch_bucket``, ``nft``,
    #: ``dwc``, ``kratky``, ``substrate``, ``soil``, ``field``, ``greenhouse``.
    stage: str = ""
    system: str = ""
    #: Confidence of the research that found the value: ``high`` (primary source, unambiguous), ``medium`` (secondary source or
    #: conversion), ``low``; "" = not stated (values of the first releases). Always stored with the value, never dropped.
    confidence: str = ""
    #: What kind of statement it is where it is not a plain recommendation (experiment setting or result, microgreens only ...).
    context: tuple[ValueContext, ...] = ()

    def validate(self) -> None:
        """Minimum must not exceed maximum."""
        _check_range(str(self.quantity), self.minimum, self.maximum)


@dataclass(slots=True, kw_only=True)
class RegistryValue(Record):
    """Value chosen by the maintainer from source values.

    ``variety_id`` set: the value of one variety; it replaces the crop-wide value of the same quantity for plantings of
    that variety (developer decision 36). ``flowering_types`` set: the crop-wide value holds only for varieties of these
    flowering types (e.g. the dark period of day-neutral and everbearing strawberries); for any other variety, and
    without a variety of known type, it does not apply.
    """

    crop_id: str = ""
    variety_id: str | None = None
    flowering_types: tuple[FloweringType, ...] = ()
    phase_id: str | None = None
    growing_method: str = ""
    quantity: Quantity = Quantity.OTHER
    minimum: float | None = None
    maximum: float | None = None
    unit: str = ""
    basis: ValueBasis | None = None
    #: Quantity ``care_interval``: the key of the care rule of the crop the interval belongs to ("" for other quantities).
    care_rule: str = ""
    source_value_ids: tuple[str, ...] = ()
    rationale: str = ""  # maintainer's reason for the selection
    registry_version: str | None = None

    def validate(self) -> None:
        """Minimum must not exceed maximum."""
        _check_range(str(self.quantity), self.minimum, self.maximum)


@dataclass(slots=True, kw_only=True)
class RegistryCheckMarks(Record):
    """The marks the register checker computed at its last run, kept beside the source values (stage B2). One record per household.

    The marks are not written into the source values themselves: a shipped source value changed in the repository is stored as a
    whole and then wins over every later release of that value (``core/registry/merge.py`` refreshes only crops and varieties), so
    a stored mark would freeze the number of the release it was computed for; and the offline copy is read-only. ``marks`` maps a
    source value id to the computed marks (``ValidationMark`` values, sorted); a value without a computed mark is not listed.
    The stored marks of a source value (``SourceValue.validation_marks``, from the register) stay apart and are never merged.
    """

    registry_version: str = ""
    checked_at: datetime | None = None
    marks: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(slots=True, kw_only=True)
class PersonalCropNote(Record):
    """Own note on a crop. Local only, never transmitted."""

    crop_id: str = ""
    variety: str | None = None
    text: str = ""


@dataclass(slots=True, kw_only=True)
class OwnTarget:
    """Own target range of a user (instead of registry values)."""

    quantity: Quantity = Quantity.OTHER
    minimum: float | None = None
    maximum: float | None = None
    unit: str = ""


@dataclass(slots=True, kw_only=True)
class ControlApproval(Record):
    """Local approval for automatic control. Logged, never a professional validation."""

    target_kind: ApprovalTargetKind = ApprovalTargetKind.CIRCUIT
    target_id: str = ""  # circuit or light zone id
    crop_id: str = ""
    phase_id: str | None = None
    registry_value_ids: tuple[str, ...] = ()
    registry_version: str | None = None
    own_targets: tuple[OwnTarget, ...] = ()
    #: Stage RC: a request is stored first (``approved_at`` None = pending); the grant sets ``approved_by`` and ``approved_at``.
    requested_by: str = ""
    requested_at: datetime | None = None
    approved_by: str = ""
    approved_at: datetime | None = None
    revoked: bool = False
    revoked_at: datetime | None = None
    revoked_by: str = ""

    @property
    def state(self) -> str:
        """``revoked``, ``granted`` (approved and not revoked) or ``requested`` (pending)."""
        if self.revoked:
            return "revoked"
        return "granted" if self.approved_at is not None else "requested"

    @property
    def is_granted(self) -> bool:
        """Only a granted, not revoked, not archived approval counts for a consumer; a request alone does not."""
        return self.approved_at is not None and not self.revoked and not self.archived

    def validate(self) -> None:
        """Approval needs registry values or own targets; own ranges must be ordered."""
        if not self.registry_value_ids and not self.own_targets:
            raise ValidationFailed("approval_without_targets")
        for target in self.own_targets:
            _check_range(str(target.quantity), target.minimum, target.maximum)


@dataclass(slots=True, kw_only=True)
class ControlApprovalEvent(Record):
    """One line of the approval log (stage RC): a keyed text with its parameters, who and when. Append-only history.

    ``key`` is a text key of the core (``registry.approval_requested`` ...) and ``params`` its parameters, so the panel shows
    the line in the language of the user. The log is never deleted or edited; an approval itself is archived, not deleted.
    """

    approval_id: str = ""
    action: str = ""  # requested | granted | revoked
    at: datetime | None = None
    by: str = ""
    key: str = ""
    params: dict[str, str] = field(default_factory=dict)
    registry_version: str | None = None
