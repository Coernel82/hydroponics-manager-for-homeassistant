// Hydroponics Manager - realistic WebGL view of the greenhouse (stage 3D, owner decision 2026-11-03: "3D (realistisch)").
//
// Takes the same input as hmRenderScene (hydroponics-shared.js): the answers of `greenhouse_scene` and `sky_state`, the display
// options, the live states of the lamps, the texts `t`, `lang` and `look`; plus the answer of `star_positions` (`stars`), the
// turn (`rotation`), the open container (`spotId`, `slotId`) and the callbacks `onSpot`, `onSlot`, `onView`; for the 3D hub
// (stage 3) `glowSlots` (slot ids ringed green: fitting free slots or move targets), `dragSlots` (slots that can be dragged in a
// container's view) and `onSlotDrop(from, to)` (a slot was dropped on another one; the panel asks before it writes); stage 4
// `slotTints` ({slot id: CSS colour, or "" for "value unknown"}: the view filter's halo; the panel owns values and legend); stage 5
// the technology area beside the greenhouse: `tech` (the answer of `technology_schematic`, live states, read only), `techOpen`
// (the camera is on the area), `techPickId` (the node whose bubble is open) and the callbacks `onTechOpen`, `onTechPick(id)`.
// The area is a schematic grid built from the answer's own lanes, columns and rows (decision 224): no place is invented. It draws only
// what these answers hold: a size that is not stored stays a dashed outline, as in the drawing, and nothing is guessed.
//
// three.js (www/vendor/three.min.js, MIT) is loaded by a dynamic import the first time a view is mounted, so no other view ever
// downloads it. One function maps the greenhouse frame to three.js (hm3dMap); every position and direction goes through it.
// The view renders on demand (camera moves, new data, a new size): there is no animation loop. dispose() frees everything
// (geometries, materials, textures, the renderer and its WebGL context, observers and listeners).
//
//   const view = await hm3dMount(holder, input);   // throws an Error with code "webgl2" without WebGL 2
//   view.update(input); view.reset(); view.dispose();

const HERE = new URL(import.meta.url);
const SHARED = await import(new URL(`./hydroponics-shared.js${HERE.search}`, HERE).href);
const {
  SCENE_LOOKS, SKY_COLOURS, SKY_DARK_PHASES, SCENE_DIRS, SCENE_STYLE, SCENE_GLOW, hmFinite, hmFmt, hmLampState, hmLightColour,
  hmSceneBody, hmSceneExtent, hmPerspPose, hmGravelRing, hmSlotRadius, hmRosePlace, hmLeafScale, hmHashTurn, hmTechTitle, hmTechValue,
} = SHARED;

// Developer defaults of the WebGL view (stage 3D): drawing aids, not physics. Changeable here.
export const VIEW3D = {
  skyRadius: 400, // m: the sky dome; sun, moon, their paths and the stars sit just inside it (the camera's far plane is 1.5 x)
  near: 0.05, // m: the camera's near plane
  polarMargin: 0.03, // rad: the camera stays this far above the horizontal through its target, so never below the ground
  minDistance: 0.25, // m: closest zoom
  maxDistanceRd: 9, // farthest zoom in ground radii
  fitMargin: 1.05, // the first picture holds the ground disc, the compass rose, the house, sun and moon with 5 % room
  fovMin: 30, // degrees: the vertical field of view follows the width of the box, within these limits
  fovMax: 75,
  skyFov: 40, // degrees: the first picture grows up to this height to show the sun or the moon, not further
  pixelRatioMax: 2,
  // the quality levels (see QUALITY below) set these; the values here are the "high" level
  antialias: true, // multisampling of the canvas (a WebGL context is made with it or without)
  shadows: true, // the sun's shadow map
  lampShadows: true, // a shadow map per lamp light
  domeSegments: [96, 48], // the sky dome's sphere
  cloudSegments: [64, 32], // the cloud dome's sphere
  cylinderSegments: 40, // a round container
  leafSegments: [12, 8], // a leaf's ellipsoid
  cloudTexels: [1536, 384], // the baked cloud field
  // the lit picture is compressed by a tone curve instead of clipping to white ("neutral" = Khronos PBR Neutral, "aces",
  // "agx" or "none"); flat colours of the drawing's palette (sky, lines, markers, labels) are never tone mapped
  toneMapping: "neutral",
  exposure: 1.0,
  shadowMap: 2048, // px: size of the sun's shadow map
  shadowSoft: 3, // softness of the sun's shadow edges (filter radius in texels of the shadow map)
  glassGloss: 0.6, // strength of the sky's reflection on the glazing (times envIntensity; less keeps the inside visible)
  sun: 6, // intensity of the sun at full height (above VIEW3D.sunFull degrees)
  sunRamp: 2, // degrees: the sun's light fades in over its first degrees above the horizon (no jump at sunrise)
  sunLow: 0.35, // share of the full intensity at the horizon (the long way through the air) ...
  sunFull: 20, // ... rising to the full intensity at this elevation (degrees)
  // colour of the direct sun light by elevation (degrees): deep orange-red at the horizon, orange, warm white, white by day;
  // the sky's light takes up to VIEW3D.ambientWarm of this colour when the sun is low (the evening red tints the whole scene)
  sunColour: [[0, "#ff7a2e"], [5, "#ffa857"], [12, "#ffdcae"], [30, "#ffffff"]],
  ambientWarm: 0.3,
  // the glow of the sky around the sun: colour by elevation and its share (1 = full) by elevation, from -8 degrees (a dying
  // glow at the horizon after sunset) over the horizon to a faint halo by day; spread as an angle (radians) along the horizon
  // (the glow is wider than high: its height is the spread divided by sunGlowFlat)
  sunGlowColour: [[-8, "#ff5a3c"], [0, "#ff8a4a"], [8, "#ffc27a"], [25, "#fff3dc"]],
  sunGlow: [[-8, 0], [0, 1], [25, 0.3]],
  sunGlowSpread: 0.75,
  sunGlowFlat: 2.2,
  sunGlowBand: 0.3, // radians: the wide band of the glow fades with the height above the horizon over this angle
  overcast: 0.35, // share of the sun's light under clouds, rain, snow or fog (no cast shadow then, as in the drawing) ...
  thunder: 0.2, // ... and under a thunderstorm
  overcastAmbient: 1.15, // the sky's diffuse light under clouds (the whole sky lights) ...
  fogAmbient: 1.6, // ... and in fog (a bright white sky all around)
  moon: 0.45, // intensity of the full moon's light (times the lit fraction), only when the sun is down
  studio: 2.0, // intensity of the soft light from the front right when the sun cannot be placed (compass angle unknown)
  // the sky's diffuse light per sky phase (its colour is the horizon colour of the palette, a little whitened); the colours of
  // the dark look already carry the night, so its light is raised by ambientDarkLook
  ambient: { day: 0.35, golden_hour: 2.0, blue_hour: 1.2, nautical_twilight: 1.5, astronomical_twilight: 1.8, night: 2.0, none: 0.35 },
  ambientDarkLook: 1.6,
  ambientWhite: 0.55, // share of white mixed into the sky light's colour (a pure palette colour would tint everything)
  contactShadow: 0.3, // darkness of the soft shadow at the foot of a container (ambient occlusion), 60 % under a dark sky
  // weather on the house: a wet ground darkens and shines (share of the colour kept, roughness), droplets on the glazing
  // repeat every rainTile metres, snow lies snowDepth metres thick on the roof with a lumpy edge hanging over the eave
  wet: { ground: 0.8, paving: 0.7, roughness: 0.8 }, // (a wet ground under clouds shows the sky's sheen, no sun glint)
  rainTile: 0.6,
  snowDepth: 0.05,
  snowOverhang: 0.06,
  fogDome: 0.7, // share of the fog colour in the sky under fog (the dome is far away)
  glass: 0.18, // opacity of the clear glazing (70 % of it under a dark sky, as in the drawing)
  envIntensity: 0.5, // strength of the sky's light and reflections from its environment map (frames, plastic, glass, floor)
  frameRadius: 0.018, // m: radius of an aluminium profile along an edge of the house
  floorLift: 0.006, // m: layers on the ground stacked by a few millimetres, so they do not flicker into each other
  // grow lamps are never drawn themselves (owner 2026-11-04: no cone of light): a spot light per lit lamp and container shows
  // them only on what they light, the colour and brightness of the containers and of the floor around them
  lampLights: 6, // at most this many spot lights (lamp and container pairs); more lamps light nothing in the picture
  lampLux: 6, // light falling on the lit container at full brightness (the sun at full height gives 3.2; a lamp is close)
  lampHouseLux: 1.6, // the same on the floor below a lamp over the whole greenhouse
  lampAbove: 0.3, // m: a lamp without a stored position hangs this far above its container's top ...
  lampAside: 0.8, // m: ... and this far beyond its rim, towards the front right of the first view (the drawing's light rule)
  lampHouseHeight: 2, // m: height of a lamp over the whole greenhouse without a stored position or eave height
  markerLift: 0.004, // m: a slot marker with a direction lies this far outside the body surface (flat on it)
  lampShadowMap: 512, // px: size of a lamp's shadow map
  sunSize: 0.075, // size of the sun disc (and its halo) as a share of the sky radius
  moonSize: 0.06,
  starPx: [5, 4, 3, 2.2], // px: size of a star by magnitude class (below 1, 1 to 2, 2 to 3, fainter)
  starMag: [1, 2, 3],
  starAlpha: [1, 0.5], // opacity of the brightest and of the faintest star (linear in magnitude between -1.5 and 4)
  starMagRange: [-1.5, 4],
  // clouds (developer defaults of the drawing): a baked field of domain-warped noise on a flat layer. The weather entity's
  // cloud_coverage sets how much of the sky it covers; categories whose cover the entity does not say fall back to coverOf (percent).
  coverOf: { clear: 0, partly_cloudy: 40, cloudy: 85, rain: 95, snow: 95, thunder: 100, fog: 0, wind: 20 },
  cloudFrom: 8, // percent cover from which clouds are drawn
  cloudMean: 0.47, // the noise's mean and spread: they turn a cover into a threshold (checked against the baked field, see cloudStats)
  cloudSpread: 0.115,
  cloudShift: -0.05,
  cloudScale: 0.75, // size of the cloud features on the layer
  cloudStep: 0.11, // layer units between the taps that shade a cloud from the sun
  rays: true, // god rays
  flare: true, // lens flare
  flareStrength: 0.5,
  greyFrom: 60, // percent cover from which the daytime sky greys, to greyMax (greyThunder under a thunderstorm) at 100 %
  greyMax: 0.6,
  greyThunder: 0.85,
  flyMs: 650, // ms: the camera flight into a container and back
  focusBlurPx: 5, // px: blur of everything around the container in focus
  focusDim: 0.45, // brightness of everything around it (1 = unchanged)
  rayStrength: 0.9, // strength of the god rays at their best (low sun, broken cloud)
  fadeS: 0.9, // s: a blocker that appears or goes while the camera is already there fades in this time
  fadeNear: 4.5, // m: a blocker fades out as it comes this close to the camera, and is gone when the camera touches it
  focusReach: 0.3, // m: the line of sight to the container is kept free this far around its centre line (more for big containers)
  fogBanks: 18, // soft banks of ground fog around the house
  bolts: 2, // lightning bolts under a thunderstorm
  rain: 500, // drops (lines) or flakes in the air around the house
  labelPx: 13, // px: text size of the labels
  clickPx: 6, // px: a press that moves less than this is a click (more is a drag that turns the view)
  clickMs: 700,
  bubbleGap: 14, // px: between the chosen slot and the tip of the panel's speech bubble
  bubbleSheetPx: 520, // px: a picture narrower than this shows the bubble as a sheet at its bottom edge, not floating
  bubbleMargin: 8, // px: the floating bubble keeps this distance from the edges of the picture
  dueColour: "#b45309", // the amber of the panel's "today" count: a task is due at this slot or container
  glowColour: "#15803d", // green ring: a fitting free slot of the placement mode or a target of a move (white on it 5.0:1)
  // the technology area (stage 5, decision 224): a schematic grid beside the greenhouse; all developer defaults of the drawing
  // (metres in the picture, not sizes or places of the real parts)
  techGap: 1.5, // from the greenhouse (its floor plan, else its containers) to the area, along the greenhouse x axis
  techCell: 0.9, // one column / one row of the grid
  techLaneGap: 0.45, // between two lanes
  techPad: 0.35, // the margin of the area's pad
  techTilt: 52, // degrees over the horizon from which the camera looks at the area
  techState: { on: "#16a34a", off: "#64748b", ok: "#0284c7", unknown: "#d97706", unassigned: "rgba(148,163,184,0.35)", unavailable: "rgba(168,162,158,0.55)" },
  techFlow: { flowing: "#16a34a", idle: "#94a3b8", unknown: "#d97706" },
};

// ---- Quality levels (owner wish 2026-11-20: three levels so that the view runs smoothly on every device) --------------------------
// "high" is the table above; the other two switch cost off or down. All numbers are developer defaults (drawing aids, not physics).
// The level is chosen per device: manual (the panel's setting, kept in the browser), else measured (a short timing after the first
// picture), else detected from the device (hm3dDetectQuality). A change of level mounts the view again (the canvas' multisampling
// is fixed when the WebGL context is made).
export const QUALITY_LEVELS = ["low", "medium", "high"];
export const QUALITY = {
  low: {
    antialias: false, pixelRatioMax: 1, shadows: false, lampShadows: false, lampLights: 2, shadowMap: 512, lampShadowMap: 128,
    rays: false, flare: false, rain: 120, fogBanks: 5, bolts: 1, focusBlurPx: 0,
    domeSegments: [32, 16], cloudSegments: [24, 12], cylinderSegments: 16, leafSegments: [6, 4], cloudTexels: [768, 192],
  },
  medium: {
    antialias: true, pixelRatioMax: 1.5, shadows: true, lampShadows: true, lampLights: 3, shadowMap: 1024, shadowSoft: 2, lampShadowMap: 256,
    rays: false, flare: true, rain: 250, fogBanks: 10, bolts: 2, focusBlurPx: 3,
    domeSegments: [64, 32], cloudSegments: [48, 24], cylinderSegments: 28, leafSegments: [8, 6], cloudTexels: [1024, 256],
  },
  high: {},
};
const HIGH = { ...VIEW3D }; // (a copy of the table's values: "high" restores them)
const BENCH_SLOW_MS = 34; // developer default: a frame slower than this (below 30 per second while turning) is too slow for the level
const BENCH_FRAMES = 4;
const FADE_IN = 0.3; // an object nearer to the line of sight than this many reaches (VIEW3D.focusReach) is fully faded out ...
const FADE_OUT = 2.2; // ... one farther than this many is not faded at all; between the two the opacity follows the distance smoothly

// Puts a level into VIEW3D (the unnamed level means "high").
export function hm3dApplyQuality(level) {
  Object.assign(VIEW3D, HIGH, QUALITY[level] || {});
  CLOUD_RT = [...VIEW3D.cloudTexels];
  return QUALITY_LEVELS.includes(level) ? level : "high";
}

// What the browser tells about the device, for the detection (no GPU context is kept: a throw-away one reads the renderer's name).
let probed = null;
export function hm3dProbeDevice() {
  if (probed) return probed;
  const nav = typeof navigator === "object" && navigator ? navigator : {};
  const win = typeof window === "object" && window ? window : {};
  const coarse = Boolean(win.matchMedia && win.matchMedia("(pointer: coarse)").matches);
  const env = {
    cores: Number(nav.hardwareConcurrency) || null,
    memory: Number(nav.deviceMemory) || null, // GB, rounded down to a power of two, 8 at most; missing in Firefox and Safari
    touch: coarse || Number(nav.maxTouchPoints) > 1,
    dpr: Number(win.devicePixelRatio) || 1,
    width: win.screen ? Number(win.screen.width) || null : null,
    height: win.screen ? Number(win.screen.height) || null : null,
    renderer: null,
  };
  try {
    const c = document.createElement("canvas");
    const g = c.getContext("webgl2");
    if (g) {
      const ext = g.getExtension("WEBGL_debug_renderer_info");
      env.renderer = String(ext ? g.getParameter(ext.UNMASKED_RENDERER_WEBGL) : g.getParameter(g.RENDERER) || "") || null;
      const lose = g.getExtension("WEBGL_lose_context");
      if (lose) lose.loseContext();
    }
  } catch (err) { /* no name: the other signals decide */ }
  probed = env;
  return env;
}

