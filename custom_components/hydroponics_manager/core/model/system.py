"""Integration-level objects: time series connection and learned model state. No secrets stored."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from .common import ModelStateInfo, Record

__all__ = [
    "ModelKind",
    "ModelState",
    "TimeSeriesConnection",
    "TimeSeriesSource",
    "TimeSeriesTarget",
]


class TimeSeriesSource(StrEnum):
    """Where history is read from."""

    HA_RECORDER = "ha_recorder"
    INFLUXDB = "influxdb"


class TimeSeriesTarget(StrEnum):
    """Where own measurements are written."""

    INFLUXDB = "influxdb"


class ModelKind(StrEnum):
    """Which learned model a state belongs to."""

    COLLECTOR_ARRAY = "collector_array"
    HEAT_LOSS = "heat_loss"
    STORAGE_LOSS = "storage_loss"
    LIGHT_CALIBRATION = "light_calibration"
    MATURITY_TIME = "maturity_time"


@dataclass(slots=True, kw_only=True)
class TimeSeriesConnection(Record):
    """Time series source/target. ``secret_ref`` names a local secret; the token itself is never stored here."""

    source: TimeSeriesSource = TimeSeriesSource.HA_RECORDER
    target: TimeSeriesTarget | None = None
    version: str | None = None  # InfluxDB major version, e.g. "2"
    secret_ref: str | None = None
    measurement_prefix: str = "hydroponics_"


@dataclass(slots=True, kw_only=True)
class ModelState(Record):
    """Learned parameters: versioned, resettable, with provenance. A model assumption, never a measurement."""

    kind: ModelKind = ModelKind.COLLECTOR_ARRAY
    subject_id: str | None = None  # object the state belongs to (array, greenhouse, ...)
    parameters: dict[str, float] = field(default_factory=dict)
    version: int = 1
    info: ModelStateInfo = field(default_factory=ModelStateInfo)  # origin and validity period
    history: tuple[ModelState, ...] = ()  # previous states, oldest first
    resettable: bool = True
