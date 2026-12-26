"""Final review of stage W1: the automatic season switch never overrides a mode set by hand while the recommendation loads.

Not runnable on Windows (Home Assistant does not start there): run on Linux CI. The recommendation is replaced by a fake
that switches the mode by hand during the "fetch"; nothing is read from Open-Meteo. The same behaviour runs on Windows
through the handler harness ``review/s2_backend/t_w1f.py``.
"""

from collections.abc import Awaitable, Callable
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse, SeasonModeChange
from custom_components.hydroponics_manager.core.modules.c_season_climate import SeasonRecommendation
from custom_components.hydroponics_manager.core.season_switch import switch_season_mode
from custom_components.hydroponics_manager.core.status import Result
from custom_components.hydroponics_manager.ha import automation
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

type Call = Callable[..., Awaitable[Any]]

TARGET = "preset:season_overwintering"
MANUAL = "preset:season_main"


async def test_a_manual_switch_during_the_fetch_is_not_overridden(
    hass: HomeAssistant, greenhouse: MockConfigEntry, call_service: Call, monkeypatch: pytest.MonkeyPatch
) -> None:
    data = greenhouse.runtime_data
    repo = data.repository
    gh = {"entry_id": greenhouse.entry_id}
    await call_service("set_season_auto_switch", {**gh, "enabled": True}, response=True)
    assert repo.get(Greenhouse, data.greenhouse_id).season_mode_id is None  # no active mode: no dwell to wait for

    async def fetch_with_manual_switch(_hass: HomeAssistant, _entry: Any, _days: int) -> tuple[Result, list[str]]:
        before = repo.get(Greenhouse, data.greenhouse_id).season_mode_id
        switch_season_mode(repo, data.greenhouse_id, MANUAL, dt_util.utcnow())  # the user's switch while it loads
        return Result.estimated(SeasonRecommendation(TARGET, ("test",), "Overwintering", before, True), ["test"]), []

    monkeypatch.setattr(automation, "async_season_result", fetch_with_manual_switch)
    automation.runtime(greenhouse).season = None
    result = await automation.async_run(hass, greenhouse)
    assert "season_switched" not in result
    assert repo.get(Greenhouse, data.greenhouse_id).season_mode_id == MANUAL
    assert not [c for c in repo.list(SeasonModeChange) if c.automatic]
