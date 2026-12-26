/* Hydroponics Manager: drawing code shared by the sidebar panel and the dashboard cards (stage DB).
   ES module, no dependencies, no Home Assistant calls, no state. Loaded by hydroponics-panel.js and hydroponics-cards.js
   with the same ?v= cache-buster, so both use one instance. */

// Texts of the shared drawings (scene, floor plan, schematic, month names), per language. The panel adds them to its STRINGS.
export const HM_TEXT = {
  en: {
    sc_view_from: "View from the {dir}",
    sc_dirs: {"n": "north", "ne": "north-east", "e": "east", "se": "south-east", "s": "south", "sw": "south-west", "w": "west", "nw": "north-west"},
    // stage W3-D: sun or moon behind the viewer, coverings in the 3D view, the greenhouse envelope and the night cooling
    sc_behind_sun: "☀ Sun behind you · {dir}, {elev}°",
    sc_behind_moon: "☾ Moon behind you · {dir}, {elev}°",
    // stage W3-D2: sun or moon in front of the camera but outside the picture (perspective view)
    sc_aside_sun: "☀ Sun outside the picture · {dir}, {elev}°",
    sc_aside_moon: "☾ Moon outside the picture · {dir}, {elev}°",
    // stage W3-D5: every face is drawn as clear glass, the covering is hinted in one corner of each face
    sc_cover: "Covering: {list} (drawn see-through so every container stays visible; the material is hinted in a corner of each face)",
    sc_cover_kinds: { glass: "glass", twin_wall: "twin-wall sheet", twin_wall_unknown: "twin-wall sheet, material unknown", film: "film", solid: "solid wall" },
    sc_cover_unset: "no material set",
    sc_compass: {"n": "N", "e": "E", "s": "S", "w": "W"},
    sc_orientation_unknown: "Orientation unknown",
    sc_sky_unplaced: "Orientation unknown: sun and moon cannot be placed. Enter the compass angle of the greenhouse.",
    sc_sun_up: "Sun {elev}° above the horizon, towards the {dir}",
    sc_sun_below: "Sun below the horizon",
    sc_sun_below_short: "below the horizon",
    sc_temp_outside: "Outside",
    sc_temp_inside: "Greenhouse",
    sc_sun_unknown: "Position of the sun unknown",
    sc_high_sun: "☀ {elev}° ↑",
    sc_high_moon: "☾ {elev}° ↑",
    sc_polar: {"day": "Polar day: the sun does not set today", "night": "Polar night: the sun does not rise today"},
    sc_waxing: "waxing",
    sc_waning: "waning",
    sc_moon_up: "Moon: {phase}, {pct} % lit",
    sc_moon_below: "Moon below the horizon ({phase}, {pct} % lit)",
    sc_moon_short: "{phase}, {pct} %",
    sc_weather: {"clear": "clear", "partly_cloudy": "partly cloudy", "cloudy": "cloudy", "rain": "rain", "snow": "snow", "fog": "fog", "thunder": "thunderstorm", "wind": "wind"},
    sc_weather_text: "Weather: {weather}",
    sc_weather_unknown: "Weather unknown: {reason}",
    sc_weather_reasons: {"not_assigned": "no weather entity assigned", "only_current": "known only for now", "entity_not_found": "{entity} not found", "entity_unavailable": "{entity} not reachable", "state": "state \"{state}\" is not drawn"},
    sc_lamp_on: "{name}: on, {pct} %, colour {colour}",
    sc_lamp_simulated: "{name}: on, simulated from its light plan (demo)",
    sc_lamp_entity: "from the lamp",
    sc_lamp_spectrum: "from its spectrum",
    sc_lamp_unavailable: "Lamp {name} not reachable ({entity}): drawn grey",
    sc_states: {"free": "free", "planted": "planted", "awaiting_confirmation": "waiting for confirmation", "booked": "booked", "blocked": "blocked by growth"},
    sc_no_slots: "no slots",
    sc_slot_label: "Level {level}, slot {index}{side}",
    sc_spot_title: "{slots} slots, {planted} planted, {free} free",
    sc_summary: "Greenhouse {name}: {spots} containers, {slots} slots ({states})",
    sc_summary_detail: "Container {name}: {slots} slots ({states})",
    sc_heights_unknown: "Height unknown",
    sc_body_unknown: "Size unknown",
    tech_legend_flowing: "flowing",
    tech_legend_idle: "stands still",
    tech_legend_unknown: "unknown",
    tech_none: "Nothing to draw yet. Create a circuit or a heat system first.",
    tech_lane_circuit: "Circuit {name}",
    tech_lane_heat: "Heat system {name}",
    tech_lane_unplaced: "Not placed",
    tech_unassigned: "not assigned",
    tech_valve_open: "open",
    tech_valve_closed: "closed",
    tech_counts: "{n} parts are not assigned (grey). Tap one to assign it.",
    tech_kinds: { tank: "Tank", pump: "Pump", dosing_pump: "Dosing pump", dosing: "Dosing", valve: "Valve", container: "Container", sensor: "Sensor", heater: "Heater", collector: "Collector", storage: "Heat storage", consumer: "Heat consumer" },
    tech_quantities: { ph: "pH", ec: "EC", solution_temperature: "Solution temp.", flow: "Flow", storage_temperature: "Storage temp.", supply_temperature: "Supply temp.", return_temperature: "Return temp." },
    tech_states: { on: "on", off: "off", unknown: "unknown", unassigned: "not assigned", unavailable: "not available", ok: "ok" },
    tech_reasons: { entity_not_found: "entity not found", entity_unavailable: "unavailable", not_numeric: "no number", unit_unknown: "unit unknown", out_of_range: "out of range", state_not_understood: "state not understood", no_entity: "no entity", no_place: "no place", no_circuit: "no circuit" },
    slot_sides: { front: "Front", back: "Back" },
    st: { valid: "valid", estimated: "estimated", unknown: "unknown", contradictory: "contradictory", not_implemented: "not implemented" },
    months: ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
    unknown_result: "Unknown: not enough setup or readings. This is not an alarm.",
    fac_pts: { n: "N", ne: "NE", e: "E", se: "SE", s: "S", sw: "SW", w: "W", nw: "NW" },
    fac_dir_unknown: "compass direction unknown",
    fp_aria: "Floor plan of the greenhouse with its spots",
    fp_spot_title: "{name}: front faces {dir}",
    lib_groups: { fruit: "Fruit", vegetable: "Vegetable", herb: "Herbs", mushroom: "Mushrooms" },
    sb_bases: { forecast: "Forecast", actual: "Actual" },
    sb_harvested: "Harvested",
    sb_expected: "Expected",
    sb_key: "For",
    sb_gap: "Gap (kg)",
    sb_by_target: "Per crop or category demand",
    sb_by_month: "Per month",
    sb_category: "Crop group",
    sb_no_category: "no crop group",
    eval_covered: "Covered",
    eval_demand: "Demand (kg)",
    eval_surplus: "Surplus (kg)",
    dash_oversupply: "Expected harvest above target",
    dash_tasks: "Next tasks",
    dash_no_tasks: "No tasks listed (see the notes: phase and state reminders are not included).",
    light_ok: "ok",
    light_alarm: "alarm",
    light_unknown: "unknown",
    task_reminder: "Reminder",
    task_planned_sowing: "Planned sowing",
    task_planned_transplanting: "Planned transplanting",
    task_first_harvest: "Expected first harvest",
    task_confirm_start: "Confirm the planting start",
    cl_risk: {
      frost: "Frost risk on {day}: {name} (down to {in} °C in the greenhouse)",
      night_min: "Cold night on {day}: {name} (young plant needs {thr} °C, down to {in} °C in the greenhouse)",
      growth_stops: "Growth stops on {day}: {name} (daily mean {in} °C, needs {thr} °C)",
      frost_unchecked: "{name}: frost not checked (no frost limit known for this crop)",
    },
    cl_risk_more: "+{n} days",
  },
  de: {
    sc_view_from: "Blick von {dir}",
    sc_dirs: {"n": "Norden", "ne": "Nordosten", "e": "Osten", "se": "Südosten", "s": "Süden", "sw": "Südwesten", "w": "Westen", "nw": "Nordwesten"},
    // Stufe W3-D: Sonne oder Mond hinter dem Betrachter, Hüllen in der 3D-Ansicht, die Gewächshaushülle und die Nachtauskühlung
    sc_behind_sun: "☀ Sonne hinter dir · {dir}, {elev}°",
    sc_behind_moon: "☾ Mond hinter dir · {dir}, {elev}°",
    // Stufe W3-D2: Sonne oder Mond vor der Kamera, aber außerhalb des Bildes (Perspektive)
    sc_aside_sun: "☀ Sonne außerhalb des Bildes · {dir}, {elev}°",
    sc_aside_moon: "☾ Mond außerhalb des Bildes · {dir}, {elev}°",
    // Stufe W3-D5: jede Fläche klar gezeichnet, das Material in einer Ecke angedeutet
    sc_cover: "Hülle: {list} (durchsichtig gezeichnet, damit alle Gefäße sichtbar bleiben; das Material ist in einer Ecke jeder Fläche angedeutet)",
    sc_cover_kinds: { glass: "Glas", twin_wall: "Doppelstegplatte", twin_wall_unknown: "Doppelstegplatte, Material unbekannt", film: "Folie", solid: "massive Wand" },
    sc_cover_unset: "kein Material gesetzt",
    sc_compass: {"n": "N", "e": "O", "s": "S", "w": "W"},
    sc_orientation_unknown: "Ausrichtung unbekannt",
    sc_sky_unplaced: "Ausrichtung unbekannt: Sonne und Mond können nicht eingezeichnet werden. Trage den Kompasswinkel des Gewächshauses ein.",
    sc_sun_up: "Sonne {elev}° über dem Horizont, Richtung {dir}",
    sc_sun_below: "Sonne unter dem Horizont",
    sc_sun_below_short: "unter dem Horizont",
    sc_temp_outside: "Draußen",
    sc_temp_inside: "Gewächshaus",
    sc_sun_unknown: "Sonnenstand unbekannt",
    sc_high_sun: "☀ {elev}° ↑",
    sc_high_moon: "☾ {elev}° ↑",
    sc_polar: {"day": "Polartag: Die Sonne geht heute nicht unter", "night": "Polarnacht: Die Sonne geht heute nicht auf"},
    sc_waxing: "zunehmend",
    sc_waning: "abnehmend",
    sc_moon_up: "Mond: {phase}, {pct} % beleuchtet",
    sc_moon_below: "Mond unter dem Horizont ({phase}, {pct} % beleuchtet)",
    sc_moon_short: "{phase}, {pct} %",
    sc_weather: {"clear": "klar", "partly_cloudy": "teils bewölkt", "cloudy": "bewölkt", "rain": "Regen", "snow": "Schnee", "fog": "Nebel", "thunder": "Gewitter", "wind": "Wind"},
    sc_weather_text: "Wetter: {weather}",
    sc_weather_unknown: "Wetter unbekannt: {reason}",
    sc_weather_reasons: {"not_assigned": "keine Wetter-Entität zugeordnet", "only_current": "nur für jetzt bekannt", "entity_not_found": "{entity} nicht gefunden", "entity_unavailable": "{entity} nicht erreichbar", "state": "Zustand „{state}“ wird nicht gezeichnet"},
    sc_lamp_on: "{name}: an, {pct} %, Farbe {colour}",
    sc_lamp_simulated: "{name}: an, nach ihrem Lichtplan simuliert (Demo)",
    sc_lamp_entity: "von der Lampe",
    sc_lamp_spectrum: "aus dem Spektrum",
    sc_lamp_unavailable: "Lampe {name} nicht erreichbar ({entity}): grau gezeichnet",
    sc_states: {"free": "frei", "planted": "bepflanzt", "awaiting_confirmation": "wartet auf Bestätigung", "booked": "gebucht", "blocked": "durch Wuchs gesperrt"},
    sc_no_slots: "keine Plätze",
    sc_slot_label: "Ebene {level}, Platz {index}{side}",
    sc_spot_title: "{slots} Plätze, {planted} bepflanzt, {free} frei",
    sc_summary: "Gewächshaus {name}: {spots} Gefäße, {slots} Plätze ({states})",
    sc_summary_detail: "Gefäß {name}: {slots} Plätze ({states})",
    sc_heights_unknown: "Höhe unbekannt",
    sc_body_unknown: "Maße unbekannt",
    tech_legend_flowing: "fließt",
    tech_legend_idle: "steht",
    tech_legend_unknown: "unbekannt",
    tech_none: "Noch nichts zu zeichnen. Lege zuerst einen Kreislauf oder ein Wärmesystem an.",
    tech_lane_circuit: "Kreislauf {name}",
    tech_lane_heat: "Wärmesystem {name}",
    tech_lane_unplaced: "Ohne Zuordnung",
    tech_unassigned: "nicht zugeordnet",
    tech_valve_open: "offen",
    tech_valve_closed: "zu",
    tech_counts: "{n} Teile sind nicht zugeordnet (grau). Tippe eines an, um es zuzuordnen.",
    tech_kinds: { tank: "Tank", pump: "Pumpe", dosing_pump: "Dosierpumpe", dosing: "Dosierung", valve: "Ventil", container: "Gefäß", sensor: "Sensor", heater: "Heizung", collector: "Kollektor", storage: "Wärmespeicher", consumer: "Wärmeverbraucher" },
    tech_quantities: { ph: "pH", ec: "EC", solution_temperature: "Lösungstemp.", flow: "Durchfluss", storage_temperature: "Speichertemp.", supply_temperature: "Vorlauf", return_temperature: "Rücklauf" },
    tech_states: { on: "an", off: "aus", unknown: "unbekannt", unassigned: "nicht zugeordnet", unavailable: "nicht verfügbar", ok: "ok" },
    tech_reasons: { entity_not_found: "Entität nicht gefunden", entity_unavailable: "nicht erreichbar", not_numeric: "keine Zahl", unit_unknown: "Einheit unbekannt", out_of_range: "außerhalb des Bereichs", state_not_understood: "Zustand unklar", no_entity: "keine Entität", no_place: "ohne Ort", no_circuit: "ohne Kreislauf" },
    slot_sides: { front: "Vorderseite", back: "Rückseite" },
    st: { valid: "gültig", estimated: "geschätzt", unknown: "unbekannt", contradictory: "widersprüchlich", not_implemented: "nicht implementiert" },
    months: ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"],
    unknown_result: "Unbekannt: Einrichtung oder Messwerte reichen nicht. Das ist kein Alarm.",
    fac_pts: { n: "N", ne: "NO", e: "O", se: "SO", s: "S", sw: "SW", w: "W", nw: "NW" },
    fac_dir_unknown: "Himmelsrichtung unbekannt",
    fp_aria: "Grundriss des Gewächshauses mit seinen Spots",
    fp_spot_title: "{name}: Vorderseite zeigt nach {dir}",
    lib_groups: { fruit: "Obst", vegetable: "Gemüse", herb: "Kräuter", mushroom: "Pilze" },
    sb_bases: { forecast: "Prognose", actual: "Ist" },
    sb_harvested: "Geerntet",
    sb_expected: "Erwartet",
    sb_key: "Für",
    sb_gap: "Lücke (kg)",
    sb_by_target: "Je Bedarf (Kultur oder Kategorie)",
    sb_by_month: "Je Monat",
    sb_category: "Kulturgruppe",
    sb_no_category: "ohne Kulturgruppe",
    eval_covered: "Gedeckt",
    eval_demand: "Bedarf (kg)",
    eval_surplus: "Überschuss (kg)",
    dash_oversupply: "Erwartete Ernte über dem Ziel",
    dash_tasks: "Nächste Aufgaben",
    dash_no_tasks: "Keine Aufgaben aufgelistet (siehe Hinweise: Phasen- und Zustands-Erinnerungen fehlen).",
    light_ok: "in Ordnung",
    light_alarm: "Alarm",
    light_unknown: "unbekannt",
    task_reminder: "Erinnerung",
    task_planned_sowing: "Geplante Aussaat",
    task_planned_transplanting: "Geplantes Umsetzen",
    task_first_harvest: "Erwartete erste Ernte",
    task_confirm_start: "Start der Pflanzung bestätigen",
    cl_risk: {
      frost: "Frostgefahr am {day}: {name} (im Gewächshaus bis {in} °C)",
      night_min: "Kalte Nacht am {day}: {name} (Jungpflanze braucht {thr} °C, im Gewächshaus bis {in} °C)",
      growth_stops: "Wachstum stockt am {day}: {name} (Tagesmittel {in} °C, braucht {thr} °C)",
      frost_unchecked: "{name}: Frost nicht geprüft (für diese Kultur ist keine Frostgrenze bekannt)",
    },
    cl_risk_more: "+{n} Tage",
  },
};

// CSS of the technology schematic (the svg classes of hmTechLane) and of the sparkline; the panel and the cards include it.
export const HM_TECH_CSS = `
  :host { --hm-tech-water: #1d8fd1; --hm-tech-dose: #8e63c9; --hm-tech-heat: #e0662a; }
  .tech-holder { overflow-x: auto; }
  .hm-tech { display: block; width: 100%; height: auto; }
  .hm-tech text { fill: var(--primary-text-color); font-family: inherit; pointer-events: none; }
  .hm-tech .tn { cursor: pointer; }
  .hm-tech .tn-rect { fill: var(--card-background-color); stroke: var(--divider-color); stroke-width: 1.3; }
  .hm-tech .tn:hover .tn-rect { stroke: var(--hm-accent); }
  .hm-tech .tn:focus { outline: none; }
  .hm-tech .tn:focus-visible .tn-rect { stroke: var(--hm-accent); stroke-width: 3; }
  .hm-tech .s-on .tn-rect { fill: color-mix(in srgb, var(--hm-accent) 16%, var(--card-background-color)); stroke: var(--hm-accent); }
  .hm-tech .s-unknown .tn-rect { stroke: var(--warning-color, #ffa600); stroke-dasharray: 4 3; }
  .hm-tech .s-unassigned .tn-rect { fill: color-mix(in srgb, var(--secondary-text-color) 12%, transparent); stroke: var(--secondary-text-color); stroke-dasharray: 3 3; }
  .hm-tech .s-unassigned text, .hm-tech .t-grey { fill: var(--secondary-text-color); }
  .hm-tech .t-kind { font-size: 9px; letter-spacing: 0.04em; text-transform: uppercase; fill: var(--secondary-text-color); }
  .hm-tech .t-name { font-size: 12px; font-weight: 500; }
  .hm-tech .t-val { font-size: 11px; }
  .hm-tech.narrow .t-kind { font-size: 7.5px; letter-spacing: 0; }
  .hm-tech.narrow .t-name { font-size: 9.5px; }
  .hm-tech.narrow .t-val { font-size: 8.5px; }
  .hm-tech .t-dot { fill: var(--hm-accent); }
  .hm-tech .tank-track { fill: var(--divider-color); }
  .hm-tech .tank-fill { fill: var(--hm-tech-water); }
  .te { fill: none; stroke-width: 2.2; stroke-linecap: round; }
  .te-water { stroke: var(--hm-tech-water); }
  .te-dosing { stroke: var(--hm-tech-dose); }
  .te-heat { stroke: var(--hm-tech-heat); }
  .te-sense { stroke: var(--secondary-text-color); stroke-width: 1; stroke-dasharray: 2 3; opacity: 0.55; }
  .te.f-idle { stroke: var(--secondary-text-color); opacity: 0.45; }
  .te.f-unknown { stroke-dasharray: 2 5; opacity: 0.7; }
  .te-heat.f-none { stroke-dasharray: 1 6; opacity: 0.35; }
  .te.f-flowing { stroke-dasharray: 7 6; animation: hm-tech-flow 0.9s linear infinite; }
  @keyframes hm-tech-flow { to { stroke-dashoffset: -13; } }
  @media (prefers-reduced-motion: reduce) {
    .te.f-flowing { animation: none; }
  }
  .tech-legend { display: flex; flex-wrap: wrap; gap: 4px 16px; align-items: center; }
  .tech-key { display: inline-flex; align-items: center; gap: 4px; }
  .tech-swatch { width: 28px; height: 8px; }
`;
export const HM_SPARK_CSS = `
  .sim-spark { width: 100%; height: 48px; display: block; }
  .sim-line { stroke: var(--hm-accent); stroke-width: 1.5; vector-effect: non-scaling-stroke; }
`;

