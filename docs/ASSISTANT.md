# Planting assistant (work package W2)

The owner's wish (BACKLOG, "Anbau-Assistent"): the user says *"Ich mag gerne Erdbeeren, Tomaten, Gurken und
Schnittlauch."* The software answers with a plan and step-by-step instructions, and says per crop and month whether the
demand is covered. Wishes instead of data entry, a plan instead of forms, steps instead of a calendar.

Stage W2-A (this document, core only): design and pure planner in `core/assistant/`. Later stages: W2-B services,
to-do list and scheduler; W2-C panel; W2-E navigation; W2-D nutrient solution per circuit, "planted" and final review
(deploy follows). Developer decisions 92-108 in `docs/BACKLOG.md`.

## Data flow

```
wish (crop, months, amount)          -> AssistantWish + Demand            (stored, global)
   | propose_plan                       choices, sets, bookings, coverage (derived, not stored)
   v
proposal                              -> accept_plan
   |                                     AssistantPlan (global) + planned Plantings/Occupancies (entries)
   v
steps (plan_steps, derived)           -> confirm_step (back-dated)
                                         start step = confirm_start (D1); other steps = AssistantStepDone
```

Variants considered (stage W2 plan: three variants, rated, merged):

1. *Everything derived on the fly* from wishes: no plan record. Rejected: the plan would change under the user whenever
   registry values, the facility or the date change; booked slots could not be held.
2. *Plantings only*: accepting writes plantings and nothing else. Rejected: buy and raising steps, pending slots and
   the chosen variety/system/propagation would be lost; steps of later sets cannot be shown before their planting exists.
3. *Wishes and the accepted plan as records, steps derived* (chosen): the user's statements (wishes, the accepted
   plan, confirmed steps) are records, archived never deleted; everything else (dates, care rounds, status) is derived
   deterministically from them, the plantings and the crop data. Taken from 2: the plan's sets *are* planned plantings,
   so the forecast, gaps, rotation and to-do list of the existing modules see them without new code.

## Records (`core/model/assistant.py`, global store, no schema bump)

| Record | Fields | Notes |
|---|---|---|
| `AssistantWish` | crop, demand id, own choices: variety, growing system, propagation, plants per slot, plant count | One active wish per crop. The quantity and months live in its `Demand` (so module B/I count it). |
| `AssistantPlan` | accepted at, start day, registry version, items | One active plan per household. Archived (never deleted) when replaced. History kind. |
| `PlanItem` (nested) | wish, crop, variety, growing system, propagation, plants per slot, perennial, support, sets | What was accepted. |
| `PlanSet` (nested) | index, start in the slot and start kind, sowing outside, first harvest, end, plant count, bookings | One sowing or planting; several sets = succession. |
| `SlotBooking` (nested) | entry, slot, plants, planting id | `planting_id` `None` = pending (slot still held by a planting that ends by plan). |
| `AssistantStepDone` | plan, step key, done at (back-dated), recorded at | One record per confirmation; recurring steps get one per round. History kind. |

Also new: `ContainerType.growing_system` (tower, bucket, ...); the shipped templates `preset:tower` and `preset:bucket`
carry it; a completed template stored by 0.1.35 (without the field) keeps the system of its template.

Data format: new kinds and one new field with a default; `SCHEMA_VERSION` stays 1. A version before W2-A keeps the new
kinds as unknown records and writes them back unchanged (tested), and ignores the new container field.

## Inputs

- **Crops** picked from the registry by German name (`Crop.common_names_de`), one wish per crop.
- **Months**: only selectable months (`choose.selectable_months`, the rules of the P1 demand form): every month in a
  heated greenhouse (decision 34, any heated greenhouse of the household), else the harvest months of protected
  cultivation (own or registry value), else every month with the basis `unknown` ("harvest time unknown").
