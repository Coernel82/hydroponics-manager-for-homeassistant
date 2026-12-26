import pytest

from custom_components.hydroponics_manager.core import schema
from custom_components.hydroponics_manager.core.model.container import ContainerType
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict


def test_stamp_and_migrate_current():
    doc = schema.migrate(schema.stamp({"a": 1}))
    assert doc["schema_version"] == schema.SCHEMA_VERSION


def test_newer_schema_is_rejected():
    with pytest.raises(ValueError):
        schema.migrate({"schema_version": schema.SCHEMA_VERSION + 1})


def test_roundtrip_container_type():
    c = ContainerType(name="x")
    assert from_dict(ContainerType, to_dict(c)) == c


def test_phase_growth_height_survives_a_round_trip():
    from custom_components.hydroponics_manager.core.model.crops import Crop, Phase

    crop = Crop(name="x", phases=(Phase(name="a", duration_days=3, growth_height_m=-0.4), Phase(name="b")))
    back = from_dict(Crop, to_dict(crop))
    assert [p.growth_height_m for p in back.phases] == [-0.4, None]