// ---------------------------------------------------------------------------------------------------------------------
// Isometric scene renderer (stage W3-B). Self-contained (no panel state, no Home Assistant calls), so the Lovelace cards of
// W3-D can reuse it: hmRenderScene(input) -> { svg, label, notes, counts, viewFrom, slots }.
//
// input: scene (value of `greenhouse_scene`), sky (response of `sky_state` or null), options ({sun, sun_path, moon, moon_path,
// sky_colour, weather, compass, grow_light_glow}: booleans), states (hass.states, for the live lamps), t (STRINGS of one
// language), lang, look ("light" | "dark"), rotation (0..3), spotId (null: the greenhouse; else the detail view of that
// spot), slotId (the selected slot of the detail view), widthPx and heightPx (the most the picture may take on screen, for
// text sizes), compact (preview:
// no texts but the compass letters), onSpot(id), onSlot(id).
//
// Frame (core/scene.py): metres, x/y in the floor plan (y up), z up; a heading is clockwise from the x-axis with the plan
// direction (cos h, -sin h); the compass direction A lies at the heading A - compass_angle. The camera looks along the plan
// direction of the heading 45 + 90 * rotation, from 30 degrees above the ground (2:1 isometric). Sun and moon sit on a dome
// around the greenhouse (plan direction from their azimuth, height from their elevation) and go through the same
// projection, so they turn with the view. Nothing is invented: a size that is not stored is drawn as a dashed outline
// labelled "unknown", taken from the slot positions where it can be (never a made-up size in metres).
// ---------------------------------------------------------------------------------------------------------------------
export const SVG_NS = "http://www.w3.org/2000/svg";
export const SCENE_DIRS = ["n", "ne", "e", "se", "s", "sw", "w", "nw"];

// Stage P4R: the compass bearing (0 = north, clockwise) of a plan heading in a greenhouse whose x axis points to `compass`
// degrees (the rule of core/compass.py); null when the compass angle is not known.
export function hmBearing(compass, heading) {
  if (!hmFinite(compass) || !hmFinite(heading)) return null;
  return (((compass + heading) % 360) + 360) % 360;
}

// "SW / 225°" for a bearing. Without a bearing (compass angle unknown) only the degrees of the plan heading and the hint
// "compass direction unknown": nothing is guessed.
export function hmDirText(t, bearing, heading) {
  if (hmFinite(bearing)) return `${t.fac_pts[SCENE_DIRS[Math.round((((bearing % 360) + 360) % 360) / 45) % 8]]} / ${Math.round(bearing)}°`;
  return hmFinite(heading) ? `${Math.round(heading)}° (${t.fac_dir_unknown})` : t.fac_dir_unknown;
}

// Stage P4R: top-down floor plan (axis-parallel SVG, x to the right, y upwards): the outline of the greenhouse, every spot at
// its x/y with the footprint of its container body (a cylinder as a circle, a box as a rectangle whose length lies along the
// heading, as module K reads it) and an arrow for its heading, and a north arrow turned by the compass angle (none when the
// angle is unknown). A body without size is drawn as a dashed marker and named in `unknown`.
// input: {t, plan: [[x, y]], compass: number|null, spots: [{id, name, x, y, heading, container_type_id, light_zone_id}],
// types: {id: {body}}, zones: {id: {name, colour}}, dark: bool, onSpot(id)}
export function hmFloorPlan(input) {
  const { t, spots, types, zones } = input;
  const plan = (input.plan || []).filter((p) => Array.isArray(p) && hmFinite(p[0]) && hmFinite(p[1]));
  const compass = hmFinite(input.compass) ? input.compass : null;
  const pal = input.dark
    ? { floor: "rgba(148,163,184,0.10)", edge: "#94a3b8", spot: "#cbd5e1", text: "#e2e8f0", grid: "rgba(148,163,184,0.25)", north: "#f87171", arrow: "#e2e8f0" }
    : { floor: "rgba(100,116,139,0.08)", edge: "#475569", spot: "#64748b", text: "#1e293b", grid: "rgba(100,116,139,0.25)", north: "#dc2626", arrow: "#1e293b" };
  const rad = Math.PI / 180;
  const num = (x) => (hmFinite(x) ? x : 0);
  const footprint = (spot) => {
    const type = (types && types[spot.container_type_id]) || null;
    const b = (type && type.body) || {};
    if (b.body_shape === "box") return hmFinite(b.body_length_m) && hmFinite(b.body_width_m) ? { kind: "box", l: b.body_length_m, w: b.body_width_m } : null;
    return hmFinite(b.body_diameter_m) ? { kind: "circle", r: b.body_diameter_m / 2 } : null;
  };
  const reach = (fp) => (fp ? (fp.kind === "circle" ? fp.r : Math.hypot(fp.l, fp.w) / 2) : 0.15);
  const box = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
  const grow = (x, y, r = 0) => {
    box.x0 = Math.min(box.x0, x - r); box.x1 = Math.max(box.x1, x + r);
    box.y0 = Math.min(box.y0, y - r); box.y1 = Math.max(box.y1, y + r);
  };
  for (const p of plan) grow(p[0], p[1]);
  const prints = new Map();
  for (const s of spots) {
    prints.set(s.id, footprint(s));
    grow(num(s.x), num(s.y), reach(prints.get(s.id)));
  }
  if (!Number.isFinite(box.x0)) { box.x0 = 0; box.y0 = 0; box.x1 = 1; box.y1 = 1; }
  const spanX = Math.max(box.x1 - box.x0, 0.5);
  const spanY = Math.max(box.y1 - box.y0, 0.5);
  const margin = 28;
  const topRoom = 52; // the north arrow lives in the upper right corner
  const scale = Math.min(560 / spanX, 380 / spanY);
  const W = spanX * scale + margin * 2;
  const H = spanY * scale + margin * 2 + topRoom - margin;
  const sx = (x) => margin + (x - box.x0) * scale;
  const sy = (y) => topRoom + (box.y1 - y) * scale;
  const svg = hmSvg("svg", { viewBox: `0 0 ${W.toFixed(1)} ${H.toFixed(1)}`, role: "img", "aria-label": t.fp_aria, class: "hm-floorplan", preserveAspectRatio: "xMidYMid meet" });
  svg.style.width = "100%";
  svg.style.maxWidth = `${Math.round(W)}px`;
  svg.style.height = "auto";
  const pts = (list) => list.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  if (plan.length >= 3) hmSvg("polygon", { points: pts(plan.map((p) => [sx(p[0]), sy(p[1])])), fill: pal.floor, stroke: pal.edge, "stroke-width": 2, "stroke-linejoin": "round", "data-outline": "greenhouse" }, svg);
  // scale bar: the longest of 0.1 .. 20 m that fits into a quarter of the width
  const nice = [0.1, 0.25, 0.5, 1, 2, 5, 10, 20].filter((m) => m * scale <= (spanX * scale) / 4);
  if (nice.length) {
    const m = nice[nice.length - 1];
    const y = H - 10;
    const x = margin;
    hmSvg("path", { d: `M${x},${y - 4}V${y}H${(x + m * scale).toFixed(1)}V${y - 4}`, fill: "none", stroke: pal.text, "stroke-width": 1.4 }, svg);
    hmSvg("text", { x: (x + (m * scale) / 2).toFixed(1), y: y - 6, "text-anchor": "middle", "font-size": 11, fill: pal.text }, svg).textContent = `${m} m`;
  }
  const unknown = [];
  for (const s of spots) {
    const fp = prints.get(s.id);
    const zone = (zones && s.light_zone_id && zones[s.light_zone_id]) || null;
    const colour = zone && zone.colour ? zone.colour : null;
    const cx = sx(num(s.x));
    const cy = sy(num(s.y));
    const h = num(s.heading) * rad;
    const ux = Math.cos(h); // on the screen the clockwise heading (cos h, -sin h) of the plan turns into (cos h, sin h)
    const uy = Math.sin(h);
    const g = hmSvg("g", { "data-spot": s.id, class: "hm-fp-spot" }, svg);
    hmSvg("title", {}, g).textContent = hmFmt(t, t.fp_spot_title, { name: s.name, dir: hmDirText(t, hmBearing(compass, s.heading), s.heading) });
    const fill = colour || pal.spot;
    const look = { fill, "fill-opacity": 0.3, stroke: colour || pal.edge, "stroke-width": 1.6 };
    let tip;
    if (!fp) {
      unknown.push(s.name);
      hmSvg("circle", { cx: cx.toFixed(1), cy: cy.toFixed(1), r: 8, fill: "none", stroke: colour || pal.edge, "stroke-width": 1.6, "stroke-dasharray": "3 3" }, g);
      tip = 8;
    } else if (fp.kind === "circle") {
      hmSvg("circle", { cx: cx.toFixed(1), cy: cy.toFixed(1), r: Math.max(fp.r * scale, 2).toFixed(1), ...look }, g);
      tip = Math.max(fp.r * scale, 2);
    } else {
      const corners = [[-1, -1], [1, -1], [1, 1], [-1, 1]].map(([a, b]) => {
        const lx = (a * fp.l * scale) / 2;
        const ly = (b * fp.w * scale) / 2;
        return [cx + lx * ux - ly * uy, cy + lx * uy + ly * ux];
      });
      hmSvg("polygon", { points: pts(corners), "stroke-linejoin": "round", ...look }, g);
      tip = (fp.l * scale) / 2;
    }
    // heading arrow from the middle out past the footprint
    const len = tip + 12;
    const ex = cx + ux * len;
    const ey = cy + uy * len;
    hmSvg("line", { x1: cx.toFixed(1), y1: cy.toFixed(1), x2: ex.toFixed(1), y2: ey.toFixed(1), stroke: pal.arrow, "stroke-width": 1.6, "stroke-linecap": "round" }, g);
    hmSvg("polygon", { points: pts([[ex, ey], [ex - ux * 7 - uy * 4, ey - uy * 7 + ux * 4], [ex - ux * 7 + uy * 4, ey - uy * 7 - ux * 4]]), fill: pal.arrow }, g);
    hmSvg("text", { x: cx.toFixed(1), y: (cy + tip + 22).toFixed(1), "text-anchor": "middle", "font-size": 11, fill: pal.text, "pointer-events": "none" }, g).textContent = s.name;
    if (typeof input.onSpot === "function") {
      g.style.cursor = "pointer";
      g.addEventListener("click", () => input.onSpot(s.id));
    }
  }
  // north arrow in the upper right corner, turned by the compass angle: north is the plan vector (cos c, sin c), on the
  // screen (cos c, -sin c); no arrow, and the caller says so, when the angle is unknown
  if (compass !== null) {
    const c = compass * rad;
    const vx = Math.cos(c);
    const vy = -Math.sin(c);
    const ox = W - 34;
    const oy = 36;
    const L = 16;
    const na = hmSvg("g", { "data-north": "arrow" }, svg);
    hmSvg("circle", { cx: ox, cy: oy, r: L + 2, fill: "none", stroke: pal.grid, "stroke-width": 1 }, na);
    hmSvg("line", { x1: (ox - vx * L).toFixed(1), y1: (oy - vy * L).toFixed(1), x2: (ox + vx * L).toFixed(1), y2: (oy + vy * L).toFixed(1), stroke: pal.north, "stroke-width": 2, "stroke-linecap": "round" }, na);
    const nx = ox + vx * L;
    const ny = oy + vy * L;
    hmSvg("polygon", { points: pts([[nx, ny], [nx - vx * 9 - vy * 4.5, ny - vy * 9 + vx * 4.5], [nx - vx * 9 + vy * 4.5, ny - vy * 9 - vx * 4.5]]), fill: pal.north }, na);
    hmSvg("text", { x: (ox + vx * (L + 10)).toFixed(1), y: (oy + vy * (L + 10) + 4).toFixed(1), "text-anchor": "middle", "font-size": 12, "font-weight": 700, fill: pal.north }, na).textContent = t.fac_pts.n;
  }
  return { svg, northKnown: compass !== null, unknown, planKnown: plan.length >= 3 };
}
// Colours of the drawing per look (slot states: hue plus shape, checked with a colour-vision validator for both looks).
export const SCENE_LOOKS = {
  light: {
    text: "#0f2a3a", textOnDark: "#f8fafc", halo: "rgba(255,255,255,0.9)", haloOnDark: "rgba(8,18,40,0.85)",
    neutralSky: ["#e9f5f2", "#f6fbfa"], ground: ["#d5ecd6", "#bfe0c8"], groundEdge: "rgba(15,42,58,0.22)",
    floor: "rgba(15,118,110,0.10)", floorEdge: "rgba(15,118,110,0.85)",
    glass: "rgba(186,230,253,0.20)", glassBack: "rgba(186,230,253,0.24)", glassEdge: "rgba(14,116,144,0.85)",
    placeholder: "#475569", body: ["#e2e8f0", "#a8b6c8"], bodyTop: "#f8fafc", bodyEdge: "#475569",
    slot: { planted: "#15803d", awaiting_confirmation: "#e8a317", booked: "#2563eb", blocked: "#64748b", free: "#ffffff" },
    slotEdge: "#1e293b", ring: "#ffffff", select: "#0f2a3a",
    sun: "#fbbf24", sunCore: "#fff8dc", sunGrey: "#94a3b8", path: "#d97706", moonPath: "#64748b",
    moonLit: "#fdfbf0", moonDark: "rgba(30,41,59,0.55)", compass: "#334155", north: "#dc2626", roseFill: "rgba(255,255,255,0.75)",
    cloud: "#ffffff", cloudDark: "#8a9bb0", rain: "#1d4ed8", snow: "#ffffff", bolt: "#facc15", fog: "rgba(255,255,255,0.6)", wind: "rgba(15,42,58,0.55)",
    // stage W3-D5: clear glass, aluminium profiles, paving, gravel, white plastic bodies, leaves, material hints
    glassTint: "#e0f2fe", frame: "#8794a3", frameHi: "#ffffff", paving: "#efeae0", joint: "rgba(120,104,84,0.30)", gravel: "#e4ded2", grit: "rgba(120,104,84,0.35)",
    shadow: "#1e293b", vignette: "#0f2a3a", plastic: { lit: "#ffffff", shade: "#b3bfcd", edge: "#64748b" }, leaf: ["#2f9e55", "#5cc47f"],
    hint: { solid: "#d39a76", solidJoint: "#fffaf3", twin: "#55697e", film: "#6f8399" },
  },
  dark: {
    text: "#e6f4f1", textOnDark: "#f8fafc", halo: "rgba(8,20,30,0.85)", haloOnDark: "rgba(8,18,40,0.85)",
    neutralSky: ["#0f2a3a", "#0b1f2a"], ground: ["#1f3d34", "#15302a"], groundEdge: "rgba(159,214,214,0.25)",
    floor: "rgba(45,212,191,0.12)", floorEdge: "rgba(94,234,212,0.8)",
    glass: "rgba(125,211,252,0.10)", glassBack: "rgba(125,211,252,0.18)", glassEdge: "rgba(125,211,252,0.75)",
    placeholder: "#cbd5e1", body: ["#475569", "#273449"], bodyTop: "#64748b", bodyEdge: "#cbd5e1",
    slot: { planted: "#22a55a", awaiting_confirmation: "#e39b1b", booked: "#4f8ef7", blocked: "#94a3b8", free: "#1e293b" },
    slotEdge: "#e2e8f0", ring: "#0b1f2a", select: "#f8fafc",
    sun: "#fbbf24", sunCore: "#fff8dc", sunGrey: "#64748b", path: "#f59e0b", moonPath: "#cbd5e1",
    moonLit: "#f8f4e3", moonDark: "rgba(148,163,184,0.25)", compass: "#cbd5e1", north: "#f87171", roseFill: "rgba(15,42,58,0.7)",
    cloud: "#e2e8f0", cloudDark: "#64748b", rain: "#93c5fd", snow: "#f8fafc", bolt: "#facc15", fog: "rgba(203,213,225,0.35)", wind: "rgba(226,232,240,0.6)",
    glassTint: "#7dd3fc", frame: "#7b8899", frameHi: "#cbd5e1", paving: "#2a3a44", joint: "rgba(203,213,225,0.16)", gravel: "#25352f", grit: "rgba(203,213,225,0.16)",
    shadow: "#020617", vignette: "#000000", plastic: { lit: "#8796ab", shade: "#334155", edge: "#cbd5e1" }, leaf: ["#22a55a", "#4ade80"],
    hint: { solid: "#c58b68", solidJoint: "#1e293b", twin: "#b8c7d8", film: "#cbd5e1" },
  },
};
// Sky gradient (top, horizon) per colour band of `sky.phase` (core/sky.py), per look.
export const SKY_COLOURS = {
  light: {
    day: ["#8ccdf4", "#e1f3fc"], golden_hour: ["#f3a76a", "#fde7bf"], blue_hour: ["#4565b0", "#a9bde8"],
    nautical_twilight: ["#283d78", "#5f74ad"], astronomical_twilight: ["#18234a", "#36446f"], night: ["#0d1533", "#212d52"],
  },
  dark: {
    day: ["#2b6c99", "#5d9cc6"], golden_hour: ["#9a5129", "#cf8b55"], blue_hour: ["#1f356f", "#4a62a0"],
    nautical_twilight: ["#14234f", "#2b3b6e"], astronomical_twilight: ["#0b1430", "#1b2650"], night: ["#050a1c", "#101b3a"],
  },
};
export const SKY_DARK_PHASES = new Set(["blue_hour", "nautical_twilight", "astronomical_twilight", "night"]);
// Developer default (stage W3-B, decision 116): glow colour of a lamp whose entity reports no colour, from its spectrum.
export const SPECTRUM_GLOW = { full_spectrum: [255, 240, 214], red_blue: [217, 70, 239] };
export const SPECTRUM_SHARE_RGB = { blue: [59, 108, 255], green: [54, 194, 107], red: [255, 59, 59], far_red: [163, 18, 42] };
export const NEUTRAL_GLOW = [255, 244, 214];
let hmSceneIds = 0;
// Developer defaults (stage W3-D2): a swipe turns the picture from 40 px of horizontal travel on, and only when it is clearly
// more horizontal than vertical (|dx| >= 1.5 |dy|), so a diagonal page scroll does not turn it.
// Developer defaults of the perspective camera (stage W3-D2): it stands outside the greenhouse on the viewing axis at 2.6 ground
// radii from its middle, 1.7 m above the floor ("about eye height"), and looks at 45 % of the highest point (house or container),
// in the detail view at the middle of the container.
export const PERSP = { distance: 2.6, eye: 1.7, target: 0.45 };
export const SKY_BAND = 0.4;
// Developer defaults of the drawing (stage W3-D5; drawing aids, not physics): the material hint in a face corner is at most
// 1.0 m wide and 0.7 m high (and at most a quarter of the face's width and a third of its height); a cast shadow is at most
// 1.5 body heights long and stays on the greenhouse floor (house view); a planted slot's leaves grow from 75 % to 115 % of the marker over the first 42 days after the
// planting's start; far containers take up to 15 % of the horizon colour (perspective haze); paving joints every 0.5 m, a
// gravel strip 0.4 m wide around the house; below 20 degrees of sun elevation the light turns warm.
export const SCENE_STYLE = { hintW: 1.0, hintH: 0.7, shadowMax: 1.5, leafDays: 42, haze: 0.15, paving: 0.5, gravel: 0.4, warmBelow: 20 };
export const SWIPE_MIN_PX = 40;
export const SWIPE_RATIO = 1.5;

export function hmSvg(tag, attrs, parent) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v !== null && v !== undefined) node.setAttribute(k, String(v));
  if (parent) parent.appendChild(node);
  return node;
}

