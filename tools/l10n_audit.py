"""Localization audit (stage L10N): finds English leftovers and raw codes in texts the German user interface shows.

Pure stdlib, no Home Assistant. Used by ``tests/core/test_l10n_audit.py`` and from the command line::

    python tools/l10n_audit.py corpus.json            # corpus: [{"view": ..., "text": ...}] or a list of strings
    python tools/l10n_audit.py --static               # the static sources (STRINGS de, NOTE_TEXTS de, translations, cards)

What it reports (``Finding.kind``):

``snake``    a snake_case token (``growth_form``, ``wall_0``): a code that was shown instead of a word
``raw_id``   an id with a prefix (``crop:cucumis_sativus``, ``sv:...``) or a bare 16-digit hex id
``english``  a word of the stoplist of common UI English (``unknown``, ``estimated``, ``the``, ``and``, ...)
``note_key`` an untranslated catalogue key (``assistant.crop_not_found``) shown as text

The allowlist (``tests/core/data/l10n_allowlist.json``) names what is legitimate: every entry has a reason. Spans of data are
removed before the text is analysed: entity ids and the friendly name before them, URLs, quoted registry data (source titles,
notes, rationales: English by design), IANA time zones. Exact tokens and whole texts can be allowed, each with a reason.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INTEGRATION = ROOT / "custom_components" / "hydroponics_manager"
ALLOWLIST_PATH = ROOT / "tests" / "core" / "data" / "l10n_allowlist.json"

#: Common UI English that has no business in a German sentence. Words that are also German ("in", "an", "so", "was", "die", "bis",
#: "man", "hat", "will", "art", "rate", "bad", "gift", "fast") are left out on purpose.
STOPWORDS = frozenset("""
the and with for of is are not unknown estimated none true false from which this that these those when only if or than
has have had must can could should would be been by to its it as at yes value values default missing wrong found enabled
disabled available unavailable current next previous before after during between without within about above below over under
each every any some more most less least per via into onto upon then there here where while because
""".split())
# "no" and "on"/"off" are not listed: "no" is rare but "on"/"off" are used as switch states and checked by the allowlist instead.

SNAKE = re.compile(r"(?<![\w.:/-])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![\w])")
RAW_ID = re.compile(r"(?<![\w.:/-])(?:crop|variety|sv|rv|source|planting|slot|spot|circuit|tank|fertilizer|recipe|plan|wish|household|greenhouse|reminder|zone|light|valve|target|demand|ct|gt|step)s?:[A-Za-z0-9_\-:]{2,}")
HEX_ID = re.compile(r"(?<![\w])[0-9a-f]{16}(?![\w])")
SNAKE_ANY = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+")  # a code token wherever it stands (also after a dot): its parts are no English words
NOTE_KEY = re.compile(r"(?<![\w.])[a-z][a-z0-9_]*\.[a-z][a-z0-9_]{3,}(?![\w.])")
WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")

ENTITY_DOMAINS = (
    "sensor|binary_sensor|switch|light|number|input_number|input_boolean|input_select|select|notify|todo|climate|weather|cover|fan|valve|"
    "update|sun|person|zone|device_tracker|button|lock|humidifier|water_heater|automation|script|scene|group|calendar|event"
)
ENTITY_ID = re.compile(rf"\b(?:{ENTITY_DOMAINS})\.[a-z0-9_]+")
#: "Friendly name (entity.id, unit)" or "(entity.id)": the name comes from Home Assistant (data), the id is shown on purpose.
NAMED_ENTITY = re.compile(rf"[^;·()\n]*?\((?:{ENTITY_DOMAINS})\.[a-z0-9_]+[^)]*\)")
URL = re.compile(r"https?://\S+")
TIMEZONE = re.compile(r"\b[A-Z][a-z]+(?:_[A-Z][a-z]+)*/[A-Z][A-Za-z_]+(?:/[A-Z][A-Za-z_]+)?\b")


@dataclass(frozen=True)
class Finding:
    """One problem in one text."""

    kind: str
    token: str
    text: str
    view: str = ""

    def short(self) -> str:
        return f"{self.view or '-'} | {self.kind} {self.token!r} | {self.text[:120]!r}"


class Allowlist:
    """What may stay: exact tokens, whole texts, regex spans (removed before analysis) and quoted registry data."""

    def __init__(self, data: dict, registry_strings: list[str] | None = None) -> None:
        self.tokens: dict[str, str] = dict(data.get("tokens", {}))
        self.words: dict[str, str] = {k.lower(): v for k, v in data.get("words", {}).items()}
        self.token_patterns = [(re.compile(p["regex"]), p["reason"]) for p in data.get("token_patterns", [])]
        self.used: set[str] = set()  # the entries that matched something in a run (the test refuses entries that never do)
        self.texts: dict[str, str] = dict(data.get("texts", {}))
        self.text_patterns = [(re.compile(p["regex"]), p["reason"]) for p in data.get("text_patterns", [])]
        self.span_patterns = [(re.compile(p["regex"]), p["reason"]) for p in data.get("span_patterns", [])]
        # longest first, so that a note that contains a shorter one is removed as a whole
        self.registry = sorted({s for s in (registry_strings or []) if len(s) >= 8}, key=len, reverse=True)
        self._registry_re = re.compile("|".join(re.escape(x) for x in self.registry)) if self.registry else None

    @classmethod
    def load(cls, path: Path = ALLOWLIST_PATH, with_registry: bool = True) -> Allowlist:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        return cls(data, registry_data_strings() if with_registry else [])

    def reasons_missing(self) -> list[str]:
        """Entries without a reason (the test refuses them)."""
        bad = [k for group in (self.tokens, self.words, self.texts) for k, v in group.items() if not str(v).strip()]
        bad += [p.pattern for p, r in self.text_patterns + self.span_patterns + self.token_patterns if not r.strip()]
        return bad

    def token_allowed(self, token: str) -> bool:
        """An exact token or a token pattern of the allowlist (recorded as used)."""
        if token in self.tokens:
            self.used.add(f"token:{token}")
            return True
        for pattern, _ in self.token_patterns:
            if pattern.fullmatch(token):
                self.used.add(f"token_pattern:{pattern.pattern}")
                return True
        return False

    def strip(self, text: str) -> str:
        """The text without the spans that are data (a blank stays so that words do not run together)."""
        if self._registry_re is not None:
            text = self._registry_re.sub(" ", text)
        for pattern, _ in self.span_patterns:
            if pattern.search(text):
                self.used.add(f"span_pattern:{pattern.pattern}")
            text = pattern.sub(" ", text)
        text = NAMED_ENTITY.sub(" ", text)
        text = ENTITY_ID.sub(" ", text)
        text = URL.sub(" ", text)
        text = TIMEZONE.sub(" ", text)
        return text


def registry_data_strings() -> list[str]:
    """The English prose of the offline registry that is data, not a label: source titles, notes, rationales, habits.

    The texts of care rules are NOT included (they are instructions the user reads, so they are translated); their source notes are.
    """
    path = INTEGRATION / "core" / "registry" / "offline" / "registry.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    out: list[str] = []

    def walk(value: object) -> None:
        if isinstance(value, str):
            out.append(value)
        elif isinstance(value, list):
            for x in value:
                walk(x)
        elif isinstance(value, dict):
            for k, x in value.items():
                # ids, the names of source and registry values (equal to their ids) and the key and text of care rules are not quoted data (the care texts are translated)
                if k not in ("id", "text", "key") and not (k == "name" and str(x).startswith(("sv:", "rv:"))):
                    walk(x)

    for kind in ("sources", "source_values", "registry_values", "varieties", "crops"):
        for row in data[kind]:
            walk(row)
    # provenance texts that travel with sourced numbers: the collector datasets (JSON) and the string literals of the envelope catalogue
    for name in ("collector_certificates.json", "collector_types.json"):
        walk(json.loads((INTEGRATION / "core" / "presets" / name).read_text(encoding="utf-8")))
    tree = ast.parse((INTEGRATION / "core" / "envelope_catalogue.py").read_text(encoding="utf-8"))
    out += [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and " " in n.value]
    # the panel may show the first sentences of a long note only: every prefix that ends at a sentence boundary is data as well
    pieces: list[str] = []
    for text in out:
        pieces.append(text)
        if len(text) > 80:
            ends = [m.end() for m in re.finditer(r"[.;] ", text)]
            pieces += [text[:end] for end in ends if end >= 20]
    return [s.strip() for s in pieces if s and s.strip()]


def _findings(text: str, rest: str, allow: Allowlist, view: str) -> list[Finding]:
    found: list[Finding] = []
    for m in RAW_ID.finditer(rest):
        found.append(Finding("raw_id", m.group(0), text, view))
    for m in HEX_ID.finditer(rest):
        found.append(Finding("raw_id", m.group(0), text, view))
    for m in SNAKE.finditer(rest):
        if not allow.token_allowed(m.group(0)):
            found.append(Finding("snake", m.group(0), text, view))
    for m in NOTE_KEY.finditer(rest):
        token = m.group(0)
        if token.split(".")[0] in NOTE_NAMESPACES and not allow.token_allowed(token):
            found.append(Finding("note_key", token, text, view))
    for m in WORD.finditer(SNAKE_ANY.sub(" ", rest)):  # the words inside a code token ('old_after_years') are not English words
        word = m.group(0).lower()
        if word in STOPWORDS:
            if word in allow.words:
                allow.used.add(f"word:{word}")
            else:
                found.append(Finding("english", word, text, view))
    return found


def analyse(text: str, allow: Allowlist, view: str = "") -> list[Finding]:
    """All findings of one text (empty list: fine). Data spans are removed first; the cheap check on the whole text comes first."""
    if text in allow.texts:
        allow.used.add(f"text:{text}")
        return []
    for pattern, _ in allow.text_patterns:
        if pattern.search(text):
            allow.used.add(f"text_pattern:{pattern.pattern}")
            return []
    if not _findings(text, text, allow, view):
        return []
    return _findings(text, allow.strip(text), allow, view)


#: The first part of every catalogue key (``assistant.``, ``climate.``, ...): filled from the catalogue when it can be imported.
NOTE_NAMESPACES: frozenset[str] = frozenset()


def _namespaces() -> frozenset[str]:
    sys.path.insert(0, str(ROOT))
    try:
        from custom_components.hydroponics_manager.core.texts import CATALOGUE
    except Exception:  # noqa: BLE001 - the audit also runs without the package on the path
        return frozenset()
    return frozenset(k.split(".")[0] for k in CATALOGUE)


NOTE_NAMESPACES = _namespaces()


def audit(items: list[tuple[str, str]], allow: Allowlist) -> list[Finding]:
    """``items`` are (view, text); each distinct pair is analysed once."""
    out: list[Finding] = []
    for view, text in dict.fromkeys(items):
        out += analyse(text, allow, view)
    return out


def summary(findings: list[Finding]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for f in findings:
        counts[f.kind] = counts.get(f.kind, 0) + 1
    return counts


def _flat(obj: object, prefix: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            out += _flat(v, f"{prefix}{k}.")
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out += _flat(v, f"{prefix}{i}.")
    elif isinstance(obj, str):
        out.append((prefix.rstrip("."), obj))
    return out


PLACEHOLDER = re.compile(r"\{[^{}]*\}")


def static_sources() -> dict[str, list[tuple[str, str, str | None]]]:
    """German texts of the sources: ``{source: [(path, german text, english text or None)]}``.

    Needs node for the three JS files; the translations are read directly. Placeholders ``{name}`` are left in (the analysis
    removes them).
    """
    import shutil
    import subprocess

    out: dict[str, list[tuple[str, str, str | None]]] = {}
    tr_de = json.loads((INTEGRATION / "translations" / "de.json").read_text(encoding="utf-8"))
    tr_en = json.loads((INTEGRATION / "translations" / "en.json").read_text(encoding="utf-8"))
    en_map = dict(_flat(tr_en))
    out["translations"] = [(k, v, en_map.get(k)) for k, v in _flat(tr_de)]
    if shutil.which("node"):
        done = subprocess.run(
            ["node", str(ROOT / "tests" / "core" / "js" / "static_texts.mjs"), str(INTEGRATION / "www")],
            capture_output=True, text=True, timeout=120, encoding="utf-8", check=True,
        )
        data = json.loads(done.stdout)
        for name in ("panel", "notes", "cards", "shared"):
            en_map = dict(_flat(data[f"{name}_en"]))
            out[name] = [(k, v, en_map.get(k)) for k, v in _flat(data[name])]
    return out


def audit_static(allow: Allowlist) -> list[Finding]:
    """Findings in the German source texts (placeholders removed first)."""
    found: list[Finding] = []
    for source, rows in static_sources().items():
        for path, de, en in rows:
            for f in analyse(PLACEHOLDER.sub(" ", de), allow, f"{source}:{path}"):
                # a code token that stands unchanged in the English original is an identifier shown on purpose (a service field, a service)
                if f.kind == "snake" and en and f.token in en:
                    continue
                found.append(f)
    return found


def load_corpus(path: Path) -> list[tuple[str, str]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    items: list[tuple[str, str]] = []
    if isinstance(data, dict):
        for view, texts in data.items():
            items += [(view, t) for t in texts]
    else:
        for row in data:
            items.append(("", row) if isinstance(row, str) else (row.get("view", ""), row["text"]))
    return items


def main(argv: list[str]) -> int:
    allow = Allowlist.load()
    if not argv:
        print(__doc__)
        return 2
    if argv[0] == "--static":
        found = audit_static(allow)
        print(f"{len(found)} findings {summary(found)}")
        for f in found:
            print(f.short())
        return 1 if found else 0
    items = load_corpus(Path(argv[0]))
    found = audit(items, allow)
    print(f"{len(items)} texts, {len(found)} findings {summary(found)}")
    seen = set()
    for f in found:
        key = (f.kind, f.token)
        if key in seen:
            continue
        seen.add(key)
        print(f.short())
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
