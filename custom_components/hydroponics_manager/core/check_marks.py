"""The marks of the register checker, kept beside the source values (stage B2, pure, no Home Assistant).

``check_registry`` (``ha/services/registry_check.py``) runs the checker (``core/registry/checker.py``) and stores what it computed
per source value in one global record (``RegistryCheckMarks``, keyed by source value id) with the register version and the time
of the check. Why beside and not on the source values: see the docstring of ``RegistryCheckMarks``. The library lists the
computed marks next to the stored ones (``crop_details``); marks of an older register version are said to be stale.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime

from .errors import NotFound
from .model.crops import RegistryCheckMarks, RegistryValue
from .registry.checker import CheckReport
from .registry.versions import version_key
from .repository import Repository

__all__ = ["CHECK_MARKS_ID", "check_marks_of", "loaded_version", "marks_row", "record_check_marks"]

#: Id of the one record (per household).
CHECK_MARKS_ID = "registry_check_marks"


def loaded_version(repo: Repository) -> str:
    """The register version that is loaded: the newest ``registry_version`` of the active registry values ("" = none)."""
    versions = sorted(
        {v.registry_version for v in repo.list(RegistryValue) if isinstance(v, RegistryValue) and v.registry_version}, key=version_key
    )
    return versions[-1] if versions else ""


def check_marks_of(repo: Repository) -> RegistryCheckMarks | None:
    """The stored marks of the last check, or ``None`` before the first check."""
    try:
        found = repo.get(RegistryCheckMarks, CHECK_MARKS_ID)
    except NotFound:
        return None
    return found if isinstance(found, RegistryCheckMarks) and not found.archived else None


def record_check_marks(repo: Repository, report: CheckReport, version: str, at: datetime) -> RegistryCheckMarks:
    """Store the computed marks of ``report`` (replacing those of the previous check) and return the record."""
    marks = {f.value_id: tuple(sorted(m.value for m in f.marks)) for f in report.findings if f.marks}
    existing = check_marks_of(repo)
    if existing is None:
        record = RegistryCheckMarks(id=CHECK_MARKS_ID, name="register check marks", registry_version=version, checked_at=at, marks=marks)
        repo.add(record)
        return record
    record = dataclasses.replace(existing, registry_version=version, checked_at=at, marks=marks)
    repo.update(record)
    return record


def marks_row(record: RegistryCheckMarks | None, current_version: str) -> dict[str, object]:
    """What a view shows of the last check: when, which register version and whether that is the loaded one."""
    if record is None:
        return {"checked_at": None, "registry_version": None, "current": False}
    return {
        "checked_at": record.checked_at.isoformat() if record.checked_at else None,
        "registry_version": record.registry_version or None,
        "current": record.registry_version == current_version,
    }
