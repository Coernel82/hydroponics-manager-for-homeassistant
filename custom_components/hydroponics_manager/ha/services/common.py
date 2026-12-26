"""What the service modules share: service and field names, value validators, error keys and helpers.

The modules of the functional areas import only from here, never from each other.
"""

import dataclasses
import math
import re
import time
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import Any

import aiohttp
import probatio as vol

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util import dt as dt_util

from ...const import CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM, signal_entry_updated
from ...core.climate_check import CLIMATE_DEFAULTS, SETTING_LIMITS, ClimateContext, settings_of
from ...core.crop_values import FieldOrigin, SourceRef, effective_crop
from ...core.envelope import compute_envelope
from ...core.errors import Archived, DomainError, NotFound, UnitError, ValidationFailed
from ...core.interfaces import Interfaces
from ...core.finance import price_source
from ...core.model.circuit import Circuit, MeasuredQuantity, SensorAssignment, Tank
from ...core.model.common import Record
from ...core.model.container import ContainerType, Slot, Spot
from ...core.model.crops import Crop, CropVariety, Phase
from ...core.model.greenhouse import Greenhouse, SeasonMode
from ...core.model.heat import HeatSystem
from ...core.model.lighting import GrowLight, LightZone, TimeWindow
from ...core.model.planting import Planting
from ...core.open_meteo import ATTRIBUTION
from ...core.modules import ALL_MODULES, ModuleContext
from ...core.phases import find_phase
from ...core.planting_plan import PLANNED_FIELDS
from ...core.repository import Repository
from ...core.scene import scene_settings
from ...core.serde import to_dict
from ...core.units import convert
from ..data import GlobalData, HydroponicsConfigEntry
from ..climate import async_climate_inputs, context_for, home_site, stored_archive
from ..timeseries import HistorySource
from ..world import current as _current_world
from ...core.texts import note


# ---- service and field names -----------------------------------------------------------------------------------------

