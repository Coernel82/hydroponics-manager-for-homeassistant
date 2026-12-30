"""Persistence: Home Assistant ``Store`` subclass, loading of repositories and the merged global catalog."""

from collections.abc import Iterable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import UnsupportedStorageVersionError
from homeassistant.helpers.storage import Store

from ..const import STORE_KEY_ENTRY_PREFIX, STORE_KEY_GLOBAL, STORE_MINOR_VERSION, STORE_VERSION
from ..core import schema
from ..core.errors import DomainError
from ..core.model.common import Record
from ..core.presets.loader import PRESET_FILES, load_presets, merge_presets
from ..core.registry.loader import load_offline_registry
from ..core.registry.merge import refresh_registry_fields
from ..core.repository import GLOBAL_KINDS, Repository
from ..core.serde import to_dict
from .data import GlobalData

#: Errors that mean "the stored data cannot be read" (newer schema, damaged content, unsupported store version).
STORAGE_LOAD_ERRORS = (ValueError, KeyError, TypeError, DomainError, UnsupportedStorageVersionError)


class HydroponicsStore(Store[dict[str, Any]]):
    """Store whose migration delegates to the schema migration chain of the core."""

    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        """Migrate stored data to the current schema version (``core.schema.migrate``)."""
        return schema.migrate(old_data)


def create_store(hass: HomeAssistant, key: str) -> HydroponicsStore:
    """Create a store for ``key`` with the current store version."""
    return HydroponicsStore(hass, STORE_VERSION, key, minor_version=STORE_MINOR_VERSION)


def create_entry_store(hass: HomeAssistant, entry_id: str) -> HydroponicsStore:
    """Create the store of one config entry."""
    return create_store(hass, f"{STORE_KEY_ENTRY_PREFIX}{entry_id}")


async def async_load_repository(store: HydroponicsStore, kinds: Iterable[type[Record]]) -> Repository:
    """Load a repository from ``store``; an empty store gives an empty repository.

    Raises one of ``STORAGE_LOAD_ERRORS`` if the data cannot be read. The stored data is never overwritten then.
    """
    data = await store.async_load()
    if data is None:
        return Repository(kinds)
    return Repository.from_document(data, kinds)


def _merge_builtin(
    user_repo: Repository, presets: dict[str, list[Any]], registry: Any
) -> tuple[Repository, dict[str, dict[str, Any]]]:
    """Merge shipped presets and the offline registry into the user records; user records win."""
    document = user_repo.to_document()
    records: dict[str, list[dict[str, Any]]] = document["records"]

    user_by_category = {
        category: user_repo.list(cls, include_archived=True) for category, (_, cls) in PRESET_FILES.items()
    }
    merged = merge_presets(presets, user_by_category)
    for category, (_, cls) in PRESET_FILES.items():
        records[cls.__name__] = [to_dict(item) for item in merged[category]]

    for kind, items in (
        ("Crop", registry.crops),
        ("CropVariety", registry.varieties),
        ("Source", registry.sources),
        ("SourceValue", registry.source_values),
        ("RegistryValue", registry.registry_values),
    ):
        shipped = {item.id: to_dict(item) for item in items}
        # A stored change of a shipped crop or variety keeps the user's fields; names, notes and traits follow the release.
        user_items = [refresh_registry_fields(kind, item, shipped[item["id"]]) if item["id"] in shipped else item for item in records.get(kind, [])]
        user_ids = {item["id"] for item in user_items}
        records[kind] = [data for record_id, data in shipped.items() if record_id not in user_ids] + user_items

    repository = Repository.from_document(document, GLOBAL_KINDS)

    # Snapshot the shipped records as they look inside the repository (not the stored overrides).
    snapshot: dict[str, dict[str, Any]] = {}
    classes = {cls.__name__: cls for cls in repository.kinds}
    shipped_ids: dict[str, set[str]] = {
        cls.__name__: {item.id for item in presets.get(category, ())} for category, (_, cls) in PRESET_FILES.items()
    }
    for kind, items in (
        ("Crop", registry.crops),
        ("CropVariety", registry.varieties),
        ("Source", registry.sources),
        ("SourceValue", registry.source_values),
        ("RegistryValue", registry.registry_values),
    ):
        shipped_ids[kind] = {item.id for item in items}
    stored_ids = {
        name: {r.id for r in user_repo.list(cls, include_archived=True)}
        for name, cls in ((c.__name__, c) for c in user_repo.kinds)
    }
    for kind, ids in shipped_ids.items():
        overridden = stored_ids.get(kind, set())
        snapshot[kind] = {
            record_id: to_dict(repository.get(classes[kind], record_id)) for record_id in ids - overridden
        }
    return repository, snapshot


async def async_load_global(hass: HomeAssistant) -> GlobalData:
    """Load the global store and merge the shipped presets and the offline registry into it.

    Raises one of ``STORAGE_LOAD_ERRORS`` if the stored data cannot be read.
    """
    store = create_store(hass, STORE_KEY_GLOBAL)
    user_repo = await async_load_repository(store, GLOBAL_KINDS)
    presets = await hass.async_add_executor_job(load_presets)
    registry = await hass.async_add_executor_job(load_offline_registry)
    repository, snapshot = await hass.async_add_executor_job(_merge_builtin, user_repo, presets, registry)
    return GlobalData(store=store, repository=repository, builtin_snapshot=snapshot)
