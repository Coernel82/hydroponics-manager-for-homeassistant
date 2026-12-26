// Stage 3D: pure checks of www/hydroponics-scene3d.js without a browser (three.js is not loaded; only the plain-number part
// runs): the exports, the one mapping from the greenhouse frame to three.js, and the acceptance check that the first camera
// of the 3D view shows the compass rose and the sun where the perspective drawing (hmRenderScene) shows them.
// Run by tests/core/test_stage_3d.py: node scene3d_check.mjs <www dir>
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
}
globalThis.document = { createElementNS: (ns, tag) => new Node(tag), createElement: (tag) => new Node(tag), createTextNode: (t) => { const n = new Node("#text"); n._text = t; return n; } };
globalThis.window = { innerWidth: 800, innerHeight: 900, addEventListener() {}, removeEventListener() {} };

const dir = path.resolve(process.argv[2]);
const S = await import(pathToFileURL(path.join(dir, "hydroponics-shared.js")).href);
const M = await import(pathToFileURL(path.join(dir, "hydroponics-scene3d.js")).href);
let failures = 0;
const fail = (m) => { console.error("FAIL: " + m); failures += 1; };
const near = (a, b, tol, what) => { if (!(Math.abs(a - b) <= tol)) fail(`${what}: ${a} != ${b}`); };

for (const name of ["hm3dMount", "hm3dMap", "hm3dUnmap", "hm3dPlanDir", "hm3dSkyDir", "hm3dBearing", "hm3dLayout", "hm3dStarList", "hm3dStarColour", "hm3dLoadThree"]) {
  if (typeof M[name] !== "function") fail(`missing export ${name}`);
}

// the mapping: (x, y, z) -> (x, z, -y), its inverse, handedness kept (x' cross y' = z' for the images of the greenhouse axes)
const X = M.hm3dMap(1, 0, 0);
const Y = M.hm3dMap(0, 1, 0);
const Z = M.hm3dMap(0, 0, 1);
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const XY = cross(X, Y);
if (XY.some((v, i) => Math.abs(v - Z[i]) > 1e-12)) fail(`mapping mirrors: ${XY} vs ${Z}`);
if (Z[1] !== 1) fail("greenhouse z must be three.js up (+y)");
const back = M.hm3dUnmap(...M.hm3dMap(1.5, -2.25, 0.75));
if (back.join() !== "1.5,-2.25,0.75") fail(`unmap: ${back}`);

// compass: north lies at the heading -compass_angle, plan direction (cos c, sin c) (core/scene.py); bearing round trip
for (const c of [0, 37, 126, 270.5]) {
  const n = M.hm3dPlanDir(c, 0);
  near(n[0], Math.cos((c * Math.PI) / 180), 1e-12, `north x (c=${c})`);
  near(n[1], Math.sin((c * Math.PI) / 180), 1e-12, `north y (c=${c})`);
  for (const az of [0, 45, 90, 181, 300]) {
    near(M.hm3dBearing(c, M.hm3dSkyDir(c, az, 20)), az % 360, 1e-9, `bearing round trip (c=${c}, az=${az})`);
    // the plan heading of a compass direction gives the same bearing as the drawing's rule (hmBearing)
    near(S.hmBearing(c, az - c), az % 360, 1e-9, `hmBearing (c=${c}, az=${az})`);
  }
  // east is clockwise from north seen from above: N x up = E in three.js (y up)
  const N3 = M.hm3dSkyDir(c, 0, 0);
  const E3 = M.hm3dSkyDir(c, 90, 0);
  const NxUp = cross(N3, [0, 1, 0]);
  if (NxUp.some((v, i) => Math.abs(v - E3[i]) > 1e-12)) fail(`east is not clockwise from north (c=${c})`);
}

// stars: only a computed answer with a list; colour from B-V
if (M.hm3dStarList(null).length !== 0) fail("stars without an answer");
if (M.hm3dStarList({ stars: { status: "unknown", value: null } }).length !== 0) fail("stars of an unknown answer");
const list = M.hm3dStarList({ stars: { status: "estimated", value: { stars: [{ id: "a", azimuth: 10, elevation: 20, magnitude: 1, bv: 0.6 }, { id: "b", azimuth: 10, elevation: -1, magnitude: 1, bv: 0 }] } } });
if (list.length !== 1) fail(`star list: ${list.length}`);
const blue = M.hm3dStarColour(-0.3);
const red = M.hm3dStarColour(1.6);
if (!(blue[2] > blue[0] && red[0] > red[2])) fail(`star colours ${blue} ${red}`);