// ---- Technology schematic (stage TS) -------------------------------------------------------------------------------------
// One SVG per lane of the response of `technology_schematic`: nodes at (column, row), edges as curves. Flowing edges get
// dashes that move along the edge (CSS animation; off with prefers-reduced-motion, the dashes and the colour stay). The
// drawing only shows states; it never switches anything. `labels` carries the texts (tech_* of STRINGS), `pick(node)` is
// called on a click or on Enter/Space.
export const TECH_NARROW_PX = 560;

export function hmTechTitle(node, labels) {
  const kinds = labels.kinds;
  if (node.kind === "sensor") return (labels.quantities && labels.quantities[node.quantity]) || node.quantity || kinds.sensor;
  return kinds[node.role] || kinds[node.kind] || node.kind;
}

export function hmTechValue(node, labels, lang) {
  const num = (v, d) => v.toLocaleString(lang, { minimumFractionDigits: d, maximumFractionDigits: d });
  if (node.state === "unavailable") return node.available_note ? `${labels.states.unavailable}: ${node.available_note}` : labels.states.unavailable;
  if (node.state === "unassigned" || node.reason === "no_place") return labels.unassigned;
  if (node.state === "unknown") return `${labels.states.unknown}${node.reason && labels.reasons[node.reason] ? `: ${labels.reasons[node.reason]}` : ""}`;
  if (node.kind === "tank") {
    const parts = [];
    if (hmFinite(node.level_l)) parts.push(`${num(node.level_l, 0)} L`);
    if (hmFinite(node.level_pct)) parts.push(`${num(node.level_pct, 0)} %`);
    return parts.join(" · ");
  }
  if (node.kind === "sensor") return hmFinite(node.value) ? `${num(node.value, node.quantity === "ph" ? 2 : 1)}${node.unit ? ` ${node.unit}` : ""}` : labels.states.unknown;
  if (node.state === "on" || node.state === "off") {
    if (node.role === "valve") return node.state === "on" ? labels.valve_open : labels.valve_closed;
    return labels.states[node.state];
  }
  return "";
}

export function hmTechShort(text, max) {
  const s = String(text || "");
  return s.length > max ? `${s.slice(0, Math.max(1, max - 1))}…` : s;
}

export function hmTechLane(result, lane, labels, options) {
  const narrow = Boolean(options.narrow);
  const lang = options.lang || "en";
  const w = narrow ? 62 : 116;
  const h = narrow ? 56 : 60;
  const gx = narrow ? 10 : 34;
  const gy = narrow ? 8 : 14;
  const pad = narrow ? 4 : 8;
  const maxChars = narrow ? 9 : 18;
  const nodes = result.nodes.filter((n) => n.lane === lane.id);
  const ids = new Map(nodes.map((n) => [n.id, n]));
  const hasBand = nodes.some((n) => n.kind === "sensor");
  const pos = (n) => ({ x: pad + n.column * (w + gx), y: pad + n.row * (h + gy) + (n.kind === "sensor" ? 8 : 0) });
  const width = pad * 2 + Math.max(1, lane.columns) * (w + gx) - gx;
  const height = pad * 2 + Math.max(1, lane.rows) * (h + gy) - gy + (hasBand ? 8 : 0);
  const svg = hmSvg("svg", { viewBox: `0 0 ${width} ${height}`, class: `hm-tech${narrow ? " narrow" : ""}`, role: "group", "aria-label": options.aria, preserveAspectRatio: "xMinYMin meet" });
  const edges = hmSvg("g", { "aria-hidden": "true" }, svg);
  for (const e of result.edges) {
    const a = ids.get(e.from);
    const b = ids.get(e.to);
    if (!a || !b) continue;
    const pa = pos(a);
    const pb = pos(b);
    let d;
    if (e.kind === "sense" || a.column >= b.column) {
      const x1 = pa.x + w / 2;
      const y1 = pa.y + h;
      const x2 = pb.x + w / 2;
      const y2 = pb.y;
      d = a.row === b.row && a.column !== b.column
        ? `M ${pa.x + (a.column < b.column ? w : 0)} ${pa.y + h / 2} L ${pb.x + (a.column < b.column ? 0 : w)} ${pb.y + h / 2}`
        : `M ${x1} ${y1} C ${x1} ${(y1 + y2) / 2} ${x2} ${(y1 + y2) / 2} ${x2} ${y2}`;
    } else {
      const x1 = pa.x + w;
      const y1 = pa.y + h / 2;
      const x2 = pb.x;
      const y2 = pb.y + h / 2;
      const mid = (x1 + x2) / 2;
      d = `M ${x1} ${y1} C ${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`;
    }
    hmSvg("path", { d, class: `te te-${e.kind} f-${e.flow}`, "data-flow": e.flow }, edges);
  }
  for (const n of nodes) {
    const p = pos(n);
    const grey = n.state === "unassigned" || n.state === "unavailable" || n.reason === "no_place" || n.reason === "no_circuit";
    const cls = `tn k-${n.kind} s-${grey ? "unassigned" : n.state}`;
    const g = hmSvg("g", { class: cls, transform: `translate(${p.x} ${p.y})`, role: "button", tabindex: "0", "data-node": n.id }, svg);
    const title = hmTechTitle(n, labels);
    const name = n.kind === "sensor" || (n.label === null || n.label === undefined) ? "" : String(n.label);
    const value = hmTechValue(n, labels, lang);
    const full = [title, name, value].filter(Boolean).join(" - ");
    g.setAttribute("aria-label", full);
    hmSvg("title", {}, g).textContent = full;
    hmSvg("rect", { class: "tn-rect", width: w, height: h, rx: 8 }, g);
    hmSvg("text", { class: "t-kind", x: 6, y: narrow ? 11 : 13 }, g).textContent = hmTechShort(title, narrow ? 11 : 20);
    if (name) hmSvg("text", { class: "t-name", x: 6, y: narrow ? 24 : 28 }, g).textContent = hmTechShort(name, maxChars);
    const vy = n.kind === "tank" ? (narrow ? 36 : 41) : (narrow ? 38 : 45);
    hmSvg("text", { class: `t-val${grey ? " t-grey" : ""}`, x: 6, y: name ? vy : (narrow ? 30 : 36) }, g).textContent = hmTechShort(value, narrow ? 12 : 24);
    if (n.kind === "tank" && hmFinite(n.level_pct)) {
      hmSvg("rect", { class: "tank-track", x: 6, y: h - 10, width: w - 12, height: 5, rx: 2.5 }, g);
      hmSvg("rect", { class: "tank-fill", x: 6, y: h - 10, width: Math.max(0, ((w - 12) * n.level_pct) / 100), height: 5, rx: 2.5 }, g);
    }
    if (n.state === "on" && !grey) hmSvg("circle", { class: "t-dot", cx: w - 9, cy: 9, r: 3.5 }, g);
    const run = () => options.pick(n);
    g.addEventListener("click", run);
    g.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); run(); }
    });
  }
  return svg;
}

export function hmFinite(x) {
  return typeof x === "number" && Number.isFinite(x);
}

// Colour of a lamp from its live state: rgb_color, else hs_color, else the colour temperature (Kelvin to RGB after Tanner
// Helland's published fit of the black-body colours), else null (the caller uses the spectrum).
export function hmLightColour(attrs) {
  const a = attrs || {};
  if (Array.isArray(a.rgb_color) && a.rgb_color.length >= 3 && a.rgb_color.every(hmFinite)) return a.rgb_color.slice(0, 3).map((v) => Math.max(0, Math.min(255, v)));
  if (Array.isArray(a.hs_color) && a.hs_color.length >= 2 && a.hs_color.every(hmFinite)) {
    const h = ((a.hs_color[0] % 360) + 360) % 360 / 60;
    const s = Math.max(0, Math.min(100, a.hs_color[1])) / 100;
    const c = s;
    const x = c * (1 - Math.abs((h % 2) - 1));
    const [r, g, b] = h < 1 ? [c, x, 0] : h < 2 ? [x, c, 0] : h < 3 ? [0, c, x] : h < 4 ? [0, x, c] : h < 5 ? [x, 0, c] : [c, 0, x];
    return [r, g, b].map((v) => Math.round((v + 1 - c) * 255));
  }
  const kelvin = hmFinite(a.color_temp_kelvin) ? a.color_temp_kelvin : hmFinite(a.color_temp) && a.color_temp > 0 ? 1e6 / a.color_temp : null;
  if (kelvin) {
    const k = Math.max(1000, Math.min(40000, kelvin)) / 100;
    const r = k <= 66 ? 255 : 329.698727446 * Math.pow(k - 60, -0.1332047592);
    const g = k <= 66 ? 99.4708025861 * Math.log(k) - 161.1195681661 : 288.1221695283 * Math.pow(k - 60, -0.0755148492);
    const b = k >= 66 ? 255 : k <= 19 ? 0 : 138.5177312231 * Math.log(k - 10) - 305.0447927307;
    return [r, g, b].map((v) => Math.round(Math.max(0, Math.min(255, v))));
  }
  return null;
}

export function hmSpectrumColour(light) {
  if (light.spectrum_preset && SPECTRUM_GLOW[light.spectrum_preset]) return SPECTRUM_GLOW[light.spectrum_preset];
  const shares = light.spectrum_shares || {};
  let total = 0;
  const mix = [0, 0, 0];
  for (const [key, rgb] of Object.entries(SPECTRUM_SHARE_RGB)) {
    const w = hmFinite(shares[key]) ? shares[key] : 0;
    total += w;
    for (let i = 0; i < 3; i++) mix[i] += w * rgb[i];
  }
  return total > 0 ? mix.map((v) => Math.round(v / total)) : NEUTRAL_GLOW;
}

// Live state of one grow light: { state: "on" | "off" | "unavailable", intensity 0..1, rgb, source }.
export function hmLampState(light, states) {
  // a lamp of the demo world does not exist in Home Assistant; the scene answer brings its state, simulated from the plan
  const st = light.simulated_state || (light.entity_id ? (states || {})[light.entity_id] : null);
  if (!st || ["unavailable", "unknown"].includes(st.state)) return { state: "unavailable", intensity: 0, rgb: [148, 163, 184], source: null };
  if (st.state !== "on") return { state: "off", intensity: 0, rgb: null, source: null };
  const a = st.attributes || {};
  let level = hmFinite(a.brightness) ? a.brightness / 255 : null;
  if (level === null && light.dim_entity_id) {
    const dim = (states || {})[light.dim_entity_id];
    const n = dim ? Number(dim.state) : NaN;
    if (Number.isFinite(n)) {
      const max = dim.attributes && hmFinite(dim.attributes.max) ? dim.attributes.max : 100;
      level = max > 0 ? n / max : null;
    }
  }
  const live = hmLightColour(a);
  return { state: "on", intensity: level === null ? 1 : Math.max(0, Math.min(1, level)), rgb: live || hmSpectrumColour(light), source: live ? "entity" : "spectrum" };
}

export function hmFmt(t, text, values) {
  return String(text || "").replace(/\{(\w+)\}/g, (m, k) => (k in values ? values[k] : m));
}

// ---- Scene geometry shared by the SVG drawing and the WebGL view (stage 3D) ---------------------------------------------
// Pure helpers moved out of hmRenderScene without a change of its output, so the realistic WebGL view
// (hydroponics-scene3d.js) places bodies, slots, the ground and its first camera exactly like the drawing.
// Grow lamps in the drawing (never the lamp or a cone itself): the floor patch around a lit container (`floor` times its
// radius, alpha0 + alphaK x brightness in the middle), the lamp's hue on the body (tint0 + tintK x brightness), the house floor
// under a lamp over the whole greenhouse (house0 + houseK x brightness); `lift` is the height of an unknown lamp's dashed ring.
export const SCENE_GLOW = { lift: 0.05, minR: 0.2, pad: 0.2, floor: 1.6, alpha0: 0.2, alphaK: 0.45, tint0: 0.15, tintK: 0.45, house0: 0.12, houseK: 0.28 };

// Body of a spot: from the stored sizes, else an outline around its slots (dashed, labelled unknown). `type` is its container
// type (or null), `own` its slots.
export function hmSceneBody(spot, type, own) {
  const deg = Math.PI / 180;
  const b = (type && type.body) || {};
  const sx = hmFinite(spot.x) ? spot.x : 0;
  const sy = hmFinite(spot.y) ? spot.y : 0;
  const z0 = hmFinite(spot.z) ? spot.z : 0;
  const zs = own.map((s) => s.z).filter(hmFinite);
  const levels = [...new Set(zs.map((z) => z.toFixed(3)))].map(Number).sort((a, b2) => a - b2);
  const gap = levels.length > 1 ? Math.min(...levels.slice(1).map((z, i) => z - levels[i])) : 0.15;
  const topFromSlots = (zs.length ? Math.max(...zs) : z0) + Math.max(gap, 0.1);
  const heading = hmFinite(spot.heading) ? spot.heading : 0;
  const known = Boolean(b.complete);
  const shape = b.shape === "box" ? "box" : type && type.layout === "ring" ? "cylinder" : b.shape === "cylinder" && known ? "cylinder" : "box";
  if (shape === "cylinder") {
    const dist = own.filter((s) => hmFinite(s.x) && hmFinite(s.y)).map((s) => Math.hypot(s.x - sx, s.y - sy));
    const r = hmFinite(b.diameter_m) ? b.diameter_m / 2 : dist.length && Math.max(...dist) > 0.02 ? Math.max(...dist) * 0.75 : 0.15;
    const h = hmFinite(b.height_m) ? b.height_m : topFromSlots - z0;
    return { type, shape, known, cx: sx, cy: sy, z0, z1: z0 + h, r, heading, ext: r };
  }
  // a box lies with its length along the heading; a planar container (a plant wall) faces its heading, so its length runs
  // along the face (core/model/container.py, module K)
  const axis = type && type.orientation_model === "planar" ? heading + 90 : heading;
  const u = [Math.cos(axis * deg), -Math.sin(axis * deg)];
  const v = [-u[1], u[0]];
  const local = own.filter((s) => hmFinite(s.x) && hmFinite(s.y)).map((s) => [(s.x - sx) * u[0] + (s.y - sy) * u[1], (s.x - sx) * v[0] + (s.y - sy) * v[1]]);
  const us = local.map((p) => p[0]);
  const vs = local.map((p) => p[1]);
  const len = hmFinite(b.length_m) ? b.length_m : us.length ? Math.max(...us) - Math.min(...us) + 0.2 : 0.3;
  const wid = hmFinite(b.width_m) ? b.width_m : vs.length ? Math.max(Math.max(...vs) - Math.min(...vs), 0) + 0.06 : 0.3;
  const cu = hmFinite(b.length_m) || !us.length ? 0 : (Math.max(...us) + Math.min(...us)) / 2;
  const cv = hmFinite(b.width_m) || !vs.length ? 0 : (Math.max(...vs) + Math.min(...vs)) / 2;
  const h = hmFinite(b.height_m) ? b.height_m : topFromSlots - z0;
  const cx = sx + cu * u[0] + cv * v[0];
  const cy = sy + cu * u[1] + cv * v[1];
  return { type, shape, known, cx, cy, z0, z1: z0 + h, len, wid, u, v, heading, ext: Math.hypot(len, wid) / 2 };
}

// Extent of the scene (plan): the floor plan (null when not stored), the middle, the half size and the radius of the ground
// disc. `detail` is the spot of the container view (or null), `bodies` the bodies of the shown spots (Map id -> body).
export function hmSceneExtent(gh, spots, detail, bodies) {
  let plan = gh && Array.isArray(gh.floor_plan) && gh.floor_plan.length >= 3 ? gh.floor_plan.map((p) => [Number(p[0]), Number(p[1])]) : null;
  if (plan && !plan.every((p) => p.every(Number.isFinite))) plan = null;
  let cx;
  let cy;
  let half;
  if (detail) {
    const b = bodies.get(detail.id);
    cx = b.cx; cy = b.cy; half = Math.max(Math.max(b.ext, 0.25) * 1.9 + 0.2, (b.z1 - b.z0) * 0.6);
  } else if (plan) {
    const xs = plan.map((p) => p[0]);
    const ys = plan.map((p) => p[1]);
    cx = (Math.min(...xs) + Math.max(...xs)) / 2; cy = (Math.min(...ys) + Math.max(...ys)) / 2;
    half = Math.max(...plan.map((p) => Math.hypot(p[0] - cx, p[1] - cy)));
  } else {
    const xs = spots.map((s) => s.x).filter(hmFinite);
    const ys = spots.map((s) => s.y).filter(hmFinite);
    cx = xs.length ? (Math.min(...xs) + Math.max(...xs)) / 2 : 0; cy = ys.length ? (Math.min(...ys) + Math.max(...ys)) / 2 : 0;
    half = Math.max(1.5, ...spots.filter((s) => hmFinite(s.x) && hmFinite(s.y)).map((s) => Math.hypot(s.x - cx, s.y - cy) + 0.5));
  }
  const Rd = detail ? half : Math.max(half * 1.12, 1.5);
  return { plan, cx, cy, half, Rd };
}

// The perspective camera of the drawing (stage W3-D2): it stands on the viewing axis D (plan direction) at PERSP.distance
// ground radii from the middle, PERSP.eye above the floor, and looks at PERSP.target of the highest point (house or
// container), in the container view at the middle of the container. Greenhouse coordinates; the WebGL view starts here too.
export function hmPerspPose({ D, cx, cy, Rd, bodies, gh, plan, detailBody }) {
  const tops = [...bodies.values()].map((b) => b.z1);
  if (!detailBody && plan && gh) for (const h of [gh.eave_height_m, gh.ridge_height_m]) if (hmFinite(h)) tops.push(h);
  const top = Math.max(0.3, ...tops.filter(hmFinite));
  const dist = PERSP.distance * Rd;
  const pos = [cx - D[0] * dist, cy - D[1] * dist, PERSP.eye];
  let tz = top * PERSP.target;
  if (detailBody) tz = (detailBody.z0 + detailBody.z1) / 2;
  return { pos, dist, target: [cx, cy, tz], top };
}

// The gravel strip around the house (stage W3-D5): the plan pushed out by up to SCENE_STYLE.gravel (less when the ground disc
// is tight), as plan points; null when it would be 2 cm or thinner.
export function hmGravelRing(plan, Rd, half) {
  const area = plan.reduce((s, p, i) => s + p[0] * plan[(i + 1) % plan.length][1] - plan[(i + 1) % plan.length][0] * p[1], 0);
  const unit2 = (v) => { const n = Math.hypot(v[0], v[1]) || 1; return [v[0] / n, v[1] / n]; };
  const m = plan.length;
  const normal = (u, v) => unit2(area > 0 ? [v[1] - u[1], u[0] - v[0]] : [u[1] - v[1], v[0] - u[0]]);
  const dOff = Math.max(0, Math.min(SCENE_STYLE.gravel, (Rd - half) / 1.45));
  if (!(dOff > 0.02)) return null;
  return plan.map((p, i) => {
    const n1 = normal(plan[(i - 1 + m) % m], p);
    const n2 = normal(p, plan[(i + 1) % m]);
    const k = dOff / Math.max(1 + n1[0] * n2[0] + n1[1] * n2[1], 0.3);
    return [p[0] + (n1[0] + n2[0]) * k, p[1] + (n1[1] + n2[1]) * k];
  });
}

// Radius of a slot marker (metres): a fifth of the smallest distance between two slots, at most 5 cm; 6 cm without a pair.
export function hmSlotRadius(list) {
  const xyz = list.filter((s) => hmFinite(s.x) && hmFinite(s.y) && hmFinite(s.z));
  let best = Infinity;
  for (let i = 0; i < xyz.length; i++) {
    for (let j = i + 1; j < xyz.length; j++) {
      const d = Math.hypot(xyz[i].x - xyz[j].x, xyz[i].y - xyz[j].y, xyz[i].z - xyz[j].z);
      if (d > 0.01) best = Math.min(best, d);
    }
  }
  return Number.isFinite(best) ? Math.min(best * 0.2, 0.05) : 0.06;
}

