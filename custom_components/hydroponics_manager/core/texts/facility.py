"""English templates (area: facility)."""

TEXTS: dict[str, str] = {
    "facility.greenhouse_not_found": "greenhouse {greenhouse_id!r} not found",
    "facility.spot_not_found_greenhouse": "spot {spot_id!r} not found in greenhouse {greenhouse_id!r}",
    "facility.container_type_not_found": "container type {container_type_id!r} not found",
    "facility.slot_not_found_greenhouse": "slot {slot_id!r} not found in greenhouse {greenhouse_id!r}",
    "facility.container_type_has_no_orientation": "container type has no orientation model; the light follows the location",
    "facility.slot_does_not_exist_regenerated": "slot {slot_id!r} does not exist in the regenerated layout",
    "facility.container_type_invalid": "container type {container_type_id!r} invalid: {translation_key}",
    "facility.container_type_cannot_yield_slots": "container type {container_type_id!r} cannot yield slots: {translation_key}",
    "facility.slots_spot_cannot_generated": "slots of spot {spot_id!r} cannot be generated: {translation_key}",
}
