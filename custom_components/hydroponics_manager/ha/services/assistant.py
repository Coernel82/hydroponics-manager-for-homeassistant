"""Planting assistant (work package W2, stage W2-B): wishes, the proposed and the accepted plan, its steps.

Thin wrappers around ``core/assistant`` (design ``docs/ASSISTANT.md``, developer decisions 92-104). The assistant plans
across the household: every loaded greenhouse entry is passed to the core, the titles of those not loaded are named in
the assumptions. ``propose`` and ``accept`` run the planner in an executor thread (it reads the shipped container
templates once and runs the checks of module B on copies of every greenhouse) on a snapshot of the global store and the
entries taken on the event loop (stage W2-D: a write on the loop can never change the data under the planner); the
writes of ``accept`` happen on the event loop like every other write, after the core's trial run on copies, so a
refusal changes nothing. Every write
saves the global store and the entries it touched and refreshes the entities (the to-do lists derive the plan's steps).
The time zone of the plan is the one of Home Assistant.
"""

from typing import Any

import probatio as vol

from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse
from homeassistant.helpers import config_validation as cv
from homeassistant.util import dt as dt_util

from ...core.assistant import (
    accept_plan,
    active_plan,
    archive_plan,
    archive_wish,
    confirm_step,
    household_heated,
    plan_nutrients,
    plan_steps,
    proposal_fingerprint,
    propose_plan,
    save_wish,
    wish_options,
)
from ...core.approval import granted_approvals, target_coverage
from ...core.assistant.wishes import active_wishes
from ...core.errors import NotFound, ValidationFailed
from ...core.model.assistant import AssistantPlan, AssistantWish
from ...core.model.common import EvidenceLevel
from ...core.model.crops import ApprovalTargetKind, Crop, DemandUnit, GrowingSystem, PropagationMethod
from ...core.model.household import Demand, DemandOrigin, Household
from ...core.repository import Repository
from ...core.serde import to_dict
from .common import (
    _DATETIME,
    _FLOAT,
    _MONTH_LIST,
    _NAME,
    _POSITIVE,
    ATTR_AMOUNT,
    ATTR_AT,
    ATTR_CROP,
    ATTR_EVIDENCE_LEVEL,
    ATTR_FINGERPRINT,
    ATTR_GROWING_SYSTEM,
    ATTR_MONTHS,
    ATTR_ORIGIN,
    ATTR_PERSON_COUNT,
    ATTR_PLAN_ID,
    ATTR_PLANT_COUNT,
    ATTR_PLANTS_PER_SLOT,
    ATTR_PROPAGATION,
    ATTR_STEP_KEY,
    ATTR_UNIT,
    ATTR_VARIETY,
    ATTR_WISH_ID,
    _commit_household,
    _crop_names,
    _global,
    _household_entries,
    _ref_row,
    _resolve,
    _service_error,
    _site,
    _variety_id,
    async_climate_context,
    climate_meta,
)
from ...core.texts import note

ASSISTANT_WISH_OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        # Omitted: the persons of the household (none stored: the suggestion per household stays unknown).
        vol.Optional(ATTR_PERSON_COUNT): vol.All(_FLOAT, vol.Range(min=0)),
    }
)

SAVE_ASSISTANT_WISH_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_CROP): _NAME,
        vol.Required(ATTR_MONTHS): _MONTH_LIST,
        vol.Required(ATTR_AMOUNT): vol.All(_FLOAT, vol.Range(min=0)),
        vol.Optional(ATTR_UNIT, default=DemandUnit.KG.value): vol.In([u.value for u in DemandUnit]),
        # A taken-over suggestion is a rule of thumb with the evidence of its source; without it the amount is the user's.
        vol.Optional(ATTR_ORIGIN): vol.In([o.value for o in DemandOrigin]),
        vol.Optional(ATTR_EVIDENCE_LEVEL): vol.In([e.value for e in EvidenceLevel]),
        # Own choices; each wins over the assistant's choice.
        vol.Optional(ATTR_VARIETY): _NAME,
        vol.Optional(ATTR_GROWING_SYSTEM): vol.In([g.value for g in GrowingSystem]),
        vol.Optional(ATTR_PROPAGATION): vol.In([p.value for p in PropagationMethod]),
        vol.Optional(ATTR_PLANTS_PER_SLOT): _POSITIVE,
        vol.Optional(ATTR_PLANT_COUNT): vol.All(vol.Coerce(int), vol.Range(min=1)),
    }
)

