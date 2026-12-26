"""Pure vapour pressure functions."""

import pytest

from custom_components.hydroponics_manager.core.vpd import dew_point_c, saturation_vapour_pressure_kpa, vpd_kpa


def test_saturation_vapour_pressure_known_values():
    assert saturation_vapour_pressure_kpa(20) == pytest.approx(2.338, abs=0.01)
    assert saturation_vapour_pressure_kpa(15) == pytest.approx(1.705, abs=0.005)
    assert saturation_vapour_pressure_kpa(24.5) == pytest.approx(3.075, abs=0.005)


def test_vpd_known_value_and_saturation():
    assert vpd_kpa(25, 50) == pytest.approx(1.584, abs=0.01)
    assert vpd_kpa(25, 100) == pytest.approx(0.0, abs=1e-12)


def test_leaf_offset_lowers_the_vpd():
    assert vpd_kpa(25, 50, 2.0) < vpd_kpa(25, 50)
    assert vpd_kpa(25, 50, 0.0) == vpd_kpa(25, 50)


def test_dew_point():
    assert dew_point_c(20, 100) == pytest.approx(20.0, abs=1e-9)
    assert dew_point_c(20, 50) == pytest.approx(9.3, abs=0.2)
    with pytest.raises(ValueError):
        dew_point_c(20, 0)