// The compass rose on the ground: in front of the house on the viewer's right (plan directions D ahead, R right), its radius.
export function hmRosePlace(cx, cy, Rd, D, R, detail) {
  const out = [R[0] - D[0], R[1] - D[1]];
  const len = Math.hypot(out[0], out[1]);
  const roseR = Math.max(detail ? 0.12 : 0.45, Math.min(Rd * 0.17, 1.6));
  const dist = Rd + roseR * 1.7;
  return { rc: [cx + (out[0] / len) * dist, cy + (out[1] / len) * dist], roseR };
}

// Size of a planted slot's leaves (stage W3-D5): 75 % to 115 % of the marker over the first SCENE_STYLE.leafDays days after the
// planting's start; age unknown: a middle size, no guess. `sceneAt` is the time of the scene (ms).
export function hmLeafScale(slot, sceneAt) {
  const start = slot.planting && slot.planting.start ? Date.parse(slot.planting.start) : NaN;
  if (!Number.isFinite(start) || !Number.isFinite(sceneAt)) return 0.95;
  return 0.75 + 0.4 * Math.min(1, Math.max(0, (sceneAt - start) / 864e5) / SCENE_STYLE.leafDays);
}

// A stable turn (degrees) of a slot's leaf rosette from its id.
export function hmHashTurn(id) { let h = 7; for (const ch of String(id)) h = (h * 31 + ch.charCodeAt(0)) % 360; return h; }