- **Amount** per person and week: the sourced per-capita suggestion (`demand.demand_suggestions`, BMEL) taken over as a
  rule of thumb, or the portion calculator (`demand.portion_demand`, registry portion x portions per week), or an own
  value. Persons come from the household (periods with other person counts count per day, module I rules).
- **Own choices** (optional, win over the assistant): variety, growing system, propagation, plants per slot, plant count.

## Choices (`core/assistant/choose.py`)

- **Growing system** (decision 97): own, else the best registry statement for the crop as a whole: rating (recommended,
  suited, tested), unscoped before scoped ("cherry tomatoes" cannot be checked for a variety), for every variety before
  growth-form limited, then name. `problematic`/`not_suited` never. None stated (chives) -> unknown.
  Result for the scenario: strawberry tower (UF/IFAS), tomato bucket (OSU, indeterminate), cucumber bucket (OSU),
  chives unknown.
- **Variety** (decision 96): own, else among the active varieties not advised against: fit to the system (best rating of
  a statement that holds for the variety), repeat flowering (day-neutral/everbearing) first, yield known, soilless
  suitability, number of variety-list recommendations, name. Scenario: strawberry 'Hademar' (everbearing, recommended,
  yield known), tomato 'Blitz' (indeterminate: the bucket statement), cucumber 'Katrina' (recommended, two lists),
  chives 'Dolores'.
- **Propagation** (decision 94): own, else frigo plant, young plant, seed (developer default order) among the methods the
  registry names; division, runners, cuttings and layering need own mother plants and are only taken from the wish.
  None named -> unknown; the dates then count from sowing because the registry's durations do (named).
- **Plants per slot** (decision 93): own, else the registry value of the system (bucket 2 for tomato and cucumber),
  else the developer default "tower: 1 per pocket", else unknown.
- **Support, pollination, perennial**: from the traits that hold for the variety.

## Planning (`core/assistant/planner.py`, `propose_plan`)

- **Horizon** (decision 95): 365 days from today; each wished month once.
- **Start kind**: bought or own-stock plants start by transplanting into the slot; seed with a known propagation phase is
  sown outside the slots (raising) and planted out; seed without one is sown in the slot (the slot is booked from
  sowing; the transplant date is unknown and named).
- **Sets and plant counts** (decision 98): a set stands for the succession interval (registry) or, without one, for the
  harvest duration. The first set's first harvest is the first wished day that can still be reached; the next set
  starts where the previous one stops standing. Plants per set: harvest spread over the harvest duration (the
  forecast model of module B) -> `ceil(peak daily shortfall x days the set stands for / yield per plant)`; one harvest
  per set -> `ceil(shortfall of the interval / yield per plant)`. Existing plantings of the household reduce the
  shortfall. No yield and no own plant count -> unknown; no harvest duration and no succession interval -> one set,
  named.
- **Dates**: `planting_plan.derive_planned_dates` backwards: start = first harvest - days from the start to the first
  harvest (rounded to whole days). A perennial's stay ends after its productive years (registry), else stays open.
- **Booking** (decision 101): slots of the containers of the chosen system, across the household's greenhouses, tried
  on scratch copies with module B `check_planting` (overlap, growth space, pH/EC tank check); each booking is stored in
  the copy as a planned planting, so later sets and crops see it. Open occupancies of plantings with a planned end are
  closed at that end in the copy only: such a slot can be booked `pending`. A slot the plan already booked for an
  earlier set is booked `pending` for a later set too (stage W2-C, decision 105): the accepted booking holds it with an
  open occupancy until the user ends that planting. Slots of a spot the crop already uses and without tank conflict
  come first.
- **Shortfall**: missing slots per system (peak over the sets of an item, summed over items) and, where every container
  type of that system has the same known slot count, missing containers ("Du brauchst noch 4 Eimer").
