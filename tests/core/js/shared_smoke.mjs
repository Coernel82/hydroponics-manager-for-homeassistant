// DOM-stub smoke test of www/hydroponics-shared.js (stage DB): the drawing functions run against a tiny fake DOM, so a
// broken import or a missing helper shows up without a browser. Run by tests/core/test_stage_db.py (needs node).
import { pathToFileURL } from "node:url";
import path from "node:path";

class Node {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.children = []; this.listeners = {}; this._text = ""; this.style = {}; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  appendChild(c) { this.children.push(c); return c; }
  insertBefore(c, ref) { const i = ref ? this.children.indexOf(ref) : -1; if (i < 0) this.children.push(c); else this.children.splice(i, 0, c); return c; }
  get firstChild() { return this.children[0] ?? null; }
  append(...cs) { for (const c of cs) this.children.push(c); }
  addEventListener(t, f) { (this.listeners[t] ||= []).push(f); }
  removeEventListener() {}
  set textContent(v) { this._text = String(v); }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  get classList() { return { add() {}, remove() {}, toggle() {} }; }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  getBBox() { return { x: 0, y: 0, width: 10, height: 10 }; }
  getComputedTextLength() { return 10; }
}
globalThis.document = { createElementNS: (ns, tag) => new Node(tag), createElement: (tag) => new Node(tag), createTextNode: (t) => { const n = new Node("#text"); n._text = t; return n; } };
globalThis.window = { innerWidth: 800, innerHeight: 900, addEventListener() {}, removeEventListener() {} };

const dir = path.resolve(process.argv[2]);
const S = await import(pathToFileURL(path.join(dir, "hydroponics-shared.js")).href);
const fail = (m) => { console.error("FAIL: " + m); process.exit(1); };

for (const name of ["hmRenderScene", "hmFloorPlan", "hmTechLane", "hmSparkline", "hmSvg", "hmDefaultRotation", "hmFmt", "hmFinite"]) {
  if (typeof S[name] !== "function") fail(`missing export ${name}`);
}
for (const lang of ["en", "de"]) if (!S.HM_TEXT[lang] || !S.HM_TEXT[lang].sc_summary) fail(`HM_TEXT.${lang}`);

const spark = S.hmSparkline({ values: [1, null, 3, 2], min: 1, max: 3 }, "label");
if (spark.tag !== "svg" || !spark.children[0].attrs.d.startsWith("M")) fail("sparkline path");
if (S.hmDefaultRotation(null, null) !== 0) fail("default rotation without data");

const t = { ...S.HM_TEXT.en };
const plan = S.hmFloorPlan({ t, plan: [[0, 0], [4, 0], [4, 3], [0, 3]], compass: 90, spots: [{ id: "s1", name: "Spot 1", x: 1, y: 1, heading: 0, container_type_id: "c1", light_zone_id: null }], types: { c1: { body_shape: "cylinder", body_diameter_m: 0.3 } }, zones: {}, dark: false, onSpot() {} });
if (!plan || !plan.svg || plan.svg.tag !== "svg" || !plan.planKnown) fail("floor plan");

const labels = { kinds: t.tech_kinds, quantities: t.tech_quantities, states: t.tech_states, reasons: t.tech_reasons, unassigned: t.tech_unassigned, valve_open: t.tech_valve_open, valve_closed: t.tech_valve_closed };
const result = { lanes: [{ id: "l1", kind: "circuit", name: "Main", columns: 2, rows: 1 }], nodes: [{ id: "n1", lane: "l1", kind: "tank", role: "tank", column: 0, row: 0, state: "on", label: "Tank", level_pct: 50, level_l: 30 }, { id: "n2", lane: "l1", kind: "pump", role: "pump", column: 1, row: 0, state: "unassigned", label: null }], edges: [{ from: "n1", to: "n2", kind: "water", flow: "idle" }], counts: {} };
const lane = S.hmTechLane(result, result.lanes[0], labels, { narrow: false, lang: "en", aria: "Main", pick() {} });
if (lane.tag !== "svg" || !lane.textContent.includes("Tank")) fail("tech lane");

const scene = S.hmRenderScene({ scene: null, sky: null, t, states: {}, lang: "en", look: "light", rotation: 0, widthPx: 400, heightPx: 280, compact: true, options: {} });
if (!scene || !scene.svg) fail("scene without data");
console.log("OK");