// The level a device should start at: points for cores, memory and the graphics chip, minus for a phone or tablet (small screen,
// touch) and a very large number of pixels; a software renderer is always "low". Returns { level, score, reasons } (reasons are
// codes that the panel translates: software, cores:N, memory:N, gpu:strong|weak|integrated, phone, pixels).
export function hm3dDetectQuality(env) {
  const reasons = [];
  const gpu = String(env.renderer || "");
  if (/swiftshader|llvmpipe|softpipe|software|basic render|microsoft basic/i.test(gpu)) return { level: "low", score: -9, reasons: ["software"] };
  let score = 0;
  const add = (n, why) => { score += n; reasons.push(why); };
  if (env.cores) { if (env.cores >= 8) add(2, `cores:${env.cores}`); else if (env.cores >= 4) add(1, `cores:${env.cores}`); else add(-1, `cores:${env.cores}`); }
  if (env.memory) { if (env.memory >= 8) add(2, `memory:${env.memory}`); else if (env.memory >= 4) add(1, `memory:${env.memory}`); else add(-2, `memory:${env.memory}`); }
  if (/rtx|gtx|geforce|radeon rx|radeon pro|arc a\d|apple m\d|apple gpu|adreno \(?[67]\d\d|mali-g(7|8|9)\d/i.test(gpu)) add(/rtx|gtx|geforce|radeon rx|radeon pro|apple m\d/i.test(gpu) ? 2 : 1, "gpu:strong");
  else if (/adreno \(?[2-5]\d\d|mali-(td|4dd|g3d|g51)|powervr|videocore|intel.*(hd|uhd) graphics [2-5]\d{2}\b|intel.*gma/i.test(gpu)) add(-2, "gpu:weak");
  else if (/intel/i.test(gpu)) add(-1, "gpu:integrated");
  const short = Math.min(env.width || 9999, env.height || 9999);
  const phone = env.touch && short < 900;
  if (phone) add(-2, "phone");
  const pixels = (env.width || 0) * (env.height || 0) * env.dpr * env.dpr;
  if (pixels > 8e6 && env.touch) add(-1, "pixels");
  return { level: score >= 3 ? "high" : score >= 1 ? "medium" : "low", score, reasons };
}

// How a mounted view got its level. `choice` is { mode: "auto" | a level, auto: a stored measurement { level, ms } or null }.
export function hm3dResolveQuality(choice) {
  const mode = choice && choice.mode;
  if (QUALITY_LEVELS.includes(mode)) return { level: mode, source: "manual", bench: false };
  const stored = choice && choice.auto;
  // (`verified` is false for a level that was only stepped down to: it is timed again, one step at a time)
  if (stored && QUALITY_LEVELS.includes(stored.level)) return { level: stored.level, source: "measured", ms: stored.ms ?? null, bench: stored.verified !== true };
  const env = hm3dProbeDevice();
  const found = hm3dDetectQuality(env);
  return { level: found.level, source: "detected", reasons: found.reasons, env, bench: true };
}

const DEG = Math.PI / 180;
let threeLoad = null;

// The three.js bundle: one dynamic import, cached; a failed load can be tried again later.
export function hm3dLoadThree() {
  if (!threeLoad) threeLoad = import(new URL(`./vendor/three.min.js${HERE.search}`, HERE).href).catch((err) => { threeLoad = null; throw err; });
  return threeLoad;
}

// ---- The one mapping from the greenhouse frame to three.js ----------------------------------------------------------------
// Greenhouse (core/scene.py): metres, x/y the floor plan, z up, right-handed; a heading turns clockwise from the x axis with the
// plan direction (cos h, -sin h); Greenhouse.compass_angle is the compass direction of the x axis. three.js: y up, right-handed.
// (x, y, z) -> (x, z, -y) keeps the handedness (x' cross -z' = +y'), so nothing is mirrored. hm3dUnmap is its inverse.
export function hm3dMap(x, y, z = 0) {
  return [x, z, -y];
}
export function hm3dUnmap(X, Y, Z) {
  return [X, -Z, Y];
}
// Plan direction (greenhouse frame) of a compass direction (0 = north, clockwise) when the x axis points to `compass`.
export function hm3dPlanDir(compass, azimuth) {
  const a = (azimuth - compass) * DEG;
  return [Math.cos(a), -Math.sin(a)];
}
// Unit vector (three.js) towards a point of the sky at azimuth/elevation (degrees, compass).
export function hm3dSkyDir(compass, azimuth, elevation) {
  const p = hm3dPlanDir(compass, azimuth);
  const e = elevation * DEG;
  return hm3dMap(p[0] * Math.cos(e), p[1] * Math.cos(e), Math.sin(e));
}
// Compass bearing (degrees) of a three.js direction (its horizontal part): the inverse of hm3dSkyDir.
export function hm3dBearing(compass, v) {
  const g = hm3dUnmap(v[0], v[1], v[2]);
  const heading = Math.atan2(-g[1], g[0]) / DEG;
  return (((compass + heading) % 360) + 360) % 360;
}

// What the picture shows and where its first camera stands, as plain numbers (no three.js): the same rules as hmRenderScene,
// so the first picture of the 3D view and the perspective drawing of the same turn agree (compass rose, sun, containers).
export function hm3dLayout(input) {
  const scene = input.scene || null;
  const sky = input.sky || null;
  const opts = input.options || {};
  const lookName = input.look === "dark" ? "dark" : "light";
  const look = SCENE_LOOKS[lookName];
  const gh = (scene && scene.greenhouse) || null;
  const compassKnown = Boolean(gh && hmFinite(gh.compass_angle));
  const c = compassKnown ? gh.compass_angle : 0;
  const rotation = (((Number(input.rotation) || 0) % 4) + 4) % 4;
  const camH = (45 + 90 * rotation) * DEG;
  const D = [Math.cos(camH), -Math.sin(camH)];
  const R = [D[1], -D[0]];
  const slots = (scene && scene.slots) || [];
  const spots = (scene && scene.spots) || [];
  const types = new Map(((scene && scene.container_types) || []).map((x) => [x.id, x]));
  const techOpen = input.spotId === TECH_ID;
  const detail = techOpen ? null : input.spotId ? spots.find((s) => s.id === input.spotId) || null : null;
  const shownSpots = detail ? [detail] : techOpen ? [] : spots;
  const bodies = new Map(shownSpots.map((s) => [s.id, hmSceneBody(s, types.get(s.container_type_id) || null, slots.filter((x) => x.spot_id === s.id))]));
  // the technology area (stage 5): beside the floor plan; without a schematic and without lamps nothing changes here
  const planPts = gh && Array.isArray(gh.floor_plan) && gh.floor_plan.length >= 3 ? gh.floor_plan.map((q) => [Number(q[0]), Number(q[1])]).filter((q) => q.every(Number.isFinite)) : null;
  const tech = input.tech ? hm3dTechGrid(input.tech, scene, hm3dTechBounds(planPts, spots)) : null;
  const techBody = tech ? { type: null, shape: "box", known: true, cx: tech.cx, cy: tech.cy, z0: 0, z1: tech.height, len: tech.len, wid: tech.wid, u: [1, 0], v: [0, 1], heading: 0, ext: Math.hypot(tech.len, tech.wid) / 2 } : null;
  if (techBody && !detail) bodies.set(TECH_ID, techBody);
  const ext = hmSceneExtent(gh, spots, techOpen && techBody ? { id: TECH_ID } : detail, bodies);
  let pose = hmPerspPose({ D, cx: ext.cx, cy: ext.cy, Rd: ext.Rd, bodies, gh, plan: ext.plan, detailBody: detail ? bodies.get(detail.id) : techOpen && techBody ? techBody : null });
  if (techOpen && techBody) {
    // the area is flat and wide: looked at from above (VIEW3D.techTilt over the horizon), not from eye height
    const d = Math.max(tech.len, tech.wid) * 1.25 + 1.5;
    const a = VIEW3D.techTilt * DEG;
    pose = { pos: [tech.cx - D[0] * d * Math.cos(a), tech.cy - D[1] * d * Math.cos(a), d * Math.sin(a)], dist: d, target: [tech.cx, tech.cy, 0.2], top: tech.height };
  }
  const rose = opts.compass !== false && compassKnown ? hmRosePlace(ext.cx, ext.cy, ext.Rd, D, R, Boolean(detail)) : null;
  const skyPhase = sky && sky.sky && sky.sky.phase ? sky.sky.phase : null;
  const skyOn = opts.sky_colour !== false && Boolean(skyPhase);
  const darkSky = skyOn && SKY_DARK_PHASES.has(skyPhase);
  // Field of view of the first picture: wide enough for the house (floor and top; without a plan the containers' circle),
  // the compass rose with its letters and the containers, and high enough for the sun and the moon when they stand in the picture's width (tangents of the
  // half angles in the first camera; greenhouse frame: forward f, right f x up, up r x f).
  const f = norm3([pose.target[0] - pose.pos[0], pose.target[1] - pose.pos[1], pose.target[2] - pose.pos[2]]);
  const rt = norm3([f[1], -f[0], 0]);
  const upc = [rt[1] * f[2] - rt[2] * f[1], rt[2] * f[0] - rt[0] * f[2], rt[0] * f[1] - rt[1] * f[0]];
  let tanH = 0.2;
  let tanV = 0.15;
  const see = (d) => {
    const zc = d[0] * f[0] + d[1] * f[1] + d[2] * f[2];
    if (zc < 0.1) return null;
    return [Math.abs(d[0] * rt[0] + d[1] * rt[1] + d[2] * rt[2]) / zc, Math.abs(d[0] * upc[0] + d[1] * upc[1] + d[2] * upc[2]) / zc];
  };
  const fitPoint = (x, y, z) => {
    const s = see([x - pose.pos[0], y - pose.pos[1], z - pose.pos[2]]);
    if (s) { tanH = Math.max(tanH, s[0]); tanV = Math.max(tanV, s[1]); }
  };
  if (ext.plan && !detail && !techOpen) for (const p of ext.plan) { fitPoint(p[0], p[1], 0); fitPoint(p[0], p[1], pose.top); }
  else if (!techOpen) for (let i = 0; i < 32; i++) fitPoint(ext.cx + ext.half * Math.cos((i * Math.PI) / 16), ext.cy + ext.half * Math.sin((i * Math.PI) / 16), 0);
  if (rose) for (let i = 0; i < 16; i++) fitPoint(rose.rc[0] + rose.roseR * 1.45 * Math.cos((i * Math.PI) / 8), rose.rc[1] + rose.roseR * 1.45 * Math.sin((i * Math.PI) / 8), 0);
  for (const b of bodies.values()) { fitPoint(b.cx, b.cy, b.z0); fitPoint(b.cx, b.cy, b.z1); }
  // the technology area's corners (its centre alone would let the house view cut it off)
  if (techBody) for (const [x, y] of [[tech.x0, tech.y0], [tech.x0 + tech.len, tech.y0], [tech.x0, tech.y0 + tech.wid], [tech.x0 + tech.len, tech.y0 + tech.wid]]) { fitPoint(x, y, 0); fitPoint(x, y, tech.height); }
  if (!detail && compassKnown && sky) {
    const discs = [];
    if (opts.sun !== false && sky.sun && hmFinite(sky.sun.azimuth) && hmFinite(sky.sun.elevation) && sky.sun.elevation > 0) discs.push(sky.sun);
    const moon = sky.moon && sky.moon.value;
    if (opts.moon !== false && moon && hmFinite(moon.azimuth) && hmFinite(moon.elevation) && moon.elevation > 0) discs.push(moon);
    for (const body of discs) {
      const s = see(hm3dUnmap(...hm3dSkyDir(c, body.azimuth, body.elevation)));
      // only when that keeps the vertical field of view within VIEW3D.skyFov (a high sun is reached by turning the view up)
      if (s && s[0] <= tanH && s[1] * 1.12 <= Math.tan((VIEW3D.skyFov * DEG) / 2)) tanV = Math.max(tanV, s[1] * 1.12);
    }
  }
  return {
    scene, sky, opts, look, lookName, gh, compassKnown, c, rotation, D, R, slots, spots, types, detail, shownSpots, bodies, ...ext, pose, rose, tech, techOpen,
    skyPhase, skyOn, darkSky, gl: darkSky ? SCENE_LOOKS.dark : look, skyCols: skyOn ? SKY_COLOURS[lookName][skyPhase] : look.neutralSky,
    fit: { tanH: tanH * VIEW3D.fitMargin, tanV: tanV * VIEW3D.fitMargin },
    camera: { position: hm3dMap(pose.pos[0], pose.pos[1], pose.pos[2]), target: hm3dMap(pose.target[0], pose.target[1], pose.target[2]) },
  };
}

// The id the technology area uses inside this module as a "spot" (focus, flights, fading); it never crosses to the panel.
const TECH_ID = "__hm_technology";

// The schematic grid of the technology area beside the greenhouse (decision 224): each lane of the `technology_schematic` answer is a
// block of its own columns and rows (each node in its (column, row) cell), the scene's grow lights a block "lamps" after them. The
// blocks are stacked along y in as many stacks side by side (along x) as keep the area about square. The area starts
// VIEW3D.techGap beyond the greenhouse's largest x. Plain numbers, no three.js; null without content.
export function hm3dTechGrid(tech, scene, bounds) {
  const C = VIEW3D.techCell;
  const G = VIEW3D.techLaneGap;
  const P = VIEW3D.techPad;
  const blocks = [];
  const answerLanes = tech && Array.isArray(tech.lanes) && Array.isArray(tech.nodes) ? tech.lanes : [];
  const byId = new Map(answerLanes.length ? tech.nodes.map((n) => [n.id, n]) : []);
  for (const lane of answerLanes) {
    const own = (lane.node_ids || []).map((id) => byId.get(id)).filter(Boolean);
    if (!own.length) continue;
    const items = own.map((n) => ({ id: n.id, node: n, col: Number(n.column) || 0, row: Number(n.row) || 0 }));
    blocks.push({ id: lane.id, kind: lane.kind, name: lane.name, ref: lane.ref || null, items,
      cols: Math.max(1, Number(lane.columns) || 1, ...items.map((i) => i.col + 1)), rows: Math.max(1, Number(lane.rows) || 1, ...items.map((i) => i.row + 1)) });
  }
  const lights = (scene && Array.isArray(scene.lights) ? scene.lights : []).filter((l) => l && l.id);
  if (lights.length) {
    const per = Math.min(lights.length, Math.max(3, ...blocks.map((b) => b.cols)));
    blocks.push({ id: "lamps", kind: "lamps", name: null, ref: null, cols: per, rows: Math.ceil(lights.length / per),
      items: lights.map((l, i) => ({ id: `lamp:${l.id}`, node: null, light: l, col: i % per, row: Math.floor(i / per) })) });
  }
  if (!blocks.length) return null;
  // the number of stacks that keeps the area closest to a square (the blocks keep their order, filled stack by stack)
  const total = blocks.reduce((n, b) => n + b.rows * C + G, 0);
  let best = null;
  for (let k = 1; k <= blocks.length; k++) {
    const stacks = [];
    let cur = [];
    let h = 0;
    for (const b of blocks) {
      const bh = b.rows * C + G;
      if (cur.length && h + bh > total / k + 1e-9 && stacks.length < k - 1) { stacks.push(cur); cur = []; h = 0; }
      cur.push(b);
      h += bh;
    }
    stacks.push(cur);
    const W = stacks.reduce((n, st) => n + Math.max(...st.map((b) => b.cols)) * C, 0) + (stacks.length - 1) * G;
    const H = Math.max(...stacks.map((st) => st.reduce((n, b) => n + b.rows * C, 0) + (st.length - 1) * G));
    const score = Math.abs(Math.log(Math.max(W, 0.1) / Math.max(H, 0.1)));
    if (!best || score < best.score - 1e-9) best = { score, stacks, W, H };
  }
  const lanes = [];
  const nodes = new Map();
  let x = bounds.x0 + P;
  for (const st of best.stacks) {
    let y = bounds.y0 + P;
    for (const b of st) {
      lanes.push({ id: b.id, kind: b.kind, name: b.name, ref: b.ref, x0: x, y0: y, rows: b.rows, cols: b.cols });
      for (const it of b.items) nodes.set(it.id, { node: it.node, light: it.light || null, lane: b.id, x: x + (it.col + 0.5) * C, y: y + (it.row + 0.5) * C });
      y += b.rows * C + G;
    }
    x += Math.max(...st.map((b) => b.cols)) * C + G;
  }
  const len = best.W + 2 * P;
  const wid = best.H + 2 * P;
  return { lanes, nodes, x0: bounds.x0, y0: bounds.y0, len, wid, cx: bounds.x0 + len / 2, cy: bounds.y0 + wid / 2, height: 0.9 };
}

// The greenhouse's plan bounds the technology area is placed beside: the floor plan, else the containers, else the origin.
function hm3dTechBounds(plan, spots) {
  const pts = plan && plan.length ? plan : (spots || []).filter((s) => hmFinite(s.x) && hmFinite(s.y)).map((s) => [s.x, s.y]);
  if (!pts.length) return { x0: VIEW3D.techGap, y0: 0 };
  return { x0: Math.max(...pts.map((q) => q[0])) + VIEW3D.techGap, y0: Math.min(...pts.map((q) => q[1])) };
}

function norm3(v) {
  const n = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / n, v[1] / n, v[2] / n];
}

// 0 below 0, 1 above 1, a smooth step between
function smooth(x) {
  const k = Math.max(0, Math.min(1, x));
  return k * k * (3 - 2 * k);
}

// The stars of a `star_positions` answer that can be drawn: a computed result (valid, or estimated as the core marks every
// calculated position) with a list; anything else draws nothing.
export function hm3dStarList(stars) {
  const block = stars && stars.stars;
  if (!block || !["valid", "estimated"].includes(block.status) || !block.value || !Array.isArray(block.value.stars)) return [];
  return block.value.stars.filter((s) => hmFinite(s.azimuth) && hmFinite(s.elevation) && hmFinite(s.magnitude) && s.elevation >= 0);
}

// Colour of a star from its B-V colour index: temperature after Ballesteros (2012), "New insights into black bodies", EPL 97,
// 34008 (T = 4600 K x (1 / (0.92 BV + 1.7) + 1 / (0.92 BV + 0.62))), then the black-body colour of hmLightColour; white without
// an index.
export function hm3dStarColour(bv) {
  if (!hmFinite(bv)) return [255, 255, 255];
  const kelvin = 4600 * (1 / (0.92 * bv + 1.7) + 1 / (0.92 * bv + 0.62));
  return hmLightColour({ color_temp_kelvin: kelvin }) || [255, 255, 255];
}

export async function hm3dMount(holder, input) {
  const THREE = await hm3dLoadThree();
  const canvas = document.createElement("canvas");
  const quality = hm3dResolveQuality(input.quality);
  hm3dApplyQuality(quality.level);
  const gl = canvas.getContext("webgl2", { antialias: VIEW3D.antialias, alpha: true, premultipliedAlpha: true });
  if (!gl) throw Object.assign(new Error("WebGL 2 is not available"), { code: "webgl2" });
  const view = new View3D(THREE, holder, canvas, gl);
  view.quality = quality;
  view.update(input);
  if (quality.bench) view.scheduleBench();
  return {
    update: (next) => view.update(next),
    reset: () => view.reset(),
    dispose: () => view.dispose(),
    info: () => view.info(),
    quality,
    get canvas() { return view.canvas; },
  };
}

// "rgba(r,g,b,a)" or "#rrggbb" -> [THREE.Color, alpha]; the colour is taken as sRGB like the CSS colours of the drawing.
function parseColour(THREE, text) {
  const m = /^rgba?\(([^)]+)\)$/.exec(String(text).trim());
  if (m) {
    const p = m[1].split(",").map((x) => Number(x.trim()));
    return [new THREE.Color().setRGB(p[0] / 255, p[1] / 255, p[2] / 255, THREE.SRGBColorSpace), p.length > 3 && Number.isFinite(p[3]) ? p[3] : 1];
  }
  return [new THREE.Color(text), 1];
}

// ---- Sky shaders: the cloud field, the dome that shows it, the god rays and the lens flare ----------------------------------------
// One cloud field is baked per picture into a texture (azimuth across, sqrt(sin elevation) up, so the horizon, where the layer is
// far away and the clouds small, gets more rows). The dome shows it; the sun's visibility, the god rays and the flare read it too.
const CLOUD_VERT = `
varying vec2 vUv;
void main() { vUv = uv; gl_Position = vec4(position.xy, 0.0, 1.0); }
`;
const CLOUD_BAKE = `
varying vec2 vUv;
uniform vec3 uSun;      // direction of the sun (three.js frame)
uniform vec3 uSunCol;   // colour of its light (linear)
uniform float uThr;     // density threshold: the cloud cover
uniform float uSoft;    // width of the edge
uniform float uDark;    // 0 white cumulus .. 1 thunder cloud
uniform float uHole;    // clear sky around the sun (broken cloud: the sun stands at a cloud's edge)
uniform float uAmb;     // brightness of the sky's light (night < 1)
uniform float uWarm;    // how low the sun stands
uniform float uScale;
uniform float uStep;
uniform vec2 uSeed;
float hash(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
float noise(vec2 p) {
  vec2 i = floor(p); vec2 f = fract(p); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(hash(i), hash(i + vec2(1.0, 0.0)), f.x), mix(hash(i + vec2(0.0, 1.0)), hash(i + vec2(1.0, 1.0)), f.x), f.y);
}
float fbm(vec2 p) {
  float s = 0.0; float a = 0.5; mat2 m = mat2(1.6, 1.2, -1.2, 1.6);
  for (int i = 0; i < 5; i++) { s += a * noise(p); p = m * p; a *= 0.5; }
  return s;
}
float raw(vec2 p) {   // domain-warped fractal noise: the cloud shapes
  vec2 q = vec2(fbm(p + uSeed), fbm(p + vec2(5.2, 1.3) + uSeed));
  return fbm(p + 1.7 * q + uSeed * 0.5);
}
float dens(vec2 p) { return smoothstep(uThr, uThr + uSoft, raw(p)); }
void main() {
  float ph = (vUv.x - 0.5) * 6.2831853;
  float y = vUv.y * vUv.y;
  float r = sqrt(max(1.0 - y * y, 0.0));
  vec3 d = vec3(r * cos(ph), y, r * sin(ph));
  vec2 p = d.xz / (d.y + 0.06) * uScale;                 // the flat cloud layer: perspective for free
  float n = raw(p);
  float dn = smoothstep(uThr, uThr + uSoft, n);
  float ang = acos(clamp(dot(d, uSun), -1.0, 1.0));
  dn *= 1.0 - uHole * smoothstep(0.34, 0.12, ang);
  // self-shadow: three taps of density towards the sun in the layer
  vec2 ps = uSun.xz / (uSun.y + 0.06) * uScale;
  vec2 toward = normalize(ps - p + vec2(1e-4));
  float occ = 0.0;
  for (int i = 1; i <= 3; i++) occ += dens(p + toward * uStep * float(i));
  float light = exp(-occ * 0.95);
  vec3 lit = mix(vec3(1.0), uSunCol, clamp(uWarm * 0.85, 0.0, 1.0));
  vec3 shade = mix(vec3(0.36, 0.43, 0.56), vec3(0.09, 0.10, 0.13), uDark);   // the sky's own light on the underside (linear)
  lit = mix(lit, vec3(0.44, 0.46, 0.52), uDark * 0.7);
  vec3 col = mix(shade, lit, light);
  float edge = dn * (1.0 - dn) * 4.0;                      // thin rim: sunlight shines through
  float fwd = pow(max(dot(d, uSun), 0.0), 10.0);
  col += lit * (0.30 * edge * light + 1.1 * fwd * edge) * (1.0 - uDark);
  col *= 0.74 + 0.5 * fbm(p * 2.4 + uSeed + 7.0);            // detail inside the cloud: billows, not a flat sheet
  col *= uAmb;
  float a = dn * smoothstep(0.0, 0.11, d.y);               // the layer thins into the haze at the horizon
  gl_FragColor = vec4(sqrt(clamp(col, 0.0, 1.0)), a);       // (colours stored as sqrt: 8 bits, linear light)
}
`;
const CLOUD_DOME_VERT = `
varying vec3 vDir;
void main() { vDir = position; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }
`;
const CLOUD_DOME_FRAG = `
varying vec3 vDir;
uniform sampler2D uMap;
void main() {
  vec3 d = normalize(vDir);
  float u = atan(d.z, d.x) * 0.15915494 + 0.5;
  vec4 c = texture2D(uMap, vec2(u, sqrt(max(d.y, 0.0))));
  gl_FragColor = vec4(c.rgb * c.rgb, c.a);
  #include <colorspace_fragment>
}
`;
const RAYS_VERT = `
varying vec2 vNdc;
void main() { vNdc = position.xy; gl_Position = vec4(position.xy, 1.0, 1.0); }   // at the far plane: only where nothing solid stands
`;
const RAYS_FRAG = `
varying vec2 vNdc;
uniform sampler2D uMap;
uniform float uHas;
uniform vec3 uSun;
uniform vec2 uSunNdc;
uniform vec3 uCol;
uniform float uStrength;
uniform mat4 uInvProj;
uniform mat4 uCam;
float hash(vec2 p) { return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43758.5453); }
vec3 viewDir(vec2 ndc) {
  vec4 v = uInvProj * vec4(ndc, 1.0, 1.0); v /= v.w;
  return normalize((uCam * vec4(v.xyz, 0.0)).xyz);
}
float source(vec2 ndc) {   // light that reaches this direction from the sun: the sun's glow, where no cloud is in the way
  vec3 d = viewDir(ndc);
  float c = max(dot(d, uSun), 0.0);
  float glow = pow(c, 300.0) + 0.3 * pow(c, 60.0);
  float a = 0.0;
  if (uHas > 0.5) a = texture2D(uMap, vec2(atan(d.z, d.x) * 0.15915494 + 0.5, sqrt(max(d.y, 0.0)))).a;
  return glow * (1.0 - a) * smoothstep(-0.02, 0.05, d.y);
}
void main() {
  const int N = 44;
  vec2 delta = (uSunNdc - vNdc) * 0.95 / float(N);
  vec2 p = vNdc + delta * hash(gl_FragCoord.xy);
  float illum = 0.0; float decay = 1.0;
  for (int i = 0; i < N; i++) { p += delta; illum += source(p) * decay; decay *= 0.975; }
  illum /= float(N);
  gl_FragColor = vec4(uCol * illum * uStrength, 1.0);   // (added as it is: a small amount of light, not encoded)
}
`;
const FLARE_FRAG = `
varying vec2 vNdc;
uniform vec2 uSun;
uniform float uAspect;
uniform float uA;
uniform vec3 uCol;
float hexd(vec2 p) { p = abs(p); return max(p.x * 0.8660254 + p.y * 0.5, p.y); }
float disc(vec2 p, vec2 c, float r, float soft) { return 1.0 - smoothstep(r - soft, r + soft, length(p - c)); }
float ring(vec2 p, vec2 c, float r, float w) { float x = (length(p - c) - r) / w; return exp(-x * x); }
void main() {
  vec2 p = vNdc * vec2(uAspect, 1.0);
  vec2 s = uSun * vec2(uAspect, 1.0);
  vec2 q = p - s;
  vec3 col = uCol * (0.12 * exp(-length(q) * 5.0) + 0.5 * exp(-abs(q.y) * 90.0) * exp(-abs(q.x) * 5.0));   // the streak through the sun
  col += vec3(1.0, 0.78, 0.55) * 0.09 * disc(p, s * -0.35, 0.10, 0.09);
  col += vec3(0.55, 0.80, 1.00) * 0.10 * ring(p, s * -0.70, 0.20, 0.035);
  col += vec3(0.60, 1.00, 0.70) * 0.07 * (1.0 - smoothstep(0.08, 0.10, hexd(p - s * 0.45)));
  col += vec3(1.00, 0.62, 0.90) * 0.06 * disc(p, s * -1.25, 0.16, 0.14);
  col += vec3(0.60, 0.72, 1.00) * 0.025 * ring(p, s * 1.60, 0.12, 0.025);
  col += vec3(1.00, 0.90, 0.60) * 0.06 * (1.0 - smoothstep(0.05, 0.07, hexd(p - s * -1.9)));
  gl_FragColor = vec4(col * uA, 1.0);
  #include <colorspace_fragment>
}
`;
let CLOUD_RT = [1536, 384]; // texels: the baked cloud field (VIEW3D.cloudTexels of the quality level)

