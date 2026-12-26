"""Heat system objects: collector types and arrays, storages, consumers, auxiliary heaters.

Units: m2, l, degC, W, kWh, degrees. Compass angles: 0 = north, clockwise. All technical numbers
default to ``None`` = "not set" (never invented). Cross-references are ID strings.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from ..errors import ValidationFailed
from .common import ModelStateInfo, Record

__all__ = [
    "AuxiliaryHeater",
    "AuxiliaryHeaterKind",
    "AuxiliaryRelease",
    "CollectorArray",
    "CollectorDesign",
    "CollectorType",
    "DemandSource",
    "HeatConsumer",
    "HeatConsumerKind",
    "HeatStorage",
    "HeatSystem",
    "HeaterSwitchEvent",
    "IamPoint",
]


class CollectorDesign(StrEnum):
    """Collector construction."""

    FLAT_PLATE = "flat_plate"
    EVACUATED_TUBE = "evacuated_tube"
    OTHER = "other"


class HeatConsumerKind(StrEnum):
    """What a heat consumer is."""

    HEATING_ZONE = "heating_zone"
    CIRCUIT = "circuit"
    THIRD_PARTY = "third_party"


class DemandSource(StrEnum):
    """Where the heat demand of a consumer comes from."""

    MODEL = "model"
    MEASUREMENT = "measurement"
    PROFILE = "profile"
    ESTIMATE = "estimate"


class AuxiliaryHeaterKind(StrEnum):
    """Kind of electric auxiliary heater."""

    HEAT_MAT = "heat_mat"
    FAN_HEATER = "fan_heater"
    IMMERSION_HEATER = "immersion_heater"
    OTHER = "other"


class AuxiliaryRelease(StrEnum):
    """Optional condition that releases an auxiliary heater."""

    NONE = "none"
    PV_SURPLUS = "pv_surplus"
    ELECTRICITY_PRICE = "electricity_price"


@dataclass(slots=True, kw_only=True)
class IamPoint:
    """One point of a biaxial incidence angle modifier table (angles in deg, factor dimensionless)."""

    longitudinal_deg: float
    transversal_deg: float
    factor: float


@dataclass(slots=True, kw_only=True)
class CollectorType(Record):
    """Collector preset with EN ISO 9806 characteristics (all numbers optional)."""

    design: CollectorDesign = CollectorDesign.FLAT_PLATE
    reference_area_m2: float | None = None
    eta0: float | None = None  # zero-loss efficiency, -
    a1: float | None = None  # W/m2/K
    a2: float | None = None  # W/m2/K2
    iam_longitudinal: float | None = None  # constant incidence angle modifiers, -
    iam_transversal: float | None = None
    iam_diffuse: float | None = None
    iam_biaxial: tuple[IamPoint, ...] = ()
    source: str = ""  # datasheet or Solar Keymark certificate (text or URL)


@dataclass(slots=True, kw_only=True)
class CollectorArray(Record):
    """Collector array with orientation and a learned correction factor (model state)."""

    collector_type_id: str | None = None
    area_m2: float | None = None
    azimuth_deg: float | None = None  # compass angle of the surface normal
    tilt_deg: float | None = None  # 0 = horizontal, 90 = vertical
    horizon_profile_id: str | None = None
    sensor_assignment_ids: tuple[str, ...] = ()
    correction_factor: float | None = None  # learned, a model assumption
    correction_state: ModelStateInfo | None = None
    #: Stage AV (owner decision 2026-11-04): ``False`` = marked as not available (e.g. not mounted yet). Information only,
    #: nothing is switched; every calculation leaves the source out and says so. A stored record without the field is available.
    available: bool = True
    available_note: str | None = None  # free text, e.g. "not mounted yet"
    available_changed_at: datetime | None = None


@dataclass(slots=True, kw_only=True)
class HeatStorage(Record):
    """Heat storage tank."""

    volume_l: float | None = None
    temperature_sensor_ids: tuple[str, ...] = ()  # sensor assignment ids
    loss_coefficient: float | None = None  # learned, W/K
    loss_coefficient_state: ModelStateInfo | None = None
    #: Stage AV (owner decision 2026-11-04): ``False`` = marked as not available (e.g. not mounted yet). Information only,
    #: nothing is switched; every calculation leaves the source out and says so. A stored record without the field is available.
    available: bool = True
    available_note: str | None = None  # free text, e.g. "not mounted yet"
    available_changed_at: datetime | None = None


@dataclass(slots=True, kw_only=True)
class HeatConsumer(Record):
    """Heat consumer; each heating zone / circuit belongs to at most one heat system (checked elsewhere)."""

    kind: HeatConsumerKind = HeatConsumerKind.HEATING_ZONE
    priority: int = 0  # lower number = served first (assumption)
    #: Heating zone: the config entry id of its greenhouse entry (a heating zone is a greenhouse entry, developer decision
    #: 25); circuit: the circuit id; ``None`` for a third party.
    target_id: str | None = None
    min_temperature_c: float | None = None
    target_temperature_c: float | None = None
    power_limit_w: float | None = None
    demand_source: DemandSource | None = None
    #: Heat loss coefficient (UA) of this consumer in W/K; ``None`` = not set. A heating zone without one uses the
    #: coefficient of its greenhouse entry (a start value that is learned) and says so in the result assumptions; the
    #: Home Assistant layer looks it up (the entry is outside this store).
    heat_loss_coefficient_w_per_k: float | None = None
    #: Stage C1: the inputs of the demand sources other than the model (each ``None`` / empty = not set, never a default).
    #: ``measurement``: a cumulative heat meter entity (kWh, read from the history as the rises between readings).
    demand_meter_entity: str | None = None
    #: ``profile``: the demand in kWh per day for each calendar month (12 entries, January first; ``None`` = month not set).
    demand_profile_kwh_per_day: tuple[float | None, ...] = ()
    #: ``estimate``: one estimated demand in kWh per day.
    demand_estimate_kwh_per_day: float | None = None

    def validate(self) -> None:
        """Minimum temperature must not exceed the target temperature; a profile has twelve months of non-negative values."""
        lo, hi = self.min_temperature_c, self.target_temperature_c
        if lo is not None and hi is not None and lo > hi:
            raise ValidationFailed("min_above_target", min=lo, target=hi)
        profile = self.demand_profile_kwh_per_day
        if profile and (len(profile) != 12 or any(v is not None and v < 0 for v in profile)):  # noqa: PLR2004
            raise ValidationFailed("value_out_of_range", field="demand_profile_kwh_per_day", value=list(profile))
        if self.demand_estimate_kwh_per_day is not None and self.demand_estimate_kwh_per_day < 0:
            raise ValidationFailed("value_out_of_range", field="demand_estimate_kwh_per_day", value=self.demand_estimate_kwh_per_day)


@dataclass(slots=True, kw_only=True)
class AuxiliaryHeater(Record):
    """Electric auxiliary heater controlled via an HA entity."""

    entity_id: str | None = None
    power_w: float | None = None
    kind: AuxiliaryHeaterKind = AuxiliaryHeaterKind.OTHER
    consumer_ids: tuple[str, ...] = ()
    energy_meter_entity: str | None = None
    release: AuxiliaryRelease = AuxiliaryRelease.NONE
    release_entity: str | None = None  # PV surplus (W) or price entity
    release_threshold: float | None = None  # W for PV surplus, price unit for price
    #: Stage AV (owner decision 2026-11-04): ``False`` = marked as not available (e.g. not mounted yet). Information only,
    #: nothing is switched; every calculation leaves the source out and says so. A stored record without the field is available.
    available: bool = True
    available_note: str | None = None  # free text, e.g. "not mounted yet"
    available_changed_at: datetime | None = None


@dataclass(slots=True, kw_only=True)
class HeatSystem(Record):
    """Site-wide heat system; members are referenced by ID."""

    collector_array_ids: tuple[str, ...] = ()
    heat_storage_ids: tuple[str, ...] = ()
    heat_consumer_ids: tuple[str, ...] = ()
    auxiliary_heater_ids: tuple[str, ...] = ()
    irradiance_source_entity: str | None = None  # HA entity delivering irradiance in W/m2
    # Outdoor and collector temperatures are generic sensor assignments (``SensorAssignment`` with scope heat_system).


@dataclass(slots=True, kw_only=True)
class HeaterSwitchEvent(Record):
    """One line of the heater control log (stage E2): what the executor sent to which entity, when and why. Append-only history,
    stored in the greenhouse entry the heater heats.

    ``heater_key`` is the key of the heat source (``greenhouse`` or an auxiliary heater id). ``service`` is the Home Assistant
    service sent (``switch.turn_on`` ... or ``climate.set_hvac_mode``); ``from_state`` / ``to_state`` are ``on`` or ``off``
    (``None`` = not known). ``reason_key`` is a text key of the core (``heater_control.reason_frost`` ...) with ``params``.
    ``outcome`` is ``done`` or ``failed`` (Home Assistant refused it; ``error`` holds the text). Never edited or deleted.
    """

    heater_key: str = ""
    entity_id: str = ""
    service: str = ""
    at: datetime | None = None
    from_state: str | None = None
    to_state: str = ""
    trigger: str = ""  # periodic | boundary | start
    reason_key: str = ""
    params: dict[str, str] = field(default_factory=dict)
    outcome: str = "done"  # done | failed
    error: str = ""
