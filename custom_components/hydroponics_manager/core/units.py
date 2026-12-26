"""Fixed internal units (guiding principle 14) and conversion at the system boundary.

Internal: length m, area m2, volume l, temperature degC, EC mS/cm, PPFD umol/m2/s, DLI mol/m2/d,
irradiance W/m2, power W, energy kWh, angle deg, mass kg.
Missing or ambiguous units (e.g. ``ppm`` without scale) raise ``UnitError`` and block automatic use.
"""

from __future__ import annotations

from .errors import UnitError

INTERNAL_UNITS = {
    "length": "m",
    "area": "m2",
    "volume": "l",
    "temperature": "degC",
    "ec": "mS/cm",
    "ppfd": "umol/m2/s",
    "dli": "mol/m2/d",
    "irradiance": "W/m2",
    "power": "W",
    "energy": "kWh",
    "angle": "deg",
    "mass": "kg",
    "flow": "l/min",
    "humidity": "%",
    "illuminance": "lx",
    "speed": "m/s",
    "price_energy": "EUR/kWh",  # stage FIN: electricity price (euro only; another currency is an unknown unit)
}

# dimension -> unit -> factor to the internal unit (linear units only)
_FACTORS: dict[str, dict[str, float]] = {
    "length": {"m": 1.0, "cm": 0.01, "mm": 0.001, "km": 1000.0, "in": 0.0254, "ft": 0.3048},
    "area": {"m2": 1.0, "cm2": 1e-4, "ft2": 0.09290304},
    # Home Assistant spells cubic units with the superscript three (UnitOfVolume, UnitOfVolumeFlowRate); the factors are
    # exact unit definitions (US gallon and fluid ounce, CCF = 100 ft3, MCF = 1000 ft3).
    "volume": {
        "l": 1.0, "L": 1.0, "ml": 0.001, "mL": 0.001, "m3": 1000.0, "m\u00b3": 1000.0, "gal": 3.785411784,
        "ft\u00b3": 28.316846592, "CCF": 2831.6846592, "MCF": 28316.846592, "fl. oz.": 0.0295735295625,
    },  # fmt: skip
    # Micro sign (U+00B5) and Greek mu (U+03BC, Home Assistant's UnitOfConductivity) both occur.
    "ec": {"mS/cm": 1.0, "uS/cm": 0.001, "\u00b5S/cm": 0.001, "\u03bcS/cm": 0.001, "dS/m": 1.0, "S/m": 10.0, "S/cm": 1000.0},
    "ppfd": {"umol/m2/s": 1.0, "\u00b5mol/m\u00b2/s": 1.0},
    "dli": {"mol/m2/d": 1.0, "mol/m\u00b2/d": 1.0},
    "irradiance": {"W/m2": 1.0, "W/m\u00b2": 1.0, "kW/m2": 1000.0},
    "power": {"W": 1.0, "kW": 1000.0, "mW": 0.001},
    "energy": {"kWh": 1.0, "Wh": 0.001, "MWh": 1000.0, "MJ": 1 / 3.6},
    "angle": {"deg": 1.0, "\u00b0": 1.0},
    "mass": {"kg": 1.0, "g": 0.001, "lb": 0.45359237, "oz": 0.028349523125},
    "humidity": {"%": 1.0},
    "illuminance": {"lx": 1.0, "klx": 1000.0},
    "flow": {
        "l/min": 1.0, "L/min": 1.0, "ml/min": 0.001, "mL/min": 0.001, "l/h": 1 / 60, "L/h": 1 / 60,
        "l/s": 60.0, "L/s": 60.0, "ml/s": 0.06, "mL/s": 0.06,
        "m3/h": 1000 / 60, "m\u00b3/h": 1000 / 60, "m\u00b3/min": 1000.0, "m\u00b3/s": 60000.0, "ft\u00b3/min": 28.316846592,
        "gal/min": 3.785411784, "gal/h": 3.785411784 / 60, "gal/d": 3.785411784 / 1440,
    },  # fmt: skip
    # stage W3-D: wind speed (Home Assistant's speed units)
    "speed": {"m/s": 1.0, "km/h": 1 / 3.6, "mph": 0.44704, "kn": 0.514444, "ft/s": 0.3048},
    # stage FIN: electricity price per kWh; the units of common price sensors (Tibber, EMHASS, energyforecast). Cent is 0.01 euro.
    "price_energy": {
        "EUR/kWh": 1.0, "\u20ac/kWh": 1.0, "EUR/MWh": 0.001, "\u20ac/MWh": 0.001, "ct/kWh": 0.01, "Cent/kWh": 0.01, "cent/kWh": 0.01,
        "EUR/Wh": 1000.0, "\u20ac/Wh": 1000.0,
    },  # fmt: skip
}

#: Known ppm scales for EC: ppm value = EC[mS/cm] * 1000 * scale-factor. Source: common 500 / 700 scales.
PPM_SCALES = {"ppm500": 500, "ppm700": 700}

_TEMP = {"degC", "\u00b0C", "C", "degF", "\u00b0F", "F", "K"}


def convert(value: float, unit: str | None, dimension: str) -> float:
    """Convert ``value`` given in ``unit`` into the internal unit of ``dimension``."""
    if unit is None or unit == "":
        raise UnitError("unit_missing", dimension=dimension)
    if dimension == "temperature":
        return _temperature(value, unit)
    if dimension == "ec" and unit in PPM_SCALES:
        return value / PPM_SCALES[unit]
    if dimension == "ec" and unit == "ppm":
        raise UnitError("unit_ambiguous", unit=unit, dimension=dimension)
    try:
        return value * _FACTORS[dimension][unit]
    except KeyError:
        raise UnitError("unit_unknown", unit=unit, dimension=dimension) from None


def convert_from_internal(value: float, unit: str, dimension: str) -> float:
    """Convert an internal value into ``unit`` for display or export."""
    if dimension == "temperature":
        if unit in ("degC", "\u00b0C", "C"):
            return value
        if unit in ("degF", "\u00b0F", "F"):
            return value * 9 / 5 + 32
        if unit == "K":
            return value + 273.15
        raise UnitError("unit_unknown", unit=unit, dimension=dimension)
    if dimension == "ec" and unit in PPM_SCALES:
        return value * PPM_SCALES[unit]
    try:
        return value / _FACTORS[dimension][unit]
    except KeyError:
        raise UnitError("unit_unknown", unit=unit, dimension=dimension) from None


def _temperature(value: float, unit: str) -> float:
    if unit not in _TEMP:
        raise UnitError("unit_unknown", unit=unit, dimension="temperature")
    if unit in ("degF", "\u00b0F", "F"):
        return (value - 32) * 5 / 9
    if unit == "K":
        return value - 273.15
    return value