ARCHIVE_ASSISTANT_WISH_SCHEMA = vol.Schema({vol.Required(ATTR_WISH_ID): cv.string})

PROPOSE_ASSISTANT_PLAN_SCHEMA = vol.Schema({})

#: ``fingerprint``: the one of the proposal the user saw (``propose_assistant_plan``); omitted: accepted unseen.
ACCEPT_ASSISTANT_PLAN_SCHEMA = vol.Schema({vol.Optional(ATTR_FINGERPRINT): cv.string})

#: ``plan_id`` omitted: the active plan.
ARCHIVE_ASSISTANT_PLAN_SCHEMA = vol.Schema({vol.Optional(ATTR_PLAN_ID): cv.string})

ASSISTANT_PLAN_STEPS_SCHEMA = vol.Schema({vol.Optional(ATTR_PLAN_ID): cv.string})

CONFIRM_ASSISTANT_STEP_SCHEMA = vol.Schema(
    {
        vol.Optional(ATTR_PLAN_ID): cv.string,
        vol.Required(ATTR_STEP_KEY): cv.string,
        # When it was done (never in the future). Omitted: a start step at the planned start, any other step at its due
        # day if that has come, else now.
        vol.Optional(ATTR_AT): _DATETIME,
    }
)


def _crop_label(glob: Repository, crop_id: str) -> dict[str, Any]:
    try:
        crop = glob.get(Crop, crop_id)
    except NotFound:
        return {"crop_id": crop_id, "crop_name": None, "common_names_de": []}
    return {"crop_id": crop.id, "crop_name": crop.name, "common_names_de": list(crop.common_names_de)}  # type: ignore[attr-defined]


def _wish_row(glob: Repository, wish: AssistantWish) -> dict[str, Any]:
    """A wish with the quantity and months of its demand (``None`` where the demand is gone)."""
    try:
        demand = glob.get(Demand, wish.demand_id)
    except NotFound:
        demand = None
    found = isinstance(demand, Demand)
    return {
        "wish_id": wish.id, **_crop_label(glob, wish.crop_id), "demand_id": wish.demand_id,
        "months": list(demand.months) if found else None,  # type: ignore[union-attr]
        "amount_per_person_per_week": demand.amount_per_person_per_week if found else None,  # type: ignore[union-attr]
        "unit": demand.unit.value if found else None,  # type: ignore[union-attr]
        "origin": demand.origin.value if found and demand.origin is not None else None,  # type: ignore[union-attr]
        "evidence_level": demand.evidence_level.value if found else None,  # type: ignore[union-attr]
        "variety_id": wish.variety_id,
        "growing_system": wish.growing_system.value if wish.growing_system is not None else None,
        "propagation": wish.propagation.value if wish.propagation is not None else None,
        "plants_per_slot": wish.plants_per_slot, "plant_count": wish.plant_count,
    }  # fmt: skip


def _plan_row(plan: AssistantPlan) -> dict[str, Any]:
    row = to_dict(plan)
    row["plan_id"] = plan.id
    return row


def _plan_id(glob: Repository, call: ServiceCall) -> str:
    """The plan the call names, else the active plan; a translated error when there is none."""
    if ATTR_PLAN_ID in call.data:
        return str(call.data[ATTR_PLAN_ID])
    plan = active_plan(glob)
    if plan is None:
        raise _service_error("assistant_no_plan")
    return plan.id


def _persons(glob: Repository, given: float | None) -> tuple[float | None, str | None]:
    if given is not None:
        return given, "input"
    households = [h for h in glob.list(Household) if isinstance(h, Household)]
    if len(households) == 1 and households[0].effective_persons() is not None:
        return households[0].effective_persons(), "household"
    return None, None


