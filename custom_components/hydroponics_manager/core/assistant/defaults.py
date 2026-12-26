"""Developer defaults of the planting assistant (behaviour, not plant facts; labelled wherever they are used).

Each value carries its reason here and is named in the assumptions of every result that uses it. Plant facts come only
from the registry or from the user's own values (CLAUDE.md number rules).
"""

from __future__ import annotations

from ..care_defaults import DEVELOPER_DEFAULT
from ..model.crops import GrowingSystem, PropagationMethod, SystemRating

__all__ = [
    "DEVELOPER_DEFAULT",
    "OWN_STOCK_METHODS",
    "PLAN_HORIZON_DAYS",
    "PLANTS_PER_SLOT_DEFAULTS",
    "PROPAGATION_ORDER",
    "USABLE_RATINGS",
]

#: Plants per planting position where the registry has no value, by growing system (developer decision 93). Reason: a
#: tower slot is one planting pocket; the sourced tower figures (4 plants per stacked pot, UF/IFAS 2001 and SARE) count
#: per pot, not per position (developer decision 76), and one plant per pocket never overfills a position. The user
#: overrides it per wish (``AssistantWish.plants_per_slot``); a registry value of the system always wins.
PLANTS_PER_SLOT_DEFAULTS: dict[GrowingSystem, float] = {GrowingSystem.TOWER: 1.0}

#: Order in which the assistant picks a propagation method among those the registry names for the crop or variety
#: (developer decision 94). Reason: a bought plant (frigo plant, young plant) needs no raising space and starts at a
#: date the grower chooses; frigo plants first because they are cold-stored and planted when wanted, while potted green
#: strawberry plants are offered only from August (LWG, registry trait). Seed comes after the bought plants.
PROPAGATION_ORDER: tuple[PropagationMethod, ...] = (
    PropagationMethod.FRIGO_PLANT,
    PropagationMethod.YOUNG_PLANT,
    PropagationMethod.SEED,
)

#: Methods that need own mother plants (division, runners, cuttings, layering): never chosen by the assistant for a new
#: plan, only when the user sets them in the wish (developer decision 94).
OWN_STOCK_METHODS: frozenset[PropagationMethod] = frozenset(
    {PropagationMethod.DIVISION, PropagationMethod.RUNNERS, PropagationMethod.CUTTINGS, PropagationMethod.LAYERING}
)

#: Ratings of a growing system the assistant may choose, best first; ``problematic`` and ``not_suited`` are never chosen.
USABLE_RATINGS: tuple[SystemRating, ...] = (SystemRating.RECOMMENDED, SystemRating.SUITED, SystemRating.TESTED)

#: Days ahead a plan covers: each wished month once, at its next occurrence (developer decision 95). Reason: the wish
#: is a yearly habit; a longer plan would only repeat it, and a perennial's later years are steps of the same plan.
PLAN_HORIZON_DAYS = 365