SERVICE_CREATE_SPOT = "create_spot"
SERVICE_UPDATE_SPOT = "update_spot"  # stage P4R
SERVICE_CREATE_CONTAINER_TYPE = "create_container_type"
SERVICE_CREATE_CROP = "create_crop"
SERVICE_PLANT = "plant"
SERVICE_MOVE_PLANTING = "move_planting"
SERVICE_END_PLANTING = "end_planting"
SERVICE_LIST_SLOTS = "list_slots"
SERVICE_CHECK_PLANTING = "check_planting"
SERVICE_FREE_SLOTS = "free_slots"
SERVICE_GROWTH_PREVIEW = "growth_preview"
SERVICE_SET_DEMO_MODE = "set_demo_mode"
SERVICE_CREATE_COLLECTOR_TYPE = "create_collector_type"
SERVICE_CREATE_COLLECTOR_ARRAY = "create_collector_array"
SERVICE_CREATE_HEAT_STORAGE = "create_heat_storage"
SERVICE_CREATE_HEAT_CONSUMER = "create_heat_consumer"
SERVICE_LIST_HEAT_SYSTEM = "list_heat_system"
SERVICE_HEAT_DEMAND = "heat_demand"
SERVICE_DISTRIBUTE_HEAT = "distribute_heat"
# stage HS: heat system V1 capture
SERVICE_UPDATE_COLLECTOR_ARRAY = "update_collector_array"
SERVICE_SET_HORIZON_PROFILE = "set_horizon_profile"
SERVICE_UPDATE_COLLECTOR_TYPE = "update_collector_type"
SERVICE_UPDATE_HEAT_STORAGE = "update_heat_storage"
SERVICE_UPDATE_HEAT_CONSUMER = "update_heat_consumer"
SERVICE_CREATE_AUXILIARY_HEATER = "create_auxiliary_heater"
SERVICE_UPDATE_AUXILIARY_HEATER = "update_auxiliary_heater"
SERVICE_COLLECTOR_YIELD = "collector_yield"
SERVICE_HEAT_ENERGY_COST = "heat_energy_cost"
SERVICE_SET_ELECTRICITY_PRICE = "set_electricity_price"
SERVICE_SET_HEAT_SOURCE_AVAILABLE = "set_heat_source_available"  # stage AV
SERVICE_LIST_DISEASE_THRESHOLDS = "list_disease_thresholds"
SERVICE_ADVISE_TANK_CHANGE = "advise_tank_change"
SERVICE_DISEASE_RISK = "disease_risk"
SERVICE_RECOMMEND_SEASON_MODE = "recommend_season_mode"
SERVICE_DAYLIGHT_DLI = "daylight_dli"
SERVICE_PLAN_DLI_FILL = "plan_dli_fill"
SERVICE_SET_TANK_CHANGE_SETTINGS = "set_tank_change_settings"
SERVICE_SET_DISEASE_THRESHOLDS = "set_disease_thresholds"
SERVICE_LIST_SEASON_RULES = "list_season_rules"
SERVICE_SET_SEASON_RULES = "set_season_rules"
SERVICE_LIST_INVENTORY = "list_inventory"
SERVICE_ASSIGN_SENSOR = "assign_sensor"
SERVICE_LIST_SENSORS = "list_sensors"
SERVICE_HISTORY_SOURCES = "history_sources"
SERVICE_INFLUX_WRITE_STATUS = "influx_write_status"
SERVICE_UNASSIGN_SENSOR = "unassign_sensor"
SERVICE_ASSIGN_ACTUATOR = "assign_actuator"
SERVICE_UNASSIGN_ACTUATOR = "unassign_actuator"
SERVICE_LIST_ACTUATORS = "list_actuators"
SERVICE_TECHNOLOGY_SCHEMATIC = "technology_schematic"
SERVICE_RUN_SCENARIO = "run_scenario"
SERVICE_LIST_SCENARIOS = "list_scenarios"
SERVICE_SET_GREENHOUSE_LOCATION = "set_greenhouse_location"
SERVICE_SUNLIT_FRACTION = "sunlit_fraction"
SERVICE_RELATIVE_DAILY_SUNLIGHT = "relative_daily_sunlight"
SERVICE_GLAZING_SHADING = "glazing_shading"
SERVICE_COLUMN_GROWTH_REPORT = "column_growth_report"
SERVICE_TEMPERATURE_COMPROMISE = "temperature_compromise"
SERVICE_IRRADIANCE_FORECAST = "irradiance_forecast"
SERVICE_CREATE_VARIETY = "create_variety"
SERVICE_SET_VARIETY_GROWTH = "set_variety_growth"
SERVICE_SET_CROP_GROUP = "set_crop_group"
SERVICE_LIST_LIBRARY = "list_library"
SERVICE_SET_CROP_GROWTH_HEIGHT = "set_crop_growth_height"
SERVICE_ASSIGN_GROW_LIGHT = "assign_grow_light"
SERVICE_SET_GREENHOUSE_HEIGHTS = "set_greenhouse_heights"
SERVICE_SET_CROP_PHASES = "set_crop_phases"
SERVICE_GROWTH_BLOCKED_SLOTS = "growth_blocked_slots"
SERVICE_YEAR_CALENDAR = "year_calendar"
SERVICE_PLAN_BACKWARDS = "plan_backwards"
SERVICE_PLANTING_WINDOWS = "planting_windows"
SERVICE_SEASON_CHECKLIST = "season_checklist"
SERVICE_FERTILIZER_STOCK = "fertilizer_stock"
SERVICE_RECIPE_DOSES = "recipe_doses"
SERVICE_NUTRIENT_RECIPES = "nutrient_recipes"
SERVICE_PROPOSE_NUTRIENT_RECIPE = "propose_nutrient_recipe"
SERVICE_FERTILIZER_DOSE = "fertilizer_dose"
SERVICE_CROP_CONDITIONS = "crop_conditions"
SERVICE_NUTRIENT_GROUPING = "nutrient_grouping"
SERVICE_SET_NUTRIENT_COMPROMISE_SETTINGS = "set_nutrient_compromise_settings"
SERVICE_ZONE_CONFLICTS = "zone_conflicts"
SERVICE_SLOT_PPFD = "slot_ppfd"
SERVICE_LIGHT_PLAN = "light_plan"
SERVICE_SET_LIGHT_SCHEDULE = "set_light_schedule"
ATTR_WINDOWS = "windows"
ATTR_DIM_PERCENT = "dim_percent"
SERVICE_CREATE_FERTILIZER = "create_fertilizer"
SERVICE_CREATE_CIRCUIT = "create_circuit"
SERVICE_CREATE_RECIPE = "create_recipe"
SERVICE_CREATE_LIGHT_ZONE = "create_light_zone"
SERVICE_UPDATE_LIGHT_ZONE = "update_light_zone"  # stage P4R
SERVICE_CREATE_GROW_LIGHT = "create_grow_light"
SERVICE_ASSIGN_SPOT = "assign_spot"
SERVICE_CREATE_REMINDER = "create_reminder"
SERVICE_DUE_REMINDERS = "due_reminders"
SERVICE_OVERVIEW = "overview"
SERVICE_CONFIGURE_LOCK = "configure_maintenance_lock"
SERVICE_REQUEST_LOCK = "request_maintenance_lock"
SERVICE_RELEASE_LOCK = "release_maintenance_lock"
ATTR_LOCK_ENTITY = "lock_entity_id"
ATTR_AUTO_OFF_MIN = "auto_off_min"
ATTR_MINUTES = "minutes"
SERVICE_UPCOMING_TASKS = "upcoming_tasks"
ATTR_LIMIT = "limit"
SERVICE_MARK_REMINDER_DONE = "mark_reminder_done"
SERVICE_DELIVER_REMINDER = "deliver_reminder"
SERVICE_DELIVER_DUE = "deliver_due"
SERVICE_PHASE_TASKS = "phase_tasks"
SERVICE_SET_HOUSEHOLD = "set_household"
SERVICE_SET_DEMAND = "set_demand"
SERVICE_SELF_SUFFICIENCY = "self_sufficiency"
SERVICE_SET_LEVEL_SENSOR = "set_level_sensor"
SERVICE_TANK_FORECAST = "tank_forecast"
SERVICE_ADD_TANK = "add_tank"
SERVICE_SET_SUPPLY_TARGET = "set_supply_target"
SERVICE_OVERSUPPLY_WARNINGS = "oversupply_warnings"
ATTR_AMOUNT_PER_WEEK = "amount_per_week"
ATTR_GROWTH_HEIGHT = "growth_height_m"
ATTR_PHASES = "phases"
ATTR_ENABLED = "enabled"
ATTR_DAYS = "days"
ATTR_INTERVAL_DAYS = "interval_days"
ATTR_TOPUP_RATIO = "topup_ratio"
ATTR_THRESHOLDS = "thresholds"
ATTR_SEASON_MODE = "season_mode"
ATTR_SEASON_RULES = "rules"
ATTR_ZONE = "zone"
ATTR_WHEN = "when"
ATTR_QUANTITY = "quantity"
ATTR_SCOPE_KIND = "scope_kind"
ATTR_SCOPE = "scope"
ATTR_INPUT_UNIT = "input_unit"
ATTR_ASSIGNMENT_ID = "assignment_id"
ATTR_VALID_MIN = "valid_min"
ATTR_VALID_MAX = "valid_max"
ATTR_LATITUDE = "latitude"
ATTR_LONGITUDE = "longitude"
ATTR_ELEVATION = "elevation_m"
ATTR_TIMEZONE = "timezone"
ATTR_RESET = "reset"
ATTR_DAY = "day"
ATTR_TILT_DEG = "tilt"
ATTR_AZIMUTH = "azimuth"
ATTR_HOURS = "hours"
ATTR_GROWTH_HABIT = "growth_habit"
ATTR_GROUP = "group"
ATTR_GROW_LIGHT = "grow_light"
ATTR_EAVE_HEIGHT = "eave_height_m"
ATTR_RIDGE_HEIGHT = "ridge_height_m"
ATTR_DURATION_DAYS = "duration_days"
ATTR_SURPLUS_TOLERANCE = "surplus_tolerance"
SERVICE_WATER_UPTAKE = "water_uptake"
SERVICE_FORECAST_SELF_SUFFICIENCY = "forecast_self_sufficiency"
SERVICE_RECORD_HARVEST = "record_harvest"
SERVICE_YIELD_COMPARISON = "yield_comparison"
SERVICE_RIPENING_CORRECTION = "ripening_correction"
SERVICE_RECORD_PHASE_CHANGE = "record_phase_change"
SERVICE_CREATE_VALVE = "create_valve"
SERVICE_IRRIGATION_CHECK = "irrigation_check"
SERVICE_CANCEL_PLANTING = "cancel_planting"
SERVICE_SET_GREENHOUSE_GEOMETRY = "set_greenhouse_geometry"
SERVICE_ARCHIVE_RECORD = "archive_record"
SERVICE_RENAME_RECORD = "rename_record"
SERVICE_SET_SEASON_MODE = "set_season_mode"
SERVICE_SET_CHECKLIST_ITEM = "set_checklist_item"
SERVICE_RESET_SEASON_CHECKLIST = "reset_season_checklist"
SERVICE_GET_AUTOMATION_SETTINGS = "get_automation_settings"
SERVICE_SET_AUTOMATION_SETTINGS = "set_automation_settings"
SERVICE_AUTOMATION_PREVIEW = "automation_preview"
SERVICE_SEND_TEST_NOTIFICATION = "send_test_notification"
SERVICE_CROP_DETAILS = "crop_details"
SERVICE_SET_CROP_VALUES = "set_crop_values"
SERVICE_SET_CROP_NOTE = "set_crop_note"
# stage RC: register checker, release signature, control approval
SERVICE_CHECK_REGISTRY = "check_registry"
SERVICE_VERIFY_REGISTRY_RELEASE = "verify_registry_release"
SERVICE_CONTROL_APPROVAL_TARGETS = "control_approval_targets"
SERVICE_REQUEST_CONTROL_APPROVAL = "request_control_approval"
SERVICE_GRANT_CONTROL_APPROVAL = "grant_control_approval"
SERVICE_REVOKE_CONTROL_APPROVAL = "revoke_control_approval"
SERVICE_LIST_CONTROL_APPROVALS = "list_control_approvals"
SERVICE_DEMAND_SUGGESTIONS = "demand_suggestions"
SERVICE_SET_PLANTING_DATES = "set_planting_dates"
SERVICE_RECORD_CIRCUIT_EVENT = "record_circuit_event"
SERVICE_RECORD_CALIBRATION = "record_calibration"
SERVICE_PROBE_CALIBRATION = "probe_calibration"
SERVICE_ROTATION_PROPOSALS = "rotation_proposals"
SERVICE_SUPPLY_GAPS = "supply_gaps"
SERVICE_SUPPLY_BREAKDOWN = "supply_breakdown"
SERVICE_CONFIRM_PLANTING_START = "confirm_planting_start"
SERVICE_RESTORE_RECORD = "restore_record"
SERVICE_SET_GREENHOUSE_HEATED = "set_greenhouse_heated"
SERVICE_UPDATE_FERTILIZER = "update_fertilizer"
SERVICE_SET_SEASON_AUTO_SWITCH = "set_season_auto_switch"
SERVICE_SET_SEASON_OVERRIDE = "set_season_override"  # stage Q
SERVICE_UPDATE_GROW_LIGHT = "update_grow_light"
# lighting remainders (stage LR)
SERVICE_SLOT_PPFD_TOTAL = "slot_ppfd_total"
SERVICE_LAMP_ENERGY = "lamp_energy"
SERVICE_CALIBRATE_GROW_LIGHT = "calibrate_grow_light"
SERVICE_RESET_OPERATING_HOURS = "reset_operating_hours"
SERVICE_CREATE_GROW_LIGHT_TYPE = "create_grow_light_type"
# light control (stage LC): read only; the release switch is only in the options flow
SERVICE_LIGHT_CONTROL_STATUS = "light_control_status"
# period reports and the data export (stage RP)
SERVICE_PERIOD_REPORT = "period_report"
SERVICE_EXPORT_DATA = "export_data"
# stage FIN: financial planning
SERVICE_FINANCE_OVERVIEW = "finance_overview"
SERVICE_LIST_FINANCE = "list_finance"
SERVICE_ADD_REFERENCE_PRICE = "add_reference_price"
SERVICE_RECORD_EXPENSE = "record_expense"
SERVICE_RECORD_INVESTMENT = "record_investment"
SERVICE_RECORD_HARVEST_USE = "record_harvest_use"
SERVICE_SET_FINANCE_SETTINGS = "set_finance_settings"
SERVICE_PRICE_SUGGESTION = "price_suggestion"
SERVICE_FETCH_PRICE_INDEX = "fetch_price_index"
# stage E1: EMHASS (the integration never calls EMHASS; it offers the load and reads the plan back)
SERVICE_SET_LIGHT_ZONE_EMHASS = "set_light_zone_emhass"
SERVICE_EMHASS_OVERVIEW = "emhass_overview"
# stage E2: EMHASS for the electric heaters (thermal loads) and the heater control
SERVICE_SET_HEATER_EMHASS = "set_heater_emhass"
SERVICE_HEATER_CONTROL_STATUS = "heater_control_status"
ATTR_GROW_LIGHT_TYPE = "grow_light_type"
ATTR_HOURS_THRESHOLD = "hours_threshold"
ATTR_PPFD_ON = "ppfd_on"
ATTR_PPFD_OFF = "ppfd_off"
ATTR_SENSOR_ENTITY = "sensor_entity_id"
ATTR_TIME_ON = "time_on"
ATTR_TIME_OFF = "time_off"
ATTR_WINDOW_MINUTES = "window_minutes"
ATTR_LINK = "link"
ATTR_MANUFACTURER = "manufacturer"
ATTR_MODEL = "model"
ATTR_SOURCE_TEXT = "source"
# planning remainders (stage PR)
SERVICE_SET_CROP_ATTRIBUTES = "set_crop_attributes"
SERVICE_SET_CROP_PROPAGATION = "set_crop_propagation"
SERVICE_SET_CROP_PHASE_REFERENCE = "set_crop_phase_reference"
# stage B2: own climate values and own crop names
SERVICE_SET_CROP_CLIMATE = "set_crop_climate"
SERVICE_SET_CROP_NAMES = "set_crop_names"
ATTR_PHASE_KEY = "phase"
SERVICE_CREATE_SEASON_MODE = "create_season_mode"
SERVICE_SET_SEASON_MODE_SETPOINTS = "set_season_mode_setpoints"
SERVICE_SEASON_SETPOINTS_STATUS = "season_setpoints_status"
SERVICE_UPDATE_REMINDER = "update_reminder"
ATTR_PURPOSE = "purpose"
ATTR_HARVEST_MODE = "harvest_mode"
ATTR_LIGHT_CLASS = "light_class"
ATTR_NAME_DE = "name_de"
ATTR_NAME_EN = "name_en"
ATTR_TIME_REFERENCE = "time_reference"
ATTR_ESCALATION = "escalation"
ATTR_AFTER_DAYS = "after_days"
ATTR_FROM_PRESET = "from_preset"
ATTR_AIR_TEMPERATURE_MIN = "air_temperature_min"
ATTR_AIR_TEMPERATURE_MAX = "air_temperature_max"
ATTR_LIGHT_HOURS_TARGET = "light_hours_target"
ATTR_VENTILATION_NOTE = "ventilation_note"
ATTR_SETPOINT_SOURCE = "setpoint_source"
# planting assistant (stage W2-B)
SERVICE_ASSISTANT_WISH_OPTIONS = "assistant_wish_options"
SERVICE_SAVE_ASSISTANT_WISH = "save_assistant_wish"
SERVICE_ARCHIVE_ASSISTANT_WISH = "archive_assistant_wish"
SERVICE_PROPOSE_ASSISTANT_PLAN = "propose_assistant_plan"
SERVICE_ACCEPT_ASSISTANT_PLAN = "accept_assistant_plan"
SERVICE_ARCHIVE_ASSISTANT_PLAN = "archive_assistant_plan"
SERVICE_ASSISTANT_PLAN_STEPS = "assistant_plan_steps"
SERVICE_CONFIRM_ASSISTANT_STEP = "confirm_assistant_step"
SERVICE_SET_CONTAINER_GROWING_SYSTEM = "set_container_growing_system"
# isometric view (stage W3-A)
SERVICE_GREENHOUSE_SCENE = "greenhouse_scene"
SERVICE_SKY_STATE = "sky_state"
SERVICE_STAR_POSITIONS = "star_positions"
SERVICE_SCENE_OPTIONS = "scene_options"
SERVICE_SET_CONTAINER_BODY = "set_container_body"
# greenhouse envelope (stage W3-D)
SERVICE_GREENHOUSE_ENVELOPE = "greenhouse_envelope"
SERVICE_SET_GREENHOUSE_ENVELOPE = "set_greenhouse_envelope"
SERVICE_SET_FLOOR_BUILD_UP = "set_floor_build_up"
SERVICE_SET_HEATING_POWER = "set_heating_power"
SERVICE_ENVELOPE_CALIBRATION = "envelope_calibration"
# climate check of the planting assistant (stage W3-F2)
SERVICE_CLIMATE_CHECK = "climate_check"
SERVICE_SET_CLIMATE_SETTINGS = "set_climate_settings"
SERVICE_CLIMATE_RISKS = "climate_risks"
ATTR_DIMMABLE = "dimmable"
ATTR_DIM_ENTITY = "dim_entity_id"
ATTR_MIN_DIM_PERCENT = "min_dim_percent"
ATTR_EFFICIENCY = "efficiency_umol_j"
ATTR_HEADING_DEG = "heading_deg"
ATTR_SPECTRUM_PRESET = "spectrum_preset"
ATTR_SPECTRUM_SHARES = "spectrum_shares"
ATTR_STANDBY_W = "standby_w"
ATTR_REORDER_THRESHOLD_ML = "reorder_threshold_ml"
ATTR_BREAK_QUIET = "break_quiet"
ATTR_PRESET = "preset"
ATTR_HEATED = "heated"
ATTR_INCLUDE_ARCHIVED = "include_archived"
ATTR_KEY = "key"
ATTR_START_EVENT = "start_event"
ATTR_DERIVE = "derive"
ATTR_FERTILIZERS = "fertilizers"
ATTR_ML = "ml"
ATTR_WATER_L = "water_l"
ATTR_PH_AFTER = "ph_after"
ATTR_EC_AFTER = "ec_after"
ATTR_NOTE = "note"
ATTR_HORIZON_DAYS = "horizon_days"
ATTR_BASIS = "basis"
ATTR_CLEAR = "clear"
ATTR_TEXT = "text"
ATTR_ORIGIN = "origin"
ATTR_EVIDENCE_LEVEL = "evidence_level"
ATTR_PORTION_G = "portion_g"
ATTR_PORTIONS_PER_WEEK = "portions_per_week"
ATTR_HARVEST_MONTHS = "harvest_months"
ATTR_SUITABLE_MONTHS = "suitable_months"
ATTR_CARE_RULES = "care_rules"
ATTR_ITEM = "item"
ATTR_DONE = "done"
ATTR_DEFAULT_CHANNELS = "default_channels"
ATTR_QUIET_START = "quiet_start"
ATTR_QUIET_END = "quiet_end"
ATTR_KINDS = "kinds"
ATTR_TARGET = "target"
ATTR_KIND = "kind"
ATTR_RECORD = "record"
ATTR_COMPASS_ANGLE = "compass_angle"
ATTR_WIDTH = "width"
ATTR_DEPTH = "depth"

