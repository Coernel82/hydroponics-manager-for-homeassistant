"""Vapour pressure helpers (pure functions, no Home Assistant).

Saturation vapour pressure follows FAO Irrigation and Drainage Paper 56, equation 11:
``e0(T) = 0.6108 * exp(17.27 * T / (T + 237.3))`` with T in degC and e0 in kPa
(https://www.fao.org/4/X0490E/x0490e07.htm). Check values: 1.705 kPa at 15 degC, 3.075 kPa at 24.5 degC.
"""

from __future__ import annotations

import math

__all__ = ["dew_point_c", "saturation_vapour_pressure_kpa", "vpd_kpa"]

_A = 0.6108  # kPa
_B = 17.27
_C = 237.3  # degC


def saturation_vapour_pressure_kpa(t_c: float) -> float:
    """Return the saturation vapour pressure over liquid water at ``t_c`` degC, in kPa."""
    return _A * math.exp(_B * t_c / (t_c + _C))


def vpd_kpa(t_c: float, rh_percent: float, leaf_offset_k: float = 0.0) -> float:
    """Return the vapour pressure deficit in kPa.

    With ``leaf_offset_k = 0`` this is the air VPD ``es(T) * (1 - RH/100)``. With an offset the leaf is taken to be
    ``leaf_offset_k`` kelvin cooler than the air, and the result is the leaf VPD ``es(T - offset) - ea`` where the air
    vapour pressure ``ea = es(T) * RH/100`` stays that of the air.
    """
    ea = saturation_vapour_pressure_kpa(t_c) * rh_percent / 100.0
    return saturation_vapour_pressure_kpa(t_c - leaf_offset_k) - ea


def dew_point_c(t_c: float, rh_percent: float) -> float:
    """Return the dew point in degC (inverse of the FAO-56 formula); ``rh_percent`` must be above 0."""
    if rh_percent <= 0:
        msg = "relative humidity must be above 0 for a dew point"
        raise ValueError(msg)
    ln_ratio = math.log(saturation_vapour_pressure_kpa(t_c) * rh_percent / 100.0 / _A)
    return _C * ln_ratio / (_B - ln_ratio)
