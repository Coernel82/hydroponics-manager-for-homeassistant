// DOM-stub test of the dashboard cards (stage L10N): node cards_smoke.mjs <www folder>
// Renders the body of the today card and the supply card with made-up service answers in German and English and prints the texts as
// JSON {"today_de": [...], "today_en": [...], "supply_de": [...], "supply_en": [...], "bare_de": [...], "bare_en": [...]}
// ("bare": the today card with an overview that has computed nothing). tests/core/test_l10n_cards.py checks them.
import path from "node:path";
import { pathToFileURL } from "node:url";

class Node {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase(); this.children = []; this.className = ""; this._text = ""; this.style = {}; this.attrs = {};
  }
  appendChild(c) { this.children.push(c); return c; }
  append(...cs) { for (const c of cs) this.children.push(c); }
  replaceChildren(...cs) { this.children = cs; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  addEventListener() {}
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  get clientWidth() { return 600; }
  getBoundingClientRect() { return { width: 600, height: 300, left: 0, top: 0, right: 600, bottom: 300 }; }
}
const defined = new Map();
globalThis.HTMLElement = class extends Node { constructor() { super("x"); } attachShadow() { this.shadowRoot = new Node("shadow"); return this.shadowRoot; } };
globalThis.customElements = { get: (n) => defined.get(n), define: (n, c) => defined.set(n, c) };
globalThis.document = {
  createElement: (t) => new Node(t), createElementNS: (ns, t) => new Node(t),
  createTextNode: (t) => { const n = new Node("#text"); n._text = String(t); return n; },
};
globalThis.window = { customCards: [], localStorage: { getItem: () => null }, dispatchEvent() {}, addEventListener() {} };
globalThis.history = { pushState() {} };
globalThis.CustomEvent = class {};

const dir = path.resolve(process.argv[2]);
await import(pathToFileURL(path.join(dir, "hydroponics-cards.js")).href);
const shared = await import(pathToFileURL(path.join(dir, "hydroponics-shared.js")).href);

const texts = (n) => [n.textContent, ...n.children.flatMap(texts)].filter(Boolean);
const leaves = (n) => (n.children.length ? n.children.flatMap(leaves) : n._text ? [n._text] : []);

const inv = {
  library: [{ group: "vegetable", crops: [
    { id: "crop:cucumis_sativus", name: "Cucumber", common_names_de: ["Gurke"] },
    { id: "crop:solanum_lycopersicum", name: "Tomato", common_names_de: ["Tomate"] },
  ] }],
  plantings: [{ id: "p1", crop_id: "crop:solanum_lycopersicum", crop: "Tomato", variety: "Blitz" }],
  circuits: [{ id: "c1", name: "Turm" }, { id: "c2", name: "Rinne" }, { id: "c3", name: "Kiste" }],
  supply_targets: [{ id: "t1", name: "Gurken fuer den Sommer" }],
};
const overview = {
  value: {
    spot_count: 3, occupied_slot_count: 12, kept_free_slot_count: 2, self_sufficiency: 34.5,
    circuits: [{ state: "ok", circuit_id: "c1" }, { state: "alarm", circuit_id: "c2" }, { state: "unknown", circuit_id: "c3" }],
    surplus_warnings: ["oversupply:crop:cucumis_sativus", "oversupply:Gurken fuer den Sommer"],
    nutrient_warnings_keys: [
      { key: "nutrient_compromise.not_tolerated", params: { crop_id: "crop:cucumis_sativus", circuit: "c1", element: "nutrient_ca", value: 12, percent: 33.3 }, text: "x" },
      { key: "nutrient_compromise.other", params: { circuit: "c1" }, text: "y" },
    ],
  },
};
const breakdown = { value: { by_month: [{ key: 6, percent: 40 }], by_target: [{ key: "crop:cucumis_sativus", demand_kg: 4, harvested_kg: 2, percent: 50 }, { key: "category:", demand_kg: 1, harvested_kg: 1, percent: 100 }] } };

const out = {};
for (const lang of ["de", "en"]) {
  const hass = { language: lang, states: {}, callWS: async () => ({}) };
  const today = new (defined.get("hydroponics-today-card"))();
  today._hass = hass; today._lang = lang; today._config = {};
  const t = { ...shared.HM_TEXT[lang] };
  // the card's own texts are merged by its render; take them through the same function the card uses
  today._hass = hass;
  const card = new Node("ha-card");
  today._render();
  const merged = today._t;
  today._body(card, { tasks: { value: [] }, due: { value: [] }, overview, risks: { value: [] }, inv }, merged, lang);
  out[`today_${lang}`] = leaves(card);
  const bare = new Node("ha-card");
  today._body(bare, { tasks: { value: [] }, due: { value: [] }, overview: { value: { spot_count: 0, occupied_slot_count: 0, circuits: [], self_sufficiency: null } }, risks: { value: [] }, inv }, merged, lang);
  out[`bare_${lang}`] = leaves(bare);
  const supply = new (defined.get("hydroponics-supply-card"))();
  supply._hass = hass; supply._config = {}; supply._lang = lang; supply._render();
  const card2 = new Node("ha-card");
  supply._body(card2, { breakdown, inv, basis: "forecast", year: 2026 }, supply._t, lang);
  out[`supply_${lang}`] = leaves(card2);
}
process.stdout.write(JSON.stringify(out));
