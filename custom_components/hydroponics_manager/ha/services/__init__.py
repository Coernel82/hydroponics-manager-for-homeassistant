"""Service actions, one module per functional area. Registered once in ``async_setup``.

Domain errors become translated ``ServiceValidationError``. ``_SERVICES`` is the one registration table (name,
handler, schema, response mode); ``common`` holds what the areas share. Until stage S1 this package was the single
module ``ha/services.py``: its names stay readable here (``__getattr__``), and ``ha/automation.py``, the tests and
the development tools keep importing from this package.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse

from ...const import DOMAIN, module_enabled, simulation_mode_on
from ...core.errors import DomainError
from ...core.texts import keyed
from ..world import WORLD, world_for_call
from . import (
    approvals,
    assistant,
    climate,
    common,
    crops_library,
    demand,
    emhass,
    envelope,
    evaluation,
    facility,
    finance,
    heat,
    lighting,
    monitoring,
    nutrient,
    planting,
    records,
    registry_check,
    reports,
    reminders_automation,
    scene,
    season,
    sensors,
    shading,
    simulation,
    technology,
)
from .approvals import (
    CONTROL_APPROVAL_TARGETS_SCHEMA,
    GRANT_CONTROL_APPROVAL_SCHEMA,
    LIST_CONTROL_APPROVALS_SCHEMA,
    REQUEST_CONTROL_APPROVAL_SCHEMA,
    REVOKE_CONTROL_APPROVAL_SCHEMA,
    _async_control_approval_targets,
    _async_grant_control_approval,
    _async_list_control_approvals,
    _async_request_control_approval,
    _async_revoke_control_approval,
)
from .registry_check import (
    CHECK_REGISTRY_SCHEMA,
    VERIFY_REGISTRY_RELEASE_SCHEMA,
    _async_check_registry,
    _async_verify_registry_release,
)
from .assistant import (
    ACCEPT_ASSISTANT_PLAN_SCHEMA,
    ARCHIVE_ASSISTANT_PLAN_SCHEMA,
    ARCHIVE_ASSISTANT_WISH_SCHEMA,
    ASSISTANT_PLAN_STEPS_SCHEMA,
    ASSISTANT_WISH_OPTIONS_SCHEMA,
    CONFIRM_ASSISTANT_STEP_SCHEMA,
    PROPOSE_ASSISTANT_PLAN_SCHEMA,
    SAVE_ASSISTANT_WISH_SCHEMA,
    _async_accept_assistant_plan,
    _async_archive_assistant_plan,
    _async_archive_assistant_wish,
    _async_assistant_plan_steps,
    _async_assistant_wish_options,
    _async_confirm_assistant_step,
    _async_propose_assistant_plan,
    _async_save_assistant_wish,
)
from .envelope import (
    ENVELOPE_CALIBRATION_SCHEMA,
    GREENHOUSE_ENVELOPE_SCHEMA,
    SET_FLOOR_BUILD_UP_SCHEMA,
    SET_GREENHOUSE_ENVELOPE_SCHEMA,
    SET_HEATING_POWER_SCHEMA,
    _async_envelope_calibration,
    _async_greenhouse_envelope,
    _async_set_floor_build_up,
    _async_set_greenhouse_envelope,
    _async_set_heating_power,
)
from .climate import (
    CLIMATE_CHECK_SCHEMA,
    CLIMATE_RISKS_SCHEMA,
    SET_CLIMATE_SETTINGS_SCHEMA,
    _async_climate_check,
    _async_climate_risks,
    _async_set_climate_settings,
)
from .common import (
    ATTR_ENTRY_ID,
    SERVICE_EXPORT_DATA,
    SERVICE_EMHASS_OVERVIEW,
    SERVICE_HEATER_CONTROL_STATUS,
    SERVICE_FINANCE_OVERVIEW,
    SERVICE_LIST_FINANCE,
    SERVICE_ADD_REFERENCE_PRICE,
    SERVICE_RECORD_EXPENSE,
    SERVICE_RECORD_INVESTMENT,
    SERVICE_RECORD_HARVEST_USE,
    SERVICE_SET_FINANCE_SETTINGS,
    SERVICE_SET_HEATER_EMHASS,
    SERVICE_SET_LIGHT_ZONE_EMHASS,
    SERVICE_PRICE_SUGGESTION,
    SERVICE_FETCH_PRICE_INDEX,
    SERVICE_PERIOD_REPORT,
    SERVICE_CLIMATE_CHECK,
    SERVICE_CLIMATE_RISKS,
    SERVICE_SET_CLIMATE_SETTINGS,
    SERVICE_ENVELOPE_CALIBRATION,
    SERVICE_GREENHOUSE_ENVELOPE,
    SERVICE_SET_FLOOR_BUILD_UP,
    SERVICE_SET_GREENHOUSE_ENVELOPE,
    SERVICE_SET_HEATING_POWER,
    SERVICE_ACCEPT_ASSISTANT_PLAN,
    SERVICE_ADD_TANK,
    SERVICE_ADVISE_TANK_CHANGE,
    SERVICE_ARCHIVE_ASSISTANT_PLAN,
    SERVICE_ARCHIVE_ASSISTANT_WISH,
    SERVICE_ARCHIVE_RECORD,
    SERVICE_ASSISTANT_PLAN_STEPS,
    SERVICE_ASSISTANT_WISH_OPTIONS,
    SERVICE_ASSIGN_GROW_LIGHT,
    SERVICE_ASSIGN_SENSOR,
    SERVICE_ASSIGN_SPOT,
    SERVICE_AUTOMATION_PREVIEW,
    SERVICE_CANCEL_PLANTING,
    SERVICE_CHECK_PLANTING,
    SERVICE_TEMPERATURE_COMPROMISE,
    SERVICE_COLUMN_GROWTH_REPORT,
    SERVICE_CONFIRM_ASSISTANT_STEP,
    SERVICE_CONFIRM_PLANTING_START,
    SERVICE_CONFIGURE_LOCK,
    SERVICE_CREATE_CIRCUIT,
    SERVICE_CREATE_COLLECTOR_ARRAY,
    SERVICE_CREATE_COLLECTOR_TYPE,
    SERVICE_CREATE_CONTAINER_TYPE,
    SERVICE_CREATE_CROP,
    SERVICE_CREATE_FERTILIZER,
    SERVICE_CREATE_GROW_LIGHT,
    SERVICE_CREATE_HEAT_CONSUMER,
    SERVICE_CREATE_HEAT_STORAGE,
    SERVICE_CREATE_LIGHT_ZONE,
    SERVICE_UPDATE_LIGHT_ZONE,
    SERVICE_UPDATE_SPOT,
    SERVICE_CREATE_RECIPE,
    SERVICE_CREATE_REMINDER,
    SERVICE_CREATE_SPOT,
    SERVICE_CREATE_VALVE,
    SERVICE_CREATE_VARIETY,
    SERVICE_CROP_DETAILS,
    SERVICE_DAYLIGHT_DLI,
    SERVICE_DELIVER_DUE,
    SERVICE_DELIVER_REMINDER,
    SERVICE_DEMAND_SUGGESTIONS,
    SERVICE_DISEASE_RISK,
    SERVICE_DISTRIBUTE_HEAT,
    SERVICE_UPDATE_COLLECTOR_ARRAY,
    SERVICE_SET_HORIZON_PROFILE,
    SERVICE_UPDATE_COLLECTOR_TYPE,
    SERVICE_UPDATE_HEAT_STORAGE,
    SERVICE_UPDATE_HEAT_CONSUMER,
    SERVICE_CREATE_AUXILIARY_HEATER,
    SERVICE_UPDATE_AUXILIARY_HEATER,
    SERVICE_COLLECTOR_YIELD,
    SERVICE_HEAT_ENERGY_COST,
    SERVICE_SET_ELECTRICITY_PRICE,
    SERVICE_SET_HEAT_SOURCE_AVAILABLE,
    SERVICE_DUE_REMINDERS,
    SERVICE_END_PLANTING,
    SERVICE_CROP_CONDITIONS,
    SERVICE_NUTRIENT_GROUPING,
    SERVICE_SET_NUTRIENT_COMPROMISE_SETTINGS,
    SERVICE_FERTILIZER_DOSE,
    SERVICE_FERTILIZER_STOCK,
    SERVICE_NUTRIENT_RECIPES,
    SERVICE_PROPOSE_NUTRIENT_RECIPE,
    SERVICE_FORECAST_SELF_SUFFICIENCY,
    SERVICE_FREE_SLOTS,
    SERVICE_GET_AUTOMATION_SETTINGS,
    SERVICE_GLAZING_SHADING,
    SERVICE_GREENHOUSE_SCENE,
    SERVICE_GROWTH_BLOCKED_SLOTS,
    SERVICE_GROWTH_PREVIEW,
    SERVICE_HEAT_DEMAND,
    SERVICE_IRRADIANCE_FORECAST,
    SERVICE_IRRIGATION_CHECK,
    SERVICE_LIGHT_PLAN,
    SERVICE_LIST_DISEASE_THRESHOLDS,
    SERVICE_LIST_HEAT_SYSTEM,
    SERVICE_LIST_INVENTORY,
    SERVICE_LIST_LIBRARY,
    SERVICE_LIST_SEASON_RULES,
    SERVICE_LIST_SENSORS,
    SERVICE_HISTORY_SOURCES,
    SERVICE_ASSIGN_ACTUATOR,
    SERVICE_INFLUX_WRITE_STATUS,
    SERVICE_LIST_ACTUATORS,
    SERVICE_TECHNOLOGY_SCHEMATIC,
    SERVICE_RUN_SCENARIO,
    SERVICE_LIST_SCENARIOS,
    SERVICE_UNASSIGN_ACTUATOR,
    SERVICE_LIST_SLOTS,
    SERVICE_MARK_REMINDER_DONE,
    SERVICE_MOVE_PLANTING,
    SERVICE_OVERSUPPLY_WARNINGS,
    SERVICE_OVERVIEW,
    SERVICE_PHASE_TASKS,
    SERVICE_PLAN_BACKWARDS,
    SERVICE_PLAN_DLI_FILL,
    SERVICE_PLANT,
    SERVICE_PLANTING_WINDOWS,
    SERVICE_PROBE_CALIBRATION,
    SERVICE_PROPOSE_ASSISTANT_PLAN,
    SERVICE_RECIPE_DOSES,
    SERVICE_RECOMMEND_SEASON_MODE,
    SERVICE_RECORD_CALIBRATION,
    SERVICE_RECORD_CIRCUIT_EVENT,
    SERVICE_RECORD_HARVEST,
    SERVICE_RECORD_PHASE_CHANGE,
    SERVICE_RELATIVE_DAILY_SUNLIGHT,
    SERVICE_RELEASE_LOCK,
    SERVICE_RENAME_RECORD,
    SERVICE_REQUEST_LOCK,
    SERVICE_RESET_SEASON_CHECKLIST,
    SERVICE_RESTORE_RECORD,
    SERVICE_RIPENING_CORRECTION,
    SERVICE_ROTATION_PROPOSALS,
    SERVICE_SAVE_ASSISTANT_WISH,
    SERVICE_SCENE_OPTIONS,
    SERVICE_SEASON_CHECKLIST,
    SERVICE_SELF_SUFFICIENCY,
    SERVICE_SEND_TEST_NOTIFICATION,
    SERVICE_SET_AUTOMATION_SETTINGS,
    SERVICE_SET_CHECKLIST_ITEM,
    SERVICE_SET_CONTAINER_BODY,
    SERVICE_SET_CONTAINER_GROWING_SYSTEM,
    SERVICE_SET_CROP_GROUP,
    SERVICE_SET_CROP_GROWTH_HEIGHT,
    SERVICE_SET_CROP_NOTE,
    SERVICE_CHECK_REGISTRY,
    SERVICE_CONTROL_APPROVAL_TARGETS,
    SERVICE_GRANT_CONTROL_APPROVAL,
    SERVICE_LIST_CONTROL_APPROVALS,
    SERVICE_REQUEST_CONTROL_APPROVAL,
    SERVICE_REVOKE_CONTROL_APPROVAL,
    SERVICE_VERIFY_REGISTRY_RELEASE,
    SERVICE_SET_CROP_PHASES,
    SERVICE_SET_CROP_ATTRIBUTES,
    SERVICE_SET_CROP_CLIMATE,
    SERVICE_SET_CROP_NAMES,
    SERVICE_SET_CROP_PROPAGATION,
    SERVICE_SET_CROP_PHASE_REFERENCE,
    SERVICE_CREATE_SEASON_MODE,
    SERVICE_SET_SEASON_MODE_SETPOINTS,
    SERVICE_SEASON_SETPOINTS_STATUS,
    SERVICE_UPDATE_REMINDER,
    SERVICE_SET_CROP_VALUES,
    SERVICE_SET_DEMAND,
    SERVICE_SET_DEMO_MODE,
    SERVICE_SET_DISEASE_THRESHOLDS,
    SERVICE_SET_GREENHOUSE_GEOMETRY,
    SERVICE_SET_GREENHOUSE_HEATED,
    SERVICE_SET_GREENHOUSE_HEIGHTS,
    SERVICE_SET_GREENHOUSE_LOCATION,
    SERVICE_SET_HOUSEHOLD,
    SERVICE_SET_LEVEL_SENSOR,
    SERVICE_SET_LIGHT_SCHEDULE,
    SERVICE_SET_PLANTING_DATES,
    SERVICE_SET_SEASON_AUTO_SWITCH,
    SERVICE_SET_SEASON_OVERRIDE,
    SERVICE_SET_SEASON_MODE,
    SERVICE_SET_SEASON_RULES,
    SERVICE_SET_SUPPLY_TARGET,
    SERVICE_SET_TANK_CHANGE_SETTINGS,
    SERVICE_SET_VARIETY_GROWTH,
    SERVICE_SKY_STATE,
    SERVICE_STAR_POSITIONS,
    SERVICE_SLOT_PPFD,
    SERVICE_SUNLIT_FRACTION,
    SERVICE_SUPPLY_BREAKDOWN,
    SERVICE_SUPPLY_GAPS,
    SERVICE_TANK_FORECAST,
    SERVICE_UNASSIGN_SENSOR,
    SERVICE_UPCOMING_TASKS,
    SERVICE_UPDATE_FERTILIZER,
    SERVICE_UPDATE_GROW_LIGHT,
    SERVICE_SLOT_PPFD_TOTAL,
    SERVICE_LAMP_ENERGY,
    SERVICE_LIGHT_CONTROL_STATUS,
    SERVICE_CALIBRATE_GROW_LIGHT,
    SERVICE_RESET_OPERATING_HOURS,
    SERVICE_CREATE_GROW_LIGHT_TYPE,
    SERVICE_WATER_UPTAKE,
    SERVICE_YEAR_CALENDAR,
    SERVICE_YIELD_COMPARISON,
    SERVICE_ZONE_CONFLICTS,
    _service_error,
    _to_service_error,
)
from .crops_library import (
    CREATE_CROP_SCHEMA,
    CREATE_VARIETY_SCHEMA,
    CROP_DETAILS_SCHEMA,
    LIST_LIBRARY_SCHEMA,
    SET_CROP_GROUP_SCHEMA,
    SET_CROP_GROWTH_HEIGHT_SCHEMA,
    SET_CROP_NOTE_SCHEMA,
    SET_CROP_PHASES_SCHEMA,
    SET_CROP_ATTRIBUTES_SCHEMA,
    SET_CROP_CLIMATE_SCHEMA,
    SET_CROP_NAMES_SCHEMA,
    SET_CROP_PROPAGATION_SCHEMA,
    SET_CROP_PHASE_REFERENCE_SCHEMA,
    SET_CROP_VALUES_SCHEMA,
    SET_VARIETY_GROWTH_SCHEMA,
    _async_create_crop,
    _async_create_variety,
    _async_crop_details,
    _async_list_library,
    _async_set_crop_group,
    _async_set_crop_growth_height,
    _async_set_crop_note,
    _async_set_crop_phases,
    _async_set_crop_attributes,
    _async_set_crop_climate,
    _async_set_crop_names,
    _async_set_crop_propagation,
    _async_set_crop_phase_reference,
    _async_set_crop_values,
    _async_set_variety_growth,
)
from .demand import (
    DEMAND_SUGGESTIONS_SCHEMA,
    FORECAST_SELF_SUFFICIENCY_SCHEMA,
    OVERSUPPLY_WARNINGS_SCHEMA,
    SET_DEMAND_SCHEMA,
    SET_HOUSEHOLD_SCHEMA,
    SET_SUPPLY_TARGET_SCHEMA,
    SUPPLY_BREAKDOWN_SCHEMA,
    SUPPLY_GAPS_SCHEMA,
    _async_demand_suggestions,
    _async_forecast_self_sufficiency,
    _async_oversupply_warnings,
    _async_set_demand,
    _async_set_household,
    _async_set_supply_target,
    _async_supply_breakdown,
    _async_supply_gaps,
)
from .evaluation import (
    OVERVIEW_SCHEMA,
    RIPENING_CORRECTION_SCHEMA,
    SELF_SUFFICIENCY_SCHEMA,
    UPCOMING_TASKS_SCHEMA,
    YIELD_COMPARISON_SCHEMA,
    _async_overview,
    _async_ripening_correction,
    _async_self_sufficiency,
    _async_upcoming_tasks,
    _async_yield_comparison,
)
from .facility import (
    ASSIGN_SPOT_SCHEMA,
    CREATE_CONTAINER_TYPE_SCHEMA,
    CREATE_SPOT_SCHEMA,
    LIST_INVENTORY_SCHEMA,
    LIST_SLOTS_SCHEMA,
    SET_DEMO_MODE_SCHEMA,
    SET_GREENHOUSE_GEOMETRY_SCHEMA,
    SET_GREENHOUSE_HEATED_SCHEMA,
    SET_GREENHOUSE_HEIGHTS_SCHEMA,
    SET_CONTAINER_BODY_SCHEMA,
    UPDATE_SPOT_SCHEMA,
    SET_CONTAINER_GROWING_SYSTEM_SCHEMA,
    SET_GREENHOUSE_LOCATION_SCHEMA,
    _async_assign_spot,
    _async_create_container_type,
    _async_create_spot,
    _async_list_inventory,
    _async_list_slots,
    _async_set_container_body,
    _async_set_container_growing_system,
    _async_set_demo_mode,
    _async_set_greenhouse_geometry,
    _async_set_greenhouse_heated,
    _async_set_greenhouse_heights,
    _async_set_greenhouse_location,
    _async_update_spot,
)
from .heat import (
    COLLECTOR_YIELD_SCHEMA,
    CREATE_AUXILIARY_HEATER_SCHEMA,
    HEAT_ENERGY_COST_SCHEMA,
    SET_ELECTRICITY_PRICE_SCHEMA,
    SET_HEAT_SOURCE_AVAILABLE_SCHEMA,
    SET_HORIZON_PROFILE_SCHEMA,
    UPDATE_AUXILIARY_HEATER_SCHEMA,
    UPDATE_COLLECTOR_ARRAY_SCHEMA,
    UPDATE_COLLECTOR_TYPE_SCHEMA,
    UPDATE_HEAT_CONSUMER_SCHEMA,
    UPDATE_HEAT_STORAGE_SCHEMA,
    _async_collector_yield,
    _async_create_auxiliary_heater,
    _async_heat_energy_cost,
    _async_set_electricity_price,
    _async_set_heat_source_available,
    _async_set_horizon_profile,
    _async_update_auxiliary_heater,
    _async_update_collector_array,
    _async_update_collector_type,
    _async_update_heat_consumer,
    _async_update_heat_storage,
    CREATE_COLLECTOR_ARRAY_SCHEMA,
    CREATE_COLLECTOR_TYPE_SCHEMA,
    CREATE_HEAT_CONSUMER_SCHEMA,
    CREATE_HEAT_STORAGE_SCHEMA,
    DISTRIBUTE_HEAT_SCHEMA,
    HEAT_DEMAND_SCHEMA,
    LIST_HEAT_SYSTEM_SCHEMA,
    _async_create_collector_array,
    _async_create_collector_type,
    _async_create_heat_consumer,
    _async_create_heat_storage,
    _async_distribute_heat,
    _async_heat_demand,
    _async_list_heat_system,
)
from .lighting import (
    ASSIGN_GROW_LIGHT_SCHEMA,
    CREATE_GROW_LIGHT_SCHEMA,
    CREATE_LIGHT_ZONE_SCHEMA,
    DAYLIGHT_DLI_SCHEMA,
    LIGHT_PLAN_SCHEMA,
    PLAN_DLI_FILL_SCHEMA,
    SET_LIGHT_SCHEDULE_SCHEMA,
    SLOT_PPFD_SCHEMA,
    UPDATE_GROW_LIGHT_SCHEMA,
    SLOT_PPFD_TOTAL_SCHEMA,
    LAMP_ENERGY_SCHEMA,
    LIGHT_CONTROL_STATUS_SCHEMA,
    CALIBRATE_GROW_LIGHT_SCHEMA,
    RESET_OPERATING_HOURS_SCHEMA,
    CREATE_GROW_LIGHT_TYPE_SCHEMA,
    UPDATE_LIGHT_ZONE_SCHEMA,
    ZONE_CONFLICTS_SCHEMA,
    _async_assign_grow_light,
    _async_create_grow_light,
    _async_create_light_zone,
    _async_update_light_zone,
    _async_daylight_dli,
    _async_light_plan,
    _async_plan_dli_fill,
    _async_set_light_schedule,
    _async_slot_ppfd,
    _async_update_grow_light,
    _async_slot_ppfd_total,
    _async_lamp_energy,
    _async_light_control_status,
    _async_calibrate_grow_light,
    _async_reset_operating_hours,
    _async_create_grow_light_type,
    _async_zone_conflicts,
)
from .monitoring import (
    CONFIGURE_LOCK_SCHEMA,
    CREATE_VALVE_SCHEMA,
    DISEASE_RISK_SCHEMA,
    IRRIGATION_CHECK_SCHEMA,
    LIST_DISEASE_THRESHOLDS_SCHEMA,
    RELEASE_LOCK_SCHEMA,
    REQUEST_LOCK_SCHEMA,
    SET_DISEASE_THRESHOLDS_SCHEMA,
    _async_configure_lock,
    _async_create_valve,
    _async_disease_risk,
    _async_irrigation_check,
    _async_list_disease_thresholds,
    _async_release_lock,
    _async_request_lock,
    _async_set_disease_thresholds,
)
from .nutrient import (
    ADD_TANK_SCHEMA,
    ADVISE_TANK_CHANGE_SCHEMA,
    CREATE_CIRCUIT_SCHEMA,
    CROP_CONDITIONS_SCHEMA,
    NUTRIENT_GROUPING_SCHEMA,
    SET_NUTRIENT_COMPROMISE_SETTINGS_SCHEMA,
    FERTILIZER_DOSE_SCHEMA,
    NUTRIENT_RECIPES_SCHEMA,
    PROPOSE_NUTRIENT_RECIPE_SCHEMA,
    CREATE_FERTILIZER_SCHEMA,
    CREATE_RECIPE_SCHEMA,
    FERTILIZER_STOCK_SCHEMA,
    PROBE_CALIBRATION_SCHEMA,
    RECIPE_DOSES_SCHEMA,
    RECORD_CALIBRATION_SCHEMA,
    RECORD_CIRCUIT_EVENT_SCHEMA,
    SET_LEVEL_SENSOR_SCHEMA,
    SET_TANK_CHANGE_SETTINGS_SCHEMA,
    TANK_FORECAST_SCHEMA,
    UPDATE_FERTILIZER_SCHEMA,
    WATER_UPTAKE_SCHEMA,
    _async_add_tank,
    _async_advise_tank_change,
    _async_create_circuit,
    _async_create_fertilizer,
    _async_create_recipe,
    _async_crop_conditions,
    _async_fertilizer_dose,
    _async_nutrient_grouping,
    _async_set_nutrient_compromise_settings,
    _async_fertilizer_stock,
    _async_nutrient_recipes,
    _async_propose_nutrient_recipe,
    _async_probe_calibration,
    _async_recipe_doses,
    _async_record_calibration,
    _async_record_circuit_event,
    _async_set_level_sensor,
    _async_set_tank_change_settings,
    _async_tank_forecast,
    _async_update_fertilizer,
    _async_water_uptake,
)
from .planting import (
    CANCEL_PLANTING_SCHEMA,
    CHECK_PLANTING_SCHEMA,
    COLUMN_GROWTH_REPORT_SCHEMA,
    CONFIRM_PLANTING_START_SCHEMA,
    END_PLANTING_SCHEMA,
    FREE_SLOTS_SCHEMA,
    GROWTH_BLOCKED_SLOTS_SCHEMA,
    GROWTH_PREVIEW_SCHEMA,
    MOVE_PLANTING_SCHEMA,
    PLAN_BACKWARDS_SCHEMA,
    PLANT_SCHEMA,
    RECORD_HARVEST_SCHEMA,
    RECORD_PHASE_CHANGE_SCHEMA,
    ROTATION_PROPOSALS_SCHEMA,
    SET_PLANTING_DATES_SCHEMA,
    TEMPERATURE_COMPROMISE_SCHEMA,
    YEAR_CALENDAR_SCHEMA,
    _async_cancel_planting,
    _async_check_planting,
    _async_column_growth_report,
    _async_temperature_compromise,
    _async_confirm_planting_start,
    _async_end_planting,
    _async_free_slots,
    _async_growth_blocked_slots,
    _async_growth_preview,
    _async_move_planting,
    _async_plan_backwards,
    _async_plant,
    _async_record_harvest,
    _async_record_phase_change,
    _async_rotation_proposals,
    _async_set_planting_dates,
    _async_year_calendar,
)
from .records import (
    ARCHIVE_RECORD_SCHEMA,
    RENAME_RECORD_SCHEMA,
    RESTORE_RECORD_SCHEMA,
    _async_archive_record,
    _async_rename_record,
    _async_restore_record,
)
from .reminders_automation import (
    AUTOMATION_PREVIEW_SCHEMA,
    CREATE_REMINDER_SCHEMA,
    UPDATE_REMINDER_SCHEMA,
    DELIVER_DUE_SCHEMA,
    DELIVER_REMINDER_SCHEMA,
    DUE_REMINDERS_SCHEMA,
    GET_AUTOMATION_SETTINGS_SCHEMA,
    MARK_REMINDER_DONE_SCHEMA,
    PHASE_TASKS_SCHEMA,
    SEND_TEST_NOTIFICATION_SCHEMA,
    SET_AUTOMATION_SETTINGS_SCHEMA,
    _async_automation_preview,
    _async_create_reminder,
    _async_update_reminder,
    _async_deliver_due,
    _async_deliver_reminder,
    _async_due_reminders,
    _async_get_automation_settings,
    _async_mark_reminder_done,
    _async_phase_tasks,
    _async_send_test_notification,
    _async_set_automation_settings,
)
from .season import (
    LIST_SEASON_RULES_SCHEMA,
    PLANTING_WINDOWS_SCHEMA,
    RECOMMEND_SEASON_MODE_SCHEMA,
    RESET_SEASON_CHECKLIST_SCHEMA,
    SEASON_CHECKLIST_SCHEMA,
    SET_CHECKLIST_ITEM_SCHEMA,
    SET_SEASON_AUTO_SWITCH_SCHEMA,
    SET_SEASON_OVERRIDE_SCHEMA,
    SET_SEASON_MODE_SCHEMA,
    CREATE_SEASON_MODE_SCHEMA,
    SET_SEASON_MODE_SETPOINTS_SCHEMA,
    SEASON_SETPOINTS_STATUS_SCHEMA,
    SET_SEASON_RULES_SCHEMA,
    _async_list_season_rules,
    _async_planting_windows,
    _async_recommend_season_mode,
    _async_reset_season_checklist,
    _async_season_checklist,
    _async_set_checklist_item,
    _async_set_season_auto_switch,
    _async_set_season_override,
    _async_set_season_mode,
    _async_create_season_mode,
    _async_set_season_mode_setpoints,
    _async_season_setpoints_status,
    _async_set_season_rules,
)
from .sensors import (
    ASSIGN_SENSOR_SCHEMA,
    HISTORY_SOURCES_SCHEMA,
    INFLUX_WRITE_STATUS_SCHEMA,
    LIST_SENSORS_SCHEMA,
    UNASSIGN_SENSOR_SCHEMA,
    _async_assign_sensor,
    _async_history_sources,
    _async_influx_write_status,
    _async_list_sensors,
    _async_unassign_sensor,
)
from .scene import (
    GREENHOUSE_SCENE_SCHEMA,
    SCENE_OPTIONS_SCHEMA,
    SKY_STATE_SCHEMA,
    STAR_POSITIONS_SCHEMA,
    _async_greenhouse_scene,
    _async_scene_options,
    _async_sky_state,
    _async_star_positions,
)
from .simulation import (
    LIST_SCENARIOS_SCHEMA,
    RUN_SCENARIO_SCHEMA,
    _async_list_scenarios,
    _async_run_scenario,
)
from .reports import (
    EXPORT_DATA_SCHEMA,
    PERIOD_REPORT_SCHEMA,
    _async_export_data,
    _async_period_report,
)
from .technology import (
    ASSIGN_ACTUATOR_SCHEMA,
    LIST_ACTUATORS_SCHEMA,
    TECHNOLOGY_SCHEMATIC_SCHEMA,
    UNASSIGN_ACTUATOR_SCHEMA,
    _async_assign_actuator,
    _async_list_actuators,
    _async_technology_schematic,
    _async_unassign_actuator,
)
from .shading import (
    GLAZING_SHADING_SCHEMA,
    IRRADIANCE_FORECAST_SCHEMA,
    RELATIVE_DAILY_SUNLIGHT_SCHEMA,
    SUNLIT_FRACTION_SCHEMA,
    _async_glazing_shading,
    _async_irradiance_forecast,
    _async_relative_daily_sunlight,
    _async_sunlit_fraction,
)

# Re-exported: ha/automation.py and tests/ha import these names from this package.
from .common import (
    ALL_ERROR_KEYS as ALL_ERROR_KEYS,
    _commit as _commit,
    _commit_household as _commit_household,
    _global as _global,
    _household_entries as _household_entries,
    _recorder_module as _recorder_module,
    _site as _site,
)
from .monitoring import async_disease_result as async_disease_result
from .season import async_season_result as async_season_result

type _Handler = Callable[[HomeAssistant, ServiceCall], Awaitable[ServiceResponse | None]]

_SERVICES: tuple[tuple[str, _Handler, vol.Schema, SupportsResponse], ...] = (
    (SERVICE_CREATE_SPOT, _async_create_spot, CREATE_SPOT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UPDATE_SPOT, _async_update_spot, UPDATE_SPOT_SCHEMA, SupportsResponse.OPTIONAL),
    (
        SERVICE_CREATE_CONTAINER_TYPE,
        _async_create_container_type,
        CREATE_CONTAINER_TYPE_SCHEMA,
        SupportsResponse.OPTIONAL,
    ),
    (SERVICE_CREATE_CROP, _async_create_crop, CREATE_CROP_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_PLANT, _async_plant, PLANT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_MOVE_PLANTING, _async_move_planting, MOVE_PLANTING_SCHEMA, SupportsResponse.NONE),
    (SERVICE_END_PLANTING, _async_end_planting, END_PLANTING_SCHEMA, SupportsResponse.NONE),
    (SERVICE_LIST_SLOTS, _async_list_slots, LIST_SLOTS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CHECK_PLANTING, _async_check_planting, CHECK_PLANTING_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_FREE_SLOTS, _async_free_slots, FREE_SLOTS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_GROWTH_PREVIEW, _async_growth_preview, GROWTH_PREVIEW_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_CROP_GROWTH_HEIGHT, _async_set_crop_growth_height, SET_CROP_GROWTH_HEIGHT_SCHEMA, SupportsResponse.NONE),
    (SERVICE_CREATE_VARIETY, _async_create_variety, CREATE_VARIETY_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_VARIETY_GROWTH, _async_set_variety_growth, SET_VARIETY_GROWTH_SCHEMA, SupportsResponse.NONE),
    (SERVICE_SET_CROP_GROUP, _async_set_crop_group, SET_CROP_GROUP_SCHEMA, SupportsResponse.NONE),
    (SERVICE_LIST_LIBRARY, _async_list_library, LIST_LIBRARY_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CROP_DETAILS, _async_crop_details, CROP_DETAILS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_CROP_VALUES, _async_set_crop_values, SET_CROP_VALUES_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_CROP_NOTE, _async_set_crop_note, SET_CROP_NOTE_SCHEMA, SupportsResponse.OPTIONAL),
    # stage RC: register checker, release signature (verify only), control approval (a record, switches nothing)
    (SERVICE_CHECK_REGISTRY, _async_check_registry, CHECK_REGISTRY_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_VERIFY_REGISTRY_RELEASE, _async_verify_registry_release, VERIFY_REGISTRY_RELEASE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CONTROL_APPROVAL_TARGETS, _async_control_approval_targets, CONTROL_APPROVAL_TARGETS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_REQUEST_CONTROL_APPROVAL, _async_request_control_approval, REQUEST_CONTROL_APPROVAL_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_GRANT_CONTROL_APPROVAL, _async_grant_control_approval, GRANT_CONTROL_APPROVAL_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_REVOKE_CONTROL_APPROVAL, _async_revoke_control_approval, REVOKE_CONTROL_APPROVAL_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_LIST_CONTROL_APPROVALS, _async_list_control_approvals, LIST_CONTROL_APPROVALS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_DEMAND_SUGGESTIONS, _async_demand_suggestions, DEMAND_SUGGESTIONS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_IRRADIANCE_FORECAST, _async_irradiance_forecast, IRRADIANCE_FORECAST_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_COLUMN_GROWTH_REPORT, _async_column_growth_report, COLUMN_GROWTH_REPORT_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_TEMPERATURE_COMPROMISE, _async_temperature_compromise, TEMPERATURE_COMPROMISE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SUNLIT_FRACTION, _async_sunlit_fraction, SUNLIT_FRACTION_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_RELATIVE_DAILY_SUNLIGHT, _async_relative_daily_sunlight, RELATIVE_DAILY_SUNLIGHT_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_GLAZING_SHADING, _async_glazing_shading, GLAZING_SHADING_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_GREENHOUSE_LOCATION, _async_set_greenhouse_location, SET_GREENHOUSE_LOCATION_SCHEMA, SupportsResponse.NONE),
    (SERVICE_ASSIGN_SENSOR, _async_assign_sensor, ASSIGN_SENSOR_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_LIST_SENSORS, _async_list_sensors, LIST_SENSORS_SCHEMA, SupportsResponse.ONLY),
    # stage W3-E: coverage of the history sources (InfluxDB, recorder); read only, never refused by a module switch
    (SERVICE_HISTORY_SOURCES, _async_history_sources, HISTORY_SOURCES_SCHEMA, SupportsResponse.ONLY),
    # stage IW: state of the optional InfluxDB writing (last write, count, last error); read only, sends nothing
    (SERVICE_INFLUX_WRITE_STATUS, _async_influx_write_status, INFLUX_WRITE_STATUS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_UNASSIGN_SENSOR, _async_unassign_sensor, UNASSIGN_SENSOR_SCHEMA, SupportsResponse.NONE),
    # stage TS: actuator assignments (read only: the entities are never switched) and the technology schematic
    (SERVICE_ASSIGN_ACTUATOR, _async_assign_actuator, ASSIGN_ACTUATOR_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UNASSIGN_ACTUATOR, _async_unassign_actuator, UNASSIGN_ACTUATOR_SCHEMA, SupportsResponse.NONE),
    (SERVICE_LIST_ACTUATORS, _async_list_actuators, LIST_ACTUATORS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_TECHNOLOGY_SCHEMATIC, _async_technology_schematic, TECHNOLOGY_SCHEMATIC_SCHEMA, SupportsResponse.ONLY),
    # stage SIM: simulation mode (demo world only; nothing is switched or sent, nothing is stored)
    (SERVICE_RUN_SCENARIO, _async_run_scenario, RUN_SCENARIO_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_LIST_SCENARIOS, _async_list_scenarios, LIST_SCENARIOS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_LIST_INVENTORY, _async_list_inventory, LIST_INVENTORY_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_ADVISE_TANK_CHANGE, _async_advise_tank_change, ADVISE_TANK_CHANGE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_DISEASE_RISK, _async_disease_risk, DISEASE_RISK_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_RECOMMEND_SEASON_MODE, _async_recommend_season_mode, RECOMMEND_SEASON_MODE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_DAYLIGHT_DLI, _async_daylight_dli, DAYLIGHT_DLI_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_PLAN_DLI_FILL, _async_plan_dli_fill, PLAN_DLI_FILL_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_TANK_CHANGE_SETTINGS, _async_set_tank_change_settings, SET_TANK_CHANGE_SETTINGS_SCHEMA, SupportsResponse.NONE),
    (SERVICE_LIST_SEASON_RULES, _async_list_season_rules, LIST_SEASON_RULES_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_SEASON_RULES, _async_set_season_rules, SET_SEASON_RULES_SCHEMA, SupportsResponse.NONE),
    (SERVICE_SET_DISEASE_THRESHOLDS, _async_set_disease_thresholds, SET_DISEASE_THRESHOLDS_SCHEMA, SupportsResponse.NONE),
    (SERVICE_LIST_DISEASE_THRESHOLDS, _async_list_disease_thresholds, LIST_DISEASE_THRESHOLDS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CREATE_COLLECTOR_TYPE, _async_create_collector_type, CREATE_COLLECTOR_TYPE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_COLLECTOR_ARRAY, _async_create_collector_array, CREATE_COLLECTOR_ARRAY_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_HEAT_STORAGE, _async_create_heat_storage, CREATE_HEAT_STORAGE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_HEAT_CONSUMER, _async_create_heat_consumer, CREATE_HEAT_CONSUMER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_LIST_HEAT_SYSTEM, _async_list_heat_system, LIST_HEAT_SYSTEM_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_HEAT_DEMAND, _async_heat_demand, HEAT_DEMAND_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_DISTRIBUTE_HEAT, _async_distribute_heat, DISTRIBUTE_HEAT_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_UPDATE_COLLECTOR_ARRAY, _async_update_collector_array, UPDATE_COLLECTOR_ARRAY_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_HORIZON_PROFILE, _async_set_horizon_profile, SET_HORIZON_PROFILE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UPDATE_COLLECTOR_TYPE, _async_update_collector_type, UPDATE_COLLECTOR_TYPE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UPDATE_HEAT_STORAGE, _async_update_heat_storage, UPDATE_HEAT_STORAGE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UPDATE_HEAT_CONSUMER, _async_update_heat_consumer, UPDATE_HEAT_CONSUMER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_AUXILIARY_HEATER, _async_create_auxiliary_heater, CREATE_AUXILIARY_HEATER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UPDATE_AUXILIARY_HEATER, _async_update_auxiliary_heater, UPDATE_AUXILIARY_HEATER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_COLLECTOR_YIELD, _async_collector_yield, COLLECTOR_YIELD_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_HEAT_ENERGY_COST, _async_heat_energy_cost, HEAT_ENERGY_COST_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_ELECTRICITY_PRICE, _async_set_electricity_price, SET_ELECTRICITY_PRICE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_HEAT_SOURCE_AVAILABLE, _async_set_heat_source_available, SET_HEAT_SOURCE_AVAILABLE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_DEMO_MODE, _async_set_demo_mode, SET_DEMO_MODE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ASSIGN_GROW_LIGHT, _async_assign_grow_light, ASSIGN_GROW_LIGHT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_GREENHOUSE_HEIGHTS, _async_set_greenhouse_heights, SET_GREENHOUSE_HEIGHTS_SCHEMA, SupportsResponse.NONE),
    (SERVICE_SET_CROP_PHASES, _async_set_crop_phases, SET_CROP_PHASES_SCHEMA, SupportsResponse.NONE),
    (SERVICE_GROWTH_BLOCKED_SLOTS, _async_growth_blocked_slots, GROWTH_BLOCKED_SLOTS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_YEAR_CALENDAR, _async_year_calendar, YEAR_CALENDAR_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_PLAN_BACKWARDS, _async_plan_backwards, PLAN_BACKWARDS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_PLANTING_WINDOWS, _async_planting_windows, PLANTING_WINDOWS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SEASON_CHECKLIST, _async_season_checklist, SEASON_CHECKLIST_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_FERTILIZER_STOCK, _async_fertilizer_stock, FERTILIZER_STOCK_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_RECIPE_DOSES, _async_recipe_doses, RECIPE_DOSES_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_NUTRIENT_RECIPES, _async_nutrient_recipes, NUTRIENT_RECIPES_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_PROPOSE_NUTRIENT_RECIPE, _async_propose_nutrient_recipe, PROPOSE_NUTRIENT_RECIPE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_FERTILIZER_DOSE, _async_fertilizer_dose, FERTILIZER_DOSE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CROP_CONDITIONS, _async_crop_conditions, CROP_CONDITIONS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_NUTRIENT_GROUPING, _async_nutrient_grouping, NUTRIENT_GROUPING_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_NUTRIENT_COMPROMISE_SETTINGS, _async_set_nutrient_compromise_settings, SET_NUTRIENT_COMPROMISE_SETTINGS_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ZONE_CONFLICTS, _async_zone_conflicts, ZONE_CONFLICTS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SLOT_PPFD, _async_slot_ppfd, SLOT_PPFD_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_LIGHT_PLAN, _async_light_plan, LIGHT_PLAN_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_LIGHT_SCHEDULE, _async_set_light_schedule, SET_LIGHT_SCHEDULE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_FERTILIZER, _async_create_fertilizer, CREATE_FERTILIZER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_CIRCUIT, _async_create_circuit, CREATE_CIRCUIT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_RECIPE, _async_create_recipe, CREATE_RECIPE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_LIGHT_ZONE, _async_create_light_zone, CREATE_LIGHT_ZONE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UPDATE_LIGHT_ZONE, _async_update_light_zone, UPDATE_LIGHT_ZONE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_GROW_LIGHT, _async_create_grow_light, CREATE_GROW_LIGHT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ASSIGN_SPOT, _async_assign_spot, ASSIGN_SPOT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_REMINDER, _async_create_reminder, CREATE_REMINDER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_DUE_REMINDERS, _async_due_reminders, DUE_REMINDERS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_OVERVIEW, _async_overview, OVERVIEW_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CONFIGURE_LOCK, _async_configure_lock, CONFIGURE_LOCK_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_REQUEST_LOCK, _async_request_lock, REQUEST_LOCK_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_RELEASE_LOCK, _async_release_lock, RELEASE_LOCK_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_UPCOMING_TASKS, _async_upcoming_tasks, UPCOMING_TASKS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_MARK_REMINDER_DONE, _async_mark_reminder_done, MARK_REMINDER_DONE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_DELIVER_REMINDER, _async_deliver_reminder, DELIVER_REMINDER_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_DELIVER_DUE, _async_deliver_due, DELIVER_DUE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_PHASE_TASKS, _async_phase_tasks, PHASE_TASKS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_YIELD_COMPARISON, _async_yield_comparison, YIELD_COMPARISON_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_RIPENING_CORRECTION, _async_ripening_correction, RIPENING_CORRECTION_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_RECORD_HARVEST, _async_record_harvest, RECORD_HARVEST_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_HOUSEHOLD, _async_set_household, SET_HOUSEHOLD_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_DEMAND, _async_set_demand, SET_DEMAND_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_FORECAST_SELF_SUFFICIENCY, _async_forecast_self_sufficiency, FORECAST_SELF_SUFFICIENCY_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_LEVEL_SENSOR, _async_set_level_sensor, SET_LEVEL_SENSOR_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ADD_TANK, _async_add_tank, ADD_TANK_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_SUPPLY_TARGET, _async_set_supply_target, SET_SUPPLY_TARGET_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_OVERSUPPLY_WARNINGS, _async_oversupply_warnings, OVERSUPPLY_WARNINGS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_TANK_FORECAST, _async_tank_forecast, TANK_FORECAST_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_WATER_UPTAKE, _async_water_uptake, WATER_UPTAKE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SELF_SUFFICIENCY, _async_self_sufficiency, SELF_SUFFICIENCY_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_RECORD_PHASE_CHANGE, _async_record_phase_change, RECORD_PHASE_CHANGE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_VALVE, _async_create_valve, CREATE_VALVE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_IRRIGATION_CHECK, _async_irrigation_check, IRRIGATION_CHECK_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CANCEL_PLANTING, _async_cancel_planting, CANCEL_PLANTING_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_GREENHOUSE_GEOMETRY, _async_set_greenhouse_geometry, SET_GREENHOUSE_GEOMETRY_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ARCHIVE_RECORD, _async_archive_record, ARCHIVE_RECORD_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_RENAME_RECORD, _async_rename_record, RENAME_RECORD_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_SEASON_MODE, _async_set_season_mode, SET_SEASON_MODE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_CHECKLIST_ITEM, _async_set_checklist_item, SET_CHECKLIST_ITEM_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_RESET_SEASON_CHECKLIST, _async_reset_season_checklist, RESET_SEASON_CHECKLIST_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_GET_AUTOMATION_SETTINGS, _async_get_automation_settings, GET_AUTOMATION_SETTINGS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_AUTOMATION_SETTINGS, _async_set_automation_settings, SET_AUTOMATION_SETTINGS_SCHEMA, SupportsResponse.NONE),
    (SERVICE_AUTOMATION_PREVIEW, _async_automation_preview, AUTOMATION_PREVIEW_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SEND_TEST_NOTIFICATION, _async_send_test_notification, SEND_TEST_NOTIFICATION_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_PLANTING_DATES, _async_set_planting_dates, SET_PLANTING_DATES_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_RECORD_CIRCUIT_EVENT, _async_record_circuit_event, RECORD_CIRCUIT_EVENT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_RECORD_CALIBRATION, _async_record_calibration, RECORD_CALIBRATION_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_PROBE_CALIBRATION, _async_probe_calibration, PROBE_CALIBRATION_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_ROTATION_PROPOSALS, _async_rotation_proposals, ROTATION_PROPOSALS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SUPPLY_GAPS, _async_supply_gaps, SUPPLY_GAPS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SUPPLY_BREAKDOWN, _async_supply_breakdown, SUPPLY_BREAKDOWN_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CONFIRM_PLANTING_START, _async_confirm_planting_start, CONFIRM_PLANTING_START_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_RESTORE_RECORD, _async_restore_record, RESTORE_RECORD_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_GREENHOUSE_HEATED, _async_set_greenhouse_heated, SET_GREENHOUSE_HEATED_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_UPDATE_FERTILIZER, _async_update_fertilizer, UPDATE_FERTILIZER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_SEASON_AUTO_SWITCH, _async_set_season_auto_switch, SET_SEASON_AUTO_SWITCH_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_SEASON_OVERRIDE, _async_set_season_override, SET_SEASON_OVERRIDE_SCHEMA, SupportsResponse.OPTIONAL),  # stage Q
    (SERVICE_UPDATE_GROW_LIGHT, _async_update_grow_light, UPDATE_GROW_LIGHT_SCHEMA, SupportsResponse.OPTIONAL),
    # stage LR: lighting remainders
    (SERVICE_SLOT_PPFD_TOTAL, _async_slot_ppfd_total, SLOT_PPFD_TOTAL_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_LAMP_ENERGY, _async_lamp_energy, LAMP_ENERGY_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_LIGHT_CONTROL_STATUS, _async_light_control_status, LIGHT_CONTROL_STATUS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CALIBRATE_GROW_LIGHT, _async_calibrate_grow_light, CALIBRATE_GROW_LIGHT_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_RESET_OPERATING_HOURS, _async_reset_operating_hours, RESET_OPERATING_HOURS_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_GROW_LIGHT_TYPE, _async_create_grow_light_type, CREATE_GROW_LIGHT_TYPE_SCHEMA, SupportsResponse.OPTIONAL),
    # stage PR: planning remainders
    (SERVICE_SET_CROP_ATTRIBUTES, _async_set_crop_attributes, SET_CROP_ATTRIBUTES_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_CROP_CLIMATE, _async_set_crop_climate, SET_CROP_CLIMATE_SCHEMA, SupportsResponse.OPTIONAL),  # stage B2
    (SERVICE_SET_CROP_NAMES, _async_set_crop_names, SET_CROP_NAMES_SCHEMA, SupportsResponse.OPTIONAL),  # stage B2
    (SERVICE_SET_CROP_PROPAGATION, _async_set_crop_propagation, SET_CROP_PROPAGATION_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_CROP_PHASE_REFERENCE, _async_set_crop_phase_reference, SET_CROP_PHASE_REFERENCE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CREATE_SEASON_MODE, _async_create_season_mode, CREATE_SEASON_MODE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_SEASON_MODE_SETPOINTS, _async_set_season_mode_setpoints, SET_SEASON_MODE_SETPOINTS_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SEASON_SETPOINTS_STATUS, _async_season_setpoints_status, SEASON_SETPOINTS_STATUS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_UPDATE_REMINDER, _async_update_reminder, UPDATE_REMINDER_SCHEMA, SupportsResponse.OPTIONAL),
    # planting assistant (stage W2-B); global, no entry: never refused by a module switch
    (SERVICE_ASSISTANT_WISH_OPTIONS, _async_assistant_wish_options, ASSISTANT_WISH_OPTIONS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SAVE_ASSISTANT_WISH, _async_save_assistant_wish, SAVE_ASSISTANT_WISH_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ARCHIVE_ASSISTANT_WISH, _async_archive_assistant_wish, ARCHIVE_ASSISTANT_WISH_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_PROPOSE_ASSISTANT_PLAN, _async_propose_assistant_plan, PROPOSE_ASSISTANT_PLAN_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_ACCEPT_ASSISTANT_PLAN, _async_accept_assistant_plan, ACCEPT_ASSISTANT_PLAN_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ARCHIVE_ASSISTANT_PLAN, _async_archive_assistant_plan, ARCHIVE_ASSISTANT_PLAN_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ASSISTANT_PLAN_STEPS, _async_assistant_plan_steps, ASSISTANT_PLAN_STEPS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_CONFIRM_ASSISTANT_STEP, _async_confirm_assistant_step, CONFIRM_ASSISTANT_STEP_SCHEMA, SupportsResponse.OPTIONAL),
    (
        SERVICE_SET_CONTAINER_GROWING_SYSTEM,
        _async_set_container_growing_system,
        SET_CONTAINER_GROWING_SYSTEM_SCHEMA,
        SupportsResponse.OPTIONAL,
    ),
    # isometric view (stage W3-A); not tied to a module switch (developer decision 109)
    (SERVICE_GREENHOUSE_SCENE, _async_greenhouse_scene, GREENHOUSE_SCENE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SKY_STATE, _async_sky_state, SKY_STATE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_STAR_POSITIONS, _async_star_positions, STAR_POSITIONS_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SCENE_OPTIONS, _async_scene_options, SCENE_OPTIONS_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_CONTAINER_BODY, _async_set_container_body, SET_CONTAINER_BODY_SCHEMA, SupportsResponse.OPTIONAL),
    # greenhouse envelope (stage W3-D); the read and the writes are module A data, the calibration is module L
    (SERVICE_GREENHOUSE_ENVELOPE, _async_greenhouse_envelope, GREENHOUSE_ENVELOPE_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_GREENHOUSE_ENVELOPE, _async_set_greenhouse_envelope, SET_GREENHOUSE_ENVELOPE_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_FLOOR_BUILD_UP, _async_set_floor_build_up, SET_FLOOR_BUILD_UP_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_SET_HEATING_POWER, _async_set_heating_power, SET_HEATING_POWER_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_ENVELOPE_CALIBRATION, _async_envelope_calibration, ENVELOPE_CALIBRATION_SCHEMA, SupportsResponse.ONLY),
    # climate check of the planting assistant (stage W3-F2); global, never refused by a module switch
    (SERVICE_CLIMATE_CHECK, _async_climate_check, CLIMATE_CHECK_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_SET_CLIMATE_SETTINGS, _async_set_climate_settings, SET_CLIMATE_SETTINGS_SCHEMA, SupportsResponse.OPTIONAL),
    (SERVICE_CLIMATE_RISKS, _async_climate_risks, CLIMATE_RISKS_SCHEMA, SupportsResponse.ONLY),
    # period reports and the data export (stage RP); the report reads several modules and is not tied to a module switch
    (SERVICE_PERIOD_REPORT, _async_period_report, PERIOD_REPORT_SCHEMA, SupportsResponse.ONLY),
    (SERVICE_EXPORT_DATA, _async_export_data, EXPORT_DATA_SCHEMA, SupportsResponse.OPTIONAL),
    # financial planning (stage FIN); reads several modules, not tied to a module switch; two actions use the network
    (SERVICE_FINANCE_OVERVIEW, finance._async_finance_overview, finance.FINANCE_OVERVIEW_SCHEMA, SupportsResponse.ONLY),  # noqa: SLF001
    (SERVICE_LIST_FINANCE, finance._async_list_finance, finance.LIST_FINANCE_SCHEMA, SupportsResponse.ONLY),  # noqa: SLF001
    (SERVICE_ADD_REFERENCE_PRICE, finance._async_add_reference_price, finance.ADD_REFERENCE_PRICE_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    (SERVICE_RECORD_EXPENSE, finance._async_record_expense, finance.RECORD_EXPENSE_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    (SERVICE_RECORD_INVESTMENT, finance._async_record_investment, finance.RECORD_INVESTMENT_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    (SERVICE_RECORD_HARVEST_USE, finance._async_record_harvest_use, finance.RECORD_HARVEST_USE_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    (SERVICE_SET_FINANCE_SETTINGS, finance._async_set_finance_settings, finance.SET_FINANCE_SETTINGS_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    (SERVICE_PRICE_SUGGESTION, finance._async_price_suggestion, finance.PRICE_SUGGESTION_SCHEMA, SupportsResponse.ONLY),  # noqa: SLF001
    (SERVICE_FETCH_PRICE_INDEX, finance._async_fetch_price_index, finance.FETCH_PRICE_INDEX_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    # EMHASS (stage E1): the setting of a light zone (a record change, never refused) and the view with the prompt (module E)
    (SERVICE_SET_LIGHT_ZONE_EMHASS, emhass._async_set_light_zone_emhass, emhass.SET_LIGHT_ZONE_EMHASS_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    (SERVICE_EMHASS_OVERVIEW, emhass._async_emhass_overview, emhass.EMHASS_OVERVIEW_SCHEMA, SupportsResponse.ONLY),  # noqa: SLF001
    # stage E2: the EMHASS setting of an electric heater (a record change, never refused) and the heater control state (module L)
    (SERVICE_SET_HEATER_EMHASS, emhass._async_set_heater_emhass, emhass.SET_HEATER_EMHASS_SCHEMA, SupportsResponse.OPTIONAL),  # noqa: SLF001
    (SERVICE_HEATER_CONTROL_STATUS, emhass._async_heater_control_status, emhass.HEATER_CONTROL_STATUS_SCHEMA, SupportsResponse.ONLY),  # noqa: SLF001
)

#: Function module whose work an action does (spec: module A is always on, the others can be switched off per entry).
#: Actions that only create or change records, the overview (with its task list, module J) and the release of a
#: maintenance lock are never refused.
_SERVICE_MODULES: dict[str, str] = {
    **dict.fromkeys(
        (
            SERVICE_CHECK_PLANTING, SERVICE_FREE_SLOTS, SERVICE_GROWTH_PREVIEW, SERVICE_GROWTH_BLOCKED_SLOTS,
            SERVICE_YEAR_CALENDAR, SERVICE_PLAN_BACKWARDS, SERVICE_COLUMN_GROWTH_REPORT, SERVICE_FORECAST_SELF_SUFFICIENCY,
            SERVICE_OVERSUPPLY_WARNINGS, SERVICE_ROTATION_PROPOSALS, SERVICE_SUPPLY_GAPS, SERVICE_SUPPLY_BREAKDOWN,
            SERVICE_TEMPERATURE_COMPROMISE,
        ),
        "B",
    ),
    **dict.fromkeys((SERVICE_RECOMMEND_SEASON_MODE, SERVICE_PLANTING_WINDOWS, SERVICE_SEASON_CHECKLIST, SERVICE_SEASON_SETPOINTS_STATUS), "C"),
    **dict.fromkeys(
        (
            SERVICE_ADVISE_TANK_CHANGE, SERVICE_FERTILIZER_STOCK, SERVICE_RECIPE_DOSES, SERVICE_TANK_FORECAST,
            SERVICE_PROBE_CALIBRATION, SERVICE_NUTRIENT_RECIPES, SERVICE_PROPOSE_NUTRIENT_RECIPE, SERVICE_FERTILIZER_DOSE,
            SERVICE_CROP_CONDITIONS, SERVICE_NUTRIENT_GROUPING,
        ),
        "D",
    ),
    **dict.fromkeys(
        (SERVICE_DAYLIGHT_DLI, SERVICE_PLAN_DLI_FILL, SERVICE_ZONE_CONFLICTS, SERVICE_SLOT_PPFD, SERVICE_LIGHT_PLAN,
         SERVICE_SLOT_PPFD_TOTAL, SERVICE_LAMP_ENERGY), "E"
    ),
    **dict.fromkeys(
        (
            SERVICE_DUE_REMINDERS, SERVICE_DELIVER_REMINDER, SERVICE_DELIVER_DUE, SERVICE_MARK_REMINDER_DONE, SERVICE_PHASE_TASKS,
            SERVICE_AUTOMATION_PREVIEW, SERVICE_SEND_TEST_NOTIFICATION,
        ),
        "F",
    ),
    **dict.fromkeys((SERVICE_DISEASE_RISK, SERVICE_WATER_UPTAKE, SERVICE_IRRIGATION_CHECK, SERVICE_REQUEST_LOCK), "G"),
    **dict.fromkeys((SERVICE_YIELD_COMPARISON, SERVICE_RIPENING_CORRECTION, SERVICE_SELF_SUFFICIENCY), "I"),
    **dict.fromkeys((SERVICE_SUNLIT_FRACTION, SERVICE_RELATIVE_DAILY_SUNLIGHT, SERVICE_GLAZING_SHADING), "K"),
    **dict.fromkeys(
        (SERVICE_HEAT_DEMAND, SERVICE_DISTRIBUTE_HEAT, SERVICE_ENVELOPE_CALIBRATION, SERVICE_COLLECTOR_YIELD, SERVICE_HEAT_ENERGY_COST,
         SERVICE_HEATER_CONTROL_STATUS), "L"
    ),
}  # fmt: skip
# Stage C2: `emhass_overview` is not in this map: its lights belong to E and its heaters to L, so it checks both itself.


def _check_module(hass: HomeAssistant, service: str, call: ServiceCall) -> None:
    """Refuse an action whose module is switched off in the options of the entry it is called for."""
    code = _SERVICE_MODULES.get(service)
    entry_id = call.data.get(ATTR_ENTRY_ID)
    if code is None or not entry_id:
        return
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is not None and entry.domain == DOMAIN and not module_enabled(entry.options, code):
        raise _service_error("module_disabled", module=code, target=entry.title)


#: Actions that switch or send something in Home Assistant: refused in the demo world, which never switches or sends
#: (stage W3-C2; the real reminders and locks keep running outside the demo).
_DEMO_REFUSED: frozenset[str] = frozenset(
    {SERVICE_DELIVER_REMINDER, SERVICE_DELIVER_DUE, SERVICE_SEND_TEST_NOTIFICATION, SERVICE_REQUEST_LOCK, SERVICE_RELEASE_LOCK}
)


def _check_simulation(hass: HomeAssistant, call: ServiceCall) -> None:
    """Stage C2: refuse an action that switches or sends while the simulation mode of the greenhouse entry it is called for is on."""
    entry_id = call.data.get(ATTR_ENTRY_ID)
    entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
    if entry is not None and entry.domain == DOMAIN and simulation_mode_on(entry.options):
        raise _service_error("simulation_nothing_switched", target=entry.title)


async def async_handle(hass: HomeAssistant, name: str, func: _Handler, call: ServiceCall) -> ServiceResponse | None:
    """Run one action: the module check, the world of the call (real or demo, ``ha/world.py``) and the error mapping.

    The world is set for the time of the call only; ``set_demo_mode`` always runs in the real world (it switches it).
    """
    _check_module(hass, name, call)
    world = None if name == SERVICE_SET_DEMO_MODE else world_for_call(hass, call.data)
    if world is not None and name in _DEMO_REFUSED:
        raise _service_error("demo_nothing_switched")
    if name in _DEMO_REFUSED:
        _check_simulation(hass, call)
    token = WORLD.set(world)
    try:
        return keyed(await func(hass, call))
    except DomainError as error:
        raise _to_service_error(error) from error
    finally:
        WORLD.reset(token)


def async_register_services(hass: HomeAssistant) -> None:
    """Register all service actions once (component level, not per entry)."""

    def make_handler(name: str, func: _Handler) -> Callable[[ServiceCall], Awaitable[ServiceResponse | None]]:
        async def handler(call: ServiceCall) -> ServiceResponse | None:
            return await async_handle(hass, name, func, call)

        return handler

    for name, func, schema, supports_response in _SERVICES:
        if not hass.services.has_service(DOMAIN, name):
            hass.services.async_register(
                DOMAIN, name, make_handler(name, func), schema=schema, supports_response=supports_response
            )


# ---- names of the former single module -------------------------------------------------------------------------------

#: The modules in the order ``__getattr__`` searches them.
_MODULES = (
    approvals, assistant, climate, common, crops_library, demand, emhass, envelope, evaluation, facility, finance, heat, lighting, monitoring, nutrient,
    planting, records, registry_check, reports, reminders_automation, scene, season, sensors, shading, simulation, technology,
)


def __getattr__(name: str) -> Any:
    """A name of the former single module ``ha/services.py`` that is not imported above (development tools read them).

    The value is the object the module holding it uses, not a copy; assigning to it here does not change that module.
    """
    for module in _MODULES:
        if name in vars(module):
            return vars(module)[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """The names of this package and of its modules, like ``dir`` of the former single module."""
    return sorted({*globals(), *(name for module in _MODULES for name in vars(module))})
