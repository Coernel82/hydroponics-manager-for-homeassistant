"""Module L "Waerme und Energie (Solarthermie)" (spec section 5, L).

Stage: V1 for capture, measurements, energy consumption and time series; heat model, control,
season recommendation and self-correction are V2 (``info.stage`` carries the earliest stage, V1).

Session status: ``collector_yield``, ``heat_demand`` and ``distribute_by_priority`` are filled as far as the
model allows (pure cores in ``l_heat_calc``, adapted from the maintainer's earlier projects
``collector.py`` / ``demand.py`` / ``storage.py``). Every missing stored value or input yields
``Result.unknown`` naming the missing item. ``season_recommendation`` is still a dummy
(``Result.not_implemented``). Nothing here controls anything.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

from ..availability import excluded_note, excluded_notes, is_available, reason_suffix
from ..errors import DomainError
from ..model.circuit import MeasuredQuantity
from ..model.greenhouse import HorizonProfile
from ..model.heat import AuxiliaryHeater, CollectorArray, CollectorType, DemandSource, HeatConsumer, HeatStorage, HeatSystem
from ..sensors import HEAT_SYSTEM_SCOPE, find_assignment
from ..status import Result, combine
from . import l_heat_calc as calc
from .base import FunctionModule, ModuleInfo, Stage
from .k_geometry_shading import interpolate_horizon
from ..texts import note


@dataclass(frozen=True, slots=True)
class HeatAmount:
    """Heat energy in kWh (internal unit) over a period."""

    kwh: float
    #: Stage HS: hours of the yield sum that had all inputs, and hours with irradiance that were left out (no temperature).
    hours: int = 0
    skipped_hours: int = 0


@dataclass(frozen=True, slots=True)
class WeatherHour:
    """One hour of the Open-Meteo hourly data that the yield uses (radiation: mean of the hour ending at ``time``)."""

    time: datetime
    direct_normal_w_m2: float | None = None
    temperature_c: float | None = None


@dataclass(frozen=True, slots=True)
class HeaterEnergy:
    """Electric energy and cost of one auxiliary heater over a period (``None`` = unknown, the causes say why)."""

    heater_id: str
    name: str
    consumer_ids: tuple[str, ...]
    kwh: float | None = None
    cost: float | None = None
    price_per_kwh: float | None = None
    resets: int = 0
    causes: tuple[str, ...] = ()
    cost_causes: tuple[str, ...] = ()
    #: Stage AV: ``False`` = the heater is marked as not available; its metered history is still shown.
    available: bool = True


@dataclass(frozen=True, slots=True)
class ConsumerEnergy:
    """Electric energy and cost of the heaters of one consumer. A heater that serves several consumers is not split."""

    consumer_id: str
    name: str
    heater_ids: tuple[str, ...]
    shared_heater_ids: tuple[str, ...]
    kwh: float | None = None
    cost: float | None = None
    causes: tuple[str, ...] = ()
    cost_causes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AuxiliaryEnergy:
    """Energy and cost per auxiliary heater and per consumer."""

    heaters: tuple[HeaterEnergy, ...]
    consumers: tuple[ConsumerEnergy, ...]
    total_kwh: float | None = None
    total_cost: float | None = None


@dataclass(frozen=True, slots=True)
class PriorityDistribution:
    """Heat per consumer id (kWh) after priority distribution; uncovered demand per consumer id."""

    allocated_kwh: dict[str, float]
    uncovered_kwh: dict[str, float]


@dataclass(frozen=True, slots=True)
class SeasonRecommendation:
    """Recommended season boundary for a greenhouse and crop."""

    recommended_end: datetime | None
    recommended_start: datetime | None


class HeatEnergyModule(FunctionModule):
    """Heat and energy module (season recommendation is still a dummy)."""

    info = ModuleInfo(
        code="L",
        key="heat_energy",
        stage=Stage.V1,
        operations=("collector_yield", "auxiliary_energy", "heat_demand", "distribute_by_priority", "season_recommendation"),
    )

    def _find[T](self, cls: type[T], record_id: str | None, *, global_store: bool = False) -> T | None:
        repo = self.context.global_repository if global_store else self.context.repository
        if repo is None or not record_id:
            return None
        try:
            record = repo.get(cls, record_id)  # type: ignore[arg-type]
        except DomainError:
            return None
        return None if record.archived else record  # type: ignore[return-value]

    def _measured(
        self, quantity: MeasuredQuantity, system_id: str | None, start: datetime, end: datetime
    ) -> tuple[list[tuple[datetime, float]] | None, bool]:
        """The history of the sensor assigned to the heat system for ``quantity``: ``(points or None, assigned)``.

        Read through the time-series interface (recorder or InfluxDB), so module L uses the same history source as the
        others. ``None`` with ``assigned`` true = a sensor is assigned but its history could not be read.
        """
        repo = self.context.repository
        assignment = find_assignment(repo, quantity, HEAT_SYSTEM_SCOPE, system_id) if repo is not None and system_id else None
        if assignment is None:
            return None, False
        series = self.context.interfaces.time_series_source.read(assignment.entity_id, start, end)
        if not series.value:
            return None, True
        return sorted((p.time, p.value) for p in series.value), True

    def _system_id(self, array_id: str) -> str | None:
        repo = self.context.repository
        if repo is None:
            return None
        for system in repo.list(HeatSystem):
            if isinstance(system, HeatSystem) and array_id in system.collector_array_ids:
                return system.id
        return None

    def collector_yield(
        self,
        array_id: str,
        start: datetime,
        end: datetime,
        *,
        latitude: float | None = None,
        longitude: float | None = None,
        mean_collector_temp_c: float | None = None,
        ambient_temp_c: float | None = None,
        elevation_m: float | None = None,
        weather: Sequence[WeatherHour] = (),
    ) -> Result[HeatAmount]:
        """Compute the collector-array heat yield between ``start`` and ``end``.

        Needs the array (area, tilt, azimuth), its collector type (eta0, a1, a2), the site (call inputs, because the heat
        system stores none) and the temperatures. Irradiance on the array plane comes from the ``IrradianceForecastSource``
        (a dummy yields unknown). EN ISO 9806 quasi-steady-state: ``eta0*(Kb*Gb + Kd*Gd) - a1*dT - a2*dT^2``.

        Temperatures per hour: the ambient one from the outdoor sensor assigned to the heat system (history), else from
        ``weather`` (Open-Meteo), else the constant ``ambient_temp_c``; the mean collector one from the collector sensor,
        else the constant ``mean_collector_temp_c``. An hour with irradiance but no temperature is left out and counted.
        The incidence angle modifier is applied (stage HS, BACKLOG decision 1) when the collector type has modifier values
        and ``weather`` gives the direct normal irradiance: the direct share on the plane is DNI times the cosine of the
        incidence angle, the rest of the total plane irradiance is the diffuse share. Without it the total irradiance is
        used and the result says so. A horizon profile of the array removes the direct share while the sun is below it.
        A stored learned correction factor is applied when set. The result is an estimate with named assumptions.
        """
        array = self._find(CollectorArray, array_id)
        if array is None:
            return Result.unknown(note("heat.collector_array_not_found", array_id=array_id))
        if not is_available(array):  # stage AV: left out, said so, never a silent zero
            return Result.unknown(excluded_note("collector_array", array.name, array.available_note))
        ctype = self._find(CollectorType, array.collector_type_id, global_store=True)
        system_id = self._system_id(array.id)
        ambient_series, ambient_assigned = self._measured(MeasuredQuantity.OUTDOOR_TEMPERATURE, system_id, start, end)
        collector_series, collector_assigned = self._measured(MeasuredQuantity.COLLECTOR_TEMPERATURE, system_id, start, end)
        weather_by_time = {w.time: w for w in weather}
        has_ambient_source = bool(ambient_series) or ambient_temp_c is not None or any(w.temperature_c is not None for w in weather)
        has_collector_source = bool(collector_series) or mean_collector_temp_c is not None
        missing = [
            name
            for name, value in (
                ("collector type", ctype),
                (note("heat.input_array_area_m2"), array.area_m2),
                (note("heat.input_array_tilt_deg"), array.tilt_deg),
                (note("heat.input_array_azimuth_deg"), array.azimuth_deg),
                (note("heat.input_collector_eta0"), getattr(ctype, "eta0", None)),
                (note("heat.input_collector_a1"), getattr(ctype, "a1", None)),
                (note("heat.input_collector_a2"), getattr(ctype, "a2", None)),
                (note("heat.input_latitude"), latitude),
                (note("heat.input_longitude"), longitude),
                (note("heat.input_mean_collector_temperature"), True if has_collector_source else None),
                (note("heat.input_ambient_temperature"), True if has_ambient_source else None),
            )
            if value is None
        ]
        if missing:
            return Result.unknown(note("heat.missing_inputs", missing=missing))
        if end <= start:
            return Result.contradictory(note("heat.end_not_after_start"))
        irradiance = self.context.interfaces.irradiance_forecast.forecast(
            latitude, longitude, array.tilt_deg, array.azimuth_deg, start, end  # type: ignore[arg-type]
        )
        if irradiance.value is None:
            return combine(None, [irradiance])

        profile = self._find(HorizonProfile, array.horizon_profile_id) if array.horizon_profile_id else None
        horizon = profile.points if profile is not None and profile.points else ()
        has_iam = any(
            v is not None for v in (ctype.iam_longitudinal, ctype.iam_transversal, ctype.iam_diffuse)  # type: ignore[union-attr]
        ) or bool(ctype.iam_biaxial)  # type: ignore[union-attr]
        one_hour = timedelta(hours=1)
        total_w_per_m2 = 0.0
        used = skipped = split_hours = shaded_hours = no_direct_hours = 0
        ambient_origin = {"sensor": 0, "forecast": 0, "constant": 0}
        collector_origin = {"sensor": 0, "constant": 0}
        beam_unset = diffuse_unset = table_used = sun_missing = False
        for point in irradiance.value:
            g_total = point.value
            if g_total <= 0.0:
                used += 1
                continue
            hour_start = point.time - one_hour
            ambient = calc.window_mean(ambient_series, hour_start, point.time) if ambient_series else None
            ambient_from = "sensor"
            forecast = weather_by_time.get(point.time)
            if ambient is None:
                ambient, ambient_from = (forecast.temperature_c if forecast is not None else None), "forecast"
            if ambient is None:
                ambient, ambient_from = ambient_temp_c, "constant"
            collector = calc.window_mean(collector_series, hour_start, point.time) if collector_series else None
            collector_from = "sensor"
            if collector is None:
                collector, collector_from = mean_collector_temp_c, "constant"
            if ambient is None or collector is None:
                skipped += 1
                continue
            ambient_origin[ambient_from] += 1
            collector_origin[collector_from] += 1
            beam, diffuse, kb, kd = 0.0, g_total, 1.0, 1.0
            dni = forecast.direct_normal_w_m2 if forecast is not None else None
            if dni is None:
                no_direct_hours += 1
            elif has_iam or horizon:
                sun = self.context.interfaces.sun_position.position(
                    point.time - timedelta(minutes=30), latitude, longitude, elevation_m or 0.0  # type: ignore[arg-type]
                )
                if sun.value is None:
                    sun_missing = True
                else:
                    cos_i, theta_l, theta_t = calc.incidence_angles(
                        sun.value.azimuth, sun.value.elevation, array.azimuth_deg, array.tilt_deg  # type: ignore[arg-type]
                    )
                    beam = min(max(dni, 0.0) * max(cos_i, 0.0), g_total) if sun.value.elevation > 0 else 0.0
                    diffuse = g_total - beam
                    if horizon and sun.value.elevation < interpolate_horizon(horizon, sun.value.azimuth):
                        beam = 0.0
                        shaded_hours += 1
                    split_hours += 1
                    if has_iam:
                        modifier = self._beam_modifier(ctype, theta_l, theta_t)  # type: ignore[arg-type]
                        if modifier is None:
                            beam_unset = True
                        else:
                            kb = modifier
                            table_used = table_used or bool(ctype.iam_biaxial)  # type: ignore[union-attr]
                        if ctype.iam_diffuse is None:  # type: ignore[union-attr]
                            diffuse_unset = True
                        else:
                            kd = ctype.iam_diffuse  # type: ignore[union-attr]
            total_w_per_m2 += calc.collector_power_split_per_m2(
                ctype.eta0, ctype.a1, ctype.a2, beam, diffuse, kb, kd, collector, ambient  # type: ignore[union-attr,arg-type]
            )
            used += 1
        if used == 0 and skipped:
            absent = []
            if not has_collector_source or not collector_series and mean_collector_temp_c is None:
                absent.append(note("heat.input_mean_collector_temperature"))
            if not absent:
                absent.append(note("heat.input_ambient_temperature"))
            return Result.unknown(note("heat.missing_inputs", missing=absent))
        kwh = total_w_per_m2 * array.area_m2 / 1000.0  # type: ignore[operator]
        assumptions = [note("heat.quasi_steady_state_en_iso"), note("heat.each_irradiance_point_represents_one")]
        for quantity, assigned, series in (
            (MeasuredQuantity.OUTDOOR_TEMPERATURE, ambient_assigned, ambient_series),
            (MeasuredQuantity.COLLECTOR_TEMPERATURE, collector_assigned, collector_series),
        ):
            if assigned and not series:
                assumptions.append(note("heat.measured_series_unavailable", quantity=quantity.value))
        assumptions.append(note("heat.ambient_temperature_origin", **ambient_origin))
        assumptions.append(note("heat.collector_temperature_origin", **collector_origin))
        if skipped:
            assumptions.append(note("heat.hours_without_temperature", hours=skipped))
        if has_iam and split_hours:
            assumptions.append(note("heat.iam_applied", hours=split_hours))
            assumptions.append(note("heat.iam_axis_along_slope"))
            if table_used:
                assumptions.append(note("heat.iam_table_edge"))
            if beam_unset:
                assumptions.append(note("heat.iam_direct_not_set"))
            if diffuse_unset:
                assumptions.append(note("heat.iam_diffuse_not_set"))
        else:
            assumptions.append(note("heat.incidence_angle_modifier_not_applied"))
            if not has_iam:
                assumptions.append(note("heat.iam_reason_no_values"))
            elif sun_missing:
                assumptions.append(note("heat.iam_reason_no_sun"))
            else:
                assumptions.append(note("heat.iam_reason_no_direct_share"))
        if array.horizon_profile_id and profile is None:
            assumptions.append(note("heat.horizon_profile_not_found"))
        elif horizon:
            assumptions.append(
                note("heat.horizon_applied", name=profile.name, hours=shaded_hours)  # type: ignore[union-attr]
                if split_hours else note("heat.horizon_not_applied_no_direct")
            )
        else:
            assumptions.append(note("heat.horizon_none"))
        if no_direct_hours and split_hours:
            assumptions.append(note("heat.hours_without_direct_share", hours=no_direct_hours))
        if array.correction_factor is not None:
            kwh *= array.correction_factor
            assumptions.append(note("heat.learned_array_correction_factor_applied"))
        amount = HeatAmount(kwh, used, skipped)
        return combine(amount, [Result.estimated(amount, assumptions), irradiance])

    @staticmethod
    def _beam_modifier(ctype: CollectorType, theta_l: float, theta_t: float) -> float | None:
        """The modifier of the direct share: the biaxial table if it is a complete grid, else longitudinal times
        transversal (the owner's template: constant datasheet values, their product), else ``None`` (not set)."""
        if theta_l >= 90.0 or theta_t >= 90.0:  # noqa: PLR2004 - behind the plane
            return 0.0
        if ctype.iam_biaxial:
            table = calc.biaxial_table_modifier(
                [(p.longitudinal_deg, p.transversal_deg, p.factor) for p in ctype.iam_biaxial], theta_l, theta_t
            )
            if table is not None:
                return table
        if ctype.iam_longitudinal is not None and ctype.iam_transversal is not None:
            return ctype.iam_longitudinal * ctype.iam_transversal
        return None

    def auxiliary_energy(
        self,
        heat_system_id: str,
        start: datetime,
        end: datetime,
        *,
        prices: Mapping[str, float] | None = None,
        price_causes: Mapping[str, str] | None = None,
    ) -> Result[AuxiliaryEnergy]:
        """Electric energy per auxiliary heater and per consumer from the energy meters, and the cost.

        Reads each heater's ``energy_meter_entity`` (a cumulative meter) through the time-series interface: the energy is
        the sum of the rises between readings in ``[start, end]``; a drop is a reset. A meter without a reading in force at
        ``start`` gives unknown, never a guess. Cost = energy times the price per kWh of ``prices`` (keyed by heater id);
        without a price the cost is unknown with the cause from ``price_causes``. A consumer gets the energy of the heaters
        that serve only it; a heater that serves several consumers is named, never split. Reads only; nothing is switched.
        """
        system = self._find(HeatSystem, heat_system_id)
        if system is None:
            return Result.unknown(note("heat.heat_system_not_found", heat_system_id=heat_system_id))
        if end <= start:
            return Result.contradictory(note("heat.end_not_after_start"))
        heaters = [h for h in (self._find(AuxiliaryHeater, i) for i in system.auxiliary_heater_ids) if h is not None]
        if not heaters:
            return Result.unknown(note("heat.no_auxiliary_heaters"))
        prices, price_causes = prices or {}, price_causes or {}
        rows: list[HeaterEnergy] = []
        left_out: set[str] = set()  # stage AV: unavailable heaters without a metered history, not in the totals
        resets_total = 0
        for heater in heaters:
            kwh: float | None = None
            resets = 0
            causes: list[str] = []
            if not heater.energy_meter_entity:
                causes.append(note("heat.heater_without_meter", name=heater.name))
            else:
                series = self.context.interfaces.time_series_source.read(heater.energy_meter_entity, start, end)
                if series.value is None:
                    causes.extend(series.causes or (note("heat.meter_history_unavailable", entity_id=heater.energy_meter_entity),))
                elif not series.value:
                    causes.append(note("heat.meter_no_values", entity_id=heater.energy_meter_entity))
                elif series.value[0].time > start:
                    causes.append(note("heat.meter_not_recorded_at_start", entity_id=heater.energy_meter_entity))
                else:
                    kwh, resets = calc.meter_energy_kwh([p.value for p in series.value if p.time <= end])
                    resets_total += resets
            price = prices.get(heater.id)
            cost_causes: list[str] = []
            cost: float | None = None
            if price is None:
                cost_causes.append(price_causes.get(heater.id) or note("heat.no_electricity_price"))
            elif kwh is not None:
                cost = kwh * price
            if not is_available(heater):
                if kwh is None:  # nothing was metered: left out, not an unknown that spoils the totals
                    left_out.add(heater.id)
                    causes = [note("availability.heater_left_out_of_totals", name=heater.name, reason=reason_suffix(heater.available_note))]
                    cost_causes = []
                else:
                    causes.append(note("availability.heater_history_only", name=heater.name, reason=reason_suffix(heater.available_note)))
            rows.append(
                HeaterEnergy(heater.id, heater.name, heater.consumer_ids, kwh, cost, price, resets, tuple(causes), tuple(cost_causes), is_available(heater))
            )
        consumer_rows: list[ConsumerEnergy] = []
        for consumer_id in system.heat_consumer_ids:
            consumer = self._find(HeatConsumer, consumer_id)
            if consumer is None:
                continue
            mine = [r for r in rows if consumer.id in r.consumer_ids and r.heater_id not in left_out]  # stage AV: left out
            sole = [r for r in mine if len(r.consumer_ids) == 1]
            shared = tuple(r.heater_id for r in mine if len(r.consumer_ids) > 1)
            c_causes: list[str] = []
            c_cost_causes: list[str] = []
            c_kwh = c_cost = None
            if not mine:
                c_causes.append(note("heat.consumer_without_heater", name=consumer.name))
            elif not sole:
                c_causes.append(note("heat.consumer_only_shared_heaters", name=consumer.name))
            elif any(r.kwh is None for r in sole):
                c_causes.extend(c for r in sole if r.kwh is None for c in r.causes)
            else:
                c_kwh = sum(r.kwh for r in sole)  # type: ignore[misc]
                if all(r.cost is not None for r in sole):
                    c_cost = sum(r.cost for r in sole)  # type: ignore[misc]
                else:
                    c_cost_causes.extend(c for r in sole if r.cost is None for c in r.cost_causes)
            consumer_rows.append(
                ConsumerEnergy(
                    consumer.id, consumer.name, tuple(r.heater_id for r in sole), shared, c_kwh, c_cost,
                    tuple(dict.fromkeys(c_causes)), tuple(dict.fromkeys(c_cost_causes)),
                )
            )
        counted = [r for r in rows if r.heater_id not in left_out]
        known = [r for r in counted if r.kwh is not None]
        if not known:
            return Result.unknown(*dict.fromkeys(c for r in rows for c in r.causes))
        total_kwh = sum(r.kwh for r in known) if len(known) == len(counted) else None  # type: ignore[misc]
        total_cost = sum(r.cost for r in counted) if all(r.cost is not None for r in counted) else None  # type: ignore[misc]
        assumptions = [note("heat.energy_from_meter_rises")]
        assumptions.extend(c for r in rows if not r.available for c in r.causes[-1:])
        if resets_total:
            assumptions.append(note("heat.meter_reset_assumed", resets=resets_total))
        if any(len(r.consumer_ids) > 1 for r in rows):
            assumptions.append(note("heat.shared_heater_not_split"))
        if len(known) < len(counted):
            assumptions.append(note("heat.some_heaters_unknown"))
        return Result.estimated(AuxiliaryEnergy(tuple(rows), tuple(consumer_rows), total_kwh, total_cost), assumptions)

    def heat_demand(
        self,
        consumer_id: str,
        start: datetime,
        end: datetime,
        *,
        ua_w_per_k: float | None = None,
        outdoor_temps_c: Sequence[float] | None = None,
        solar_gains_w: Sequence[float] | None = None,
        season_setpoint_c: float | None = None,
        season_mode: str | None = None,
    ) -> Result[HeatAmount]:
        """Compute the heat demand of a consumer from a steady-state balance ``UA*(setpoint-outdoor) - solar gain``.

        The consumer supplies the setpoint (target temperature), unless the active season mode of the consumer's greenhouse
        overrides it (stage Q: ``season_setpoint_c``, resolved by the caller, named ``season_mode`` in the result); the
        model has no heat-loss coefficient, so ``ua_w_per_k`` and the hourly ``outdoor_temps_c`` series are call inputs. ``solar_gains_w`` (hourly, from the
        glazing transmittance) must be given too: without a transmittance the demand is unknown, never "without gain".
        Stage C1: a consumer whose demand source is a measurement, a profile or an estimate gets its demand of ``[start, end)``
        from that source instead (``_demand_from_source``); the model inputs are not used then.
        """
        consumer = self._find(HeatConsumer, consumer_id)
        if consumer is None:
            return Result.unknown(note("heat.heat_consumer_not_found", consumer_id=consumer_id))
        if consumer.demand_source is not None and consumer.demand_source is not DemandSource.MODEL:
            return self._demand_from_source(consumer, start, end)
        setpoint = season_setpoint_c if season_setpoint_c is not None else consumer.target_temperature_c
        missing = [
            name
            for name, value in (
                (note("heat.input_consumer_target_temperature"), setpoint),
                (note("heat.input_heat_loss_coefficient"), ua_w_per_k),
                (note("heat.input_outdoor_temperature_series"), outdoor_temps_c),
                (note("heat.input_solar_gain_series"), solar_gains_w),
            )
            if value is None
        ]
        if missing:
            return Result.unknown(note("heat.missing_inputs", missing=missing))
        if len(outdoor_temps_c) != len(solar_gains_w):  # type: ignore[arg-type]
            return Result.contradictory(note("heat.outdoor_temperature_solar_gain_series"))
        kwh = calc.heat_demand_kwh(ua_w_per_k, setpoint, outdoor_temps_c, solar_gains_w)  # type: ignore[arg-type]
        season = [note("heat.setpoint_from_season_mode", setpoint_c=setpoint, mode=season_mode or "")] if season_setpoint_c is not None else []
        return Result.estimated(
            HeatAmount(kwh),
            [*season, note(
                "heat.steady_state_balance_constant_ua",
            ), note(
                "heat.hourly_steps",
            ), note(
                "heat.demand_capped_at_zero_per",
            ), *self._excluded_for(consumer.id)],  # stage AV: heaters marked as not available do not cover it
        )

    def _demand_from_source(self, consumer: HeatConsumer, start: datetime, end: datetime) -> Result[HeatAmount]:
        """The demand of ``[start, end)`` from the consumer's own source (stage C1); a missing input stays unknown.

        ``measurement``: the rises of the cumulative heat meter ``demand_meter_entity`` in the history (a reading below the one
        before is a meter reset; the meter must have a reading at ``start``). ``profile``: kWh per day of each calendar month,
        times the share of each local day in the period (the clock of Home Assistant, else the time zone of ``start``); a month
        of the period without a value makes the result unknown. ``estimate``: the estimated kWh per day times the days of the
        period. Nothing is filled in.
        """
        if end <= start:
            return Result.unknown(note("heat.demand_period_empty"))
        source = consumer.demand_source
        if source is DemandSource.MEASUREMENT:
            entity = consumer.demand_meter_entity
            if not entity:
                return Result.unknown(note("heat.demand_meter_not_set", name=consumer.name))
            series = self.context.interfaces.time_series_source.read(entity, start, end)
            if series.value is None:
                return Result.unknown(*(series.causes or (note("heat.meter_history_unavailable", entity_id=entity),)))
            if not series.value:
                return Result.unknown(note("heat.meter_no_values", entity_id=entity))
            if series.value[0].time > start:
                return Result.unknown(note("heat.meter_not_recorded_at_start", entity_id=entity))
            kwh, resets = calc.meter_energy_kwh([p.value for p in series.value if p.time <= end])
            assumptions = [note("heat.demand_from_meter", entity_id=entity), *series.assumptions]
            if resets:
                assumptions.append(note("heat.meter_reset_assumed", resets=resets))
            return Result.estimated(HeatAmount(kwh), assumptions)
        if source is DemandSource.PROFILE:
            profile = consumer.demand_profile_kwh_per_day
            if len(profile) != 12:  # noqa: PLR2004
                return Result.unknown(note("heat.demand_profile_not_set", name=consumer.name))
            zone = self.context.timezone or start.tzinfo
            moment, last = start.astimezone(zone), end.astimezone(zone)
            total = 0.0
            missing: dict[int, None] = {}
            while moment < last:
                following = datetime.combine(moment.date() + timedelta(days=1), time(), tzinfo=moment.tzinfo)
                part_end = min(following, last)
                share = (part_end - moment) / (following - datetime.combine(moment.date(), time(), tzinfo=moment.tzinfo))
                value = profile[moment.month - 1]
                if value is None:
                    missing[moment.month] = None
                else:
                    total += value * share
                moment = part_end
            if missing:
                return Result.unknown(note("heat.demand_profile_month_missing", name=consumer.name, months=", ".join(str(m) for m in missing)))
            return Result.estimated(HeatAmount(total), [note("heat.demand_from_profile")])
        value = consumer.demand_estimate_kwh_per_day
        if value is None:
            return Result.unknown(note("heat.demand_estimate_not_set", name=consumer.name))
        days = (end - start) / timedelta(days=1)
        return Result.estimated(HeatAmount(value * days), [note("heat.demand_from_estimate", value=value, days=days)])

    def distribute_by_priority(
        self,
        heat_system_id: str,
        start: datetime,
        end: datetime,
        *,
        available_kwh: float | None = None,
        demand_kwh: dict[str, float] | None = None,
    ) -> Result[PriorityDistribution]:
        """Distribute available solar heat to the system's consumers by priority (lower number first).

        ``available_kwh`` (collector yield / storage budget) and ``demand_kwh`` per consumer id are call inputs; a
        consumer of the system without a demand value makes the result unknown (no silent zero). Uncovered demand is
        reported per consumer (the caller assigns it to the auxiliary heater). Sets nothing itself.
        """
        system = self._find(HeatSystem, heat_system_id)
        if system is None:
            return Result.unknown(note("heat.heat_system_not_found", heat_system_id=heat_system_id))
        if available_kwh is None:
            return Result.unknown(note("heat.missing_available_solar_heat"))
        consumers = [c for c in (self._find(HeatConsumer, cid) for cid in system.heat_consumer_ids) if c is not None]
        if not consumers:
            return Result.unknown(note("heat.heat_system_has_no_consumers"))
        demand = demand_kwh or {}
        no_demand = [c.id for c in consumers if c.id not in demand]
        if no_demand:
            return Result.unknown(note("heat.missing_demand_of_consumers", consumer_ids=", ".join(no_demand)))
        # stage AV: sources marked as not available are left out and named; with every collector array out there is no solar heat
        arrays = [a for a in (self._find(CollectorArray, i) for i in system.collector_array_ids) if a is not None]
        storages = [s for s in (self._find(HeatStorage, i) for i in system.heat_storage_ids) if s is not None]
        extra: list[str] = [
            *excluded_notes("collector_array", arrays),
            *excluded_notes("auxiliary_heater", self._heaters(system)),
            *excluded_notes("heat_storage", storages),
        ]
        if arrays and not any(is_available(a) for a in arrays):
            available_kwh = 0.0
            extra.append(note("availability.all_collectors_unavailable"))
        allocated, uncovered = calc.distribute_by_priority(
            available_kwh, [calc.DemandEntry(c.id, c.priority, demand[c.id]) for c in consumers]
        )
        return Result.estimated(
            PriorityDistribution(allocated, uncovered),
            [note("heat.distribution_only_mirrors_device_level"), note(
                "heat.storage_state_not_considered",
            ), *extra],
        )

    def _heaters(self, system: HeatSystem) -> list[AuxiliaryHeater]:
        return [h for h in (self._find(AuxiliaryHeater, i) for i in system.auxiliary_heater_ids) if h is not None]

    def _excluded_for(self, consumer_id: str) -> tuple[str, ...]:
        """Stage AV: the notes of the auxiliary heaters marked as not available that serve ``consumer_id``."""
        repo = self.context.repository
        if repo is None:
            return ()
        for system in repo.list(HeatSystem):
            if isinstance(system, HeatSystem) and consumer_id in system.heat_consumer_ids:
                return excluded_notes("auxiliary_heater", [h for h in self._heaters(system) if consumer_id in h.consumer_ids])
        return ()

    def season_recommendation(self, greenhouse_id: str, crop_id: str) -> Result[SeasonRecommendation]:
        """Recommend season start/end for a greenhouse and crop (dummy).

        Future: when solar heat plus the auxiliary-heating budget no longer hold the crop minimum
        temperatures or light (DLI) is insufficient; feeds the season-mode change in module C.
        Uses ``IrradianceForecastSource`` and ``TimeSeriesSource``/``TimeSeriesSink`` (own
        measurements, fixed prefix). Spec section L "Saisonende-Empfehlung" (V2) and
        "Selbstkorrektur" (V2).
        """
        return Result.not_implemented("L_heat_energy.season_recommendation")

    def probe(self) -> dict[str, Result]:
        """Call every operation with minimal neutral input."""
        t0 = datetime(2026, 1, 1, tzinfo=UTC)
        t1 = datetime(2026, 1, 2, tzinfo=UTC)
        return {
            "collector_yield": self.collector_yield("probe", t0, t1),
            "auxiliary_energy": self.auxiliary_energy("probe", t0, t1),
            "heat_demand": self.heat_demand("probe", t0, t1),
            "distribute_by_priority": self.distribute_by_priority("probe", t0, t1),
            "season_recommendation": self.season_recommendation("probe", "probe"),
        }