export function hmRenderScene(input) {
  // Stable height (stage W3-D4, owner finding 2026-11-03): the sun's path (and the moon's) is in the picture from one side only,
  // so the four turns have different heights and the layout jumped when turning. Probe all four turns, take the largest
  // text scale (px) and the largest width and height at it, and draw this turn into that one frame: viewBox and box keep
  // their size in both projections, in the house and the container view, at any width.
  if (!input._probe && !input._frame) {
    const probes = [0, 1, 2, 3].map((r) => hmRenderScene({ ...input, rotation: r, _probe: true }).frame);
    const px = Math.max(...probes.map((f) => f.px));
    const sizes = probes.map((f) => f.at(px));
    return hmRenderScene({ ...input, _frame: { px, w: Math.max(...sizes.map((s) => s.w)), h: Math.max(...sizes.map((s) => s.h)) } });
  }
  const { scene, sky, t, states } = input;
  const opts = input.options || {};
  const look = SCENE_LOOKS[input.look === "dark" ? "dark" : "light"];
  const lookName = input.look === "dark" ? "dark" : "light";
  const compact = Boolean(input.compact);
  const uid = `hms${++hmSceneIds}`;
  const S = 100; // user units per metre
  const deg = Math.PI / 180;
  const rotation = ((Number(input.rotation) || 0) % 4 + 4) % 4;
  const gh = (scene && scene.greenhouse) || null;
  const compassKnown = Boolean(gh && hmFinite(gh.compass_angle));
  const c = compassKnown ? gh.compass_angle : 0;
  const camH = (45 + 90 * rotation) * deg;
  const D = [Math.cos(camH), -Math.sin(camH)];
  const R = [D[1], -D[0]];
  // Projection (stage W3-D2): "perspective" (the default, owner decision 2026-11-03) is a pinhole camera outside the greenhouse
  // (`cam`, set up once the extent of the scene is known); "isometric" is the 2:1 view along the plan diagonal.
  const persp = opts.projection !== "isometric";
  let cam = null;
  const depth = (x, y) => (cam ? Math.hypot(x - cam.pos[0], y - cam.pos[1]) : x * D[0] + y * D[1]); // bigger = farther
  const pr = (x, y, z = 0) => (cam ? cam.project(x, y, z) : [(x * R[0] + y * R[1]) * S, -(x * D[0] + y * D[1]) * S * 0.5 - z * S * 0.866]);
  const unit = (x, y, z = 0) => (cam ? cam.F / cam.zc(x, y, z) : S); // user units per metre at a point
  // the face with the outward plan normal n through the plan point q is turned away from the camera
  const faceAway = (n, q) => (cam ? n[0] * (q[0] - cam.pos[0]) + n[1] * (q[1] - cam.pos[1]) >= 0 : n[0] * D[0] + n[1] * D[1] >= 0);
  const ringPoints = (x, y, rad, z, n = 48) => Array.from({ length: n }, (_, i) => pr(x + rad * Math.cos((i * 2 * Math.PI) / n), y + rad * Math.sin((i * 2 * Math.PI) / n), z));
  const bounds = { x0: Infinity, y0: Infinity, x1: -Infinity, y1: -Infinity };
  const track = (p, pad = 0) => {
    bounds.x0 = Math.min(bounds.x0, p[0] - pad); bounds.x1 = Math.max(bounds.x1, p[0] + pad);
    bounds.y0 = Math.min(bounds.y0, p[1] - pad); bounds.y1 = Math.max(bounds.y1, p[1] + pad);
    return p;
  };
  const P = (x, y, z = 0) => track(pr(x, y, z));
  const planDir = (az) => [Math.cos((az - c) * deg), -Math.sin((az - c) * deg)];
  const compassOf = (v) => (((Math.atan2(-v[1], v[0]) / deg + c) % 360) + 360) % 360;
  const dirName = (az) => t.sc_dirs[SCENE_DIRS[Math.round(az / 45) % 8]];
  const pts = (list) => list.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
  const seg = (a, b) => `M${a[0].toFixed(1)},${a[1].toFixed(1)}L${b[0].toFixed(1)},${b[1].toFixed(1)}`;
  const viewFrom = compassKnown ? dirName(compassOf([-D[0], -D[1]])) : null;
  const notes = [];
  const deco = {}; // texts placed once the frame (and with it the font size) is known
  const note = (key, text, kind = "info") => notes.push({ key, text, kind });

  // Taps (stage W3-D2): nothing in the picture takes pointer events but what is clickable (`.hm-click` groups and their hit
  // areas); the glass of the house lay over the containers and caught the tap. The rest passes through to the holder.
  const svg = hmSvg("svg", { xmlns: SVG_NS, role: "img", class: "hm-scene", preserveAspectRatio: "xMidYMid meet", "pointer-events": "none", "data-projection": persp ? "perspective" : "isometric" });
  const titleEl = hmSvg("title", {}, svg);
  const defs = hmSvg("defs", {}, svg);
  const L = {};
  for (const name of ["bg", "weatherBack", "ground", "farSky", "back", "floor", "shadows", "hits", "spots", "front", "nearSky", "rose", "weather", "vignette", "texts"]) L[name] = hmSvg("g", { "data-layer": name }, svg);
  const line = (a, b, attrs, parent) => hmSvg("line", { x1: a[0].toFixed(1), y1: a[1].toFixed(1), x2: b[0].toFixed(1), y2: b[1].toFixed(1), "vector-effect": "non-scaling-stroke", ...attrs }, parent);
  const poly = (list, attrs, parent) => hmSvg("polygon", { points: pts(list), "vector-effect": "non-scaling-stroke", ...attrs }, parent);
  const gradient = (id, stops, attrs = {}, kind = "linearGradient") => {
    const g = hmSvg(kind, { id, ...attrs }, defs);
    for (const [offset, colour, opacity] of stops) hmSvg("stop", { offset, "stop-color": colour, "stop-opacity": opacity === undefined ? 1 : opacity }, g);
    return `url(#${id})`;
  };
  const rgb = (v) => `rgb(${v.map((x) => Math.round(x)).join(",")})`;

  // ------------------------------------------------------------------ what is drawn
  const slotsAll = (scene && scene.slots) || [];
  const spots = (scene && scene.spots) || [];
  const types = new Map(((scene && scene.container_types) || []).map((x) => [x.id, x]));
  const detail = input.spotId ? spots.find((s) => s.id === input.spotId) || null : null;
  const shownSpots = detail ? [detail] : spots;
  const shownSlots = slotsAll.filter((s) => shownSpots.some((p) => p.id === s.spot_id));
  const counts = { free: 0, planted: 0, awaiting_confirmation: 0, booked: 0, blocked: 0 };
  for (const s of shownSlots) if (s.state in counts) counts[s.state] += 1;
  const skyPhase = sky && sky.sky && sky.sky.phase ? sky.sky.phase : null;
  const skyOn = opts.sky_colour !== false && Boolean(skyPhase);
  const darkSky = skyOn && SKY_DARK_PHASES.has(skyPhase);
  const textFill = darkSky ? look.textOnDark : look.text;
  const textHalo = darkSky ? look.haloOnDark : look.halo;
  // ground, glass and compass follow the sky: under a dark sky the dark look's colours (light text on a dark ground)
  const gl = darkSky ? SCENE_LOOKS.dark : look;
  const skyCols = skyOn ? SKY_COLOURS[lookName][skyPhase] : look.neutralSky;
  // Stage W3-D5 (owner 2026-11-03: clear glass, material hinted in a corner, a more realistic look): the decorative layers
  // (shadows, hints, leaves, haze, paving, gravel, sheen, vignette) never change the frame, so the four-turn probe skips them.
  // Every gradient and pattern of them is defined once per picture (`once`); no SVG filters.
  const deco3d = !input._probe;
  const hex = (h) => [1, 3, 5].map((i) => parseInt(String(h).slice(i, i + 2), 16));
  const mix = (a, b, f) => {
    const x = hex(a);
    const y = hex(b);
    const k = Math.max(0, Math.min(1, f));
    return `#${x.map((v, i) => Math.round(v + (y[i] - v) * k).toString(16).padStart(2, "0")).join("")}`;
  };
  const shared = {};
  const once = (key, make) => shared[key] || (shared[key] = make(`${uid}${key}`));
  const unit2 = (v) => { const n = Math.hypot(v[0], v[1]) || 1; return [v[0] / n, v[1] / n]; };

  const bodyOf = (spot) => hmSceneBody(spot, types.get(spot.container_type_id) || null, slotsAll.filter((s) => s.spot_id === spot.id));

  const hull = (list) => {
    // convex hull (monotone chain): the silhouette of a cylinder is the hull of its two rings
    const a = [...list].sort((p, q) => p[0] - q[0] || p[1] - q[1]);
    const cross = (o, p, q) => (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0]);
    const build = (pts2) => {
      const out = [];
      for (const q of pts2) {
        while (out.length >= 2 && cross(out[out.length - 2], out[out.length - 1], q) <= 0) out.pop();
        out.push(q);
      }
      out.pop();
      return out;
    };
    return [...build(a), ...build([...a].reverse())];
  };
  const drawCylinder = (g, body, placeholder) => {
    if (cam) {
      const lo = ringPoints(body.cx, body.cy, body.r, body.z0, 40).map((q) => track(q));
      const hi = ringPoints(body.cx, body.cy, body.r, body.z1, 40).map((q) => track(q));
      if (placeholder) {
        const dash = { fill: "none", stroke: look.placeholder, "stroke-width": 1.2, "stroke-dasharray": "4 3" };
        poly(hull([...lo, ...hi]), dash, g);
        poly(lo, dash, g);
        poly(hi, { ...dash, fill: lookName === "dark" ? "rgba(148,163,184,0.10)" : "rgba(100,116,139,0.08)" }, g);
        return;
      }
      poly(hull([...lo, ...hi]), { fill: cylFill(), stroke: look.plastic.edge, "stroke-width": 1 }, g);
      poly(hi, { fill: topCol, stroke: look.plastic.edge, "stroke-width": 1 }, g);
      return;
    }
    const top = P(body.cx, body.cy, body.z1);
    const bot = P(body.cx, body.cy, body.z0);
    const rx = body.r * S;
    const ry = rx * 0.5;
    track([top[0] - rx, top[1] - ry]); track([top[0] + rx, bot[1] + ry]);
    if (placeholder) {
      const dash = { fill: "none", stroke: look.placeholder, "stroke-width": 1.2, "stroke-dasharray": "4 3", "vector-effect": "non-scaling-stroke" };
      hmSvg("ellipse", { cx: bot[0], cy: bot[1], rx, ry, ...dash }, g);
      hmSvg("ellipse", { cx: top[0], cy: top[1], rx, ry, ...dash, fill: lookName === "dark" ? "rgba(148,163,184,0.10)" : "rgba(100,116,139,0.08)" }, g);
      line([top[0] - rx, top[1]], [bot[0] - rx, bot[1]], dash, g);
      line([top[0] + rx, top[1]], [bot[0] + rx, bot[1]], dash, g);
      return;
    }
    const fill = cylFill();
    hmSvg("path", {
      d: `M${top[0] - rx},${top[1]} L${bot[0] - rx},${bot[1]} A${rx},${ry} 0 0 0 ${bot[0] + rx},${bot[1]} L${top[0] + rx},${top[1]} A${rx},${ry} 0 0 1 ${top[0] - rx},${top[1]} Z`,
      fill, stroke: look.plastic.edge, "stroke-width": 1, "vector-effect": "non-scaling-stroke",
    }, g);
    hmSvg("ellipse", { cx: top[0], cy: top[1], rx, ry, fill: topCol, stroke: look.plastic.edge, "stroke-width": 1, "vector-effect": "non-scaling-stroke" }, g);
  };

  const boxCorners = (body) => {
    const hu = body.len / 2;
    const hv = body.wid / 2;
    return [[-hu, -hv], [hu, -hv], [hu, hv], [-hu, hv]].map(([a, b2]) => [body.cx + a * body.u[0] + b2 * body.v[0], body.cy + a * body.u[1] + b2 * body.v[1]]);
  };
  const drawBox = (g, body, placeholder) => {
    const corners = boxCorners(body);
    const lo = corners.map((p) => P(p[0], p[1], body.z0));
    const hi = corners.map((p) => P(p[0], p[1], body.z1));
    if (placeholder) {
      const dash = { fill: "none", stroke: look.placeholder, "stroke-width": 1.2, "stroke-dasharray": "4 3" };
      poly(lo, dash, g);
      poly(hi, { ...dash, fill: lookName === "dark" ? "rgba(148,163,184,0.10)" : "rgba(100,116,139,0.08)" }, g);
      for (let i = 0; i < 4; i++) line(lo[i], hi[i], dash, g);
      return;
    }
    const area = corners.reduce((s, p, i) => s + p[0] * corners[(i + 1) % 4][1] - corners[(i + 1) % 4][0] * p[1], 0);
    for (let i = 0; i < 4; i++) {
      const a = corners[i];
      const b2 = corners[(i + 1) % 4];
      const n = area > 0 ? [b2[1] - a[1], a[0] - b2[0]] : [a[1] - b2[1], b2[0] - a[0]];
      if (faceAway(n, [(a[0] + b2[0]) / 2, (a[1] + b2[1]) / 2])) continue; // faces away from the camera
      // lit side and shade side by the light direction (stage W3-D5)
      poly([lo[i], lo[(i + 1) % 4], hi[(i + 1) % 4], hi[i]], { fill: shadeAt(unit2(n)), stroke: look.plastic.edge, "stroke-width": 1 }, g);
    }
    poly(hi, { fill: topCol, stroke: look.plastic.edge, "stroke-width": 1 }, g);
  };

  // Slot marker: colour by state plus a shape (ring, cross, dot), so the state never depends on colour alone.
  const slotMarker = (g, p, r, slot, faded, selected) => {
    const state = slot.state in counts ? slot.state : "free";
    const col = look.slot[state];
    const mg = hmSvg("g", { opacity: faded ? 0.45 : 1, "data-state": state }, g);
    const base = { cx: p[0].toFixed(1), cy: p[1].toFixed(1), r: r.toFixed(2), "vector-effect": "non-scaling-stroke" };
    if (state === "booked") {
      hmSvg("circle", { ...base, fill: look.slot.free, stroke: col, "stroke-width": 2.6, "stroke-dasharray": "3 2" }, mg);
    } else if (state === "free") {
      hmSvg("circle", { ...base, fill: col, stroke: look.slotEdge, "stroke-width": 1.5 }, mg);
    } else {
      // a planted slot (stage W3-D5): a small leaf rosette around the filled marker, larger the longer the planting grows
      // (the filled circle stays, so the state keeps its shape; the first circle of the group is the marker)
      const k = state === "planted" ? leafScale(slot) : 0;
      if (k) {
        const turn = hashTurn(slot.id);
        for (let i = 0; i < 5; i++) {
          const a = (turn + i * 72) * deg;
          const lx = p[0] + Math.cos(a) * r * 0.62 * k;
          const ly = p[1] + Math.sin(a) * r * 0.62 * k;
          hmSvg("ellipse", { cx: lx.toFixed(1), cy: ly.toFixed(1), rx: (r * 0.58 * k).toFixed(2), ry: (r * 0.3 * k).toFixed(2), transform: `rotate(${(turn + i * 72).toFixed(0)} ${lx.toFixed(1)} ${ly.toFixed(1)})`, fill: look.leaf[i % 2] }, mg);
        }
      }
      hmSvg("circle", { ...base, r: (k ? r * 0.72 : r).toFixed(2), fill: col, stroke: look.ring, "stroke-width": 1.5 }, mg);
      if (state === "awaiting_confirmation") hmSvg("circle", { cx: p[0].toFixed(1), cy: p[1].toFixed(1), r: (r * 0.36).toFixed(2), fill: look.ring }, mg);
      if (state === "blocked") {
        const d = r * 0.5;
        for (const [a, b2] of [[[-d, -d], [d, d]], [[-d, d], [d, -d]]]) line([p[0] + a[0], p[1] + a[1]], [p[0] + b2[0], p[1] + b2[1]], { stroke: look.ring, "stroke-width": 1.6 }, mg);
      }
    }
    if (selected) hmSvg("circle", { cx: p[0].toFixed(1), cy: p[1].toFixed(1), r: (r * 1.55).toFixed(2), fill: "none", stroke: look.select, "stroke-width": 2.5, "vector-effect": "non-scaling-stroke" }, mg);
    track(p, r * 1.6);
    return mg;
  };

  const sceneAt = scene && scene.at ? Date.parse(scene.at) : NaN;
  const leafScale = (slot) => hmLeafScale(slot, sceneAt);
  const hashTurn = hmHashTurn;

  const slotName = (s) => hmFmt(t, t.sc_slot_label, { level: s.level, index: s.index, side: s.side ? ` (${(t.slot_sides && t.slot_sides[s.side]) || s.side})` : "" });
  const slotTitle = (s) => {
    const crop = s.planting ? s.planting.crop : s.booking ? s.booking.crop : "";
    return `${slotName(s)}: ${t.sc_states[s.state] || s.state}${crop ? ` (${crop})` : ""}`;
  };

  // ------------------------------------------------------------------ extent of the scene (plan)
  const bodies = new Map(shownSpots.map((s) => [s.id, bodyOf(s)]));
  const { plan, cx, cy, half, Rd } = hmSceneExtent(gh, spots, detail, bodies);

  // ------------------------------------------------------------------ perspective camera (stage W3-D2)
  if (persp) {
    const { pos, dist, target } = hmPerspPose({ D, cx, cy, Rd, bodies, gh, plan, detailBody: detail ? bodies.get(detail.id) : null });
    const tz = target[2];
    const fv = [D[0] * dist, D[1] * dist, tz - PERSP.eye];
    const fl = Math.hypot(fv[0], fv[1], fv[2]);
    const f = fv.map((v) => v / fl);
    const rv = [R[0], R[1], 0];
    const uv = [rv[1] * f[2] - rv[2] * f[1], rv[2] * f[0] - rv[0] * f[2], rv[0] * f[1] - rv[1] * f[0]];
    const F = S * fl; // one metre at the target is S user units, as in the isometric picture
    const zc = (x, y, z) => Math.max((x - pos[0]) * f[0] + (y - pos[1]) * f[1] + (z - pos[2]) * f[2], 0.05);
    cam = {
      pos, f, F, zc,
      project: (x, y, z) => {
        const v0 = x - pos[0];
        const v1 = y - pos[1];
        const v2 = z - pos[2];
        const c = zc(x, y, z);
        return [(F * (v0 * rv[0] + v1 * rv[1])) / c, (-F * (v0 * uv[0] + v1 * uv[1] + v2 * uv[2])) / c];
      },
      // a direction at infinity (sun, moon): its picture point, or null when it is not in front of the camera
      dir: (d) => {
        const c = d[0] * f[0] + d[1] * f[1] + d[2] * f[2];
        const xc = d[0] * rv[0] + d[1] * rv[1];
        const yc = d[0] * uv[0] + d[1] * uv[1] + d[2] * uv[2];
        return { zc: c, xc, p: c > 0.02 ? [(F * xc) / c, (-F * yc) / c] : null };
      },
    };
  }

  // ------------------------------------------------------------------ ground (the horizon of the dome)
  {
    const g0 = P(cx, cy, 0);
    const rx = Rd * S;
    const fill = gradient(`${uid}ground`, [["0", gl.ground[0]], ["1", gl.ground[1]]], { cx: "50%", cy: "40%", r: "70%" }, "radialGradient");
    if (cam) {
      // perspective: the disc is a ring of points; the ground beyond it is drawn from the horizon down once the frame is known
      poly(ringPoints(cx, cy, Rd, 0, 72).map((q) => track(q)), { fill, stroke: gl.groundEdge, "stroke-width": 1 }, L.ground);
    } else {
      track([g0[0] - rx, g0[1] - rx * 0.5]); track([g0[0] + rx, g0[1] + rx * 0.5]);
      hmSvg("ellipse", { cx: g0[0], cy: g0[1], rx, ry: rx * 0.5, fill, stroke: gl.groundEdge, "stroke-width": 1, "vector-effect": "non-scaling-stroke" }, L.ground);
    }
  }

  // ------------------------------------------------------------------ sun, its path, moon (house view only)
  const pathLegend = []; // the paths actually drawn: { kind: "sun" | "moon", stroke, dash }
  const behind = []; // sun or moon behind the viewer: marked at the bottom edge of the picture
  // `sky`: the point is seen in the sky, i.e. on the far half of the dome or projected above the far rim of the ground
  // ellipse. A body on the near half below that rim would be drawn over the ground and look below the horizon.
  const groundC = pr(cx, cy, 0);
  const domePoint = (az, el) => {
    const d = planDir(az);
    const ce = Math.cos(el * deg);
    const q = { x: cx + d[0] * Rd * ce, y: cy + d[1] * Rd * ce, z: Rd * Math.sin(el * deg), far: d[0] * D[0] + d[1] * D[1] >= 0 };
    const pq = pr(q.x, q.y, q.z);
    q.pt = pq;
    const xr = (pq[0] - groundC[0]) / (Rd * S);
    const yr = (pq[1] - groundC[1]) / (Rd * S);
    q.sky = q.far || yr < -0.5 * Math.sqrt(Math.max(0, 1 - xr * xr)) - 0.002;
    // `win`: inside the frame (the content plus the sky band); outside it the path is clipped and a disc gets an edge marker
    q.win = q.sky && pq[0] >= bounds.x0 && pq[0] <= bounds.x1 && pq[1] >= bounds.y0 - skyRoom;
    q.high = q.sky && !q.win && pq[0] >= bounds.x0 && pq[0] <= bounds.x1 && pq[1] < bounds.y0 - skyRoom;
    q.aside = q.sky && !q.win && !q.high;
    return q;
  };
  // Perspective: sun and moon are at infinity, placed by their direction relative to the camera. `sky`: inside the picture
  // (the frame of what is drawn plus `skyRoom` of sky above it, 45 % of its width, so a high sun is not drawn far out of
  // the picture); `aside`: outside that window but not clearly behind the camera (an edge marker says where).
  const skyPoint = (az, el) => {
    const pd = planDir(az);
    const ce = Math.cos(el * deg);
    const d = [pd[0] * ce, pd[1] * ce, Math.sin(el * deg)];
    const pj = cam.dir(d);
    const w = bounds.x1 - bounds.x0;
    const seen = pj.p !== null && pj.p[0] >= bounds.x0 && pj.p[0] <= bounds.x1 && pj.p[1] >= bounds.y0 - skyRoom;
    const mid = (bounds.x0 + bounds.x1) / 2;
    const pt = pj.p || [mid + (pj.xc / Math.max(Math.hypot(pj.xc, pj.zc), 1e-6)) * (w / 2), bounds.y1];
    const high = pj.p !== null && !seen && pj.p[0] >= bounds.x0 && pj.p[0] <= bounds.x1 && pj.p[1] < bounds.y0 - skyRoom;
    return { d, pt, sky: pj.p !== null, win: seen, high, far: true, aside: !seen && !high && pj.zc > -0.2 }; // up to about 100 degrees off the viewing direction is "aside"
  };
  let skyRoom = 0;
  const skyAt = (az, el) => (cam ? skyPoint(az, el) : domePoint(az, el));
  const sun = sky && sky.sun && hmFinite(sky.sun.azimuth) && hmFinite(sky.sun.elevation) ? sky.sun : null;
  const moon = sky && sky.moon && sky.moon.value && hmFinite(sky.moon.value.azimuth) && hmFinite(sky.moon.value.elevation) ? sky.moon.value : null;
  const moonPhase = moon && hmFinite(moon.illuminated_fraction) ? {
    pct: Math.round(moon.illuminated_fraction * 100), phase: moon.waxing ? t.sc_waxing : t.sc_waning,
  } : null;
  const drawSky = () => {
    if ((opts.sun !== false || opts.moon !== false || opts.sun_path !== false || opts.moon_path !== false) && !compassKnown && (sun || moon)) note("sky_unplaced", t.sc_sky_unplaced, "warn");
    // A path of the sun or the moon (stage W3-D4: one drawing for both): only what is seen in the sky is drawn, the far half
    // solid, a near part above the far rim faint; a part that would be projected over the ground (it looked like a sun below
    // the horizon, owner report 0.1.40) is left out. Returns whether anything was drawn (the legend names only that).
    const drawArc = (points, kind, style) => {
      const pp = points.filter((p) => hmFinite(p.azimuth) && hmFinite(p.elevation)).map((p) => skyAt(p.azimuth, Math.max(0, p.elevation)));
      let run = [];
      let drew = false;
      const stateOf = (q) => (!q.sky ? "hidden" : q.far ? "far" : "near");
      let st = null;
      const flush = () => {
        if (run.length > 1 && st && st !== "hidden") {
          drew = true;
          hmSvg("polyline", {
            points: pts(run.map((q) => q.pt)), fill: "none", stroke: style.stroke, "stroke-width": st === "far" ? style.width : style.width * 0.8,
            "stroke-dasharray": st === "far" ? style.dashFar : style.dashNear, opacity: st === "far" ? style.opacityFar : 0.45, "stroke-linecap": "round",
            "vector-effect": "non-scaling-stroke", "data-path": st, "data-arc": kind,
          }, st === "far" ? L.farSky : L.nearSky);
        }
      };
      for (const q of pp) {
        const s2 = stateOf(q);
        if (st !== null && s2 !== st) {
          const joined = s2 !== "hidden" && st !== "hidden";
          if (joined) run.push(q);
          flush();
          run = [q];
        } else run.push(q);
        st = s2;
      }
      flush();
      return drew;
    };
    if (opts.sun_path !== false && compassKnown && sky && sky.sun_path && sky.sun_path.value && Array.isArray(sky.sun_path.value.points)) {
      if (drawArc(sky.sun_path.value.points, "sun", { stroke: look.path, width: 1.6, dashFar: null, dashNear: "4 4", opacityFar: 0.85 })) pathLegend.push({ kind: "sun", stroke: look.path, dash: null });
      if (sky.sun_path.value.polar) note("polar", t.sc_polar[sky.sun_path.value.polar] || "", "info");
    }
    // the moon's track of the next 24 hours: thin and dotted in silver, so it cannot be taken for the sun's; no data, nothing drawn
    if (opts.moon_path !== false && compassKnown && sky && sky.moon_path && sky.moon_path.value && Array.isArray(sky.moon_path.value.segments)) {
      let drew = false;
      for (const seg of sky.moon_path.value.segments) if (Array.isArray(seg) && drawArc(seg, "moon", { stroke: gl.moonPath, width: 1.5, dashFar: "0.5 5", dashNear: "0.5 5", opacityFar: 0.9 })) drew = true;
      if (drew) pathLegend.push({ kind: "moon", stroke: look.moonPath, dash: "0.5 4" });
    }
    if (opts.sun !== false && sun) {
      const up = sun.elevation >= 0;
      if (compassKnown) {
        const q = skyAt(sun.azimuth, up ? sun.elevation : 0);
        const r = Rd * S * 0.065;
        // in the viewing direction but above the top edge: the disc is clamped to the top edge (true horizontal position)
        const clamped = up && q.high;
        if (clamped) { q.win = true; q.pt = [q.pt[0], bounds.y0 - skyRoom + r * 1.6]; }
        const p = q.pt;
        const layer = q.far ? L.farSky : L.nearSky;
        if (up && !q.win) {
          // behind the viewer: no disc in the sky (it would be projected below the horizon), a marker at the bottom edge
          behind.push({ kind: "sun", aside: Boolean(q.aside), x: p[0], text: hmFmt(t, q.aside ? t.sc_aside_sun : t.sc_behind_sun, { dir: dirName(sun.azimuth), elev: Math.round(sun.elevation) }) });
        } else if (up) {
          const halo = gradient(`${uid}sunhalo`, [["0", look.sun, 0.55], ["1", look.sun, 0]], {}, "radialGradient");
          hmSvg("circle", { cx: p[0], cy: p[1], r: r * 2.6, fill: halo }, layer);
          hmSvg("circle", { cx: p[0], cy: p[1], r, fill: look.sun, stroke: look.sunCore, "stroke-width": 2, "vector-effect": "non-scaling-stroke", "data-body": "sun" }, layer);
        } else if (q.win || !cam) {
          hmSvg("circle", { cx: p[0], cy: p[1], r: r * 0.8, fill: "none", stroke: look.sunGrey, "stroke-width": 1.5, "stroke-dasharray": "3 3", "vector-effect": "non-scaling-stroke" }, layer);
          if (!compact) deco.sunLabel = { p: [p[0], p[1] + r * 1.9], text: t.sc_sun_below_short };
        }
        if (clamped && up && !compact) {
          deco.sunLabel = { p: [p[0], p[1] + r * 1.9], text: hmFmt(t, t.sc_high_sun, { elev: Math.round(sun.elevation) }) };
        }
      }
      note("sun", up ? hmFmt(t, t.sc_sun_up, { elev: Math.round(sun.elevation), dir: compassKnown ? dirName(sun.azimuth) : "-" }) : t.sc_sun_below, "info");
    } else if (opts.sun !== false && sky) note("sun", t.sc_sun_unknown, "warn");
    if (opts.moon !== false && moon && moonPhase) {
      const moonQ = moon.above_horizon && compassKnown ? skyAt(moon.azimuth, moon.elevation) : null;
      const moonClamped = Boolean(moonQ && moonQ.high);
      if (moonClamped) { moonQ.pt0 = moonQ.pt; moonQ.win = true; moonQ.pt = [moonQ.pt[0], bounds.y0 - skyRoom + Rd * S * 0.05 * 3.2]; }
      if (moonQ && !moonQ.win) {
        behind.push({ kind: "moon", aside: Boolean(moonQ.aside), x: moonQ.pt[0], text: hmFmt(t, moonQ.aside ? t.sc_aside_moon : t.sc_behind_moon, { dir: dirName(moon.azimuth), elev: Math.round(moon.elevation), ...moonPhase }) });
      } else if (moonQ) {
        const q = moonQ;
        const p = q.pt;
        const r = Rd * S * 0.05;
        const layer = q.far ? L.farSky : L.nearSky;
        const mg = hmSvg("g", { transform: `translate(${p[0].toFixed(1)},${p[1].toFixed(1)})`, "data-moon": String(moonPhase.pct), "data-body": "moon" }, layer);
        const k = Math.max(0, Math.min(1, moon.illuminated_fraction));
        // Bright limb: the direction at the zenith angle chi - q (counter-clockwise from the zenith as seen from the
        // ground, i.e. towards the east) on the sky at the moon, taken through the projection, so it turns with the view.
        let angle = moon.waxing ? 0 : 180;
        if (hmFinite(moon.bright_limb_zenith_angle)) {
          const A = moon.azimuth * deg;
          const h = moon.elevation * deg;
          const Z = moon.bright_limb_zenith_angle * deg;
          const up3 = [-Math.sin(h) * Math.sin(A), -Math.sin(h) * Math.cos(A), Math.cos(h)];
          const east3 = [-Math.cos(A), Math.sin(A), 0];
          const b = [0, 1, 2].map((i) => Math.cos(Z) * up3[i] + Math.sin(Z) * east3[i]);
          const E = [Math.sin(c * deg), -Math.cos(c * deg)];
          const N = [Math.cos(c * deg), Math.sin(c * deg)];
          const eps = 0.05;
          const q2 = cam
            ? cam.dir([q.d[0] + eps * (b[0] * E[0] + b[1] * N[0]), q.d[1] + eps * (b[0] * E[1] + b[1] * N[1]), q.d[2] + eps * b[2]]).p
            : pr(q.x + eps * (b[0] * E[0] + b[1] * N[0]), q.y + eps * (b[0] * E[1] + b[1] * N[1]), q.z + eps * b[2]);
          const p0 = q.pt0 || q.pt;
          if (q2 && Math.hypot(q2[0] - p0[0], q2[1] - p0[1]) > 1e-6) angle = Math.atan2(q2[1] - p0[1], q2[0] - p0[0]) / deg;
        }
        const halo = gradient(`${uid}moonhalo`, [["0", look.moonLit, 0.35], ["1", look.moonLit, 0]], {}, "radialGradient");
        hmSvg("circle", { cx: 0, cy: 0, r: r * 2.2, fill: halo }, mg);
        hmSvg("circle", { cx: 0, cy: 0, r, fill: look.moonDark }, mg);
        const rx = Math.abs(2 * k - 1) * r;
        hmSvg("path", { d: `M0,${-r} A${r},${r} 0 0 1 0,${r} A${rx.toFixed(2)},${r} 0 0 ${k > 0.5 ? 1 : 0} 0,${-r} Z`, fill: look.moonLit, transform: `rotate(${angle.toFixed(1)})` }, mg);
        if (!compact) deco.moonLabel = { p: [p[0], p[1] + r * 2.4], text: moonClamped ? hmFmt(t, t.sc_high_moon, { elev: Math.round(moon.elevation) }) : hmFmt(t, t.sc_moon_short, moonPhase) };
      }
      note("moon", hmFmt(t, moon.above_horizon ? t.sc_moon_up : t.sc_moon_below, moonPhase), "info");
    }
  };

  // ------------------------------------------------------------------ greenhouse (house view)
  const houseInfo = { heights: "none" };
  // Stage W3-D5 (owner 2026-11-03): every wall and roof face is drawn as clear glass, whatever its covering, so every
  // container stays visible; the covering (scene.greenhouse.surfaces, keys wall_<i> / roof_<i>, stage W3-D) is hinted in the
  // outer lower corner of the face: masonry courses for a solid wall, channel lines for a twin-wall sheet, folds for a film,
  // nothing for glass or no material. The outer corner (the one farther from the middle of the picture) keeps the hint away
  // from the containers in the middle.
  const covers = {};
  let floorClip = null; // the greenhouse floor (cast shadows stay on it)
  const surfaceKinds = new Map(((gh && gh.surfaces) || []).map((x) => [x.key, x.kind || null]));
  const hinted = new Set();
  const glassFill = (front, roofFace) => once(`gl${front ? "f" : "b"}${roofFace ? "r" : "w"}`, (id) => {
    // cool and mostly transparent; the faces reflect a little of the sky (a roof more of its upper colour)
    const a = darkSky ? 0.7 : 1;
    return roofFace
      ? gradient(id, [["0", skyCols[0], (front ? 0.2 : 0.15) * a], ["1", skyCols[1], (front ? 0.07 : 0.09) * a]], { x1: "0", y1: "0", x2: "0", y2: "1" })
      : gradient(id, [["0", skyCols[1], (front ? 0.15 : 0.17) * a], ["1", gl.glassTint, (front ? 0.04 : 0.08) * a]], { x1: "0", y1: "0", x2: "0", y2: "1" });
  });
  // a soft diagonal reflection on the near faces
  const sheen = () => once("sheen", (id) => {
    const k = darkSky ? 0.5 : 1;
    return gradient(id, [["0", "#ffffff", 0], ["0.4", "#ffffff", 0], ["0.46", "#ffffff", 0.17 * k], ["0.52", "#ffffff", 0.03 * k], ["0.56", "#ffffff", 0.11 * k], ["0.6", "#ffffff", 0], ["1", "#ffffff", 0]], { x1: "0", y1: "0", x2: "1", y2: "1" });
  });
  const drawHint = (kind, key, list, c, layer) => {
    const k = kind === "twin_wall_unknown" ? "twin_wall" : kind;
    if (!["solid", "twin_wall", "film"].includes(k)) return;
    const w = Math.min(SCENE_STYLE.hintW, c.W * 0.25);
    const h = Math.min(SCENE_STYLE.hintH, c.H * 0.33);
    if (!(w > 0.02 && h > 0.02)) return;
    hinted.add(kind);
    // points in the plane of the face: u along the lower edge from the corner, v up the face
    const at = (u, v) => pr(c.o[0] + c.e1[0] * u + c.e2[0] * v, c.o[1] + c.e1[1] * u + c.e2[1] * v, c.o[2] + c.e1[2] * u + c.e2[2] * v);
    const clipId = `${uid}hc${key}`;
    poly(list, {}, hmSvg("clipPath", { id: clipId }, defs));
    const g = hmSvg("g", { "data-hint": k, "data-hint-face": key, "clip-path": `url(#${clipId})`, "pointer-events": "none" }, layer);
    const hc = gl.hint;
    if (k === "solid") {
      // a few courses of masonry, stepped and fading towards the inside of the face
      const n = 5;
      const ch = h / n;
      const bl = ch * 2.4;
      for (let i = 0; i < n; i++) {
        const len = w * (1 - (i / n) * 0.7);
        const op = 0.6 - i * 0.1;
        const v0 = i * ch;
        const v1 = v0 + ch;
        poly([at(0, v0), at(len, v0), at(len, v1), at(0, v1)], { fill: hc.solid, "fill-opacity": op.toFixed(2), stroke: "none" }, g);
        let d = seg(at(0, v1), at(len, v1));
        for (let u = i % 2 ? bl / 2 : bl; u < len - bl * 0.15; u += bl) d += seg(at(u, v0), at(u, v1));
        hmSvg("path", { d, fill: "none", stroke: hc.solidJoint, "stroke-width": 1, "stroke-opacity": Math.min(1, op + 0.3).toFixed(2), "vector-effect": "non-scaling-stroke" }, g);
      }
    } else if (k === "twin_wall") {
      // the channels of the sheet run up the face (walls) or up the slope (roof)
      const n = 7;
      for (let i = 0; i < n; i++) {
        const u = ((i + 0.5) * w) / n;
        line(at(u, 0), at(u, h * (1 - (i / n) * 0.6)), { stroke: hc.twin, "stroke-width": 1.1, "stroke-opacity": (0.75 - i * 0.09).toFixed(2), "stroke-linecap": "round" }, g);
      }
    } else {
      // a few soft folds of the film
      for (let j = 0; j < 3; j++) {
        const v = h * (0.22 + j * 0.28);
        const len = w * (1 - j * 0.25);
        let d = "";
        for (let q = 0; q <= 12; q++) {
          const u = (len * q) / 12;
          const pt = at(u, v + h * 0.06 * Math.sin((u / w) * Math.PI * 3 + j));
          d += `${q ? "L" : "M"}${pt[0].toFixed(1)},${pt[1].toFixed(1)}`;
        }
        hmSvg("path", { d, fill: "none", stroke: hc.film, "stroke-width": 1.2, "stroke-opacity": (0.7 - j * 0.2).toFixed(2), "stroke-linecap": "round", "vector-effect": "non-scaling-stroke" }, g);
      }
    }
  };
  // One face: clear glass with an aluminium profile (a darker outer stroke, a light inner line on the near faces), its hint.
  // Stage P4R: the glazed rectangles of a face (face frame: origin = start point of the plan edge, x along the edge, y up the
  // wall or up the slope). When some are set only they are drawn as glass and the rest of the face as a frame-coloured
  // panel; a face without rectangles is drawn as before.
  const areasOf = new Map(((gh && gh.surfaces) || []).filter((x) => Array.isArray(x.glazed_areas) && x.glazed_areas.length).map((x) => [x.key, x.glazed_areas]));
  const drawFace = (list, key, front, roofFace, corner, frame) => {
    const kind = surfaceKinds.get(key) || null;
    covers[key] = kind;
    const layer = front ? L.front : L.back;
    const areas = frame && areasOf.get(key);
    poly(list, { fill: areas ? gl.frame : glassFill(front, roofFace), "fill-opacity": areas ? 0.14 : null, stroke: gl.frame, "stroke-width": front ? 2.6 : 1.8, "stroke-opacity": front ? 1 : 0.8, "stroke-linejoin": "round", "data-surface": key, "data-cover": kind || "unset" }, layer);
    if (areas) {
      for (const a of areas) {
        const at = (u, v) => pr(frame.o[0] + frame.e1[0] * u + frame.e2[0] * v, frame.o[1] + frame.e1[1] * u + frame.e2[1] * v, frame.o[2] + frame.e1[2] * u + frame.e2[2] * v);
        poly([at(a.x, a.y), at(a.x + a.width, a.y), at(a.x + a.width, a.y + a.height), at(a.x, a.y + a.height)], { fill: glassFill(front, roofFace), stroke: gl.frame, "stroke-width": front ? 1.8 : 1.2, "stroke-opacity": front ? 1 : 0.8, "stroke-linejoin": "round", "data-glazed-area": key }, layer);
      }
    }
    if (!deco3d) return;
    if (corner) drawHint(kind, key, list, corner, layer);
    if (front) poly(list, { fill: sheen(), stroke: gl.frameHi, "stroke-width": 0.9, "stroke-opacity": 0.8, "stroke-linejoin": "round" }, layer);
  };
  // the outer lower corner of a face from A to B (plan points) at height z: origin, direction along the edge, edge length
  const houseX = pr(cx, cy, 0)[0];
  const outerCorner = (A, B, z) => {
    const xa = pr(A[0], A[1], z)[0];
    const xb = pr(B[0], B[1], z)[0];
    const [o, e] = Math.abs(xa - houseX) >= Math.abs(xb - houseX) ? [A, B] : [B, A];
    const len = Math.hypot(e[0] - o[0], e[1] - o[1]);
    return { o, len, e1: len > 0 ? [(e[0] - o[0]) / len, (e[1] - o[1]) / len, 0] : [1, 0, 0] };
  };
  if (!detail && plan) {
    const eave = hmFinite(gh.eave_height_m) ? gh.eave_height_m : null;
    const ridge = hmFinite(gh.ridge_height_m) ? gh.ridge_height_m : null;
    const roof = gh.roof && eave !== null && ridge !== null ? gh.roof : null;
    const xs = plan.map((p) => p[0]);
    const ys = plan.map((p) => p[1]);
    const box = { x0: Math.min(...xs), x1: Math.max(...xs), y0: Math.min(...ys), y1: Math.max(...ys) };
    const area = plan.reduce((s, p, i) => s + p[0] * plan[(i + 1) % plan.length][1] - plan[(i + 1) % plan.length][0] * p[1], 0);
    // floor (stage W3-D5): light paving with joints every 0.5 m, an aluminium base profile, a gravel strip around the house
    const floorPts = plan.map((p) => P(p[0], p[1], 0));
    if (deco3d) {
      const ring = hmGravelRing(plan, Rd, half);
      if (ring) {
        const outer = ring.map((p) => pr(p[0], p[1], 0));
        const grit = once("grit", (id) => {
          const pat = hmSvg("pattern", { id, patternUnits: "userSpaceOnUse", width: 14, height: 14 }, defs);
          for (const [x, y, r] of [[2, 3, 1.3], [9, 2, 1], [6, 8, 1.5], [12, 11, 1.1], [3, 12, 0.9]]) hmSvg("circle", { cx: x, cy: y, r, fill: gl.grit }, pat);
          return `url(#${id})`;
        });
        poly(outer, { fill: gl.gravel, "fill-opacity": 0.9, stroke: "none" }, L.ground);
        poly(outer, { fill: grit, stroke: "none" }, L.ground);
      }
    }
    poly(floorPts, { fill: gl.paving, "fill-opacity": 0.92, stroke: gl.frame, "stroke-width": 1.6 }, L.floor);
    if (deco3d) {
      poly(floorPts, {}, hmSvg("clipPath", { id: `${uid}floor` }, defs));
      floorClip = `url(#${uid}floor)`;
      const step = SCENE_STYLE.paving;
      let d = "";
      for (let x = box.x0 + step; x < box.x1 - 1e-6; x += step) d += seg(pr(x, box.y0, 0), pr(x, box.y1, 0));
      for (let y = box.y0 + step; y < box.y1 - 1e-6; y += step) d += seg(pr(box.x0, y, 0), pr(box.x1, y, 0));
      if (d) hmSvg("path", { d, fill: "none", stroke: gl.joint, "stroke-width": 0.8, "vector-effect": "non-scaling-stroke", "clip-path": `url(#${uid}floor)` }, L.floor);
    }
    if (eave !== null) {
      houseInfo.heights = roof ? "roof" : "eave";
      const along = roof && roof.ridge_axis === "x";
      const across = roof && roof.ridge_axis === "y";
      const ridgeAt = along ? (box.y0 + box.y1) / 2 : across ? (box.x0 + box.x1) / 2 : null;
      for (let i = 0; i < plan.length; i++) {
        const a = plan[i];
        const b = plan[(i + 1) % plan.length];
        const n = area > 0 ? [b[1] - a[1], a[0] - b[0]] : [a[1] - b[1], b[0] - a[0]];
        const front = !faceAway(n, [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]);
        const top = [P(b[0], b[1], eave), P(a[0], a[1], eave)];
        if (roof) {
          const ka = along ? a[1] : a[0];
          const kb = along ? b[1] : b[0];
          if ((ka - ridgeAt) * (kb - ridgeAt) < 0) {
            const f = (ridgeAt - ka) / (kb - ka);
            top.splice(1, 0, P(a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1]), ridge));
          }
        }
        const oc = outerCorner(a, b, 0);
        const wl = Math.hypot(b[0] - a[0], b[1] - a[1]) || 1;
        drawFace([P(a[0], a[1], 0), P(b[0], b[1], 0), ...top], `wall_${i}`, front, false, { o: [oc.o[0], oc.o[1], 0], e1: oc.e1, e2: [0, 0, 1], W: oc.len, H: eave },
          { o: [a[0], a[1], 0], e1: [(b[0] - a[0]) / wl, (b[1] - a[1]) / wl, 0], e2: [0, 0, 1] });
      }
      if (roof) {
        const slopes = along
          ? [[[box.x0, box.y0], [box.x1, box.y0], [0, -1]], [[box.x0, box.y1], [box.x1, box.y1], [0, 1]]]
          : [[[box.x0, box.y0], [box.x0, box.y1], [-1, 0]], [[box.x1, box.y0], [box.x1, box.y1], [1, 0]]];
        for (const [a, b, n] of slopes) {
          const ra = along ? [a[0], ridgeAt] : [ridgeAt, a[1]];
          const rb = along ? [b[0], ridgeAt] : [ridgeAt, b[1]];
          const front = !faceAway(n, [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2]);
          // the roof face above the eave edge on this side (decision 2: roof_<i> over eave edge i)
          const mid = [(box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2];
          const edge = plan.findIndex((p0, k) => {
            const p1 = plan[(k + 1) % plan.length];
            const m = [(p0[0] + p1[0]) / 2 - mid[0], (p0[1] + p1[1]) / 2 - mid[1]];
            const parallel = along ? Math.abs(p1[1] - p0[1]) < 1e-6 : Math.abs(p1[0] - p0[0]) < 1e-6;
            return parallel && m[0] * n[0] + m[1] * n[1] > 0;
          });
          const oc = outerCorner(a, b, eave);
          const up = oc.o === a ? [ra[0] - a[0], ra[1] - a[1], ridge - eave] : [rb[0] - b[0], rb[1] - b[1], ridge - eave];
          const upLen = Math.hypot(up[0], up[1], up[2]) || 1;
          const p0 = edge >= 0 ? plan[edge] : a;
          const p1 = edge >= 0 ? plan[(edge + 1) % plan.length] : b;
          const el0 = Math.hypot(p1[0] - p0[0], p1[1] - p0[1]) || 1;
          drawFace([P(a[0], a[1], eave), P(b[0], b[1], eave), P(rb[0], rb[1], ridge), P(ra[0], ra[1], ridge)], `roof_${edge}`, front, true,
            { o: [oc.o[0], oc.o[1], eave], e1: oc.e1, e2: up.map((v) => v / upLen), W: oc.len, H: upLen },
            { o: [p0[0], p0[1], eave], e1: [(p1[0] - p0[0]) / el0, (p1[1] - p0[1]) / el0, 0], e2: up.map((v) => v / upLen) });
        }
      }
    } else {
      // Heights not stored: dashed corner posts of a symbolic height (a drawing aid, labelled unknown; not a size).
      const hp = Math.max(0.6, Math.min(box.x1 - box.x0, box.y1 - box.y0) * 0.22);
      const dash = { fill: "none", stroke: look.placeholder, "stroke-width": 1.2, "stroke-dasharray": "5 4", opacity: 0.8 };
      for (const p of plan) line(P(p[0], p[1], 0), P(p[0], p[1], hp), dash, L.front);
      poly(plan.map((p) => P(p[0], p[1], hp)), dash, L.front);
      const far = plan.reduce((best, p) => (depth(p[0], p[1]) > depth(best[0], best[1]) ? p : best), plan[0]);
      if (!compact) deco.heightLabel = { p: pr(far[0], far[1], hp), text: t.sc_heights_unknown };
    }
  }

  if (!detail && Object.keys(covers).length) {
    const kinds = [...new Set(Object.values(covers))];
    if (kinds.some((k) => k)) note("cover", hmFmt(t, t.sc_cover, { list: kinds.map((k) => (k ? t.sc_cover_kinds[k] || k : t.sc_cover_unset)).join(", ") }), "info");
  }

  // ------------------------------------------------------------------ lamps: live glow
  const lamps = [];
  const lampsBySpot = new Map();
  let houseGlow = null;
  for (const light of (scene && scene.lights) || []) {
    // the detail view names only the lamps over its container (or over the whole greenhouse)
    if (detail && light.covers !== "greenhouse" && !(light.spot_ids || []).includes(detail.id)) continue;
    const live = hmLampState(light, states);
    lamps.push({ light, ...live });
    if (live.state === "unavailable") note(`lamp_${light.id}`, hmFmt(t, t.sc_lamp_unavailable, { name: light.name, entity: light.entity_id || "-" }), "warn");
    else if (live.state === "on" && light.simulated_state) note(`lamp_${light.id}`, hmFmt(t, t.sc_lamp_simulated, { name: light.name }), "info");
    else if (live.state === "on") note(`lamp_${light.id}`, hmFmt(t, t.sc_lamp_on, { name: light.name, pct: Math.round(live.intensity * 100), colour: live.source === "spectrum" ? t.sc_lamp_spectrum : t.sc_lamp_entity }), "info");
    if (opts.grow_light_glow === false || live.state === "off") continue;
    if (light.covers === "greenhouse") { if (!houseGlow || live.state === "on") houseGlow = live; continue; }
    for (const id of light.spot_ids || []) {
      if (!lampsBySpot.has(id)) lampsBySpot.set(id, []);
      lampsBySpot.get(id).push(live);
    }
  }
  if (houseGlow && plan && !detail) {
    const col = rgb(houseGlow.rgb);
    poly(plan.map((p) => P(p[0], p[1], 0)), houseGlow.state === "on"
      ? { fill: col, "fill-opacity": (SCENE_GLOW.house0 + SCENE_GLOW.houseK * houseGlow.intensity).toFixed(2), stroke: "none" }
      : { fill: "none", stroke: look.sunGrey, "stroke-dasharray": "4 3", "stroke-width": 1.2 }, L.floor);
  }
  // A grow lamp is never drawn itself (owner 2026-11-04: no cone of light), only what it lights: a lamp in an unknown state
  // keeps a dashed ring above its container; a lit lamp brightens the floor around the container (drawn under it) and gives
  // the container its colour (drawn over the body, below the slots in front).
  const drawLampOff = (spotGroup, body) => {
    const g = hmSvg("g", { class: "hm-glow", "pointer-events": "none" }, spotGroup);
    const zTop = body.z1 + SCENE_GLOW.lift;
    const base = P(body.cx, body.cy, zTop);
    const rr = Math.max(body.ext, SCENE_GLOW.minR) + SCENE_GLOW.pad;
    const rx = rr * unit(body.cx, body.cy, zTop);
    if (cam) poly(ringPoints(body.cx, body.cy, rr, zTop, 36), { fill: "none", stroke: look.sunGrey, "stroke-width": 1.2, "stroke-dasharray": "3 3" }, g);
    else hmSvg("ellipse", { cx: base[0], cy: base[1], rx, ry: rx * 0.5, fill: "none", stroke: look.sunGrey, "stroke-width": 1.2, "stroke-dasharray": "3 3", "vector-effect": "non-scaling-stroke" }, g);
  };
  const drawLampFloor = (body, live) => {
    const col = rgb(live.rgb);
    const a = SCENE_GLOW.alpha0 + SCENE_GLOW.alphaK * live.intensity;
    const rr = (Math.max(body.ext, SCENE_GLOW.minR) + SCENE_GLOW.pad) * SCENE_GLOW.floor;
    const pool = gradient(`${uid}pool${hmSceneIds++}`, [["0", col, a * 0.8], ["0.55", col, a * 0.35], ["1", col, 0]], {}, "radialGradient");
    const pts = ringPoints(body.cx, body.cy, rr, body.z0, 36);
    poly(pts, { fill: pool, stroke: "none", "pointer-events": "none", class: "hm-glow" }, L.shadows);
  };
  const drawLampTint = (spotGroup, body, live) => {
    const pts = hull(bodyScreenPoints(body));
    const k = SCENE_GLOW.tint0 + SCENE_GLOW.tintK * live.intensity;
    const attrs = { fill: rgb(live.rgb), stroke: "none", "pointer-events": "none", class: "hm-glow" };
    // the hue of the lamp on the shading of the body, and (more under a dark sky) a little brighter
    poly(pts, { ...attrs, opacity: k.toFixed(3), style: "mix-blend-mode: color" }, spotGroup);
    poly(pts, { ...attrs, opacity: (k * (darkSky || lookName === "dark" ? 0.6 : 0.25)).toFixed(3), style: "mix-blend-mode: screen" }, spotGroup);
  };

  // ------------------------------------------------------------------ light on the containers (stage W3-D5)
  // The sun (when it is up and placeable) lights the side facing it, warmer when it is low; the shade side is cool. Without
  // the sun a soft light from the front right (as before). White plastic bodies; no physics beyond the direction.
  const wcat = sky && sky.weather && opts.weather !== false ? sky.weather.category : null;
  const overcast = ["cloudy", "rain", "snow", "fog", "thunder"].includes(wcat);
  const sunLight = Boolean(sun && compassKnown && sun.elevation > 0);
  const Lp = sunLight ? planDir(sun.azimuth) : unit2([0.6 * R[0] - 0.8 * D[0], 0.6 * R[1] - 0.8 * D[1]]);
  const warm = sunLight ? Math.max(0, Math.min(1, (SCENE_STYLE.warmBelow - sun.elevation) / SCENE_STYLE.warmBelow)) : 0;
  const dimBy = darkSky && lookName === "light" ? 0.3 : 0;
  const litCol = mix(mix(look.plastic.lit, "#ffd9a6", warm * 0.55), "#475569", dimBy);
  const shadeCol = mix(mix(look.plastic.shade, "#93a8c9", sunLight ? 0.3 : 0), "#334155", dimBy);
  const amb = sunLight && !overcast ? 0.38 : 0.5;
  const dif = sunLight && !overcast ? 0.62 : 0.4;
  const shadeAt = (n) => mix(shadeCol, litCol, amb + dif * Math.max(0, n[0] * Lp[0] + n[1] * Lp[1]));
  const topCol = mix(shadeCol, litCol, sunLight ? 0.8 + 0.2 * Math.sin(sun.elevation * deg) : 0.85);
  // a cylinder seen from the side: the normal turns from the left edge (-R) over the front (-D) to the right edge (+R)
  const cylFill = () => once("cyl", (id) => {
    const stops = [];
    let best = -2;
    let bestAt = 0.5;
    for (let i = 0; i <= 8; i++) {
      const a = (2 * i) / 8 - 1;
      const c = Math.sqrt(Math.max(0, 1 - a * a));
      const n = [a * R[0] - c * D[0], a * R[1] - c * D[1]];
      const dot = n[0] * Lp[0] + n[1] * Lp[1];
      if (dot > best) { best = dot; bestAt = i / 8; }
      stops.push([i / 8, shadeAt(n)]);
    }
    if (best > 0) stops.push([bestAt, mix(litCol, "#ffffff", lookName === "dark" ? 0.25 : 0.6)]); // soft highlight of the plastic
    return gradient(id, stops.sort((x, y) => x[0] - y[0]).map(([o, col]) => [o.toFixed(3), col]));
  });
  // soft contact shadow and cast shadow on the ground under a body (decorative, below every container, never tappable)
  const shadowFill = () => once("shadow", (id) => gradient(id, [["0", gl.shadow, 0.5], ["0.6", gl.shadow, 0.3], ["1", gl.shadow, 0]], {}, "radialGradient"));
  const footprint = (body, grow) => (body.shape === "cylinder"
    ? Array.from({ length: 16 }, (_, i) => [body.cx + body.r * grow * Math.cos((i * Math.PI) / 8), body.cy + body.r * grow * Math.sin((i * Math.PI) / 8)])
    : boxCorners({ ...body, len: body.len * grow, wid: body.wid * grow }));
  const inPlan = (x, y) => {
    if (!plan) return false;
    let inside = false;
    for (let i = 0, j = plan.length - 1; i < plan.length; j = i++) {
      const [xi, yi] = plan[i];
      const [xj, yj] = plan[j];
      if ((yi > y) !== (yj > y) && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  };
  const drawShadow = (body) => {
    const h = Math.max(body.z1 - body.z0, 0.05);
    if (sunLight && !overcast) {
      const len = Math.min(h / Math.tan(Math.max(sun.elevation, 1) * deg), SCENE_STYLE.shadowMax * h);
      const base = footprint(body, 1.05);
      const all = [...base, ...base.map((q) => [q[0] - Lp[0] * len, q[1] - Lp[1] * len])].map((q) => pr(q[0], q[1], body.z0));
      poly(hull(all), { fill: shadowFill(), opacity: darkSky ? 0.3 : 0.45, stroke: "none", "clip-path": floorClip && inPlan(body.cx, body.cy) ? floorClip : null }, L.shadows);
    }
    // where the body meets the ground (ambient occlusion); straight down and faint without direct sun
    poly(footprint(body, 1.35).map((q) => pr(q[0], q[1], body.z0)), { fill: shadowFill(), opacity: sunLight && !overcast ? 0.6 : 0.45, stroke: "none" }, L.shadows);
  };

  // ------------------------------------------------------------------ containers and slots
  const slotRadius = hmSlotRadius;
  // Screen points around a body (corners of a box, a ring of points per circle of a cylinder), for its tap area.
  const bodyScreenPoints = (body) => {
    const list = [];
    if (body.shape === "cylinder") {
      for (let i = 0; i < 12; i++) for (const z of [body.z0, body.z1]) list.push(pr(body.cx + body.r * Math.cos(i * 30 * deg), body.cy + body.r * Math.sin(i * 30 * deg), z));
    } else {
      for (const k of boxCorners(body)) for (const z of [body.z0, body.z1]) list.push(pr(k[0], k[1], z));
    }
    return list;
  };
  const sortedSpots = [...shownSpots].sort((a, b) => depth(bodies.get(b.id).cx, bodies.get(b.id).cy) - depth(bodies.get(a.id).cx, bodies.get(a.id).cy));
  // perspective depth haze (stage W3-D5): the farthest container takes a little of the horizon colour
  const depths = sortedSpots.map((x) => depth(bodies.get(x.id).cx, bodies.get(x.id).cy));
  const dNear = depths.length ? Math.min(...depths) : 0;
  const dSpan = depths.length ? Math.max(...depths) - dNear : 0;
  const labels = [];
  const slotOut = [];
  const slotHits = []; // tap circles of the detail view's slots
  const spotHits = []; // tap areas of the house view's containers
  for (const spot of sortedSpots) {
    const body = bodies.get(spot.id);
    const own = slotsAll.filter((s) => s.spot_id === spot.id && hmFinite(s.x) && hmFinite(s.y) && hmFinite(s.z));
    const g = hmSvg("g", { "data-spot": spot.id, class: detail ? "hm-spot" : "hm-spot hm-click", "pointer-events": detail ? "none" : "all" }, L.spots);
    const sc = { free: 0, planted: 0, awaiting_confirmation: 0, booked: 0, blocked: 0 };
    for (const s of own) if (s.state in sc) sc[s.state] += 1;
    hmSvg("title", {}, g).textContent = `${spot.name}: ${hmFmt(t, t.sc_spot_title, { slots: own.length, planted: sc.planted + sc.awaiting_confirmation, free: sc.free })}`;
    if (!detail && typeof input.onSpot === "function") {
      g.style.cursor = "pointer";
      g.addEventListener("click", () => input.onSpot(spot.id));
    }
    const r = detail ? slotRadius(own) : Math.max(0.05, Math.min(slotRadius(own) * 0.8, 0.08));
    const offset = body.shape === "box" ? (body.known ? body.wid / 2 : 0.03) : 0;
    const facing = (s) => (hmFinite(s.azimuth) ? planDir(s.azimuth) : null);
    const placed = own.map((s) => {
      const f = facing(s);
      const x = s.x + (f ? f[0] * offset : 0);
      const y = s.y + (f ? f[1] * offset : 0);
      const toward = f ? (cam ? ((x - cam.pos[0]) * f[0] + (y - cam.pos[1]) * f[1]) / Math.max(Math.hypot(x - cam.pos[0], y - cam.pos[1]), 1e-6) : f[0] * D[0] + f[1] * D[1]) : 0;
      const back = f ? toward > 0.15 : false;
      return { s, x, y, z: s.z + r * 0.9, back, d: depth(x, y) };
    }).sort((a, b) => b.d - a.d || a.z - b.z);
    const drawSlots = (list) => {
      for (const q of list) {
        const p = pr(q.x, q.y, q.z);
        const rs = r * unit(q.x, q.y, q.z);
        const mg = slotMarker(g, p, rs, q.s, detail && q.back, detail && q.s.id === input.slotId);
        if (detail) {
          // a slot behind an opaque body is not tappable (the body hides it); the others get a hit circle once px is known
          const covered = q.back && body.known;
          mg.setAttribute("pointer-events", covered ? "none" : "all");
          if (!covered) slotHits.push({ mg, p, r: rs });
          hmSvg("title", {}, mg).textContent = slotTitle(q.s);
          mg.setAttribute("data-slot", q.s.id);
          mg.setAttribute("class", "hm-click");
          if (typeof input.onSlot === "function") {
            mg.style.cursor = "pointer";
            mg.addEventListener("click", (ev) => { ev.stopPropagation(); input.onSlot(q.s.id); });
          }
          const crop = q.s.planting ? q.s.planting.crop : q.s.booking ? q.s.booking.crop : "";
          if (crop && !q.back) labels.push({ p, r: rs, text: crop.slice(0, 2), state: q.s.state });
        }
        slotOut.push({ id: q.s.id, back: q.back });
      }
    };
    const lamps3 = lampsBySpot.get(spot.id) || [];
    if (deco3d && body.known) drawShadow(body);
    for (const live of lamps3) if (live.state === "on") drawLampFloor(body, live);
    drawSlots(placed.filter((q) => q.back));
    if (body.shape === "cylinder") drawCylinder(g, body, !body.known); else drawBox(g, body, !body.known);
    if (body.known) for (const live of lamps3) if (live.state === "on") drawLampTint(g, body, live);
    if (deco3d && cam && !detail && body.known && dSpan > 0.05) {
      const f = (SCENE_STYLE.haze * (depth(body.cx, body.cy) - dNear)) / dSpan;
      if (f > 0.01) poly(hull(bodyScreenPoints(body)), { fill: skyCols[1], opacity: f.toFixed(3), stroke: "none", "pointer-events": "none", "data-haze": "1" }, g);
    }
    drawSlots(placed.filter((q) => !q.back));
    for (const live of lamps3) if (live.state !== "on") drawLampOff(g, body);
    if (detail && !body.known && !compact) deco.bodyLabel = { p: pr(body.cx, body.cy, body.z1), text: t.sc_body_unknown };
    // the greenhouse view names its containers (small, above each body)
    if (!detail && !compact) labels.push({ p: pr(body.cx, body.cy, body.z1), name: spot.name, spot: spot.id });
    if (!detail) spotHits.push({ g, id: spot.id, title: spot.name, pts: bodyScreenPoints(body) });
  }

  // ------------------------------------------------------------------ compass rose on the ground
  let rosePos = null;
  if (opts.compass !== false && compassKnown) {
    const { rc, roseR } = hmRosePlace(cx, cy, Rd, D, R, Boolean(detail));
    rosePos = rc;
    const ring = [];
    for (let i = 0; i <= 36; i++) ring.push(P(rc[0] + roseR * Math.cos(i * 10 * deg), rc[1] + roseR * Math.sin(i * 10 * deg), 0));
    poly(ring, { fill: gl.roseFill, stroke: gl.compass, "stroke-width": 1, opacity: 0.95 }, L.rose);
    const letters = [];
    for (const [i, key] of ["n", "e", "s", "w"].entries()) {
      const d = planDir(i * 90);
      const perp = [-d[1], d[0]];
      const tip = [rc[0] + d[0] * roseR, rc[1] + d[1] * roseR];
      const w = roseR * 0.2;
      const kite = [rc, [rc[0] + perp[0] * w, rc[1] + perp[1] * w], tip, [rc[0] - perp[0] * w, rc[1] - perp[1] * w]].map((p) => P(p[0], p[1], 0));
      poly(kite, { fill: key === "n" ? gl.north : gl.compass, stroke: key === "n" ? gl.north : gl.compass, "stroke-width": 0.8, opacity: key === "n" ? 1 : 0.75 }, L.rose);
      letters.push({ p: P(rc[0] + d[0] * roseR * 1.45, rc[1] + d[1] * roseR * 1.45, 0), key });
    }
    deco.roseLetters = letters;
  }
  if (!detail) {
    // Compact frame (stage W3-D4 follow-up): the frame is the content (house, containers, ground, compass, labels) plus a fixed
    // sky band above its highest point, SKY_BAND = 40 % of the content height (developer default, so a low sun disc fits). Paths and discs of
    // sun and moon never enlarge it: they are clipped to it, and a disc outside gets the marker at the bottom edge.
    skyRoom = SKY_BAND * (bounds.y1 - bounds.y0);
    // the notes of the sky keep their place before the others (as in the isometric picture)
    const before = notes.length;
    drawSky();
    notes.unshift(...notes.splice(before));
  }

  // ------------------------------------------------------------------ frame, sky and texts
  if (!Number.isFinite(bounds.x0)) track([0, 0], 50);
  const w0 = bounds.x1 - bounds.x0;
  // user units per screen pixel: the picture fills the width unless the height limit holds it smaller
  const h0 = bounds.y1 - bounds.y0;
  const pxNatural = Math.max(Math.max(w0 * 1.08, 1) / Math.max(Number(input.widthPx) || 800, 240), Number(input.heightPx) > 0 ? (h0 * 1.25) / Math.max(Number(input.heightPx), 160) : 0);
  // Stable picture (stage W3-D4): the four turns share one px and one frame size (see the top of this function), so turning
  // never changes text sizes or the height of the picture.
  const px = input._frame ? input._frame.px : pxNatural;
  const fs = 14 * px;
  const pad = 10 * px;
  // tap areas (user units = CSS px * px), kept out of the frame: a container's area covers its body and its label and is at
  // least 44 x 44 px. The areas lie in their own layer below every container, so a visible body or slot always takes the tap
  // before an invisible area (far to near: where areas overlap, the nearer container wins); a slot gets a circle up to 22 px,
  // half the distance to its nearest neighbour at most (dense towers stay selectable one by one)
  {
    const hitStyle = { fill: "transparent", stroke: "none", "pointer-events": "all" };
    const labelOf = new Map(labels.filter((l) => l.spot).map((l) => [l.spot, l]));
    const boxes = spotHits.map((h) => {
      const xs = h.pts.map((q) => q[0]);
      const ys = h.pts.map((q) => q[1]);
      const lab = labelOf.get(h.id);
      if (lab) {
        const w = String(lab.name).length * fs * 0.82 * 0.56 / 2;
        xs.push(lab.p[0] - w, lab.p[0] + w);
        ys.push(lab.p[1] - fs * 0.9 - fs * 0.5);
      }
      const mid = [(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2];
      return { h, mid, w: Math.max(Math.max(...xs) - Math.min(...xs), 44 * px), ht: Math.max(Math.max(...ys) - Math.min(...ys), 44 * px) };
    });
    for (const b of boxes) {
      const rect = hmSvg("rect", { x: (b.mid[0] - b.w / 2).toFixed(1), y: (b.mid[1] - b.ht / 2).toFixed(1), width: b.w.toFixed(1), height: b.ht.toFixed(1), class: "hm-hit", "data-hit": "spot", "data-hit-spot": b.h.id, ...hitStyle }, L.hits);
      hmSvg("title", {}, rect).textContent = b.h.title;
      if (typeof input.onSpot === "function") {
        rect.style.cursor = "pointer";
        rect.addEventListener("click", () => input.onSpot(b.h.id));
      }
    }
    for (const h of slotHits) {
      let near = Infinity;
      for (const o of slotHits) if (o !== h) near = Math.min(near, Math.hypot(o.p[0] - h.p[0], o.p[1] - h.p[1]));
      const rr = Math.max(h.r * 1.3, Math.min(22 * px, Number.isFinite(near) ? near / 2 : 22 * px));
      hmSvg("circle", { cx: h.p[0].toFixed(1), cy: h.p[1].toFixed(1), r: rr.toFixed(2), class: "hm-hit", "data-hit": "slot", ...hitStyle }, h.mg);
    }
  }
  const weather = sky && sky.weather ? sky.weather : null;
  const drawWeather = !detail && opts.weather !== false && weather && weather.category && !["unknown", "clear"].includes(weather.category);
  // the frame as a function of px (all of its margins are multiples of px), so the four turns can be compared at one px
  const frameAt = (p) => {
    const f = 14 * p;
    const hd = (compact ? 0 : f * 2.4) + (drawWeather ? (bounds.y1 - bounds.y0) * 0.16 : 0);
    return { w: w0 + 20 * p, h: bounds.y1 - bounds.y0 + skyRoom + 20 * p + hd + (rosePos || deco.sunLabel ? f * 0.6 : 0) + (behind.length && !compact ? f * 1.3 * behind.length : 0), head: hd };
  };
  if (input._probe) return { frame: { px: pxNatural, at: frameAt } };
  const nat = frameAt(px);
  const head = nat.head;
  const vb = { x: bounds.x0 - pad, y: bounds.y0 - pad - head - skyRoom, w: nat.w, h: nat.h };
  if (input._frame) {
    // the common size of the four turns: the extra room goes to the sides (centred) and to the sky above (the ground stays put)
    const ew = Math.max(0, input._frame.w - vb.w);
    const eh = Math.max(0, input._frame.h - vb.h);
    vb.x -= ew / 2; vb.w += ew; vb.y -= eh; vb.h += eh;
  }
  // sun and moon (paths, discs) are clipped to the frame
  const clip = hmSvg("clipPath", { id: `${uid}clip` }, defs);
  hmSvg("rect", { x: vb.x.toFixed(1), y: vb.y.toFixed(1), width: vb.w.toFixed(1), height: vb.h.toFixed(1) }, clip);
  L.farSky.setAttribute("clip-path", `url(#${uid}clip)`);
  L.nearSky.setAttribute("clip-path", `url(#${uid}clip)`);
  svg.setAttribute("viewBox", `${vb.x.toFixed(1)} ${vb.y.toFixed(1)} ${vb.w.toFixed(1)} ${vb.h.toFixed(1)}`);
  // sky (colours `skyCols` above)
  // perspective: the sky runs down to the horizon line (the picture of the horizontal direction ahead), the ground starts there
  const horizonY = cam ? cam.dir([D[0], D[1], 0]).p[1] : null;
  const skyFill = cam
    ? gradient(`${uid}sky`, [["0", skyCols[0]], ["1", skyCols[1]]], { gradientUnits: "userSpaceOnUse", x1: "0", y1: vb.y.toFixed(1), x2: "0", y2: Math.max(horizonY, vb.y + 1).toFixed(1) })
    : gradient(`${uid}sky`, [["0", skyCols[0]], ["1", skyCols[1]]], { x1: "0", y1: "0", x2: "0", y2: "1" });
  // three frames wide: a picture held to a maximum height is centred, and its sides show the same sky
  hmSvg("rect", { x: vb.x - vb.w, y: vb.y, width: vb.w * 3, height: vb.h, fill: skyFill }, L.bg);
  if (cam) {
    const y0 = Math.max(vb.y, Math.min(horizonY, vb.y + vb.h));
    const haze = gradient(`${uid}haze`, [["0", skyCols[1]], ["1", gl.ground[1]]], { gradientUnits: "userSpaceOnUse", x1: "0", y1: y0.toFixed(1), x2: "0", y2: (y0 + Math.max(vb.y + vb.h - y0, 1) * 0.3).toFixed(1) });
    const plane = hmSvg("rect", { x: vb.x - vb.w, y: y0.toFixed(1), width: vb.w * 3, height: Math.max(vb.y + vb.h - y0, 0).toFixed(1), fill: haze, "data-horizon-y": horizonY.toFixed(1) });
    L.ground.insertBefore(plane, L.ground.firstChild);
  }
  if (skyOn && skyPhase === "night" && !compact) {
    // a few fixed stars (decoration of the night colour, not a star chart)
    const stars = [[0.08, 0.1], [0.2, 0.22], [0.33, 0.07], [0.47, 0.16], [0.61, 0.06], [0.74, 0.19], [0.88, 0.09], [0.94, 0.27], [0.14, 0.33], [0.55, 0.3]];
    const starH = cam ? Math.max(0, Math.min(vb.h, horizonY - vb.y)) : vb.h;
    for (const [sx, sy] of stars) hmSvg("circle", { cx: vb.x + sx * vb.w, cy: vb.y + sy * starH * 0.6, r: px * 1.2, fill: "#ffffff", opacity: 0.7 }, L.bg);
  }
  // a slight vignette towards the edges of the picture (stage W3-D5)
  if (deco3d && !compact) {
    // in user space around the middle of the frame and three frames wide like the sky, so a picture held to a maximum
    // height shows no edge of it at its sides
    const vig = gradient(`${uid}vig`, [["0", gl.vignette, 0], ["0.62", gl.vignette, 0], ["1", gl.vignette, darkSky ? 0.24 : 0.09]], {
      gradientUnits: "userSpaceOnUse", cx: (vb.x + vb.w / 2).toFixed(1), cy: (vb.y + vb.h * 0.55).toFixed(1), r: (0.75 * Math.max(vb.w, vb.h)).toFixed(1),
    }, "radialGradient");
    hmSvg("rect", { x: (vb.x - vb.w).toFixed(1), y: vb.y.toFixed(1), width: (vb.w * 3).toFixed(1), height: vb.h.toFixed(1), fill: vig }, L.vignette);
  }
  // weather (drawn simply, in the sky above the scene)
  if (drawWeather) {
    const cat = weather.category;
    const top = vb.y + fs * (compact ? 0.5 : 2.6);
    const band = (bounds.y1 - bounds.y0) * 0.16;
    const cloud = (x, y, s, fill, layer) => {
      const cg = hmSvg("g", { opacity: 0.95 }, layer);
      for (const [dx, dy, rr] of [[0, 0, 1], [0.9, -0.35, 1.15], [1.9, 0.05, 0.9], [0.95, 0.35, 1.0]]) hmSvg("ellipse", { cx: x + dx * s, cy: y + dy * s, rx: rr * s, ry: rr * s * 0.62, fill }, cg);
      return cg;
    };
    const dark = cat === "thunder" || cat === "rain" || cat === "cloudy" || cat === "snow";
    const cFill = dark ? look.cloudDark : look.cloud;
    const s = Math.min(vb.w * 0.045, band * 0.45);
    const spots3 = cat === "partly_cloudy" ? [0.18, 0.66] : cat === "wind" || cat === "fog" ? [] : [0.12, 0.42, 0.72];
    for (const fx of spots3) cloud(vb.x + vb.w * fx, top + band * 0.45, s, cFill, L.weather);
    if (cat === "rain" || cat === "thunder") {
      for (let i = 0; i < 26; i++) {
        const x = vb.x + vb.w * (0.08 + 0.84 * ((i * 37) % 26) / 26);
        const y = top + band * (0.8 + 0.9 * ((i * 11) % 7) / 7);
        line([x, y], [x - s * 0.25, y + s * 0.9], { stroke: look.rain, "stroke-width": 1.3, "stroke-linecap": "round", opacity: 0.7 }, L.weather);
      }
    }
    if (cat === "snow") {
      for (let i = 0; i < 30; i++) {
        const x = vb.x + vb.w * (0.06 + 0.88 * ((i * 41) % 30) / 30);
        const y = top + band * (0.8 + 2.2 * ((i * 13) % 9) / 9);
        hmSvg("circle", { cx: x, cy: y, r: px * 2.2, fill: look.snow, stroke: look.cloudDark, "stroke-width": 0.5, "vector-effect": "non-scaling-stroke" }, L.weather);
      }
    }
    if (cat === "thunder") {
      const x = vb.x + vb.w * 0.47;
      const y = top + band * 0.7;
      poly([[x, y], [x - s * 0.5, y + s * 1.3], [x - s * 0.05, y + s * 1.25], [x - s * 0.35, y + s * 2.4], [x + s * 0.55, y + s * 0.95], [x + s * 0.05, y + s * 1.0], [x + s * 0.35, y]], { fill: look.bolt, stroke: "#a16207", "stroke-width": 1 }, L.weather);
    }
    if (cat === "fog") {
      for (let i = 0; i < 4; i++) {
        const y = vb.y + vb.h * (0.45 + i * 0.12);
        hmSvg("rect", { x: vb.x + vb.w * (0.04 + (i % 2) * 0.08), y, width: vb.w * 0.84, height: vb.h * 0.045, rx: vb.h * 0.022, fill: look.fog }, L.weather);
      }
    }
    if (cat === "wind") {
      for (let i = 0; i < 3; i++) {
        const y = top + band * (0.3 + i * 0.45);
        const x = vb.x + vb.w * (0.1 + i * 0.12);
        const w = vb.w * 0.5;
        hmSvg("path", { d: `M${x},${y} C${x + w * 0.3},${y - band * 0.25} ${x + w * 0.6},${y + band * 0.25} ${x + w},${y} q${band * 0.3},${-band * 0.25} 0,${-band * 0.4}`, fill: "none", stroke: look.wind, "stroke-width": 2, "stroke-linecap": "round", "vector-effect": "non-scaling-stroke" }, L.weather);
      }
    }
  }
  if (!detail && opts.weather !== false && weather) {
    if (weather.category && weather.category !== "unknown") note("weather", hmFmt(t, t.sc_weather_text, { weather: t.sc_weather[weather.category] || weather.category }), "info");
    else note("weather", hmFmt(t, t.sc_weather_unknown, { reason: hmFmt(t, (t.sc_weather_reasons || {})[weather.reason || "state"] || t.sc_weather_reasons.state, { entity: weather.entity_id || "-", state: weather.condition || "-" }) }), "warn");
  }
  // texts (with a halo, so they stay legible on any sky)
  // Labels do not cover each other: each takes an estimated box; a label that meets one already placed moves a line down
  // or up, or (with `drop`) is left out (a container name among many). Rose letters and slot letters are not checked.
  const placed = [];
  const text = (p0, str, attrs = {}) => {
    let p = p0;
    if (attrs.avoid) {
      const size = attrs.size || fs;
      const w = String(str).length * size * 0.56 + size * 0.4;
      const h = size * 1.25;
      const boxAt = (q) => { const x0 = attrs.anchor === "start" ? q[0] : q[0] - w / 2; return [x0, q[1] - h / 2, x0 + w, q[1] + h / 2]; };
      const hits = (b) => placed.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]);
      const tries = [0, 1, -1, 2, -2].map((k) => [p0[0], p0[1] + k * h]);
      const free = tries.find((q) => !hits(boxAt(q)));
      if (!free && attrs.drop) return null;
      p = free || p0;
      placed.push(boxAt(p));
    }
    const node = hmSvg("text", {
      x: p[0].toFixed(1), y: p[1].toFixed(1), "font-size": (attrs.size || fs).toFixed(2), fill: attrs.fill || textFill, stroke: attrs.halo || textHalo,
      "stroke-width": (fs * 0.28).toFixed(2), "paint-order": "stroke", "stroke-linejoin": "round", "text-anchor": attrs.anchor || "middle",
      "font-weight": attrs.weight || 500, "font-family": "inherit", "dominant-baseline": attrs.baseline || "middle",
    }, L.texts);
    node.textContent = str;
    return node;
  };
  const groundFill = gl.text;
  const groundHalo = gl.halo;
  if (deco.roseLetters) {
    for (const l of deco.roseLetters) text(l.p, t.sc_compass[l.key], { fill: l.key === "n" ? gl.north : groundFill, halo: groundHalo, weight: l.key === "n" ? 700 : 500, size: fs * (l.key === "n" ? 1.05 : 0.9) });
  }
  if (!compact) {
    if (opts.compass !== false) {
      const label = compassKnown ? hmFmt(t, t.sc_view_from, { dir: viewFrom }) : t.sc_orientation_unknown;
      text([vb.x + pad, vb.y + pad + fs * 0.7], label, { anchor: "start", weight: 600, size: fs * 1.05, avoid: true });
    }
    if (deco.heightLabel) text([deco.heightLabel.p[0], deco.heightLabel.p[1] - fs * 0.6], t.sc_heights_unknown, { fill: groundFill, halo: groundHalo, size: fs * 0.9, avoid: true });
    if (deco.bodyLabel) text([deco.bodyLabel.p[0], deco.bodyLabel.p[1] - fs * 0.8], t.sc_body_unknown, { fill: groundFill, halo: groundHalo, size: fs * 0.9, avoid: true });
    if (deco.sunLabel) text(deco.sunLabel.p, deco.sunLabel.text, { size: fs * 0.85, fill: groundFill, halo: groundHalo, avoid: true });
    if (deco.moonLabel) text(deco.moonLabel.p, deco.moonLabel.text, { size: fs * 0.85, avoid: true });
    // sun or moon behind the viewer: a small marker at the bottom edge, below its direction (never in the sky)
    behind.forEach((b, i) => {
      const size = fs * 0.85;
      const w = String(b.text).length * size * 0.56;
      const x = Math.max(vb.x + pad + w / 2, Math.min(vb.x + vb.w - pad - w / 2, b.x));
      const y = vb.y + vb.h - pad - size * 0.6 - i * fs * 1.25;
      const node = text([x, y], b.text, { size, fill: groundFill, halo: groundHalo, weight: 600 });
      node.setAttribute(b.aside ? "data-aside" : "data-behind", b.kind);
    });
    for (const l of labels) {
      if (l.name) {
        const tn = text([l.p[0], l.p[1] - fs * 0.9], l.name, { fill: gl.text, halo: gl.halo, size: fs * 0.82, weight: 500, avoid: true, drop: true });
        if (tn) tn.setAttribute("pointer-events", "none");
        continue;
      }
      if (l.r / px < 9) continue;
      const tn = text(l.p, l.text, { size: Math.min(l.r * 0.95, fs), fill: l.state === "booked" ? look.slot.booked : "#ffffff", halo: "none", weight: 700 });
      tn.setAttribute("stroke-width", "0");
      tn.setAttribute("pointer-events", "none");
    }
  }

  // ------------------------------------------------------------------ accessible summary
  const stateText = Object.entries(counts).filter(([, n]) => n).map(([k, n]) => `${n} ${t.sc_states[k]}`).join(", ") || t.sc_no_slots;
  const parts = [];
  if (detail) {
    parts.push(hmFmt(t, t.sc_summary_detail, { name: detail.name, slots: shownSlots.length, states: stateText }));
  } else {
    parts.push(hmFmt(t, t.sc_summary, { name: (gh && gh.name) || "-", spots: spots.length, slots: shownSlots.length, states: stateText }));
  }
  parts.push(compassKnown ? hmFmt(t, t.sc_view_from, { dir: viewFrom }) : t.sc_orientation_unknown);
  for (const n of notes) parts.push(n.text);
  const label = parts.filter(Boolean).join(". ").replace(/\.\./g, ".");
  titleEl.textContent = label;
  svg.setAttribute("aria-label", label);
  return { svg, label, notes, counts, viewFrom, lamps, slots: slotOut, paths: pathLegend, frame: input._frame ? { w: vb.w, h: vb.h } : null, compassKnown, houseHeights: houseInfo.heights, behind: behind.map((b) => b.kind), covers,
    materials: [...hinted].map((kind) => ({ kind, colours: SCENE_LOOKS[lookName].hint })), projection: persp ? "perspective" : "isometric" };
}