ATTR_ENTRY_ID = "entry_id"
ATTR_NAME = "name"
ATTR_CONTAINER_TYPE = "container_type"
ATTR_X = "x"
ATTR_Y = "y"
ATTR_Z = "z"
ATTR_HEADING = "heading"
ATTR_COMPASS_DIRECTION = "compass_direction"  # stage P4R: compass bearing in degrees (0 = north, clockwise)
ATTR_COLOUR = "colour"
ATTR_LAYOUT = "layout"
ATTR_ORIENTATION_MODEL = "orientation_model"
ATTR_COUNT_DIRECTION = "count_direction"
ATTR_SCIENTIFIC_NAME = "scientific_name"
ATTR_SPOT = "spot"
ATTR_SLOT_ID = "slot_id"
ATTR_LEVEL = "level"
ATTR_SLOT_INDEX = "slot_index"
ATTR_SIDE = "side"
ATTR_CROP = "crop"
ATTR_TARGET_KIND = "target_kind"  # stage RC: control approval
ATTR_REGISTRY_VALUES = "registry_values"
ATTR_OWN_TARGETS = "own_targets"
ATTR_APPROVAL_ID = "approval_id"
ATTR_PERSON = "person"
ATTR_RELEASE = "release"
ATTR_SIGNATURE = "signature"
ATTR_PLANT_COUNT = "plant_count"
ATTR_START = "start"
ATTR_END = "end"
ATTR_PLANTING_ID = "planting_id"
ATTR_TO_SLOT_ID = "to_slot_id"
ATTR_AT = "at"
ATTR_LEVEL_ENTITY = "level_entity_id"
ATTR_LEVEL_UNIT = "level_unit"
ATTR_WINDOW_DAYS = "window_days"
ATTR_PERSON_COUNT = "person_count"
ATTR_AMOUNT = "amount_per_person_per_week"
ATTR_UNIT = "unit"
ATTR_MONTHS = "months"
ATTR_MONTH = "month"
ATTR_CATEGORY = "category"
ATTR_WEIGHT_KG = "weight_kg"
ATTR_PIECE_COUNT = "piece_count"
ATTR_FINAL = "final"
ATTR_YEAR = "year"
ATTR_VARIETY = "variety"
ATTR_HARVEST_WEEK_START = "harvest_week_start"
ATTR_DIRECTION = "direction"
ATTR_FERTILIZER = "fertilizer"
ATTR_CIRCUIT = "circuit"
ATTR_TANKS = "tanks"
ATTR_CROPS = "crops"
ATTR_STRONG_PERCENT = "strong_percent"
ATTR_NOT_TOLERATED_PERCENT = "not_tolerated_percent"
ATTR_PH_STRONG_UNITS = "ph_strong_units"
ATTR_TEMPERATURE_STRONG_KELVIN = "temperature_strong_kelvin"
ATTR_PH_NOT_TOLERATED_UNITS = "ph_not_tolerated_units"
ATTR_PHASE = "phase"
ATTR_LITERS = "liters"
ATTR_ZONE = "zone"
ATTR_GROW_LIGHT = "grow_light"
ATTR_STOCK_ML = "stock_ml"
ATTR_CONCENTRATION = "concentration"
ATTR_COMPOSITION = "composition"
ATTR_COMPOSITION_BASIS = "composition_basis"
ATTR_STAGE = "stage"
ATTR_SYSTEM = "system"
ATTR_RECIPE = "recipe"
ATTR_VOLUME_L = "volume_l"
ATTR_ITEMS = "items"
ATTR_ML_PER_L = "ml_per_l"
ATTR_DARK_PHASE_HOURS = "dark_phase_hours"
ATTR_DLI_TARGET = "dli_target_mol_m2_d"
ATTR_DIMMING = "dimming"  # stage A1: kind of the dimming profile of a light zone
ATTR_RAMP_MINUTES = "ramp_minutes"
ATTR_DIM_POINTS = "dim_points"
ATTR_ENTITY = "entity_id"
ATTR_POWER_W = "power_w"
ATTR_PPF = "ppf_umol_s"
ATTR_BEAM_ANGLE = "beam_angle_deg"
ATTR_MOUNT_HEIGHT = "mount_height_m"
ATTR_TILT = "tilt_deg"
ATTR_LIGHT_ZONE = "light_zone"
ATTR_REMINDER = "reminder"
ATTR_INTERVAL_DAYS = "interval_days"
ATTR_FIRST_DUE = "first_due"
ATTR_CARE_RULE = "care_rule"
ATTR_NOTIFY_TARGET = "notify_target"
ATTR_TODO_ENTITY = "todo_entity_id"
ATTR_SPOTS = "spots"
ATTR_INTERVAL_MIN = "interval_min"
ATTR_OPEN_S = "open_s"
ATTR_FLOW_ENTITY = "flow_entity_id"
ATTR_FLOW_UNIT = "flow_unit"
ATTR_MIN_FLOW = "min_flow_l_min"
ATTR_WISH_ID = "wish_id"
ATTR_PLAN_ID = "plan_id"
ATTR_STEP_KEY = "step_key"
ATTR_FINGERPRINT = "fingerprint"
ATTR_GROWING_SYSTEM = "growing_system"
ATTR_PROPAGATION = "propagation"
ATTR_PLANTS_PER_SLOT = "plants_per_slot"
# isometric view (stage W3-A): the body of a container type and the view's weather entity
ATTR_BODY_SHAPE = "body_shape"
ATTR_BODY_DIAMETER = "body_diameter_m"
ATTR_BODY_LENGTH = "body_length_m"
ATTR_BODY_WIDTH = "body_width_m"
ATTR_BODY_HEIGHT = "body_height_m"
ATTR_WEATHER_ENTITY = "weather_entity"


