"""The fertilizer dose that meets a nutrient recipe best (stage NR, pure, no numpy).

Given the element targets of a recipe (mg/L) and the compositions the user stored for the fertilizers (mg of element per ml or
per g of product), the dose per product is the non-negative least-squares fit (Lawson and Hanson) of the targets. Each element
is weighted by its target (the fit minimises the squared relative deviations, so a trace element counts as much as a macro
element; developer default). Nothing is invented:

- a fertilizer without a stored composition is named and left out; without any, the result is unknown;
- an element no product states is not fitted and reported as not covered (never as 0 and never guessed);
- an element a product does not state counts as 0 for that product, where another product states it (said in the assumptions);
- the sourced mixing rules (``core/mixing_rules``, stage R4: calcium apart from phosphate and sulfate in a concentrate) give a keyed hint naming the
  dosed products that combine them when their compositions show it, and are general information otherwise; without any stored rule
  the result says that none is checked.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .mixing_rules import general_notes, hint_notes, load_mixing_rules, mixing_hints
from .model.circuit import Fertilizer
from .nutrient_recipes import ELEMENTS, RecipeEntry, effective_composition
from .status import Result
from .texts import Note, note

__all__ = ["DoseFit", "ElementFit", "ProductDose", "fit_dose", "nnls"]

_TOL = 1e-10


def _solve(matrix: list[list[float]], rhs: list[float]) -> list[float]:
    """Solve ``matrix x = rhs`` by Gaussian elimination with partial pivoting (a tiny ridge keeps a singular system solvable)."""
    n = len(rhs)
    a = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]
    scale = max((abs(a[i][i]) for i in range(n)), default=1.0) or 1.0
    for i in range(n):
        a[i][i] += 1e-12 * scale
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(a[r][col]))
        a[col], a[pivot] = a[pivot], a[col]
        if abs(a[col][col]) < 1e-300:
            continue
        for row in range(col + 1, n):
            factor = a[row][col] / a[col][col]
            if factor:
                for k in range(col, n + 1):
                    a[row][k] -= factor * a[col][k]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        x[i] = (a[i][n] - sum(a[i][k] * x[k] for k in range(i + 1, n))) / a[i][i] if abs(a[i][i]) > 1e-300 else 0.0
    return x


def _lstsq(a: list[list[float]], b: list[float], passive: list[int], n: int) -> list[float]:
    """Least squares on the columns ``passive`` (normal equations); the other entries of the result are 0."""
    m = len(b)
    gram = [[sum(a[r][i] * a[r][j] for r in range(m)) for j in passive] for i in passive]
    rhs = [sum(a[r][i] * b[r] for r in range(m)) for i in passive]
    part = _solve(gram, rhs)
    z = [0.0] * n
    for index, column in enumerate(passive):
        z[column] = part[index]
    return z


def nnls(a: Sequence[Sequence[float]], b: Sequence[float]) -> list[float]:
    """Minimise ``|a x - b|`` over ``x >= 0`` (Lawson and Hanson active set). ``a`` is a list of rows; deterministic."""
    rows = [list(map(float, r)) for r in a]
    target = [float(v) for v in b]
    m = len(rows)
    n = len(rows[0]) if rows else 0
    x = [0.0] * n
    if n == 0 or m == 0:
        return x
    passive: list[int] = []
    for _ in range(30 * n + 30):
        residual = [target[r] - sum(rows[r][j] * x[j] for j in range(n)) for r in range(m)]
        w = [sum(rows[r][j] * residual[r] for r in range(m)) for j in range(n)]
        free = [j for j in range(n) if j not in passive]
        if not free:
            break
        best = max(free, key=lambda j: (w[j], -j))
        if w[best] <= _TOL * (1.0 + max(abs(v) for v in target)):
            break
        passive.append(best)
        for _inner in range(30 * n + 30):
            z = _lstsq(rows, target, passive, n)
            if all(z[j] > _TOL for j in passive):
                x = z
                break
            alpha = min((x[j] / (x[j] - z[j]) for j in passive if z[j] <= _TOL and x[j] - z[j] > 0), default=1.0)
            x = [x[j] + alpha * (z[j] - x[j]) for j in range(n)]
            passive = [j for j in passive if x[j] > _TOL]
            for j in range(n):
                if j not in passive:
                    x[j] = 0.0
            if not passive:
                break
    return x


@dataclass(frozen=True, slots=True)
class ProductDose:
    """The dose of one fertilizer: ``amount`` per litre of solution in ``unit`` (``ml`` or ``g``), which is the basis of its composition."""

    fertilizer_id: str
    name: str
    unit: str
    amount: float


@dataclass(frozen=True, slots=True)
class ElementFit:
    """One element of the recipe after the fit: target, what the doses give, and the remaining deviation.

    ``covered`` is ``False`` when no product states the element: it was not fitted and ``achieved`` and ``percent`` are ``None``.
    """

    element: str
    minimum: float | None
    maximum: float | None
    target: float
    achieved: float | None
    percent: float | None
    inside: bool | None
    covered: bool


@dataclass(frozen=True, slots=True)
class DoseFit:
    """The fit: doses (every product that had a composition, 0 included), the elements, the products left out and the error."""

    doses: tuple[ProductDose, ...]
    elements: tuple[ElementFit, ...]
    missing: tuple[tuple[str, str], ...]  # (fertilizer id, name) without a stored composition
    rms_percent: float | None


def fit_dose(entry: RecipeEntry, fertilizers: Sequence[Fertilizer]) -> Result[DoseFit]:  # noqa: C901, PLR0912
    """Dose per litre of each fertilizer that meets the midpoints of ``entry`` best (see the module docstring)."""
    targets = [(t, t.mid) for t in entry.elements if t.mid is not None and t.mid > 0]
    if not targets:
        return Result.unknown(note("nutrient_recipes.dose_no_targets", recipe=entry.group_id))
    ordered = sorted(fertilizers, key=lambda f: (f.name.casefold(), f.id))
    with_comp = [f for f in ordered if f.composition and f.composition_basis in ("ml", "g")]
    missing = tuple((f.id, f.name) for f in ordered if f not in with_comp)
    if not with_comp:
        return Result.unknown(
            note("nutrient_recipes.dose_no_products"),
            *(note("nutrient_recipes.dose_product_no_composition", fertilizer=f.name or f.id) for f in ordered),
        )
    comps = [effective_composition(f) for f in with_comp]
    covered = [t for t, _ in targets if any(c.get(t.element, 0.0) > 0 for c in comps)]
    uncovered = [t for t, _ in targets if t not in covered]
    notes: list[Note] = [
        note("nutrient_recipes.dose_least_squares"),
        note("nutrient_recipes.range_midpoint"),
    ]
    if not covered:
        return Result.unknown(note("nutrient_recipes.dose_nothing_covered", elements=[t.element for t, _ in targets]))
    matrix = [[c.get(t.element, 0.0) / t.mid for c in comps] for t in covered]  # type: ignore[operator]
    amounts = nnls(matrix, [1.0] * len(covered))
    partial = [f.name or f.id for f, c in zip(with_comp, comps, strict=True) if any(t.element not in c for t in covered)]
    if partial:
        notes.append(note("nutrient_recipes.dose_unstated_zero", fertilizers=partial))
    notes.extend(note("nutrient_recipes.dose_element_uncovered", element=t.element) for t in uncovered)
    notes.extend(note("nutrient_recipes.dose_product_no_composition", fertilizer=name or fid) for fid, name in missing)
    notes.extend(
        note("nutrient_recipes.dose_solid_in_g", fertilizer=f.name or f.id) for f, amount in zip(with_comp, amounts, strict=True)
        if f.composition_basis == "g" and amount > 0
    )  # fmt: skip
    doses = tuple(ProductDose(f.id, f.name, f.composition_basis or "ml", a) for f, a in zip(with_comp, amounts, strict=True))
    rules = load_mixing_rules()
    if rules:  # the products that are really dosed decide which rule is a hint and which only general information
        dosed = [(f.name or f.id, c) for f, c, a in zip(with_comp, comps, amounts, strict=True) if a > 0]
        hints = mixing_hints(dosed, rules)
        notes.extend(hint_notes(hints))
        notes.extend(general_notes(rules, skip=[h.rule.key for h in hints]))
    else:
        notes.append(note("nutrient_recipes.dose_no_mixing_rules"))
    if all(a <= 0 for a in amounts):
        return Result.unknown(note("nutrient_recipes.dose_all_zero"))
    fits: list[ElementFit] = []
    squares: list[float] = []
    for target in entry.elements:
        mid = target.mid
        if mid is None or mid <= 0:
            continue
        if target in uncovered:
            fits.append(ElementFit(target.element, target.minimum, target.maximum, mid, None, None, None, False))
            continue
        achieved = sum(c.get(target.element, 0.0) * a for c, a in zip(comps, amounts, strict=True))
        percent = (achieved - mid) / mid * 100.0
        low = target.minimum if target.minimum is not None else target.maximum
        high = target.maximum if target.maximum is not None else target.minimum
        inside = bool(low - 1e-9 <= achieved <= high + 1e-9)  # type: ignore[operator]
        fits.append(ElementFit(target.element, target.minimum, target.maximum, mid, achieved, percent, inside, True))
        squares.append(percent * percent)
    rms = (sum(squares) / len(squares)) ** 0.5 if squares else None
    order = {e: i for i, e in enumerate(ELEMENTS)}
    fits.sort(key=lambda f: order.get(f.element, len(order)))
    return Result.estimated(DoseFit(doses, tuple(fits), missing, rms), notes)
