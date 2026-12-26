"""English templates (area: temperature conflict and compromise temperature per greenhouse air, stage TC)."""

TEXTS: dict[str, str] = {
    "temperature_compromise.rule": "compromise rule: per channel (day, night) the temperature with the smallest largest deviation in kelvin from the optimum ranges of the crops, kept between the sourced limits; a deviation above {strong:g} K counts as a strong compromise ({strong:g} K is the developer default unless you set your own); it is a proposal, nothing is set",
    "temperature_compromise.impossible": "impossible together: {lower_crop} needs at least {lower:g} degC (growth minimum) but {upper_crop} does poorly above {upper:g} degC (heat limit); no air temperature suits both (sourced limits, the lenient end of a range is read)",
    "temperature_compromise.no_optimum": "no crop states an optimum temperature range: there is no compromise temperature to propose",
    "temperature_compromise.limit_unknown": "the {side} temperature limit of {crops} has no source: the conflict check of that side is incomplete (never read as 'no conflict')",
    "temperature_compromise.would_be_impossible": "adding {crop_id} to the greenhouse air makes the cultivation impossible: {lower_crop} needs at least {lower:g} degC, {upper_crop} does poorly above {upper:g} degC",
    "temperature_compromise.would_turn_strong": "adding {crop_id} to the greenhouse air gives a strong temperature compromise (worst deviation {kelvin:.1f} K, before: {before})",
    "temperature_compromise.proposal": "{channel} compromise temperature {value:.1f} degC (worst deviation {kelvin:.1f} K{clamped})",
    "temperature_compromise.clamped": ", moved into the sourced limits",
    "temperature_compromise.not_checked": "temperature conflict not fully checked: {crops} state no growth minimum or heat limit",
    "temperature_compromise.zone_target": "heating zone {zone}: minimum {minimum} degC, target {target} degC (the proposal does not change them)",
    "temperature_compromise.no_data": "no data to check the temperature of the greenhouse air",
    "temperature_compromise.no_plantings": "no planting stands in this greenhouse during the window: nothing to compare",
}
