import pytest

from custom_components.hydroponics_manager.core.errors import UnitError
from custom_components.hydroponics_manager.core.units import convert, convert_from_internal


def test_fahrenheit_and_kelvin():
    assert convert(212, "°F", "temperature") == pytest.approx(100)
    assert convert(273.15, "K", "temperature") == pytest.approx(0)
    assert convert_from_internal(100, "°F", "temperature") == pytest.approx(212)


def test_ec_scales():
    assert convert(1500, "uS/cm", "ec") == pytest.approx(1.5)
    assert convert(700, "ppm700", "ec") == pytest.approx(1.0)
    assert convert(500, "ppm500", "ec") == pytest.approx(1.0)


def test_ppm_without_scale_is_rejected():
    with pytest.raises(UnitError):
        convert(700, "ppm", "ec")


def test_missing_and_unknown_units_are_rejected():
    with pytest.raises(UnitError):
        convert(1, None, "length")
    with pytest.raises(UnitError):
        convert(1, "parsec", "length")


def test_volume_and_length():
    assert convert(500, "ml", "volume") == pytest.approx(0.5)
    assert convert(10, "ft", "length") == pytest.approx(3.048)


def test_home_assistant_standard_units():
    # Unit strings of Home Assistant's UnitOfVolume, UnitOfVolumeFlowRate and UnitOfConductivity.
    assert convert(1.0, "m³", "volume") == pytest.approx(1000.0)
    assert convert(1.0, "m³/h", "flow") == pytest.approx(1000 / 60)
    assert convert(1.0, "m³/min", "flow") == pytest.approx(1000.0)
    assert convert(1.0, "mL/s", "flow") == pytest.approx(0.06)
    assert convert(1.0, "L/s", "flow") == pytest.approx(60.0)
    assert convert(1500, "μS/cm", "ec") == pytest.approx(1.5)
    assert convert(1.0, "ft\u00b3/min", "flow") == pytest.approx(28.316846592)
    assert convert(1440.0, "gal/d", "flow") == pytest.approx(3.785411784)
    assert convert(1.0, "CCF", "volume") == pytest.approx(2831.6846592)
    assert convert(1.0, "fl. oz.", "volume") == pytest.approx(0.0295735295625)
    assert convert(0.002, "S/cm", "ec") == pytest.approx(2.0)
