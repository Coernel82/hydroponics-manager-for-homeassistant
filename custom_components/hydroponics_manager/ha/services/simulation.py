"""Simulation mode (stage SIM): run a scenario on the demo world, list the scenarios.

The simulation runs on a COPY of the demo world (``core.scenarios.run_scenario``) with fake sensors and a simulated clock.
It refuses the real data, keeps no state (the answer is the result), and switches and sends nothing: the modules get the
recording interfaces of ``core/simulation.py``, and this module calls no Home Assistant service and sets no state.
"""

from datetime import timedelta
from functools import partial

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...core.demo import DemoWorldData
from ...core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from ...core.scenarios import MAX_DAYS, MAX_STEP_MIN, MIN_STEP_MIN, SCENARIOS, run_scenario, scenario_rows
from ..world import DemoWorld, current as _current_world
from .common import ATTR_ENTRY_ID, _service_error

ATTR_SCENARIO = "scenario"
ATTR_DAYS = "days"
ATTR_STEP_MINUTES = "step_minutes"

RUN_SCENARIO_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_ENTRY_ID): cv.string,
        vol.Required(ATTR_SCENARIO): vol.In(list(SCENARIOS)),
        vol.Optional(ATTR_DAYS): vol.All(vol.Coerce(int), vol.Range(min=1, max=MAX_DAYS)),
        vol.Optional(ATTR_STEP_MINUTES): vol.All(vol.Coerce(int), vol.Range(min=MIN_STEP_MIN, max=MAX_STEP_MIN)),
    }
)
LIST_SCENARIOS_SCHEMA = vol.Schema({vol.Optional(ATTR_ENTRY_ID): cv.string})


def _snapshot(world: DemoWorld) -> DemoWorldData:
    """A copy of the demo world's stores, taken in the event loop (the run itself happens in a thread)."""
    greenhouse, heat = world.greenhouse.runtime_data, world.heat.runtime_data
    return DemoWorldData(
        entry=Repository.from_document(greenhouse.repository.to_document(), ENTRY_KINDS),
        heat=Repository.from_document(heat.repository.to_document(), ENTRY_KINDS),
        glob=Repository.from_document(world.global_data.repository.to_document(), GLOBAL_KINDS),
        greenhouse_id=greenhouse.greenhouse_id or "",
        heat_system_id=heat.heat_system_id or "",
    )


async def _async_run_scenario(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Run a scenario on the demo world and return its timeline and series. Refused on real data; nothing is stored."""
    world = _current_world()
    if world is None:
        raise _service_error("simulation_needs_demo")
    scenario = SCENARIOS[call.data[ATTR_SCENARIO]]
    days = call.data.get(ATTR_DAYS, scenario.default_days)
    step = timedelta(minutes=call.data.get(ATTR_STEP_MINUTES, 60))
    snapshot = _snapshot(world)
    run = partial(
        run_scenario, snapshot, scenario, dt_util.now(), days, step,
        latitude=hass.config.latitude, longitude=hass.config.longitude,
    )  # fmt: skip
    result = await hass.async_add_executor_job(run)
    return result.to_dict()


async def _async_list_scenarios(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The fixed set of scenarios with their default length and parameters (each labelled developer default)."""
    del hass, call
    return {"scenarios": scenario_rows(), "max_days": MAX_DAYS, "demo": _current_world() is not None}