# ---- value validators ------------------------------------------------------------------------------------------------


def _finite(value: float) -> float:
    """Refuse inf and nan: ``float()`` accepts them, but no length, angle or amount can be infinite or undefined."""
    if not math.isfinite(value):
        raise vol.Invalid("value must be a finite number")
    return value


#: A float that is a real number (no inf, no nan). Every numeric float field of the schemas uses it.
_FLOAT = vol.All(vol.Coerce(float), _finite)


def _aware(value: datetime) -> datetime:
    """Return a timezone-aware datetime (naive input is read in the Home Assistant time zone)."""
    return dt_util.as_utc(value)


_DATETIME = vol.All(cv.datetime, _aware)
_NAME = vol.All(cv.string, vol.Length(min=1))

_MONTH_LIST = vol.All(cv.ensure_list, [vol.All(vol.Coerce(int), vol.Range(min=1, max=12))])

_POSITIVE = vol.All(_FLOAT, vol.Range(min=0, min_included=False))
# Durations that end up in a time step: bounded so the date arithmetic cannot overflow (developer default limits).
_DAYS = vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=3650))  # developer default: at most ten years
_MINUTES = vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=10080))  # developer default: at most one week
_SECONDS = vol.All(_FLOAT, vol.Range(min=0, min_included=False, max=86400))  # developer default: at most one day

_MONTH = vol.All(vol.Coerce(int), vol.Range(min=1, max=12))


# ---- error keys ------------------------------------------------------------------------------------------------------

#: Translation keys (section ``exceptions``) for domain errors that a service can raise. A static set (no file read in
#: the event loop); ``tests/core/test_error_keys.py`` checks it against every raise site and both translations.
DOMAIN_ERROR_KEYS = frozenset(
    {
        "not_found",
        # financial planning (stage FIN)
        "price_crop_missing",
        "price_date_missing",
        "expense_date_missing",
        "investment_date_missing",
        "harvest_use_amount_missing",
        "harvest_use_gift_revenue",
        # greenhouse envelope (stage W3-D)
        "material_unknown",
        # stage IW: InfluxDB writing (prefix rule)
        "influx_measurement_prefix",
        "influx_prefix_empty",
        # stage P4R: glazed areas of a face, colour of a light zone
        "glazed_area_invalid",
        "colour_invalid",
        # stage E1: the EMHASS setting of a light zone
        "emhass_load_index_invalid",
        "emhass_startup_penalty_invalid",
        # stage E2: the control entity of an EMHASS heater
        "heater_control_entity_domain",
        # stage A1: dimming profile of a light zone
        "dimming_ramp_invalid",
        "dimming_ramp_missing",
        "dimming_points_missing",
        "dimming_point_invalid",
        "dimming_points_unsorted",
        "infiltration_class_unknown",
        "heated_layer_out_of_range",
        "archived",
        "ambiguous_reference",
        "slot_required",
        "id_not_new",
        "kind_not_allowed",
        "occupancy_overlap",
        "no_open_occupancy",
        "same_slot",
        "move_not_after_start",
        "occupancy_end_not_after_start",
        "occupancy_needs_start",
        "occupancy_needs_slot_and_planting",
        "must_be_positive",
        "grid_needs_rows_columns",
        "ring_needs_levels_slots",
        "missing_geometry_value",
        "unsupported_layout_combination",
        "unsupported_sides",
        "value_negative",
        "scientific_name_required",
        "crop_names_registry_owned",  # stage B2: core/crop_names.rename_crop
        "amount_negative",
        # stage NR: the composition of a fertilizer
        "composition_element_unknown",
        "composition_value_invalid",
        "composition_basis_invalid",
        "composition_basis_without_composition",
        "approval_without_targets",
        # stage RC: control approval
        "approval_value_contradictory",
        "approval_value_unknown",
        "approval_exists",
        "approval_state",
        "approval_person_unknown",
        "approval_crop_required",
        "approval_time_needs_timezone",
        "approval_own_target_empty",
        "approval_own_target_unit",
        "approval_own_target_domain",
        "azimuth_out_of_range",
        "crop_and_category_exclusive",
        "crop_required",
        "dim_level_invalid",
        # stage PR: planning remainders
        "escalation_step_invalid",
        "reminder_field_not_for_kind",
        "reminder_field_not_clearable",
        "propagation_reference_invalid",
        # stage LR: lighting remainders
        "calibration_factor_invalid",
        "link_invalid",
        "beam_angle_invalid",
        "hours_reminder_needs_lamp",
        "elevation_out_of_range",
        "escalation_not_ascending",
        "fraction_out_of_range",
        "history_record_use_archive",
        "interval_not_positive",
        "latitude_out_of_range",
        "location_needs_both",
        "lock_auto_off_not_positive",
        "longitude_out_of_range",
        "min_above_target",
        "month_out_of_range",
        "name_required",
        "period_end_before_start",
        "ppm_scale_unknown",
        "preset_file_invalid",
        "preset_key_invalid",
        "range_min_above_max",
        "range_min_greater_than_max",
        "registry_invalid",
        "ridge_below_eave",
        "spectrum_shares_invalid",
        "still_referenced",
        "tank_change_interval_not_positive",
        "tank_change_topup_ratio_not_positive",
        "time_not_aware",
        "time_window_invalid",
        "timezone_unknown",
        "transmission_out_of_range",
        "unit_ambiguous",
        "unit_missing",
        "unit_unknown",
        "value_not_positive",
        "variety_exists",
        "variety_of_other_crop",
        "volume_not_positive",
        "channel_invalid",
        "automation_kind_unknown",
        "lead_days_invalid",
        "clock_invalid",
        "value_out_of_range",
        "event_in_future",
        "dosing_needs_fertilizer",
        "refill_needs_water",
        "calibration_not_supported",
        "phase_key_duplicate",
        "planting_not_planned",
        "start_event_required",
        "restore_crop_archived",
        "kind_quiet_incomplete",
        "kind_quiet_conflict",
        "dim_settings_need_dimmable",
        # planting assistant (stage W2-A, core)
        "assistant_wish_incomplete",
        "assistant_months_required",
        "assistant_month_not_selectable",
        "assistant_plan_active",
        "assistant_entry_not_loaded",
        "assistant_slot_not_free",
        "assistant_step_done",
        "assistant_step_cancelled",
        # isometric view (stage W3-A, core)
        "display_option_unknown",
        "display_option_not_boolean",
        "display_option_not_allowed",
        "weather_entity_invalid",
    }
)
#: Fallback key for any domain error that is not in ``DOMAIN_ERROR_KEYS``.
FALLBACK_ERROR_KEY = "domain_error"
#: Translation keys raised by the Home Assistant layer itself.
LAYER_ERROR_KEYS = frozenset(
    {
        # stage RC
        "release_signature_encoding",
        # stage P4R
        "spot_update_empty",
        "light_zone_update_empty",
        "dimming_none_with_values",  # stage A1
        "glazed_area_outside_face",
        "glazed_area_face_unknown",
        "demand_target_required",
        "harvest_amount_required",
        "reminder_one_trigger",
        "phase_reminder_incomplete",
        "flow_unit_required",
        "entry_not_found",
        "entry_not_loaded",
        "demo_nothing_switched",
        "simulation_nothing_switched",  # stage C2
        "wrong_entry_type",
        "wrong_entry_type_heat_system",
        "storage_unreadable",
        "unknown_entry_type",
        "preset_incomplete",
        "circuit_has_tanks",
        "circuit_sensor_before_tanks",
        "growth_space_conflict",
        "growth_light_conflict",
        "growth_roof_conflict",
        "temperature_conflict",
        "light_in_zone",
        "light_target_one",
        "calibration_clear_alone",
        # stage PR: planning remainders
        "propagation_values_missing",
        "phase_reference_needs_own_phases",
        "crop_attributes_missing",
        # stage B2: own climate values and own crop names
        "crop_climate_missing",
        "crop_names_missing",
        "crop_names_registry_owned",
        "season_setpoints_missing",
        "reminder_update_empty",
        "light_window_invalid",
        "sensor_scope_missing",
        "sensor_unit_missing",
        # stage TS: actuator assignments
        "actuator_place_missing",
        "actuator_consumer_unknown",
        # stage SIM: the simulation runs on the demo world only
        "simulation_needs_demo",
        "tank_level_entity_in_use",
        "crop_exists",
        "module_disabled",
        "planting_not_started",
        "planting_cancel_refused",
        "entry_required",
        "floor_plan_needs_both",
        "checklist_item_unknown",
        "crop_values_missing",
        "crop_value_set_and_cleared",
        "care_rule_key_duplicate",
        "portion_needs_frequency",
        "planting_dates_set_and_cleared",
        "planting_dates_not_derived",
        "sensor_not_assigned",
        "name_taken",
        "phase_unknown",
        "planting_start_unconfirmed",
        "preset_complete",
        "preset_layout_mismatch",
        "preset_unknown",
        "fertilizer_update_empty",
        "fertilizer_value_set_and_cleared",
        # stage NR
        "nutrient_recipes_target",
        "fertilizer_dose_target",
        "fertilizer_composition_basis_missing",
        "task_list_tick_only",
        "task_list_item_gone",
        "light_value_set_and_cleared",
        "grow_light_update_empty",
        "heat_target_required",
        "heat_target_not_greenhouse",
        "heat_target_third_party",
        "heat_zone_taken",
        # stage HS: heat system V1 capture
        "heat_update_empty",
        "heat_iam_duplicate_angles",
        "heat_horizon_duplicate_azimuth",
        "heat_sensor_unknown",
        "heat_sensor_wrong_quantity",
        "electricity_price_one_source",
        "sensor_scope_heat_system_only",
        # stage E1: EMHASS
        "sensor_scope_light_zone_only",
        "emhass_load_index_required",
        "emhass_load_index_taken",
        # stage E2: an electric heater of the greenhouse
        "heater_unknown",
        # planting assistant (stage W2-B)
        "assistant_no_proposal",
        "assistant_no_plan",
        "container_system_required",
        # stage W2-C: the proposal changed between showing and accepting
        "assistant_proposal_changed",
        # isometric view (stage W3-A)
        "value_set_and_cleared",
        "container_body_update_empty",
        # greenhouse envelope (stage W3-D)
        "surface_unknown",
        "floor_preset_and_layers",
        "floor_not_set",
        # climate check (stage W3-F2)
        "climate_crop_or_planting",
        # heating power of the greenhouse (stage W3-F3)
        "heating_power_missing",
        # availability switch per heat source (stage AV)
        "availability_source_required",
        "availability_heating_power_missing",
        # data export (stage RP)
        "demo_export_refused",
        "export_failed",
        # financial planning (stage FIN)
        "grams_per_bunch_needs_bunch",
        "expense_link_unknown",
        "expense_fields_missing",
        "expense_amount_missing",
        "expense_quantity_missing",
        "investment_fields_missing",
        "off_category_missing",
        "price_fetch_failed",
        "finance_fetch_demo_refused",
        "genesis_token_missing",
    }
)
ALL_ERROR_KEYS = DOMAIN_ERROR_KEYS | LAYER_ERROR_KEYS | {FALLBACK_ERROR_KEY}


