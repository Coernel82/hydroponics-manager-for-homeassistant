"""Base for the function modules A..M (spec sections 5 and 6)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from ..interfaces import Interfaces
from ..status import Result

if TYPE_CHECKING:
    from datetime import tzinfo

    from ..repository import Repository


class Stage(StrEnum):
    """Fill-order stage of a module (spec section 6)."""

    V1 = "v1"
    V2 = "v2"
    LATER = "later"


@dataclass(frozen=True, slots=True)
class ModuleInfo:
    """Static description of a module."""

    code: str
    key: str
    stage: Stage
    always_active: bool = False
    #: Names of the public operations; ``probe`` must exercise each of them.
    operations: tuple[str, ...] = ()


@dataclass(slots=True)
class ModuleContext:
    """What a module may use: the repository and the swappable interfaces. No Home Assistant objects."""

    repository: Repository | None
    interfaces: Interfaces
    #: Cross-entry data (container types, ...); None where the caller has no access to it.
    global_repository: Repository | None = None
    #: The other greenhouse entries of the household (developer decision 20: the household is shared, so its demand is
    #: compared with the plantings and harvests of all greenhouses). Empty = only ``repository``.
    household_repositories: tuple[Repository, ...] = ()
    #: Names of greenhouse entries whose data is not known (not loaded): they are named in the assumptions, never
    #: silently left out.
    household_missing: tuple[str, ...] = ()
    #: Stage Q2: the site (latitude, longitude, elevation in m) of the Home Assistant location, used where a greenhouse has no
    #: own site (``Greenhouse.latitude/longitude``); ``None`` = not known. Read at call time, never stored.
    site: tuple[float, float, float] | None = None
    #: Stage C1: the time zone of Home Assistant (the clock of the light schedules), used where a moment comes in another zone
    #: (e.g. a planned start in UTC); ``None`` = the moment's own zone is taken.
    timezone: tzinfo | None = None


class FunctionModule(ABC):
    """A function module on the core. Dummies return ``Result.not_implemented``; they never control anything."""

    info: ModuleInfo

    def __init__(self, context: ModuleContext) -> None:
        """Store the context."""
        self.context = context

    @abstractmethod
    def probe(self) -> dict[str, Result]:
        """Call every operation in ``info.operations`` with minimal neutral input and return the results.

        The interface contract test runs this on every module; a real implementation must pass it unchanged.
        """
