"""English templates (area: heater control, stage E2)."""

TEXTS: dict[str, str] = {
    "heater_control.blocked_release_off": "the release switch of the heater control is off (options of the greenhouse)",
    "heater_control.blocked_module_disabled": "module L (heat and energy) is switched off",
    "heater_control.blocked_no_approval": "no granted control approval covers the heater {heater}",
    "heater_control.blocked_no_active_planting": "no planting stands in the greenhouse, so no control approval can cover it",
    "heater_control.no_crop_no_frost_protection": "no crop stands in the greenhouse: the integration gives no frost protection now (the frost floor comes from the crops standing in it)",
    "heater_control.blocked_approval_not_matching": "no granted approval of the heater covers the crop {crop} in the phase {phase}",
    "heater_control.blocked_not_available": "the heat source is marked as not available",
    "heater_control.blocked_entity_not_assigned": "no control entity is chosen for the heater",
    "heater_control.blocked_entity_domain": "the entity {entity} is neither a switch nor a climate entity",
    "heater_control.blocked_temperature_unknown": "the temperature of the heater is not known",
    "heater_control.blocked_limits_unknown": "the minimum temperature of the heater is not known",
    "heater_control.reason_frost": "frost protection: {temperature:g} degC is below the frost floor {floor:g} degC",
    "heater_control.reason_maximum": "{temperature:g} degC is above the maximum {maximum:g} degC",
    "heater_control.reason_plan_on": "the EMHASS plan says on ({power:g} W)",
    "heater_control.reason_plan_off": "the EMHASS plan says off",
    "heater_control.reason_fallback_on": "{temperature:g} degC is below the minimum {minimum:g} degC",
    "heater_control.reason_fallback_off": "{temperature:g} degC has reached {off_at:g} degC (minimum plus hysteresis)",
    "heater_control.emhass_fallback_applies": "the EMHASS plan is not followed, the integration's own rule applies: {cause}",
    "heater_control.in_sync": "the heater is in the wanted state",
    "heater_control.call_failed": "Home Assistant refused the call: {error}",
}