# ---- helpers ---------------------------------------------------------------------------------------------------------


def _service_error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key, translation_placeholders=placeholders)


def _to_service_error(error: DomainError) -> ServiceValidationError:
    """Map a domain error to a translated ``ServiceValidationError``."""
    if error.translation_key in DOMAIN_ERROR_KEYS:
        return _service_error(error.translation_key, **error.placeholders)
    return _service_error(FALLBACK_ERROR_KEY, detail=str(error))


def _get_entry(hass: HomeAssistant, entry_id: str, entry_type: str) -> HydroponicsConfigEntry:
    """Return the loaded entry of the given type or raise a translated error."""
    entry = _get_loaded_entry(hass, entry_id)
    if entry.runtime_data.entry_type != entry_type:  # the key names the expected type
        key = "wrong_entry_type_heat_system" if entry_type == ENTRY_TYPE_HEAT_SYSTEM else "wrong_entry_type"
        raise _service_error(key, target=entry.title)
    return entry


def _get_loaded_entry(hass: HomeAssistant, entry_id: str) -> HydroponicsConfigEntry:
    """Return the loaded entry of either type (greenhouse or heat system) or raise a translated error.

    During a call in the demo world (stage W3-C2, ``ha/world.py``) it is the entry of that world: the real entries are
    not visible there.
    """
    world = _current_world()
    if world is not None:
        found = world.entry(entry_id)
        if found is None:
            raise _service_error("entry_not_found", target=entry_id)
        return found  # type: ignore[return-value]
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None or entry.domain != DOMAIN:
        raise _service_error("entry_not_found", target=entry_id)
    if entry.state is not ConfigEntryState.LOADED:
        raise _service_error("entry_not_loaded", target=entry.title)
    return entry