// One series as an inline SVG sparkline; gaps (null) break the line. series: {values, min, max}, label: aria text.
export function hmSparkline(series, label, W = 240, H = 44) {
  const P = 3;
  const svg = hmSvg("svg", { viewBox: `0 0 ${W} ${H}`, class: "sim-spark", role: "img", preserveAspectRatio: "none" });
  svg.setAttribute("aria-label", label);
  const values = series.values || [];
  const n = values.length;
  const span = series.max - series.min || 1;
  let d = "";
  let pen = false;
  values.forEach((v, i) => {
    if (v === null || v === undefined) { pen = false; return; }
    const x = n > 1 ? P + ((W - 2 * P) * i) / (n - 1) : W / 2;
    const y = H - P - (H - 2 * P) * ((v - series.min) / span);
    d += `${pen ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)} `;
    pen = true;
  });
  hmSvg("path", { d: d.trim(), class: "sim-line", fill: "none" }, svg);
  return svg;
}

// Default turn: the camera looks towards the sun's highest point today (so sun and path are behind the greenhouse), else
// towards the sun now; without orientation or sun the first of the four views.
export function hmDefaultRotation(scene, sky) {
  const c = scene && scene.greenhouse && typeof scene.greenhouse.compass_angle === "number" ? scene.greenhouse.compass_angle : null;
  if (c === null || !sky) return 0;
  const points = (sky.sun_path && sky.sun_path.value && sky.sun_path.value.points) || [];
  const top = points.reduce((best, p) => (best && best.elevation >= p.elevation ? best : p), null);
  const az = top ? top.azimuth : sky.sun && typeof sky.sun.azimuth === "number" ? sky.sun.azimuth : null;
  if (az === null) return 0;
  let best = 0;
  let score = -Infinity;
  for (let r = 0; r < 4; r++) {
    const h = ((45 + 90 * r) * Math.PI) / 180;
    const d = [Math.cos(h), -Math.sin(h)];
    const s = [Math.cos(((az - c) * Math.PI) / 180), -Math.sin(((az - c) * Math.PI) / 180)];
    const dot = d[0] * s[0] + d[1] * s[1];
    if (dot > score) { score = dot; best = r; }
  }
  return best;
}

