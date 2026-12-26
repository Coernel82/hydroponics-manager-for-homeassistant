"""Sourced mixing rules for fertilizer concentrates (stage R4, pure, no Home Assistant).

The rules are data (``presets/mixing_rules.json``, written by ``tools/import_research.py`` from the verified research run
TOLERANZ): each names two groups of nutrient elements that must not be stocked together in one highly concentrated solution
(Cornell: calcium in tank A, phosphate and sulfate in tank B). Nothing is invented: a hint names two *products* only when their
stored compositions make the combination identifiable (a product states calcium, another states phosphorus or sulfur); with
no composition that shows it, the rule is general information.

Limits of the reading (said in the hint, not hidden): the composition is elemental, so phosphorus is read as phosphate and sulfur
as sulfate; a product that states both sides itself (calcium and sulfur together) cannot be judged and is left out of the pairs;
the source does not name the reacting pair, only the partition of its two stock solutions.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from .texts import Note, note

__all__ = ["MixingHint", "MixingRule", "general_notes", "hint_notes", "load_mixing_rules", "mixing_hints"]

RULES_PATH = Path(__file__).parent / "presets" / "mixing_rules.json"


@dataclass(frozen=True, slots=True)
class MixingRule:
    """One verified rule: the elements of the first side must be stocked apart from those of the second side."""

    id: str
    key: str
    text_de: str
    applies_to: tuple[str, ...]
    first: tuple[str, ...]  # nutrient element keys (``nutrient_ca``)
    second: tuple[str, ...]
    second_anion: str  # "phosphate" or "sulfate"
    source_name: str
    source_url: str
    where: str
    quote: str
    verification_note: str


@dataclass(frozen=True, slots=True)
class MixingHint:
    """A rule that the dosed products combine: the products of the first and of the second side."""

    rule: MixingRule
    first_products: tuple[str, ...]
    second_products: tuple[str, ...]


@lru_cache(maxsize=1)
def load_mixing_rules(path: Path | None = None) -> tuple[MixingRule, ...]:
    """The verified rules of the data file; empty when the file is missing (the caller then says that no rule is stored)."""
    target = path or RULES_PATH
    if not target.exists():
        return ()
    document = json.loads(target.read_text(encoding="utf-8"))
    rules = []
    for item in document.get("rules", []):
        source = item["source"]
        rules.append(MixingRule(
            id=item["id"], key=item["key"], text_de=item["text_de"], applies_to=tuple(item["applies_to"]),
            first=tuple(item["separate_first"]), second=tuple(item["separate_second"]), second_anion=item["second_anion"],
            source_name=f"{source['publisher']}: {source['title']}", source_url=source["url"], where=item.get("where") or "",
            quote=item.get("quote") or "", verification_note=(item.get("verification") or {}).get("note") or "",
        ))  # fmt: skip
    return tuple(rules)


def _states(composition: Mapping[str, float], elements: Sequence[str]) -> bool:
    return any(composition.get(e, 0.0) > 0 for e in elements)


def mixing_hints(products: Sequence[tuple[str, Mapping[str, float]]], rules: Sequence[MixingRule] | None = None) -> list[MixingHint]:
    """The rules that the products combine: ``products`` is ``(name, composition)`` of the products that are really dosed.

    A rule gives a hint when a product states an element of its first side and a *different* product states one of the second
    side. A product that states both sides is ambiguous and is left out of the pairs.
    """
    hints: list[MixingHint] = []
    for rule in load_mixing_rules() if rules is None else rules:
        first = [n for n, c in products if _states(c, rule.first) and not _states(c, rule.second)]
        second = [n for n, c in products if _states(c, rule.second) and not _states(c, rule.first)]
        if first and second:
            hints.append(MixingHint(rule, tuple(first), tuple(second)))
    return hints


def hint_notes(hints: Sequence[MixingHint]) -> list[Note]:
    """The keyed hints "these products belong in separate concentrates"."""
    return [
        note(
            "nutrient_recipes.mix_separate_concentrates", rule=h.rule.key, calcium=", ".join(h.first_products),
            other=", ".join(h.second_products), anion=h.rule.second_anion, source=h.rule.source_name,
        )  # fmt: skip
        for h in hints
    ]


def general_notes(rules: Sequence[MixingRule] | None = None, skip: Sequence[str] = ()) -> list[Note]:
    """The rules as general information (the compositions do not make a combination identifiable), except the keys in ``skip``."""
    return [
        note(
            "nutrient_recipes.mix_rule_general", rule=r.key, first=r.applies_to[0], others=", ".join(r.applies_to[1:]),
            anion=r.second_anion, source=r.source_name,
        )  # fmt: skip
        for r in (load_mixing_rules() if rules is None else rules)
        if r.key not in skip and r.applies_to
    ]
