"""Which service actions an AI client may use through the MCP server (stage MCP, 2026-12-03).

The integration registers its own LLM API in Home Assistant (``ha/llm_api.py``); Home Assistant's ``mcp_server``
integration serves it to MCP clients (Claude, ChatGPT, Codex, ...) at ``/api/mcp/hydroponics_manager``. This module
holds the access policy as plain data, so it is testable without Home Assistant.

Default deny: an action is reachable only when it is named in ``READ_ACTIONS`` or ``WRITE_ACTIONS``. A test checks that
every action in ``services.yaml`` is in exactly one of the three sets, so a new action stays unreachable until it is
classified here.

- ``READ_ACTIONS``: answers only; nothing is stored, sent or switched (some fetch a weather or price forecast).
- ``WRITE_ACTIONS``: everything else the user can do in the panel, including control approvals, the maintenance lock,
  actuators, messages and the demo switch (owner decision 2026-12-03: the AI has the same rights as the user). The tool
  descriptions tell the model to describe a change and get the user's consent first; MCP clients also ask before a tool
  that is not marked read-only.
- ``BLOCKED_ACTIONS``: empty (see there).
"""

from __future__ import annotations

#: The id of the LLM API; the MCP endpoint of Home Assistant is ``/api/mcp/<id>``.
API_ID = "hydroponics_manager"
#: The name shown in Home Assistant's AI settings and in the MCP client.
API_NAME = "Hydroponics Manager"
#: The path of the endpoint of this API in Home Assistant's MCP server.
MCP_PATH = f"/api/mcp/{API_ID}"

READ_ACTIONS: frozenset[str] = frozenset({
    "advise_tank_change", "assistant_plan_steps", "assistant_wish_options", "automation_preview", "check_planting",
    "check_registry", "climate_check", "climate_risks", "collector_yield", "column_growth_report",
    "control_approval_targets", "crop_conditions", "crop_details", "daylight_dli", "demand_suggestions",
    "disease_risk", "distribute_heat", "due_reminders", "emhass_overview", "envelope_calibration", "fertilizer_dose",
    "fertilizer_stock", "finance_overview", "forecast_self_sufficiency", "free_slots", "get_automation_settings",
    "glazing_shading", "greenhouse_envelope", "greenhouse_scene", "growth_blocked_slots", "growth_preview",
    "heat_demand", "heat_energy_cost", "heater_control_status", "history_sources", "influx_write_status",
    "irradiance_forecast", "irrigation_check", "lamp_energy", "light_control_status", "light_plan", "list_actuators",
    "list_control_approvals", "list_disease_thresholds", "list_finance", "list_heat_system", "list_inventory",
    "list_library", "list_scenarios", "list_season_rules", "list_sensors", "list_slots", "nutrient_grouping",
    "nutrient_recipes", "oversupply_warnings", "overview", "period_report", "phase_tasks", "plan_backwards",
    "plan_dli_fill", "planting_windows", "price_suggestion", "probe_calibration", "propose_assistant_plan",
    "propose_nutrient_recipe", "recipe_doses", "recommend_season_mode", "relative_daily_sunlight",
    "ripening_correction", "rotation_proposals", "run_scenario", "season_checklist", "season_setpoints_status",
    "self_sufficiency", "sky_state", "slot_ppfd", "slot_ppfd_total", "star_positions", "sunlit_fraction",
    "supply_breakdown", "supply_gaps", "tank_forecast", "technology_schematic", "temperature_compromise",
    "upcoming_tasks", "verify_registry_release", "water_uptake", "year_calendar", "yield_comparison", "zone_conflicts",
})

WRITE_ACTIONS: frozenset[str] = frozenset({
    "accept_assistant_plan", "add_reference_price", "add_tank", "archive_assistant_plan", "archive_assistant_wish",
    "archive_record", "assign_actuator", "assign_grow_light", "assign_sensor", "assign_spot", "calibrate_grow_light",
    "cancel_planting", "configure_maintenance_lock", "confirm_assistant_step", "confirm_planting_start",
    "create_auxiliary_heater", "create_circuit", "create_collector_array", "create_collector_type",
    "create_container_type", "create_crop", "create_fertilizer", "create_grow_light", "create_grow_light_type",
    "create_heat_consumer", "create_heat_storage", "create_light_zone", "create_recipe", "create_reminder",
    "create_season_mode", "create_spot", "create_valve", "create_variety", "deliver_due", "deliver_reminder",
    "end_planting", "export_data", "fetch_price_index", "grant_control_approval", "mark_reminder_done",
    "move_planting", "plant", "record_calibration", "record_circuit_event", "record_expense", "record_harvest",
    "record_harvest_use", "record_investment", "record_phase_change", "release_maintenance_lock", "rename_record",
    "request_control_approval", "request_maintenance_lock", "reset_operating_hours", "reset_season_checklist",
    "restore_record", "revoke_control_approval", "save_assistant_wish", "scene_options", "send_test_notification",
    "set_automation_settings", "set_checklist_item", "set_climate_settings", "set_container_body",
    "set_container_growing_system", "set_crop_attributes", "set_crop_climate", "set_crop_group",
    "set_crop_growth_height", "set_crop_names", "set_crop_note", "set_crop_phase_reference", "set_crop_phases",
    "set_crop_propagation", "set_crop_values", "set_demand", "set_demo_mode", "set_disease_thresholds",
    "set_electricity_price", "set_finance_settings", "set_floor_build_up", "set_greenhouse_envelope",
    "set_greenhouse_geometry", "set_greenhouse_heated", "set_greenhouse_heights", "set_greenhouse_location",
    "set_heat_source_available", "set_heater_emhass", "set_heating_power", "set_horizon_profile", "set_household",
    "set_level_sensor", "set_light_schedule", "set_light_zone_emhass", "set_nutrient_compromise_settings",
    "set_planting_dates", "set_season_auto_switch", "set_season_mode", "set_season_mode_setpoints",
    "set_season_override", "set_season_rules", "set_supply_target", "set_tank_change_settings", "set_variety_growth",
    "unassign_actuator", "unassign_sensor", "update_auxiliary_heater", "update_collector_array",
    "update_collector_type", "update_fertilizer", "update_grow_light", "update_heat_consumer", "update_heat_storage",
    "update_light_zone", "update_reminder", "update_spot",
})

#: Owner decision 2026-12-03: the AI has every right the user has in the panel, so nothing is blocked. The set stays so
#: that an action can be withheld again on purpose.
BLOCKED_ACTIONS: frozenset[str] = frozenset()

#: Largest tool answer in characters of JSON (developer default): bigger answers are cut and marked, because MCP
#: clients put the whole answer into the model's context.
MAX_RESULT_CHARS = 60_000


def action_kind(action: str) -> str | None:
    """``"read"``, ``"write"`` or ``None`` (blocked or unknown: not reachable through AI)."""
    if action in READ_ACTIONS:
        return "read"
    if action in WRITE_ACTIONS:
        return "write"
    return None