async def _async_assistant_wish_options(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """What the assistant offers for a crop before it is wished: the selectable months with their basis, the sourced
    demand suggestion (per capita and portion), the assistant's growing system and variety, and the current wish of the
    crop if there is one. "Heated" is any heated greenhouse of the household. Read-only."""
    glob = _global(hass).repository
    crop = _resolve(glob, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    entries, missing = _household_entries(hass)
    heated = household_heated(entries)
    persons, persons_from = _persons(glob, call.data.get(ATTR_PERSON_COUNT))
    result = wish_options(glob, crop.id, persons, heated)
    value = result.value
    suggestion = value.suggestion if value is not None else None
    wish = next((w for w in active_wishes(glob) if w.crop_id == crop.id), None)
    assumptions = list(result.assumptions)
    if missing:
        assumptions.append(note("assistant.greenhouses_not_loaded_not_checked_heating", names=", ".join(missing)))
    return {
        "status": result.status.value, **_crop_label(glob, crop.id), "persons": persons, "persons_from": persons_from,
        "heated": heated,
        "months": to_dict(value.months) if value is not None else None,
        "suggestion": None if suggestion is None else {
            "kg_per_person_week": suggestion.kg_per_person_week, "kg_per_week": suggestion.kg_per_week,
            "per_capita": _ref_row(suggestion.per_capita), "portion_kg": suggestion.portion_kg,
            "portion": _ref_row(suggestion.portion), "harvest_months": list(suggestion.harvest_months),
            "harvest_months_source": _ref_row(suggestion.harvest_months_origin),
        },
        "system": to_dict(value.system) if value is not None else None,
        "variety": to_dict(value.variety) if value is not None else None,
        "wish": _wish_row(glob, wish) if wish is not None else None,
        "assumptions": assumptions, "causes": list(result.causes),
    }  # fmt: skip


async def _async_save_assistant_wish(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Create or replace the wish of a crop (one per crop) with its demand; the months must be selectable."""
    global_data = _global(hass)
    glob = global_data.repository
    crop = _resolve(glob, Crop, call.data[ATTR_CROP], id_prefixes=("crop:",), names=_crop_names)
    entries, _missing = _household_entries(hass)
    wish = save_wish(
        glob, crop.id, tuple(call.data[ATTR_MONTHS]), call.data[ATTR_AMOUNT],
        heated=household_heated(entries),
        unit=DemandUnit(call.data[ATTR_UNIT]),
        origin=DemandOrigin(call.data[ATTR_ORIGIN]) if ATTR_ORIGIN in call.data else None,
        evidence_level=EvidenceLevel(call.data.get(ATTR_EVIDENCE_LEVEL, EvidenceLevel.UNSET.value)),
        variety_id=_variety_id(hass, crop, call.data.get(ATTR_VARIETY)),
        growing_system=GrowingSystem(call.data[ATTR_GROWING_SYSTEM]) if ATTR_GROWING_SYSTEM in call.data else None,
        propagation=PropagationMethod(call.data[ATTR_PROPAGATION]) if ATTR_PROPAGATION in call.data else None,
        plants_per_slot=call.data.get(ATTR_PLANTS_PER_SLOT),
        plant_count=call.data.get(ATTR_PLANT_COUNT),
    )  # fmt: skip
    _commit_household(hass, ())
    return {"wish_id": wish.id, "demand_id": wish.demand_id, "wish": _wish_row(glob, wish)}


async def _async_archive_assistant_wish(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Archive a wish and its demand (never deleted). An accepted plan keeps its plantings."""
    glob = _global(hass).repository
    wish = archive_wish(glob, call.data[ATTR_WISH_ID])
    _commit_household(hass, ())
    return {"wish_id": wish.id, "demand_id": wish.demand_id}


async def _async_propose(hass: HomeAssistant) -> tuple[Any, dict[str, Repository], Any, Any]:
    """The proposal for the active wishes (``Result``), computed in an executor thread; stores nothing.

    Stage W3-F2: the climate context (outside temperatures, the greenhouses' H and heating) is gathered on the loop as
    plain, immutable data and handed to the planner with the snapshot.
    """
    climate = await async_climate_context(hass)
    glob = _global(hass).repository
    entries, missing = _household_entries(hass)
    zone = (await _site(hass, None))[3]
    now = dt_util.utcnow()
    # A snapshot taken here, on the loop (the stored form is a new tree of plain values): the planner in the executor
    # never reads data a service writes meanwhile. The stores are rebuilt from it in the executor.
    snapshot = ((glob.to_document(), glob.kinds), {eid: (repo.to_document(), repo.kinds) for eid, repo in entries.items()})
    result = await hass.async_add_executor_job(_propose_snapshot, snapshot, now, zone, missing, climate)
    return result, entries, now, climate


def _propose_snapshot(snapshot: tuple, now: Any, zone: Any, missing: tuple[str, ...], climate: Any = None) -> Any:
    """``propose_plan`` on stores rebuilt from a snapshot (runs in the executor)."""
    (glob_doc, glob_kinds), entry_docs = snapshot
    glob = Repository.from_document(glob_doc, glob_kinds)
    entries = {eid: Repository.from_document(doc, kinds) for eid, (doc, kinds) in entry_docs.items()}
    return propose_plan(glob, entries, now, zone, missing, climate)


def _steps_snapshot(snapshot: tuple, plan_id: str, now: Any, zone: Any, climate: Any) -> Any:
    """``plan_steps`` on stores rebuilt from a snapshot (runs in the executor)."""
    (glob_doc, glob_kinds), entry_docs = snapshot
    glob = Repository.from_document(glob_doc, glob_kinds)
    entries = {eid: Repository.from_document(doc, kinds) for eid, (doc, kinds) in entry_docs.items()}
    return plan_steps(glob, entries, plan_id, now, zone, climate)


def _with_nutrient_coverage(rows: list[dict[str, Any]], entries: dict[str, Repository]) -> list[dict[str, Any]]:
    """Stage A1: the pH/EC range of a circuit of the plan is approved or a proposal (``control_approval`` per row).

    The crops of a plan are not standing yet, so their phase is not known: only an approval of the circuit for the whole crop
    (no phase) covers one (``core/approval.target_coverage``). A row without a circuit is a proposal.
    """
    for row in rows:
        repo = entries.get(row.get("entry_id") or "")
        approvals = granted_approvals(repo) if repo is not None else []
        crops = [(c.get("crop_id") or "", None) for c in row.get("crops") or []]
        row["control_approval"] = target_coverage(approvals, ApprovalTargetKind.CIRCUIT, row.get("circuit_id"), crops).as_dict()
    return rows


async def _async_propose_assistant_plan(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The plan the assistant proposes for the active wishes: choices with origin and reasons, sets, bookings,
    shortfall, coverage per crop and month, unknowns and hints. Read-only (stores nothing)."""
    result, entries, _now, climate = await _async_propose(hass)
    value = to_dict(result.value)
    if isinstance(value, dict) and isinstance(value.get("nutrients"), list):
        _with_nutrient_coverage(value["nutrients"], entries)
    return {
        "status": result.status.value, "value": value, "assumptions": list(result.assumptions),
        "causes": list(result.causes), "active_plan_id": getattr(active_plan(_global(hass).repository), "id", None),
        "fingerprint": proposal_fingerprint(result.value) if result.value is not None else None,
        "climate": climate_meta(hass, climate),
    }  # fmt: skip


async def _async_accept_assistant_plan(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Propose the plan again now and store it: the plan (global) and a planned planting per booked slot.

    Refused while another plan is active (``assistant_plan_active``: archive it first), when nothing can be planned
    (``assistant_no_proposal``) and when ``fingerprint`` is given and the proposal computed now differs from the one the
    user saw (``assistant_proposal_changed``: review the new proposal). An overlap that appeared meanwhile is refused by
    the core's trial run on copies; nothing is changed on a refusal.
    """
    glob = _global(hass).repository
    current = active_plan(glob)
    if current is not None:  # checked before the planner runs (the core checks it again)
        raise ValidationFailed("assistant_plan_active", plan=current.name or current.id)
    result, entries, now, _climate = await _async_propose(hass)
    proposal = result.value
    if proposal is None:
        raise _service_error("assistant_no_proposal", detail="; ".join(result.causes) or "-")
    if ATTR_FINGERPRINT in call.data and call.data[ATTR_FINGERPRINT] != proposal_fingerprint(proposal):
        raise _service_error("assistant_proposal_changed")
    plan = accept_plan(glob, entries, proposal, now)
    bookings = [b for i in plan.items for s in i.sets for b in s.bookings]
    _commit_household(hass, (b.entry_id for b in bookings if b.planting_id is not None))
    return {
        "plan_id": plan.id, "plan": _plan_row(plan),
        "planting_ids": [b.planting_id for b in bookings if b.planting_id is not None],
        "pending": sum(1 for b in bookings if b.planting_id is None),
        "shortfalls": to_dict(proposal.shortfalls), "hints": list(proposal.hints), "assumptions": list(result.assumptions),
    }  # fmt: skip


async def _async_archive_assistant_plan(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Archive the plan (never deleted) and cancel its plantings that have not started; started ones stay."""
    glob = _global(hass).repository
    plan_id = _plan_id(glob, call)
    entries, missing = _household_entries(hass)
    plan = glob.get(AssistantPlan, plan_id)
    if plan.archived:
        raise NotFound("not_found", kind="AssistantPlan", id=plan_id)
    cancelled = archive_plan(glob, entries, plan_id)
    _commit_household(hass, (b.entry_id for i in plan.items for s in i.sets for b in s.bookings))  # type: ignore[attr-defined]
    return {"plan_id": plan_id, "cancelled_planting_ids": cancelled, "entries_not_loaded": list(missing)}


async def _async_assistant_plan_steps(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """The active wishes, the plan (the active one unless ``plan_id`` names another, ``None`` without one), its dated
    steps with status (done, due, open, waiting, finished, cancelled) and the nutrient solution per circuit of its
    slots (stage W2-D). Read-only."""
    glob = _global(hass).repository
    wishes = [_wish_row(glob, w) for w in active_wishes(glob)]
    plan: AssistantPlan | None
    if ATTR_PLAN_ID in call.data:
        found = glob.get(AssistantPlan, call.data[ATTR_PLAN_ID])
        plan = found if isinstance(found, AssistantPlan) else None
    else:
        plan = active_plan(glob)
    if plan is None:
        return {
            "wishes": wishes, "plan": None, "status": "unknown", "steps": [], "nutrients": [], "assumptions": [],
            "causes": [note("assistant.no_plan")],
        }  # fmt: skip
    entries, missing = _household_entries(hass)
    zone = (await _site(hass, None))[3]
    now = dt_util.utcnow()
    climate = await async_climate_context(hass)  # stage W3-F2: warnings on start steps whose date is too cold
    # stage W3-F3: the hourly model costs time; the steps are computed in the executor on a snapshot (as the proposal)
    snapshot = ((glob.to_document(), glob.kinds), {eid: (repo.to_document(), repo.kinds) for eid, repo in entries.items()})
    result = await hass.async_add_executor_job(_steps_snapshot, snapshot, plan.id, now, zone, climate)
    nutrients = plan_nutrients(glob, entries, plan.id, now, zone)
    assumptions = [*result.assumptions, *nutrients.assumptions]
    if missing:
        assumptions.append(note("assistant.greenhouses_not_loaded_plantings_not_shown", names=", ".join(missing)))
    return {
        "wishes": wishes, "plan": _plan_row(plan), "status": result.status.value, "steps": to_dict(result.value or ()),
        "nutrients": _with_nutrient_coverage(list(to_dict(nutrients.value or ())), entries), "assumptions": assumptions,
        "causes": list(result.causes),
        "climate": climate_meta(hass, climate),
    }  # fmt: skip


async def _async_confirm_assistant_step(hass: HomeAssistant, call: ServiceCall) -> ServiceResponse:
    """Confirm a step as done, also back-dated (``at``, never in the future).

    The start step confirms the start of every planting of its set (like ``confirm_planting_start``; default the
    planned start) and the later steps move with it; any other step is recorded as done (default its due day if that
    has come, else now). A harvest step records no amount (``record_harvest`` does).
    """
    glob = _global(hass).repository
    plan_id = _plan_id(glob, call)
    entries, _missing = _household_entries(hass)
    zone = (await _site(hass, None))[3]
    now = dt_util.utcnow()
    done = confirm_step(glob, entries, plan_id, call.data[ATTR_STEP_KEY], now, call.data.get(ATTR_AT), zone)
    plan = glob.get(AssistantPlan, plan_id)
    _commit_household(hass, (b.entry_id for i in plan.items for s in i.sets for b in s.bookings))  # type: ignore[attr-defined]
    steps = plan_steps(glob, entries, plan_id, now, zone).value or ()
    step = next((s for s in steps if s.key == done.step_key), None)
    return {
        "step_key": done.step_key, "done_at": done.done_at.isoformat(), "planting_ids": list(done.planting_ids),
        "step": to_dict(step),
    }  # fmt: skip
