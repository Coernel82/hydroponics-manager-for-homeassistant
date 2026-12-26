"""Makes the German view corpus of the localization audit from the reports of the browser bench (stage L10N).

The bench (headless Edge on an HA-like page, the project's real handlers behind a fake ``hass``, kept in the working
scratchpad, ``review/browser``) renders each view of the panel in German and writes one report per shot. With the option
``textChecks.all`` every report holds all text nodes and the ``title``/``aria-label``/``placeholder`` attributes of the page:
what is visible, what sits behind an info button and what is inside a closed section.

    python tools/l10n_make_corpus.py <shots>/l10n_demo <shots>/l10n_real <shots>/l10n_picks <shots>/l10n_wish

writes ``tests/core/data/l10n_corpus_de.json`` (``--out`` changes it). A run folder name ``l10n_<variant>`` gives the suffix of
the view name (``overview@demo``). Texts that come from the seed of the bench itself (English record names and rules the bench
writes as "user data") are dropped: they are not texts of the product (``SEED_TEXTS``).

Needs no Home Assistant and no browser; the bench runs are made by hand (``shoot.py --widths 1280 --langs de --variant realdemo``
and ``real``, ``realwish``, plus the picks ``library.libcare`` ... ``operations.phasereminder``; see docs/STATUS.md, stage L10N).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "tests" / "core" / "data" / "l10n_corpus_de.json"

#: English texts the bench seed writes itself (own care rules and phases of its test crop "Bench tomato"): user data, not the product.
SEED_TEXTS = (
    "Phase: Seedling (Bench tomato), Remove the first flowers",
    "tie_up: Tie up the main shoot (alle 7 Tage)",
    "first_truss: Remove the first flowers (einmal je Phase)",
    "tie_up: Tie up the main shoot",
    "first_truss: Remove the first flowers",
)


def make(run_dirs: list[Path]) -> dict[str, list[str]]:
    views: dict[str, list[str]] = {}
    for run in run_dirs:
        suffix = run.name.replace("l10n_", "").rstrip("0123456789")
        for report in sorted((run / "reports").glob("*.json")):
            data = json.loads(report.read_text(encoding="utf-8"))
            texts = data["checks"]["texts"].get("all")
            if not texts:
                raise SystemExit(f"{report} has no text list (run the bench with the text dump)")
            name = report.stem.split("_de_")[0] + "@" + suffix
            kept = [t for t in dict.fromkeys(texts) if t.strip() and t not in SEED_TEXTS]
            views[name] = kept
    return views


def main(argv: list[str]) -> int:
    out = DEFAULT_OUT
    if "--out" in argv:
        i = argv.index("--out")
        out = Path(argv[i + 1])
        argv = argv[:i] + argv[i + 2 :]
    if not argv:
        print(__doc__)
        return 2
    views = make([Path(a) for a in argv])
    comment = (
        "German text of every view of the panel (all text nodes and the title, aria-label and placeholder attributes, also those behind "
        "an info button or inside a closed section), rendered in the browser bench with the demo and the seeded greenhouse. "
        "Made by tools/l10n_make_corpus.py; see docs/STATUS.md, stage L10N."
    )
    out.write_text(json.dumps({"_comment": comment, "views": views}, ensure_ascii=False, indent=0) + "\n", encoding="utf-8", newline="\n")
    print(f"{len(views)} views, {sum(len(v) for v in views.values())} texts -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