- **Coverage** (decision 103): per crop and month demand, existing expected harvest and the plan's expected harvest
  (module B forecast items before and after the bookings); `covered` = (existing + plan) / demand, capped at 1;
  unknown where the plan's yield is unknown. Unbooked plants count nothing (the shortfall shows as a gap).
- **Hints**: pollination needs that exclude each other (cucumber "avoid" next to bumblebee crops), tank conflicts.
- **Nutrient solution** (stage W2-D, decision 107, `core/assistant/nutrient.py`): `PlanProposal.nutrients`, see below.
- **Not checked** (named in the assumptions): light (DLI), raising space outside the slots.

## Nutrient solution per circuit (stage W2-D, decision 107)

`circuit_nutrients` groups the bookings by the circuit of the slot's spot (per greenhouse entry; spots without a circuit
form a group "no circuit", sets without a slot a group "not booked") and gives per group (`CircuitNutrient`):

- per crop (and variety; plan or existing planting of the household that stands there within the next 365 days):
  the registry pH and EC ranges with their registry values, scope and sources (name, URL, evidence), the same selection
  as the tank check of module B (`registry_ranges`, decision 3: variety, phase, hydroponics); phase ranges where the
  registry has phase values; quantities without a registry range (`unknown`) and those for which source values exist
  that the registry has not chosen (`unpicked`);
- the combined range per quantity (`CombinedRange`): the intersection of the known ranges. `ok` (all known),
  `partial` (some crops unknown: the range of the others, the unknown ones named), `unknown`, `no_overlap` (two crops
  that stand there at the same time have ranges that do not overlap: separate circuits, both named) and
  `no_overlap_sequential` (they never stand there together: change the solution between them);
- the user's own recipes of the circuit (general or for one of its crops): `fits` true/false by their targets, `None`
  without targets; without a usable recipe `recipe_unknown` and the names of the user's fertilizers (the registry has no
  fertilizer values, nothing is suggested from it);
- the tank change interval (circuit setting, else module D's labelled developer default of 21 days), the last recorded
  tank change, `running` (the circuit feeds plantings or has a recorded tank change) and the first start of the plan's
  sets there.

Nothing is stored: the proposal derives it from its bookings, `plan_nutrients` from the accepted plan (the plan's own
plantings are not counted as existing ones). The tank change itself stays with module D's reminder (decision 104: no
second stream of steps).

## Steps (`core/assistant/steps.py`, decision 100)

Per set, key `<wish id>/<set>/<kind>[/<rule>]`: `buy` (frigo plant, young plant or seed; due on the day it is needed,
no invented lead time), `sow` (raising, outside the slots), start (`plant` or `sow` in the slot), `support`, `care` (one
per care rule that holds for the variety's growth form; recurring at own, sourced or developer-default interval from
the start in the slot; one-off rules without a date, their text says when), `harvest` (care rule `harvest` from the
first harvest, recurring), `renew` (a perennial at the end of its productive years). A seedling sown in the slot without
a planting-out date has no known start of care: those steps stay undated and say so. Per circuit with booked slots
(stage W2-D): `nutrient` with the key of the earliest set there (`<wish id>/<set>/nutrient/<circuit id>`, or
`.../nutrient/none-<entry id>` for spots without a circuit), `detail` `prepare` (or `check` when the circuit already
runs), `entry_id` and `circuit_id`; due at the first start there that does not wait for its slot, done when confirmed
or with the first confirmed start there (like buying), waiting while every start there waits, listed before the start
of the same day. Confirming it writes an `AssistantStepDone` only (no tank change is recorded for the user).

