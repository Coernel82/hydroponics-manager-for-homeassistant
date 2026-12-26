"""English templates (area: reports, stage RP)."""

TEXTS: dict[str, str] = {
    "reports.pieces_converted": "harvests recorded by count are converted to kg with the piece weight of the variety or the crop",
    "reports.pieces_without_weight": "{count} counted pieces of {crop_id} have no piece weight and are left out of the kg",
    "reports.harvests_without_amount": "{count} harvests of {crop_id} have neither a weight nor a count: they count as harvests without an amount",
    "reports.self_sufficiency_household": "the self-sufficiency compares the harvests of every greenhouse of the household with the household demand, and a harvest of a crop without a demand record does not count there; the harvest table counts this greenhouse only",
    "reports.target_rows_unknown": "the rows per crop are unknown: {causes}",
    "reports.planting_start_end_rule": "a planting starts at its recorded sowing or planting, else at the start of its first slot booking, and ends at its recorded end",
    "reports.planting_end_unknown": "planting {name} is ended but has no recorded end and is not listed as ended",
    "reports.yield_whole_year": "the yield against the expectation counts the whole year {year}, not only the month",
    "reports.no_circuit": "the greenhouse has no circuit",
    "reports.reminders_last_done_only": "only the last completion of a reminder is stored: one done several times counts once, one done again after the period is missing",
    "reports.alarms_delivery_off": "the automatic delivery is off, so no alarm is recorded",
    "reports.alarms_open_only": "an alarm stays in the delivery log only while its condition lasts: alarms that are over are missing",
    "reports.lamp_energy_planned": "the lamp energy is planned from the light schedules as they are stored now, not measured; the switching history is not used",
    "reports.heat_energy_needs_history": "heat energy and cost need the meter history (recorder or InfluxDB), which the report does not read; the heat system view shows them under the energy and cost of the heaters",
    "reports.variety_comparison_basis": "varieties are compared by the plantings of this greenhouse in {year}: kg per plant and per slot over the plantings with a harvest, days from the recorded sowing to the first harvest",
    "reports.plant_count_missing": "planting {name} has no plant count: the kg per plant of its variety is not computed",
    "reports.period_not_over": "the period is not over yet: the values count up to now",
    "reports.period_in_future": "the period lies in the future: nothing is recorded yet",
}
