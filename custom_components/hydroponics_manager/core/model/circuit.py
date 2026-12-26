"""Nutrient circuit with tank, fertilizers, recipes, sensor assignments, pumps/valves and circuit events.

Units: volume l, amounts ml / l, EC mS/cm, flow l/min. ``None`` = "not set". Pure Python, no Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import Record
from .crops import NUTRIENT_QUANTITIES

__all__ = [
    "Circuit",
    "Tank",
    "CircuitEvent",
    "CircuitEventKind",
    "EventSource",
    "Fertilizer",
    "FlowCheck",
    "MeasuredQuantity",
    "PumpKind",
    "PumpValve",
    "Recipe",
    "RecipeItem",
    "SensorAssignment",
    "ValveCycle",
]

PPM_SCALES = (500, 700)  # supported ppm scales for EC conversion at the system boundary


class MeasuredQuantity(StrEnum):
    """What a sensor assignment measures."""

    PH = "ph"
    EC = "ec"
    TEMPERATURE = "temperature"
    LEVEL = "level"
    LIGHT = "light"
    FLOW = "flow"
    HEAT_QUANTITY = "heat_quantity"
    ENERGY = "energy"
    AIR_TEMPERATURE = "air_temperature"  # degC
    AIR_HUMIDITY = "air_humidity"  # percent relative humidity
    SOLUTION_TEMPERATURE = "solution_temperature"  # degC
    OUTDOOR_TEMPERATURE = "outdoor_temperature"  # degC
    COLLECTOR_TEMPERATURE = "collector_temperature"  # degC, mean collector temperature
    PAR = "par"  # PPFD, umol/m2/s
    ILLUMINANCE = "illuminance"  # lux
    GLOBAL_IRRADIANCE = "global_irradiance"  # W/m2
    WIND_SPEED = "wind_speed"  # m/s (stage W3-D: infiltration and night-cooling calibration)
    HEATING_STATE = "heating_state"  # on = 1, off = 0 (stage W3-D: nights with the heating off)
    #: Stage HS: heat system. ``HEAT_QUANTITY`` = a heat meter (kWh), ``ENERGY`` = an electric energy meter (kWh), ``FLOW`` the
    #: volume flow of the solar loop; the three temperatures are the heat storage, the supply (flow) and the return line.
    STORAGE_TEMPERATURE = "storage_temperature"  # degC
    SUPPLY_TEMPERATURE = "supply_temperature"  # degC, flow line (Vorlauf)
    RETURN_TEMPERATURE = "return_temperature"  # degC, return line (Ruecklauf)
    #: Stage FIN: the electricity price per kWh (a fixed or a dynamic tariff; EUR/kWh, ct/kWh ...); its history prices the energy.
    ELECTRICITY_PRICE = "electricity_price"
    #: Stage E1: the EMHASS plan of a light zone's deferrable load (``sensor.p_deferrable<N>``, W, with the attribute
    #: ``deferrables_schedule``) and the optimisation status (``sensor.optim_status``, a text state without a unit). Both are
    #: read from the current state only (never from the history) and only with the scope of their light zone.
    EMHASS_PLAN = "emhass_plan"
    EMHASS_STATUS = "emhass_status"
    #: Stage E2: the start temperature of a heater's thermal model (an air or a floor sensor the user picks), degC; only with the
    #: scope ``heater`` (never the greenhouse-wide air temperature, which stays ``air_temperature``) and read from the current state.
    HEATER_TEMPERATURE = "heater_temperature"


class PumpKind(StrEnum):
    """Kind of actuator in a circuit."""

    PUMP = "pump"
    DOSING_PUMP = "dosing_pump"
    VALVE = "valve"
    HEATER = "heater"  # stage TS: an electric heater of a circuit, a spot or a heat consumer (read only, never switched)


class CircuitEventKind(StrEnum):
    """Kind of circuit event."""

    TANK_CHANGE = "tank_change"
    REFILL = "refill"
    DOSING = "dosing"
    CALIBRATION = "calibration"
    MANUAL_MEASUREMENT = "manual_measurement"


class EventSource(StrEnum):
    """Whether an event was recorded automatically or by hand."""

    AUTOMATIC = "automatic"
    MANUAL = "manual"


@dataclass(slots=True, kw_only=True)
class Circuit(Record):
    """Circuit with tank. Spots reference the circuit (not the other way round)."""

    greenhouse_id: str = ""
    volume_l: float | None = None  # tank volume
    level_source_entity: str | None = None  # HA entity delivering the fill level
    sensor_assignment_ids: tuple[str, ...] = ()
    dosing_pump_ids: tuple[str, ...] = ()  # ids of PumpValve with kind DOSING_PUMP
    refill_valve_id: str | None = None  # id of PumpValve with kind VALVE
    #: Entity of the device lock for maintenance (on = dosing and pumping blocked by the device).
    maintenance_lock_entity_id: str | None = None
    #: Minutes after which the device releases the lock by itself (auto-off configured ON THE DEVICE). ``None`` = the
    #: device is not declared to release itself, so no lock is ever requested.
    maintenance_lock_auto_off_min: float | None = None
    #: Tank change interval in days chosen by the user. ``None`` = not set, the developer default of module D applies.
    tank_change_interval_days: float | None = None
    #: Second tank change trigger: litres topped up since the last change divided by ``volume_l``. ``None`` = off.
    tank_change_topup_ratio: float | None = None

    def validate(self) -> None:
        """Volume, the lock auto-off and the tank change settings, if set, must be positive."""
        if self.tank_change_interval_days is not None and self.tank_change_interval_days <= 0:
            raise ValidationFailed("tank_change_interval_not_positive", value=self.tank_change_interval_days)
        if self.tank_change_topup_ratio is not None and self.tank_change_topup_ratio <= 0:
            raise ValidationFailed("tank_change_topup_ratio_not_positive", value=self.tank_change_topup_ratio)
        if self.volume_l is not None and self.volume_l <= 0:
            raise ValidationFailed("volume_not_positive", value=self.volume_l)
        if self.maintenance_lock_auto_off_min is not None and self.maintenance_lock_auto_off_min <= 0:
            raise ValidationFailed("lock_auto_off_not_positive", value=self.maintenance_lock_auto_off_min)


@dataclass(slots=True, kw_only=True)
class Tank(Record):
    """One tank of a circuit. A circuit may have several; they carry the same nutrient solution.

    A circuit without any ``Tank`` record counts as having one implicit tank made of its own ``volume_l`` and
    ``level_source_entity``. A different nutrient solution needs its own circuit.
    """

    circuit_id: str = ""
    volume_l: float | None = None
    level_source_entity: str | None = None  # HA entity delivering the fill level of this tank

    def validate(self) -> None:
        """Volume, if set, must be positive."""
        if self.volume_l is not None and self.volume_l <= 0:
            raise ValidationFailed("volume_not_positive", value=self.volume_l)


@dataclass(slots=True, kw_only=True)
class Fertilizer(Record):
    """Fertilizer stock item.

    ``stock_ml`` is the stock the user entered last; ``stock_set_at`` when (``None`` = entered at creation: it is taken
    as the stock before the first recorded circuit event). ``reorder_threshold_ml`` is the user's reorder threshold;
    ``None`` = the developer default of module D (a share of the entered stock, developer decision 32).
    """

    concentration: str | None = None  # concentration or mix ratio as written on the product
    stock_ml: float | None = None  # remaining stock
    dose_rate_ml_per_min: float | None = None  # dosing pump rate
    dosing_pump_id: str | None = None  # PumpValve that doses it
    price: float | None = None  # optional, per bottle, in the user's currency
    stock_set_at: datetime | None = None  # when stock_ml was entered (timezone-aware); None = before the first event
    reorder_threshold_ml: float | None = None  # reorder when the remaining stock is at or below this (ml)
    #: Stage NR: the composition the user entered (from the label or the data sheet): mg of the element per ``composition_basis``
    #: unit of the product, keyed by nutrient quantity (``nutrient_n`` ... ``nutrient_mo``). Empty = not stated: nothing is
    #: derived from ``concentration`` (free text) and no density is assumed.
    composition: dict[str, float] = field(default_factory=dict)
    #: The unit of the composition: ``"ml"`` (liquid product) or ``"g"`` (solid); ``None`` while no composition is stored.
    composition_basis: str | None = None

    def validate(self) -> None:
        """Stock and threshold must not be negative; the time of the stock must be timezone-aware; the composition must fit."""
        known = {q.value for q in NUTRIENT_QUANTITIES}
        for key, value in self.composition.items():
            if key not in known:
                raise ValidationFailed("composition_element_unknown", element=key)
            if not isinstance(value, int | float) or isinstance(value, bool) or value != value or value < 0 or value == float("inf"):  # noqa: PLR0124
                raise ValidationFailed("composition_value_invalid", element=key, value=value)
        if self.composition and self.composition_basis not in ("ml", "g"):
            raise ValidationFailed("composition_basis_invalid", value=self.composition_basis)
        if not self.composition and self.composition_basis is not None:
            raise ValidationFailed("composition_basis_without_composition")
        if self.stock_ml is not None and self.stock_ml < 0:
            raise ValidationFailed("amount_negative", value=self.stock_ml)
        if self.reorder_threshold_ml is not None and self.reorder_threshold_ml < 0:
            raise ValidationFailed("amount_negative", value=self.reorder_threshold_ml)
        if self.stock_set_at is not None and self.stock_set_at.tzinfo is None:
            raise ValidationFailed("time_not_aware")


@dataclass(slots=True, kw_only=True)
class RecipeItem:
    """One fertilizer line of a recipe."""

    fertilizer_id: str = ""
    ml_per_l: float | None = None


@dataclass(slots=True, kw_only=True)
class Recipe(Record):
    """Nutrient recipe of a circuit. ``crop_id`` None = general; ``phase_id`` None = all phases."""

    circuit_id: str = ""
    crop_id: str | None = None
    phase_id: str | None = None
    items: tuple[RecipeItem, ...] = ()
    target_ph: float | None = None
    target_ec_ms_cm: float | None = None


@dataclass(slots=True, kw_only=True)
class SensorAssignment(Record):
    """Maps a measured quantity to an HA entity. Raw values are converted at the system boundary.

    ``input_unit`` is the unit of the entity. For ppm, ``ppm_scale`` (500 or 700) is mandatory,
    otherwise the assignment must not be used automatically.
    """

    quantity: MeasuredQuantity = MeasuredQuantity.PH
    entity_id: str = ""
    input_unit: str | None = None
    ppm_scale: int | None = None
    calibrated_at: datetime | None = None
    valid_min: float | None = None  # plausible range, internal unit
    valid_max: float | None = None
    #: Where the sensor applies: "greenhouse", "circuit", "light_zone" or "heat_system" with the id of that object.
    #: Both ``None`` = valid for the whole greenhouse. A sensor with a scope wins over a greenhouse-wide one.
    scope_kind: str | None = None
    scope_id: str | None = None
    #: Days after a calibration when the probe should be calibrated again (user setting). ``None`` = not set, the
    #: developer default of module D applies.
    calibration_interval_days: float | None = None

    def validate(self) -> None:
        """Validity range min <= max; ppm needs a known scale."""
        if self.valid_min is not None and self.valid_max is not None and self.valid_min > self.valid_max:
            raise ValidationFailed("range_min_above_max", min=self.valid_min, max=self.valid_max)
        if self.ppm_scale is not None and self.ppm_scale not in PPM_SCALES:
            raise ValidationFailed("ppm_scale_unknown", scale=self.ppm_scale)
        if self.calibration_interval_days is not None and self.calibration_interval_days <= 0:
            raise ValidationFailed("interval_not_positive", value=self.calibration_interval_days)
        if self.calibrated_at is not None and self.calibrated_at.tzinfo is None:
            raise ValidationFailed("time_not_aware")


@dataclass(slots=True, kw_only=True)
class ValveCycle:
    """Valve cycle: open for ``open_s`` every ``interval_min``."""

    interval_min: float | None = None
    open_s: float | None = None


@dataclass(slots=True, kw_only=True)
class FlowCheck:
    """Flow check per valve cycle (watchdog input); thresholds are never defaulted."""

    flow_sensor_assignment_id: str | None = None
    min_flow_l_min: float | None = None


@dataclass(slots=True, kw_only=True)
class PumpValve(Record):
    """Actuator (pump, dosing pump, valve or heater) bound to an HA entity: the generic actuator assignment.

    Stage TS: the integration only READS the state of the entity (on/off, open/closed) for the technology schematic and never
    switches it. The place it belongs to is a circuit, one or more spots, or (heater, pump, valve of the heat side) a heat
    consumer; none of them = not placed (the schematic shows it grey).
    """

    kind: PumpKind = PumpKind.PUMP
    circuit_id: str | None = None
    entity_id: str = ""
    valve_cycle: ValveCycle | None = None
    flow_check: FlowCheck | None = None
    spot_ids: tuple[str, ...] = ()
    #: Id of a ``HeatConsumer`` (it lives in the store of a heat-system entry, so this is a plain id reference). Optional.
    heat_consumer_id: str | None = None


@dataclass(slots=True, kw_only=True)
class CircuitEvent(Record):
    """Event of a circuit (source of truth for tank state). ``name`` may stay empty."""

    circuit_id: str = ""
    kind: CircuitEventKind = CircuitEventKind.MANUAL_MEASUREMENT
    time: datetime | None = None  # timezone-aware
    water_l: float | None = None
    fertilizer_ml: dict[str, float] = field(default_factory=dict)  # fertilizer id -> ml
    values_before: dict[str, float] = field(default_factory=dict)  # MeasuredQuantity value -> internal unit
    values_after: dict[str, float] = field(default_factory=dict)
    source: EventSource = EventSource.MANUAL
    note: str = ""

    def validate(self) -> None:
        """Time must be timezone-aware when set; amounts must not be negative."""
        if self.time is not None and self.time.tzinfo is None:
            raise ValidationFailed("time_not_aware")
        if self.water_l is not None and self.water_l < 0:
            raise ValidationFailed("amount_negative", value=self.water_l)
        if any(v < 0 for v in self.fertilizer_ml.values()):
            raise ValidationFailed("amount_negative", value="fertilizer")