Status: `done`, `due`, `open`, `waiting` (slot still held), `finished` (recurring after the set's end), `cancelled`.
Dates follow the plantings' planned dates, so a confirmed (late or back-dated) start moves every later step.
`buy`/`sow` before a confirmed start count as done with it.

`confirm_step(at=...)`: the start step confirms the start of every planting of the set (`confirm_start`, back-dated,
default the planned start); a pending booking is created first if its slot is free (`assistant_slot_not_free`
otherwise). Other steps write an `AssistantStepDone` (default: the due date if it has come, else now; never in the
future); a recurring step is due again one interval after it was done. Each write runs on copies first.

## API for stage W2-B (all pure, `core/assistant/__init__.py`)

| Function | Inputs | Output |
|---|---|---|
| `wish_options(glob, crop_id, persons, heated)` | crop, persons, heated | `Result[WishOptions]`: months with basis, suggestion (per-capita, portion, harvest months with sources), system and variety choice |
| `household_heated(entries)` | loaded entries | bool |
| `save_wish(glob, crop_id, months, amount, *, heated, unit, origin, evidence_level, variety_id, growing_system, propagation, plants_per_slot, plant_count)` | the wish | `AssistantWish` (and its `Demand`); refusals `assistant_months_required`, `assistant_month_not_selectable`, `variety_of_other_crop`, `month_out_of_range` |
| `archive_wish(glob, wish_id)` | wish | archived wish and demand |
| `propose_plan(glob, entries, now, tz, missing)` | global repo, `{entry id: repo}`, now, site zone, names of entries not loaded | `Result[PlanProposal]`: items (choices with origin and reasons, sets, bookings, shortfall, coverage, unknowns, assumptions), shortfalls, hints |
| `accept_plan(glob, entries, proposal, now)` | a proposal (W2-B: propose and accept in one call) | `AssistantPlan`; refusals `assistant_plan_active`, `assistant_entry_not_loaded`, `occupancy_overlap` |
| `archive_plan(glob, entries, plan_id)` | plan | ids of the cancelled (not started) plantings |
| `book_pending(glob, entries, plan_id, only_set)` | plan | new planting ids (W2-B: call on each daily run) |
| `active_plan(glob)` | - | the active plan or `None` |
| `plan_steps(glob, entries, plan_id, now, tz)` | plan | `Result[tuple[PlanStep, ...]]` ordered by date |
| `plan_nutrients(glob, entries, plan_id, now, tz)` | plan | `Result[tuple[CircuitNutrient, ...]]` (stage W2-D) |
| `confirm_step(glob, entries, plan_id, step_key, now, at, tz)` | step, optional back-dated time | `StepConfirmation`; refusals `assistant_step_done`, `assistant_step_cancelled`, `assistant_slot_not_free`, `event_in_future`, `occupancy_overlap` (an earlier start meets the previous planting) |

Unknown codes in `ItemProposal.unknowns` (to translate in W2-C): `growing_system_unknown`, `variety_unknown`,
`propagation_unknown`, `propagation_own_stock_only`, `transplant_date_unknown`, `first_harvest_unknown`, `yield_unknown`,
`harvest_duration_unknown`, `plants_per_slot_unknown:<system>`, `no_demand_in_horizon`, `too_late:<day>`.
Reason codes of choices: `rating:<r>`, `scope:<text>`, `growth_forms:<f>`, `fits:<system>:<rating>`,
`flowering_type:<t>`, `yield_known`/`yield_unknown`, `hydroponic_suitability:<s>`, `recommendations:<n>`,
`growth_form:<f>`, `order:developer default`, `not_rated`. Hints: `pollination_conflict:<crop>:<crop>`,
`tank_conflict:<planting>:<ph|ec>`.

## Scenario result (offline-5, household of 3, wish months strawberry 5-9, tomato and cucumber 6-9, chives 4-10)

| Crop | Variety | Container | Plants | Start | Unknown (named) |
|---|---|---|---|---|---|
| Strawberry | 'Hademar' (everbearing) | tower, 1 per slot (developer default) | 4 | buy frigo plants, plant 27 Feb 2027, harvest from 1 May every 3.5 days, renew Feb 2029 | - |
| Tomato | 'Blitz' (indeterminate), trellis | bucket, 2 per bucket | 7 = 4 buckets | sow in the bucket 16 Jan 2027, harvest from 1 Jun | propagation, transplant date (so care undated) |
| Cucumber | 'Katrina', trellis | bucket, 2 per bucket | unknown (no yield) | sow 23 Apr, plant 13 May, harvest from 1 Jun | yield, harvest duration |
| Chives | 'Dolores' | unknown (no source) | unknown | young plants 1 Apr 2027, divide 2029 | system, yield, first harvest |

With one 4x4 tower and no bucket: "4 buckets missing" (tomato). With six buckets and own plant counts for cucumber (4)
and chives (4, tower): everything booked, tomato months covered 100 %.

## Home Assistant layer (stage W2-B)

Services, to-do list and scheduler: `docs/STATUS.md`, section "Stage W2-B" (service table with inputs and responses),
developer decision 104 (plan steps replace the phase reminders of the plan's plantings). The W2-B points below are done
there.

## Panel (stage W2-C)

View "Planting assistant" (second menu item) and a card on the overview; `docs/STATUS.md`, section "Stage W2-C", and
developer decision 105. Three stages: wishes (persons, crops by German name, harvest months greyed outside the sourced
months, the rule of thumb taken over and labelled, the portion calculator, own choices under "More options"), the
proposal (what is still missing in containers, own container types without a growing system with a one-click fix,
per crop variety, container, start, sets, coverage per month and what is still open with "Fill in the gaps"; accept
with the proposal's fingerprint), and the steps ("To do today", coming up, waiting and undated, done; confirm with a
day, back-dated, never in the future; the steps that moved are named). Every code of the core is translated (de/en).

Stage W2-E (navigation, decision 106, `docs/DESIGN.md` section "Navigation"): the assistant leads the menu group
"Plan" (with "Your wishes" and "Proposal" as sections); "Steps due today" sits in the group "Today", whose count includes
the due steps. The overview's start path ends with steps 3 to 5 of the assistant (a wish, an accepted plan, a confirmed
step) and then becomes "To do today"; it replaces the assistant's overview card of W2-C.

## Panel (stage W2-D)

The proposal and the steps view show "Nutrient solution per circuit": per circuit the crops (those already there
marked), "Keep the solution at: pH ... ; EC ..." (partial ranges with the crops they come from and the unknown ones),
each crop with its ranges and sources with evidence, the own recipe or "fertilizer and amounts unknown" with the own
fertilizers, the tank change interval with its origin; a crop pair that cannot share a tank in red with "separate
circuits". The nutrient step reads "Prepare the nutrient solution for circuit X" (or "Check ..."), with the range line.
The start of a set is the one action "Planted" ("Sown" in the slot) with the day "Planted on" (decision 108); repeated
steps of succession sets are shown once in "Coming up" and "Waiting" with "then n more times until ..., about every d
days" ("Show all" lists every step).

## Open points (after W2-C)

- Services for the API above (entries of the household, site zone, `missing` entries); a service to set
  `ContainerType.growing_system` (create/update container type) so own container types can be used.
- To-do list and scheduler: deliver due plan steps through the existing channels (kinds, quiet hours), tick = 
  `confirm_step`; call `book_pending` on the daily run. Whether recurring care also creates phase reminders (decision 5)
  or the plan steps replace them for planned plantings: decide in W2-B (recommendation: plan steps, no duplicates).
- Panel (W2-C): done (see "Panel (stage W2-C)" above).
- Data gaps that keep values unknown in the scenario: cucumber yield and harvest duration, chives yield, first harvest
  and growing system, tomato propagation duration. Research in the registry, or own values by the user.
- Nutrient data gaps (stage W2-D): no registry EC for strawberry and cucumber (source values exist, none chosen), no pH
  or EC at all for chives, no phase values for any crop; the registry has no fertilizer or recipe values. A recipe
  created by `create_recipe` has no target pH/EC, so it is listed as not checkable.