def _view_entry(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> HydroponicsConfigEntry:
    """The entry whose view settings apply (display options, projection, weather entity): always the real greenhouse entry.

    Owner decision 2026-11-04: the settings of the view stay the same whether the demo is on or off. In the demo world they
    are read from and written to the real entry of the same id; they are view preferences, not greenhouse data, and the one
    exception to "the demo never writes real data". Without a loaded real entry the demo's own record is used.
    """
    if not entry.runtime_data.is_demo:
        return entry
    real = hass.config_entries.async_get_entry(entry.entry_id)
    if real is None or real.domain != DOMAIN or real.state is not ConfigEntryState.LOADED:
        return entry
    return real


def _resolve_heat_system(
    hass: HomeAssistant, reference: str, current: HydroponicsConfigEntry | None = None
) -> tuple[HydroponicsConfigEntry, str]:
    """The heat-system entry and the id of its heat system that ``reference`` names (developer decision 27).

    ``reference`` is the entry id, the heat system id or a name (the entry title or the heat system name, compared
    without case). The store of an entry is known while it is loaded, or for ``current`` while it is set up (the entry
    is not marked loaded yet then). Raises a translated error if nothing matches, a name matches several heat systems,
    or the named entry is not loaded.
    """
    def own(entry: Any) -> Any:  # the entry object that carries the runtime data
        return current if current is not None and entry.entry_id == current.entry_id else entry

    def usable(entry: Any) -> bool:
        return own(entry) is current or entry.state is ConfigEntryState.LOADED

    entries = [e for e in _entries(hass) if e.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HEAT_SYSTEM]
    if current is not None and current.runtime_data.entry_type == ENTRY_TYPE_HEAT_SYSTEM and all(
        e.entry_id != current.entry_id for e in entries
    ):
        entries.append(current)
    found = [e for e in entries if e.entry_id == reference]
    found = found or [e for e in entries if usable(e) and own(e).runtime_data.heat_system_id == reference]
    if not found:
        wanted = " ".join(reference.split()).casefold()
        for entry in entries:
            names = {entry.title}
            if usable(entry):
                data = own(entry).runtime_data
                try:
                    names.add(data.repository.get(HeatSystem, data.heat_system_id or "").name)
                except NotFound:
                    pass
            if wanted in {" ".join(n.split()).casefold() for n in names if n}:
                found.append(entry)
        if len(found) > 1:
            raise ValidationFailed("ambiguous_reference", kind="HeatSystem", value=reference)
    if not found:
        raise NotFound("not_found", kind="HeatSystem", id=reference)
    if not usable(found[0]):
        raise _service_error("entry_not_loaded", target=found[0].title)
    entry = own(found[0])
    return entry, entry.runtime_data.heat_system_id or ""


def _global(hass: HomeAssistant) -> GlobalData:
    """The global data of the running call: the demo world's during a call in the demo (``ha/world.py``), else the real."""
    world = _current_world()
    if world is not None:
        return world.global_data
    data: GlobalData = hass.data[DOMAIN]
    return data


def _season_mode_name(hass: HomeAssistant, mode_id: str | None) -> str:
    """The name of a season mode for a result text (stage Q); its id when it no longer exists."""
    if not mode_id:
        return ""
    found = next((m for m in _global(hass).repository.list(SeasonMode) if isinstance(m, SeasonMode) and m.id == mode_id), None)
    return found.name if found is not None else mode_id


def _entries(hass: HomeAssistant) -> list[Any]:
    """The config entries of the running call: the entries of the demo world during a call in the demo, else the real."""
    world = _current_world()
    if world is not None:
        return world.entries()
    return list(hass.config_entries.async_entries(DOMAIN))


def _entry_by_id(hass: HomeAssistant, entry_id: str) -> Any:
    """The config entry with this id in the world of the running call (loaded or not), else ``None``."""
    world = _current_world()
    if world is not None:
        return world.entry(entry_id)
    entry = hass.config_entries.async_get_entry(entry_id)
    return entry if entry is not None and entry.domain == DOMAIN else None


def _resolve[T: Record](
    repo: Repository,
    cls: type[T],
    reference: str,
    *,
    id_prefixes: Iterable[str] = (),
    names: Callable[[Any], Iterable[str]] = lambda record: (record.name,),
) -> T:
    """Find a record by id, by id with a known prefix, or by (case-insensitive) name; raise if unknown or ambiguous."""
    for candidate in (reference, *(prefix + reference for prefix in id_prefixes)):
        try:
            record = repo.get(cls, candidate)
        except NotFound:
            continue
        if record.archived:
            raise Archived("archived", kind=cls.__name__, id=record.id)
        return record  # type: ignore[return-value]
    wanted = reference.casefold()
    matches = [r for r in repo.list(cls) if wanted in {n.casefold() for n in names(r) if n}]
    if len(matches) > 1:
        exact = [r for r in matches if r.name.casefold() == wanted]  # the own name wins over common/scientific names
        if len(exact) == 1:
            return exact[0]  # type: ignore[return-value]
        # stage B2: a current name wins over a former scientific name (a crop is still found by its old name, but not before
        # another crop that has that name now)
        current = [r for r in matches if wanted not in {n.casefold() for n in getattr(r, "former_scientific_names", ())}]
        if len(current) == 1:
            return current[0]  # type: ignore[return-value]
        raise ValidationFailed("ambiguous_reference", kind=cls.__name__, value=reference)
    if not matches:
        raise NotFound("not_found", kind=cls.__name__, id=reference)
    return matches[0]  # type: ignore[return-value]


def _resolve_container_type(repo: Repository, reference: str) -> ContainerType:
    """Find a container type: exact id, then the user's own types by name, then a shipped preset by key, then by name.

    The user's own types come before the presets, so a preset never hides a type of the same name.
    """
    wanted = reference.casefold()
    named = [r for r in repo.list(ContainerType) if isinstance(r, ContainerType) and r.name.casefold() == wanted]
    for candidates in (
        [reference],
        [r.id for r in named if not r.id.startswith("preset:")],
        ["preset:" + reference],
        [r.id for r in named if r.id.startswith("preset:")],
    ):
        found = []
        for record_id in candidates:
            try:
                found.append(repo.get(ContainerType, record_id))
            except NotFound:
                continue
        if len(found) > 1:
            raise ValidationFailed("ambiguous_reference", kind="ContainerType", value=reference)
        if found:
            if found[0].archived:
                raise Archived("archived", kind="ContainerType", id=found[0].id)
            return found[0]  # type: ignore[return-value]
    raise NotFound("not_found", kind="ContainerType", id=reference)


def _resolve_variety(hass: HomeAssistant, crop: Crop, reference: str | None) -> CropVariety | None:
    """Find a variety of ``crop`` by id or by (case-insensitive) name; ``None`` if no reference is given."""
    if not reference:
        return None
    repo = _global(hass).repository
    for candidate in (reference, "variety:" + reference):
        try:
            record = repo.get(CropVariety, candidate)
        except NotFound:
            continue
        if record.archived:
            raise Archived("archived", kind="CropVariety", id=record.id)
        if record.crop_id != crop.id:
            raise ValidationFailed("variety_of_other_crop", variety=reference, crop=crop.name)
        return record  # type: ignore[return-value]
    wanted = reference.casefold()
    matches = [v for v in repo.list(CropVariety) if isinstance(v, CropVariety) and v.crop_id == crop.id and v.name.casefold() == wanted]
    if not matches:
        raise NotFound("not_found", kind="CropVariety", id=reference)
    return matches[0]


def _variety_id(hass: HomeAssistant, crop: Crop, reference: str | None) -> str | None:
    variety = _resolve_variety(hass, crop, reference)
    return variety.id if variety else None


def _crop_names(crop: Crop) -> Iterable[str]:
    # stage B2: a former scientific name still finds the crop after a rename (spec: old names stay synonyms)
    return (crop.name, crop.scientific_name, *crop.common_names_de, *crop.common_names_en, *crop.former_scientific_names)


def _get_active[T: Record](repo: Repository, cls: type[T], record_id: str) -> T:
    record = repo.get(cls, record_id)
    if record.archived:
        raise Archived("archived", kind=cls.__name__, id=record_id)
    return record  # type: ignore[return-value]


def _commit(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> None:
    """Persist (debounced) and tell the entities of the entry that data changed (the demo world: neither)."""
    if entry.runtime_data.is_demo:
        return
    entry.runtime_data.async_schedule_save()
    async_dispatcher_send(hass, signal_entry_updated(entry.entry_id))


def _refresh_entries(hass: HomeAssistant) -> None:
    """Tell the entities of every loaded entry that shared (global) data changed.

    The own to-do lists derive items from global records too (a fertilizer to reorder, the care rules of a crop), so a
    change there shows at once instead of with the next refresh. A change in the demo world changes no entity.
    """
    if _current_world() is not None:
        return
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is ConfigEntryState.LOADED:
            async_dispatcher_send(hass, signal_entry_updated(entry.entry_id))


#: Kinds whose names must be unique among the active records of one entry (developer decision 22): a name used by two
#: of them would make a reference by name ambiguous.
UNIQUE_NAME_KINDS: tuple[type[Record], ...] = (Spot, Circuit, LightZone, GrowLight, Tank)


def _check_name_free(repo: Repository, cls: type[Record], name: str, own_id: str | None = None) -> None:
    """Refuse a name that another active record of the same kind in this entry has (case-insensitive, trimmed)."""
    wanted = " ".join(name.split()).casefold()
    for record in repo.list(cls):
        if record.id != own_id and " ".join(record.name.split()).casefold() == wanted:
            raise _service_error("name_taken", name=name)


def _planting_phases(glob: Repository, planting: Planting) -> tuple[Phase, ...]:
    """The phases of a planting: its variety's own phases if it has any, else those of the crop (own, else the ones the
    library builds from registry durations)."""
    if planting.variety:
        try:
            variety = glob.get(CropVariety, planting.variety)
        except NotFound:
            variety = None
        if isinstance(variety, CropVariety) and variety.phases:
            return variety.phases
    try:
        crop = glob.get(Crop, planting.crop_id)
    except NotFound:
        return ()
    return effective_crop(glob, crop, planting.variety).crop.phases  # type: ignore[arg-type]


def _crop_phases(glob: Repository, crop: Crop) -> list[Phase]:
    """The phases of a crop and of its varieties (a phase reminder of the crop applies to the plantings of each)."""
    phases = list(effective_crop(glob, crop).crop.phases)
    phases += [p for v in glob.list(CropVariety) if isinstance(v, CropVariety) and v.crop_id == crop.id for p in v.phases]
    return phases


def _library_phases(glob: Repository) -> list[Phase]:
    """The phases of every active crop and variety of the library (a recipe names a phase key, no crop)."""
    phases = [p for c in glob.list(Crop) if isinstance(c, Crop) for p in effective_crop(glob, c).crop.phases]
    phases += [p for v in glob.list(CropVariety) if isinstance(v, CropVariety) for p in v.phases]
    return phases


def _resolve_phase(phases: Iterable[Phase], reference: str) -> str:
    """The key of the phase ``reference`` names (its key, else its name); a translated error if none or several match."""
    items = list(phases)
    wanted = reference.strip()
    if any(p.key == wanted for p in items):
        return wanted
    folded = wanted.casefold()
    keys = sorted({p.key for p in items if p.key and p.name.strip().casefold() == folded})
    if len(keys) > 1:
        raise ValidationFailed("ambiguous_reference", kind="Phase", value=reference)
    if keys:
        return keys[0]
    found = find_phase(items, reference)  # a name of an older version written as a key (``Seedling`` -> ``seedling``)
    if found is not None and found.key:
        return str(found.key)
    raise _service_error("phase_unknown", phase=reference)


def _check_crop_name_free(repo: Repository, name: str, own_id: str | None = None) -> None:
    """Refuse a crop name that an active crop already has as its name or a common name (it would be ambiguous).

    The scientific name may repeat: an own crop of the same species is allowed (address it by its own name or id).
    """
    wanted = name.casefold()
    for crop in repo.list(Crop):
        if not isinstance(crop, Crop) or crop.id == own_id:
            continue
        if wanted in {n.casefold() for n in (crop.name, *crop.common_names_de, *crop.common_names_en) if n}:
            raise _service_error("crop_exists", crop=name, id=crop.id)


def _resolve_slot(repo: Repository, data: Any) -> Slot:
    """Find the target slot by id, or by spot (id or name) plus level, index and optional side."""
    if slot_id := data.get(ATTR_SLOT_ID):
        return _get_active(repo, Slot, slot_id)
    if not (spot_reference := data.get(ATTR_SPOT)):
        raise ValidationFailed("slot_required")
    spot = _resolve(repo, Spot, spot_reference)
    side = data.get(ATTR_SIDE)
    matches = [
        slot
        for slot in repo.list(Slot)
        if isinstance(slot, Slot)
        and slot.spot_id == spot.id
        and slot.level == data[ATTR_LEVEL]
        and slot.index == data[ATTR_SLOT_INDEX]
        and (side is None or (slot.side is not None and slot.side.value == side))
    ]
    if not matches:
        raise NotFound("not_found", kind="Slot", id=f"{spot.name}/{data[ATTR_LEVEL]}/{data[ATTR_SLOT_INDEX]}")
    return matches[0]


def _planned_row(planting: Planting) -> dict[str, str | None]:
    return {name: _iso(getattr(planting, name)) for name in PLANNED_FIELDS}


def _grow_light_fields(light: GrowLight) -> dict[str, Any]:
    """Every stored property of a grow light under its service field name (inventory row, ``update_grow_light`` answer).

    ``None`` = not set. The place is ``assignment_kind``/``assignment_id``; the name and id are added by the caller.
    """
    return {
        "entity_id": light.entity_id, "power_w": light.power_w, "dimmable": light.dimmable,
        "dim_entity_id": light.dim_entity_id, "min_dim_percent": light.min_dim_percent, "ppf_umol_s": light.ppf_umol_s,
        "efficiency_umol_j": light.efficiency_umol_j, "beam_angle_deg": light.beam_angle_deg, "x": light.x_m, "y": light.y_m,
        "mount_height_m": light.mount_height_m, "heading_deg": light.heading_deg, "tilt_deg": light.tilt_deg,
        "spectrum_preset": light.spectrum_preset.value if light.spectrum_preset is not None else None,
        "spectrum_shares": to_dict(light.spectrum_shares), "standby_w": light.standby_w,
        "assignment_kind": light.assignment_kind.value, "assignment_id": light.assignment_id,
        # stage LR: counted hours (None = not counted yet), the linked type and the calibration with its provenance
        "operating_hours": light.operating_hours, "operating_hours_since": _iso(light.operating_hours_since),
        "grow_light_type_id": light.grow_light_type_id, "calibration": to_dict(light.calibration),
    }  # fmt: skip


def _household(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> tuple[tuple[Repository, ...], tuple[str, ...]]:
    """The other greenhouse entries of the household: the loaded ones, and the titles of those that are not loaded.

    The household is shared (developer decision 20): its demand is compared with all greenhouses. An entry that is not
    loaded is named in the assumptions of the result, never silently left out.
    """
    repos: list[Repository] = []
    missing: list[str] = []
    for other in _entries(hass):
        if other.entry_id == entry.entry_id or other.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_GREENHOUSE:
            continue
        if other.state is not ConfigEntryState.LOADED:
            missing.append(other.title)
            continue
        repos.append(other.runtime_data.repository)
    return tuple(repos), tuple(missing)


def _household_entries(hass: HomeAssistant) -> tuple[dict[str, Repository], tuple[str, ...]]:
    """Every greenhouse entry of the household: the loaded ones by entry id, and the titles of those not loaded.

    The planting assistant plans across the household (developer decisions 20 and 101); an entry that is not loaded is
    named in the assumptions of the result, never silently left out.
    """
    repos: dict[str, Repository] = {}
    missing: list[str] = []
    for entry in _entries(hass):
        if entry.data.get(CONF_ENTRY_TYPE) != ENTRY_TYPE_GREENHOUSE:
            continue
        if entry.state is not ConfigEntryState.LOADED:
            missing.append(entry.title)
            continue
        repos[entry.entry_id] = entry.runtime_data.repository
    return repos, tuple(missing)


def _commit_household(hass: HomeAssistant, entry_ids: Iterable[str]) -> None:
    """Persist the global store and the named greenhouse entries (debounced) and refresh the entities of every entry.

    For writes of the planting assistant: the plan and its confirmations are global, its plantings belong to entries.
    In the demo world nothing is saved or refreshed.
    """
    if _current_world() is not None:
        return
    _global(hass).async_schedule_save()
    for entry_id in dict.fromkeys(entry_ids):
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is not None and entry.domain == DOMAIN and entry.state is ConfigEntryState.LOADED:
            entry.runtime_data.async_schedule_save()
    _refresh_entries(hass)


def _module_context(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> ModuleContext:
    """The context of a module run for a greenhouse entry, with the other greenhouses of the household.

    Stage C2: a real greenhouse entry with an InfluxDB writer hands its queue (``BufferedSink``) to the modules as
    ``Interfaces.time_series_sink``; it queues only while the write switch is on and neither the demo nor the simulation mode is.
    The demo world gets the dummy sink (it never writes)."""
    repos, missing = _household(hass, entry)
    writer = getattr(entry.runtime_data, "influx_writer", None)
    sink = getattr(writer, "sink", None)
    interfaces = Interfaces(time_series_sink=sink) if sink is not None and not entry.runtime_data.is_demo else Interfaces()
    return ModuleContext(
        repository=entry.runtime_data.repository,
        interfaces=interfaces,
        global_repository=_global(hass).repository,
        household_repositories=repos,
        household_missing=missing,
        site=home_site(hass),  # stage Q2: the daylight of the season photoperiod where the greenhouse has no own site
        timezone=dt_util.get_default_time_zone(),  # stage C1: the clock of the light schedules
    )


def _module_response(hass: HomeAssistant, entry: HydroponicsConfigEntry, code: str, operation: str, *args: Any) -> dict:
    """Run one read-only module operation and return status, value, assumptions and causes as plain data."""
    context = _module_context(hass, entry)
    result = getattr(ALL_MODULES[code](context), operation)(*args)
    return {
        "status": result.status.value,
        "value": to_dict(result.value),
        "assumptions": list(result.assumptions),
        "causes": list(result.causes),
    }


def _greenhouse_id(entry: HydroponicsConfigEntry) -> str:
    return entry.runtime_data.greenhouse_id or ""


def _source_row(ref: SourceRef) -> dict[str, Any]:
    return dataclasses.asdict(ref) | {"marks": list(ref.marks)}


def _ref_row(origin: FieldOrigin | None) -> dict[str, Any] | None:
    """Where a value comes from (``own``, ``registry`` ...) and, for a registry value, its sources."""
    if origin is None:
        return None
    return {"origin": origin.origin, "registry": _origin_row(origin)}


def _origin_row(origin: FieldOrigin | None) -> dict[str, Any] | None:
    if origin is None or origin.origin != "registry":
        return None
    return {
        "registry_value_ids": list(origin.registry_value_ids), "minimum": origin.minimum, "maximum": origin.maximum,
        "unit": origin.unit, "rationale": origin.rationale, "sources": [_source_row(s) for s in origin.sources],
        # stage D1 (decision 36): the value of one variety, or a crop value that holds only for these flowering types
        "variety_id": origin.variety_id, "flowering_types": list(origin.flowering_types),
    }  # fmt: skip


async def _site(hass: HomeAssistant, entry: HydroponicsConfigEntry | None) -> tuple[float, float, float, Any]:
    """Latitude, longitude, elevation and time zone: the greenhouse site if it has one, else the Home Assistant location.

    Read at call time and never stored or logged by this integration. A greenhouse needs both latitude and longitude to
    override the Home Assistant position; elevation and time zone fall back separately.
    """
    greenhouse = None
    if entry is not None:
        data = entry.runtime_data
        try:
            greenhouse = data.repository.get(Greenhouse, data.greenhouse_id or "")
        except NotFound:
            greenhouse = None
    own = greenhouse is not None and greenhouse.latitude is not None and greenhouse.longitude is not None
    latitude = greenhouse.latitude if own else hass.config.latitude  # type: ignore[union-attr]
    longitude = greenhouse.longitude if own else hass.config.longitude  # type: ignore[union-attr]
    elevation = greenhouse.elevation_m if greenhouse is not None and greenhouse.elevation_m is not None else float(hass.config.elevation)
    zone_name = greenhouse.timezone if greenhouse is not None and greenhouse.timezone else hass.config.time_zone
    return latitude, longitude, elevation, await _async_time_zone(zone_name) or dt_util.UTC


async def _async_time_zone(name: str) -> Any:
    """The time zone ``name`` or ``None`` if unknown or malformed; the zone file is read outside the event loop."""
    try:
        return await dt_util.async_get_time_zone(name)
    except ValueError:  # a malformed key ('/Europe/Berlin', 'Europe//Berlin') is not a ZoneInfoNotFoundError
        return None


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


_PREFETCH_CACHE_KEY = "hydroponics_manager_prefetch_cache"
_PREFETCH_CACHE_SECONDS = 1800.0  # developer default: forecasts change slowly; spares the provider repeated identical calls


async def _prefetch_json(hass: HomeAssistant, url: str) -> Any:
    """GET a JSON document asynchronously (outside the modules, which are synchronous); ``None`` on any failure.

    Successful documents are kept in memory for a short time (never persisted; the URL may contain the site).
    """
    cache: dict[str, tuple[float, Any]] = hass.data.setdefault(_PREFETCH_CACHE_KEY, {})
    now = time.monotonic()
    for key in [k for k, (stamp, _doc) in cache.items() if now - stamp > _PREFETCH_CACHE_SECONDS]:
        del cache[key]
    if url in cache:
        return cache[url][1]
    try:
        async with async_get_clientsession(hass).get(url, timeout=aiohttp.ClientTimeout(total=20)) as response:
            response.raise_for_status()
            document = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        return None
    cache[url] = (now, document)
    return document


def _fetcher(document: Any) -> Callable[[str], Any]:
    def fetch(_url: str) -> Any:
        if document is None:
            raise ConnectionError
        return document

    return fetch


def _history_source(hass: HomeAssistant, entry: HydroponicsConfigEntry) -> HistorySource:
    """The history source of a call for ``entry`` (stage W3-E): InfluxDB first when configured, else the recorder."""
    repo = entry.runtime_data.repository
    return HistorySource(
        hass,
        [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment)],
        getattr(entry.runtime_data, "influx", None),
    )


def _price_sensor(hass: HomeAssistant, repo: Any) -> tuple[Any, list[SensorAssignment]]:
    """The price source and the transient assignment of the entity set in the heat view (with the entity's unit now)."""
    source = price_source(repo)
    extra: list[SensorAssignment] = []
    if source.kind == "sensor" and not source.assigned and source.entity_id:
        state = hass.states.get(source.entity_id)
        unit = state.attributes.get("unit_of_measurement") if state is not None else None
        if unit:  # never stored; without a unit the read stays unknown
            extra.append(SensorAssignment(name=f"price {source.entity_id}", quantity=MeasuredQuantity.ELECTRICITY_PRICE, entity_id=source.entity_id, input_unit=unit))
    return source, extra


def history_source_for_finance(hass: HomeAssistant, entry: Any) -> HistorySource:
    """The history source of a finance read: the assignments of the entry (price, energy meters) plus the heat-view entity."""
    repo = entry.runtime_data.repository
    _source, extra = _price_sensor(hass, repo)
    assignments = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment)]
    return HistorySource(hass, [*assignments, *extra], getattr(entry.runtime_data, "influx", None))


def _recorder_module(hass: HomeAssistant, entry: HydroponicsConfigEntry, code: str) -> tuple[Any, Any] | None:
    """Module ``code`` with the history source (read it with ``source.async_run``); ``None`` without any history source.

    The name stays from before stage W3-E: the source reads InfluxDB first when it is configured, else the recorder.
    """
    source = _history_source(hass, entry)
    if not source.available:
        return None
    repo = entry.runtime_data.repository
    context = ModuleContext(repository=repo, interfaces=Interfaces(time_series_source=source), global_repository=_global(hass).repository)
    return ALL_MODULES[code](context), source


_NO_RECORDER = {
    "status": "unknown", "value": None, "assumptions": [], "causes": [note("misc.recorder_not_loaded")],
    "history_source": "none", "history_sources": {},
}  # fmt: skip

_WINDOW_PATTERN = re.compile(r"^(\d{1,2}):(\d{2})-(\d{1,2}):(\d{2})$")


def _parse_window(text: str) -> TimeWindow:
    """Parse ``HH:MM-HH:MM`` (local time of day; an end before the start crosses midnight)."""
    match = _WINDOW_PATTERN.match(text.strip())
    if match is None:
        raise _service_error("light_window_invalid", window=text)
    start_h, start_m, end_h, end_m = (int(group) for group in match.groups())
    if start_h > 23 or end_h > 23 or start_m > 59 or end_m > 59:  # noqa: PLR2004
        raise _service_error("light_window_invalid", window=text)
    return TimeWindow(start_minute=start_h * 60 + start_m, end_minute=end_h * 60 + end_m)


def _window_text(window: TimeWindow) -> str:
    """``HH:MM-HH:MM``, the inverse of ``_parse_window``."""
    return (
        f"{window.start_minute // 60:02d}:{window.start_minute % 60:02d}-{window.end_minute // 60:02d}:{window.end_minute % 60:02d}"
    )


def _result_response(result: Any, source: Any = None) -> dict:
    """The response of a result; with a history source also ``history_source`` and its fallback notes (stage W3-E)."""
    response = {
        "status": result.status.value,
        "value": to_dict(result.value),
        "assumptions": list(result.assumptions),
        "causes": list(result.causes),
    }
    return source.apply(response) if isinstance(source, HistorySource) else response


# ---- greenhouse envelope (stage W3-D) -----------------------------------------------------------------------------


def _assignment_of(repo: Any, quantity: MeasuredQuantity) -> SensorAssignment | None:
    """The active greenhouse-wide assignment of ``quantity`` (a scoped one only when no greenhouse-wide one exists)."""
    found = [a for a in repo.list(SensorAssignment) if isinstance(a, SensorAssignment) and not a.archived and a.quantity is quantity]
    found.sort(key=lambda a: a.scope_kind is not None)
    return found[0] if found else None


def _current_wind(hass: HomeAssistant, entry: HydroponicsConfigEntry, given: float | None = None) -> dict[str, Any]:
    """The wind speed now (m/s) and its source: given > assigned wind sensor > weather entity of the view > none."""
    if given is not None:
        return {"speed_m_s": given, "source": "given", "entity_id": None}
    repo = entry.runtime_data.repository
    sensor = _assignment_of(repo, MeasuredQuantity.WIND_SPEED)
    if sensor is not None:
        state = hass.states.get(sensor.entity_id)
        try:
            speed = convert(float(state.state), sensor.input_unit, "speed") if state is not None else None
        except (ValueError, UnitError):
            speed = None
        return {"speed_m_s": speed, "source": "sensor", "entity_id": sensor.entity_id}
    settings = scene_settings(_view_entry(hass, entry).runtime_data.repository)
    weather = settings.weather_entity_id if settings is not None else None
    state = hass.states.get(weather) if weather else None
    if state is not None:
        try:
            raw = float(state.attributes.get("wind_speed"))  # type: ignore[arg-type]
            speed = convert(raw, state.attributes.get("wind_speed_unit") or "km/h", "speed")
        except (TypeError, ValueError, UnitError):
            speed = None
        if speed is not None and math.isfinite(speed):
            return {"speed_m_s": speed, "source": "weather_entity", "entity_id": weather}
    return {"speed_m_s": None, "source": "none", "entity_id": None}


def _envelope_of(hass: HomeAssistant, entry: HydroponicsConfigEntry, wind_given: float | None = None) -> tuple[Any, dict[str, Any], Greenhouse]:
    """The envelope result of a greenhouse entry, the wind used and the greenhouse."""
    data = entry.runtime_data
    greenhouse = _get_active(data.repository, Greenhouse, data.greenhouse_id or "")
    wind = _current_wind(hass, entry, wind_given)
    result = compute_envelope(greenhouse, wind_speed_m_s=wind["speed_m_s"], wind_source=wind["source"])
    return result, wind, greenhouse


# ---- climate check (stage W3-F2) ----------------------------------------------------------------------------------


def _settings_rows(settings: Any, origins: dict[str, str]) -> dict[str, Any]:
    return {name: {"value": getattr(settings, name), "origin": origins.get(name), "default": getattr(CLIMATE_DEFAULTS, name),
                   "min": SETTING_LIMITS[name][0], "max": SETTING_LIMITS[name][1]} for name in SETTING_LIMITS}  # fmt: skip


async def async_climate_context(hass: HomeAssistant, *, allow_fetch: bool = True, force: bool = False) -> ClimateContext:
    """The climate context of the call's world: the household settings, the outside data and the greenhouses."""
    settings, origins, _record = settings_of(_global(hass).repository)
    inputs = await async_climate_inputs(hass, settings, origins, allow_fetch=allow_fetch, force=force)
    return context_for(hass, inputs, _entries(hass))


def climate_meta(hass: HomeAssistant, context: ClimateContext) -> dict[str, Any]:
    """What a response says about the outside data: forecast days, the archive (never the site) and the settings."""
    inputs = context.inputs
    forecast = inputs.forecast
    return {
        "forecast_days": sum(1 for d in forecast.days if d is not None) if forecast is not None else 0,
        "forecast_first": forecast.first_day.isoformat() if forecast is not None else None,
        "archive": stored_archive(hass),
        "climatology": inputs.climatology is not None,
        "solar": inputs.sun is not None,
        "causes": list(inputs.causes),
        "settings": _settings_rows(inputs.settings, dict(inputs.settings_origin)),
        "greenhouses": {entry_id: to_dict(thermal) for entry_id, thermal in context.thermals.items()},
        "attribution": ATTRIBUTION,
    }


def _heat_repositories(hass: HomeAssistant) -> list[tuple[str, Repository]]:
    """``(entry id, repository)`` of every loaded heat-system entry in the world of the call (stage E2)."""
    from homeassistant.config_entries import ConfigEntryState  # noqa: PLC0415 - only needed here

    return [
        (e.entry_id, e.runtime_data.repository) for e in _entries(hass)
        if e.state is ConfigEntryState.LOADED and e.data.get(CONF_ENTRY_TYPE) == ENTRY_TYPE_HEAT_SYSTEM
    ]  # fmt: skip


def _heater_sources(hass: HomeAssistant, entry: Any) -> list[Any]:
    """The electric heat sources of a greenhouse entry in the world of the call (stage E2, ``core/emhass_heater``)."""
    from ...core.emhass_heater import heater_sources  # noqa: PLC0415 - keeps the import graph of this module small

    data = entry.runtime_data
    greenhouse = next((g for g in data.repository.list(Greenhouse) if isinstance(g, Greenhouse) and g.id == data.greenhouse_id), None)
    return heater_sources(entry.entry_id, greenhouse, _heat_repositories(hass))[0]


def resolve_heater(hass: HomeAssistant, entry: Any, reference: str) -> Any:
    """A heat source of the greenhouse by its key (``greenhouse`` or an auxiliary heater id) or its name (case-insensitive)."""
    sources = _heater_sources(hass, entry)
    found = next((h for h in sources if h.key == reference), None)
    if found is None:
        named = [h for h in sources if h.name.casefold() == reference.casefold()]
        found = named[0] if len(named) == 1 else None
    if found is None:
        raise _service_error("heater_unknown", heater=reference)
    return found