// acceptance: the first camera of the 3D view against the perspective drawing, all four turns
const scene = {
  at: "2026-11-03T11:00:00+00:00",
  greenhouse: { id: "g", name: "G", floor_plan: [[0, 0], [4, 0], [4, 3], [0, 3]], eave_height_m: 2, ridge_height_m: 2.6, roof: { shape: "gable", ridge_axis: "x" }, compass_angle: 126, surfaces: [] },
  container_types: [{ id: "t", name: "T", layout: "ring", body: { shape: "cylinder", diameter_m: 0.2, height_m: 1, complete: true } }],
  spots: [{ id: "s", name: "Tower", x: 1, y: 1, z: 0, heading: 0, container_type_id: "t" }],
  slots: [], lights: [],
};
const t = { ...S.HM_TEXT.en };
for (let rotation = 0; rotation < 4; rotation++) {
  const camH = ((45 + 90 * rotation) * Math.PI) / 180;
  const viewBearing = S.hmBearing(126, (camH * 180) / Math.PI);
  const sky = { sky: { phase: "day" }, sun: { azimuth: (viewBearing + 20) % 360, elevation: 8 }, weather: null };
  const drawn = S.hmRenderScene({ scene, sky, t, states: {}, lang: "en", look: "light", rotation, widthPx: 800, heightPx: 600, options: {} });
  const L = M.hm3dLayout({ scene, sky, options: {}, rotation, t });
  // the 3D camera in three.js coordinates and the drawing's focal length (100 user units per metre at the target)
  const pos = L.camera.position;
  const tgt = L.camera.target;
  const f = [tgt[0] - pos[0], tgt[1] - pos[1], tgt[2] - pos[2]];
  const fl = Math.hypot(...f);
  const fwd = f.map((v) => v / fl);
  const r0 = cross(fwd, [0, 1, 0]);
  const rl = Math.hypot(...r0);
  const right = r0.map((v) => v / rl);
  const up = cross(right, fwd);
  const F = 100 * fl;
  const project = (d) => { const zc = d[0] * fwd[0] + d[1] * fwd[1] + d[2] * fwd[2]; return [(F * (d[0] * right[0] + d[1] * right[1] + d[2] * right[2])) / zc, (-F * (d[0] * up[0] + d[1] * up[1] + d[2] * up[2])) / zc]; };
  const walk = (n, out) => { out.push(n); for (const c of n.children) walk(c, out); return out; };
  const nodes = walk(drawn.svg, []);
  // the sun: same place on the screen (the drawing puts it at its direction through the same camera)
  const disc = nodes.find((n) => n.attrs["data-body"] === "sun");
  if (!disc) { fail(`rotation ${rotation}: the drawing shows no sun`); continue; }
  const sunPx = project(M.hm3dSkyDir(126, sky.sun.azimuth, sky.sun.elevation));
  near(sunPx[0], Number(disc.attrs.cx), 0.15, `rotation ${rotation}: sun x`);
  near(sunPx[1], Number(disc.attrs.cy), 0.15, `rotation ${rotation}: sun y`);
  // the compass rose: the letters N and S stand where the drawing writes them
  for (const key of ["n", "s"]) {
    const letter = nodes.find((n) => n.tag === "text" && n._text === t.sc_compass[key] && Number(n.attrs["font-size"]) > 0 && n.attrs["text-anchor"] === "middle");
    if (!letter) { fail(`rotation ${rotation}: no letter ${key}`); continue; }
    const d = M.hm3dPlanDir(126, key === "n" ? 0 : 180);
    const p = [L.rose.rc[0] + d[0] * L.rose.roseR * 1.45, L.rose.rc[1] + d[1] * L.rose.roseR * 1.45, 0];
    const q = M.hm3dMap(...p);
    const px = project([q[0] - pos[0], q[1] - pos[1], q[2] - pos[2]]);
    near(px[0], Number(letter.attrs.x), 0.15, `rotation ${rotation}: letter ${key} x`);
    near(px[1], Number(letter.attrs.y), 0.15, `rotation ${rotation}: letter ${key} y`);
  }
}

