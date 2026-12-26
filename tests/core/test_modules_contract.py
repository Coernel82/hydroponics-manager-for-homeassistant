"""Interface contract of every module. A real implementation replacing a dummy must pass these unchanged."""

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.status import Result, ResultStatus

CODES = list("ABCDEFGHIJKLM")
FILLED = {"A", "B", "C", "D", "E", "F", "G", "H", "I", "J", "K", "L"}  # modules whose dummy has been replaced (B..F partly); their behaviour has its own tests


def _module(code):
    return ALL_MODULES[code](ModuleContext(repository=None, interfaces=Interfaces()))


def test_all_thirteen_modules_exist():
    assert sorted(ALL_MODULES) == CODES


def test_only_module_a_is_always_active():
    assert [c for c in CODES if ALL_MODULES[c].info.always_active] == ["A"]


@pytest.mark.parametrize("code", CODES)
def test_contract_probe_returns_results_for_every_operation(code):
    module = _module(code)
    probe = module.probe()
    assert set(probe) == set(module.info.operations)
    assert module.info.operations
    for name, result in probe.items():
        assert isinstance(result, Result), name
        assert isinstance(result.status, ResultStatus), name
        if result.status not in (ResultStatus.VALID, ResultStatus.ESTIMATED):
            assert not result.allows_control, name
        if result.status is ResultStatus.ESTIMATED:
            assert result.assumptions, name


@pytest.mark.parametrize("code", [c for c in CODES if c not in FILLED])
def test_dummy_reports_not_implemented(code):
    """Replace or remove this test per module when its dummy is filled."""
    for name, result in _module(code).probe().items():
        assert result.status is ResultStatus.NOT_IMPLEMENTED, name
        assert result.value is None
        assert not result.allows_control