class View3D {
  constructor(THREE, holder, canvas, gl) {
    this.T = THREE;
    this.holder = holder;
    this.canvas = canvas;
    this.disposed = false;
    this.raf = 0;
    this.key = null;
    this.poseKey = null;
    this.root = null;
    this.pickables = [];
    this.occluders = [];
    this.labels = [];
    this.moon = null;
    this.size = [0, 0];
    canvas.className = "hm-s3d-canvas";
    canvas.style.cssText = "display:block;width:100%;height:100%;touch-action:none;outline:none;position:relative;";
    canvas.setAttribute("role", "img");
    if (getComputedStyle(holder).position === "static") holder.style.position = "relative";
    // the blurred, darkened copy of everything around a container in focus lies under the sharp picture of the container
    this.back = document.createElement("canvas");
    this.back.className = "hm-s3d-back";
    this.back.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;pointer-events:none;opacity:0;";
    this.focusK = 0; // 0 house .. 1 container in focus: the blur, the dimming and the fading of blockers all follow it
    this.fadeAt = 0;
    this.focusId = null; // the container the camera is on (or flying to / from while `leaving`)
    this.leaving = false;
    this.fly = null;
    this.focusPose = null;
    this.cand = [];
    this.focusBodies = new Map();
    this.marks = [];
    this.markTex = new Map();
    this.focusKey = null;
    holder.appendChild(this.back);
    holder.appendChild(canvas);
    const renderer = new THREE.WebGLRenderer({ canvas, context: gl, antialias: VIEW3D.antialias });
    renderer.setClearColor(0x000000, 0); // (the container's own pass lies on a transparent background)
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, VIEW3D.pixelRatioMax));
    renderer.shadowMap.enabled = VIEW3D.shadows || VIEW3D.lampShadows;
    renderer.shadowMap.type = THREE.PCFShadowMap; // filtered (soft) edges; the softness is each light's shadow.radius
    const curves = { neutral: THREE.NeutralToneMapping, aces: THREE.ACESFilmicToneMapping, agx: THREE.AgXToneMapping };
    renderer.toneMapping = curves[VIEW3D.toneMapping] || THREE.NoToneMapping;
    renderer.toneMappingExposure = VIEW3D.exposure;
    this.renderer = renderer;
    this.pmrem = null;
    this.envTarget = null;
    this.scene = new THREE.Scene();
    this.camera = new THREE.PerspectiveCamera(50, 1, VIEW3D.near, VIEW3D.skyRadius * 1.5);
    const controls = new THREE.OrbitControls(this.camera, canvas);
    controls.enableDamping = false; // no animation loop: every move renders once
    controls.maxPolarAngle = Math.PI / 2 - VIEW3D.polarMargin;
    controls.minDistance = VIEW3D.minDistance;
    controls.screenSpacePanning = false; // panning moves along the ground, the target keeps its height
    this.controls = controls;
    this.onChange = () => {
      if (controls.target.y < 0) controls.target.y = 0;
      if (!this.fly) this.requestRender();
    };
    this.onEnd = () => this.reportView();
    controls.addEventListener("change", this.onChange);
    controls.addEventListener("end", this.onEnd);
    // a drag turns the view and must not reach the panel (its swipe turns the drawing); a short press is a click
    this.pointers = new Set();
    this.down = null;
    // a right click goes one level back: from a chosen slot to the container, from the container to the house
    this.onMenu = (ev) => {
      const input = this.input;
      if (!input) return;
      ev.preventDefault();
      ev.stopPropagation();
      if (input.slotId && typeof input.onSlot === "function") input.onSlot(null);
      else if (input.techOpen && input.techPickId && typeof input.onTechPick === "function") input.onTechPick(null);
      else if ((input.spotId || input.techOpen) && typeof input.onBack === "function") input.onBack();
    };
    canvas.addEventListener("contextmenu", this.onMenu);
    this.onDown = (ev) => {
      ev.stopPropagation();
      this.pointers.add(ev.pointerId);
      this.down = this.pointers.size === 1 ? { x: ev.clientX, y: ev.clientY, t: performance.now() } : null;
    };
    // (only the press stops here: OrbitControls hears the end of a drag on the document, so the release must bubble up)
    this.onUp = (ev) => {
      this.pointers.delete(ev.pointerId);
      if (this.drag && this.drag.pointerId === ev.pointerId && this.endDrag(ev)) { this.down = null; return; }
      const d = this.down;
      this.down = null;
      if (d && Math.hypot(ev.clientX - d.x, ev.clientY - d.y) < VIEW3D.clickPx && performance.now() - d.t < VIEW3D.clickMs) this.pick(ev);
    };
    this.onCancel = (ev) => { this.pointers.delete(ev.pointerId); this.down = null; this.endDrag(null); };
    this.onStop = (ev) => ev.stopPropagation();
    // a double click on a container in the house flies into it (the single click before it opened its bubble)
    this.onDouble = (ev) => {
      ev.stopPropagation();
      const input = this.input;
      if (!input || (this.focusId && !this.leaving) || typeof input.onSpot !== "function") return;
      const data = this.hit(ev);
      if (data && data.spot === TECH_ID) { if (typeof input.onTechOpen === "function") input.onTechOpen(); }
      else if (data && data.spot) input.onSpot(data.spot);
    };
    this.onHover = (ev) => {
      if (this.drag && this.drag.pointerId === ev.pointerId) { this.dragMove(ev); return; }
      if (this.pointers.size) return;
      canvas.style.cursor = this.hit(ev) ? "pointer" : "grab";
    };
    // a press on a draggable slot (stage 3: move a planting) turns the camera controls off before they hear it (capture phase on
    // the holder), so the drag carries the plant instead of turning the view; a second finger cancels the drag
    this.drag = null;
    this.onGrab = (ev) => {
      if (this.drag) { this.endDrag(null); return; }
      const input = this.input;
      if (ev.target !== canvas || !input || !this.focusId || this.leaving || this.fly || this.pointers.size) return;
      if (typeof input.onSlotDrop !== "function" || !Array.isArray(input.dragSlots) || !input.dragSlots.length) return;
      const data = this.hit(ev);
      if (!data || !data.slot || !input.dragSlots.includes(data.slot)) return;
      this.drag = { from: data.slot, pointerId: ev.pointerId, x: ev.clientX, y: ev.clientY, active: false };
      this.controls.enabled = false;
      try { canvas.setPointerCapture(ev.pointerId); } catch (e) { /* without capture the drag ends at the canvas edge */ }
    };
    holder.addEventListener("pointerdown", this.onGrab, true);
    canvas.addEventListener("pointerdown", this.onDown);
    canvas.addEventListener("pointerup", this.onUp);
    canvas.addEventListener("pointercancel", this.onCancel);
    canvas.addEventListener("pointermove", this.onHover);
    canvas.addEventListener("click", this.onStop);
    canvas.addEventListener("dblclick", this.onDouble);
    canvas.addEventListener("touchstart", this.onStop, { passive: true });
    this.raycaster = new THREE.Raycaster();
    this.ro = typeof ResizeObserver === "function" ? new ResizeObserver(() => this.resize()) : null;
    if (this.ro) this.ro.observe(holder);
  }

  // ---------------------------------------------------------------- lifecycle
  // The scene is built once for the house; a container in focus (input.spotId) is only a camera flight and a second look at the
  // same objects: the container sharp, everything else blurred and darkened, what stands in the way of the view hidden.
  update(input) {
    if (this.disposed) return;
    this.input = input;
    const states = JSON.stringify(((input.scene && input.scene.lights) || []).map((l) => hmLampState(l, input.states)));
    const houseRot = (((Number(input.rotation) || 0) % 4) + 4) % 4;
    const focusRot = input.focusRotation === undefined || input.focusRotation === null ? houseRot : (((Number(input.focusRotation) || 0) % 4) + 4) % 4;
    // the turn is part of the picture too: the compass rose stands in front on the viewer's right, as in the drawing
    const key = [input.scene, input.sky, input.stars, input.look, input.lang, JSON.stringify(input.options || {}), states, houseRot, input.t, this.airNow(input), input.tech || null];
    if (input.label) this.canvas.setAttribute("aria-label", input.label);
    const changed = !this.key || key.some((v, i) => v !== this.key[i]);
    const houseRotChanged = this.houseRot !== houseRot;
    if (changed) {
      this.key = key;
      this.houseRot = houseRot;
      this.build();
    }
    const spotId = input.techOpen && this.layout && this.layout.tech ? TECH_ID
      : input.spotId && this.layout && this.layout.spots.some((s) => s.id === input.spotId) ? input.spotId : null;
    const poseKey = `${spotId || ""}|${houseRot}|${focusRot}`;
    if (poseKey !== this.poseKey) {
      const first = this.poseKey === null;
      this.poseKey = poseKey;
      this.moveTo(spotId, focusRot, !first && !houseRotChanged);
    } else if (changed) {
      this.prepareFocus();
    }
    this.placeTechRing(); // the picked node of the technology area: its ring
    const glowKey = Array.isArray(input.glowSlots) ? input.glowSlots.join(",") : "";
    const tints = input.slotTints && typeof input.slotTints === "object" ? input.slotTints : null;
    const tintKey = tints ? JSON.stringify(tints) : "";
    if (this.slotId !== input.slotId || changed || glowKey !== this.glowKey || tintKey !== this.tintKey) {
      this.slotId = input.slotId;
      this.glowKey = glowKey;
      this.glowSet = new Set(glowKey ? glowKey.split(",") : []);
      this.tintKey = tintKey;
      this.tints = tints ? new Map(Object.entries(tints).filter(([, c]) => typeof c === "string")) : new Map();
      this.applySelection();
    }
    // the panel's speech bubble of the chosen slot (an HTML element over the picture, placed in every frame)
    const bubble = input.bubble instanceof HTMLElement ? input.bubble : null;
    if (this.bubble && this.bubble !== bubble) this.bubble.remove();
    this.bubble = bubble;
    if (bubble && bubble.parentNode !== this.holder) {
      bubble.dataset.place = "hidden";
      this.holder.appendChild(bubble);
    }
    this.resize();
    this.requestRender();
  }

  // The greenhouse air temperature in degC now: the live state of the assigned sensor when the panel has it, else the scene's own
  // value (loaded with it; the demo's example curve); null when neither is a number
  airNow(input) {
    const air = input && input.scene && input.scene.air_temperature;
    if (!air) return null;
    const st = air.entity_id && input.states ? input.states[air.entity_id] : null;
    if (st && st.state !== undefined) {
      let v = Number(st.state);
      const unit = st.attributes && st.attributes.unit_of_measurement;
      if (unit === "°F") v = ((v - 32) * 5) / 9;
      else if (unit === "K") v -= 273.15;
      if (Number.isFinite(v) && st.state !== "") return Math.round(v * 10) / 10;
    }
    return hmFinite(air.value) ? air.value : null;
  }

  // The camera pose of the house (rotation of the view) or of a container (its own rotation), with the layout it came from.
  poseOf(spotId, focusRot) {
    if (!spotId) return { layout: this.layout, camera: this.layout.camera, fit: this.layout.fit };
    const lay = hm3dLayout({ ...this.input, spotId, rotation: focusRot });
    return { layout: lay, camera: lay.camera, fit: lay.fit };
  }

  // go to the house (spotId null) or a container; `fly` animates (a click into a container, the way back), else the pose is set
  moveTo(spotId, focusRot, fly) {
    if (!this.layout) return;
    const pose = this.poseOf(spotId, focusRot);
    const was = this.focusId;
    if (spotId) {
      this.focusId = spotId;
      this.leaving = false;
    } else if (was) {
      this.leaving = true; // the flight back keeps the two passes until it lands
    }
    this.fitNow = pose.fit;
    const maxDistance = Math.min(VIEW3D.maxDistanceRd * pose.layout.Rd, VIEW3D.skyRadius * 0.4);
    // (a flight keeps the old limit until it lands: a smaller one would clamp the camera at once)
    if (!(Boolean(fly) && this.size[0] && (spotId ? spotId !== was : Boolean(was)))) this.controls.maxDistance = maxDistance;
    this.pendingMax = maxDistance;
    const target = { pos: new this.T.Vector3(...pose.camera.position), tar: new this.T.Vector3(...pose.camera.target), fov: this.fovFor(pose.fit) };
    this.prepareFocus();
    const doFly = Boolean(fly) && Boolean(this.size[0]) && (spotId ? spotId !== was : Boolean(was));
    if (doFly) {
      // a flight keeps the way the picture is turned: the camera ends up looking in the direction it looks now (the view may
      // have been turned by hand), only nearer or farther; the preset turn of a pose is used when the turn buttons are pressed
      const now = this.camera.position.clone().sub(this.controls.target);
      const goal = target.pos.clone().sub(target.tar);
      if (Math.hypot(now.x, now.z) > 1e-6 && Math.hypot(goal.x, goal.z) > 1e-6) {
        const d = Math.atan2(now.x, now.z) - Math.atan2(goal.x, goal.z);
        const x = goal.x * Math.cos(d) + goal.z * Math.sin(d);
        const z = goal.z * Math.cos(d) - goal.x * Math.sin(d);
        target.pos.set(target.tar.x + x, target.pos.y, target.tar.z + z);
      }
      this.flyTo(target, spotId);
    }
    else this.land(target, spotId);
  }

  fovFor(fit) {
    const aspect = this.size[1] > 0 ? this.size[0] / this.size[1] : 1.6;
    const v = (2 * Math.atan(Math.max(fit.tanH / Math.max(aspect, 0.1), fit.tanV))) / DEG;
    return Math.max(VIEW3D.fovMin, Math.min(VIEW3D.fovMax, v));
  }

  land(target, spotId) {
    if (this.fly) this.fly.stop = true;
    this.fly = null;
    this.camera.position.copy(target.pos);
    this.controls.target.copy(target.tar);
    this.camera.fov = target.fov;
    this.camera.aspect = this.size[1] > 0 ? this.size[0] / this.size[1] : 1.6;
    this.camera.updateProjectionMatrix();
    if (this.pendingMax) this.controls.maxDistance = this.pendingMax;
    this.controls.update();
    this.controls.saveState();
    this.focusK = spotId ? 1 : 0;
    if (!spotId) { this.leaving = false; this.focusId = null; }
    this.reportView();
    this.requestRender();
  }

  flyTo(target, spotId) {
    if (this.fly) this.fly.stop = true;
    const from = { pos: this.camera.position.clone(), tar: this.controls.target.clone(), fov: this.camera.fov, k: this.focusK };
    const to = spotId ? 1 : 0;
    const fly = { stop: false };
    this.fly = fly;
    const start = performance.now();
    const step = (now) => {
      if (this.disposed || fly.stop) return;
      const k = smooth((now - start) / VIEW3D.flyMs);
      this.camera.position.lerpVectors(from.pos, target.pos, k);
      this.controls.target.lerpVectors(from.tar, target.tar, k);
      this.camera.fov = from.fov + (target.fov - from.fov) * k;
      this.focusK = from.k + (to - from.k) * k; // the same easing as the camera: blur and dimming go with the flight, there and back
      this.camera.updateProjectionMatrix();
      // the camera is set directly: controls.update() would clamp it to the limits of the pose being flown to (maximum distance,
      // polar angle), which pushed the view at the first frame; land() applies the controls once, at the end
      this.camera.lookAt(this.controls.target);
      this.render();
      if (k < 1) requestAnimationFrame(step);
      else this.land(target, spotId);
    };
    requestAnimationFrame(step);
  }

  reset() {
    if (this.disposed) return;
    this.controls.reset();
    this.reportView();
    this.requestRender();
  }

  fitFov() {
    const L = this.layout;
    if (!L) return;
    this.camera.fov = this.fovFor(this.fitNow || L.fit);
    this.camera.aspect = this.size[1] > 0 ? this.size[0] / this.size[1] : 1.6;
    this.camera.updateProjectionMatrix();
  }

  resize() {
    if (this.disposed) return;
    const w = Math.round(this.holder.clientWidth);
    const h = Math.round(this.holder.clientHeight);
    if (!w || !h || (w === this.size[0] && h === this.size[1])) return;
    this.size = [w, h];
    this.renderer.setSize(w, h, false);
    this.back.width = this.canvas.width;
    this.back.height = this.canvas.height;
    if (!this.fly) this.fitFov();
    this.requestRender();
  }

  requestRender() {
    if (this.disposed || this.raf) return;
    this.raf = requestAnimationFrame(() => {
      this.raf = 0;
      this.render();
    });
  }

  // The timing of an "auto" level: a moment after the first picture (the page has settled, the shaders are compiled) one frame is
  // drawn to warm up, then BENCH_FRAMES frames are timed with the GPU waited for. Too slow reports a step down; otherwise the level
  // is confirmed. The panel keeps the answer (input.onQuality) and mounts the view again for a step down.
  scheduleBench(tries = 0) {
    this.benchTimer = setTimeout(() => {
      this.benchTimer = 0;
      if (this.disposed || !this.quality || !this.quality.bench) return;
      if (!this.size[0] || this.fly || this.raf) { if (tries < 8) this.scheduleBench(tries + 1); return; } // (not ready: try again a moment later)
      const gl = this.renderer.getContext();
      this.render();
      gl.finish();
      const times = [];
      for (let i = 0; i < BENCH_FRAMES; i++) {
        const t0 = performance.now();
        this.render();
        gl.finish();
        times.push(performance.now() - t0);
      }
      times.sort((a, b) => a - b);
      const ms = Math.round(times[Math.floor(times.length / 2)] * 10) / 10; // the median: one stall does not decide
      const at = QUALITY_LEVELS.indexOf(this.quality.level);
      const slow = ms > BENCH_SLOW_MS && at > 0;
      this.quality = { ...this.quality, ms, bench: false };
      const report = this.input && this.input.onQuality;
      if (typeof report === "function") report({ level: slow ? QUALITY_LEVELS[at - 1] : this.quality.level, from: this.quality.level, ms, verified: !slow });
    }, 600);
  }

  render() {
    if (this.disposed || !this.size[0] || !this.size[1]) return;
    this.camera.updateMatrixWorld(); // the projections below need this frame's camera
    // the sky is infinitely far away: its group (dome, sun, moon, paths, clouds, stars) is centred on the camera in every frame,
    // so a direction on the sky looks the same from every point of view and the sun disc agrees with its parallel light
    if (this.sky) { this.sky.position.copy(this.camera.position); this.sky.updateMatrixWorld(true); }
    this.placeMoon();
    this.placeLabels();
    const now = performance.now();
    const dt = Math.min(0.05, Math.max(0, (now - (this.fadeAt || now)) / 1000));
    this.fadeAt = now;
    this.updateRays();
    this.placeBubble();
    if (!this.focusId) {
      this.pass("full", dt);
      this.back.style.opacity = "0";
      this.renderer.render(this.scene, this.camera);
      this.drawFlare();
      return;
    }
    // a container in focus (or on its way there or back): first everything around it (without it and with what hides it faded
    // out) into the layer that is blurred and darkened by the flight's progress, then the container alone, sharp, on a
    // transparent background
    const k = this.focusK;
    const animating = this.pass("back", dt);
    this.renderer.render(this.scene, this.camera);
    this.drawFlare();
    const ctx = this.back.getContext("2d");
    ctx.clearRect(0, 0, this.back.width, this.back.height);
    ctx.drawImage(this.canvas, 0, 0);
    this.back.style.opacity = "1";
    this.back.style.filter = k > 0.001 ? `${VIEW3D.focusBlurPx > 0 ? `blur(${(VIEW3D.focusBlurPx * k).toFixed(2)}px) ` : ""}brightness(${(1 - (1 - VIEW3D.focusDim) * k).toFixed(3)})` : "none";
    const bg = this.scene.background;
    this.scene.background = null;
    this.pass("front", dt);
    this.renderer.render(this.scene, this.camera);
    this.scene.background = bg;
    if (animating) this.requestRender(); // a blocker is still fading
  }

  // which objects the next pass draws: "full" the house as it is, "back" everything but the container in focus, with the objects
  // that stand in the way of its view faded out (returns true while one is still fading), "front" the container in focus only
  pass(kind, dt) {
    if (!this.root) return false;
    const focus = this.focusId;
    if (this.sky) this.sky.visible = kind !== "front";
    const fade = kind === "back" ? this.fading(dt) : null;
    for (const o of this.root.children) {
      if (o === this.sky || !(o.isMesh || o.isLine || o.isSprite || o.isPoints)) continue;
      let vis;
      if (kind === "full") vis = o.hmVariant !== "focus";
      else if (kind === "back") vis = !(focus && o.hmSpot === focus) && o.hmVariant !== "focus";
      else vis = o.hmSpot === focus && o.hmVariant !== "house";
      if (vis && o.userData.label && o.userData.label.shown === false) vis = false;
      const c = o.hmFade; // a candidate blocker: its opacity
      if (c) {
        const a = kind === "back" && fade ? fade.get(o) ?? 1 : 1;
        this.opacity(o, c, a);
        if (a <= 0.01) vis = false;
      }
      o.visible = vis;
    }
    return Boolean(fade && fade.busy);
  }

  // the opacity of a candidate blocker: its materials are its own (cloned once), so one object fades alone
  opacity(o, c, a) {
    if (c.shown === a) return;
    c.shown = a;
    for (const m of c.mats) {
      m.opacity = m.userData.baseOpacity * a;
      m.transparent = m.userData.baseTransparent || a < 0.999;
    }
    o.castShadow = c.cast && a > 0.5;
  }

  // The opacity of every candidate blocker in the "back" pass. A blocker is an object whose box meets the line of sight to the
  // container (widened by the container's size). It fades with the flight (focusK) and, when the camera is already there, over
  // VIEW3D.fadeS; and always by its distance from the camera: from VIEW3D.fadeNear metres on it gets transparent and is gone
  // when the camera touches it. Without a container in focus nothing is faded.
  fading(dt) {
    const out = new Map();
    out.busy = false;
    const focus = this.focusId;
    const body = focus && this.layout ? this.layout.bodies.get(focus) : null;
    if (!body) return out;
    const mid = new this.T.Vector3(...hm3dMap(body.cx, body.cy, (body.z0 + body.z1) / 2));
    const from = this.camera.position;
    const dir = mid.clone().sub(from);
    const len = dir.length();
    if (len < 1e-6) return out;
    dir.divideScalar(len);
    const ray = new this.T.Ray(from.clone(), dir);
    const reach = Math.max(VIEW3D.focusReach, body.ext * 0.8);
    const wide = new this.T.Box3();
    const hit = new this.T.Vector3();
    const k = this.focusK;
    for (const c of this.cand) {
      if (c.o.hmSpot === focus) continue;
      // continuous: the opacity grows with the distance of the object from the line of sight (the segment from the camera to the
      // container), from gone (closer than FADE_IN x reach) to untouched (farther than FADE_OUT x reach); nothing jumps
      wide.copy(c.box).expandByScalar(reach * FADE_OUT);
      let d = null; // the distance from the camera to the object along the line of sight, null when it does not come near it
      let near2 = 1; // 0 on the line of sight .. 1 far from it (smooth)
      if (wide.containsPoint(from)) { d = 0; near2 = 0; }
      else {
        const pt = ray.intersectBox(wide, hit);
        if (pt && from.distanceTo(pt) < len + reach) {
          d = from.distanceTo(pt);
          // the closest approach of the segment to the box, sampled between where it enters the widened box and where it ends
          const t0 = d;
          const t1 = Math.min(len, t0 + 2 * reach * FADE_OUT + c.box.getSize(hit).length());
          let best = Infinity;
          for (let i = 0; i <= 16; i++) {
            const p = from.clone().addScaledVector(dir, t0 + ((t1 - t0) * i) / 16);
            best = Math.min(best, c.box.distanceToPoint(p));
          }
          near2 = smooth((best - reach * FADE_IN) / (reach * (FADE_OUT - FADE_IN)));
        }
      }
      // the target follows the flight; a change while the camera stands still takes fadeS
      const target = 1 - k * (1 - near2);
      const step = dt / VIEW3D.fadeS;
      const f = c.o.hmFade; // (kept on the object: a new list of candidates after a move does not make it jump)
      f.a = f.a < target ? Math.min(target, f.a + step) : Math.max(target, f.a - step);
      if (Math.abs(f.a - target) > 0.002 && !this.fly) out.busy = true;
      const near = d === null ? 1 : smooth(d / VIEW3D.fadeNear);
      out.set(c.o, Math.min(smooth(f.a), near));
    }
    return out;
  }

  // after a build: the objects that may hide a container (world boxes; flat things like ground and floor never do; labels and
  // markers count as points), each with its own materials so that it can fade alone
  prepareFocus() {
    this.cand = [];
    if (!this.root) return;
    this.root.updateMatrixWorld(true);
    for (const o of this.root.children) {
      if (o === this.sky || !(o.isMesh || o.isLine || o.isSprite) || o.hmVariant === "focus") continue;
      const box = new this.T.Box3();
      if (o.isSprite) box.setFromCenterAndSize(o.getWorldPosition(new this.T.Vector3()), new this.T.Vector3(0.2, 0.2, 0.2));
      else box.setFromObject(o);
      if (box.isEmpty()) continue;
      const size = box.getSize(new this.T.Vector3());
      if (size.y < 0.2 && Math.max(size.x, size.z) > 0.6) continue; // flat: ground, floor, discs, rose
      if (!o.hmFade) {
        const own = (Array.isArray(o.material) ? o.material : [o.material]).map((m) => {
          const copy = m.clone();
          copy.userData = { ...m.userData, baseOpacity: m.opacity, baseTransparent: m.transparent };
          return copy;
        });
        o.material = Array.isArray(o.material) ? own : own[0];
        o.hmFade = { mats: own, shown: 1, a: 1, cast: o.castShadow };
      }
      this.cand.push({ o, box });
    }
  }

  // the chosen slot's ring, the drag target's ring and the green glow: only the markers' textures change, nothing is built again
  applySelection() {
    const glow = this.glowSet || new Set();
    for (const m of this.marks) {
      const selected = m.variant === "focus" && (m.slot === this.slotId || (this.dragOver && m.slot === this.dragOver));
      const lit = glow.has(m.slot);
      const tint = this.tints && this.tints.has(m.slot) ? this.tints.get(m.slot) : null; // null: no filter halo
      const key = `${m.state}|${selected}|${m.letters}|${m.leafy ? 1 : 0}|${m.due ? 1 : 0}|${lit ? 1 : 0}|${tint === null ? "-" : tint}`;
      if (!this.markTex.has(key)) this.markTex.set(key, this.markerTexture(m.look, m.state, selected, m.letters, m.leafy, m.due, lit, tint));
      const tex = this.markTex.get(key);
      if (m.sprite.material.map !== tex) {
        m.sprite.material.map = tex;
        m.sprite.material.needsUpdate = true;
      }
    }
    this.requestRender();
  }

  // the view direction in words ("view from the south-west"), after every move and reset
  reportView() {
    const L = this.layout;
    const input = this.input;
    if (!L || !input || typeof input.onView !== "function") return;
    const t = input.t || {};
    const v = this.camera.position.clone().sub(this.controls.target);
    let text = t.sc_orientation_unknown;
    if (L.compassKnown && Math.hypot(v.x, v.z) > 1e-6) {
      const b = hm3dBearing(L.c, [v.x, v.y, v.z]);
      text = hmFmt(t, t.sc_view_from, { dir: t.sc_dirs[SCENE_DIRS[Math.round(b / 45) % 8]] });
    }
    input.onView(text);
  }

  // what the picture holds (for the browser checks): drawn stars, labels, tappable things, the sun and the moon
  info() {
    if (this.disposed) return { disposed: true };
    let stars = 0;
    const bodies = [];
    let sunDisc = null;
    let sunLight = null;
    this.root.traverse((o) => {
      if (o.userData.stars) stars += o.userData.stars;
      if (o.userData.body) bodies.push(o.userData.body);
      if (o.userData.body === "sun") sunDisc = o;
      if (o.isDirectionalLight) sunLight = o;
    });
    this.camera.updateMatrixWorld();
    if (this.sky) { this.sky.position.copy(this.camera.position); this.sky.updateMatrixWorld(true); }
    // the sun at infinity: the disc seen from the camera lies in the direction its parallel light comes from (0 degrees)
    let sunLightAngle = null;
    if (sunDisc && sunLight) {
      const seen = sunDisc.getWorldPosition(new this.T.Vector3()).sub(this.camera.position).normalize();
      const from = sunLight.position.clone().sub(sunLight.target.position).normalize();
      sunLightAngle = Math.acos(Math.max(-1, Math.min(1, seen.dot(from)))) / DEG;
    }
    const targets = this.pickables.map((o) => {
      const p = o.getWorldPosition(new this.T.Vector3()).project(this.camera);
      return { ...o.userData, x: ((p.x + 1) / 2) * this.size[0], y: ((1 - p.y) / 2) * this.size[1] };
    });
    return {
      sunScreen: sunDisc ? (() => { const q = sunDisc.getWorldPosition(new this.T.Vector3()).project(this.camera); return { x: ((q.x + 1) / 2) * this.size[0], y: ((1 - q.y) / 2) * this.size[1], op: sunDisc.material.opacity, vis: sunDisc.visible, scale: sunDisc.scale.x }; })() : null,
      cloud: this.cloudStats(), sunFree: this.sunFree(), stars, bodies, sunLightAngle, pickables: this.pickables.length, targets, size: this.size, fov: this.camera.fov,
      labels: this.labels.map((s) => ({ text: s.userData.text, visible: s.visible, scale: [s.scale.x, s.scale.y] })),
    };
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    if (this.raf) cancelAnimationFrame(this.raf);
    if (this.benchTimer) clearTimeout(this.benchTimer);
    this.raf = 0;
    if (this.ro) this.ro.disconnect();
    this.controls.removeEventListener("change", this.onChange);
    this.controls.removeEventListener("end", this.onEnd);
    this.controls.dispose();
    const c = this.canvas;
    this.endDrag(null);
    this.holder.removeEventListener("pointerdown", this.onGrab, true);
    c.removeEventListener("pointerdown", this.onDown);
    c.removeEventListener("pointerup", this.onUp);
    c.removeEventListener("pointercancel", this.onCancel);
    c.removeEventListener("pointermove", this.onHover);
    c.removeEventListener("click", this.onStop);
    c.removeEventListener("dblclick", this.onDouble);
    c.removeEventListener("touchstart", this.onStop);
    c.removeEventListener("contextmenu", this.onMenu);
    this.clear();
    this.scene.fog = null;
    if (this.pmrem) this.pmrem.dispose();
    this.pmrem = null;
    if (this.cloudRT) this.cloudRT.dispose();
    this.cloudRT = null;
    if (this.flare) { this.flare.mat.dispose(); this.flare.quad.geometry.dispose(); }
    this.flare = null;
    this.renderer.dispose();
    this.renderer.forceContextLoss();
    c.remove();
    if (this.fly) this.fly.stop = true;
    this.back.remove();
    if (this.bubble) this.bubble.remove();
    this.bubble = null;
    if (this.hud) this.hud.remove();
    this.hud = null;
    this.renderer = null;
    this.scene = null;
    this.camera = null;
    this.controls = null;
    this.input = null;
    this.layout = null;
  }

  clear() {
    if (!this.root) return;
    const seen = new Set();
    const drop = (x) => { if (x && !seen.has(x)) { seen.add(x); x.dispose(); } };
    this.root.traverse((o) => {
      drop(o.geometry);
      for (const m of [].concat(o.material || [])) {
        for (const k of ["map", "alphaMap", "normalMap", "roughnessMap", "envMap"]) drop(m[k]);
        drop(m);
      }
      if (o.isLight && o.shadow && o.shadow.map) o.shadow.dispose();
    });
    this.scene.remove(this.root);
    this.scene.environment = null;
    if (this.envTarget) this.envTarget.dispose();
    this.envTarget = null;
    this.root = null;
    for (const tex of this.markTex.values()) tex.dispose();
    this.markTex = new Map();
    this.marks = [];
    this.cand = [];
    this.pickables = [];
    this.occluders = [];
    this.labels = [];
    this.moon = null;
  }

  // ---------------------------------------------------------------- speech bubble
  // The panel's bubble hangs over the chosen slot of the container in focus: above the marker, or below it when there is no room
  // above; on a narrow picture, or with the slot out of the picture, it lies as a sheet at the bottom edge; hidden while the
  // camera flies. The panel owns its content; here only `data-place`, `data-side`, left / top and the tail's x (`--hm-tail`).
  placeBubble() {
    const b = this.bubble;
    if (!b) return;
    const [w, h] = this.size;
    let at = null;
    if (this.focusId === TECH_ID && !this.leaving) {
      const n = this.input && this.input.techPickId && this.techAt ? this.techAt.get(this.input.techPickId) : null;
      if (n) at = n.clone();
    } else if (this.focusId && !this.leaving) {
      const mark = this.slotId ? this.marks.find((m) => m.variant === "focus" && m.slot === this.slotId) : null;
      if (mark) at = mark.sprite.getWorldPosition(new this.T.Vector3());
      else if (this.input && this.input.pickSpotId === this.focusId && this.spotAnchors) {
        const a = this.spotAnchors.get(this.focusId); // the container's own bubble, over its top
        if (a) at = a.clone();
      }
    }
    if (!at || this.fly || !w || !h) { b.dataset.place = "hidden"; return; }
    const p = at.project(this.camera);
    const x = ((p.x + 1) / 2) * w;
    const y = ((1 - p.y) / 2) * h;
    const inside = p.z < 1 && x >= 0 && x <= w && y >= 0 && y <= h;
    if (!inside || w < VIEW3D.bubbleSheetPx) {
      b.dataset.place = "sheet";
      for (const k of ["left", "top"]) b.style.removeProperty(k);
      return;
    }
    b.dataset.place = "float";
    const bw = b.offsetWidth;
    const bh = b.offsetHeight;
    const g = VIEW3D.bubbleGap;
    const m = VIEW3D.bubbleMargin;
    const roomAbove = y - g - m;
    const roomBelow = h - y - g - m;
    const above = bh <= roomAbove || (bh > roomBelow && roomAbove >= roomBelow); // where it fits, else on the roomier side
    const left = Math.max(m, Math.min(w - m - bw, x - bw / 2));
    const top = above ? Math.max(m, y - g - bh) : Math.min(h - m - bh, y + g);
    b.dataset.side = above ? "above" : "below";
    b.style.left = `${Math.round(left)}px`;
    b.style.top = `${Math.round(top)}px`;
    b.style.setProperty("--hm-tail", `${Math.round(Math.max(12, Math.min(bw - 12, x - left)))}px`);
  }

  // ---------------------------------------------------------------- dragging a slot (stage 3)
  // a pressed draggable slot becomes a drag after VIEW3D.clickPx: a green dot follows the pointer, the slot under it is ringed
  dragMove(ev) {
    const d = this.drag;
    if (!d.active) {
      if (Math.hypot(ev.clientX - d.x, ev.clientY - d.y) < VIEW3D.clickPx) return;
      d.active = true;
      this.down = null; // the release is no click
      const g = document.createElement("div");
      g.className = "hm-s3d-ghost";
      g.setAttribute("aria-hidden", "true");
      Object.assign(g.style, {
        position: "absolute", width: "26px", height: "26px", margin: "-13px 0 0 -13px", borderRadius: "50%", pointerEvents: "none",
        background: VIEW3D.glowColour, border: "3px solid #ffffff", boxShadow: "0 1px 4px rgba(0,0,0,0.45)", zIndex: "3",
      });
      this.holder.appendChild(g);
      this.ghost = g;
    }
    const r = this.holder.getBoundingClientRect();
    this.ghost.style.left = `${Math.round(ev.clientX - r.left)}px`;
    this.ghost.style.top = `${Math.round(ev.clientY - r.top)}px`;
    const data = this.hit(ev);
    const over = data && data.slot && data.slot !== d.from ? data.slot : null;
    this.canvas.style.cursor = over ? "copy" : "grabbing";
    if (over !== this.dragOver) {
      this.dragOver = over;
      this.applySelection();
    }
  }

  // ends a drag; with the release event and a slot under the pointer the panel hears onSlotDrop(from, to). True when it was a drag
  endDrag(ev) {
    const d = this.drag;
    this.drag = null;
    if (!d) return false;
    if (this.controls) this.controls.enabled = true;
    try { this.canvas.releasePointerCapture(d.pointerId); } catch (e) { /* already released */ }
    if (this.ghost) { this.ghost.remove(); this.ghost = null; }
    const over = this.dragOver;
    this.dragOver = null;
    if (!d.active) return false;
    this.canvas.style.cursor = "";
    if (!this.disposed) this.applySelection();
    if (ev && over && over !== d.from && this.input && typeof this.input.onSlotDrop === "function") this.input.onSlotDrop(d.from, over);
    return true;
  }

  // ---------------------------------------------------------------- picking
  hit(ev) {
    if (!this.pickables.length || !this.size[0]) return null;
    const r = this.canvas.getBoundingClientRect();
    const ndc = new this.T.Vector2(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1);
    this.raycaster.setFromCamera(ndc, this.camera);
    const focus = this.focusId && !this.leaving ? this.focusId : null;
    // in a container's view only its slots count, and its opaque body in front of a slot hides it (the nearest hit decides);
    // in the house a click on a container or one of its markers opens the container
    const body = focus ? this.focusBodies.get(focus) : null;
    const list = focus === TECH_ID
      ? this.pickables.filter((o) => o.userData.tech && o.userData.spot === TECH_ID)
      : focus
        ? this.pickables.filter((o) => o.userData.slot && o.userData.spot === focus && o.hmVariant === "focus")
        : this.pickables.filter((o) => o.hmVariant !== "focus");
    const hits = this.raycaster.intersectObjects(body ? [...list, body] : list, false);
    if (!hits.length) return null;
    // the container's opaque body in front: a click on the container itself (its bubble), never on a slot behind it
    return hits[0].object === body ? { spot: focus, body: true } : hits[0].object.userData;
  }

  pick(ev) {
    const data = this.hit(ev);
    const input = this.input;
    if (!input) return;
    const focus = this.focusId && !this.leaving;
    // the technology area: in the house a click flies there; on the area a click on a part opens its bubble, elsewhere closes it
    if (focus && this.focusId === TECH_ID) {
      if (typeof input.onTechPick === "function") input.onTechPick(data && data.tech ? data.tech : null);
      return;
    }
    if (!focus && data && data.spot === TECH_ID) { if (typeof input.onTechOpen === "function") input.onTechOpen(); return; }
    // a click on nothing in a container's view closes the container's bubble
    if (!data) { if (focus && input.pickSpotId && typeof input.onSpotPick === "function") input.onSpotPick(null); return; }
    if (focus && data.slot && typeof input.onSlot === "function") input.onSlot(data.slot);
    else if (focus && data.body && typeof input.onSpotPick === "function") input.onSpotPick(this.focusId);
    else if (!focus && data.spot && typeof input.onSpot === "function") input.onSpot(data.spot); // the house: fly in, no bubble
  }

  // ---------------------------------------------------------------- building blocks
  v(x, y, z = 0) {
    return new this.T.Vector3(...hm3dMap(x, y, z));
  }

  add(obj) {
    if (this.curSpot) obj.hmSpot = this.curSpot;
    if (this.curVariant) obj.hmVariant = this.curVariant;
    this.root.add(obj);
    return obj;
  }

  // an object on the sky: placed relative to the camera (see render), at a direction times a radius from the origin
  addSky(obj) {
    this.sky.add(obj);
    return obj;
  }

  colour(text) {
    return parseColour(this.T, text);
  }

  // a material of a flat colour (CSS colour with or without alpha); flat colours keep the palette (no tone mapping)
  basic(text, extra = {}) {
    const [col, a] = this.colour(text);
    const o = a < 1 ? { transparent: true, opacity: a, depthWrite: false } : {};
    return new this.T.MeshBasicMaterial({ color: col, side: this.T.DoubleSide, toneMapped: false, ...o, ...extra });
  }

  lineMat(text, extra = {}) {
    const [col, a] = this.colour(text);
    return new this.T.LineBasicMaterial({ color: col, transparent: a < 1 || extra.opacity !== undefined, opacity: a, toneMapped: false, ...extra });
  }

  dashMat(text, dash = 0.05, gap = 0.04, extra = {}) {
    const [col, a] = this.colour(text);
    return new this.T.LineDashedMaterial({ color: col, dashSize: dash, gapSize: gap, transparent: a < 1, opacity: a, toneMapped: false, ...extra });
  }

  // a sprite material (labels, markers, sun, moon, clouds): flat, never fogged or tone mapped
  spriteMat(extra = {}) {
    return new this.T.SpriteMaterial({ transparent: true, depthWrite: false, fog: false, toneMapped: false, ...extra });
  }

  // a value or a colour from a ramp [[x, value], ...] (sorted by x), linear between the points, clamped at the ends
  ramp(table, x) {
    if (x <= table[0][0]) return table[0][1];
    for (let i = 1; i < table.length; i++) {
      if (x <= table[i][0]) {
        const k = (x - table[i - 1][0]) / (table[i][0] - table[i - 1][0]);
        return table[i - 1][1] + (table[i][1] - table[i - 1][1]) * k;
      }
    }
    return table[table.length - 1][1];
  }

  rampColour(table, x) {
    const cols = table.map(([at, text]) => [at, this.colour(text)[0]]);
    if (x <= cols[0][0]) return cols[0][1].clone();
    for (let i = 1; i < cols.length; i++) {
      if (x <= cols[i][0]) return cols[i - 1][1].clone().lerp(cols[i][1], (x - cols[i - 1][0]) / (cols[i][0] - cols[i - 1][0]));
    }
    return cols[cols.length - 1][1].clone();
  }

  // a line through greenhouse points ([x, y, z]); dashed lines get their distances
  line(points, material, loop = false) {
    const g = new this.T.BufferGeometry().setFromPoints(points.map((p) => this.v(p[0], p[1], p[2] || 0)));
    const obj = loop ? new this.T.LineLoop(g, material) : new this.T.Line(g, material);
    if (material.isLineDashedMaterial) obj.computeLineDistances();
    return this.add(obj);
  }

  segments(pairs, material) {
    const pts = [];
    for (const [a, b] of pairs) pts.push(this.v(a[0], a[1], a[2] || 0), this.v(b[0], b[1], b[2] || 0));
    const obj = new this.T.LineSegments(new this.T.BufferGeometry().setFromPoints(pts), material);
    if (material.isLineDashedMaterial) obj.computeLineDistances();
    return this.add(obj);
  }

  // a flat polygon in a plane of the greenhouse: local 2D points (u, v) with holes, placed by o + u e1 + v e2 (the texture
  // coordinates are u and v in metres); with `depth` a slab of that thickness towards e1 x e2 (snow on a roof)
  facePolygon(outline, holes, o, e1, e2, material, depth = 0) {
    const T = this.T;
    const shape = new T.Shape(outline.map((p) => new T.Vector2(p[0], p[1])));
    for (const h of holes || []) shape.holes.push(new T.Path(h.map((p) => new T.Vector2(p[0], p[1]))));
    const g = depth ? new T.ExtrudeGeometry(shape, { depth, bevelEnabled: false }) : new T.ShapeGeometry(shape);
    const n = cross3(e1, e2);
    const pos = g.attributes.position;
    for (let i = 0; i < pos.count; i++) {
      const u = pos.getX(i);
      const w = pos.getY(i);
      const d = depth ? pos.getZ(i) : 0;
      const m = hm3dMap(o[0] + e1[0] * u + e2[0] * w + n[0] * d, o[1] + e1[1] * u + e2[1] * w + n[1] * d, o[2] + e1[2] * u + e2[2] * w + n[2] * d);
      pos.setXYZ(i, m[0], m[1], m[2]);
    }
    g.computeVertexNormals();
    return this.add(new T.Mesh(g, material));
  }

  // a polygon of the floor plan at height z
  planPolygon(points, z, material, holes) {
    return this.facePolygon(points, holes, [0, 0, z], [1, 0, 0], [0, 1, 0], material);
  }

  // a disc around (x, y) at height z whose colour runs from the middle to the rim (and its alpha)
  disc(x, y, z, r, inner, outer, extra = {}) {
    const T = this.T;
    const g = new T.CircleGeometry(r, 72);
    const pos = g.attributes.position;
    const cols = new Float32Array(pos.count * 4);
    const [ci, ai] = inner;
    const [co, ao] = outer;
    for (let i = 0; i < pos.count; i++) {
      const u = pos.getX(i);
      const w = pos.getY(i);
      const k = Math.min(1, Math.hypot(u, w) / r);
      const m = hm3dMap(x + u, y + w, z);
      pos.setXYZ(i, m[0], m[1], m[2]);
      const col = ci.clone().lerp(co, k);
      cols.set([col.r, col.g, col.b, ai + (ao - ai) * k], i * 4);
    }
    g.setAttribute("color", new T.BufferAttribute(cols, 4));
    g.computeVertexNormals();
    const transparent = ai < 1 || ao < 1;
    const mat = extra.lit
      ? new T.MeshStandardMaterial({ vertexColors: true, roughness: extra.roughness ?? 1, metalness: 0, side: T.DoubleSide, envMapIntensity: extra.env ?? 0.15 })
      : new T.MeshBasicMaterial({ vertexColors: true, side: T.DoubleSide, transparent, depthWrite: !transparent, toneMapped: false, ...(extra.additive ? { blending: T.AdditiveBlending } : {}) });
    const mesh = this.add(new T.Mesh(g, mat));
    mesh.receiveShadow = Boolean(extra.lit);
    return mesh;
  }

  // a thin profile (aluminium) from a to b (greenhouse points)
  profile(a, b, radius, material) {
    const T = this.T;
    const A = this.v(...a);
    const B = this.v(...b);
    const len = A.distanceTo(B);
    if (len < 1e-4) return null;
    const mesh = new T.Mesh(new T.CylinderGeometry(radius, radius, len, 6), material);
    mesh.position.copy(A).add(B).multiplyScalar(0.5);
    mesh.quaternion.setFromUnitVectors(new T.Vector3(0, 1, 0), B.clone().sub(A).normalize());
    mesh.castShadow = true;
    return this.add(mesh);
  }

  canvasTexture(w, h, draw) {
    const cv = document.createElement("canvas");
    cv.width = w;
    cv.height = h;
    draw(cv.getContext("2d"), w, h);
    const tex = new this.T.CanvasTexture(cv);
    tex.colorSpace = this.T.SRGBColorSpace;
    return tex;
  }

  // a text label of constant screen size (scaled in placeLabels). A label of an object is depth tested: what stands in front of it
  // hides it (and it shows through clear glass only); the labels of the sky (sun, moon) are drawn over everything. Also: `prio` orders the overlap check, `drop` hides it on overlap
  label(text, at, opts = {}) {
    const T = this.T;
    const px = (opts.size || 1) * VIEW3D.labelPx;
    const scale = 3; // canvas pixels per CSS pixel (sharp on high-density screens)
    const font = `${opts.weight || 500} ${px * scale}px Roboto, "Segoe UI", system-ui, sans-serif`;
    const probe = document.createElement("canvas").getContext("2d");
    probe.font = font;
    const w = Math.ceil(probe.measureText(String(text)).width + px * scale * 0.6);
    const h = Math.ceil(px * scale * 1.5);
    const tex = this.canvasTexture(w, h, (ctx) => {
      ctx.font = font;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.lineJoin = "round";
      if (opts.halo) {
        ctx.strokeStyle = opts.halo;
        ctx.lineWidth = px * scale * 0.28;
        ctx.strokeText(String(text), w / 2, h / 2);
      }
      ctx.fillStyle = opts.fill || "#000";
      ctx.fillText(String(text), w / 2, h / 2);
    });
    const sprite = new T.Sprite(this.spriteMat({ map: tex, sizeAttenuation: false, depthTest: opts.sky ? false : opts.depthTest !== false }));
    sprite.center.set(0.5, opts.anchor === "bottom" ? 0 : opts.anchor === "top" ? 1 : 0.5);
    sprite.position.copy(at);
    sprite.renderOrder = 10;
    sprite.userData.label = { w: w / scale, h: h / scale, prio: opts.prio || 0, drop: Boolean(opts.drop) };
    sprite.userData.text = String(text);
    this.labels.push(sprite);
    return opts.sky ? this.addSky(sprite) : this.add(sprite);
  }

  // labels keep their size on the screen and do not cover each other (a label that would is hidden when it may be dropped)
  placeLabels() {
    if (!this.labels.length) return;
    const [W, H] = this.size;
    const k = (2 * Math.tan((this.camera.fov * DEG) / 2)) / H;
    const placed = [];
    const p = new this.T.Vector3();
    for (const s of [...this.labels].sort((a, b) => b.userData.label.prio - a.userData.label.prio)) {
      const L = s.userData.label;
      s.scale.set(L.w * k, L.h * k, 1);
      s.getWorldPosition(p).project(this.camera);
      if (p.z > 1 || p.z < -1) { s.visible = false; L.shown = false; continue; }
      const x = ((p.x + 1) / 2) * W;
      const y = ((1 - p.y) / 2) * H;
      const top = s.center.y === 0 ? y - L.h : s.center.y === 1 ? y : y - L.h / 2;
      const box = [x - L.w / 2, top, x + L.w / 2, top + L.h];
      const meets = placed.some((o) => box[0] < o[2] && box[2] > o[0] && box[1] < o[3] && box[3] > o[1]);
      L.shown = !(meets && L.drop);
      s.visible = L.shown;
      if (L.shown) placed.push(box);
    }
  }

  // the moon's bright limb points towards the sun on the screen: its turn follows the camera (the drawing's rule)
  placeMoon() {
    const m = this.moon;
    if (!m) return;
    const at = m.getWorldPosition(new this.T.Vector3());
    const a = at.clone().project(this.camera);
    const b = at.clone().add(m.userData.limb).project(this.camera);
    const dx = (b.x - a.x) * this.size[0];
    const dy = (b.y - a.y) * this.size[1];
    if (Math.hypot(dx, dy) > 1e-9) m.material.rotation = Math.atan2(dy, dx);
  }

  // ---------------------------------------------------------------- the scene
  build() {
    const T = this.T;
    this.clear();
    this.root = new T.Group();
    this.scene.add(this.root);
    this.sky = this.add(new T.Group());
    const input = this.input;
    const L = hm3dLayout({ ...input, spotId: null });
    this.layout = L;
    this.marks = [];
    this.rays = null;
    this.sunInfo = null;
    this.focusBodies = new Map();
    this.spotAnchors = new Map();
    this.curSpot = null;
    this.curVariant = null;
    const { look, gl, skyCols, opts, detail, c, sky, compassKnown } = L;
    const t = input.t || {};
    const R = VIEW3D.skyRadius;
    // the weather of the sky answer (category only; no amounts are invented): it dims the sun, wets or snows on the ground
    // and the house, thickens the haze
    const wcat = sky && sky.weather && opts.weather !== false ? sky.weather.category : null;
    L.wcat = wcat;
    L.overcast = ["cloudy", "rain", "snow", "fog", "thunder"].includes(wcat);
    L.wet = wcat === "rain" || wcat === "thunder";
    L.snow = wcat === "snow";
    L.foggy = wcat === "fog";
    // the cloud cover (0..100 %): the weather entity's own number when it has one, else a fixed share per category (VIEW3D.coverOf)
    const given = sky && sky.weather && hmFinite(sky.weather.cloud_coverage) ? Math.max(0, Math.min(100, sky.weather.cloud_coverage)) : null;
    L.cover = wcat ? (given !== null && !["fog", "snow", "rain", "thunder"].includes(wcat) ? given : (VIEW3D.coverOf[wcat] ?? given ?? 0)) : 0;
    const sun = sky && sky.sun && hmFinite(sky.sun.azimuth) && hmFinite(sky.sun.elevation) ? sky.sun : null;
    L.sunEl = sun ? sun.elevation : null;
    L.sunColour = sun ? this.rampColour(VIEW3D.sunColour, sun.elevation) : new T.Color(0xffffff);
    L.warm = sun ? 1 - smooth(sun.elevation / VIEW3D.sunFull) : 0; // how low the sun stands (1 at the horizon)
    // the ground's colours: snow covers them, rain darkens them
    const snowCol = this.colour(look.snow)[0];
    const groundCols = gl.ground.map((text) => {
      const col = this.colour(text)[0];
      if (L.snow) return col.lerp(snowCol, 0.92);
      if (L.wet) return col.multiplyScalar(VIEW3D.wet.ground);
      return col;
    });
    L.groundCols = groundCols;
    const fogCol = this.colour(look.fog)[0];
    const horizon = this.colour(skyCols[1])[0];
    if (L.foggy) horizon.lerp(fogCol, VIEW3D.fogDome);
    // a closed cloud cover greys the daytime sky (a night sky is dark already); thunder clouds are darker still
    const skyGrey = !L.darkSky && !L.foggy && L.cover > VIEW3D.greyFrom
      ? ((L.cover - VIEW3D.greyFrom) / (100 - VIEW3D.greyFrom)) * (wcat === "thunder" ? VIEW3D.greyThunder : VIEW3D.greyMax) : 0;
    horizon.lerp(this.colour(look.cloudDark)[0], skyGrey * 0.7);
    this.scene.background = horizon;
    // aerial haze: far ground and far objects take the horizon colour (the drawing's perspective haze); fog is thicker
    this.scene.fog = L.foggy ? new T.Fog(fogCol, L.Rd * 0.5, L.Rd * 3.5) : new T.Fog(horizon, L.Rd * 4, R * 0.6);

    // sky dome: zenith colour at the top, horizon colour at the horizon, the far ground below it; around the sun a glow whose
    // colour and strength follow the sun's elevation (red at the horizon, a faint halo by day, a dying glow after sunset)
    {
      const g = new T.SphereGeometry(R, ...VIEW3D.domeSegments);
      const pos = g.attributes.position;
      const cols = new Float32Array(pos.count * 3);
      const top = this.colour(skyCols[0])[0];
      const hor = horizon.clone();
      const below = groundCols[1].clone();
      if (L.foggy) { top.lerp(fogCol, VIEW3D.fogDome); below.lerp(fogCol, VIEW3D.fogDome); }
      top.lerp(this.colour(look.cloudDark)[0], skyGrey);
      const glow = sun && compassKnown && !detail && !L.foggy ? this.ramp(VIEW3D.sunGlow, sun.elevation) * (L.overcast ? 0.35 : 1) : 0;
      const glowCol = sun ? this.rampColour(VIEW3D.sunGlowColour, sun.elevation) : null;
      const sunDir = sun && compassKnown ? hm3dSkyDir(c, sun.azimuth, Math.max(-8, sun.elevation)) : null;
      const sunAz = sunDir ? Math.atan2(-sunDir[2], sunDir[0]) : 0;
      const sunElR = sunDir ? Math.asin(Math.max(-1, Math.min(1, sunDir[1]))) : 0;
      for (let i = 0; i < pos.count; i++) {
        const el = Math.asin(Math.max(-1, Math.min(1, pos.getY(i) / R)));
        let col = el < 0 ? below.clone() : hor.clone().lerp(top, Math.pow(Math.min(1, el / (Math.PI / 2)), 0.85));
        if (glow > 0 && el >= -0.02) {
          let dAz = Math.atan2(-pos.getZ(i), pos.getX(i)) - sunAz;
          dAz = Math.atan2(Math.sin(dAz), Math.cos(dAz));
          const dEl = (el - sunElR) * VIEW3D.sunGlowFlat;
          const d2 = (dAz * dAz * Math.cos(sunElR) ** 2 + dEl * dEl) / (VIEW3D.sunGlowSpread * VIEW3D.sunGlowSpread);
          // a halo around the sun and a wide band that stays near the horizon (the evening red does not climb to the zenith)
          const k = glow * (0.8 * Math.exp(-d2) + 0.35 * Math.exp(-d2 / 8) * Math.exp(-Math.max(0, el) / VIEW3D.sunGlowBand));
          col = col.lerp(glowCol, Math.min(0.9, k));
        }
        cols.set([col.r, col.g, col.b], i * 3);
      }
      g.setAttribute("color", new T.BufferAttribute(cols, 3));
      const dome = this.addSky(new T.Mesh(g, new T.MeshBasicMaterial({ vertexColors: true, side: T.BackSide, depthWrite: false, fog: false, toneMapped: false })));
      dome.renderOrder = -10;
      this.buildEnvironment(dome);
    }

    // ground: the far plane and the disc of the drawing
    {
      const rough = L.wet ? VIEW3D.wet.roughness : 1;
      const far = this.disc(L.cx, L.cy, 0, R * 0.95, [groundCols[1], 1], [groundCols[1], 1], { lit: true, roughness: rough });
      far.renderOrder = -5;
      this.disc(L.cx, L.cy, VIEW3D.floorLift * 0.4, L.Rd, [groundCols[0], 1], [groundCols[1], 1], { lit: true, roughness: rough, env: L.wet ? 0.5 : 0.15 });
      const ring = Array.from({ length: 73 }, (_, i) => [L.cx + L.Rd * Math.cos((i * 2 * Math.PI) / 72), L.cy + L.Rd * Math.sin((i * 2 * Math.PI) / 72), VIEW3D.floorLift * 0.4]);
      this.line(ring, this.lineMat(gl.groundEdge));
    }

    L.sunVis = this.buildClouds(L); // (before the light: how freely the sun shines)
    if (!detail && L.plan) this.buildHouse(L);
    this.buildLight(L);
    this.buildContainers(L, t);
    if (L.rose) this.buildRose(L, t);
    if (!detail) this.buildSky(L, t);
    this.buildStars(L);
    if (!detail) this.buildIndoorTemperature(L, t);
    this.updateHud(L, t);
  }

  // the sky dome as the environment of the lit materials (reflections on frames, glass and plastic; a little of its light on
  // everything): a prefiltered map, rendered once per picture and freed with it
  buildEnvironment(dome) {
    const T = this.T;
    try {
      if (!this.pmrem) this.pmrem = new T.PMREMGenerator(this.renderer);
      const envScene = new T.Scene();
      const copy = new T.Mesh(dome.geometry, dome.material);
      envScene.add(copy);
      const target = this.pmrem.fromScene(envScene, 0, 0.1, VIEW3D.skyRadius * 1.5);
      envScene.remove(copy);
      this.envTarget = target;
      this.scene.environment = target.texture;
      this.scene.environmentIntensity = VIEW3D.envIntensity;
    } catch (err) {
      this.scene.environment = null; // without an environment the lights alone shade the picture
    }
  }

  buildHouse(L) {
    const T = this.T;
    const { gh, plan, gl, look, darkSky } = L;
    const lift = VIEW3D.floorLift;
    const xs = plan.map((p) => p[0]);
    const ys = plan.map((p) => p[1]);
    const box = { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
    const area = plan.reduce((s, p, i) => s + p[0] * plan[(i + 1) % plan.length][1] - plan[(i + 1) % plan.length][0] * p[1], 0);
    const frameMat = new T.MeshStandardMaterial({ color: this.colour(gl.frame)[0], metalness: 0.75, roughness: 0.35, envMapIntensity: VIEW3D.envIntensity });
    // gravel strip, floor (paving with joints), the base profile; snow covers the gravel, rain wets it and the paving
    const ring = hmGravelRing(plan, L.Rd, L.half);
    if (ring) {
      const grit = this.canvasTexture(64, 64, (ctx) => {
        ctx.fillStyle = gl.gravel;
        ctx.fillRect(0, 0, 64, 64);
        ctx.fillStyle = gl.grit;
        for (const [x, y, r] of [[9, 14, 6], [41, 9, 4.5], [27, 37, 7], [55, 50, 5], [14, 55, 4]]) { ctx.beginPath(); ctx.arc(x, y, r, 0, 2 * Math.PI); ctx.fill(); }
      });
      grit.wrapS = T.RepeatWrapping;
      grit.wrapT = T.RepeatWrapping;
      grit.repeat.set(1 / 0.28, 1 / 0.28); // the drawing's grit pattern repeats every 14 px = 0.14 m; one tile here holds two
      const gravelMat = L.snow
        ? new T.MeshStandardMaterial({ color: L.groundCols[1], roughness: 0.95, side: T.DoubleSide, envMapIntensity: 0.3 })
        : new T.MeshStandardMaterial({ map: grit, roughness: L.wet ? VIEW3D.wet.roughness : 1, side: T.DoubleSide, envMapIntensity: L.wet ? 0.6 : 0.15 });
      if (L.wet) gravelMat.color.multiplyScalar(VIEW3D.wet.paving);
      const mesh = this.planPolygon(ring, lift * 0.6, gravelMat, [plan]);
      mesh.receiveShadow = true;
    }
    const pavingCol = this.colour(gl.paving)[0];
    if (L.wet) pavingCol.multiplyScalar(VIEW3D.wet.paving);
    const floor = this.planPolygon(plan, lift, new T.MeshStandardMaterial({ color: pavingCol, roughness: L.wet ? VIEW3D.wet.roughness : 0.9, side: T.DoubleSide, envMapIntensity: L.wet ? 0.6 : 0.2 }));
    floor.receiveShadow = true;
    {
      const step = SCENE_STYLE.paving;
      const pairs = [];
      for (let x = box.x0 + step; x < box.x1 - 1e-6; x += step) for (const [a, b] of clipToPolygon(plan, [x, box.y0], [x, box.y1])) pairs.push([[...a, lift * 1.3], [...b, lift * 1.3]]);
      for (let y = box.y0 + step; y < box.y1 - 1e-6; y += step) for (const [a, b] of clipToPolygon(plan, [box.x0, y], [box.x1, y])) pairs.push([[...a, lift * 1.3], [...b, lift * 1.3]]);
      if (pairs.length) this.segments(pairs, this.lineMat(gl.joint));
    }
    const eave = hmFinite(gh.eave_height_m) ? gh.eave_height_m : null;
    const ridge = hmFinite(gh.ridge_height_m) ? gh.ridge_height_m : null;
    if (eave === null) {
      // heights not stored: dashed corner posts of a symbolic height, as in the drawing (a drawing aid labelled unknown)
      const hp = Math.max(0.6, Math.min(box.x1 - box.x0, box.y1 - box.y0) * 0.22);
      const dash = this.dashMat(look.placeholder, 0.08, 0.06, { opacity: 0.8, transparent: true });
      this.segments(plan.map((p) => [[p[0], p[1], 0], [p[0], p[1], hp]]), dash);
      this.line(plan.map((p) => [p[0], p[1], hp]), dash, true);
      const cam = L.pose.pos;
      const far = plan.reduce((best, p) => (Math.hypot(p[0] - cam[0], p[1] - cam[1]) > Math.hypot(best[0] - cam[0], best[1] - cam[1]) ? p : best), plan[0]);
      if (!this.input.compact) this.label(this.input.t.sc_heights_unknown, this.v(far[0], far[1], hp), { fill: gl.text, halo: gl.halo, size: 0.9, anchor: "bottom", prio: 5 });
      return;
    }
    const roof = gh.roof && ridge !== null ? gh.roof : null;
    const along = roof && roof.ridge_axis === "x";
    const across = roof && roof.ridge_axis === "y";
    const ridgeAt = along ? (box.y0 + box.y1) / 2 : across ? (box.x0 + box.x1) / 2 : null;
    const kinds = new Map(((gh.surfaces || [])).map((x) => [x.key, x.kind || null]));
    const areas = new Map((gh.surfaces || []).filter((x) => Array.isArray(x.glazed_areas) && x.glazed_areas.length).map((x) => [x.key, x.glazed_areas]));
    const a = darkSky ? 0.7 : 1;
    const glassWall = new T.MeshStandardMaterial({ color: this.colour(gl.glassTint)[0], transparent: true, opacity: VIEW3D.glass * a, roughness: 0.08, metalness: 0, side: T.DoubleSide, depthWrite: false });
    const glassRoof = new T.MeshStandardMaterial({ color: this.colour(L.skyCols[1])[0].lerp(this.colour(gl.glassTint)[0], 0.5), transparent: true, opacity: VIEW3D.glass * 1.15 * a, roughness: 0.08, metalness: 0, side: T.DoubleSide, depthWrite: false });
    // the reflections of the sky and the sun on the glass, added on top of the tint: a black dielectric reflects only at the
    // edges (Fresnel) and in the sun's direction, so the panes read as glass without a second rendering of the scene
    // (an additive layer is never fogged: fog would add its own colour instead of fading the layer out)
    const gloss = new T.MeshStandardMaterial({ color: 0x000000, roughness: 0.2, metalness: 0, side: T.DoubleSide, transparent: true, blending: T.AdditiveBlending, depthWrite: false, envMapIntensity: VIEW3D.glassGloss * (L.foggy ? 0.5 : 1), fog: false }); // (fog halves the reflections)
    const panel = new T.MeshStandardMaterial({ color: this.colour(gl.frame)[0], transparent: true, opacity: 0.14, roughness: 0.6, side: T.DoubleSide, depthWrite: false });
    // rain: droplets (roof) and runs (walls) on the panes, repeating every VIEW3D.rainTile metres (the face's texture
    // coordinates are metres); snow: a slab on each roof slope with a lumpy edge hanging over the eave
    const drops = L.wet ? [this.rainTexture(false), this.rainTexture(true)].map((tex) => {
      tex.wrapS = T.RepeatWrapping;
      tex.wrapT = T.RepeatWrapping;
      tex.repeat.set(1 / VIEW3D.rainTile, 1 / VIEW3D.rainTile);
      return new T.MeshBasicMaterial({ map: tex, transparent: true, depthWrite: false, side: T.DoubleSide, toneMapped: false, fog: false, opacity: darkSky ? 0.35 : 0.5 });
    }) : null;
    const snowMat = L.snow ? new T.MeshStandardMaterial({ color: L.groundCols[1], roughness: 0.95, envMapIntensity: 0.4 }) : null;
    const snowRnd = mulberry32(11);
    const edges = new Map();
    const edge = (p, q, r) => {
      const k = [p, q].map((x) => x.map((n) => n.toFixed(3)).join(",")).sort().join("|");
      if (!edges.has(k)) edges.set(k, [p, q, r]);
    };
    const R0 = VIEW3D.frameRadius;
    const mid = [L.cx, L.cy];
    // one face: glass, or a frame-coloured panel with glass rectangles (glazed areas), its profiles and its material hint
    const face = (key, pts3, o, e1, e2, outward, isRoof) => {
      const local = pts3.map((p) => [dot3(sub3(p, o), e1), dot3(sub3(p, o), e2)]);
      const rects = areas.get(key);
      const pane = (poly) => {
        this.facePolygon(poly, null, o, e1, e2, isRoof ? glassRoof : glassWall).renderOrder = 2;
        this.facePolygon(poly, null, o, e1, e2, gloss).renderOrder = 2;
        if (drops) this.facePolygon(poly, null, o, e1, e2, drops[isRoof ? 0 : 1]).renderOrder = 3;
      };
      if (rects) {
        const holes = rects.map((r) => [[r.x, r.y], [r.x + r.width, r.y], [r.x + r.width, r.y + r.height], [r.x, r.y + r.height]]);
        this.facePolygon(local, holes, o, e1, e2, panel).renderOrder = 2;
        for (const h of holes) {
          pane(h);
          const at = (p) => add3(o, add3(scale3(e1, p[0]), scale3(e2, p[1])));
          for (let i = 0; i < 4; i++) edge(at(h[i]), at(h[(i + 1) % 4]), R0 * 0.6);
        }
      } else {
        pane(local);
      }
      for (let i = 0; i < pts3.length; i++) edge(pts3[i], pts3[(i + 1) % pts3.length], R0);
      this.hint(kinds.get(key) || null, local, o, e1, e2, outward, mid);
      if (snowMat && isRoof) this.snowCap(local, o, e1, e2, outward, snowMat, snowRnd);
    };
    for (let i = 0; i < plan.length; i++) {
      const p = plan[i];
      const q = plan[(i + 1) % plan.length];
      const wl = Math.hypot(q[0] - p[0], q[1] - p[1]) || 1;
      const n = area > 0 ? [q[1] - p[1], p[0] - q[0]] : [p[1] - q[1], q[0] - p[0]];
      const pts = [[p[0], p[1], 0], [q[0], q[1], 0], [q[0], q[1], eave]];
      if (roof) {
        const ka = along ? p[1] : p[0];
        const kb = along ? q[1] : q[0];
        if ((ka - ridgeAt) * (kb - ridgeAt) < 0) {
          const f = (ridgeAt - ka) / (kb - ka);
          pts.push([p[0] + f * (q[0] - p[0]), p[1] + f * (q[1] - p[1]), ridge]);
        }
      }
      pts.push([p[0], p[1], eave]);
      face(`wall_${i}`, pts, [p[0], p[1], 0], [(q[0] - p[0]) / wl, (q[1] - p[1]) / wl, 0], [0, 0, 1], [n[0], n[1], 0], false);
    }
    if (roof) {
      const slopes = along
        ? [[[box.x0, box.y0], [box.x1, box.y0], [0, -1]], [[box.x0, box.y1], [box.x1, box.y1], [0, 1]]]
        : [[[box.x0, box.y0], [box.x0, box.y1], [-1, 0]], [[box.x1, box.y0], [box.x1, box.y1], [1, 0]]];
      for (const [p, q, n] of slopes) {
        const ra = along ? [p[0], ridgeAt] : [ridgeAt, p[1]];
        const rb = along ? [q[0], ridgeAt] : [ridgeAt, q[1]];
        // the roof face above the eave edge on this side (decision 2: roof_<i> over eave edge i), as in the drawing
        const m2 = [(box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2];
        const idx = plan.findIndex((p0, k) => {
          const p1 = plan[(k + 1) % plan.length];
          const m = [(p0[0] + p1[0]) / 2 - m2[0], (p0[1] + p1[1]) / 2 - m2[1]];
          const parallel = along ? Math.abs(p1[1] - p0[1]) < 1e-6 : Math.abs(p1[0] - p0[0]) < 1e-6;
          return parallel && m[0] * n[0] + m[1] * n[1] > 0;
        });
        const up = [ra[0] - p[0], ra[1] - p[1], ridge - eave];
        const upLen = Math.hypot(...up) || 1;
        const p0 = idx >= 0 ? plan[idx] : p;
        const p1 = idx >= 0 ? plan[(idx + 1) % plan.length] : q;
        const el0 = Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) || 1;
        face(`roof_${idx}`, [[p[0], p[1], eave], [q[0], q[1], eave], [rb[0], rb[1], ridge], [ra[0], ra[1], ridge]],
          [p0[0], p0[1], eave], [(p1[0] - p0[0]) / el0, (p1[1] - p0[1]) / el0, 0], up.map((x) => x / upLen), [n[0], n[1], 0], true);
      }
    }
    for (const [p, q, r] of edges.values()) this.profile(p, q, r, frameMat);
  }

  // Rain on a pane: droplets (a bright highlight, a darker rim) for the roof, drops with runs for the walls; one tile of
  // VIEW3D.rainTile metres, transparent between the drops.
  rainTexture(runs) {
    const rnd = mulberry32(runs ? 5 : 3);
    return this.canvasTexture(256, 256, (ctx, w, h) => {
      ctx.clearRect(0, 0, w, h);
      if (runs) {
        ctx.lineWidth = 1.2;
        for (let i = 0; i < 9; i++) {
          const x = rnd() * w;
          const y0 = rnd() * h;
          const len = 30 + rnd() * 90;
          const g = ctx.createLinearGradient(0, y0, 0, y0 + len);
          g.addColorStop(0, "rgba(255,255,255,0)");
          g.addColorStop(0.8, "rgba(255,255,255,0.35)");
          g.addColorStop(1, "rgba(255,255,255,0.6)");
          ctx.strokeStyle = g;
          ctx.beginPath();
          ctx.moveTo(x, y0);
          ctx.lineTo(x + (rnd() - 0.5) * 3, y0 + len);
          ctx.stroke();
        }
      }
      const n = runs ? 40 : 60;
      for (let i = 0; i < n; i++) {
        const x = rnd() * w;
        const y = rnd() * h;
        const r = 1.5 + rnd() * rnd() * 6;
        const g = ctx.createRadialGradient(x - r * 0.3, y - r * 0.3, 0, x, y, r);
        g.addColorStop(0, "rgba(255,255,255,0.75)");
        g.addColorStop(0.55, "rgba(235,245,255,0.3)");
        g.addColorStop(0.85, "rgba(60,80,110,0.4)");
        g.addColorStop(1, "rgba(60,80,110,0)");
        ctx.fillStyle = g;
        ctx.beginPath();
        ctx.ellipse(x, y, r, r * (runs ? 1.3 : 1), 0, 0, 2 * Math.PI);
        ctx.fill();
      }
    });
  }

  // Snow on a roof slope: a slab of VIEW3D.snowDepth on the outside of the face, reaching from just below the ridge over the
  // eave by a lumpy VIEW3D.snowOverhang (a seeded jitter, so it stands still between pictures); it casts its shadow inside.
  snowCap(local, o, e1, e2, outward, material, rnd) {
    const us = local.map((p) => p[0]);
    const vs = local.map((p) => p[1]);
    const u0 = Math.min(...us);
    const u1 = Math.max(...us);
    const v1 = Math.max(...vs);
    const over = VIEW3D.snowOverhang;
    // the slab grows along e1 x e2: when that points inwards, the face is mirrored (u -> -u along -e1), so the slab always
    // lies on the outside with its lid facing out
    const n = cross3(e1, e2);
    const sgn = dot3(n, outward) >= 0 ? 1 : -1;
    const f1 = sgn > 0 ? e1 : scale3(e1, -1);
    const steps = Math.max(4, Math.round((u1 - u0) / 0.25));
    const poly = [];
    for (let i = 0; i <= steps; i++) {
      const u = u0 + ((u1 - u0) * i) / steps;
      const edgeV = i === 0 || i === steps ? 0 : -over * (0.3 + 0.7 * rnd());
      poly.push([sgn * u, edgeV]);
    }
    poly.push([sgn * u1, v1 - 0.03], [sgn * u0, v1 - 0.03]);
    const base = add3(o, scale3(n, sgn * 0.01));
    const mesh = this.facePolygon(poly, null, base, f1, e2, material, VIEW3D.snowDepth);
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.renderOrder = 2;
  }

  // Material hint in the lower outer corner of a face (stage W3-D5): masonry courses for a solid wall, channel lines for a
  // twin-wall sheet, folds for a film; nothing for glass or no material. "Outer" = the end of the face's lower edge farther
  // from the middle of the house across the first camera's view (the drawing takes the one farther out on the screen).
  hint(kind, local, o, e1, e2, outward, mid) {
    const T = this.T;
    const k = kind === "twin_wall_unknown" ? "twin_wall" : kind;
    if (!["solid", "twin_wall", "film"].includes(k)) return;
    const L = this.layout;
    const us = local.map((p) => p[0]);
    const vs = local.map((p) => p[1]);
    const u0 = Math.min(...us);
    const u1 = Math.max(...us);
    const W = u1 - u0;
    const Hh = Math.max(...vs);
    const w = Math.min(SCENE_STYLE.hintW, W * 0.25);
    const h = Math.min(SCENE_STYLE.hintH, Hh * 0.33);
    if (!(w > 0.02 && h > 0.02)) return;
    const end = (u) => add3(o, scale3(e1, u));
    const across = (p) => Math.abs((p[0] - mid[0]) * L.R[0] + (p[1] - mid[1]) * L.R[1]);
    const fromEnd = across(end(u1)) > across(end(u0));
    const nrm = cross3(e1, e2);
    const sgn = dot3(nrm, outward) >= 0 ? 1 : -1;
    const off = scale3(nrm, sgn * 0.004); // just outside the glass
    const at = (u, v) => add3(add3(o, off), add3(scale3(e1, fromEnd ? u1 - u : u0 + u), scale3(e2, v)));
    const hc = L.gl.hint;
    if (k === "solid") {
      const n = 5;
      const ch = h / n;
      const bl = ch * 2.4;
      for (let i = 0; i < n; i++) {
        const len = w * (1 - (i / n) * 0.7);
        const op = 0.6 - i * 0.1;
        const v0 = i * ch;
        const v1 = v0 + ch;
        const quad = [at(0, v0), at(len, v0), at(len, v1), at(0, v1)];
        const g = new T.BufferGeometry().setFromPoints([0, 1, 2, 0, 2, 3].map((j) => this.v(...quad[j])));
        this.add(new T.Mesh(g, this.basic(hc.solid, { transparent: true, opacity: op, depthWrite: false }))).renderOrder = 3;
        const pairs = [[at(0, v1), at(len, v1)]];
        for (let u = i % 2 ? bl / 2 : bl; u < len - bl * 0.15; u += bl) pairs.push([at(u, v0), at(u, v1)]);
        this.segments(pairs, this.lineMat(hc.solidJoint, { opacity: Math.min(1, op + 0.3) })).renderOrder = 3;
      }
    } else if (k === "twin_wall") {
      const n = 7;
      const pairs = [];
      for (let i = 0; i < n; i++) {
        const u = ((i + 0.5) * w) / n;
        pairs.push([at(u, 0), at(u, h * (1 - (i / n) * 0.6))]);
      }
      this.segments(pairs, this.lineMat(hc.twin, { opacity: 0.6 })).renderOrder = 3;
    } else {
      for (let j = 0; j < 3; j++) {
        const v = h * (0.22 + j * 0.28);
        const len = w * (1 - j * 0.25);
        const pts = [];
        for (let q = 0; q <= 12; q++) {
          const u = (len * q) / 12;
          pts.push(at(u, v + h * 0.06 * Math.sin((u / w) * Math.PI * 3 + j)));
        }
        this.line(pts, this.lineMat(hc.film, { opacity: 0.7 - j * 0.2 })).renderOrder = 3;
      }
    }
  }

  // sun (or moon, or a soft light without placeable sun) with shadows, the sky's ambient light, weather dimming
  buildLight(L) {
    const T = this.T;
    const { sky, compassKnown, c, look, overcast } = L;
    const sun = sky && sky.sun && hmFinite(sky.sun.azimuth) && hmFinite(sky.sun.elevation) ? sky.sun : null;
    const moon = sky && sky.moon && sky.moon.value && hmFinite(sky.moon.value.azimuth) && hmFinite(sky.moon.value.elevation) ? sky.moon.value : null;
    const target = this.v(L.cx, L.cy, 0);
    const free = L.sunVis === undefined ? 1 : L.sunVis; // the cloud field's gap at the sun
    const dim = L.wcat === "thunder" ? VIEW3D.thunder : overcast ? VIEW3D.overcast : 0.3 + 0.7 * free;
    let ambient = (VIEW3D.ambient[L.skyOn ? L.skyPhase : "none"] ?? VIEW3D.ambient.none) * (L.foggy ? VIEW3D.fogAmbient : overcast ? VIEW3D.overcastAmbient : 1);
    if (L.lookName === "dark") ambient *= VIEW3D.ambientDarkLook;
    // the sky's light: the horizon colour of the palette, a little whitened, and when the sun is low its colour (the evening
    // red lies on everything); from the ground the ground's colour
    const skyLight = this.colour(L.skyCols[1])[0].lerp(new T.Color(0xffffff), VIEW3D.ambientWhite);
    if (sun && sun.elevation > -4 && !overcast) skyLight.lerp(L.sunColour, L.warm * VIEW3D.ambientWarm * smooth((sun.elevation + 4) / 4));
    const hemi = new T.HemisphereLight(skyLight, L.groundCols[0].clone(), ambient);
    this.add(hemi);
    let dir = null;
    let colour = new T.Color(0xffffff);
    let intensity = 0;
    let shadow = !overcast && free > 0.35;
    if (sun && compassKnown && sun.elevation > 0) {
      dir = hm3dSkyDir(c, sun.azimuth, sun.elevation);
      // the colour of the direct light by elevation (VIEW3D.sunColour) and its strength: dim and red at the horizon, full
      // and white above VIEW3D.sunFull degrees
      colour = L.sunColour.clone();
      const height = VIEW3D.sunLow + (1 - VIEW3D.sunLow) * smooth(sun.elevation / VIEW3D.sunFull);
      intensity = VIEW3D.sun * height * smooth(sun.elevation / VIEW3D.sunRamp) * dim;
    } else if (moon && compassKnown && moon.elevation > 0 && hmFinite(moon.illuminated_fraction)) {
      dir = hm3dSkyDir(c, moon.azimuth, moon.elevation);
      colour = this.colour(look.moonLit)[0];
      // (the moon's light fades in over its first degrees above the horizon, like the sun's; none while it is below it)
      intensity = VIEW3D.moon * moon.illuminated_fraction * dim * smooth(moon.elevation / VIEW3D.sunRamp);
    } else if (!compassKnown && !L.darkSky) {
      // (only by day: at night without a placeable moon there is no direct light, the sky's light alone remains; an invented
      // light would show as a glint on the glazing)
      // the sun cannot be placed: a soft light from the front right of the first view (the drawing's rule), 50 degrees up
      const p = [0.6 * L.R[0] - 0.8 * L.D[0], 0.6 * L.R[1] - 0.8 * L.D[1]];
      const n = Math.hypot(p[0], p[1]) || 1;
      dir = hm3dMap((p[0] / n) * Math.cos(50 * DEG), (p[1] / n) * Math.cos(50 * DEG), Math.sin(50 * DEG));
      intensity = VIEW3D.studio * (L.darkSky ? 0.4 : 1);
      shadow = false;
    }
    if (dir && intensity > 0) {
      const light = new T.DirectionalLight(colour, intensity);
      const d = new T.Vector3(...dir);
      const span = L.Rd * 1.6;
      light.position.copy(target).addScaledVector(d, L.Rd * 4);
      light.target.position.copy(target);
      this.add(light.target);
      if (shadow && VIEW3D.shadows && intensity > 0.05) {
        light.castShadow = true;
        light.shadow.mapSize.set(VIEW3D.shadowMap, VIEW3D.shadowMap);
        const cam = light.shadow.camera;
        cam.left = -span; cam.right = span; cam.top = span; cam.bottom = -span;
        cam.near = 0.1; cam.far = L.Rd * 10;
        light.shadow.bias = -0.0003;
        light.shadow.normalBias = 0.03;
        light.shadow.radius = VIEW3D.shadowSoft;
      }
      this.add(light);
    }
  }

  buildContainers(L, t) {
    const T = this.T;
    const { look, detail, slots, bodies, c, opts } = L;
    const input = this.input;
    const states = input.states || {};
    // lamps of the shown containers (the detail view: the lamps over its container), live state like the drawing
    const lampsBySpot = new Map();
    let houseGlow = null;
    let houseLamp = null;
    for (const light of (L.scene && L.scene.lights) || []) {
      if (detail && light.covers !== "greenhouse" && !(light.spot_ids || []).includes(detail.id)) continue;
      const live = hmLampState(light, states);
      if (opts.grow_light_glow === false || live.state === "off") continue;
      if (light.covers === "greenhouse") { if (!houseGlow || live.state === "on") { houseGlow = live; houseLamp = light; } continue; }
      for (const id of light.spot_ids || []) {
        if (!lampsBySpot.has(id)) lampsBySpot.set(id, []);
        lampsBySpot.get(id).push({ ...live, light });
      }
    }
    let lampLights = 0;
    // a lit lamp: a spot light from the lamp to what it lights (no cone, no glow; only the lit surfaces show it)
    const lampLight = (live, from, to, radius, lux) => {
      if (lampLights >= VIEW3D.lampLights) return;
      lampLights += 1;
      const col = new T.Color().setRGB(...live.rgb.map((x) => x / 255), T.SRGBColorSpace);
      const d = Math.max(from.distanceTo(to), 0.1);
      // the light falling on the target is the same however far the lamp hangs (intensity in candela = lux x d^2)
      const sl = new T.SpotLight(col, lux * live.intensity * d * d, 0, Math.min(70 * DEG, Math.max(15 * DEG, Math.atan(radius / d))), 0.8, 2);
      sl.position.copy(from);
      sl.target.position.copy(to);
      if (VIEW3D.lampShadows) {
        sl.castShadow = true;
        sl.shadow.mapSize.set(VIEW3D.lampShadowMap, VIEW3D.lampShadowMap);
        sl.shadow.bias = -0.0005;
        sl.shadow.normalBias = 0.02;
      }
      this.add(sl.target);
      this.add(sl);
    };
    if (houseGlow && L.plan && !detail) {
      const z = VIEW3D.floorLift * 1.5;
      if (houseGlow.state === "on") {
        const gh = L.gh || {};
        const zl = hmFinite(houseLamp.mount_height_m) ? houseLamp.mount_height_m : hmFinite(gh.eave_height_m) ? gh.eave_height_m : VIEW3D.lampHouseHeight;
        const xs = L.plan.map((p) => p[0]);
        const ys = L.plan.map((p) => p[1]);
        const mx = (Math.min(...xs) + Math.max(...xs)) / 2;
        const my = (Math.min(...ys) + Math.max(...ys)) / 2;
        const placed = hmFinite(houseLamp.x) && hmFinite(houseLamp.y);
        const reach = Math.max(...L.plan.map((p) => Math.hypot(p[0] - mx, p[1] - my)));
        lampLight(houseGlow, this.v(placed ? houseLamp.x : mx, placed ? houseLamp.y : my, zl), this.v(mx, my, 0), reach * 1.1, VIEW3D.lampHouseLux);
      } else {
        this.line(L.plan.map((p) => [p[0], p[1], z]), this.dashMat(look.sunGrey, 0.08, 0.06), true);
      }
    }
    const sceneAt = L.scene && L.scene.at ? Date.parse(L.scene.at) : NaN;
    const plastic = new T.MeshStandardMaterial({ color: this.colour(look.plastic.lit)[0], roughness: 0.45, metalness: 0, envMapIntensity: 0.6 });
    const edgeMat = this.lineMat(look.plastic.edge, { opacity: 0.55 });
    const shade = new T.Color(0x000000);
    const contact = VIEW3D.contactShadow * (L.darkSky ? 0.6 : 1);
    const ghostFill = this.basic(L.lookName === "dark" ? "rgba(148,163,184,0.10)" : "rgba(100,116,139,0.08)");
    const dash = this.dashMat(look.placeholder, 0.04, 0.03);
    const hidden = new T.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false });
    const up = new T.Vector3(...hm3dMap(0, 0, 1));
    let leafKit = null;
    let markerGeo = null;
    // a lamp without a stored position: above the container, towards the front right of the first view
    const aside = (() => { const p = [0.6 * L.R[0] - 0.8 * L.D[0], 0.6 * L.R[1] - 0.8 * L.D[1]]; const n = Math.hypot(p[0], p[1]) || 1; return [p[0] / n, p[1] / n]; })();
    for (const spot of L.shownSpots) {
      this.curSpot = spot.id; // everything added for this container is tagged with it (see pass())
      const body = bodies.get(spot.id);
      const h = Math.max(body.z1 - body.z0, 0.01);
      const mid = this.v(body.cx, body.cy, (body.z0 + body.z1) / 2);
      let geo;
      let basis = null;
      if (body.shape === "cylinder") {
        geo = new T.CylinderGeometry(body.r, body.r, h, VIEW3D.cylinderSegments);
      } else {
        geo = new T.BoxGeometry(body.len, h, body.wid);
        // local x along the heading u, local y up, local z = x cross y (= -v), a right-handed basis through hm3dMap
        basis = new T.Matrix4().makeBasis(new T.Vector3(...hm3dMap(body.u[0], body.u[1], 0)), up, new T.Vector3(...hm3dMap(-body.v[0], -body.v[1], 0)));
      }
      const place = (obj) => {
        obj.position.copy(mid);
        if (basis) obj.quaternion.setFromRotationMatrix(basis);
        else obj.quaternion.setFromUnitVectors(new T.Vector3(0, 1, 0), up);
        return this.add(obj);
      };
      if (body.known) {
        const mesh = place(new T.Mesh(geo, plastic));
        mesh.castShadow = true;
        mesh.receiveShadow = true;
        mesh.userData = { spot: spot.id };
        this.pickables.push(mesh);
        this.focusBodies.set(spot.id, mesh);
        place(new T.LineSegments(new T.EdgesGeometry(geo, 30), edgeMat));
        // the soft darkening at its foot (where the sky's light cannot reach), a little wider than the body
        this.disc(body.cx, body.cy, body.z0 + VIEW3D.floorLift * 2, body.ext * 1.3, [shade, contact], [shade, 0]).renderOrder = 1;
      } else {
        // size not stored: a dashed outline around its slots (the drawing's rule), a faint top, nothing solid
        if (body.shape === "cylinder") {
          const circle = (z) => Array.from({ length: 41 }, (_, i) => [body.cx + body.r * Math.cos((i * Math.PI) / 20), body.cy + body.r * Math.sin((i * Math.PI) / 20), z]);
          this.line(circle(body.z0), dash);
          this.line(circle(body.z1), dash);
          const posts = [0, 1, 2, 3].map((i) => [[body.cx + body.r * Math.cos((i * Math.PI) / 2), body.cy + body.r * Math.sin((i * Math.PI) / 2), body.z0], [body.cx + body.r * Math.cos((i * Math.PI) / 2), body.cy + body.r * Math.sin((i * Math.PI) / 2), body.z1]]);
          this.segments(posts, dash);
          this.planPolygon(circle(body.z1).slice(0, 40), body.z1, ghostFill);
        } else {
          place(new T.LineSegments(new T.EdgesGeometry(geo), dash)).computeLineDistances();
          const hu = body.len / 2;
          const hv = body.wid / 2;
          const top = [[-hu, -hv], [hu, -hv], [hu, hv], [-hu, hv]].map(([a, b2]) => [a * body.u[0] + b2 * body.v[0], a * body.u[1] + b2 * body.v[1]]);
          this.planPolygon(top.map((p) => [body.cx + p[0], body.cy + p[1]]), body.z1, ghostFill);
        }
        const proxy = place(new T.Mesh(geo, hidden));
        proxy.userData = { spot: spot.id };
        this.pickables.push(proxy);
        if (!input.compact) {
          this.curVariant = "focus"; // only in the container's own view
          this.label(t.sc_body_unknown, this.v(body.cx, body.cy, body.z1 + 0.05), { fill: L.gl.text, halo: L.gl.halo, size: 0.9, anchor: "bottom", prio: 4 });
          this.curVariant = null;
        }
      }
      this.spotAnchors.set(spot.id, this.v(body.cx, body.cy, body.z1 + 0.04)); // where the container's speech bubble hangs
      if (!input.compact) {
        // the house view's name label; the container's view has its own title. With tasks due at the container or its slots the
        // label is amber, carries the count and is never dropped (the task pin of the house view)
        const mine = (slots || []).filter((x) => x.spot_id === spot.id);
        const due = (Array.isArray(spot.tasks) ? spot.tasks.length : 0) + mine.reduce((n, x) => n + (Array.isArray(x.tasks) ? x.tasks.length : 0), 0);
        this.curVariant = "house";
        if (due) this.label(`! ${due} · ${spot.name}`, this.v(body.cx, body.cy, body.z1 + 0.04), { fill: VIEW3D.dueColour, halo: L.gl.halo, size: 0.86, anchor: "bottom", prio: 6 });
        else this.label(spot.name, this.v(body.cx, body.cy, body.z1 + 0.04), { fill: L.gl.text, halo: L.gl.halo, size: 0.82, anchor: "bottom", prio: 1, drop: true });
        this.curVariant = null;
      }

      // slots: a marker facing the camera (colour by state plus a shape, as in the drawing), leaves on planted slots. Each slot is
      // drawn twice: small in the house view ("house"), large with the crop's letters and the selection ring in the container's own
      // view ("focus"); pass() shows the one that fits
      const own = slots.filter((s) => s.spot_id === spot.id && hmFinite(s.x) && hmFinite(s.y) && hmFinite(s.z));
      const rBig = hmSlotRadius(own);
      const rSmall = Math.max(0.05, Math.min(rBig * 0.8, 0.08));
      const offset = body.shape === "box" ? (body.known ? body.wid / 2 : 0.03) : 0;
      for (const [variant, r] of [["house", rSmall], ["focus", rBig]]) {
        const big = variant === "focus";
        this.curVariant = variant;
        for (const s of own) {
          const f = hmFinite(s.azimuth) ? hm3dPlanDir(c, s.azimuth) : null;
          // a slot with a direction: the marker lies flat on the body surface, facing out (owner 2026-11-04: on the wall, not
          // floating in front of it); a slot without a direction faces the camera, on the top of a closed body
          const out = f ? offset + VIEW3D.markerLift : 0;
          const x = s.x + (f ? f[0] * out : 0);
          const y = s.y + (f ? f[1] * out : 0);
          let z = s.z + r * 0.9;
          if (!f && body.known) z = Math.max(z, body.z1 + r * 0.9);
          const state = ["free", "planted", "awaiting_confirmation", "booked", "blocked"].includes(s.state) ? s.state : "free";
          const crop = s.planting ? s.planting.crop : s.booking ? s.booking.crop : "";
          const letters = big && crop && state !== "free" ? crop.slice(0, 2) : "";
          const selected = Boolean(big && s.id === input.slotId);
          const kLeaf = state === "planted" ? hmLeafScale(s, sceneAt) : 0;
          const due = big && Array.isArray(s.tasks) && s.tasks.length > 0; // a task due now: the amber dot of the task pins
          const tkey = `${state}|${selected}|${letters}|${kLeaf ? 1 : 0}|${due ? 1 : 0}`;
          if (!this.markTex.has(tkey)) this.markTex.set(tkey, this.markerTexture(look, state, selected, letters, Boolean(kLeaf), due));
          const size = r * 2 * 1.6; // the texture holds the marker (radius 40 of 64 px) and the selection ring
          let sprite;
          if (f) {
            markerGeo = markerGeo || new T.PlaneGeometry(1, 1);
            sprite = new T.Mesh(markerGeo, new T.MeshBasicMaterial({
              map: this.markTex.get(tkey), transparent: true, depthWrite: false, fog: false, toneMapped: false,
              polygonOffset: true, polygonOffsetFactor: -2, polygonOffsetUnits: -2,
            }));
            sprite.position.copy(this.v(x, y, z));
            sprite.lookAt(this.v(x + f[0], y + f[1], z)); // the plane's front (+z) faces out, the texture stays upright
            sprite.scale.set(size, size, 1);
          } else {
            sprite = new T.Sprite(this.spriteMat({ map: this.markTex.get(tkey) }));
            sprite.position.copy(this.v(x, y, z));
            sprite.scale.set(size, size, 1);
          }
          sprite.renderOrder = 4;
          sprite.userData = { spot: spot.id, slot: s.id };
          this.add(sprite);
          this.pickables.push(sprite);
          this.marks.push({ sprite, spot: spot.id, slot: s.id, variant, state, letters, leafy: Boolean(kLeaf), look, due });
          if (kLeaf) {
            leafKit = leafKit || { geo: new T.SphereGeometry(1, ...VIEW3D.leafSegments), mats: look.leaf.map((col) => new T.MeshStandardMaterial({ color: this.colour(col)[0], roughness: 0.6, envMapIntensity: 0.4 })) };
            this.leaves(leafKit, x, y, z, f, r, kLeaf, hmHashTurn(s.id));
          }
        }
      }
      this.curVariant = null;

      // the lamps over the container light it (and the floor around it); a lamp in an unknown state keeps its dashed ring
      for (const live of lampsBySpot.get(spot.id) || []) {
        const zTop = body.z1 + SCENE_GLOW.lift;
        const rr = Math.max(body.ext, SCENE_GLOW.minR) + SCENE_GLOW.pad;
        if (live.state !== "on") {
          const ring = Array.from({ length: 37 }, (_, i) => [body.cx + rr * Math.cos((i * Math.PI) / 18), body.cy + rr * Math.sin((i * Math.PI) / 18), zTop]);
          this.line(ring, this.dashMat(look.sunGrey, 0.05, 0.04));
          continue;
        }
        const lamp = live.light;
        const from = hmFinite(lamp.x) && hmFinite(lamp.y) && hmFinite(lamp.mount_height_m)
          ? this.v(lamp.x, lamp.y, lamp.mount_height_m)
          : this.v(body.cx + aside[0] * (body.ext + VIEW3D.lampAside), body.cy + aside[1] * (body.ext + VIEW3D.lampAside), body.z1 + VIEW3D.lampAbove);
        lampLight(live, from, mid, Math.max(rr * 2, h * 0.65), VIEW3D.lampLux);
      }
      this.curSpot = null;
    }
    this.buildTech(L);
  }

  // The technology area (stage 5, decision 224): a pad beside the greenhouse labelled as a schematic, one row of cells per lane,
  // the parts as simple shapes coloured by their live state (flat colours: readable by night), the edges of the answer as lines
  // coloured by their flow; the scene's lamps in a lane of their own. Nothing here is a place or a size of a real part.
  buildTech(L) {
    this.techAt = new Map();
    this.techRing = null;
    const g = L.tech;
    if (!g) return;
    const T = this.T;
    const input = this.input;
    const t = input.t || {};
    const labels = { kinds: t.tech_kinds || {}, quantities: t.tech_quantities || {}, states: t.tech_states || {}, reasons: t.tech_reasons || {}, unassigned: t.tech_unassigned || "", valve_open: t.tech_valve_open || "", valve_closed: t.tech_valve_closed || "" };
    const lang = input.lang || "en";
    const S = VIEW3D.techState;
    this.curSpot = TECH_ID;
    // the pad (flat, never a blocker) and its outline; a click on it in the house flies to the area
    const corners = [[g.x0, g.y0], [g.x0 + g.len, g.y0], [g.x0 + g.len, g.y0 + g.wid], [g.x0, g.y0 + g.wid]];
    const pad = this.planPolygon(corners, VIEW3D.floorLift * 2, this.basic(L.gl.floor || "#cbd5e1", { opacity: 0.85, transparent: true }));
    pad.userData = { spot: TECH_ID };
    this.pickables.push(pad);
    this.line([...corners, corners[0]].map((q) => [q[0], q[1], VIEW3D.floorLift * 3]), this.dashMat(L.gl.text, 0.12, 0.08));
    this.curVariant = "house";
    this.label(t.s3_tech_area || "Technology (schematic)", this.v(g.cx, g.cy, g.height + 0.25), { fill: L.gl.text, halo: L.gl.halo, size: 0.9, anchor: "bottom", prio: 5 });
    this.curVariant = "focus";
    this.label(t.s3_tech_area || "Technology (schematic)", this.v(g.cx, g.y0 - 0.15, 0.05), { fill: L.gl.text, halo: L.gl.halo, size: 0.9, anchor: "top", prio: 5 });
    for (const lane of g.lanes) {
      const name = lane.kind === "lamps" ? t.s3_tech_lamps || "Lamps" : lane.kind === "unplaced" ? t.tech_lane_unplaced || "" : lane.name || "";
      if (name) this.label(name, this.v(lane.x0 + 0.1, lane.y0 + 0.12, 0.05), { fill: L.gl.text, halo: L.gl.halo, size: 0.72, anchor: "bottom", prio: 3, drop: true });
    }
    this.curVariant = null;
    const box = (w, h, d) => new T.BoxGeometry(w, h, d);
    const shapeOf = (kind) => {
      if (kind === "tank") return [new T.CylinderGeometry(0.26, 0.26, 0.55, 28), 0.55];
      if (kind === "storage") return [new T.CylinderGeometry(0.22, 0.22, 0.75, 28), 0.75];
      if (kind === "valve") return [new T.OctahedronGeometry(0.15), 0.3];
      if (kind === "sensor") return [new T.SphereGeometry(0.1, 16, 12), 0.2];
      if (kind === "collector") return [box(0.6, 0.06, 0.4), 0.06];
      if (kind === "container") return [box(0.32, 0.32, 0.32), 0.32];
      if (kind === "lamp") return [box(0.4, 0.06, 0.18), 0.06];
      if (kind === "dosing") return [box(0.2, 0.3, 0.2), 0.3];
      return [box(0.3, 0.3, 0.3), 0.3]; // pump, heat, heater, consumer
    };
    for (const [id, cell] of g.nodes) {
      const n = cell.node;
      let kind;
      let state;
      let title;
      if (n) {
        kind = n.kind;
        state = n.state;
        title = n.label ? String(n.label) : hmTechTitle(n, labels);
      } else {
        kind = "lamp";
        const live = hmLampState(cell.light, input.states);
        state = live.state === "on" ? "on" : live.state === "off" ? "off" : "unknown";
        title = cell.light.name || "";
      }
      const [geo, h] = shapeOf(kind);
      const lift = kind === "lamp" ? 0.55 : kind === "collector" ? 0.35 : h / 2;
      const colour = S[state] || S.unknown;
      const mesh = new T.Mesh(geo, this.basic(colour));
      mesh.position.copy(this.v(cell.x, cell.y, lift));
      if (kind === "collector") mesh.rotation.x = -0.6;
      mesh.userData = { spot: TECH_ID, tech: id };
      this.add(mesh);
      this.pickables.push(mesh);
      const outline = this.add(new T.LineSegments(new T.EdgesGeometry(geo, 30), this.lineMat(L.gl.text, { opacity: 0.55 })));
      outline.position.copy(mesh.position);
      outline.rotation.copy(mesh.rotation);
      // a tank shows its level as a band (only a known level; an unknown one stays the plain tank)
      if (kind === "tank" && n && hmFinite(n.level_pct)) {
        const k = Math.max(0, Math.min(1, n.level_pct / 100));
        if (k > 0.01) {
          const fill = new T.Mesh(new T.CylinderGeometry(0.275, 0.275, 0.55 * k, 28), this.basic("rgba(37,99,235,0.75)"));
          fill.position.copy(this.v(cell.x, cell.y, (0.55 * k) / 2));
          fill.userData = { spot: TECH_ID, tech: id };
          this.add(fill);
          this.pickables.push(fill);
        }
      }
      const top = this.v(cell.x, cell.y, (kind === "lamp" ? 0.6 : kind === "collector" ? 0.6 : h) + 0.05);
      this.techAt.set(id, top);
      this.curVariant = "focus";
      const value = n ? hmTechValue(n, labels, lang) : (t.tech_states && t.tech_states[state]) || state;
      this.label(title, top, { fill: L.gl.text, halo: L.gl.halo, size: 0.66, anchor: "bottom", prio: 2, drop: true });
      if (value) this.label(value, this.v(cell.x, cell.y, 0.04), { fill: L.gl.text, halo: L.gl.halo, size: 0.6, anchor: "top", prio: 1, drop: true });
      this.curVariant = null;
    }
    // the edges of the answer (water, heat, signal) between the cells, coloured by their flow
    for (const e of (input.tech && Array.isArray(input.tech.edges) ? input.tech.edges : [])) {
      const a = g.nodes.get(e.from);
      const b = g.nodes.get(e.to);
      if (!a || !b) continue;
      const z = 0.06;
      const mat = e.kind === "sense"
        ? this.dashMat(L.gl.text, 0.05, 0.05, { opacity: 0.6 })
        : e.flow === "unknown" ? this.dashMat(VIEW3D.techFlow.unknown, 0.1, 0.07) : this.lineMat(VIEW3D.techFlow[e.flow] || VIEW3D.techFlow.idle);
      const mid = a.y === b.y ? [] : [[(a.x + b.x) / 2, a.y, z], [(a.x + b.x) / 2, b.y, z]];
      this.line([[a.x, a.y, z], ...mid, [b.x, b.y, z]], mat);
    }
    // the ring of the picked part (moved, never rebuilt)
    const ring = new T.Mesh(new T.RingGeometry(0.34, 0.42, 40), this.basic(L.look.select || "#2563eb"));
    ring.rotation.x = -Math.PI / 2;
    ring.visible = false;
    ring.renderOrder = 3;
    this.techRing = this.add(ring);
    this.curSpot = null;
  }

  // the ring under the picked part of the technology area
  placeTechRing() {
    const ring = this.techRing;
    if (!ring) return;
    const id = this.input && this.input.techOpen ? this.input.techPickId : null;
    const cell = id && this.layout && this.layout.tech ? this.layout.tech.nodes.get(id) : null;
    ring.visible = Boolean(cell);
    if (cell) ring.position.copy(this.v(cell.x, cell.y, VIEW3D.floorLift * 4));
  }

  // the marker of a slot drawn like the drawing's slotMarker: free = filled ring, booked = dashed ring, planted = filled
  // (smaller when it has leaves), awaiting confirmation = filled with a dot, blocked = filled with a cross
  markerTexture(look, state, selected, letters, leafy, due, glow, tint = null) {
    return this.canvasTexture(128, 128, (ctx) => {
      const c0 = 64;
      const R0 = 40;
      const col = look.slot[state];
      const circle = (r, fill, stroke, width, dash) => {
        ctx.beginPath();
        ctx.arc(c0, c0, r, 0, 2 * Math.PI);
        if (fill) { ctx.fillStyle = fill; ctx.fill(); }
        if (stroke) { ctx.setLineDash(dash || []); ctx.strokeStyle = stroke; ctx.lineWidth = width; ctx.stroke(); ctx.setLineDash([]); }
      };
      // the view filter (stage 4): a broad halo in the class colour behind the marker; "" = the value is unknown: grey, dashed
      if (tint) circle(R0 * 1.42, tint, "#ffffff", 3);
      else if (tint === "") circle(R0 * 1.36, null, "#94a3b8", 8, [9, 7]);
      if (state === "booked") circle(R0, look.slot.free, col, 11, [12, 8]);
      else if (state === "free") circle(R0, col, look.slotEdge, 6);
      else {
        circle(leafy ? R0 * 0.72 : R0, col, look.ring, 6);
        if (state === "awaiting_confirmation") circle(R0 * 0.36, look.ring);
        if (state === "blocked") {
          const d = R0 * 0.5;
          ctx.strokeStyle = look.ring;
          ctx.lineWidth = 7;
          ctx.beginPath();
          ctx.moveTo(c0 - d, c0 - d); ctx.lineTo(c0 + d, c0 + d);
          ctx.moveTo(c0 - d, c0 + d); ctx.lineTo(c0 + d, c0 - d);
          ctx.stroke();
        }
      }
      if (letters) {
        ctx.font = `700 ${Math.round(R0 * (leafy ? 0.8 : 0.95))}px Roboto, "Segoe UI", system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillStyle = state === "booked" ? look.slot.booked : "#ffffff";
        ctx.fillText(letters, c0, c0 + 2);
      }
      if (glow) circle(R0 * 1.27, null, VIEW3D.glowColour, 13); // fits the chosen crop / a target of the move
      if (selected) circle(R0 * 1.5, null, look.select, 8);
      if (due) {
        // a task is due here: an amber dot with "!" at the upper right (the panel's "today" colour, white text 5.0:1)
        const dx = c0 + R0 * 0.78;
        const dy = c0 - R0 * 0.78;
        ctx.beginPath();
        ctx.arc(dx, dy, 19, 0, 2 * Math.PI);
        ctx.fillStyle = VIEW3D.dueColour;
        ctx.fill();
        ctx.lineWidth = 4;
        ctx.strokeStyle = "#ffffff";
        ctx.stroke();
        ctx.font = `800 26px Roboto, "Segoe UI", system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillStyle = "#ffffff";
        ctx.fillText("!", dx, dy + 1);
      }
    });
  }

  // five leaves around a planted slot, in the plane across its direction (flat for a slot without one), larger with age
  leaves(kit, x, y, z, f, r, k, turn) {
    const T = this.T;
    const { geo, mats } = kit;
    const normal = f ? [f[0], f[1], 0] : [0, 0, 1];
    const e1 = f ? [-f[1], f[0], 0] : [1, 0, 0];
    const e2 = cross3(normal, e1);
    for (let i = 0; i < 5; i++) {
      const a = (turn + i * 72) * DEG;
      const radial = add3(scale3(e1, Math.cos(a)), scale3(e2, Math.sin(a)));
      const tangent = cross3(normal, radial);
      const ctr = add3([x, y, z], add3(scale3(radial, r * 0.62 * k), scale3(normal, r * 0.15)));
      const leaf = new T.Mesh(geo, mats[i % 2]);
      leaf.position.copy(this.v(...ctr));
      const basis = new T.Matrix4().makeBasis(new T.Vector3(...hm3dMap(...radial)), new T.Vector3(...hm3dMap(...tangent)), new T.Vector3(...hm3dMap(...normal)));
      leaf.quaternion.setFromRotationMatrix(basis);
      leaf.scale.set(r * 0.58 * k, r * 0.3 * k, r * 0.12 * k);
      leaf.castShadow = true;
      this.add(leaf);
    }
  }

  buildRose(L, t) {
    const T = this.T;
    const { rose, gl, c } = L;
    const { rc, roseR } = rose;
    const z = VIEW3D.floorLift;
    const [fill, fa] = this.colour(gl.roseFill);
    this.disc(rc[0], rc[1], z, roseR, [fill, fa * 0.95], [fill, fa * 0.95]);
    const ring = Array.from({ length: 37 }, (_, i) => [rc[0] + roseR * Math.cos(i * 10 * DEG), rc[1] + roseR * Math.sin(i * 10 * DEG), z * 1.2]);
    this.line(ring, this.lineMat(gl.compass, { opacity: 0.95 }));
    for (const [i, key] of ["n", "e", "s", "w"].entries()) {
      const d = hm3dPlanDir(c, i * 90);
      const perp = [-d[1], d[0]];
      const tip = [rc[0] + d[0] * roseR, rc[1] + d[1] * roseR];
      const w = roseR * 0.2;
      const kite = [rc, [rc[0] + perp[0] * w, rc[1] + perp[1] * w], tip, [rc[0] - perp[0] * w, rc[1] - perp[1] * w]];
      const pts = [0, 1, 2, 0, 2, 3].map((j) => this.v(kite[j][0], kite[j][1], z * 1.4));
      const north = key === "n";
      this.add(new T.Mesh(new T.BufferGeometry().setFromPoints(pts), this.basic(north ? gl.north : gl.compass, north ? {} : { transparent: true, opacity: 0.75, depthWrite: false }))).renderOrder = 1;
      this.label(t.sc_compass[key], this.v(rc[0] + d[0] * roseR * 1.45, rc[1] + d[1] * roseR * 1.45, z), {
        fill: north ? gl.north : gl.text, halo: gl.halo, weight: north ? 700 : 500, size: north ? 1.05 : 0.9, prio: 9, depthTest: true,
      }).userData.compass = key;
    }
  }

  // sun disc, moon with its phase, their paths, clouds and precipitation (house view only, as in the drawing)
  buildSky(L, t) {
    const T = this.T;
    const { sky, opts, compassKnown, c, look, gl } = L;
    if (!sky) return;
    const R = VIEW3D.skyRadius;
    const onSky = (az, el, k = 0.9) => new T.Vector3(...hm3dSkyDir(c, az, el)).multiplyScalar(R * k); // in the sky group
    const sun = sky.sun && hmFinite(sky.sun.azimuth) && hmFinite(sky.sun.elevation) ? sky.sun : null;
    const moon = sky.moon && sky.moon.value && hmFinite(sky.moon.value.azimuth) && hmFinite(sky.moon.value.elevation) ? sky.moon.value : null;
    const flat = (mat) => { mat.fog = false; mat.depthWrite = false; mat.toneMapped = false; return mat; };
    if (compassKnown && opts.sun_path !== false && sky.sun_path && sky.sun_path.value && Array.isArray(sky.sun_path.value.points)) {
      const pts = sky.sun_path.value.points.filter((p) => hmFinite(p.azimuth) && hmFinite(p.elevation)).map((p) => onSky(p.azimuth, Math.max(0, p.elevation), 0.92));
      if (pts.length > 1) this.addSky(new T.Line(new T.BufferGeometry().setFromPoints(pts), flat(this.lineMat(look.path, { opacity: 0.85, transparent: true }))));
    }
    if (compassKnown && opts.moon_path !== false && sky.moon_path && sky.moon_path.value && Array.isArray(sky.moon_path.value.segments)) {
      for (const seg of sky.moon_path.value.segments) {
        if (!Array.isArray(seg)) continue;
        const pts = seg.filter((p) => hmFinite(p.azimuth) && hmFinite(p.elevation)).map((p) => onSky(p.azimuth, Math.max(0, p.elevation), 0.92));
        if (pts.length < 2) continue;
        const ln = this.addSky(new T.Line(new T.BufferGeometry().setFromPoints(pts), flat(this.dashMat(gl.moonPath, 1.2, 7, { opacity: 0.9, transparent: true }))));
        ln.computeLineDistances();
      }
    }
    if (compassKnown && opts.sun !== false && sun) {
      const size = R * 0.9 * VIEW3D.sunSize;
      if (sun.elevation >= 0) {
        const hot = hexA(look.sunCore, 1);
        const tex = this.canvasTexture(256, 256, (ctx) => {
          const g = ctx.createRadialGradient(128, 128, 0, 128, 128, 128);
          g.addColorStop(0, "rgba(255,255,255,1)");
          g.addColorStop(0.085, "rgba(255,255,250,1)");
          g.addColorStop(0.105, hexA(look.sun, 0.95));
          g.addColorStop(0.15, hexA(look.sun, 0.35));
          g.addColorStop(0.3, hexA(look.sun, 0.08));
          g.addColorStop(0.6, hexA(look.sun, 0.02));
          g.addColorStop(1, hexA(look.sun, 0));
          ctx.fillStyle = g;
          ctx.fillRect(0, 0, 256, 256);
        });
        // the disc takes the colour of its light (VIEW3D.sunColour): red at the horizon, white by day; the clouds in front of it
        // dim it (L.sunVis), and it is drawn before the cloud dome so that they cover it
        const s = this.addSky(new T.Sprite(flat(new T.SpriteMaterial({ map: tex, transparent: true, color: new T.Color(0xffffff).lerp(L.sunColour, 0.35), opacity: Math.max(0.04, L.sunVis === undefined ? 1 : L.sunVis) }))));
        s.renderOrder = -9;
        s.position.copy(onSky(sun.azimuth, sun.elevation));
        s.scale.set(size * 10, size * 10, 1);
        s.userData.body = "sun";
      } else {
        // below the horizon: a grey dashed ring on the horizon below its direction, as in the drawing
        const tex = this.canvasTexture(64, 64, (ctx) => {
          ctx.setLineDash([6, 6]);
          ctx.strokeStyle = look.sunGrey;
          ctx.lineWidth = 3;
          ctx.beginPath();
          ctx.arc(32, 32, 26, 0, 2 * Math.PI);
          ctx.stroke();
        });
        const s = this.addSky(new T.Sprite(flat(new T.SpriteMaterial({ map: tex, transparent: true }))));
        s.position.copy(onSky(sun.azimuth, 0));
        s.scale.set(size, size, 1);
        if (!this.input.compact) this.label(t.sc_sun_below_short, onSky(sun.azimuth, 0), { fill: gl.text, halo: gl.halo, size: 0.85, anchor: "top", prio: 6, sky: true });
      }
    }
    const moonPhase = moon && hmFinite(moon.illuminated_fraction) ? { pct: Math.round(moon.illuminated_fraction * 100), phase: moon.waxing ? t.sc_waxing : t.sc_waning } : null;
    if (compassKnown && opts.moon !== false && moon && moonPhase && moon.above_horizon) {
      const k = Math.max(0, Math.min(1, moon.illuminated_fraction));
      const tex = this.canvasTexture(128, 128, (ctx) => {
        const r = 26;
        const g = ctx.createRadialGradient(64, 64, 0, 64, 64, 60);
        g.addColorStop(0, hexA(look.moonLit, 0.35));
        g.addColorStop(1, hexA(look.moonLit, 0));
        ctx.fillStyle = g;
        ctx.fillRect(0, 0, 128, 128);
        ctx.fillStyle = look.moonDark;
        ctx.beginPath();
        ctx.arc(64, 64, r, 0, 2 * Math.PI);
        ctx.fill();
        // the lit part, bright limb to the right (+x); the sprite turns it (placeMoon). Same path as the drawing:
        // the right half circle, closed by a half ellipse of half-width |2k - 1| r on the dark or the lit side.
        ctx.fillStyle = look.moonLit;
        ctx.beginPath();
        ctx.moveTo(64, 64 - r);
        ctx.arc(64, 64, r, -Math.PI / 2, Math.PI / 2, false);
        ctx.ellipse(64, 64, Math.max(Math.abs(2 * k - 1) * r, 0.01), r, 0, Math.PI / 2, -Math.PI / 2, k <= 0.5);
        ctx.closePath();
        ctx.fill();
      });
      const s = this.addSky(new T.Sprite(flat(new T.SpriteMaterial({ map: tex, transparent: true }))));
      const size = R * 0.9 * VIEW3D.moonSize;
      s.position.copy(onSky(moon.azimuth, moon.elevation));
      s.scale.set(size * 2.2 * (128 / 120), size * 2.2 * (128 / 120), 1);
      s.userData.body = "moon";
      // the bright limb's direction on the sky (zenith angle chi - q, counter-clockwise from the zenith), in the greenhouse frame
      let limb = new T.Vector3(...hm3dSkyDir(c, moon.azimuth + (moon.waxing ? -90 : 90), 0)).multiplyScalar(R * 0.02);
      if (hmFinite(moon.bright_limb_zenith_angle)) {
        const A = moon.azimuth * DEG;
        const h = moon.elevation * DEG;
        const Z = moon.bright_limb_zenith_angle * DEG;
        const up3 = [-Math.sin(h) * Math.sin(A), -Math.sin(h) * Math.cos(A), Math.cos(h)];
        const east3 = [-Math.cos(A), Math.sin(A), 0];
        const b = [0, 1, 2].map((i) => Math.cos(Z) * up3[i] + Math.sin(Z) * east3[i]);
        const E = hm3dPlanDir(c, 90);
        const N = hm3dPlanDir(c, 0);
        limb = new T.Vector3(...hm3dMap(b[0] * E[0] + b[1] * N[0], b[0] * E[1] + b[1] * N[1], b[2])).multiplyScalar(R * 0.02);
      }
      s.userData.limb = limb;
      s.renderOrder = -9; // (drawn before the cloud dome: clouds cover the moon)
      this.moon = s;
      if (!this.input.compact) this.label(hmFmt(t, t.sc_moon_short, moonPhase), s.position.clone().addScaledVector(new T.Vector3(...hm3dMap(0, 0, 1)), -size * 1.2), { fill: L.darkSky ? look.textOnDark : look.text, halo: L.darkSky ? look.haloOnDark : look.halo, size: 0.85, anchor: "top", prio: 6, sky: true });
    }
    this.buildWeather(L);
  }

  buildWeather(L) {
    const T = this.T;
    const { look, wcat, c } = L;
    if (!wcat || ["unknown", "clear"].includes(wcat)) return;
    const R = VIEW3D.skyRadius;
    const view = hm3dBearing(c, hm3dMap(L.D[0], L.D[1], 0)); // the first camera looks this way
    if (L.foggy) this.buildFogBanks(L);
    if (wcat === "thunder") this.buildBolts(L, view);
    const span = L.Rd * 1.2;
    const top = (hmFinite(L.gh && L.gh.ridge_height_m) ? L.gh.ridge_height_m : 2) + 2.5;
    const rnd = mulberry32(7);
    if (wcat === "rain" || wcat === "thunder") {
      const pairs = [];
      for (let i = 0; i < VIEW3D.rain; i++) {
        const a = rnd() * 2 * Math.PI;
        const d = Math.sqrt(rnd()) * span;
        const x = L.cx + Math.cos(a) * d;
        const y = L.cy + Math.sin(a) * d;
        const z = rnd() * top;
        pairs.push([[x, y, z], [x - 0.03, y, z - 0.25]]);
      }
      this.segments(pairs, this.lineMat(look.rain, { opacity: 0.45 }));
    }
    if (wcat === "snow") {
      const pts = [];
      for (let i = 0; i < VIEW3D.rain; i++) {
        const a = rnd() * 2 * Math.PI;
        const d = Math.sqrt(rnd()) * span;
        pts.push(this.v(L.cx + Math.cos(a) * d, L.cy + Math.sin(a) * d, rnd() * top));
      }
      this.add(new T.Points(new T.BufferGeometry().setFromPoints(pts), new T.PointsMaterial({ color: this.colour(look.snow)[0], size: 3, sizeAttenuation: false, toneMapped: false })));
    }
  }

  // ---------------------------------------------------------------- clouds, god rays, lens flare
  // The cloud field of this picture (baked once, cached while cover, weather, sun and look stay the same), the dome that shows it, the
  // god rays (a screen-space blur of the sun's light, which comes out of the gaps of the same field) and the data the flare needs.
  // Returns how freely the sun shines (1 clear, 0 covered): it drives the sun disc, the direct light and the flare.
  buildClouds(L) {
    const T = this.T;
    const R = VIEW3D.skyRadius;
    const sky = L.sky;
    const sun = sky && sky.sun && hmFinite(sky.sun.azimuth) && hmFinite(sky.sun.elevation) ? sky.sun : null;
    const sunDir = new T.Vector3(...(sun && L.compassKnown ? hm3dSkyDir(L.c, sun.azimuth, sun.elevation) : [0.35, 0.8, 0.45])).normalize();
    this.sunInfo = sun && L.compassKnown && sun.elevation > 0 && L.opts.sun !== false ? { dir: sunDir, vis: 1 } : null;
    const wcat = L.wcat;
    const cover = Math.max(0, Math.min(1, (L.cover || 0) / 100));
    let vis = 1;
    this.cloudOn = false;
    if (wcat && cover >= VIEW3D.cloudFrom / 100 && !L.foggy) {
      const rt = this.bakeClouds(L, sunDir, cover);
      this.cloudOn = true;
      const dome = this.addSky(new T.Mesh(new T.SphereGeometry(R * 0.89, ...VIEW3D.cloudSegments), new T.ShaderMaterial({
        uniforms: { uMap: { value: rt.texture } }, vertexShader: CLOUD_DOME_VERT, fragmentShader: CLOUD_DOME_FRAG,
        side: T.BackSide, transparent: true, depthWrite: false, fog: false, toneMapped: false,
      })));
      dome.renderOrder = -8; // over the sun, the moon and the stars (drawn at -9), under the house
      if (this.sunInfo) {
        if (this.cloudVisFor !== this.cloudKey) { this.cloudVis = 1 - this.cloudAlphaAt(rt, sunDir); this.cloudVisFor = this.cloudKey; } // (one read-back per field)
        vis = this.sunInfo.vis = this.cloudVis;
      }
    }
    if (this.sunInfo) this.buildRays(L, sunDir, vis, cover);
    return sun && L.compassKnown ? (sun.elevation > 0 ? vis : 0) : 1;
  }

  bakeClouds(L, sunDir, cover) {
    const T = this.T;
    const wcat = L.wcat;
    const dark = { thunder: 0.9, rain: 0.6, snow: 0.35, cloudy: 0.3, partly_cloudy: 0.08 }[wcat] ?? 0.05;
    // the broken cloud lets the sun through: a gap around it, so it stands at a cloud's edge
    const hole = wcat === "partly_cloudy" ? 0.95 : wcat === "cloudy" && cover < 0.75 ? 0.6 : 0;
    const z = Math.log((1 - Math.min(0.98, Math.max(0.02, cover))) / Math.min(0.98, Math.max(0.02, cover))) / 1.702; // cover -> threshold
    const soft = 0.24;
    const thr = VIEW3D.cloudMean + VIEW3D.cloudSpread * z + VIEW3D.cloudShift - 0.14 * smooth((cover - 0.78) / 0.22); // (a closed cover is closed)
    // (under a dark sky the clouds are lit by the moon and the afterglow: a cool blue, not the sun's colour)
    const warm = L.darkSky ? 1 : L.warm || 0;
    const col = L.darkSky ? new T.Color(0.35, 0.45, 0.75) : L.sunColour || new T.Color(0xffffff);
    const key = [Math.round(cover * 50), wcat, sunDir.x.toFixed(2), sunDir.y.toFixed(2), sunDir.z.toFixed(2), L.darkSky ? 1 : 0, warm.toFixed(2)].join("|");
    if (!this.cloudRT) this.cloudRT = new T.WebGLRenderTarget(CLOUD_RT[0], CLOUD_RT[1], {
      type: T.UnsignedByteType, minFilter: T.LinearFilter, magFilter: T.LinearFilter, wrapS: T.RepeatWrapping, wrapT: T.ClampToEdgeWrapping, depthBuffer: false,
    });
    if (this.cloudKey === key) return this.cloudRT;
    const mat = new T.ShaderMaterial({
      uniforms: {
        uSun: { value: sunDir }, uSunCol: { value: new T.Vector3(col.r, col.g, col.b) }, uThr: { value: thr }, uSoft: { value: soft }, uDark: { value: dark },
        uHole: { value: hole }, uAmb: { value: L.darkSky ? 0.22 : 1 }, uWarm: { value: warm }, uScale: { value: VIEW3D.cloudScale }, uStep: { value: VIEW3D.cloudStep },
        uSeed: { value: new T.Vector2(3.7, 11.3) },
      },
      vertexShader: CLOUD_VERT, fragmentShader: CLOUD_BAKE, depthTest: false, depthWrite: false, blending: T.NoBlending,
    });
    const quad = new T.Mesh(new T.PlaneGeometry(2, 2), mat);
    quad.frustumCulled = false;
    const scene = new T.Scene();
    scene.add(quad);
    const r = this.renderer;
    const prev = r.getRenderTarget();
    const prevClear = r.getClearColor(new T.Color());
    const prevAlpha = r.getClearAlpha();
    r.setClearColor(0x000000, 0);
    r.setRenderTarget(this.cloudRT);
    r.clear();
    r.render(scene, new T.OrthographicCamera(-1, 1, 1, -1, 0, 1));
    r.setRenderTarget(prev);
    r.setClearColor(prevClear, prevAlpha);
    quad.geometry.dispose();
    mat.dispose();
    this.cloudKey = key;
    return this.cloudRT;
  }

  // the cloud's opacity (0..1) around a direction, read back from the baked field (a few texels)
  cloudAlphaAt(rt, dir) {
    const [W, H] = CLOUD_RT;
    if (dir.y <= 0) return 0;
    const u = Math.atan2(dir.z, dir.x) / (2 * Math.PI) + 0.5;
    const v = Math.sqrt(Math.max(dir.y, 0));
    const x = Math.max(0, Math.min(W - 5, Math.round(u * W) - 2));
    const y = Math.max(0, Math.min(H - 5, Math.round(v * H) - 2));
    const buf = new Uint8Array(5 * 5 * 4);
    try { this.renderer.readRenderTargetPixels(rt, x, y, 5, 5, buf); } catch (e) { return 0; }
    let a = 0;
    for (let i = 3; i < buf.length; i += 4) a += buf[i];
    return a / (25 * 255);
  }

  // The fraction of the upper sky that is cloud (for the checks of the cover): reads the whole field, so only on request
  cloudStats() {
    if (!this.cloudRT || !this.cloudOn) return null;
    const [W, H] = CLOUD_RT;
    const buf = new Uint8Array(W * H * 4);
    this.renderer.readRenderTargetPixels(this.cloudRT, 0, 0, W, H, buf);
    let sum = 0;
    let wsum = 0;
    for (let y = 0; y < H; y++) {
      const v = (y + 0.5) / H;
      const el = Math.asin(Math.min(1, v * v));
      if (el < 8 * DEG) continue;
      const wgt = Math.cos(el); // solid angle of a row
      for (let x = 0; x < W; x++) { sum += (buf[(y * W + x) * 4 + 3] / 255) * wgt; wsum += wgt; }
    }
    return { cover: sum / wsum, sunVis: this.sunInfo ? this.sunInfo.vis : null };
  }

  // The god rays: one full-screen quad at the far plane (so solid things stand in front of it) that, for every pixel, marches towards
  // the sun on the screen and gathers the sun's glow from the directions it passes, minus what the cloud field covers there.
  buildRays(L, sunDir, vis, cover) {
    const T = this.T;
    if (L.darkSky || L.foggy || !VIEW3D.rays) return;
    const sun = L.sky.sun;
    const low = 1 - 0.8 * smooth((sun.elevation - 5) / 35); // a low sun makes longer, stronger rays
    const col = L.sunColour;
    const mat = new T.ShaderMaterial({
      uniforms: {
        uMap: { value: this.cloudRT ? this.cloudRT.texture : null }, uHas: { value: this.cloudOn ? 1 : 0 }, uSun: { value: sunDir },
        uSunNdc: { value: new T.Vector2() }, uCol: { value: new T.Vector3(col.r, col.g, col.b) }, uStrength: { value: 0 },
        uInvProj: { value: new T.Matrix4() }, uCam: { value: new T.Matrix4() },
      },
      vertexShader: RAYS_VERT, fragmentShader: RAYS_FRAG, transparent: true, blending: T.AdditiveBlending, depthTest: true, depthWrite: false, fog: false, toneMapped: false,
    });
    const quad = this.addSky(new T.Mesh(new T.PlaneGeometry(2, 2), mat));
    quad.frustumCulled = false;
    quad.renderOrder = -1;
    this.rays = { quad, mat, dir: sunDir, base: VIEW3D.rayStrength * low * (0.45 + 0.55 * smooth(cover * 1.4)) * (0.35 + 0.65 * (1 - vis * (1 - cover))) };
  }

  // the rays follow the camera: where the sun is on the screen, how far it is in the picture (rays fade as it leaves it)
  updateRays() {
    const r = this.rays;
    if (!r) return;
    const cam = this.camera;
    const p = r.dir.clone().multiplyScalar(1000).add(cam.position).project(cam);
    const behind = r.dir.dot(cam.getWorldDirection(new this.T.Vector3())) <= 0;
    const fade = behind ? 0 : 1 - smooth((Math.max(Math.abs(p.x), Math.abs(p.y)) - 1) / 0.7);
    r.mat.uniforms.uSunNdc.value.set(p.x, p.y);
    r.mat.uniforms.uInvProj.value.copy(cam.projectionMatrixInverse);
    r.mat.uniforms.uCam.value.copy(cam.matrixWorld);
    r.mat.uniforms.uStrength.value = r.base * fade;
    r.quad.visible = fade > 0.001 && r.base > 0.001;
  }

  // how much of the sun is hidden by the house itself (frame bars, containers): a few rays from the camera towards the sun, in a small
  // cone, against the solid (opaque) meshes; glass lets the light through. 1 = free, 0 = hidden.
  sunFree() {
    const info = this.sunInfo;
    if (!info || !this.root) return 0;
    const T = this.T;
    const solids = [];
    for (const o of this.root.children) if (o.isMesh && o.visible && o.material && !o.material.transparent && o.material.opacity >= 0.99) solids.push(o);
    if (!solids.length) return 1;
    const dirs = [[0, 0], [1, 0], [-1, 0], [0, 1], [0, -1]].map(([a, b]) => {
      const up = Math.abs(info.dir.y) > 0.95 ? new T.Vector3(1, 0, 0) : new T.Vector3(0, 1, 0);
      const e1 = new T.Vector3().crossVectors(info.dir, up).normalize();
      const e2 = new T.Vector3().crossVectors(info.dir, e1);
      return info.dir.clone().addScaledVector(e1, a * 0.02).addScaledVector(e2, b * 0.02).normalize();
    });
    let free = 0;
    for (const d of dirs) {
      this.raycaster.set(this.camera.position, d);
      this.raycaster.far = VIEW3D.skyRadius;
      if (!this.raycaster.intersectObjects(solids, false).length) free += 1;
    }
    this.raycaster.far = Infinity;
    return free / dirs.length;
  }

  // The lens flare: ghosts along the line from the sun through the middle of the picture, as one overlay quad drawn after the scene
  // (a lens does it, so it lies over everything). Its strength: the sun's freedom (cloud field, house), the sun being in the picture.
  drawFlare() {
    const info = this.sunInfo;
    if (!info || !VIEW3D.flare || !this.layout || this.layout.darkSky || this.layout.foggy) return;
    const T = this.T;
    const cam = this.camera;
    const p = info.dir.clone().multiplyScalar(1000).add(cam.position).project(cam);
    if (info.dir.dot(cam.getWorldDirection(new T.Vector3())) <= 0) return;
    const edge = Math.max(Math.abs(p.x), Math.abs(p.y));
    const inFrame = 1 - smooth((edge - 0.9) / 0.6);
    const strength = info.vis * inFrame;
    if (strength < 0.01) return;
    const free = this.sunFree();
    const a = strength * free * VIEW3D.flareStrength;
    if (a < 0.005) return;
    if (!this.flare) {
      const mat = new T.ShaderMaterial({
        uniforms: { uSun: { value: new T.Vector2() }, uAspect: { value: 1 }, uA: { value: 0 }, uCol: { value: new T.Vector3(1, 0.95, 0.85) } },
        vertexShader: RAYS_VERT.replace("vec4(position.xy, 1.0, 1.0)", "vec4(position.xy, 0.0, 1.0)"), fragmentShader: FLARE_FRAG,
        transparent: true, blending: T.AdditiveBlending, depthTest: false, depthWrite: false, toneMapped: false,
      });
      const quad = new T.Mesh(new T.PlaneGeometry(2, 2), mat);
      quad.frustumCulled = false;
      const scene = new T.Scene();
      scene.add(quad);
      this.flare = { mat, quad, scene, cam: new T.OrthographicCamera(-1, 1, 1, -1, 0, 1) };
    }
    const f = this.flare;
    const col = this.layout.sunColour;
    f.mat.uniforms.uCol.value.set(0.7 + 0.3 * col.r, 0.7 + 0.3 * col.g, 0.7 + 0.3 * col.b);
    f.mat.uniforms.uSun.value.set(p.x, p.y);
    f.mat.uniforms.uAspect.value = this.size[1] > 0 ? this.size[0] / this.size[1] : 1.6;
    f.mat.uniforms.uA.value = a;
    const r = this.renderer;
    const auto = r.autoClear;
    r.autoClear = false;
    r.render(f.scene, f.cam);
    r.autoClear = auto;
  }

  // Fog: soft banks of white (or, at night, grey) around the house at ground height, over the thick haze of the scene
  buildFogBanks(L) {
    const T = this.T;
    const tex = this.canvasTexture(256, 256, (ctx) => {
      const g = ctx.createRadialGradient(128, 128, 0, 128, 128, 128);
      const rgb = L.darkSky ? "120,132,150" : "238,242,246";
      g.addColorStop(0, `rgba(${rgb},0.55)`);
      g.addColorStop(0.5, `rgba(${rgb},0.3)`);
      g.addColorStop(1, `rgba(${rgb},0)`);
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, 256, 256);
    });
    const rnd = mulberry32(23);
    for (let i = 0; i < VIEW3D.fogBanks; i++) {
      const a = (i / VIEW3D.fogBanks) * 2 * Math.PI + rnd() * 0.3;
      const d = L.Rd * (0.55 + rnd() * 1.1);
      const s = new T.Sprite(this.spriteMat({ map: tex, opacity: 0.55 + rnd() * 0.3 }));
      s.position.copy(this.v(L.cx + Math.cos(a) * d, L.cy + Math.sin(a) * d, 0.4 + rnd() * 1.4));
      const size = L.Rd * (0.9 + rnd() * 0.8);
      s.scale.set(size, size * 0.45, 1);
      this.add(s);
    }
  }

  // Thunderstorm: a few lightning bolts out of the cloud base to the horizon, jagged with one branch (the sky group, so they
  // stand at the same place from every point of view)
  buildBolts(L, view) {
    const T = this.T;
    const { c, look } = L;
    const R = VIEW3D.skyRadius;
    const rnd = mulberry32(5);
    const at = (az, el) => new T.Vector3(...hm3dSkyDir(c, az, el)).multiplyScalar(R * 0.82);
    const stroke = (pts, opacity) => {
      const m = this.lineMat(look.bolt, { opacity, transparent: true });
      m.fog = false; m.depthWrite = false; m.toneMapped = false;
      return this.addSky(new T.Line(new T.BufferGeometry().setFromPoints(pts), m));
    };
    const glow = this.canvasTexture(128, 128, (ctx) => {
      const g = ctx.createRadialGradient(64, 64, 0, 64, 64, 64);
      g.addColorStop(0, "rgba(255,250,210,0.8)");
      g.addColorStop(0.35, "rgba(250,220,90,0.3)");
      g.addColorStop(1, "rgba(250,220,90,0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, 128, 128);
    });
    for (let b = 0; b < VIEW3D.bolts; b++) {
      let az = view - 32 + b * 70 + (rnd() - 0.5) * 20;
      const top = 30 + rnd() * 10;
      const steps = 16;
      const path = [];
      for (let i = 0; i <= steps; i++) {
        const el = top - ((top - 1.5) * i) / steps;
        az += (rnd() - 0.5) * 3.2;
        path.push([az, el]);
      }
      // the bolt twice a little apart (thicker), then a thin glow-free branch from the middle
      for (const [da, op] of [[0, 1], [0.35, 0.7], [-0.35, 0.7]]) stroke(path.map(([a, e]) => at(a + da, e)), op);
      let ba = path[7][0];
      const branch = [[ba, path[7][1]]];
      for (let i = 1; i <= 5; i++) { ba += 1.4 + rnd() * 1.6; branch.push([ba, path[7][1] - i * 3.2]); }
      stroke(branch.map(([a, e]) => at(a, e)), 0.8);
      const halo = this.addSky(new T.Sprite(this.spriteMat({ map: glow, opacity: 0.7 })));
      halo.position.copy(at(path[0][0], top));
      halo.scale.set(R * 0.3, R * 0.3, 1);
    }
  }

  // The corner label (screen-fixed, top left): the outdoor temperature of the weather entity. Stays empty without one.
  updateHud(L, t) {
    if (!this.hud) {
      if (getComputedStyle(this.holder).position === "static") this.holder.style.position = "relative";
      this.hud = document.createElement("div");
      this.hud.className = "hm-s3d-hud";
      this.hud.style.cssText = "position:absolute;top:8px;left:10px;pointer-events:none;font:600 14px Roboto,'Segoe UI',system-ui,sans-serif;line-height:1.25;";
      this.holder.appendChild(this.hud);
    }
    const w = L.sky && L.sky.weather;
    const value = L.opts.weather !== false && w && hmFinite(w.temperature) ? w.temperature : null;
    this.hud.textContent = value === null ? "" : `${t.sc_temp_outside || "Outside"}: ${this.degrees(value)}`;
    const dark = L.darkSky;
    this.hud.style.color = dark ? L.look.textOnDark : L.look.text;
    this.hud.style.textShadow = `0 0 3px ${dark ? L.look.haloOnDark : L.look.halo}, 0 0 6px ${dark ? L.look.haloOnDark : L.look.halo}`;
  }

  degrees(value) {
    const lang = this.input && this.input.lang ? this.input.lang : undefined;
    let text;
    try { text = value.toLocaleString(lang, { minimumFractionDigits: 1, maximumFractionDigits: 1 }); } catch (e) { text = value.toFixed(1); }
    return `${text} °C`;
  }

  // The greenhouse's air temperature as a label above the ridge (sensor now, or the demo's example curve); none without a value
  buildIndoorTemperature(L, t) {
    const value = this.airNow(this.input);
    if (value === null || !L.plan) return;
    const top = hmFinite(L.gh && L.gh.ridge_height_m) ? L.gh.ridge_height_m : 2;
    this.label(`${t.sc_temp_inside || "Greenhouse"}: ${this.degrees(value)}`, this.v(L.cx, L.cy, top + 0.35), {
      fill: L.darkSky ? L.look.textOnDark : L.look.text, halo: L.darkSky ? L.look.haloOnDark : L.look.halo, size: 1.05, weight: 700, anchor: "bottom", prio: 20,
    });
  }

  // Stars (stage 3D): the catalogue stars of `star_positions` at their azimuth and elevation, larger and brighter by magnitude,
  // weaker with the cloud cover of the weather entity when known. Only under a dark sky; no constellation lines, no names.
  buildStars(L) {
    const T = this.T;
    const input = this.input;
    if (L.opts.stars === false || !L.darkSky || !L.compassKnown) return;
    const list = hm3dStarList(input.stars);
    if (!list.length) return;
    const weather = L.sky && L.sky.weather;
    const cover = weather && hmFinite(weather.cloud_coverage) ? Math.max(0, Math.min(100, weather.cloud_coverage)) : null;
    const dim = cover === null ? 1 : 1 - cover / 100;
    if (dim <= 0) return;
    const dot = this.canvasTexture(32, 32, (ctx) => {
      const g = ctx.createRadialGradient(16, 16, 0, 16, 16, 16);
      g.addColorStop(0, "rgba(255,255,255,1)");
      g.addColorStop(0.45, "rgba(255,255,255,0.85)");
      g.addColorStop(1, "rgba(255,255,255,0)");
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, 32, 32);
    });
    const [m0, m1] = VIEW3D.starMagRange;
    const [a0, a1] = VIEW3D.starAlpha;
    const classes = VIEW3D.starPx.map(() => ({ pos: [], col: [] }));
    for (const s of list) {
      const cls = VIEW3D.starMag.findIndex((m) => s.magnitude < m);
      const bucket = classes[cls < 0 ? VIEW3D.starPx.length - 1 : cls];
      const p = new T.Vector3(...hm3dSkyDir(L.c, s.azimuth, s.elevation)).multiplyScalar(VIEW3D.skyRadius * 0.95); // in the sky group
      bucket.pos.push(p.x, p.y, p.z);
      const rgb = new T.Color().setRGB(...hm3dStarColour(s.bv).map((x) => x / 255), T.SRGBColorSpace);
      const k = Math.max(0, Math.min(1, (s.magnitude - m0) / (m1 - m0)));
      bucket.col.push(rgb.r, rgb.g, rgb.b, (a0 + (a1 - a0) * k) * dim);
    }
    classes.forEach((b, i) => {
      if (!b.pos.length) return;
      const g = new T.BufferGeometry();
      g.setAttribute("position", new T.Float32BufferAttribute(b.pos, 3));
      g.setAttribute("color", new T.Float32BufferAttribute(b.col, 4));
      const pts = this.addSky(new T.Points(g, new T.PointsMaterial({ size: VIEW3D.starPx[i], sizeAttenuation: false, vertexColors: true, map: dot, transparent: true, depthWrite: false, fog: false, toneMapped: false })));
      pts.renderOrder = -9; // (under the clouds)
      pts.renderOrder = -9;
      pts.userData.stars = b.pos.length / 3;
    });
  }
}