// Quality levels: detection from the device facts, the choice (manual / measured / detected) and the level table
{
  const D = M.hm3dDetectQuality;
  const eq = (a, b, what) => { if (a !== b) fail(`quality: ${what}: ${a} != ${b}`); };
  eq(D({ renderer: "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device))", cores: 16, memory: 8, touch: false, dpr: 1, width: 1920, height: 1080 }).level, "low", "software renderer");
  eq(D({ renderer: "ANGLE (NVIDIA, NVIDIA GeForce RTX 3070)", cores: 16, memory: 8, touch: false, dpr: 1, width: 2560, height: 1440 }).level, "high", "desktop with a graphics card");
  eq(D({ renderer: "Mali-G52", cores: 8, memory: 4, touch: true, dpr: 2, width: 412, height: 915 }).level, "medium", "mid-range phone");
  eq(D({ renderer: "Adreno (TM) 506", cores: 8, memory: 2, touch: true, dpr: 2.6, width: 360, height: 760 }).level, "low", "old phone");
  eq(D({ renderer: null, cores: null, memory: null, touch: false, dpr: 1, width: null, height: null }).level, "low", "nothing known");
  const R = M.hm3dResolveQuality;
  eq(R({ mode: "high", auto: { level: "low" } }).source, "manual", "manual wins");
  eq(R({ mode: "auto", auto: { level: "low", ms: 50, verified: false } }).bench, true, "stepped-down level is timed again");
  eq(R({ mode: "auto", auto: { level: "medium", ms: 20, verified: true } }).bench, false, "verified level is not timed");
  for (const level of M.QUALITY_LEVELS) {
    M.hm3dApplyQuality(level);
    eq(M.VIEW3D.antialias, level !== "low", `${level} antialias`);
  }
  M.hm3dApplyQuality("high");
  eq(M.VIEW3D.shadowMap, 2048, "high restores the table");
  eq(M.VIEW3D.lampLights, 6, "high restores the lamp lights");
}

// Technology area (stage 5): the schematic grid beside the greenhouse, from the answer's lanes, columns and rows only
{
  const G = M.hm3dTechGrid;
  const eq = (a, b, what) => { if (Math.abs(a - b) > 1e-9) fail(`tech grid: ${what}: ${a} != ${b}`); };
  if (G(null, { lights: [] }, { x0: 5, y0: 0 }) !== null) fail("tech grid: nothing to show must give null");
  const tech = {
    lanes: [{ id: "c1", kind: "circuit", name: "A", columns: 3, rows: 2, node_ids: ["tank:1", "pump:1", "sensor:1"] }],
    nodes: [{ id: "tank:1", kind: "tank", column: 1, row: 0 }, { id: "pump:1", kind: "pump", column: 2, row: 0 }, { id: "sensor:1", kind: "sensor", column: 1, row: 1 }],
    edges: [],
  };
  const g = G(tech, { lights: [{ id: "L1", name: "Lamp" }] }, { x0: 5, y0: 1 });
  const C = M.VIEW3D.techCell;
  const P = M.VIEW3D.techPad;
  eq(g.nodes.get("tank:1").x, 5 + P + 1.5 * C, "tank x from its column");
  eq(g.nodes.get("sensor:1").y, 1 + P + 1.5 * C, "sensor y from its row");
  eq(g.nodes.get("lamp:L1").y, 1 + P + 2 * C + M.VIEW3D.techLaneGap + 0.5 * C, "the lamps lane follows the circuit lane");
  if (g.lanes.length !== 2 || g.lanes[1].kind !== "lamps") fail("tech grid: lanes");
  const L0 = M.hm3dLayout({ scene: { greenhouse: null, spots: [], slots: [], lights: [] }, rotation: 0 });
  if (L0.tech !== null) fail("tech grid: a layout without `tech` has no area");
}

if (failures) process.exit(1);
console.log("OK");
