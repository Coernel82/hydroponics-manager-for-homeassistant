"""Light zones, grow lights, grow light type presets and control plans.

Units: W, umol/s (PPF), umol/J, mol/m2/d (DLI), m, degrees, percent (0-100) for dimming levels.
``None`` = "not set"; missing values give result status "unknown" elsewhere. No Home Assistant imports.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import Record

__all__ = [
    "AssignmentKind",
    "ControlPlan",
    "ControlTargetKind",
    "DimmingKind",
    "DimmingProfile",
    "DimPoint",
    "EmhassLoad",
    "GrowLight",
    "GrowLightType",
    "LampCalibration",
    "LightSwitchEvent",
    "LightZone",
    "PlanKind",
    "PlanOrigin",
    "SpectrumPreset",
    "SpectrumShares",
    "TimeWindow",
]

_SHARE_TOLERANCE = 1e-6
_HEX_COLOUR = re.compile(r"#[0-9a-fA-F]{6}")


class AssignmentKind(StrEnum):
    """What a grow light is assigned to."""

    SPOT = "spot"
    LIGHT_ZONE = "light_zone"
    GREENHOUSE = "greenhouse"


class SpectrumPreset(StrEnum):
    """Spectrum preset."""

    FULL_SPECTRUM = "full_spectrum"
    RED_BLUE = "red_blue"
    CUSTOM = "custom"  # use SpectrumShares


class DimmingKind(StrEnum):
    """Dimming profile kind."""

    NONE = "none"
    SUNRISE_SIMULATION = "sunrise_simulation"
    CUSTOM = "custom"


class ControlTargetKind(StrEnum):
    """What a control plan drives."""

    GROW_LIGHT = "grow_light"
    LIGHT_ZONE = "light_zone"
    AUXILIARY_HEATER = "auxiliary_heater"
    PUMP = "pump"


class PlanKind(StrEnum):
    """Control plan kind."""

    SCHEDULE = "schedule"
    DLI_TARGET = "dli_target"
    SETPOINT = "setpoint"


class PlanOrigin(StrEnum):
    """Where a control plan comes from."""

    SEASON_MODE = "season_mode"
    USER = "user"
    OPTIMISATION = "optimisation"


@dataclass(slots=True, kw_only=True)
class SpectrumShares:
    """Custom spectrum shares as fractions 0..1 (sum <= 1); None = not set."""

    blue: float | None = None
    green: float | None = None
    red: float | None = None
    far_red: float | None = None

    def validate(self) -> None:
        """Each share within 0..1 and the sum not above 1."""
        values = [v for v in (self.blue, self.green, self.red, self.far_red) if v is not None]
        if any(v < 0 or v > 1 for v in values) or sum(values) > 1 + _SHARE_TOLERANCE:
            raise ValidationFailed("spectrum_shares_invalid")


@dataclass(slots=True, kw_only=True)
class TimeWindow:
    """Daily window in local minutes since midnight (0-1439); end < start means it crosses midnight."""

    start_minute: int = 0
    end_minute: int = 0

    def validate(self) -> None:
        """Both bounds within a day."""
        if not (0 <= self.start_minute <= 1439 and 0 <= self.end_minute <= 1439):  # noqa: PLR2004
            raise ValidationFailed("time_window_invalid", start=self.start_minute, end=self.end_minute)


@dataclass(slots=True, kw_only=True)
class DimPoint:
    """Dimming level ``level_percent`` at ``minute`` after the start of the light period."""

    minute: int = 0
    level_percent: float = 0.0


@dataclass(slots=True, kw_only=True)
class DimmingProfile:
    """Dimming profile (e.g. sunrise simulation). ``ramp_minutes`` is used by SUNRISE_SIMULATION."""

    kind: DimmingKind = DimmingKind.NONE
    ramp_minutes: float | None = None
    points: tuple[DimPoint, ...] = ()  # for CUSTOM

    def validate(self) -> None:
        """Stage A1: a sunrise simulation needs ramp minutes above 0; custom points need levels 0-100 at minutes from 0 on,
        strictly ascending (one level per minute). Minutes stay within one day (1440). Whether the ramp fits the on-period is
        not checked here: the light executor ramps over the part that exists (``light_control.ramp_level``)."""
        if self.ramp_minutes is not None and not 0 < self.ramp_minutes <= _MINUTES_PER_DAY:
            raise ValidationFailed("dimming_ramp_invalid", value=self.ramp_minutes)
        if self.kind is DimmingKind.SUNRISE_SIMULATION and self.ramp_minutes is None:
            raise ValidationFailed("dimming_ramp_missing")
        if self.kind is DimmingKind.CUSTOM and not self.points:
            raise ValidationFailed("dimming_points_missing")
        last: int | None = None
        for point in self.points:
            if not 0 <= point.minute <= _MINUTES_PER_DAY or not 0 <= point.level_percent <= 100:  # noqa: PLR2004
                raise ValidationFailed("dimming_point_invalid", minute=point.minute, level=point.level_percent)
            if last is not None and point.minute <= last:
                raise ValidationFailed("dimming_points_unsorted", minute=point.minute)
            last = point.minute


#: Minutes of a day: the bound of a ramp and of a custom dimming point.
_MINUTES_PER_DAY = 1440


@dataclass(slots=True, kw_only=True)
class EmhassLoad:
    """Stage E1: how the lamps of a light zone are offered to EMHASS as a deferrable load (all chosen by the user).

    ``load_index`` is the index of the deferrable load in the user's EMHASS configuration (0-based, as EMHASS numbers its
    loads and its sensors ``sensor.p_deferrable<N>``); nothing is assumed about it. ``follow``: the light control follows the
    EMHASS plan inside the zone's lit window (default off). ``single_constant``: ask EMHASS for one block at constant power
    instead of hours it may split (the prompt's choice; splitting inside the lit window is allowed by the research, stage E1).
    ``startup_penalty``: the value of ``set_deferrable_startup_penalty`` for this load, in the currency of the user's cost
    function; ``None`` = not set (the prompt then leaves it to the user). The plan and status sensors are sensor assignments
    of the zone (quantities ``emhass_plan`` and ``emhass_status``), not fields here.
    """

    load_index: int = 0
    follow: bool = False
    single_constant: bool = False
    startup_penalty: float | None = None

    def validate(self) -> None:
        """The index is a whole number from 0 on; a startup penalty is not negative."""
        if isinstance(self.load_index, bool) or not isinstance(self.load_index, int) or self.load_index < 0:
            raise ValidationFailed("emhass_load_index_invalid", value=self.load_index)
        if self.startup_penalty is not None and not self.startup_penalty >= 0:
            raise ValidationFailed("emhass_startup_penalty_invalid", value=self.startup_penalty)


@dataclass(slots=True, kw_only=True)
class LightZone(Record):
    """Groups grow lights with a shared plan and dimming. Members follow the zone's control plan."""

    greenhouse_id: str = ""
    grow_light_ids: tuple[str, ...] = ()
    control_plan_id: str | None = None
    dark_phase_hours: float | None = None  # required uninterrupted darkness per day
    dimming_profile: DimmingProfile | None = None
    dli_target_mol_m2_d: float | None = None
    #: Display colour of the zone in the floor plan (``#rrggbb``); ``None`` = not set. Controls nothing.
    colour: str | None = None
    #: Stage E1: the zone's lamps as an EMHASS deferrable load; ``None`` = not offered to EMHASS (the default).
    emhass: EmhassLoad | None = None

    def validate(self) -> None:
        """A colour must be a hex value ``#rrggbb``; a dimming profile must be consistent (stage A1); an EMHASS setting too (E1)."""
        if self.colour is not None and not _HEX_COLOUR.fullmatch(self.colour):
            raise ValidationFailed("colour_invalid", value=self.colour)
        if self.dimming_profile is not None:
            self.dimming_profile.validate()
        if self.emhass is not None:
            self.emhass.validate()


@dataclass(slots=True, kw_only=True)
class LampCalibration:
    """Calibration factor of one lamp with its provenance (stage LR).

    ``factor`` = measured lamp-only PPFD (reading with the lamp on minus reading with it off) divided by the PPFD the
    model estimated for the same slot without any factor. It multiplies the estimate of this lamp. The slot, sensor
    and readings stay next to it so the number can be judged and repeated.
    """

    factor: float
    calibrated_at: datetime
    slot_id: str
    reading_on_umol_m2_s: float
    reading_off_umol_m2_s: float
    modelled_umol_m2_s: float
    sensor_entity_id: str | None = None  # None: the readings were typed in
    source: str = "readings"  # "readings" (given) or "history" (read from the sensor history)

    def validate(self) -> None:
        """The factor must be a positive number."""
        if not self.factor > 0:
            raise ValidationFailed("calibration_factor_invalid", value=self.factor)


@dataclass(slots=True, kw_only=True)
class GrowLight(Record):
    """Freely definable light source.

    A grow light belongs to a light zone (the zone's plan applies) OR has its own control plan, never both
    (rule enforced in the service layer). Required: name, entity_id, assignment, power_w.
    """

    entity_id: str = ""  # HA light or switch
    assignment_kind: AssignmentKind = AssignmentKind.GREENHOUSE
    assignment_id: str = ""  # spot, light zone or greenhouse id
    power_w: float | None = None  # at 100 percent
    dimmable: bool = False
    dim_entity_id: str | None = None  # HA entity that sets the dim level (a light with brightness, number, input_number)
    min_dim_percent: float | None = None  # lowest level the device dims to; a plan below it is not decided
    ppf_umol_s: float | None = None
    efficiency_umol_j: float | None = None  # then PPF = W x efficiency
    beam_angle_deg: float | None = None
    x_m: float | None = None  # position in the greenhouse
    y_m: float | None = None
    mount_height_m: float | None = None
    heading_deg: float | None = None  # view direction, clockwise from the greenhouse x-axis
    tilt_deg: float | None = None  # 0 = straight down
    spectrum_preset: SpectrumPreset | None = None
    spectrum_shares: SpectrumShares | None = None
    #: Hours the light entity was on, counted by the HA layer from its state; ``None`` = not counted yet (stage LR: never 0.0
    #: for "unknown"). ``operating_hours_since`` is when counting began (a counted light that was never on has 0.0).
    operating_hours: float | None = None
    operating_hours_since: datetime | None = None
    #: Start of the on-period whose hours are not yet added (``None`` = the light is off or its state is not known).
    on_since: datetime | None = None
    standby_w: float | None = None
    grow_light_type_id: str | None = None
    #: Calibration against a PAR sensor (stage LR); multiplies the modelled PPFD of this lamp. ``None`` = not calibrated.
    calibration: LampCalibration | None = None

    def validate(self) -> None:
        """Power, PPF, efficiency positive; standby not negative; dim level within 0..100; spectrum shares valid.

        A dim entity and a minimum dim level belong to a dimmable light only (developer decision 7): a light that is not
        dimmable with either of them is refused instead of keeping a setting that nothing would use.
        """
        for key, value in (
            ("power_w", self.power_w),
            ("ppf_umol_s", self.ppf_umol_s),
            ("efficiency_umol_j", self.efficiency_umol_j),
        ):
            if value is not None and value <= 0:
                raise ValidationFailed("value_not_positive", field=key, value=value)
        if self.standby_w is not None and self.standby_w < 0:
            raise ValidationFailed("value_negative", field="standby_w")
        if self.operating_hours is not None and self.operating_hours < 0:
            raise ValidationFailed("value_negative", field="operating_hours")
        if self.calibration is not None:
            self.calibration.validate()
        if self.min_dim_percent is not None and not 0 <= self.min_dim_percent <= 100:  # noqa: PLR2004
            raise ValidationFailed("dim_level_invalid", value=self.min_dim_percent)
        if not self.dimmable and (self.dim_entity_id or self.min_dim_percent is not None):
            raise ValidationFailed("dim_settings_need_dimmable", name=self.name)
        if self.spectrum_shares is not None:
            self.spectrum_shares.validate()

    def own_ppf_umol_s(self) -> float | None:
        """PPF from the entered value or W x efficiency; None if neither is set (no type fallback here)."""
        if self.ppf_umol_s is not None:
            return self.ppf_umol_s
        if self.power_w is not None and self.efficiency_umol_j is not None:
            return self.power_w * self.efficiency_umol_j
        return None


@dataclass(slots=True, kw_only=True)
class GrowLightType(Record):
    """Preset for a grow light. Values without ``source`` stay None (= not set)."""

    manufacturer: str = ""
    model: str = ""
    power_w: float | None = None
    ppf_umol_s: float | None = None
    efficiency_umol_j: float | None = None
    beam_angle_deg: float | None = None
    spectrum_preset: SpectrumPreset | None = None
    spectrum_shares: SpectrumShares | None = None
    source: str | None = None  # where the data comes from (datasheet, URL, own measurement)
    link: str | None = None  # product page or datasheet (http or https URL); ``None`` = not set

    def validate(self) -> None:
        """Positive values; a link must be an http(s) URL."""
        for key, value in (
            ("power_w", self.power_w),
            ("ppf_umol_s", self.ppf_umol_s),
            ("efficiency_umol_j", self.efficiency_umol_j),
        ):
            if value is not None and value <= 0:
                raise ValidationFailed("value_not_positive", field=key, value=value)
        if self.beam_angle_deg is not None and not 0 <= self.beam_angle_deg <= 180:  # noqa: PLR2004
            raise ValidationFailed("beam_angle_invalid", value=self.beam_angle_deg)
        if self.link is not None and not re.fullmatch(r"https?://\S+", self.link):
            raise ValidationFailed("link_invalid", value=self.link)
        if self.spectrum_shares is not None:
            self.spectrum_shares.validate()


@dataclass(slots=True, kw_only=True)
class ControlPlan(Record):
    """Control plan of an actuator or group.

    Rule (enforced elsewhere, see spec "Modellregeln"): exactly one effective plan per actuator;
    a grow light in a light zone uses the zone's plan.
    """

    target_kind: ControlTargetKind = ControlTargetKind.LIGHT_ZONE
    target_id: str = ""
    kind: PlanKind = PlanKind.SCHEDULE
    time_windows: tuple[TimeWindow, ...] = ()
    setpoints: dict[str, float] = field(default_factory=dict)  # name -> value, internal units
    origin: PlanOrigin = PlanOrigin.USER
    origin_ref: str | None = None  # e.g. season mode id


@dataclass(slots=True, kw_only=True)
class LightSwitchEvent(Record):
    """One line of the light control log (stage LC): what the executor sent to which entity, when and why. Append-only history.

    ``reason_key`` is a text key of the core (``light_control.reason_plan_on`` ...) with ``params``, so the panel shows the line in
    the language of the user. ``from_state`` / ``to_state`` are ``on`` or ``off`` (``None`` = not known). ``outcome`` is ``done``
    (the call returned) or ``failed`` (Home Assistant refused it; ``error`` holds the text). The log is never edited or deleted.
    """

    grow_light_id: str = ""
    entity_id: str = ""
    at: datetime | None = None
    from_state: str | None = None
    to_state: str = ""
    brightness_pct: float | None = None  # the level sent with the call (dimmable lights only)
    trigger: str = ""  # boundary | periodic | start
    reason_key: str = ""
    params: dict[str, str] = field(default_factory=dict)
    outcome: str = "done"  # done | failed
    error: str = ""