// ---------------------------------------------------------------------------------------------------------------------
// Declutter primitives (stage UX, "no scientific paper, but a tool"): the panel keeps explanations, sources and long lists
// stored but out of the foreground. Plain DOM (no panel state), so the cards can use them too.
//   hmInfoButton(content, {label})   an (i) button with an info popover: tap on a phone, hover or keyboard focus on a desktop;
//                                    Escape or a tap outside closes it. content: text, node or an array of both.
//   hmInfoAdd(info, content)         another paragraph in the popover of an existing info button.
//   hmBadge(label, tone, {title})    a small status word; tones: ok, warn, bad, info, estimated, unknown.
//   hmDetails(summary, body, {id, view, open})  a <details> section, closed by default; its state is kept per view and id
//                                    in localStorage (every access wrapped; without storage it stays as given).
// The texts come from the caller (STRINGS of the panel); nothing here is user text.
// ---------------------------------------------------------------------------------------------------------------------
export const HM_BADGE_TONES = ["ok", "warn", "bad", "info", "estimated", "unknown"];
export const HM_DETAILS_KEY = "hydroponics_manager.details";

export const HM_UX_CSS = `
  :host { --hm-pop-bg: var(--card-background-color); }
  :host([data-theme="light"]) { --hm-pop-bg: #ffffff; }
  :host([data-theme="dark"]) { --hm-pop-bg: #143342; }
  .info { display: inline-flex; vertical-align: middle; margin-left: 4px; position: relative; font-size: 1rem; font-weight: 400; }
  .info-corner { float: right; margin: 0 -4px 4px 8px; }
  h2 .info .info-btn, h3 .info .info-btn, strong .info .info-btn { margin: -6px 0; }
  h2 .info, h3 .info, strong .info { margin-left: 2px; }
  /* 32 px touch target with a 20 px drawn circle; the button look of the cards is switched off on purpose */
  .info .info-btn, .card .info .info-btn, .row .info .info-btn {
    width: 32px; height: 32px; min-height: 0; min-width: 0; margin: 0; padding: 0; border: none; border-radius: 50%;
    background: transparent; box-shadow: none; filter: none; transform: none; color: var(--secondary-text-color);
    display: inline-flex; align-items: center; justify-content: center; cursor: pointer; font: inherit;
  }
  .info .info-btn::before {
    content: "i"; display: inline-flex; align-items: center; justify-content: center; width: 20px; height: 20px; box-sizing: border-box;
    border: 1.5px solid currentColor; border-radius: 50%; font: italic 700 12px/1 Georgia, "Times New Roman", serif;
  }
  .info .info-btn:hover, .card .info .info-btn:hover, .row .info .info-btn:hover,
  .info.open .info-btn, .card .info.open .info-btn { background: var(--hm-accent-soft); color: var(--primary-text-color); filter: none; }
  .info .info-btn:focus-visible { outline: 2px solid var(--hm-accent); outline-offset: 1px; }
  .info-pop {
    position: fixed; inset: auto; margin: 0; z-index: 1000; display: block; box-sizing: border-box;
    width: max-content; max-width: min(26rem, calc(100vw - 16px)); max-height: calc(100vh - 16px); overflow: auto;
    padding: 10px 12px; border: 1px solid var(--divider-color); border-radius: 10px;
    background: var(--hm-pop-bg); color: var(--primary-text-color); box-shadow: 0 8px 28px rgba(0, 0, 0, 0.28);
    font-size: 0.9rem; font-weight: 400; line-height: 1.4; letter-spacing: 0; text-align: left; text-transform: none; white-space: normal;
  }
  .info-pop[hidden], .info-pop[popover]:not(:popover-open) { display: none; }
  .info-p { display: block; }
  .info-p + .info-p { margin-top: 6px; }
  .badge {
    display: inline-flex; align-items: center; gap: 5px; padding: 1px 8px; border-radius: 999px; border: 1px solid transparent;
    font-size: 0.8rem; font-weight: 500; line-height: 1.5; white-space: nowrap; vertical-align: middle;
    color: var(--primary-text-color); background: var(--hm-accent-soft);
  }
  .badge::before { content: ""; width: 7px; height: 7px; border-radius: 50%; background: var(--secondary-text-color); flex: none; }
  .badge-ok::before { background: var(--hm-accent); }
  .badge-warn { background: color-mix(in srgb, var(--warning-color, #ffa600) 16%, transparent); }
  .badge-warn::before { background: var(--warning-color, #ffa600); }
  .badge-bad { background: color-mix(in srgb, var(--error-color, #db4437) 14%, transparent); }
  .badge-bad::before { background: var(--error-color, #db4437); }
  .badge-info::before { background: #0288d1; }
  .badge-estimated { background: transparent; border: 1px dashed var(--secondary-text-color); }
  .badge-estimated::before { background: transparent; border: 1.5px dashed var(--secondary-text-color); box-sizing: border-box; }
  .badge-unknown { background: color-mix(in srgb, var(--secondary-text-color) 12%, transparent); }
  .badges { display: inline-flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; }
  .ux-details { margin: 8px 0; }
  .ux-details > summary { cursor: pointer; display: flex; align-items: center; gap: 6px; min-height: 32px; color: var(--secondary-text-color); }
  .ux-details > summary:focus-visible { outline: 2px solid var(--hm-accent); outline-offset: 1px; }
  .ux-details > .ux-details-body { padding-top: 4px; }
`;

