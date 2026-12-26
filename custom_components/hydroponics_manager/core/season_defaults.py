"""Developer defaults of the season mode recommendation (module C). Pure data, no Home Assistant imports.

These are behaviour thresholds chosen by the developer, NOT plant or physics facts and not measured values. They are
labelled ``DEVELOPER_DEFAULT`` in every result and are replaced per mode by ``SeasonMode.rules`` stored by the user
(``SeasonRules``); a stored part wins, an unset part falls back to the default here. Defaults are attached here, not in
``presets/season_modes.json``, because the presets must stay unset (``tests/core/test_presets.py``).

Design of the defaults (hysteresis: the exit threshold differs from the enter threshold):

* Overwintering is entered when the outdoor forecast daily minimum is below 0 degC on at least 2 of the next 7 days, or
  when the daylight DLI of the next 7 days (mean) cannot reach the DLI target even with the lamps. It is left when the
  7 forecast days have a minimum of at least 1 degC and the DLI target is reachable with a reserve of 1 mol/m2/d.
* Transition: one of the two criteria is short but heat or light can make up for it: the forecast minimum falls below
  the crops' minimum air temperature plus margin (heating needed), or daylight alone does not reach the DLI target
  (lamps needed).
* Pause: from overwintering, when frost persists and no crop is planned or active.
* A mode change needs a minimum dwell of 3 days since the last change.
"""

from __future__ import annotations

from .model.greenhouse import SeasonCondition, SeasonRules

__all__ = [
    "DEFAULT_MIN_DWELL_DAYS",
    "DEFAULT_REQUIRED_MARGIN_K",
    "DEVELOPER_DEFAULT",
    "SIGNALS",
    "USER",
    "default_rules",
]

DEVELOPER_DEFAULT = "developer default"
USER = "user"

DEFAULT_MIN_DWELL_DAYS = 3.0
DEFAULT_REQUIRED_MARGIN_K = 2.0  # margin on the crops' minimum air temperature (K)

FORECAST_MIN = "forecast_min_temperature_c"  # daily outdoor minimum from a forecast (degC)
OUTDOOR_MEAN = "outdoor_temperature_mean_c"  # daily mean of the assigned outdoor temperature sensor (degC)
DAYLIGHT_DLI = "daylight_dli_mean"  # daylight DLI per day (mol/m2/d)
REQUIRED_MIN = "required_min_temperature_c"  # scalar: highest air_temperature_min of the crops plus margin (degC)
FORECAST_MARGIN = "forecast_min_margin_k"  # daily forecast minimum minus required minimum (K)
DLI_GAP = "dli_gap_before_lamps"  # daily DLI target minus daylight DLI (mol/m2/d); > 0 means lamps are needed
DLI_UNFILLED = "dli_unfilled_gap"  # daily DLI target minus daylight DLI minus lamp capacity; > 0 means unreachable
PLANNED_CROPS = "planned_crop_count"  # scalar: active and planned plantings

SIGNALS = (FORECAST_MIN, OUTDOOR_MEAN, DAYLIGHT_DLI, REQUIRED_MIN, FORECAST_MARGIN, DLI_GAP, DLI_UNFILLED, PLANNED_CROPS)

MAIN = "preset:season_main"
TRANSITION = "preset:season_transition"
OVERWINTERING = "preset:season_overwintering"
PAUSE = "preset:season_pause"

_FROST_DAYS = SeasonCondition(
    signal=FORECAST_MIN, aggregate="days_matching", window_days=7, comparator="<", threshold=0.0, min_days=2
)

_DEFAULTS: dict[str, SeasonRules] = {
    MAIN: SeasonRules(priority=10, fallback=True, min_dwell_days=DEFAULT_MIN_DWELL_DAYS),
    TRANSITION: SeasonRules(
        priority=20,
        enter_combine="any",
        enter_conditions=(
            SeasonCondition(signal=FORECAST_MARGIN, aggregate="min", window_days=7, comparator="<", threshold=0.0),
            SeasonCondition(signal=DLI_GAP, aggregate="mean", window_days=7, comparator=">", threshold=0.0),
        ),
        exit_combine="all",
        exit_conditions=(
            SeasonCondition(signal=FORECAST_MARGIN, aggregate="min", window_days=7, comparator=">=", threshold=1.0),
            SeasonCondition(signal=DLI_GAP, aggregate="mean", window_days=7, comparator="<=", threshold=-1.0),
        ),
        min_dwell_days=DEFAULT_MIN_DWELL_DAYS,
    ),
    OVERWINTERING: SeasonRules(
        priority=30,
        enter_combine="any",
        enter_conditions=(
            _FROST_DAYS,
            SeasonCondition(signal=DLI_UNFILLED, aggregate="mean", window_days=7, comparator=">", threshold=0.0),
        ),
        exit_combine="all",
        exit_conditions=(
            SeasonCondition(signal=FORECAST_MIN, aggregate="min", window_days=7, comparator=">=", threshold=1.0),
            SeasonCondition(signal=DLI_UNFILLED, aggregate="mean", window_days=7, comparator="<=", threshold=-1.0),
        ),
        min_dwell_days=DEFAULT_MIN_DWELL_DAYS,
    ),
    PAUSE: SeasonRules(
        priority=40,
        enter_combine="all",
        enter_from_mode_ids=(OVERWINTERING,),
        enter_conditions=(
            _FROST_DAYS,
            SeasonCondition(signal=PLANNED_CROPS, aggregate="max", window_days=1, comparator="<=", threshold=0.0),
        ),
        exit_combine="any",
        exit_conditions=(
            SeasonCondition(signal=PLANNED_CROPS, aggregate="max", window_days=1, comparator=">=", threshold=1.0),
            SeasonCondition(signal=FORECAST_MIN, aggregate="min", window_days=7, comparator=">=", threshold=1.0),
        ),
        min_dwell_days=DEFAULT_MIN_DWELL_DAYS,
    ),
}


def default_rules(mode_id: str) -> SeasonRules | None:
    """Return the developer default rules of a preset season mode, or ``None`` for a mode without defaults."""
    return _DEFAULTS.get(mode_id)
