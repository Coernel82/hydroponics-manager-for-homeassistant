"""Developer defaults for the intervals of registry care rules (pure, no Home Assistant; developer decision 35).

The care rules of the registry carry no interval themselves (no numbers in a crop entry). A sourced interval is a
registry value of the quantity ``care_interval`` naming the rule (stage R-int, ``core/crop_values.care_intervals``); it
is passed in as ``sourced``. So that phase reminders can repeat a task, a registry rule without a sourced interval gets
a developer default here: a behaviour setting, not a plant fact. It is labelled "developer default" wherever it is
shown and is overridden by an own rule with the same key and an interval (``set_crop_values``, care rules). ``None``
marks a one-off task (no repetition). Own rules without an interval stay without one: the user decided.
"""

from __future__ import annotations

from typing import Any

__all__ = ["CARE_INTERVAL_CROP_DEFAULTS", "CARE_INTERVAL_DEFAULTS", "DEVELOPER_DEFAULT", "care_interval"]

#: Label of a value that is a developer default (shown with the value).
DEVELOPER_DEFAULT = "developer default"

#: Developer defaults per care rule key (days). Reasons:
#: - pollination 2: the owner's example; every other day lies within what the tomato sources say (daily, every other
#:   day, at least three days a week) and matches the strawberry source (daily or every other day).
#: - suckering, tying, runner, leaf and flower removal, fruit pruning 7: one care round a week (tying weekly is also what
#:   Kentucky CCD-CP-57 says; the others are "regularly" or have no interval in the sources).
#: - harvest 7: weekly cuts, as in the UF/IFAS vertical herb trial (basil); fruit crops have their own entry below.
CARE_INTERVAL_DEFAULTS: dict[str, float] = {
    "pollination": 2.0,
    "suckering": 7.0,
    "tying": 7.0,
    "harvest": 7.0,
    "runner_removal": 7.0,
    "leaf_removal": 7.0,
    "flower_removal": 7.0,
    "fruit_pruning": 7.0,
}

#: Crop-specific developer defaults (crop id, rule key) -> days, or ``None`` for a one-off task. Reasons:
#: - tomato harvest 3: about two to three times a week (Kentucky CCD-CP-57; UF/IFAS CV247: as often as every second day).
#: - cucumber harvest 2: three or four times a week (UF/IFAS CV268).
#: - pepper pollination: the rule is to keep bumblebees, not a recurring hand task.
#: - pepper flower removal, cucumber topping: done once (a few weeks after transplanting / when the stem reaches the wire).
CARE_INTERVAL_CROP_DEFAULTS: dict[tuple[str, str], float | None] = {
    ("crop:solanum_lycopersicum", "harvest"): 3.0,
    ("crop:cucumis_sativus", "harvest"): 2.0,
    ("crop:capsicum_annuum", "pollination"): None,
    ("crop:capsicum_annuum", "flower_removal"): None,
    ("crop:cucumis_sativus", "topping"): None,
}


def care_interval(crop_id: str, rule: Any, sourced: float | None = None) -> tuple[float | None, str | None]:
    """The interval of a care rule in days and where it comes from.

    Order: the rule's own interval ``(days, "own")`` (``"registry"`` for a registry rule that has one); for a registry
    rule (one with a source) the sourced registry interval ``sourced`` ``(days, "registry")``, else the developer
    default ``(days or None, "developer default")``; else ``(None, None)``.
    """
    if rule.interval_days is not None:
        return rule.interval_days, ("registry" if rule.source_id else "own")
    if not rule.source_id:
        return None, None
    if sourced is not None:
        return sourced, "registry"
    if (crop_id, rule.key) in CARE_INTERVAL_CROP_DEFAULTS:
        return CARE_INTERVAL_CROP_DEFAULTS[(crop_id, rule.key)], DEVELOPER_DEFAULT
    if rule.key in CARE_INTERVAL_DEFAULTS:
        return CARE_INTERVAL_DEFAULTS[rule.key], DEVELOPER_DEFAULT
    return None, None
