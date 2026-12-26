"""Default values of the disease-risk rules (module G). Every value is changeable per greenhouse.

A user override is stored on ``Greenhouse.disease_thresholds`` under the key ``<rule>.<field>`` (fields ``threshold``,
``hours``, ``severity``, and for the rules with a day/night choice ``night_only`` as 1.0/0.0) or under a global key such
as ``leaf_air_offset_k`` or ``max_hold_minutes``; a missing key means the default here.

Provenance kinds:
- ``sourced_rule_of_thumb``: a plant or physics rule of thumb from a named source.
- ``developer_default``: a behaviour setting chosen by the developer (dwell hours, severity, derived margins).

Evidence marks: ``confirmed`` (source read and re-checked), ``not_conclusively_checkable`` (only a search summary, a
single secondary source or a failed fetch; use as a starting point only), ``not_applicable`` (developer default).
None of these is a diagnosis; the result of the module is an estimate labelled "rule of thumb".
"""

from __future__ import annotations

from dataclasses import dataclass
from .texts import note

__all__ = ["DEFAULTS", "RULES", "RuleSpec", "ThresholdDefault"]

SOURCED = "sourced_rule_of_thumb"
DEVELOPER = "developer_default"
CONFIRMED = "confirmed"
UNCHECKED = "not_conclusively_checkable"
NOT_APPLICABLE = "not_applicable"

SIGROW = "https://sigrow.com/vpd-calculator/"
VIRGINIA = "https://www.pubs.ext.vt.edu/content/dam/pubs_ext_vt_edu/spes/spes-820/SPES-820.pdf"
MSU = "https://www.canr.msu.edu/news/why_should_greenhouse_growers_pay_attention_to_vapor_pressure_deficit_and_n"
PNW = "https://pnwhandbooks.org/node/2499"
ATLAS = "https://atlas-scientific.com/blog/hydroponic-root-rot/"
UTS = "https://opus.lib.uts.edu.au/handle/10453/36864"
DEW = "https://ucanr.edu/node/100836"


@dataclass(frozen=True, slots=True)
class ThresholdDefault:
    """One default value with its provenance."""

    key: str
    value: float
    unit: str
    provenance_kind: str
    source_url: str | None
    evidence: str
    note: str = ""


@dataclass(frozen=True, slots=True)
class RuleSpec:
    """One rule: which quantity is compared how. Threshold, hours and severity come from ``DEFAULTS``/overrides."""

    key: str
    quantity: str  # rh | vpd | dew_margin | solution_temp
    comparison: str  # "above" (value >= threshold) or "below" (value < threshold; "at or below" for dew_margin)
    category: str  # disease | stress | root_rot
    description: str


def _d(key, value, unit, kind, url, evidence, note=""):  # noqa: ANN001, ANN202
    return ThresholdDefault(key, value, unit, kind, url, evidence, note)


RULES: tuple[RuleSpec, ...] = (
    RuleSpec("rh_high_watch", "rh", "above", "disease", note("safety.rule_rh_high_watch")),
    RuleSpec("rh_high_high", "rh", "above", "disease", note("safety.rule_rh_high_high")),
    RuleSpec("dew_margin_watch", "dew_margin", "below", "disease", note("safety.rule_dew_margin_watch")),
    RuleSpec("dew_condensation_watch", "dew_margin", "below", "disease", note("safety.rule_dew_condensation_watch")),
    RuleSpec("dew_condensation_high", "dew_margin", "below", "disease", note("safety.rule_dew_condensation_high")),
    RuleSpec("vpd_low_watch", "vpd", "below", "disease", note("safety.rule_vpd_low_watch")),
    RuleSpec("vpd_low_high", "vpd", "below", "disease", note("safety.rule_vpd_low_high")),
    RuleSpec("vpd_high_watch", "vpd", "above", "stress", note("safety.rule_vpd_high_watch")),
    RuleSpec("solution_temp_watch", "solution_temp", "above", "root_rot", note("safety.rule_solution_temp_watch")),
    RuleSpec("solution_temp_high", "solution_temp", "above", "root_rot", note("safety.rule_solution_temp_high")),
)

#: Severity values: 1 = watch, 2 = high.
SEVERITY_WATCH = 1
SEVERITY_HIGH = 2

_HOURS_NOTE = "dwell time chosen by the developer; no source gives 'RH over X for Y hours'"

