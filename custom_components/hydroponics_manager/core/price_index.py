"""Consumer price index for carrying a reference price forward (stage FIN). Pure, no Home Assistant imports.

The owner's decision (2026-11-05): a reference price from a receipt is carried from the receipt month to the valuation month
with the German consumer price index (Destatis statistic 61111, item level "Gueterarten", base 2020 = 100):
``price x index(valuation month) / index(receipt month)``. The mapping crop -> index code is a data file
(``core/data/price_index_map.json``) with its source (the weighting pattern 2020); a crop without an item of its own uses the
group of fresh vegetables or fresh fruit, labelled as a group index; a crop without either is not carried forward.
Index values come from a cache in the global store (``PriceIndexValue``), filled by the Home Assistant layer from GENESIS-Online
with the user's token. A month without a cached value uses the newest cached month before it, and says so; without any
value at or before a month, the price is not carried forward (shown as such, never replaced by a guess).

``parse_genesis_table`` reads the ``Object.Content`` text of a GENESIS ``data/table`` answer (format "datencsv": ``;`` as
separator, decimal comma, ``.``/``-``/``x``/``...`` for no value, a header and a copyright footer). Both orientations are
read: the index series as columns with year and month in the rows, or the series as rows with years and months in header
lines. A series is recognised by its code in a header or row label (``CC13-0117131100 Tomaten`` or the bare code).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

from .model.crops import Crop
from .model.finance import PriceIndexValue
from .repository import Repository

__all__ = [
    "IndexMapping",
    "IndexLookup",
    "MAP_FILE",
    "attribution",
    "index_mapping",
    "index_of",
    "mapping_for",
    "parse_genesis_table",
    "table_candidate",
]

MAP_FILE = Path(__file__).parent / "data" / "price_index_map.json"

_MONTHS = {
    name: number
    for number, names in enumerate(
        (
            ("januar", "january", "jan"), ("februar", "february", "feb"), ("märz", "maerz", "march", "mar", "mrz"),
            ("april", "apr"), ("mai", "may"), ("juni", "june", "jun"), ("juli", "july", "jul"), ("august", "aug"),
            ("september", "sep", "sept"), ("oktober", "october", "okt", "oct"), ("november", "nov"), ("dezember", "december", "dez", "dec"),
        ),
        start=1,
    )
    for name in names
}  # fmt: skip
_CODE = re.compile(r"(?:^|[^\d])(?:CC13-)?(\d{10}|\d{5})(?!\d)")
_YEAR = re.compile(r"^(?:19|20|21)\d\d$")
_MISSING = {"", ".", "-", "x", "...", "/", "–", "—"}


@lru_cache(maxsize=1)
def _data() -> dict[str, Any]:
    return json.loads(MAP_FILE.read_text(encoding="utf-8"))


def index_mapping() -> dict[str, Any]:
    """The mapping data file (source, table candidate, groups, items, Open Food Facts categories)."""
    return _data()


def table_candidate() -> str:
    """The table code to ask for when the user set none: a candidate, not confirmed by a request (see the data file)."""
    return str(_data()["table"]["candidate"])


def attribution() -> str:
    """The attribution line Destatis asks for (dl-de/by-2-0)."""
    return str(_data()["source"]["attribution"])


@dataclass(frozen=True, slots=True)
class IndexMapping:
    """The index series of a crop: its code, the item or group text of the weighting pattern, and whether it is a group."""

    code: str
    text: str
    group: bool


def mapping_for(crop: Crop | None) -> IndexMapping | None:
    """The item mapped to the crop, else the group of its crop group (vegetable, fruit), else ``None`` (not carried forward)."""
    if crop is None:
        return None
    data = _data()
    for code, item in data["items"].items():
        if crop.id in item.get("crops", ()):
            return IndexMapping(code, item["text"], group=False)
    group = getattr(crop.group, "value", crop.group)
    for code, item in data["groups"].items():
        if item.get("crop_group") == group:
            return IndexMapping(code, item["text"], group=True)
    return None


def off_category(crop_id: str) -> tuple[str | None, bool]:
    """The developer's suggestion of the Open Food Facts category of a crop and whether a response showed it."""
    found = _data().get("open_food_facts", {}).get("categories", {}).get(crop_id)
    return (found["tag"], bool(found.get("verified"))) if found else (None, False)


@dataclass(frozen=True, slots=True)
class IndexLookup:
    """An index value used for a month: the value, the month it belongs to, and whether that is an earlier month."""

    value: float
    year: int
    month: int
    earlier: bool  # True: the month asked for has no value; the newest earlier one is used


