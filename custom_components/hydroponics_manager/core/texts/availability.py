"""English templates (area: availability of heat sources, stage AV)."""

TEXTS: dict[str, str] = {
    "availability.collector_array_excluded": "collector array {name!r} is marked as not available and was not calculated{reason}",
    "availability.auxiliary_heater_excluded": "auxiliary heater {name!r} is marked as not available and was not calculated{reason}",
    "availability.heat_storage_excluded": "heat storage {name!r} is marked as not available and was not calculated{reason}",
    "availability.greenhouse_heating_excluded": "the heating power of greenhouse {name!r} is marked as not available and was not calculated{reason}",
    "availability.climate_as_if_absent": "the heating is marked as not available: the check was computed as if there were no heating",
    "availability.all_collectors_unavailable": "every collector array of the heat system is marked as not available: the available solar heat is taken as 0 kWh instead of the value given",
    "availability.no_collector_available": "no collector array is available, so there is no yield to compute",
    "availability.heater_history_only": "auxiliary heater {name!r} is marked as not available{reason}: only its metered history is shown",
    "availability.heater_left_out_of_totals": "auxiliary heater {name!r} is marked as not available{reason} and has no metered history: left out of the totals",
}
