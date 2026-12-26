"""Module E "Lichtsteuerung" (spec section 6, E): grow lights, assignment, control plans, DLI control.

Stage: V1 (DLI control and per-slot light factor are V2, electricity price optimisation is later).
Partly filled (session 6), read-only: ``check_zone_conflicts`` (dark phases of the active crops of a zone) and
``estimate_slot_ppfd`` (point source with an even cone, straight down) work on stored data. ``evaluate_plan``
(session 9) reads the daily schedule of the zone or light. ``daylight_dli`` (daylight DLI from a PAR/illuminance sensor
or an irradiance estimate) and ``plan_dli_fill`` (lamp hours that close the gap to the DLI target, as a proposal) are
filled; the numbers they use come from ``core/lighting_defaults.py`` (sourced values and developer defaults, all
overridable, provenance in every result). Nothing here switches or dims a light.
"""

from __future__ import annotations

import calendar
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..daylight import (
    SECONDS_PER_HOUR,
    Bin,
    estimate_bins,
    hour_edges,
    sensor_bins,
    summarise,
)
from ..approval import Coverage, granted_approvals, target_coverage
from ..emhass import DayLoad, ZoneLoad, day_window, offered_hours, on_hours
from ..crop_values import effective_crop
from ..errors import DomainError
from ..interfaces import IrradiancePoint
from ..light_control import (
    ApprovalGrant,
    PlanReading,
    ZonePlanting,
    cap_lit_day,
    lit_day_window,
    lit_minutes,
    lit_run,
    lit_windows,
    longest_dark_minutes,
    next_change,
    window_text,
    zone_circuit_ids,
    zone_lit_minutes,
)
from ..lighting_defaults import AppliedRule, LightingParameters
from ..model.circuit import MeasuredQuantity, SensorAssignment
from ..model.container import Slot, Spot
from ..model.crops import ApprovalTargetKind, ControlApproval, Crop
from ..model.greenhouse import GlazingPreset, Greenhouse, SeasonMode, SeasonModeChange
from ..model.lighting import (
    AssignmentKind,
    ControlPlan,
    ControlTargetKind,
    GrowLight,
    GrowLightType,
    LampCalibration,
    LightZone,
    PlanKind,
)
from ..model.planting import Occupancy, Planting, PlantingStatus
from ..nutrient_recipes import _phase_of
from ..sensors import find_assignment
from ..season_overrides import PHOTOPERIOD, ActiveOverride, dark_hours_of, mode_at, override_of, photoperiod
from ..sky import sun_path
from ..sun import NoaaSunPosition
from ..status import Result, ResultStatus
from .base import FunctionModule, ModuleInfo, Stage
from ..texts import Note, note

_MINUTES_PER_HOUR = 60


def _hhmm(minute: int) -> str:
    """``HH:MM`` of a minute of the day."""
    return f"{minute // 60:02d}:{minute % 60:02d}"


@dataclass(frozen=True, slots=True)
class LightSwitchPlan:
    """Planned state of one grow light at one time."""

    growlight_id: str
    on: bool
    dim_percent: float  # 0..100
    #: Stage Q2: the on-periods of the day that apply (``HH:MM-HH:MM`` in the time zone of the request) and whether the season
    #: mode's photoperiod shortened them (the stored schedule stays as it is).
    windows: tuple[str, ...] = ()
    season_shortened: bool = False


@dataclass(frozen=True, slots=True)
class ZoneConflict:
    """Crops of one light zone that need different dark phases or light."""

    zone_id: str
    crop_ids: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class DaylightDli:
    """Daylight DLI of a light zone over a window of one day, with its source and the hourly bins behind it."""

    zone_id: str
    day: date
    dli_mol_m2_d: float  # integral over the window, mol/m2 (a full day = the DLI)
    source: str  # par_sensor, illuminance_sensor, global_irradiance_sensor_estimate or irradiance_estimate
    window_start: datetime
    window_end: datetime
    covered_hours: float
    gap_hours: float
    bins: tuple[Bin, ...]
    rules: tuple[AppliedRule, ...]


@dataclass(frozen=True, slots=True)
class PlannedLampHour:
    """One hour (or part of it) proposed for the lamps."""

    start: datetime
    minutes: float
    daylight_ppfd: float | None  # forecast/measured mean daylight PPFD of that hour, umol/m2/s


@dataclass(frozen=True, slots=True)
class DliFillProposal:
    """Proposal of artificial light to reach the DLI target of a zone on one day. Never switches anything."""

    zone_id: str
    day: date
    target_mol_m2_d: float
    daylight_measured_mol_m2: float  # from the start of the day until ``now`` (all of it when ``now`` is not given)
    daylight_forecast_mol_m2: float  # from ``now`` to the end of the day
    daylight_total_mol_m2_d: float
    deficit_mol_m2_d: float  # target minus daylight, at least 0
    lamp_ppfd_umol_m2_s: float  # mean PPFD of all lamps of the zone on its slots at full power
    lamp_hours: float  # lamp time at full power that closes the deficit
    reachable: bool  # False if the eligible hours are not enough
    shortfall_mol_m2_d: float
    hours: tuple[PlannedLampHour, ...]
    windows: tuple[tuple[datetime, datetime], ...]  # consecutive proposed hours merged; the total equals the lamp time
    protected_dark: tuple[datetime, datetime] | None
    proposal_only: bool
    rules: tuple[AppliedRule, ...]


@dataclass(frozen=True, slots=True)
class LampPpfd:
    """PPFD of one lamp at a slot; ``ppfd_umol_m2_s`` None = unknown, with the causes."""

    growlight_id: str
    name: str
    ppfd_umol_m2_s: float | None
    calibrated: bool
    causes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SlotPpfdTotal:
    """Sum of the lamps at one slot; ``total_umol_m2_s`` counts the known lamps (a lower bound unless ``complete``)."""

    slot_id: str
    total_umol_m2_s: float | None
    complete: bool
    lamps: tuple[LampPpfd, ...]


@dataclass(frozen=True, slots=True)
class LampEnergy:
    """Planned energy of one lamp per day (kWh); each part None when an input is not set."""

    growlight_id: str
    name: str
    on_hours_per_day: float | None
    power_w: float | None
    standby_w: float | None
    on_kwh_day: float | None
    standby_kwh_day: float | None
    total_kwh_day: float | None
    total_kwh_month: float | None
    causes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class LampHours:
    """Planned energy of one lamp per local hour of the day (kWh, 24 values; stage FIN); ``None`` with causes when not known.

    Stage C1: with days asked for, ``by_day`` holds the 24 values of each of these days (a season photoperiod in force shortens
    the lamp time of its days); ``hourly_kwh`` is then ``None``.
    """

    growlight_id: str
    name: str
    hourly_kwh: tuple[float, ...] | None
    causes: tuple[str, ...]
    by_day: Mapping[date, tuple[float, ...]] | None = None


@dataclass(frozen=True, slots=True)
class LampEnergyReport:
    """Energy of the lamps with a complete result; ``complete`` False = some lamps are left out of the sums."""

    month: str  # YYYY-MM
    days: int
    total_kwh_day: float | None
    total_kwh_month: float | None
    complete: bool
    lamps: tuple[LampEnergy, ...]


@dataclass(frozen=True, slots=True)
class _Schedule:
    """A grow light with the zone and the schedule plan that apply to it and the lit minutes of a day."""

    light: GrowLight
    zone: LightZone | None
    plan: ControlPlan
    lit: list[bool]
    #: Stage Q2: the season mode's photoperiod in force (it replaces the zone's dark phase rule), its notes and whether it
    #: shortened ``lit`` (``season`` None = no override, or the schedule was read without a time).
    season: ActiveOverride | None = None
    season_notes: tuple[str, ...] = ()
    shortened: bool = False
    #: Stage C1: False = no recorded switch tells the season mode of that day, the current mode is assumed.
    mode_recorded: bool = True


@dataclass(frozen=True, slots=True)
class _Context:
    """Resolved zone, time frame and parameters of one daylight request."""

    zone: LightZone
    greenhouse: Greenhouse | None
    tz: tzinfo
    day: date
    day_start: datetime  # UTC
    day_end: datetime  # UTC
    params: LightingParameters
    assumptions: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _EstimateInputs:
    """Injected inputs of the irradiance estimate."""

    irradiance: tuple[IrradiancePoint, ...] | None = None
    direct: tuple[IrradiancePoint, ...] | None = None
    diffuse: tuple[IrradiancePoint, ...] | None = None
    par_transmission: float | None = None
    sunlit_fraction: Callable[[datetime], Result[float]] | None = None
    allow_sensor: bool = True


