"""Swappable parts behind interfaces (spec section 6), each with a dummy returning NOT_IMPLEMENTED.

Angles are compass angles (0 = north, clockwise) at every interface. Sources that use another
convention (e.g. Open-Meteo: 0 = south) convert inside their adapter.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

from .status import Result


@dataclass(frozen=True, slots=True)
class SunPosition:
    """Sun position in degrees (azimuth: compass angle)."""

    azimuth: float
    elevation: float


@dataclass(frozen=True, slots=True)
class IrradiancePoint:
    """Irradiance in W/m2 averaged over the hour ending at ``time``."""

    time: datetime
    value: float


@dataclass(frozen=True, slots=True)
class SeriesPoint:
    """One time-series sample in internal units."""

    time: datetime
    value: float


@dataclass(frozen=True, slots=True)
class RegistrySnapshot:
    """A pinned crop-registry release (data only, never code)."""

    version: str
    crops: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class ShadingCalculator(Protocol):
    """Interface "Verschattung": direct sunlit fraction (0..1) of a slot at a time."""

    def sunlit_fraction(self, greenhouse_id: str, slot_id: str, when: datetime) -> Result[float]: ...


@runtime_checkable
class SunPositionSource(Protocol):
    """Sun position for an arbitrary time and place."""

    def position(self, when: datetime, latitude: float, longitude: float, elevation_m: float) -> Result[SunPosition]: ...


@runtime_checkable
class IrradianceForecastSource(Protocol):
    """Irradiance forecast on a tilted plane (compass azimuth)."""

    def forecast(
        self, latitude: float, longitude: float, tilt: float, azimuth: float, start: datetime, end: datetime
    ) -> Result[tuple[IrradiancePoint, ...]]: ...


@runtime_checkable
class RegistrySource(Protocol):
    """Crop registry source (own registry or adapter), pinned to a verified version."""

    def load(self) -> Result[RegistrySnapshot]: ...


@runtime_checkable
class TimeSeriesSource(Protocol):
    """Read time series (HA recorder default, InfluxDB optional)."""

    def read(self, entity_id: str, start: datetime, end: datetime) -> Result[tuple[SeriesPoint, ...]]: ...


@runtime_checkable
class TimeSeriesSink(Protocol):
    """Write own measurements (InfluxDB, own prefix only)."""

    def write(self, measurement: str, points: tuple[SeriesPoint, ...]) -> Result[int]: ...


@runtime_checkable
class Notifier(Protocol):
    """Deliver a notification or task (HA notifications and to-do lists)."""

    def notify(self, target: str, message_key: str, data: dict[str, Any]) -> Result[bool]: ...


@runtime_checkable
class LockSwitch(Protocol):
    """Set or release a lock on a device entity (``locked`` = dosing and pumping are blocked by the device)."""

    def set_lock(self, entity_id: str, locked: bool) -> Result[bool]: ...


@runtime_checkable
class FeedbackChannel(Protocol):
    """Return channel to the registry (prefilled issue link or token submit)."""

    def submit(self, report: dict[str, Any]) -> Result[str]: ...


class DummyShading:
    """Dummy: no shading calculation yet. Never reports "no shadow"."""

    def sunlit_fraction(self, greenhouse_id: str, slot_id: str, when: datetime) -> Result[float]:
        return Result.not_implemented("shading")


class DummySunPosition:
    """Dummy sun position source."""

    def position(self, when: datetime, latitude: float, longitude: float, elevation_m: float) -> Result[SunPosition]:
        return Result.not_implemented("sun_position")


class DummyIrradianceForecast:
    """Dummy irradiance forecast."""

    def forecast(
        self, latitude: float, longitude: float, tilt: float, azimuth: float, start: datetime, end: datetime
    ) -> Result[tuple[IrradiancePoint, ...]]:
        return Result.not_implemented("irradiance_forecast")


class DummyRegistrySource:
    """Dummy registry source."""

    def load(self) -> Result[RegistrySnapshot]:
        return Result.not_implemented("registry_source")


class DummyTimeSeriesSource:
    """Dummy time-series source."""

    def read(self, entity_id: str, start: datetime, end: datetime) -> Result[tuple[SeriesPoint, ...]]:
        return Result.not_implemented("time_series_source")


class DummyTimeSeriesSink:
    """Dummy time-series sink."""

    def write(self, measurement: str, points: tuple[SeriesPoint, ...]) -> Result[int]:
        return Result.not_implemented("time_series_sink")


class DummyNotifier:
    """Dummy notifier."""

    def notify(self, target: str, message_key: str, data: dict[str, Any]) -> Result[bool]:
        return Result.not_implemented("notifier")


class DummyLockSwitch:
    """Dummy lock switch: never locks anything."""

    def set_lock(self, entity_id: str, locked: bool) -> Result[bool]:
        return Result.not_implemented("lock_switch")


class DummyFeedbackChannel:
    """Dummy feedback channel."""

    def submit(self, report: dict[str, Any]) -> Result[str]:
        return Result.not_implemented("feedback_channel")


@dataclass(slots=True)
class Interfaces:
    """The swappable parts of one installation; every field defaults to a dummy."""

    shading: ShadingCalculator = field(default_factory=DummyShading)
    sun_position: SunPositionSource = field(default_factory=DummySunPosition)
    irradiance_forecast: IrradianceForecastSource = field(default_factory=DummyIrradianceForecast)
    registry_source: RegistrySource = field(default_factory=DummyRegistrySource)
    time_series_source: TimeSeriesSource = field(default_factory=DummyTimeSeriesSource)
    time_series_sink: TimeSeriesSink = field(default_factory=DummyTimeSeriesSink)
    notifier: Notifier = field(default_factory=DummyNotifier)
    lock_switch: LockSwitch = field(default_factory=DummyLockSwitch)
    feedback_channel: FeedbackChannel = field(default_factory=DummyFeedbackChannel)