let uxSeq = 0;

function uxStorage() {
  try { return window.localStorage || null; } catch (ignored) { return null; }
}

function uxContent(parent, content) {
  const list = Array.isArray(content) ? content : [content];
  for (const item of list) {
    if (item === null || item === undefined || item === "") continue;
    if (typeof item === "object") { parent.appendChild(item); continue; }
    const p = document.createElement("span");
    p.className = "info-p";
    p.textContent = String(item);
    parent.appendChild(p);
  }
}

export function hmInfoAdd(info, content) {
  const pop = info && info.querySelector ? info.querySelector(".info-pop") : null;
  if (pop) uxContent(pop, content);
  return info;
}

export function hmInfoButton(content, opts = {}) {
  const wrap = document.createElement("span");
  wrap.className = "info";
  const id = `hm-info-${++uxSeq}`;
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "info-btn";
  btn.setAttribute("aria-label", opts.label || "Info");
  btn.setAttribute("aria-expanded", "false");
  btn.setAttribute("aria-controls", id);
  const pop = document.createElement("span");
  pop.className = "info-pop";
  pop.id = id;
  pop.setAttribute("role", "note");
  // The Popover API puts the box on the top layer: it is not clipped by a scroll box and not moved by the backdrop filter of a
  // card (which would make a fixed box relative to the card). Without the API the box is plain fixed and uses `hidden`.
  const api = typeof pop.showPopover === "function";
  if (api) pop.setAttribute("popover", "manual"); else pop.hidden = true;
  uxContent(pop, content);
  wrap.append(btn, pop);

  const win = typeof window !== "undefined" ? window : {};
  const state = { open: false, pinned: false, timer: 0 };
  const place = () => {
    pop.style.left = "0px";
    pop.style.top = "0px";
    const b = btn.getBoundingClientRect();
    const vw = win.innerWidth || 360;
    const vh = win.innerHeight || 640;
    const w = pop.offsetWidth || 0;
    const h = pop.offsetHeight || 0;
    const left = Math.max(8, Math.min(b.left + b.width / 2 - w / 2, vw - w - 8));
    let top = b.bottom + 4;
    if (top + h > vh - 8 && b.top - h - 4 >= 8) top = b.top - h - 4;
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(Math.max(8, top))}px`;
  };
  const inside = (ev) => {
    const path = typeof ev.composedPath === "function" ? ev.composedPath() : [];
    return path.includes(wrap);
  };
  const onDown = (ev) => { if (!wrap.isConnected || !inside(ev)) close(); };
  const onKey = (ev) => {
    if (!wrap.isConnected) { close(); return; }
    if (ev.key === "Escape") { close(); try { btn.focus(); } catch (ignored) { /* not focusable */ } }
  };
  const onScroll = (ev) => { if (!wrap.isConnected || !inside(ev)) close(); };
  const onResize = () => { if (wrap.isConnected) place(); else close(); };
  const open = (pin) => {
    clearTimeout(state.timer);
    if (!state.open) {
      state.open = true;
      if (api) { try { pop.showPopover(); } catch (ignored) { /* stays closed */ } } else pop.hidden = false;
      btn.setAttribute("aria-expanded", "true");
      wrap.classList.add("open");
      const doc = wrap.ownerDocument || document;
      doc.addEventListener("pointerdown", onDown, true);
      doc.addEventListener("keydown", onKey, true);
      if (win.addEventListener) { win.addEventListener("resize", onResize); win.addEventListener("scroll", onScroll, true); }
    }
    if (pin) state.pinned = true;
    place();
  };
  function close() {
    clearTimeout(state.timer);
    if (!state.open) return;
    state.open = false;
    state.pinned = false;
    if (api) { try { pop.hidePopover(); } catch (ignored) { /* already hidden */ } } else pop.hidden = true;
    btn.setAttribute("aria-expanded", "false");
    wrap.classList.remove("open");
    const doc = wrap.ownerDocument || document;
    doc.removeEventListener("pointerdown", onDown, true);
    doc.removeEventListener("keydown", onKey, true);
    if (win.removeEventListener) { win.removeEventListener("resize", onResize); win.removeEventListener("scroll", onScroll, true); }
  }
  const canHover = () => { try { return Boolean(win.matchMedia && win.matchMedia("(hover: hover)").matches); } catch (ignored) { return false; } };
  btn.addEventListener("click", (ev) => {
    if (ev.preventDefault) ev.preventDefault();
    if (state.open && state.pinned) close(); else open(true);
  });
  wrap.addEventListener("mouseenter", () => { if (canHover()) open(false); });
  wrap.addEventListener("mouseleave", () => { if (state.open && !state.pinned) state.timer = setTimeout(close, 200); });
  btn.addEventListener("focus", () => {
    let keyboard = false;
    try { keyboard = btn.matches(":focus-visible"); } catch (ignored) { keyboard = false; }
    if (keyboard) open(false);
  });
  wrap.addEventListener("focusout", (ev) => {
    if (state.open && !state.pinned && !(ev.relatedTarget && wrap.contains(ev.relatedTarget))) close();
  });
  wrap.hmClose = close; // for the tests
  return wrap;
}

export function hmBadge(label, tone = "info", opts = {}) {
  const span = document.createElement("span");
  const known = HM_BADGE_TONES.includes(tone) ? tone : "info";
  span.className = `badge badge-${known}`;
  span.textContent = label;
  if (opts.title) span.title = opts.title;
  return span;
}

function uxReadDetails() {
  const store = uxStorage();
  if (!store) return {};
  try {
    const parsed = JSON.parse(store.getItem(HM_DETAILS_KEY) || "{}");
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (ignored) { return {}; }
}

export function hmDetails(summary, body, opts = {}) {
  const details = document.createElement("details");
  details.className = "ux-details";
  const key = `${opts.view || ""}.${opts.id || (typeof summary === "string" ? summary : "")}`;
  const remembered = uxReadDetails()[key];
  if (remembered === true || (remembered === undefined && opts.open)) details.open = true;
  const head = document.createElement("summary");
  if (summary && typeof summary === "object") head.appendChild(summary); else head.textContent = String(summary);
  details.appendChild(head);
  const inner = document.createElement("div");
  inner.className = "ux-details-body";
  const list = Array.isArray(body) ? body : [body];
  for (const node of list) {
    if (!node) continue;
    if (typeof node === "object") { inner.appendChild(node); continue; }
    const p = document.createElement("p");
    p.textContent = String(node);
    inner.appendChild(p);
  }
  details.appendChild(inner);
  details.addEventListener("toggle", () => {
    const store = uxStorage();
    if (!store) return;
    try {
      const all = uxReadDetails();
      all[key] = details.open;
      store.setItem(HM_DETAILS_KEY, JSON.stringify(all));
    } catch (ignored) { /* storage full or blocked: the state is just not kept */ }
  });
  return details;
}
