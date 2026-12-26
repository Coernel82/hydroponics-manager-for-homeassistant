"""Device lock on Home Assistant: switches one entity on or off. Blocking; call it from an executor thread only."""

from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from ..core.status import Result
from ..core.texts import note


class HassLockSwitch:
    """Turn a lock entity (``switch``, ``input_boolean``, ... where on = locked) on or off and confirm its state."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Store Home Assistant."""
        self._hass = hass

    def set_lock(self, entity_id: str, locked: bool) -> Result[bool]:
        """Switch the entity; unknown when it is missing, unavailable, the call fails or the state does not follow."""
        state = self._hass.states.get(entity_id)
        if state is None or state.state in ("unavailable", "unknown"):
            return Result.unknown(note("misc.lock_entity_does_not_exist", entity_id=entity_id))
        try:
            self._hass.services.call(
                "homeassistant", "turn_on" if locked else "turn_off", {"entity_id": entity_id}, blocking=True
            )
        except HomeAssistantError as err:
            return Result.unknown(note("misc.switching_failed", entity_id=entity_id, err=err))
        after = self._hass.states.get(entity_id)
        expected = "on" if locked else "off"
        if after is None or after.state != expected:
            return Result.unknown(note(
                "misc.lock_entity_expected",
                entity_id=entity_id,
                value=after.state if after else 'missing',
                expected=expected,
            ))
        return Result.valid(True)
