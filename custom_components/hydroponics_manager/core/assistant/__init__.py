"""Planting assistant (work package W2, stage W2-A): wishes -> plan -> steps. Pure, no Home Assistant.

Design: ``docs/ASSISTANT.md``; developer decisions 92-103 in ``docs/BACKLOG.md``. The Home Assistant layer (stage W2-B)
wraps these functions as services:

- ``wish_options`` / ``save_wish`` / ``archive_wish`` (``wishes.py``): what a crop offers, store a wish with its demand.
- ``propose_plan`` (``planner.py``): the proposed plan for the active wishes; stores nothing.
- ``accept_plan`` / ``archive_plan`` / ``book_pending`` (``store.py``): store a plan and its planned plantings.
- ``plan_steps`` / ``confirm_step`` (``steps.py``): the dated steps and their confirmation (back-dated).
- ``plan_nutrients`` (``steps.py``, ``nutrient.py``, stage W2-D): the nutrient solution per circuit of a plan.
"""

from __future__ import annotations

from .planner import PlanProposal, proposal_fingerprint, propose_plan
from .nutrient import CircuitNutrient
from .steps import PlanStep, confirm_step, plan_nutrients, plan_steps
from .store import accept_plan, active_plan, archive_plan, book_pending
from .wishes import WishOptions, archive_wish, household_heated, save_wish, wish_options

__all__ = [
    "CircuitNutrient",
    "PlanProposal",
    "PlanStep",
    "WishOptions",
    "accept_plan",
    "active_plan",
    "archive_plan",
    "archive_wish",
    "book_pending",
    "confirm_step",
    "household_heated",
    "plan_nutrients",
    "plan_steps",
    "proposal_fingerprint",
    "propose_plan",
    "save_wish",
    "wish_options",
]
