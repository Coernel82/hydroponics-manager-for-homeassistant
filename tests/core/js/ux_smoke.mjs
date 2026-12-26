// DOM-stub test of the declutter primitives of www/hydroponics-shared.js (stage UX): the info button (aria, open and close by click,
// Escape and a press outside), the badge tones and the details with a remembered state. Run by tests/core/test_stage_ux.py (needs node).
import { pathToFileURL } from "node:url";
import path from "node:path";

const listeners = new Map();
const addL = (target, type, fn) => { if (!listeners.has(target)) listeners.set(target, []); listeners.get(target).push([type, fn]); };
const delL = (target, type, fn) => { const l = listeners.get(target) || []; const i = l.findIndex(([t, f]) => t === type && f === fn); if (i >= 0) l.splice(i, 1); };
const fire = (target, type, ev = {}) => { for (const [t, f] of [...(listeners.get(target) || [])]) if (t === type) f({ type, target, ...ev }); };
const count = (target, type) => (listeners.get(target) || []).filter(([t]) => t === type).length;

class Node {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.attrs = {}; this.children = []; this.style = {}; this.parentNode = null;
    this._text = ""; this.className = ""; this.hidden = false; this.open = false; this.id = "";
  }
  get classList() {
    const self = this;
    const names = () => self.className.split(/\s+/).filter(Boolean);
    return { add: (c) => { if (!names().includes(c)) self.className = [...names(), c].join(" "); }, remove: (c) => { self.className = names().filter((x) => x !== c).join(" "); }, contains: (c) => names().includes(c) };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  appendChild(c) { c.parentNode = this; this.children.push(c); return c; }
  append(...cs) { for (const c of cs) this.appendChild(c); }
  addEventListener(t, f) { addL(this, t, f); }
  removeEventListener(t, f) { delL(this, t, f); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(""); }
  get isConnected() { return true; }
  get ownerDocument() { return globalThis.document; }
  contains(n) { return n === this || this.children.some((c) => c.contains(n)); }
  querySelector(sel) { const cls = sel.slice(1); const walk = (n) => { for (const c of n.children) { if (c.classList.contains(cls)) return c; const r = walk(c); if (r) return r; } return null; }; return walk(this); }
  getBoundingClientRect() { return { left: 20, top: 20, right: 52, bottom: 52, width: 32, height: 32 }; }
  get offsetWidth() { return 200; }
  get offsetHeight() { return 80; }
  matches() { return true; }
  focus() { this.focused = true; }
  composedPath() { return []; }
}
const store = new Map();
globalThis.document = { createElement: (tag) => new Node(tag), addEventListener: (t, f) => addL(globalThis.document, t, f), removeEventListener: (t, f) => delL(globalThis.document, t, f) };
globalThis.window = {
  innerWidth: 390, innerHeight: 800,
  addEventListener: (t, f) => addL(globalThis.window, t, f), removeEventListener: (t, f) => delL(globalThis.window, t, f),
  matchMedia: () => ({ matches: true }),
  localStorage: { getItem: (k) => (store.has(k) ? store.get(k) : null), setItem: (k, v) => { store.set(k, v); } },
};

const dir = path.resolve(process.argv[2]);
const S = await import(pathToFileURL(path.join(dir, "hydroponics-shared.js")).href);
const fail = (m) => { console.error("FAIL: " + m); process.exit(1); };
const need = (cond, m) => { if (!cond) fail(m); };