DEFAULTS: dict[str, ThresholdDefault] = {
    d.key: d
    for d in (
        _d("leaf_air_offset_k", 2.0, "K", DEVELOPER, SIGROW, CONFIRMED,
           "midpoint of the sourced 1-3 K a transpiring canopy runs below air; the real offset may be smaller; 0 = leaf like air"),
        _d("max_hold_minutes", 90.0, "min", DEVELOPER, None, NOT_APPLICABLE,
           "longest time a reading is held until the next one; beyond it the value counts as missing (stuck or silent "
           "sensor). Raise it for sensors that only report on change"),
        # Air humidity.
        _d("rh_high_watch.threshold", 85.0, "% RH", SOURCED, VIRGINIA, UNCHECKED,
           "extension figures: leaf mould favoured at 85 % and above, Botrytis severe at 90 % and above; search summaries only"),
        _d("rh_high_watch.hours", 4.0, "h", DEVELOPER, None, NOT_APPLICABLE, _HOURS_NOTE),
        _d("rh_high_watch.severity", SEVERITY_WATCH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("rh_high_watch.night_only", 1.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "night-only is a developer choice (fungal wetness builds up at night); applied only when a night definition is supplied"),
        _d("rh_high_high.threshold", 90.0, "% RH", SOURCED, VIRGINIA, UNCHECKED, "Botrytis severe at 90 % and above (search summary)"),
        _d("rh_high_high.hours", 4.0, "h", DEVELOPER, None, NOT_APPLICABLE, _HOURS_NOTE),
        _d("rh_high_high.severity", SEVERITY_HIGH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("rh_high_high.night_only", 1.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "night-only is a developer choice (fungal wetness builds up at night); applied only when a night definition is supplied"),
        # Dew-point margin: leaf temperature minus dew point, in K.
        _d("dew_margin_watch.threshold", 2.0, "K", DEVELOPER, DEW, UNCHECKED,
           "derived from a worked example (85 % RH, about 3 K margin), not a sourced value"),
        _d("dew_margin_watch.hours", 4.0, "h", DEVELOPER, None, NOT_APPLICABLE),
        _d("dew_margin_watch.severity", SEVERITY_WATCH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("dew_margin_watch.night_only", 1.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "night-only is a developer choice (fungal wetness builds up at night); applied only when a night definition is supplied"),
        _d("dew_condensation_watch.threshold", 0.0, "K", SOURCED, DEW, UNCHECKED, "physics: condensation when leaf temperature <= dew point"),
        _d("dew_condensation_watch.hours", 4.0, "h", SOURCED, PNW, UNCHECKED, "Botrytis needs about 4-8 h continuous wetness (search summary)"),
        _d("dew_condensation_watch.severity", SEVERITY_WATCH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("dew_condensation_watch.night_only", 1.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "night-only is a developer choice (fungal wetness builds up at night); applied only when a night definition is supplied"),
        _d("dew_condensation_high.threshold", 0.0, "K", SOURCED, DEW, UNCHECKED, "physics: condensation when leaf temperature <= dew point"),
        _d("dew_condensation_high.hours", 8.0, "h", SOURCED, PNW, UNCHECKED, "Botrytis needs about 4-8 h continuous wetness (search summary)"),
        _d("dew_condensation_high.severity", SEVERITY_HIGH, "level", DEVELOPER, None, NOT_APPLICABLE),
        # Developer decision 10 (2026-10-26): all hours count by default, like vpd_low_*. Around midsummer the night at
        # 52.5 N lasts only about 7.4 h, shorter than the 8 h hold, so a night-only rule could not decide from about May
        # to July. The sourced 8 h hold stays; setting 1 restores the night-only count.
        _d("dew_condensation_high.night_only", 0.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "counted at any time of day by default (developer choice): a short summer night is shorter than the 8 h hold, "
           "so a night-only count could not decide then"),
        # Air VPD.
        _d("vpd_low_watch.threshold", 0.5, "kPa", SOURCED, MSU, UNCHECKED, "finishing crops should stay above 0.5 kPa (search summary only)"),
        _d("vpd_low_watch.hours", 8.0, "h", DEVELOPER, None, NOT_APPLICABLE, "humid nights are common, so only long spells count"),
        _d("vpd_low_watch.severity", SEVERITY_WATCH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("vpd_low_watch.night_only", 0.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "counted at any time of day by default (developer choice)"),
        _d("vpd_low_high.threshold", 0.3, "kPa", SOURCED, SIGROW, CONFIRMED, "below 0.3 kPa the air is near its dew point; condensation and Botrytis"),
        _d("vpd_low_high.hours", 8.0, "h", DEVELOPER, None, NOT_APPLICABLE),
        _d("vpd_low_high.severity", SEVERITY_HIGH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("vpd_low_high.night_only", 0.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "counted at any time of day by default (developer choice)"),
        _d("vpd_high_watch.threshold", 1.5, "kPa", SOURCED, SIGROW, CONFIRMED, "above 1.5 kPa stomata close; crop dependent"),
        _d("vpd_high_watch.hours", 4.0, "h", DEVELOPER, None, NOT_APPLICABLE),
        _d("vpd_high_watch.severity", SEVERITY_WATCH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("vpd_high_watch.night_only", 0.0, "flag", DEVELOPER, None, NOT_APPLICABLE,
           "counted at any time of day by default (developer choice)"),
        # Nutrient solution temperature.
        _d("solution_temp_watch.threshold", 22.0, "degC", SOURCED, UTS, UNCHECKED,
           "root disease seen in lettuce at 22-27 degC but not at 16-18 degC; species dependent, no hard limit"),
        _d("solution_temp_watch.hours", 2.0, "h", DEVELOPER, None, NOT_APPLICABLE, "solution temperature changes slowly"),
        _d("solution_temp_watch.severity", SEVERITY_WATCH, "level", DEVELOPER, None, NOT_APPLICABLE),
        _d("solution_temp_high.threshold", 25.0, "degC", SOURCED, ATLAS, UNCHECKED, "pathogen risk rises sharply above about 24 degC (vendor blog)"),
        _d("solution_temp_high.hours", 2.0, "h", DEVELOPER, None, NOT_APPLICABLE),
        _d("solution_temp_high.severity", SEVERITY_HIGH, "level", DEVELOPER, None, NOT_APPLICABLE),
    )
}