class LightingModule(FunctionModule):
    """Module E: zone conflicts, PPFD per slot, schedule evaluation, daylight DLI and DLI fill plan."""

    info = ModuleInfo(
        code="E",
        key="lighting",
        stage=Stage.V1,
        operations=(
            "evaluate_plan", "check_zone_conflicts", "estimate_slot_ppfd", "daylight_dli", "plan_dli_fill",
            "slot_ppfd_total", "lamp_energy", "calibrate_lamp",
        ),
    )

    def evaluate_plan(self, growlight_id: str, when: datetime) -> Result[LightSwitchPlan]:
        """Return the planned on/dim state of a grow light at ``when``.

        Only schedule plans are evaluated (session 9): the light is on inside one of the daily time windows, read in
        the time zone of ``when``. The plan is the one of the light's zone if it has a zone, else the light's own;
        having both, several plans or none is not decided (contradictory / unknown). The dimming level comes from the
        plan setpoint ``dim_percent``; without it a non-dimmable light runs at 100 percent and a dimmable one is
        unknown. A level below the light's minimum dim level (``min_dim_percent``, stage D3) is unknown too: whether the
        device then stays at its minimum or switches off is not known. If the zone sets ``dark_phase_hours`` and the
        windows leave a shorter uninterrupted dark period, the result is contradictory. Stage Q2: while the active season mode
        of the greenhouse overrides the photoperiod, the schedule of the day is shortened to it (``_resolve_schedule``, daylight
        counted) and that replaces the zone's dark phase rule, so the season mode never makes the plan contradictory (said in the
        result). Never switches anything itself.
        """
        resolved = self._resolve_schedule(growlight_id, when)
        if resolved.value is None:
            return Result(None, resolved.status, causes=resolved.causes)  # type: ignore[arg-type]
        schedule = resolved.value
        light, zone, plan, lit = schedule.light, schedule.zone, schedule.plan, schedule.lit
        assumptions: list[str] = list(schedule.season_notes)
        dark_need = zone.dark_phase_hours if zone is not None else None
        if schedule.season is not None:
            pass  # stage Q2: the photoperiod capped the lit day; the zone's own dark phase does not apply while the mode is active
        elif dark_need is not None:
            dark = longest_dark_minutes(lit)
            if dark < dark_need * 60:
                return Result.contradictory(
                    note(
                        "lighting.plan_leaves_h_uninterrupted_darkness",
                        value=dark / 60,
                        dark_phase_hours=dark_need,
                    ),
                )
        elif zone is not None:
            assumptions.append(note("lighting.uninterrupted_dark_phase_was_not"))
        on = lit[when.hour * _MINUTES_PER_HOUR + when.minute]
        if not on:
            dim = 0.0
        else:
            setpoint = plan.setpoints.get("dim_percent")  # type: ignore[attr-defined]
            if setpoint is None:
                if light.dimmable:
                    return Result.unknown(note("lighting.light_dimmable_but_plan_sets"))
                setpoint = 100.0
            if not 0 <= setpoint <= 100:  # noqa: PLR2004
                return Result.unknown(note("lighting.dim_percent_outside_0_100", setpoint=setpoint))
            if not light.dimmable and setpoint != 100:  # noqa: PLR2004
                return Result.unknown(note(
                    "lighting.light_not_dimmable_but_plan",
                    setpoint=setpoint,
                ))
            if light.dimmable and light.min_dim_percent is not None and setpoint < light.min_dim_percent:
                return Result.unknown(
                    note(
                        "lighting.plan_sets_dim_percent_below",
                        setpoint=setpoint,
                        min_dim_percent=light.min_dim_percent,
                    )
                )
            dim = float(setpoint)
        windows = tuple(window_text(a, b) for a, b in lit_windows(lit))
        value = LightSwitchPlan(growlight_id, on, dim, windows, schedule.shortened)
        return Result.estimated(value, assumptions) if assumptions else Result.valid(value)

    def _season_photoperiod(
        self, zone: LightZone | None, when: datetime | None = None
    ) -> tuple[ActiveOverride | None, Greenhouse | None, str, bool]:
        """The photoperiod override of the season mode for a zone (a light outside every zone follows the greenhouse's mode
        too), the greenhouse, the mode's name and whether the mode is known from the recorded switches.

        Without ``when`` the active mode; with it (stage C1) the mode active at that moment by the recorded switches
        (``core/season_overrides.mode_at``: the current mode from the latest switch on, the future included). The photoperiod
        is the one stored for that mode now: the overrides keep no history.
        """
        greenhouse = self._greenhouse_of(zone) if zone is not None else self._only_greenhouse()
        recorded = True
        if when is None or greenhouse is None:
            season = photoperiod(greenhouse)
        else:
            repo = self.context.repository
            at = mode_at(repo.list(SeasonModeChange) if repo is not None else (), greenhouse, when)  # type: ignore[arg-type]
            season, recorded = override_of(greenhouse, at.mode_id, PHOTOPERIOD), at.recorded
        if season is None:
            return None, greenhouse, "", recorded
        return season, greenhouse, self._mode_name(season.mode_id), recorded

    def _mode_name(self, mode_id: str) -> str:
        mode = self._find(SeasonMode, mode_id, global_store=True, archived=True)
        return mode.name if mode is not None else mode_id

    def _dark_requirement(self, zone: LightZone | None) -> tuple[float | None, list[str]]:
        """The uninterrupted dark phase (h) the DLI fill plan protects and the notes on where it comes from (stage Q).

        While the active season mode of the greenhouse overrides the photoperiod, its dark phase ``24 - photoperiod`` replaces
        the zone's own ``dark_phase_hours``; otherwise the zone's own value. A light outside every zone follows the season mode
        of the greenhouse too.
        """
        own = zone.dark_phase_hours if zone is not None else None
        season, _greenhouse, name, _recorded = self._season_photoperiod(zone)
        if season is None:
            return own, []
        dark = dark_hours_of(season.value)
        return dark, [note("lighting.photoperiod_from_season_mode", photoperiod=season.value, dark=dark, mode=name)]

    def _daylight_minutes(self, greenhouse: Greenhouse | None, when: datetime) -> tuple[list[bool] | None, str, str]:
        """The minutes of the local day of ``when`` (its own time zone, the clock of the schedule) with the sun above the
        geometric horizon at the site, with sunrise and sunset as ``HH:MM`` (``-`` when the sun does not rise or set).

        The site is the greenhouse's own (latitude and longitude both set), else the Home Assistant location of the context;
        ``None`` when neither is known, ``when`` has no time zone or the sun position cannot be computed. Cached per day.
        """
        if when.tzinfo is None:
            return None, "-", "-"
        if greenhouse is not None and greenhouse.latitude is not None and greenhouse.longitude is not None:
            site = (greenhouse.latitude, greenhouse.longitude, greenhouse.elevation_m or 0.0)
        elif self.context.site is not None:
            site = self.context.site
        else:
            return None, "-", "-"
        day = when.date()
        key = (day, site, when.tzinfo)
        cache: dict = self.__dict__.setdefault("_sun_cache", {})
        try:
            if key in cache:
                return cache[key]
        except TypeError:  # an unhashable time zone object: no cache
            key = None
        found = self._compute_daylight(day, site, when.tzinfo)
        if key is not None:
            cache[key] = found
        return found

    @staticmethod
    def _compute_daylight(day: date, site: tuple[float, float, float], tz: tzinfo) -> tuple[list[bool] | None, str, str]:
        path = sun_path(NoaaSunPosition(), day, site[0], site[1], site[2], tz)
        if path.value is None:
            return None, "-", "-"
        sun = path.value
        if sun.polar == "day":
            return [True] * 1440, "-", "-"
        if sun.polar == "night":
            return [False] * 1440, "-", "-"

        def minute(moment: datetime | None, default: int) -> int:
            if moment is None:
                return default
            local = moment.astimezone(tz)
            return min(1440, local.hour * _MINUTES_PER_HOUR + local.minute + round(local.second / 60))

        rise, set_ = minute(sun.sunrise, 0), minute(sun.sunset, 1440)
        up = [False] * 1440
        spans = [(rise, set_)] if rise <= set_ else [(0, set_), (rise, 1440)]
        for a, b in spans:
            for m in range(a, b):
                up[m] = True
        return up, _hhmm(rise) if sun.sunrise else "-", _hhmm(set_) if sun.sunset else "-"

    def _season_cap(
        self, lit: list[bool], zone: LightZone | None, when: datetime
    ) -> tuple[list[bool], ActiveOverride | None, list[str], bool, bool]:
        """Stage Q2: shorten the lamp minutes of the day of ``when`` to the photoperiod of the season mode of that moment.

        Returns the lit minutes, the override in force (``None`` = none: ``lit`` unchanged, no notes), the notes, whether the
        lamps' time was shortened and whether the mode is known from the recorded switches (stage C1: the mode of ``when``,
        not only the active one). The lit day counts the natural daylight from sunrise to sunset at the site; without a site
        only the lamp time counts (said in the notes, nothing is blocked). See ``core/light_control.cap_lit_day``.
        """
        season, greenhouse, name, recorded = self._season_photoperiod(zone, when)
        if season is None:
            return lit, None, [], False, recorded
        p = season.value
        notes = [note("lighting.photoperiod_from_season_mode", photoperiod=p, dark=dark_hours_of(p), mode=name)]
        sun, rise, set_ = self._daylight_minutes(greenhouse, when)
        if sun is None:
            notes.append(note("lighting.season_daylight_unknown", photoperiod=p, mode=name))
        cap = cap_lit_day(lit, sun, round(p * _MINUTES_PER_HOUR))
        if cap.daylight_minutes is not None:
            notes.append(note("lighting.season_daylight_from_sun", sunrise=rise, sunset=set_, hours=cap.daylight_minutes / _MINUTES_PER_HOUR))
        if cap.daylight_too_long:
            notes.append(note(
                "lighting.daylight_exceeds_season_photoperiod", daylight=cap.daylight_minutes / _MINUTES_PER_HOUR, photoperiod=p, mode=name
            ))  # fmt: skip
        elif cap.changed and not any(cap.lit):
            notes.append(note("lighting.season_lamps_off_today", photoperiod=p, mode=name))
        elif cap.changed:
            windows = ", ".join(window_text(a, b) for a, b in lit_windows(cap.lit))
            notes.append(note("lighting.on_time_shortened_by_season_mode", photoperiod=p, mode=name, windows=windows))
            if cap.start_moved_to is not None:
                notes.append(note("lighting.season_lamps_start_later", start=_hhmm(cap.start_moved_to), sunset=set_, mode=name))
        return cap.lit, season, notes, cap.changed, recorded

    def zone_lit_day(self, zone_id: str, when: datetime) -> tuple[list[bool] | None, ActiveOverride | None, list[str]]:
        """The lit minutes of a light zone's schedule on the day of ``when``, shortened by the season photoperiod in force
        then (stage C1; the reading of the light plan), the override and its notes. ``None`` when the zone has no single
        usable schedule (``zone_lit_minutes``). For the planner's dark-phase check and the demo lamps of the 3D view."""
        zone = self._find(LightZone, zone_id)
        repo = self.context.repository
        if zone is None or repo is None:
            return None, None, []
        lit = zone_lit_minutes((p for p in repo.list(ControlPlan) if isinstance(p, ControlPlan)), zone)
        if lit is None:
            return None, None, []
        if self.context.timezone is not None and when.tzinfo is not None:
            when = when.astimezone(self.context.timezone)  # the clock of the schedule
        capped, season, notes, _shortened, _recorded = self._season_cap(lit, zone, when)
        return capped, season, notes

    def _only_greenhouse(self) -> Greenhouse | None:
        """The one active greenhouse of the entry (``None`` without one or with several)."""
        repo = self.context.repository
        if repo is None:
            return None
        found = [g for g in repo.list(Greenhouse) if not g.archived]  # type: ignore[attr-defined]
        return found[0] if len(found) == 1 else None  # type: ignore[return-value]

    def _zones_of(self, light: GrowLight) -> list[LightZone]:
        """The active light zones the light belongs to (by the zone's member list or by its own assignment)."""
        repo = self.context.repository
        if repo is None:
            return []
        return [
            z  # type: ignore[misc]
            for z in repo.list(LightZone)
            if not z.archived  # type: ignore[attr-defined]
            and (light.id in z.grow_light_ids or (  # type: ignore[attr-defined]
                light.assignment_kind is AssignmentKind.LIGHT_ZONE and light.assignment_id == z.id
            ))
        ]

    def plan_reading(self, growlight_id: str, when: datetime) -> tuple[PlanReading, str | None]:
        """The plan of a light at ``when`` as plain data for the light control (stage LC), and the id of its light zone.

        ``PlanReading.allows_control`` follows the Result rule: a plan that is unknown or contradictory (a dimmable light without
        a level, a dark phase the windows do not leave ...) is never used to switch. ``next_change`` is the next schedule
        boundary in the zone of ``when``. Read only: nothing is switched here.
        """
        result = self.evaluate_plan(growlight_id, when)
        light = self._find(GrowLight, growlight_id)
        zones = self._zones_of(light) if light is not None else []
        zone_id = zones[0].id if len(zones) == 1 else None  # type: ignore[attr-defined]
        resolved = self._resolve_schedule(growlight_id, when)  # stage Q2: the day's schedule, shortened by a season photoperiod
        following = next_change(resolved.value.lit, when) if resolved.value is not None else None
        causes = tuple(result.causes)
        if result.value is None:
            return PlanReading(allows_control=False, causes=causes, next_change=following), zone_id
        value = result.value
        # Stage LC2: the position in the on-period and the zone's dimming profile, for the ramp of the light control.
        run = lit_run(resolved.value.lit, when) if resolved.value is not None else None
        zone = resolved.value.zone if resolved.value is not None else None
        in_window, on_dim = (self._window_reading(resolved.value, when) if resolved.value is not None else (None, None))
        return PlanReading(
            allows_control=result.allows_control, on=value.on, dim_percent=value.dim_percent, causes=causes, next_change=following,
            since_on_minutes=run[0] if run else None, until_off_minutes=run[1] if run else None,
            dimming=zone.dimming_profile if zone is not None else None, in_window=in_window, on_dim_percent=on_dim,
        ), zone_id  # fmt: skip

    @staticmethod
    def _window_reading(schedule: _Schedule, when: datetime) -> tuple[bool, float | None]:
        """Stage E1: whether ``when`` lies in the lit window of the day (the day minus its dark phase, ``lit_day_window``) and
        the level of the plan when on (the rules of ``evaluate_plan``; ``None`` = not known, a dimmable light without a level)."""
        found = lit_day_window(schedule.lit)
        minute = when.hour * _MINUTES_PER_HOUR + when.minute
        inside = found is not None and (minute - found[0]) % 1440 < found[1]
        light = schedule.light
        setpoint = schedule.plan.setpoints.get("dim_percent")  # type: ignore[attr-defined]
        if setpoint is None:
            level = None if light.dimmable else 100.0
        elif not 0 <= setpoint <= 100 or (not light.dimmable and setpoint != 100):  # noqa: PLR2004
            level = None
        elif light.dimmable and light.min_dim_percent is not None and setpoint < light.min_dim_percent:
            level = None
        else:
            level = float(setpoint)
        return inside, level

    def light_control_world(self, when: datetime) -> tuple[tuple[ApprovalGrant, ...], dict[str, tuple[ZonePlanting, ...]], dict[str, frozenset[str]]]:
        """What the light control needs to know about the zones at ``when`` (stage LC2), read only; not an operation.

        Returns the granted approvals of light zones (``ControlApproval.is_granted``), the plantings standing in each active zone
        now with the key of their current phase, and the circuits of each zone whose circuits are known (``zone_circuit_ids``).
        A planting stands in a zone when its occupancy contains ``when`` and the slot's spot (not archived) names the zone; counted
        are plantings that are active, and planned ones that already hold the slot (more plantings to cover is the stricter
        check). The phase is the last recorded phase change up to ``when``, else the first phase of the crop or variety (as for
        the crops of a circuit, ``nutrient_recipes``); ``None`` when neither is known.
        """
        repo, glob = self.context.repository, self.context.global_repository
        if repo is None:
            return (), {}, {}
        grants = tuple(
            ApprovalGrant(a.target_id, a.crop_id, a.phase_id)  # type: ignore[attr-defined]
            for a in repo.list(ControlApproval)
            if isinstance(a, ControlApproval) and a.is_granted and a.target_kind is ApprovalTargetKind.LIGHT_ZONE
        )
        spots = [s for s in repo.list(Spot) if isinstance(s, Spot) and not s.archived]
        zone_of_spot = {s.id: s.light_zone_id for s in spots if s.light_zone_id}
        zone_of_slot = {s.id: zone_of_spot[s.spot_id] for s in repo.list(Slot) if isinstance(s, Slot) and s.spot_id in zone_of_spot}
        plantings = {
            p.id: p for p in repo.list(Planting)
            if isinstance(p, Planting) and not p.archived and p.status in (PlantingStatus.ACTIVE, PlantingStatus.PLANNED)
        }  # fmt: skip
        found: dict[str, dict[str, ZonePlanting]] = {}
        for occ in repo.list(Occupancy):
            if not isinstance(occ, Occupancy) or occ.archived or occ.slot_id not in zone_of_slot or occ.planting_id not in plantings:
                continue
            if not occ.contains(when):
                continue
            planting = plantings[occ.planting_id]
            phase = _phase_of([repo], glob, planting, when) if glob is not None else None
            found.setdefault(zone_of_slot[occ.slot_id], {})[planting.id] = ZonePlanting(planting.id, planting.crop_id, phase)
        zones = [z for z in repo.list(LightZone) if isinstance(z, LightZone) and not z.archived]
        pairs = [(s.light_zone_id, s.circuit_id) for s in spots]
        circuits = {z.id: c for z in zones if (c := zone_circuit_ids(pairs, z.id)) is not None}
        return grants, {zone: tuple(items.values()) for zone, items in found.items()}, circuits

    def _resolve_schedule(self, growlight_id: str, when: datetime | None = None) -> Result[_Schedule]:
        """The light, its zone, the one schedule plan that applies and the lit minutes of a day (shared by plan and energy).

        Stage Q2: with ``when`` the lit minutes are those of that day, shortened to the photoperiod of the active season mode
        (``_season_cap``); without it (the energy, which takes the plan as the same every day) the stored schedule.
        """
        light = self._find(GrowLight, growlight_id)
        repo = self.context.repository
        if light is None or repo is None:
            return Result.unknown(note("lighting.grow_light_not_found", growlight_id=growlight_id))
        zones = self._zones_of(light)
        if len(zones) > 1:
            return Result.contradictory(note("lighting.grow_light_belongs_more_than"))
        zone = zones[0] if zones else None
        plans = [p for p in repo.list(ControlPlan) if not p.archived]  # type: ignore[attr-defined]
        own = [p for p in plans if p.target_kind is ControlTargetKind.GROW_LIGHT and p.target_id == growlight_id]  # type: ignore[attr-defined]
        if zone is not None:
            if own:
                return Result.contradictory(note("lighting.grow_light_light_zone_has"))
            candidates = [p for p in plans if p.id == zone.control_plan_id] if zone.control_plan_id else [  # type: ignore[attr-defined]
                p for p in plans if p.target_kind is ControlTargetKind.LIGHT_ZONE and p.target_id == zone.id  # type: ignore[attr-defined]
            ]
        else:
            candidates = own
        if len(candidates) > 1:
            return Result.contradictory(note("lighting.more_than_one_control_plan"))
        if not candidates:
            return Result.unknown(note("lighting.no_control_plan_applies_grow"))
        plan = candidates[0]
        if plan.kind is not PlanKind.SCHEDULE:  # type: ignore[attr-defined]
            return Result.unknown(note(
                "lighting.plan_kind_not_evaluated",
                kind=plan.kind.value,
            ))  # type: ignore[attr-defined]
        windows = plan.time_windows  # type: ignore[attr-defined]
        if not windows:
            return Result.unknown(note("lighting.plan_has_no_time_window"))
        if any(w.start_minute == w.end_minute for w in windows):
            return Result.unknown(note("lighting.time_window_with_equal_start"))
        lit = lit_minutes((w.start_minute, w.end_minute) for w in windows)
        if when is None:
            return Result.valid(_Schedule(light, zone, plan, lit))
        lit, season, notes, shortened, recorded = self._season_cap(lit, zone, when)
        return Result.valid(_Schedule(light, zone, plan, lit, season, tuple(notes), shortened, recorded))

    def _find[T](self, cls: type[T], record_id: str, *, global_store: bool = False, archived: bool = False) -> T | None:
        # ``archived``: also an archived record (stage A1: a grow light keeps reading its archived type)
        repo = self.context.global_repository if global_store else self.context.repository
        if repo is None:
            return None
        try:
            record = repo.get(cls, record_id)  # type: ignore[arg-type]
        except DomainError:
            return None
        return None if record.archived and not archived else record  # type: ignore[return-value]

    def check_zone_conflicts(self, zone_id: str) -> Result[tuple[ZoneConflict, ...]]:
        """Return the conflicts between the active crops of a light zone (different dark phase durations).

        Crops are the active plantings (open occupancy) in slots of spots assigned to the zone; a planting of a variety
        uses the value of its variety (developer decision 36: e.g. a dark period stated only for day-neutral and
        everbearing strawberries) and is listed by the variety id. The zone's own ``dark_phase_hours`` counts as one
        more required value. Crops without a dark phase value are not compared (named in the assumptions); with no
        value at all the result is unknown. Informational only.
        """
        zone = self._find(LightZone, zone_id)
        repo = self.context.repository
        if zone is None or repo is None:
            return Result.unknown(note("lighting.light_zone_not_found", zone_id=zone_id))
        spot_ids = {s.id for s in repo.list(Spot) if s.light_zone_id == zone_id}  # type: ignore[attr-defined]
        slot_ids = {s.id for s in repo.list(Slot) if s.spot_id in spot_ids}  # type: ignore[attr-defined]
        planting_ids = {
            o.planting_id  # type: ignore[attr-defined]
            for o in repo.list(Occupancy)
            if o.slot_id in slot_ids and o.end is None  # type: ignore[attr-defined]
        }
        grown = sorted({(p.crop_id, p.variety or None) for p in repo.list(Planting) if p.id in planting_ids}, key=lambda k: (k[0], k[1] or ""))  # type: ignore[attr-defined]
        values: dict[str, float] = {}
        missing: list[str] = []
        notes: list[str] = []
        glob = self.context.global_repository
        for crop_id, variety_id in grown:
            key = variety_id or crop_id
            found = self._find(Crop, crop_id, global_store=True)
            effective = effective_crop(glob, found, variety_id) if found is not None and glob is not None else None
            if effective is None or effective.crop.dark_phase_hours is None:
                missing.append(key)
                if effective is not None:
                    notes += effective.assumptions("dark_phase_hours")
            else:
                values[key] = effective.crop.dark_phase_hours
                notes += effective.assumptions("dark_phase_hours")
        if zone.dark_phase_hours is not None:
            values[zone_id] = zone.dark_phase_hours
        if not values:
            return Result.unknown(note("lighting.no_dark_phase_value_set"))
        conflicts: tuple[ZoneConflict, ...] = ()
        if len(set(values.values())) > 1:
            conflicts = (ZoneConflict(zone_id, tuple(values), "dark_phase_differs"),)
        if missing:
            notes.append(note("lighting.crops_without_dark_phase_value", missing=', '.join(missing)))
        if notes:
            return Result.estimated(conflicts, notes)
        return Result.valid(conflicts)

    def estimate_slot_ppfd(self, growlight_id: str, slot_id: str, *, calibrated: bool = True) -> Result[float]:
        """Return the estimated PPFD in umol/m2/s of a grow light at a slot.

        Model (stage LR): a point source whose PPF is spread evenly over a cone with the full beam angle around the beam
        axis. For a slot at distance r inside the cone, PPFD = PPF / (2 pi (1 - cos(beam / 2))) * cos(theta) / r^2, with
        theta the angle between the direction to the lamp and the vertical (the receiver is a horizontal surface).
        The beam axis points straight down at tilt 0 and tilts toward the heading (clockwise from the x-axis, plan
        direction (cos h, -sin h)) by ``tilt_deg``; a tilted lamp needs a heading, a lamp pointing straight down does not.
        Straight down this is cos^3(theta) / h^2, as before. PPF and beam angle are the light's own values or the ones of
        its type; mounting height, positions and the tilt are required, anything missing gives unknown. Walls,
        reflection and shading are not considered. A calibration factor of the lamp (stage LR) multiplies the result and
        is named in the assumptions; ``calibrated=False`` leaves it out (the calibration itself needs the plain model).
        """
        light = self._find(GrowLight, growlight_id)
        slot = self._find(Slot, slot_id)
        if light is None or slot is None:
            return Result.unknown(note("lighting.grow_light_or_slot_not"))
        light_type = (
            self._find(GrowLightType, light.grow_light_type_id, global_store=True, archived=True) if light.grow_light_type_id else None
        )
        ppf = light.own_ppf_umol_s()
        beam = light.beam_angle_deg
        if light_type is not None:
            ppf = ppf if ppf is not None else light_type.ppf_umol_s
            beam = beam if beam is not None else light_type.beam_angle_deg
        height_m, x_m, y_m = light.mount_height_m, light.x_m, light.y_m
        missing = [
            name
            for name, value in (
                ("ppf", ppf),
                ("beam_angle_deg", beam),
                ("mount_height_m", height_m),
                ("x_m", x_m),
                ("y_m", y_m),
                ("tilt_deg", light.tilt_deg),
                ("slot x", slot.x),
                ("slot y", slot.y),
                ("slot z", slot.z),
            )
            if value is None
        ]
        if missing:
            return Result.unknown(note("lighting.missing", missing=', '.join(missing)))
        # The checks above guarantee that these are set.
        assert ppf is not None and beam is not None and height_m is not None  # noqa: S101
        assert x_m is not None and y_m is not None and slot.x is not None and slot.y is not None  # noqa: S101
        assert slot.z is not None and light.tilt_deg is not None  # noqa: S101
        tilt = light.tilt_deg
        if not 0 <= tilt < 180:  # noqa: PLR2004
            return Result.unknown(note("lighting.tilt_outside_0_180", tilt=tilt))
        if tilt != 0 and light.heading_deg is None:
            return Result.unknown(note("lighting.tilted_light_needs_heading", tilt=tilt))
        if not 0 < beam < 180:  # noqa: PLR2004
            return Result.unknown(note("lighting.beam_angle_outside_0_180", beam=beam))
        drop = height_m - slot.z  # vertical distance below the lamp
        if drop <= 0:
            return Result.unknown(note("lighting.slot_not_below_grow_light"))
        assumptions = [
            note("lighting.point_source_straight_down_with") if tilt == 0 else note("lighting.point_source_tilted_with"),
            note("lighting.no_reflection_walls_or_shading"),
        ]
        dx, dy = slot.x - x_m, slot.y - y_m
        distance = math.sqrt(dx * dx + dy * dy + drop * drop)
        t_rad = math.radians(tilt)
        h_rad = math.radians(light.heading_deg or 0.0)
        # unit beam axis: (sin t cos h, -sin t sin h, -cos t); direction lamp -> slot: (dx, dy, -drop) / distance
        along_axis = (math.sin(t_rad) * (math.cos(h_rad) * dx - math.sin(h_rad) * dy) + math.cos(t_rad) * drop) / distance
        if along_axis < math.cos(math.radians(beam / 2)) - 1e-12:
            return self._calibrated(0.0, light, [*assumptions, note("lighting.slot_lies_outside_beam_cone")], calibrated)
        solid_angle = 2 * math.pi * (1 - math.cos(math.radians(beam / 2)))
        return self._calibrated(ppf / solid_angle * (drop / distance) / distance**2, light, assumptions, calibrated)

    @staticmethod
    def _calibrated(value: float, light: GrowLight, assumptions: list[str], calibrated: bool) -> Result[float]:
        """The estimate times the lamp's calibration factor (named with its date), or as it is."""
        calibration = light.calibration
        if calibrated and calibration is not None:
            assumptions = [
                *assumptions,
                note(
                    "lighting.calibration_factor_applied",
                    factor=calibration.factor,
                    day=calibration.calibrated_at.date().isoformat(),
                    sensor=calibration.sensor_entity_id or "-",
                ),
            ]
            value *= calibration.factor
        return Result.estimated(value, assumptions)

    def slot_ppfd_total(self, slot_id: str) -> Result[SlotPpfdTotal]:
        """Return the PPFD at a slot as the sum over all grow lights of the entry (each by its geometry, full power).

        A lamp whose contribution is unknown (a missing value) is listed with its causes and not counted: the total is then
        a lower bound and says so. No lamp known at all is unknown; no lamp at all is unknown too. Dimming is not
        modelled (full power). Calibration factors of the lamps are applied (and named per lamp).
        """
        repo = self.context.repository
        slot = self._find(Slot, slot_id)
        if repo is None or slot is None:
            return Result.unknown(note("lighting.grow_light_or_slot_not"))
        lights = [g for g in repo.list(GrowLight) if isinstance(g, GrowLight)]
        if not lights:
            return Result.unknown(note("lighting.no_grow_lights"))
        parts: list[LampPpfd] = []
        for light in lights:
            part = self.estimate_slot_ppfd(light.id, slot_id)
            parts.append(LampPpfd(light.id, light.name, part.value, light.calibration is not None, part.causes))
        known = [p.ppfd_umol_m2_s for p in parts if p.ppfd_umol_m2_s is not None]
        unknown = [p for p in parts if p.ppfd_umol_m2_s is None]
        causes = tuple(dict.fromkeys(c for p in unknown for c in p.causes))
        if not known:
            return Result(SlotPpfdTotal(slot_id, None, False, tuple(parts)), ResultStatus.UNKNOWN, causes=causes)
        total = SlotPpfdTotal(slot_id, sum(known), not unknown, tuple(parts))
        assumptions = [note("lighting.sum_over_all_lamps_full_power"), note("lighting.no_reflection_walls_or_shading")]
        if unknown:
            assumptions.append(note("lighting.lamps_left_out_lower_bound", value=len(unknown), names=", ".join(p.name for p in unknown)))
            assumptions.extend(causes)
        return Result.estimated(total, assumptions)

    def _season_possible(self) -> bool:
        """True when a greenhouse of the entry stores a photoperiod for any season mode (else no day can be shortened)."""
        repo = self.context.repository
        if repo is None:
            return False
        return any(
            isinstance(g, Greenhouse) and any(getattr(o, PHOTOPERIOD, None) is not None for o in (g.season_overrides or {}).values())
            for g in repo.list(Greenhouse)
        )

    def _lamp_days(
        self, lights: Sequence[GrowLight], days: Sequence[date], tz: tzinfo | None, now: datetime | None
    ) -> tuple[dict[str, dict[date, list[bool]] | None], dict[str, list[str]], list[str]]:
        """The lit minutes of every light on every day asked for (stage C1), the causes of the lights without a schedule and
        the notes on the season photoperiod.

        A day is read at its local noon (``tz``; without one the moment has no time zone: the current season mode and no
        daylight). The season mode of the day comes from the recorded switches (``mode_at``), its photoperiod is the one stored
        now, and the lamp time of that day is shortened like the light plan does (``_season_cap``). Without any stored
        photoperiod the stored schedule is the same every day (the old rule, and no sun position is computed).
        """
        lits: dict[str, dict[date, list[bool]] | None] = {}
        causes: dict[str, list[str]] = {}
        possible = self._season_possible()
        in_force: set[date] = set()
        shortened: set[date] = set()
        assumed: dict[date, str] = {}
        future: dict[date, str] = {}
        modes: dict[str, None] = {}
        extra: dict[str, None] = {}
        today = now.astimezone(tz).date() if now is not None and tz is not None and now.tzinfo is not None else None
        for light in lights:
            if not possible:
                schedule = self._resolve_schedule(light.id)
                if schedule.value is None:
                    lits[light.id], causes[light.id] = None, list(schedule.causes)
                else:
                    lits[light.id] = {d: schedule.value.lit for d in days}
                continue
            found: dict[date, list[bool]] | None = {}
            for day in days:
                schedule = self._resolve_schedule(light.id, datetime.combine(day, time(12), tzinfo=tz))
                if schedule.value is None:
                    found, causes[light.id] = None, list(schedule.causes)
                    break
                value = schedule.value
                found[day] = value.lit  # type: ignore[index]
                if value.season is None:
                    continue
                in_force.add(day)
                name = self._mode_name(value.season.mode_id)
                modes[name] = None
                if value.shortened:
                    shortened.add(day)
                if today is not None and day > today:
                    future[day] = name
                elif not value.mode_recorded:
                    assumed[day] = name
                for text in value.season_notes:
                    if getattr(text, "key", "") == "lighting.season_daylight_unknown":
                        extra[text] = None
            lits[light.id] = found
        notes: list[str] = []
        if not in_force:
            notes.append(note("lighting.energy_plan_same_every_day"))
        else:
            names = ", ".join(modes)
            notes.append(note("lighting.energy_season_days", days=len(in_force), total=len(days), shortened=len(shortened), modes=names))
            notes.append(note("lighting.energy_season_mode_of_the_day"))
            if assumed:
                notes.append(note("lighting.energy_season_mode_assumed", days=len(assumed), modes=", ".join(dict.fromkeys(assumed.values()))))
            if future:
                notes.append(note("lighting.energy_season_future_assumed", days=len(future), modes=", ".join(dict.fromkeys(future.values()))))
            notes.extend(extra)
        return lits, causes, notes

    def _power(self, light: GrowLight, causes: list[str]) -> float | None:
        power = light.power_w
        light_type = self._find(GrowLightType, light.grow_light_type_id, global_store=True, archived=True) if light.grow_light_type_id else None
        if power is None and light_type is not None:
            power = light_type.power_w
        if power is None:
            causes.append(note("lighting.power_not_set", name=light.name))
        if light.standby_w is None:
            causes.append(note("lighting.standby_power_not_set", name=light.name))
        return power

    def lamp_energy(self, month_day: date, tz: tzinfo | None = None, now: datetime | None = None) -> Result[LampEnergyReport]:
        """Planned electric energy of the grow lights on ``month_day`` and in its month (kWh, stage LR).

        Per lamp and day: on-hours of the schedule that applies to it x power + off-hours x standby power. The power is the one
        at 100 percent (dimming is not modelled, so a dimmed schedule is an upper bound). Stage C1: each day counts its own
        lamp time, shortened by the season photoperiod in force that day (``_lamp_days``; ``tz`` is the clock of the schedules
        and ``now`` tells the past from the future); without any season photoperiod the plan is the same every day. The day
        values are those of ``month_day``. A missing value stays missing: no power gives no on-energy, no standby power no
        standby-energy, and a total exists only when both parts do. The sums count the lamps that are complete and say how many
        are left out.
        """
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_repository"))
        lights = [g for g in repo.list(GrowLight) if isinstance(g, GrowLight)]
        if not lights:
            return Result.unknown(note("lighting.no_grow_lights"))
        if isinstance(month_day, datetime):  # a datetime is a date too: its day is meant
            month_day = month_day.date()
        count = calendar.monthrange(month_day.year, month_day.month)[1]
        days = [date(month_day.year, month_day.month, d) for d in range(1, count + 1)]
        lits, schedule_causes, season_notes = self._lamp_days(lights, days, tz if tz is not None else self.context.timezone, now)
        rows: list[LampEnergy] = []
        for light in lights:
            causes: list[str] = list(schedule_causes.get(light.id, ()))
            per_day = lits.get(light.id)
            on_by_day = {d: sum(lit) / _MINUTES_PER_HOUR for d, lit in per_day.items()} if per_day is not None else None
            on_hours = on_by_day[month_day] if on_by_day is not None else None
            power = self._power(light, causes)
            standby = light.standby_w

            def day_kwh(on: float, power: float | None = power, standby: float | None = standby) -> float | None:
                return (power * on + standby * (24 - on)) / 1000 if power is not None and standby is not None else None

            on_kwh = power * on_hours / 1000 if power is not None and on_hours is not None else None
            standby_kwh = standby * (24 - on_hours) / 1000 if standby is not None and on_hours is not None else None
            total = on_kwh + standby_kwh if on_kwh is not None and standby_kwh is not None else None
            month = sum(day_kwh(on) or 0.0 for on in on_by_day.values()) if total is not None and on_by_day is not None else None
            rows.append(
                LampEnergy(light.id, light.name, on_hours, power, standby, on_kwh, standby_kwh, total, month, tuple(dict.fromkeys(causes)))
            )
        complete = [r for r in rows if r.total_kwh_day is not None]
        report = LampEnergyReport(
            month_day.strftime("%Y-%m"), count,
            sum(r.total_kwh_day for r in complete if r.total_kwh_day is not None) if complete else None,
            sum(r.total_kwh_month for r in complete if r.total_kwh_month is not None) if complete else None,
            len(complete) == len(rows), tuple(rows),
        )  # fmt: skip
        if not complete:
            return Result(report, ResultStatus.UNKNOWN, causes=tuple(dict.fromkeys(c for r in rows for c in r.causes)))
        assumptions = [*season_notes, note("lighting.energy_full_power_no_dimming"), *self._follow_energy_note()]
        if len(complete) < len(rows):
            assumptions.append(note("lighting.lamps_left_out_of_energy", value=len(rows) - len(complete)))
            assumptions.extend(dict.fromkeys(c for r in rows for c in r.causes))
        return Result.estimated(report, assumptions)

    def lamp_hours(
        self, days: Sequence[date] | None = None, tz: tzinfo | None = None, now: datetime | None = None
    ) -> Result[tuple[LampHours, ...]]:
        """Planned energy of every grow light per local hour of the day (stage FIN; the rules of ``lamp_energy``).

        Per hour: lit minutes of the schedule x power at 100 percent + unlit minutes x standby power. A lamp without power,
        standby power or schedule gets ``None`` with its causes; nothing is filled in. Not an operation (the finance reads it).
        Without ``days`` the stored schedule (the same every day, ``hourly_kwh``); with them (stage C1) the values of each of
        these days in ``by_day``, the lamp time shortened by the season photoperiod in force that day (``_lamp_days``).
        """
        repo = self.context.repository
        if repo is None:
            return Result.unknown(note("planning.no_repository"))
        lights = [g for g in repo.list(GrowLight) if isinstance(g, GrowLight)]
        if days is None:
            lits: dict[str, dict[date, list[bool]] | None] = {}
            schedule_causes: dict[str, list[str]] = {}
            for light in lights:
                schedule = self._resolve_schedule(light.id)
                lits[light.id] = {date.min: schedule.value.lit} if schedule.value is not None else None
                if schedule.value is None:
                    schedule_causes[light.id] = list(schedule.causes)
            season_notes = [note("lighting.energy_plan_same_every_day")]
        else:
            lits, schedule_causes, season_notes = self._lamp_days(lights, list(days), tz if tz is not None else self.context.timezone, now)
        rows: list[LampHours] = []
        for light in lights:
            causes: list[str] = list(schedule_causes.get(light.id, ()))
            power = self._power(light, causes)
            per_day = lits.get(light.id)
            by_day: dict[date, tuple[float, ...]] | None = None
            if per_day is not None and power is not None and light.standby_w is not None:
                standby = light.standby_w
                memo: dict[int, tuple[float, ...]] = {}  # the same stored schedule on many days: computed once

                def hourly(lit: list[bool], power: float = power, standby: float = standby, memo: dict = memo) -> tuple[float, ...]:
                    if id(lit) not in memo:
                        memo[id(lit)] = tuple(
                            (power * on + standby * (_MINUTES_PER_HOUR - on)) / _MINUTES_PER_HOUR / 1000
                            for on in (sum(lit[h * _MINUTES_PER_HOUR : (h + 1) * _MINUTES_PER_HOUR]) for h in range(24))
                        )
                    return memo[id(lit)]

                by_day = {d: hourly(lit) for d, lit in per_day.items()}
            if days is None:
                rows.append(LampHours(light.id, light.name, by_day[date.min] if by_day is not None else None, tuple(dict.fromkeys(causes))))
            else:
                rows.append(LampHours(light.id, light.name, None, tuple(dict.fromkeys(causes)), by_day))
        assumptions = [*season_notes, note("lighting.energy_full_power_no_dimming"), *self._follow_energy_note()]
        return Result.estimated(tuple(rows), assumptions)

    def _follow_energy_note(self) -> list[Note]:
        """Stage E1: while a light zone follows the EMHASS plan, the energy still counts the stored schedule (said, not hidden)."""
        repo = self.context.repository
        if repo is None:
            return []
        following = any(isinstance(z, LightZone) and z.emhass is not None and z.emhass.follow for z in repo.list(LightZone))
        return [note("lighting.energy_emhass_follow_not_counted")] if following else []

    def calibrate_lamp(
        self,
        growlight_id: str,
        slot_id: str,
        now: datetime,
        *,
        ppfd_on: float | None = None,
        ppfd_off: float | None = None,
        sensor_entity_id: str | None = None,
        time_on: datetime | None = None,
        time_off: datetime | None = None,
        window_minutes: float = 10.0,
    ) -> Result[LampCalibration]:
        """Calibration factor of a lamp from a PAR sensor at a slot (stage LR); stores nothing (the caller does).

        Two readings are needed: with the lamp on and with it off (the daylight and every other lamp unchanged between
        them). They are given (``ppfd_on``, ``ppfd_off``) or read from the history of an assigned PAR sensor as the mean
        over ``window_minutes`` from ``time_on`` and from ``time_off``. Factor = (on - off) / PPFD the model estimates for
        the same slot without any calibration. Unknown when the model has no estimate for the slot, when the lamp adds
        no light, or when a reading is missing.
        """
        light = self._find(GrowLight, growlight_id)
        slot = self._find(Slot, slot_id)
        repo = self.context.repository
        if light is None or slot is None or repo is None:
            return Result.unknown(note("lighting.grow_light_or_slot_not"))
        modelled = self.estimate_slot_ppfd(growlight_id, slot_id, calibrated=False)
        if modelled.value is None:
            return Result.unknown(note("lighting.no_model_estimate_for_calibration"), *modelled.causes)
        if modelled.value <= 0:
            return Result.unknown(note("lighting.model_estimate_zero_for_calibration"))
        assumptions = [note("lighting.calibration_only_this_lamp_changed"), note("lighting.calibration_sensor_horizontal_at_slot")]
        source = "readings"
        if ppfd_on is None and ppfd_off is None:
            read = self._history_readings(sensor_entity_id, time_on, time_off, window_minutes)
            if read.value is None:
                return Result.unknown(*read.causes)
            ppfd_on, ppfd_off = read.value
            assumptions.extend(read.assumptions)
            source = "history"
        elif ppfd_on is None or ppfd_off is None:
            return Result.unknown(note("lighting.calibration_needs_both_readings"))
        if ppfd_on < 0 or ppfd_off < 0:
            return Result.unknown(note("lighting.calibration_reading_negative"))
        added = ppfd_on - ppfd_off
        if added <= 0:
            return Result.unknown(note("lighting.calibration_lamp_adds_no_light", on=ppfd_on, off=ppfd_off))
        value = LampCalibration(
            factor=added / modelled.value, calibrated_at=now, slot_id=slot_id,
            reading_on_umol_m2_s=ppfd_on, reading_off_umol_m2_s=ppfd_off, modelled_umol_m2_s=modelled.value,
            sensor_entity_id=sensor_entity_id, source=source,
        )
        return Result.estimated(value, assumptions)

    def _history_readings(
        self, entity_id: str | None, time_on: datetime | None, time_off: datetime | None, window_minutes: float
    ) -> Result[tuple[float, float]]:
        """Mean PAR of the sensor over the window after each of the two times (the sensor must be an assigned PAR sensor)."""
        repo = self.context.repository
        assert repo is not None  # noqa: S101
        if not entity_id or time_on is None or time_off is None:
            return Result.unknown(note("lighting.calibration_needs_readings_or_sensor"))
        assigned = any(
            a.entity_id == entity_id and a.quantity is MeasuredQuantity.PAR and not a.archived
            for a in repo.list(SensorAssignment)
            if isinstance(a, SensorAssignment)
        )
        if not assigned:
            return Result.unknown(note("lighting.calibration_sensor_not_par", entity_id=entity_id))
        means: list[float] = []
        notes: list[str] = []
        for moment in (time_on, time_off):
            series = self.context.interfaces.time_series_source.read(entity_id, moment, moment + timedelta(minutes=window_minutes))
            if series.value is None or not series.value:
                return Result.unknown(note("lighting.calibration_no_reading_at", entity_id=entity_id, moment=moment.isoformat()), *series.causes)
            means.append(sum(p.value for p in series.value) / len(series.value))
            notes.extend(series.assumptions)
        notes.append(note("lighting.calibration_mean_of_samples", minutes=window_minutes))
        return Result.estimated((means[0], means[1]), notes)

    # ------------------------------------------------------------------ daylight DLI

    def _greenhouse_of(self, zone: LightZone) -> Greenhouse | None:
        repo = self.context.repository
        if repo is None:
            return None
        if zone.greenhouse_id:
            return self._find(Greenhouse, zone.greenhouse_id)
        found = [g for g in repo.list(Greenhouse) if not g.archived]  # type: ignore[attr-defined]
        return found[0] if len(found) == 1 else None

    def _daylight_context(
        self, zone_id: str, day: date, tz: tzinfo | None, parameters: Mapping[str, float] | LightingParameters | None
    ) -> Result[_Context]:
        zone = self._find(LightZone, zone_id)
        if zone is None or self.context.repository is None:
            return Result.unknown(note("lighting.light_zone_not_found", zone_id=zone_id))
        params = parameters if isinstance(parameters, LightingParameters) else LightingParameters(parameters)
        if params.problem:
            return Result.unknown(params.problem)
        greenhouse = self._greenhouse_of(zone)
        assumptions: list[str] = []
        if tz is None:
            name = greenhouse.timezone if greenhouse is not None else None
            if name:
                try:
                    tz = ZoneInfo(name)
                except (ZoneInfoNotFoundError, ValueError):
                    return Result.unknown(note(
                        "lighting.time_zone_greenhouse_unknown",
                        name=name,
                    ))
            else:
                tz = UTC
                assumptions.append(note("lighting.no_time_zone_set_greenhouse"))
        start = datetime.combine(day, time.min, tzinfo=tz).astimezone(UTC)
        end = datetime.combine(day + timedelta(days=1), time.min, tzinfo=tz).astimezone(UTC)
        return Result.valid(_Context(zone, greenhouse, tz, day, start, end, params, tuple(assumptions)))

    def _glazing_transmission(self, ctx: _Context, override: float | None) -> tuple[float | None, str, list[str]]:
        """Return ``(transmission, provenance, notes)``; None when nothing is set (never preset)."""
        if override is not None:
            if not 0 < override <= 1:
                return None, "", [note("lighting.par_transmission_outside", value=override)]
            return override, "user value passed with the request", []
        if ctx.greenhouse is None:
            return None, "", []
        values: dict[str, float] = {}
        for face, glazing in ctx.greenhouse.glazing.items():
            value = glazing.par_transmission
            if value is None and glazing.preset_id:
                for repo in (self.context.global_repository, self.context.repository):
                    preset = None
                    if repo is not None:
                        try:
                            preset = repo.get(GlazingPreset, glazing.preset_id)  # type: ignore[arg-type]
                        except DomainError:
                            preset = None
                    if preset is not None:
                        value = preset.par_transmission  # type: ignore[attr-defined]
                        break
            if value is not None:
                values[face] = value
        if not values:
            return None, "", []
        mean = sum(values.values()) / len(values)
        faces = ", ".join(f"{k}={v:g}" for k, v in sorted(values.items()))
        return mean, f"greenhouse glazing, unweighted mean over the faces with a value ({faces})", []

    def _zone_sunlit(self, ctx: _Context) -> tuple[Callable[[datetime], Result[float]] | None, int]:
        """Return a function mean sunlit fraction over the zone's slots (module K interface) and the slot count."""
        repo = self.context.repository
        assert repo is not None  # noqa: S101
        spot_ids = {s.id for s in repo.list(Spot) if s.light_zone_id == ctx.zone.id and not s.archived}  # type: ignore[attr-defined]
        slots = [s for s in repo.list(Slot) if s.spot_id in spot_ids and not s.archived]  # type: ignore[attr-defined]
        if not slots:
            return None, 0
        greenhouse_id = ctx.greenhouse.id if ctx.greenhouse is not None else ctx.zone.greenhouse_id
        shading = self.context.interfaces.shading

        def mean_fraction(when: datetime) -> Result[float]:
            values = []
            for slot in slots:
                res = shading.sunlit_fraction(greenhouse_id, slot.id, when)  # type: ignore[attr-defined]
                if res.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED) or res.value is None:
                    return Result.unknown(note(
                        "lighting.sunlit_fraction_unavailable",
                        value=res.causes or res.status.value,
                    ))
                values.append(res.value)
            return Result.estimated(sum(values) / len(values), [note("lighting.mean_over_slots_zone")])

        return mean_fraction, len(slots)

    def _sensor_daylight(
        self, ctx: _Context, quantity: MeasuredQuantity, start: datetime, end: datetime
    ) -> tuple[Result[DaylightDli] | None, str | None]:
        """Daylight DLI from an assigned PAR / illuminance sensor; ``(None, None)`` when none is assigned."""
        repo = self.context.repository
        assert repo is not None  # noqa: S101
        assignment = find_assignment(repo, quantity, "light_zone", ctx.zone.id)
        if assignment is None:
            return None, None
        entity = assignment.entity_id
        series = self.context.interfaces.time_series_source.read(entity, start, end)
        if series.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED) or series.value is None:
            return None, note(
                "lighting.sensor_unreadable", quantity=quantity.value, entity_id=entity, causes=series.causes or (series.status.value,)
            )
        params = ctx.params
        scale = 1.0 if quantity is MeasuredQuantity.PAR else params.value("lux_to_ppfd_sunlight")
        edges = hour_edges(ctx.day_start, start, end)
        bins = sensor_bins(
            series.value, edges, hold_s=params.value("max_hold_minutes") * 60.0,
            valid_min=assignment.valid_min, valid_max=assignment.valid_max, scale=scale,
        )
        dli, covered, gap = summarise(bins)
        if covered <= 0:
            return None, f"{quantity.value} sensor {entity!r} has no usable reading between {start} and {end}"
        scope = assignment.scope_kind or "greenhouse"
        rules = [AppliedRule("sensor_entity", entity, None, "", f"sensor assignment {assignment.id!r}, scope {scope}")]
        assumptions: list[str] = list(series.assumptions)
        if quantity is MeasuredQuantity.ILLUMINANCE:
            assumptions.append(note("lighting.illuminance_converted_ppfd_with_daylight"))
            rules.append(params.rule("lux_to_ppfd_sunlight"))
        if gap > 1e-6:
            assumptions.append(note("lighting.h_without_usable_reading_counted", gap=gap))
            rules.append(params.rule("max_hold_minutes", threshold=f"{gap:.2f} h gap"))
        if self._zone_lights(ctx.zone):
            assumptions.append(
                note("lighting.sensor_assumed_read_daylight_only")
            )
        value = DaylightDli(
            ctx.zone.id, ctx.day, dli, "par_sensor" if quantity is MeasuredQuantity.PAR else "illuminance_sensor",
            start, end, covered, gap, tuple(bins), tuple(rules),
        )
        gapped = gap > 1e-6 or bool(series.assumptions)
        status = ResultStatus.VALID if quantity is MeasuredQuantity.PAR and not gapped else ResultStatus.ESTIMATED
        return Result(value, status, assumptions=tuple(assumptions)), None

    def _estimate_daylight(self, ctx: _Context, start: datetime, end: datetime, inputs: _EstimateInputs) -> Result[DaylightDli]:
        """Daylight DLI estimated from an hourly irradiance series, glazing transmission and the evidence factors."""
        repo = self.context.repository
        assert repo is not None  # noqa: S101
        params = ctx.params
        missing: list[str] = []
        split = inputs.direct is not None or inputs.diffuse is not None
        if split and (inputs.direct is None or inputs.diffuse is None):
            return Result.unknown(note("lighting.direct_w_m2_diffuse_w"))
        tau, tau_source, tau_notes = self._glazing_transmission(ctx, inputs.par_transmission)
        if tau_notes:
            return Result.unknown(*tau_notes)
        if tau is None:
            missing.append(note("lighting.missing_glazing_par_transmission"))
        edges = hour_edges(ctx.day_start, start, end)
        factor = params.value("par_fraction_of_global") * params.value("umol_per_j_par")
        assumptions = [note("lighting.estimate_from_irradiance_not_measurement")]
        rules = [params.rule("par_fraction_of_global"), params.rule("umol_per_j_par")]
        sensor_irradiance: list[Bin] | None = None
        by_hour: dict[datetime, float] = {}
        sunlit_used = False
        unshaded_hours = 0
        source = "irradiance_estimate"
        if split:
            fn, slot_count = (inputs.sunlit_fraction, 0) if inputs.sunlit_fraction else self._zone_sunlit(ctx)
            diffuse = {p.time: p.value for p in inputs.diffuse or ()}
            sunlit_values: list[float] = []
            for point in inputs.direct or ():
                dif = diffuse.get(point.time)
                if dif is None or not (math.isfinite(point.value) and math.isfinite(dif)) or point.value < 0 or dif < 0:
                    continue
                fraction = 1.0
                if point.value > 0:
                    res = fn(point.time - timedelta(minutes=30)) if fn is not None else None
                    if res is not None and res.status in (ResultStatus.VALID, ResultStatus.ESTIMATED) and res.value is not None:
                        fraction = min(1.0, max(0.0, res.value))
                        sunlit_used = True
                        sunlit_values.append(fraction)
                    else:
                        unshaded_hours += 1
                by_hour[point.time] = point.value * fraction + dif
            if sunlit_used:
                assumptions.append(
                    note("lighting.hourly_sunlit_fraction_module_k")
                )
                rules.append(
                    AppliedRule(
                        "sunlit_fraction_mean", sum(sunlit_values) / len(sunlit_values), None, "fraction",
                        f"module K shading calculator, {slot_count or 'caller-supplied'} slot(s)",
                    )
                )
            if unshaded_hours:
                assumptions.append(note(
                    "lighting.sunlit_fraction_unavailable_h_with",
                    unshaded_hours=unshaded_hours,
                ))
            if not sunlit_used and not unshaded_hours:
                assumptions.append(note("lighting.no_direct_light_window_so"))
        elif inputs.irradiance is not None:
            by_hour = {p.time: p.value for p in inputs.irradiance if math.isfinite(p.value) and p.value >= 0}
            assumptions.append(note("lighting.no_direct_diffuse_split_given"))
        elif inputs.allow_sensor and (ga := find_assignment(repo, MeasuredQuantity.GLOBAL_IRRADIANCE, "light_zone", ctx.zone.id)):
            series = self.context.interfaces.time_series_source.read(ga.entity_id, start, end)
            if series.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED) or series.value is None:
                missing.append(note("lighting.global_irradiance_sensor_unreadable", entity_id=ga.entity_id, causes=series.causes))
            else:
                sensor_irradiance = sensor_bins(
                    series.value, edges, hold_s=params.value("max_hold_minutes") * 60.0,
                    valid_min=ga.valid_min, valid_max=ga.valid_max,
                )
                assumptions.append(note(
                    "lighting.global_irradiance_read_from_sensor",
                    entity_id=ga.entity_id,
                ))
                source = "global_irradiance_sensor_estimate"
        else:
            missing.append(note("lighting.missing_irradiance_series"))
        if missing:
            return Result.unknown(note("lighting.missing_list", missing=missing))
        assert tau is not None  # noqa: S101
        total_factor = factor * tau
        if sensor_irradiance is not None:
            bins = [
                Bin(b.start, b.end, None if b.mean_ppfd is None else b.mean_ppfd * total_factor, b.integral_umol_m2 * total_factor, b.covered_s)
                for b in sensor_irradiance
            ]
        else:
            bins = estimate_bins({t: w * total_factor for t, w in by_hour.items()}, ctx.day_start, edges)
        dli, covered, gap = summarise(bins)
        if covered <= 0:
            return Result.unknown(note("lighting.irradiance_input_has_no_value", start=start, end=end))
        if gap > 1e-6:
            assumptions.append(note("lighting.h_without_irradiance_data_counted", gap=gap))
        assumptions.append(
            note("lighting.glazing_par_transmission_applied_equally", tau=tau)
        )
        rules.append(AppliedRule("glazing_par_transmission", tau, None, "fraction", tau_source))
        value = DaylightDli(ctx.zone.id, ctx.day, dli, source, start, end, covered, gap, tuple(bins), tuple(rules))
        return Result.estimated(value, [*ctx.assumptions, *assumptions])

    def _daylight(self, ctx: _Context, start: datetime, end: datetime, inputs: _EstimateInputs, *, allow_sensor: bool = True) -> Result[DaylightDli]:
        """Sensor first (it always overrides an estimate), then the irradiance estimate."""
        notes: list[str] = []
        sensor: Result[DaylightDli] | None = None
        if allow_sensor:
            for quantity in (MeasuredQuantity.PAR, MeasuredQuantity.ILLUMINANCE):
                found, day_note = self._sensor_daylight(ctx, quantity, start, end)
                if day_note:
                    notes.append(day_note)
                if found is not None:
                    sensor = found
                    break
        if sensor is not None and sensor.value is not None:
            span = sensor.value.covered_hours + sensor.value.gap_hours
            coverage = sensor.value.covered_hours / span if span > 0 else 0.0
            minimum = ctx.params.value("min_sensor_coverage")
            if coverage >= minimum:
                return self._with_notes(sensor, ctx, notes)
            estimate = self._estimate_daylight(ctx, start, end, inputs)
            if estimate.value is None:
                low = [*sensor.assumptions, note("lighting.sensor_covers_only_no_estimate", coverage=f"{coverage:.0%}", minimum=f"{minimum:.0%}")]
                return self._with_notes(Result(sensor.value, ResultStatus.ESTIMATED, assumptions=tuple(low)), ctx, notes)
            notes.append(note(
                "lighting.sensor_covers_only_window_minimum",
                coverage=coverage,
                minimum=minimum,
            ))
            return self._with_notes(estimate, ctx, notes)
        estimate = self._estimate_daylight(ctx, start, end, inputs)
        if estimate.value is None:
            cause = note("lighting.no_par_sensor_estimate_not_possible", causes=estimate.causes)
            return Result.unknown(*notes, cause)
        return self._with_notes(estimate, ctx, notes)

    @staticmethod
    def _with_notes(result: Result[DaylightDli], ctx: _Context, notes: list[str]) -> Result[DaylightDli]:
        extra = tuple(dict.fromkeys([*ctx.assumptions, *notes]))
        if not extra:
            return result
        return Result(result.value, result.status, assumptions=tuple(dict.fromkeys([*result.assumptions, *extra])), causes=result.causes)

    def daylight_dli(
        self,
        zone_id: str,
        day: date,
        *,
        until: datetime | None = None,
        irradiance: Sequence[IrradiancePoint] | None = None,
        direct_w_m2: Sequence[IrradiancePoint] | None = None,
        diffuse_w_m2: Sequence[IrradiancePoint] | None = None,
        par_transmission: float | None = None,
        sunlit_fraction: Callable[[datetime], Result[float]] | None = None,
        parameters: Mapping[str, float] | LightingParameters | None = None,
        tz: tzinfo | None = None,
    ) -> Result[DaylightDli]:
        """Return the daylight DLI (mol/m2) of a light zone on ``day``, up to ``until`` if given.

        Source order: a PAR sensor (scope light zone, else greenhouse) is integrated (valid, or estimated if it has
        gaps); else an illuminance sensor is converted with the daylight factor (estimated); else an estimate from
        an injected hourly irradiance series in W/m2 (``irradiance``, or ``direct_w_m2`` plus ``diffuse_w_m2``;
        the hour-ending convention of ``IrradianceForecastSource``) or a global irradiance sensor, times the PAR
        fraction and umol/J factor (evidence, overridable via ``parameters``) and the glazing PAR transmission
        (greenhouse glazing or ``par_transmission``; never preset, missing gives unknown). Only with a direct/diffuse
        split the hourly sunlit fraction (module K, or ``sunlit_fraction``) is applied, to the direct part only;
        otherwise the total is used unshaded and the result says so. A sensor with too little coverage
        (``min_sensor_coverage``) is replaced by the estimate when one is possible. Nothing is switched.
        """
        ctx_result = self._daylight_context(zone_id, day, tz, parameters)
        if ctx_result.value is None:
            return Result.unknown(*ctx_result.causes)
        ctx = ctx_result.value
        end = ctx.day_end
        if until is not None:
            if until.tzinfo is None:
                return Result.unknown(note("lighting.until_must_timezone_aware"))
            end = min(end, until.astimezone(UTC))
        if end <= ctx.day_start:
            return Result.unknown(note("lighting.no_time_day_has_passed"))
        inputs = _EstimateInputs(
            tuple(irradiance) if irradiance is not None else None,
            tuple(direct_w_m2) if direct_w_m2 is not None else None,
            tuple(diffuse_w_m2) if diffuse_w_m2 is not None else None,
            par_transmission, sunlit_fraction,
        )
        return self._daylight(ctx, ctx.day_start, end, inputs)

    # ------------------------------------------------------------------ DLI fill plan

    def _zone_lights(self, zone: LightZone) -> list[GrowLight]:
        repo = self.context.repository
        assert repo is not None  # noqa: S101
        lights = [
            g
            for g in repo.list(GrowLight)
            if not g.archived  # type: ignore[attr-defined]
            and (g.id in zone.grow_light_ids or (g.assignment_kind is AssignmentKind.LIGHT_ZONE and g.assignment_id == zone.id))  # type: ignore[attr-defined]
        ]
        return lights  # type: ignore[return-value]

    def _lamp_contribution(self, zone: LightZone) -> tuple[float | None, list[str], list[str]]:
        """Mean PPFD of all lamps of the zone on its slots at full power: ``(ppfd, assumptions, causes)``."""
        repo = self.context.repository
        assert repo is not None  # noqa: S101
        lights = self._zone_lights(zone)
        if not lights:
            return None, [], ["the zone has no grow lights"]
        spot_ids = {s.id for s in repo.list(Spot) if s.light_zone_id == zone.id and not s.archived}  # type: ignore[attr-defined]
        slots = [s for s in repo.list(Slot) if s.spot_id in spot_ids and not s.archived]  # type: ignore[attr-defined]
        if not slots:
            return None, [], ["the zone has no slots to measure the lamp contribution on (or pass lamp_ppfd_umol_m2_s)"]
        totals: list[float] = []
        causes: list[str] = []
        for slot in slots:
            parts = [self.estimate_slot_ppfd(light.id, slot.id) for light in lights]  # type: ignore[attr-defined]
            bad = [p for p in parts if p.value is None]
            if bad:
                causes.extend(bad[0].causes)
                continue
            totals.append(sum(p.value for p in parts if p.value is not None))
        if not totals:
            return None, [], [note("lighting.lamp_contribution_unknown", causes=list(dict.fromkeys(causes)))]
        assumptions = [
            note(
                "lighting.lamp_contribution_mean_ppfd_over",
                count=len(totals),
                count2=len(slots),
                count3=len(lights),
            ),
        ]
        if len(totals) < len(slots):
            assumptions.append(note("lighting.slot_s_were_left_out", value=len(slots) - len(totals)))
        mean = sum(totals) / len(totals)
        if mean <= 0:
            return None, [], ["the lamps of the zone contribute no light to its slots"]
        return mean, assumptions, []

    def zone_coverage(self, zone_id: str | None, when: datetime) -> Coverage:
        """Whether granted approvals cover a value of the light zone (DLI target, dark phase, schedule) at ``when`` (stage A1).

        The crop and phase rule of the light executor (``approval_blocks``, stage LC2): every planting standing in the zone at
        ``when`` (``light_control_world``) must be covered by a granted approval of the zone for its crop and phase or for the
        crop without a phase; a zone with no planting stays a proposal. ``zone_id`` None (a light in no zone) is a proposal.
        """
        repo = self.context.repository
        if repo is None or not zone_id:
            return target_coverage((), ApprovalTargetKind.LIGHT_ZONE, None, ())
        _grants, plantings, _circuits = self.light_control_world(when)
        crops = [(p.crop_id, p.phase_id) for p in plantings.get(zone_id, ())]
        return target_coverage(granted_approvals(repo), ApprovalTargetKind.LIGHT_ZONE, zone_id, crops)

    def plan_dli_fill(
        self,
        zone_id: str,
        day: date,
        *,
        now: datetime | None = None,
        irradiance: Sequence[IrradiancePoint] | None = None,
        direct_w_m2: Sequence[IrradiancePoint] | None = None,
        diffuse_w_m2: Sequence[IrradiancePoint] | None = None,
        par_transmission: float | None = None,
        sunlit_fraction: Callable[[datetime], Result[float]] | None = None,
        lamp_ppfd_umol_m2_s: float | None = None,
        parameters: Mapping[str, float] | LightingParameters | None = None,
        tz: tzinfo | None = None,
    ) -> Result[DliFillProposal]:
        """Propose the lamp hours that close the gap between the DLI target of a zone and the daylight DLI of ``day``.

        Daylight = measured so far (until ``now``: sensor, else estimate from the series) plus the forecast for the
        rest of the day (estimate from ``irradiance`` or ``direct_w_m2``/``diffuse_w_m2``; no sensor can see it).
        Without ``now`` the whole day is taken from ``daylight_dli``. Lamp hours = deficit / (mean lamp PPFD on the
        zone's slots x 3600 / 1e6), at full power, or ``lamp_ppfd_umol_m2_s`` if given.

        Placement rule: if the zone sets ``dark_phase_hours``, the run of that many whole hours with the least
        daylight (ties: nearest to midnight) is protected and stays dark. The remaining future hours with data are
        used in the order of least daylight first (ties: nearest to local midnight), each fully, the last one partly.
        The result is a proposal only; nothing is switched. Unless granted approvals of the zone cover the crop and phase of
        every planting standing in it (stage A1, the rule of the light executor) the assumptions
        say so. A missing target, lamp contribution or daylight gives unknown naming it.
        """
        ctx_result = self._daylight_context(zone_id, day, tz, parameters)
        if ctx_result.value is None:
            return Result.unknown(*ctx_result.causes)
        ctx = ctx_result.value
        zone = ctx.zone
        if now is not None and now.tzinfo is None:
            return Result.unknown(note("lighting.now_must_timezone_aware"))
        causes: list[str] = []
        if zone.dli_target_mol_m2_d is None:
            causes.append(note("lighting.light_zone_has_no_dli"))
        if lamp_ppfd_umol_m2_s is not None and not (math.isfinite(lamp_ppfd_umol_m2_s) and lamp_ppfd_umol_m2_s > 0):
            return Result.unknown(note("lighting.lamp_ppfd_umol_m2_s"))
        lamp: float | None = lamp_ppfd_umol_m2_s
        lamp_assumptions: list[str] = []
        if lamp is None:
            lamp, lamp_assumptions, lamp_causes = self._lamp_contribution(zone)
            causes.extend(lamp_causes)
        else:
            lamp_assumptions.append(note("lighting.lamp_contribution_given_by_caller"))
        inputs = _EstimateInputs(
            tuple(irradiance) if irradiance is not None else None,
            tuple(direct_w_m2) if direct_w_m2 is not None else None,
            tuple(diffuse_w_m2) if diffuse_w_m2 is not None else None,
            par_transmission, sunlit_fraction,
        )
        now_utc = now.astimezone(UTC) if now is not None else None
        measured: Result[DaylightDli] | None = None
        forecast: Result[DaylightDli] | None = None
        if now_utc is None or now_utc >= ctx.day_end:
            measured = self._daylight(ctx, ctx.day_start, ctx.day_end, inputs)
        else:
            if now_utc > ctx.day_start:
                measured = self._daylight(ctx, ctx.day_start, now_utc, inputs)
            rest_inputs = _EstimateInputs(
                inputs.irradiance, inputs.direct, inputs.diffuse, inputs.par_transmission, inputs.sunlit_fraction,
                allow_sensor=False,
            )
            forecast = self._estimate_daylight(ctx, max(now_utc, ctx.day_start), ctx.day_end, rest_inputs)
        for part, label in ((measured, "lighting.daylight_measured_so_far"), (forecast, "lighting.daylight_forecast_rest_of_day")):
            if part is not None and part.value is None:
                causes.append(note("lighting.part_causes", label=note(label), causes=part.causes))
        if causes or zone.dli_target_mol_m2_d is None or lamp is None:
            return Result.unknown(note("lighting.missing_list", missing=causes))
        parts = [p for p in (measured, forecast) if p is not None]
        assert parts and all(p.value is not None for p in parts)  # noqa: S101
        measured_mol = measured.value.dli_mol_m2_d if measured is not None and measured.value else 0.0
        forecast_mol = forecast.value.dli_mol_m2_d if forecast is not None and forecast.value else 0.0
        target = zone.dli_target_mol_m2_d
        total = measured_mol + forecast_mol
        deficit = max(0.0, target - total)
        mol_per_hour = lamp * 3600.0 / 1_000_000.0
        lamp_hours = deficit / mol_per_hour

        bins: list[Bin] = [b for p in parts if p.value for b in p.value.bins]
        hour_bins = hour_edges(ctx.day_start, ctx.day_start, ctx.day_end)
        acc: dict[int, list[float]] = {}
        for b in bins:
            k = math.floor((b.start - ctx.day_start).total_seconds() / SECONDS_PER_HOUR)
            slot = acc.setdefault(k, [0.0, 0.0])
            slot[0] += b.integral_umol_m2
            slot[1] += b.covered_s
        mean_by_hour: list[float | None] = [
            acc[k][0] / acc[k][1] if k in acc and acc[k][1] > 0 else None for k in range(len(hour_bins))
        ]
        # Stage A1: the approval must cover the crop and phase of every planting in the zone (the rule of the light executor);
        # without ``now`` the plantings at the start of the day count.
        coverage = self.zone_coverage(zone.id, now_utc or ctx.day_start)
        assumptions = [
            note("lighting.control_approval_covers_zone_proposal") if coverage.approved
            else note("lighting.proposal_only_needs_control_approval"),
            *([] if coverage.approved else [coverage.note]),
            note("lighting.daylight_lamp_light_added_lamps"),
            *ctx.assumptions,
            *lamp_assumptions,
        ]
        for part in parts:
            assumptions.extend(part.assumptions)
        rules = [AppliedRule("dli_target", total, target, "mol/m2/d", "light zone setting dli_target_mol_m2_d; value = daylight DLI")]
        for part in parts:
            if part.value:
                rules.extend(part.value.rules)

        length = len(hour_bins)
        protected: set[int] = set()
        protected_window: tuple[datetime, datetime] | None = None
        dark_need, dark_notes = self._dark_requirement(zone)  # stage Q: the season mode's photoperiod replaces the zone's dark phase
        assumptions.extend(dark_notes)
        if dark_need is not None:
            need = min(length, math.ceil(dark_need - 1e-9))
            if need > 0 and length > 0:
                best: tuple[float, float, int] | None = None
                for i in range(length):
                    run = [(i + j) % length for j in range(need)]
                    score = sum(mean_by_hour[r] or 0.0 for r in run)
                    centre = (i + need / 2) % length
                    key = (round(score, 6), min(centre, length - centre), i)
                    if best is None or key < best:
                        best = key
                assert best is not None  # noqa: S101
                start_k = best[2]
                protected = {(start_k + j) % length for j in range(need)}
                lo = hour_bins[start_k][0]
                protected_window = (lo.astimezone(ctx.tz), (lo + timedelta(hours=need)).astimezone(ctx.tz))
            rules.append(
                AppliedRule(
                    "dark_phase_hours", float(need), dark_need, "h",
                    "season mode photoperiod: 24 h minus the photoperiod; rounded up to whole hours" if dark_notes
                    else "light zone setting dark_phase_hours; rounded up to whole hours",
                )
            )  # fmt: skip
            assumptions.append(note("lighting.dark_phase_protected_as_run"))
        else:
            assumptions.append(note("lighting.zone_sets_no_dark_phase"))
        assumptions.append(note("lighting.placement_least_daylight_first_ties"))

        eligible = [
            k
            for k in range(length)
            if k not in protected
            and mean_by_hour[k] is not None
            and (now_utc is None or hour_bins[k][0] >= now_utc)
            and (hour_bins[k][1] - hour_bins[k][0]).total_seconds() >= SECONDS_PER_HOUR - 1
        ]
        eligible.sort(key=lambda k: (mean_by_hour[k] or 0.0, min(k, length - k), k))
        remaining = lamp_hours
        chosen: list[tuple[int, float]] = []
        for k in eligible:
            if remaining <= 1e-9:
                break
            take = min(1.0, remaining)
            chosen.append((k, take))
            remaining -= take
        chosen.sort()
        hours = tuple(
            PlannedLampHour(hour_bins[k][0].astimezone(ctx.tz), take * 60.0, mean_by_hour[k]) for k, take in chosen
        )
        # Each hour is lit from its start for its minutes; two hours merge only where one ends exactly as the next
        # begins, so a partial hour inside a run splits it and the windows cover exactly the planned minutes.
        windows: list[tuple[datetime, datetime]] = []
        for planned_hour in hours:
            lit_from = planned_hour.start
            lit_to = lit_from + timedelta(minutes=planned_hour.minutes)
            if windows and windows[-1][1] == lit_from:
                windows[-1] = (windows[-1][0], lit_to)
            else:
                windows.append((lit_from, lit_to))
        rules.append(
            AppliedRule("lamp_hours", lamp_hours, float(length), "h", "deficit divided by the lamp DLI per hour; threshold = hours of the day")
        )
        reachable = remaining <= 1e-9
        shortfall = remaining * mol_per_hour
        if not reachable:
            assumptions.append(note("lighting.eligible_hours_not_enough_mol", shortfall=shortfall))
        value = DliFillProposal(
            zone.id, day, target, measured_mol, forecast_mol, total, deficit, lamp, lamp_hours, reachable, shortfall,
            hours, tuple(windows), protected_window, True, tuple(rules),
        )
        return Result.estimated(value, tuple(dict.fromkeys(assumptions)))
    # ---- stage E1: the zone's lamps as an EMHASS deferrable load ------------------------------------------------------------

    def _nominal_power(self, light: GrowLight) -> float | None:
        """The power of a lamp at 100 percent: its own, else its type's (``None`` = not set)."""
        if light.power_w is not None:
            return light.power_w
        light_type = self._find(GrowLightType, light.grow_light_type_id, global_store=True, archived=True) if light.grow_light_type_id else None
        return light_type.power_w if light_type is not None else None

    def _delivered_hours(self, lights: Sequence[GrowLight], start: datetime, end: datetime) -> tuple[float | None, Note | None]:
        """Lamp hours already run in ``[start, end)``: the mean over the zone's lamps of the time their entity was on (recorded
        states, each held until the next). ``None`` with the reason when a lamp has no entity or no readable history then."""
        found: list[float] = []
        for light in lights:
            if not light.entity_id:
                return None, note("emhass.lamp_without_entity", name=light.name)
            series = self.context.interfaces.time_series_source.read(light.entity_id, start, end)
            if series.value is None:
                return None, note("emhass.lamp_history_unknown", entity=light.entity_id)
            hours = on_hours([(p.time, p.value) for p in series.value], start, end)
            if hours is None:
                return None, note("emhass.lamp_history_unknown", entity=light.entity_id)
            found.append(hours)
        if not found:
            return None, note("emhass.zone_has_no_lights")
        return sum(found) / len(found), None

    def _day_load(
        self, zone: LightZone, lights: Sequence[GrowLight], day: date, now: datetime, tz: tzinfo,
        irradiance: Sequence[IrradiancePoint] | None, *, window_only: bool = False,
    ) -> DayLoad:  # fmt: skip
        """The load of the lit window of ``day``: the window, the day's DLI fill hours, the hours already run in it, the whole
        hours to offer for the rest of it. ``window_only``: stop after the window (to see whether yesterday's still runs)."""
        lit, _season, season_notes = self.zone_lit_day(zone.id, datetime.combine(day, time(12), tzinfo=tz))
        if lit is None:
            return DayLoad(day, None, None, None, None, None, False, (note("emhass.no_usable_schedule"),))
        window = day_window(lit, day, tz)
        shortened = tuple(n for n in season_notes if getattr(n, "key", "") in (
            "lighting.on_time_shortened_by_season_mode", "lighting.season_lamps_start_later",
        ))  # fmt: skip
        if window is None:
            return DayLoad(day, None, None, None, 0, 0.0, False, (note("emhass.lamps_off_that_day"), *season_notes))
        if window_only or window.end <= now:
            return DayLoad(day, window, None, None, 0, 0.0, False, (note("emhass.window_over"),))
        hours_left = (window.end - max(now, window.start)).total_seconds() / 3600
        day_start = datetime.combine(day, time(0), tzinfo=tz)
        fill = self.plan_dli_fill(zone.id, day, now=max(now, day_start), irradiance=irradiance, tz=tz)
        if fill.value is None:
            cause = note("emhass.dli_fill_unknown", causes=list(fill.causes))
            return DayLoad(day, window, None, None, None, hours_left, False, (cause, *shortened))
        needed = fill.value.lamp_hours
        delivered: float | None = 0.0
        if now > window.start:
            delivered, problem = self._delivered_hours(lights, window.start, min(now, window.end))
            if delivered is None:
                return DayLoad(day, window, needed, None, None, hours_left, False, (problem or note("emhass.hours_unknown"), *shortened))
        hours, capped = offered_hours(needed, delivered or 0.0, hours_left)
        notes: list[Note] = list(shortened)
        if capped:
            notes.append(note("emhass.hours_cut_to_window", hours=hours, needed=round(max(0.0, needed - (delivered or 0.0)), 2)))
        return DayLoad(day, window, needed, delivered, hours, hours_left, capped, tuple(notes))

    def emhass_load(
        self, zone_id: str, now: datetime, *, irradiance: Sequence[IrradiancePoint] | None = None, tz: tzinfo | None = None
    ) -> Result[ZoneLoad]:
        """Stage E1 (not an operation): the load a light zone offers to EMHASS now. Read only; nothing is switched.

        Per day (yesterday's window only while it still runs over midnight, today, tomorrow): the allowed window is the lit window
        of the zone's stored schedule on that day, shortened by the season photoperiod in force (``zone_lit_day``, the reading of
        the light plan), from the first lit minute after the dark phase to the next dark phase; it stays fixed from day to day
        (research of stage E1). The hours are those of the day's DLI fill (``plan_dli_fill``: the gap of the daylight to the zone's
        DLI target at the lamps' full power; today with the daylight measured so far, tomorrow from the forecast) minus the lamp
        hours already run in the window (the recorded states of the zone's lamp entities), rounded up to whole hours and cut to
        the whole hours left in the window. The nominal power is the sum of the zone's lamps at 100 percent; one lamp without a
        power gives no load. ``current`` is the window that runs now or comes next. Missing inputs stay unknown with the reason.
        """
        zone = self._find(LightZone, zone_id)
        if zone is None or self.context.repository is None:
            return Result.unknown(note("lighting.light_zone_not_found", zone_id=zone_id))
        if now.tzinfo is None:
            return Result.unknown(note("lighting.now_must_timezone_aware"))
        zone_tz = tz or self.context.timezone or now.tzinfo
        today = now.astimezone(zone_tz).date()
        lights = self._zone_lights(zone)
        notes: list[Note] = []
        power: float | None = None
        if not lights:
            notes.append(note("emhass.zone_has_no_lights"))
        else:
            powers = [self._nominal_power(light) for light in lights]
            missing = [light.name for light, p in zip(lights, powers, strict=True) if p is None]
            if missing:
                notes.append(note("emhass.power_unknown", names=", ".join(missing)))
            else:
                power = float(sum(p for p in powers if p is not None))
        yesterday = self._day_load(zone, lights, today - timedelta(days=1), now, zone_tz, irradiance, window_only=True)
        if yesterday.window is not None and yesterday.window.end > now:  # a window over midnight that still runs
            yesterday = self._day_load(zone, lights, today - timedelta(days=1), now, zone_tz, irradiance)
        this_day = self._day_load(zone, lights, today, now, zone_tz, irradiance)
        tomorrow = self._day_load(zone, lights, today + timedelta(days=1), now, zone_tz, irradiance)
        current = next((d for d in (yesterday, this_day, tomorrow) if d.window is not None and d.window.end > now), None)
        load = ZoneLoad(zone.id, zone.name, now, power, this_day, tomorrow, current, tuple(notes))
        assumptions = [note("emhass.offer_rule"), note("lighting.energy_full_power_no_dimming")]
        return Result.estimated(load, assumptions)

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        when = datetime(2026, 1, 1, tzinfo=UTC)
        return {
            "evaluate_plan": self.evaluate_plan("probe", when),
            "check_zone_conflicts": self.check_zone_conflicts("probe"),
            "estimate_slot_ppfd": self.estimate_slot_ppfd("probe", "probe"),
            "daylight_dli": self.daylight_dli("probe", when.date()),
            "plan_dli_fill": self.plan_dli_fill("probe", when.date()),
            "slot_ppfd_total": self.slot_ppfd_total("probe"),
            "lamp_energy": self.lamp_energy(when.date()),
            "calibrate_lamp": self.calibrate_lamp("probe", "probe", when),
        }