for (const name of ["hmInfoButton", "hmInfoAdd", "hmBadge", "hmDetails", "HM_UX_CSS", "HM_BADGE_TONES"]) need(S[name] !== undefined, `shared module exports ${name}`);
need(JSON.stringify(S.HM_BADGE_TONES) === JSON.stringify(["ok", "warn", "bad", "info", "estimated", "unknown"]), "the six badge tones");
for (const sel of [".info-btn", ".info-pop", ".badge-estimated", ".badge-unknown", ".ux-details", ".info-corner"]) need(S.HM_UX_CSS.includes(sel), `css has ${sel}`);
need(/prefers-color-scheme|--hm-pop-bg/.test(S.HM_UX_CSS) && S.HM_UX_CSS.includes("--hm-pop-bg"), "the popover colours come from tokens (light and dark)");
need(/max-width: min\(/.test(S.HM_UX_CSS), "the popover has a max-width");

// badge
for (const tone of S.HM_BADGE_TONES) need(S.hmBadge("x", tone).className === `badge badge-${tone}`, `badge tone ${tone}`);
need(S.hmBadge("x", "nonsense").className === "badge badge-info", "an unknown tone falls back to info");
need(S.hmBadge("geschätzt", "estimated").textContent === "geschätzt", "the badge shows its word");

// info button
const info = S.hmInfoButton(["Erster Absatz", "Zweiter Absatz"], { label: "Mehr dazu" });
const btn = info.children[0];
const pop = info.children[1];
need(btn.tagName === "BUTTON" && btn.getAttribute("type") === null && btn.type === "button", "a real button of type button");
need(btn.getAttribute("aria-label") === "Mehr dazu", "aria-label from the caller");
need(btn.getAttribute("aria-expanded") === "false" && btn.getAttribute("aria-controls") === pop.id && pop.id, "aria-expanded and aria-controls");
need(pop.hidden === true, "closed at first");
need(pop.children.length === 2 && pop.textContent === "Erster AbsatzZweiter Absatz", "the popover holds both paragraphs");
S.hmInfoAdd(info, "Dritter");
need(pop.children.length === 3, "hmInfoAdd appends a paragraph");
fire(btn, "click");
need(pop.hidden === false && btn.getAttribute("aria-expanded") === "true", "a click opens it");
need(count(globalThis.document, "keydown") === 1 && count(globalThis.document, "pointerdown") === 1, "the document listeners exist only while it is open");
fire(globalThis.document, "keydown", { key: "Enter" });
need(pop.hidden === false, "another key leaves it open");
fire(globalThis.document, "keydown", { key: "Escape" });
need(pop.hidden === true && btn.getAttribute("aria-expanded") === "false" && btn.focused, "Escape closes it and returns the focus to the button");
need(count(globalThis.document, "keydown") === 0 && count(globalThis.document, "pointerdown") === 0, "the document listeners are gone again");
fire(btn, "click");
fire(globalThis.document, "pointerdown", { composedPath: () => [info] });
need(pop.hidden === false, "a press inside keeps it open");
fire(globalThis.document, "pointerdown", { composedPath: () => [] });
need(pop.hidden === true, "a press outside closes it");
fire(btn, "click");
fire(btn, "click");
need(pop.hidden === true, "a second click closes it");
fire(info, "mouseenter");
need(pop.hidden === false, "hover opens it on a pointer device");
fire(info, "mouseleave");
await new Promise((r) => setTimeout(r, 260));
need(pop.hidden === true, "leaving the hover closes it again");
fire(info, "mouseenter");
fire(btn, "click");
fire(info, "mouseleave");
await new Promise((r) => setTimeout(r, 260));
need(pop.hidden === false, "a pinned popover stays when the pointer leaves");
info.hmClose();
need(pop.hidden === true, "it can be closed from outside");
need(pop.style.left !== undefined && Number.parseInt(pop.style.left, 10) >= 8, "the popover is placed inside the viewport");

// details
const body = new Node("p");
const d1 = S.hmDetails("Quellen", body, { id: "src", view: "library" });
need(d1.tagName === "DETAILS" && d1.open === false, "details are closed by default");
need(d1.children[0].tagName === "SUMMARY" && d1.children[0].textContent === "Quellen", "summary text");
need(d1.children[1].children[0] === body, "the body is inside");
d1.open = true;
fire(d1, "toggle");
need(JSON.parse(store.get("hydroponics_manager.details"))["library.src"] === true, "the state is stored per view and id");
need(S.hmDetails("Quellen", body, { id: "src", view: "library" }).open === true, "the state is remembered");
need(S.hmDetails("Quellen", body, { id: "src", view: "growth" }).open === false, "another view has its own state");
need(S.hmDetails("Offen", body, { id: "o", view: "x", open: true }).open === true, "open by option");
const d3 = S.hmDetails("Quellen", body, { id: "src", view: "library" });
d3.open = false;
fire(d3, "toggle");
need(S.hmDetails("Quellen", body, { id: "src", view: "library" }).open === false, "closing is remembered too");
// storage that throws or holds garbage must not break anything
const saved = globalThis.window.localStorage;
globalThis.window.localStorage = { getItem: () => { throw new Error("blocked"); }, setItem: () => { throw new Error("blocked"); } };
const d4 = S.hmDetails("Q", body, { id: "z", view: "v" });
d4.open = true;
fire(d4, "toggle");
need(d4.open === true, "blocked storage does not break the details");
globalThis.window.localStorage = { getItem: () => "{not json", setItem: () => {} };
need(S.hmDetails("Q", body, { id: "z", view: "v" }).open === false, "garbage in storage means closed");
globalThis.window.localStorage = saved;

console.log("OK ux primitives");