def index_of(glob: Repository | None, code: str, year: int, month: int) -> IndexLookup | None:
    """The cached index value of ``code`` for the month, else the newest cached value before it; ``None`` without any."""
    if glob is None:
        return None
    best: PriceIndexValue | None = None
    for item in glob.list(PriceIndexValue):
        if not isinstance(item, PriceIndexValue) or item.code != code or item.value is None:
            continue
        if (item.year, item.month) > (year, month):
            continue
        if best is None or (item.year, item.month) > (best.year, best.month):
            best = item
    if best is None or best.value is None:
        return None
    return IndexLookup(best.value, best.year, best.month, (best.year, best.month) != (year, month))


def months_between(first: date, second: date) -> int:
    """Whole calendar months from ``first`` to ``second`` (negative when ``second`` is earlier)."""
    return (second.year - first.year) * 12 + second.month - first.month


# ---- GENESIS datencsv ------------------------------------------------------------------------------------------------


def _number(text: str) -> float | None:
    cell = text.strip().replace(" ", "").replace(" ", "")
    if cell in _MISSING:
        return None
    cell = cell.replace(".", "").replace(",", ".") if "," in cell else cell
    try:
        value = float(cell)
    except ValueError:
        return None
    return value if value > 0 else None


def _month(text: str) -> int | None:
    cell = text.strip().casefold()
    if cell in _MONTHS:
        return _MONTHS[cell]
    match = re.match(r"^(\d{1,2})$", cell)
    if match and 1 <= int(match.group(1)) <= 12:  # noqa: PLR2004
        return int(match.group(1))
    return None


def _code(text: str) -> str | None:
    match = _CODE.search(text.strip())
    return match.group(1) if match else None


def _lines(content: str) -> list[list[str]]:
    rows = []
    for raw in content.replace("\r\n", "\n").split("\n"):
        if raw.startswith("__________"):
            break  # the footer (copyright, "Stand") follows
        rows.append(raw.split(";"))
    return rows


def parse_genesis_table(content: str, wanted: set[str] | None = None) -> dict[str, dict[tuple[int, int], float]]:
    """The monthly index values of a GENESIS ``data/table`` answer: ``{code: {(year, month): value}}``.

    ``wanted`` limits the codes (``None`` = every code found). Cells without a number (``.``, ``-``, ``x``, ``...``) are left
    out. A text that matches neither layout gives an empty result (the caller reports it, never a guess).
    """
    rows = _lines(content)
    found = _by_columns(rows) or _by_rows(rows)
    if wanted is not None:
        found = {code: values for code, values in found.items() if code in wanted}
    return {code: values for code, values in found.items() if values}


def _by_columns(rows: list[list[str]]) -> dict[str, dict[tuple[int, int], float]]:
    """Series as columns: a header line with codes; data lines ``year;month;value;...`` (an empty year repeats the last)."""
    header: dict[int, str] = {}
    start = None
    for number, cells in enumerate(rows):
        codes = {i: c for i, cell in enumerate(cells) if i > 0 and (c := _code(cell)) is not None}
        if codes and not (cells and _code(cells[0])):
            header, start = codes, number + 1
            break
    if start is None:
        return {}
    out: dict[str, dict[tuple[int, int], float]] = {code: {} for code in header.values()}
    year: int | None = None
    for cells in rows[start:]:
        if len(cells) < 2:  # noqa: PLR2004
            continue
        first = cells[0].strip()
        if _YEAR.match(first):
            year = int(first)
        month = _month(cells[1]) if len(cells) > 1 else None
        if year is None or month is None:
            continue
        for index, code in header.items():
            if index < len(cells) and (value := _number(cells[index])) is not None:
                out[code][(year, month)] = value
    return out


def _by_rows(rows: list[list[str]]) -> dict[str, dict[tuple[int, int], float]]:
    """Series as rows: header lines with years and months over the value columns; data lines start with the code."""
    years: dict[int, int] = {}
    months: dict[int, int] = {}
    out: dict[str, dict[tuple[int, int], float]] = {}
    for cells in rows:
        label_code = next((c for cell in cells[:2] if (c := _code(cell)) is not None), None)
        if label_code is None:
            year_cells = {i: int(cell.strip()) for i, cell in enumerate(cells) if _YEAR.match(cell.strip())}
            month_cells = {i: m for i, cell in enumerate(cells) if (m := _month(cell)) is not None and not _YEAR.match(cell.strip())}
            if year_cells:
                last = None
                years = {}
                for i in range(len(cells)):  # a year stands over its first month only: fill it to the right
                    last = year_cells.get(i, last)
                    if last is not None:
                        years[i] = last
            if len(month_cells) >= 2:  # noqa: PLR2004
                months = month_cells
            continue
        if not months or not years:
            continue
        values = out.setdefault(label_code, {})
        for index, month in months.items():
            if index < len(cells) and index in years and (value := _number(cells[index])) is not None:
                values[(years[index], month)] = value
    return out