// ---- small vector helpers (greenhouse frame) --------------------------------------------------------------------------------
function add3(a, b) { return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]; }
function sub3(a, b) { return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]; }
function scale3(a, k) { return [a[0] * k, a[1] * k, a[2] * k]; }
function dot3(a, b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
function cross3(a, b) { return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]; }

// "#rrggbb" with an alpha as an rgba() string (canvas gradients)
function hexA(hex, a) {
  const h = String(hex);
  if (!h.startsWith("#")) return h;
  const [r, g, b] = [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
  return `rgba(${r},${g},${b},${a})`;
}

// the parts of the segment p-q inside a polygon (even-odd), as pairs of points
function clipToPolygon(poly, p, q) {
  const ts = [0, 1];
  const d = [q[0] - p[0], q[1] - p[1]];
  for (let i = 0; i < poly.length; i++) {
    const a = poly[i];
    const b = poly[(i + 1) % poly.length];
    const e = [b[0] - a[0], b[1] - a[1]];
    const den = d[0] * e[1] - d[1] * e[0];
    if (Math.abs(den) < 1e-12) continue;
    const t = ((a[0] - p[0]) * e[1] - (a[1] - p[1]) * e[0]) / den;
    const s = ((a[0] - p[0]) * d[1] - (a[1] - p[1]) * d[0]) / den;
    if (t > 0 && t < 1 && s >= 0 && s <= 1) ts.push(t);
  }
  ts.sort((x, y) => x - y);
  const inside = (x, y) => {
    let r = false;
    for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
      const [xi, yi] = poly[i];
      const [xj, yj] = poly[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) r = !r;
    }
    return r;
  };
  const out = [];
  for (let i = 0; i + 1 < ts.length; i++) {
    const tm = (ts[i] + ts[i + 1]) / 2;
    if (ts[i + 1] - ts[i] > 1e-6 && inside(p[0] + d[0] * tm, p[1] + d[1] * tm)) out.push([[p[0] + d[0] * ts[i], p[1] + d[1] * ts[i]], [p[0] + d[0] * ts[i + 1], p[1] + d[1] * ts[i + 1]]]);
  }
  return out;
}

// a small seeded random generator, so rain and snow stand still between two pictures of the same data
function mulberry32(seed) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
