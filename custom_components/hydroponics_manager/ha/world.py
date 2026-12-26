"""The demo world in Home Assistant (stage W3-C2): which data a service call reads and writes.

Owner decision 2026-11-03: the demo is a separate, complete data world. While the demo of a greenhouse entry is on, its
``EntryData.demo`` holds a ``DemoWorld`` (built fresh by ``core.demo.build_demo_world`` when it is switched on, never
saved). The service wrapper (``ha/services/__init__.py``) picks the world of each call (``world_for_call``) and sets it
in ``WORLD`` for the time of the call; the access helpers of the services (``_global``, ``_get_loaded_entry``,
``_entries`` in ``ha/services/common.py``) then hand out the demo world's global data and entries instead of the real
ones. Nothing else reads ``WORLD``: the scheduler, the automatic reminders, the entities, the to-do list and the
maintenance lock always run on the real data (their code runs outside a service call), so the real world keeps running
while the demo is shown and is unchanged when the demo is switched off.

Which world a call gets: a call naming an entry (``entry_id``) gets the demo world of that entry when its demo is on (the
greenhouse or the heat system of the world); a call without an entry (global data such as the library, the household,
the wishes) gets the demo world while any loaded greenhouse has its demo on (the first one; developer decision, one
greenhouse in practice), else the real data. ``set_demo_mode`` always runs in the real world.
"""

from __future__ import annotations

from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from ..const import CONF_DEMO_MODE, CONF_ENTRY_TYPE, DOMAIN, ENTRY_TYPE_GREENHOUSE, ENTRY_TYPE_HEAT_SYSTEM
from ..core.demo import DemoWorldData, build_demo_world, builtin_global
from ..core.model.greenhouse import Greenhouse
from ..core.model.heat import HeatSystem
from ..core.presets.loader import load_presets
from ..core.registry.loader import load_offline_registry
from .climate import async_climate_inputs
from .data import EntryData, GlobalData

#: The world of the running service call (``None``: the real data).
WORLD: ContextVar[DemoWorld | None] = ContextVar("hydroponics_world", default=None)

_HEAT_SUFFIX = "_demo_heat"


@dataclass(slots=True)
class WorldEntry:
    """A config-entry-like view of one entry of the demo world (what the services read from an entry)."""

    entry_id: str
    title: str
    runtime_data: EntryData
    options: Mapping[str, Any]
    data: dict[str, Any]
    domain: str = DOMAIN
    state: ConfigEntryState = ConfigEntryState.LOADED


@dataclass(slots=True)
class DemoWorld:
    """The demo world of one greenhouse entry: its greenhouse, its heat system and its global data."""

    entry_id: str
    greenhouse: WorldEntry
    heat: WorldEntry
    global_data: GlobalData
    built_at: datetime

    def entries(self) -> list[WorldEntry]:
        """The entries of the world (greenhouse first)."""
        return [self.greenhouse, self.heat]

    def entry(self, entry_id: str) -> WorldEntry | None:
        """The entry of the world with this id, else ``None``."""
        return next((e for e in self.entries() if e.entry_id == entry_id), None)

    def record_count(self) -> int:
        """Records of the world's entries (the global built-ins not counted)."""
        return sum(len(e.runtime_data.repository.records()) for e in self.entries())


def heat_entry_id(entry_id: str) -> str:
    """The id of the heat system of the demo world of a greenhouse entry."""
    return f"{entry_id}{_HEAT_SUFFIX}"


def current() -> DemoWorld | None:
    """The world of the running service call (``None``: the real data)."""
    return WORLD.get()


def active_worlds(hass: HomeAssistant) -> list[DemoWorld]:
    """The demo worlds of the loaded greenhouse entries whose demo is on."""
    found = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        if entry.state is not ConfigEntryState.LOADED:
            continue
        world = getattr(entry.runtime_data, "demo", None)
        if world is not None:
            found.append(world)
    return found


def world_for_call(hass: HomeAssistant, data: Mapping[str, Any]) -> DemoWorld | None:
    """The world a service call with ``data`` reads and writes (see the module docstring)."""
    worlds = active_worlds(hass)
    if not worlds:
        return None
    entry_id = data.get("entry_id")
    if entry_id:
        return next((w for w in worlds if w.entry(str(entry_id)) is not None), None)
    return worlds[0]


def _build(entry_id: str, now: datetime, zone: Any, climate: Any = None) -> DemoWorldData:
    """Load the built-ins and build the world (runs in an executor thread: file reads and about two seconds of work)."""
    presets, registry = load_presets(), load_offline_registry()
    return build_demo_world(builtin_global(presets, registry), entry_id, heat_entry_id(entry_id), now, zone, climate)


async def async_build_world(
    hass: HomeAssistant, entry: Any, builtin_snapshot: dict[str, dict[str, Any]], *, fetch: bool = False
) -> DemoWorld:
    """Build the demo world of a greenhouse entry fresh (``core.demo.build_demo_world``).

    Stage W3-F2: the demo plan's climate check uses the real site's outside temperatures (the stored climatology and
    the forecast, with the developer defaults of the settings); ``fetch`` allows the network (switching the demo on),
    else only what is kept already is used (a restart: the setup never waits for the network). Without them the
    demo's climate stays unknown, labelled.
    """
    now = dt_util.utcnow()
    zone = dt_util.get_time_zone(hass.config.time_zone) if hass.config.time_zone else None
    climate = await async_climate_inputs(hass, allow_fetch=fetch)
    data = await hass.async_add_executor_job(_build, entry.entry_id, now, zone, climate)
    global_data = GlobalData(store=None, repository=data.glob, builtin_snapshot=builtin_snapshot, is_demo=True)
    greenhouse = EntryData(
        entry_type=ENTRY_TYPE_GREENHOUSE, store=None, repository=data.entry, greenhouse_id=data.greenhouse_id, is_demo=True
    )
    heat = EntryData(
        entry_type=ENTRY_TYPE_HEAT_SYSTEM, store=None, repository=data.heat, heat_system_id=data.heat_system_id, is_demo=True
    )
    gh_name = data.entry.get(Greenhouse, data.greenhouse_id).name
    heat_name = data.heat.get(HeatSystem, data.heat_system_id).name
    world = DemoWorld(
        entry_id=entry.entry_id,
        greenhouse=WorldEntry(
            entry.entry_id, gh_name, greenhouse, entry.options, {**entry.data, CONF_ENTRY_TYPE: ENTRY_TYPE_GREENHOUSE}
        ),
        heat=WorldEntry(heat_entry_id(entry.entry_id), heat_name, heat, {}, {CONF_ENTRY_TYPE: ENTRY_TYPE_HEAT_SYSTEM}),
        global_data=global_data,
        built_at=now,
    )
    greenhouse.demo = world
    heat.demo = world
    return world


def async_store_demo_mode(hass: HomeAssistant, entry: Any, enabled: bool) -> None:  # noqa: FBT001
    """Keep the demo state in the entry data (``CONF_DEMO_MODE``), so a restart builds the demo world again."""
    if bool(entry.data.get(CONF_DEMO_MODE)) != enabled:
        hass.config_entries.async_update_entry(entry, data={**entry.data, CONF_DEMO_MODE: enabled})
