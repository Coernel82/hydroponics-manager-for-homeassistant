"""Module C (season and climate): planting windows and checklists on a real repository."""

from datetime import UTC, datetime

import pytest

from custom_components.hydroponics_manager.core.interfaces import Interfaces
from custom_components.hydroponics_manager.core.model.crops import Crop, SeasonalConditions
from custom_components.hydroponics_manager.core.model.greenhouse import Greenhouse
from custom_components.hydroponics_manager.core.modules import ALL_MODULES, ModuleContext
from custom_components.hydroponics_manager.core.repository import ENTRY_KINDS, GLOBAL_KINDS, Repository
from custom_components.hydroponics_manager.core.status import ResultStatus


@pytest.fixture
def world():
    entry, glob = Repository(ENTRY_KINDS), Repository(GLOBAL_KINDS)
    greenhouse = entry.add(Greenhouse(name="GH", compass_angle=126.0))
    lettuce = glob.add(Crop(scientific_name="Lactuca sativa", seasonal=SeasonalConditions(suitable_months=(3, 4, 9))))
    herb = glob.add(Crop(scientific_name="Mentha spicata"))
    module = ALL_MODULES["C"](ModuleContext(repository=entry, interfaces=Interfaces(), global_repository=glob))
    return module, greenhouse, lettuce, herb


def test_planting_windows(world):
    module, greenhouse, lettuce, _ = world
    result = module.planting_windows(lettuce.id, greenhouse.id)
    assert result.status is ResultStatus.ESTIMATED
    assert result.assumptions
    assert [w.month for w in result.value] == list(range(1, 13))
    assert [w.month for w in result.value if w.suitable] == [3, 4, 9]


def test_planting_windows_unknown_input(world):
    module, greenhouse, lettuce, herb = world
    assert module.planting_windows(herb.id, greenhouse.id).status is ResultStatus.UNKNOWN  # no months stored
    assert module.planting_windows("nope", greenhouse.id).status is ResultStatus.UNKNOWN
    assert module.planting_windows(lettuce.id, "nope").status is ResultStatus.UNKNOWN


def test_season_checklist(world):
    module, greenhouse, *_ = world
    for direction in ("in", "out"):
        result = module.season_checklist(greenhouse.id, direction)
        assert result.status is ResultStatus.VALID
        assert len(result.value) == 3
        assert not any(item.done for item in result.value)  # completion is not tracked yet
    assert module.season_checklist(greenhouse.id, "sideways").status is ResultStatus.UNKNOWN
    assert module.season_checklist("nope", "in").status is ResultStatus.UNKNOWN


def test_recommend_season_mode_without_inputs_is_unknown(world):  # filled; details in test_module_c_recommend.py
    module, greenhouse, *_ = world
    result = module.recommend_season_mode(greenhouse.id, datetime(2026, 1, 1, tzinfo=UTC))
    assert result.status is ResultStatus.UNKNOWN  # no season modes in this fixture
