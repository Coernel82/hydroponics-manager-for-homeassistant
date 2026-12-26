"""A stored choice option survives a load (0.1.71): ``bool | str`` once read "realistic" as True."""

from custom_components.hydroponics_manager.core import schema
from custom_components.hydroponics_manager.core.model.scene import SceneSettings
from custom_components.hydroponics_manager.core.serde import from_dict, to_dict


def test_projection_word_survives_a_round_trip() -> None:
    settings = SceneSettings(greenhouse_id="g", options={"projection": "realistic", "sun": False})
    loaded = from_dict(SceneSettings, to_dict(settings))
    assert loaded.options == {"projection": "realistic", "sun": False}
    loaded.validate()


def test_corrupted_projection_is_dropped_on_load() -> None:
    document = {"schema_version": 1, "records": {"SceneSettings": [{"id": "s", "greenhouse_id": "g", "options": {"projection": True, "weather": True}}]}}
    fixed = schema.migrate(document)
    assert fixed["records"]["SceneSettings"][0]["options"] == {"weather": True}
    assert schema.migrate(fixed) == fixed
