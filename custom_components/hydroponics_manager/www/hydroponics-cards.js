/* Hydroponics Manager dashboard cards and dashboard strategy (stage DB). ES module, no external requests.
 *
 * Loaded on every Home Assistant page through add_extra_js_url (ha/panel.py), so the cards appear in the card picker and the
 * strategy `custom:hydroponics` works without a manual Lovelace resource. The drawing code is the one of the panel
 * (hydroponics-shared.js, same cache-buster). The cards only READ: every service call goes through `read()` below, which
 * refuses anything that is not on READ_SERVICES (a test greps this file). Nothing is switched, nothing is stored.
 */

const HM = await import(`./hydroponics-shared.js${new URL(import.meta.url).search}`);
const {
  HM_TEXT, HM_TECH_CSS, HM_SPARK_CSS, TECH_NARROW_PX, hmRenderScene, hmDefaultRotation, hmTechLane, hmSparkline, hmSvg, hmFinite,
} = HM;

const DOMAIN = "hydroponics_manager";
const THEME_KEY = "hydroponics_manager.theme"; // the panel's own look (light, dark), kept per browser
const USE_HA_KEY = "hydroponics_manager.use_ha_theme"; // "0" = the panel uses its own look, else the Home Assistant theme
const THEMES = ["light", "dark", "ha"];
const PANEL_PATH = "/hydroponics-manager";
const REFRESH_MS = 300000; // a card loads again after five minutes (a failed load too, never faster)

// The only services the cards call. All of them read.
const READ_SERVICES = new Set([
  "overview", "upcoming_tasks", "due_reminders", "climate_risks", "list_inventory",
  "greenhouse_scene", "sky_state", "technology_schematic", "supply_breakdown", "list_library",
]);

const CARD_TEXT = {
  en: {
    card_today: "Hydroponics: to do today",
    card_scene: "Hydroponics: 3D view",
    card_schematic: "Hydroponics: technology schematic",
    card_supply: "Hydroponics: supply per crop and month",
    today_title: "To do today",
    today_due: "Due",
    today_next: "Next",
    today_warnings: "Warnings",
    today_none: "Nothing is due today.",
    today_no_warnings: "No warnings.",
    today_since: "due since",
    today_alarm: "Circuit in alarm",
    today_escalation: "escalation",
    today_nutrient: "Nutrient solution: {crop} probably does not tolerate the solution of {circuit} ({element} {percent} % outside the target range)",
    today_nutrient_other: "Nutrient solution: a warning for {circuit}; details are in the panel",
    today_ov_title: "Status",
    today_ov_spots: "Spots",
    today_ov_occupied: "Occupied slots",
    today_ov_kept_free: "{n} more kept free for growth",
    today_ov_self: "Self-sufficiency this year",
    today_ov_not_computed: "not computed",
    today_ov_circuit: "Circuit {name}",
    today_ov_ok: "ok",
    today_ov_unknown: "unknown",
    today_ov_alarm: "alarm",
    today_ov_no_circuits: "No circuits yet.",
    scene_title: "3D view",
    scene_hint: "Tap the picture to open the panel.",
    scene_left: "Turn left",
    scene_right: "Turn right",
    schematic_title: "Technology schematic",
    supply_title: "Supply per crop and month",
    supply_forecast: "Forecast",
    supply_actual: "Actual",
    supply_by_month: "Covered per month",
    supply_by_target: "Covered per crop",
    supply_none: "No supply data yet (household, demand and plantings are needed).",
    open_panel: "Open the panel",
    loading: "Loading ...",
    failed: "Could not be loaded",
    no_greenhouse: "No greenhouse found. Set one up in the Hydroponics panel first.",
    pick_greenhouse: "There are several greenhouses: set entry_id in the card configuration.",
    unknown_entry: "This greenhouse is not available (entry_id).",
  },
  de: {
    card_today: "Hydroponik: heute zu tun",
    card_scene: "Hydroponik: 3D-Ansicht",
    card_schematic: "Hydroponik: Technik-Schema",
    card_supply: "Hydroponik: Versorgung je Kultur und Monat",
    today_title: "Heute zu tun",
    today_due: "Fällig",
    today_next: "Als Nächstes",
    today_warnings: "Warnungen",
    today_none: "Heute ist nichts fällig.",
    today_no_warnings: "Keine Warnungen.",
    today_since: "fällig seit",
    today_alarm: "Kreislauf im Alarm",
    today_escalation: "Eskalation",
    today_nutrient: "Nährlösung: {crop} verträgt die Lösung von {circuit} wahrscheinlich nicht ({element} {percent} % außerhalb des Zielbereichs)",
    today_nutrient_other: "Nährlösung: eine Warnung für {circuit}; Einzelheiten stehen im Panel",
    today_ov_title: "Stand",
    today_ov_spots: "Spots",
    today_ov_occupied: "Belegte Slots",
    today_ov_kept_free: "{n} weitere für das Wachstum frei gehalten",
    today_ov_self: "Autarkiegrad in diesem Jahr",
    today_ov_not_computed: "nicht berechnet",
    today_ov_circuit: "Kreislauf {name}",
    today_ov_ok: "in Ordnung",
    today_ov_unknown: "unbekannt",
    today_ov_alarm: "Alarm",
    today_ov_no_circuits: "Noch keine Kreisläufe.",
    scene_title: "3D-Ansicht",
    scene_hint: "Tippe auf die Grafik, um das Panel zu öffnen.",
    scene_left: "Nach links drehen",
    scene_right: "Nach rechts drehen",
    schematic_title: "Technik-Schema",
    supply_title: "Versorgung je Kultur und Monat",
    supply_forecast: "Prognose",
    supply_actual: "Tatsächlich",
    supply_by_month: "Gedeckt je Monat",
    supply_by_target: "Gedeckt je Kultur",
    supply_none: "Noch keine Versorgungsdaten (Haushalt, Bedarf und Pflanzungen werden gebraucht).",
    open_panel: "Panel öffnen",
    loading: "Lädt ...",
    failed: "Konnte nicht geladen werden",
    no_greenhouse: "Kein Gewächshaus gefunden. Lege zuerst im Hydroponik-Panel eines an.",
    pick_greenhouse: "Es gibt mehrere Gewächshäuser: Setze entry_id in der Kartenkonfiguration.",
    unknown_entry: "Dieses Gewächshaus ist nicht verfügbar (entry_id).",
  },
};

function textsFor(hass) {
  const raw = (hass && (hass.language || (hass.locale && hass.locale.language))) || "en";
  const base = String(raw).toLowerCase().split("-")[0];
  const lang = Object.prototype.hasOwnProperty.call(CARD_TEXT, base) ? base : "en";
  return { lang, t: { ...HM_TEXT[lang], ...CARD_TEXT[lang] } };
}

// Greenhouse config entries found through the states of their sensors: [{ id, name }] (the rule of the panel).
export function hmGreenhouses(hass) {
  const found = new Map();
  for (const [entityId, state] of Object.entries((hass && hass.states) || {})) {
    const a = state.attributes || {};
    if (a.entry_type !== "greenhouse" || !a.entry_id || found.has(a.entry_id)) continue;
    const entity = hass.entities && hass.entities[entityId];
    const device = entity && entity.device_id && hass.devices && hass.devices[entity.device_id];
    found.set(a.entry_id, { id: a.entry_id, name: (device && (device.name_by_user || device.name)) || a.friendly_name || a.entry_id });
  }
  return [...found.values()];
}

// Look: the card's own `theme` (light, dark, ha), else the panel's setting of this browser, else Home Assistant's own.
function themeOf(config) {
  if (config && THEMES.includes(config.theme)) return config.theme;
  try {
    if (window.localStorage.getItem(USE_HA_KEY) === "0") {
      const stored = window.localStorage.getItem(THEME_KEY);
      return stored === "dark" ? "dark" : "light";
    }
  } catch (ignored) {
    // storage blocked: Home Assistant's own colours
  }
  return "ha";
}

function lookOf(theme, hass) {
  if (theme === "dark") return "dark";
  return theme === "ha" && hass && hass.themes && hass.themes.darkMode ? "dark" : "light";
}

function themeCss(theme) {
  if (theme === "light") {
    return `:host { --hm-accent: #14b8a6; --hm-accent-strong: #0f766e; --card-background-color: #ffffff; --ha-card-background: #ffffff;
      --primary-text-color: #0f2a3a; --secondary-text-color: #4a6272; --divider-color: rgba(15, 42, 58, 0.12);
      --error-color: #c2412d; --warning-color: #d97706; color-scheme: light; }`;
  }
  if (theme === "dark") {
    return `:host { --hm-accent: #14b8a6; --hm-accent-strong: #0f766e; --card-background-color: #112d3c; --ha-card-background: #112d3c;
      --primary-text-color: #e6f4f1; --secondary-text-color: #9fb8c2; --divider-color: rgba(159, 214, 214, 0.18);
      --error-color: #ff8a75; --warning-color: #fbbf24; color-scheme: dark; }`;
  }
  return ":host { --hm-accent: #2e9e5b; --hm-accent-strong: #23804a; }";
}

const CARD_CSS = `
  :host { display: block; }
  ha-card { display: block; box-sizing: border-box; padding: 16px; color: var(--primary-text-color);
    background: var(--ha-card-background, var(--card-background-color, #fff)); border-radius: var(--ha-card-border-radius, 12px); }
  h2 { margin: 0 0 8px; font-size: 1.25em; font-weight: 500; }
  h3 { margin: 12px 0 4px; font-size: 1em; font-weight: 500; }
  p { margin: 4px 0; }
  ul { list-style: none; margin: 4px 0; padding: 0; }
  li { margin: 3px 0; }
  .muted { color: var(--secondary-text-color); }
  .bad { color: var(--error-color, #db4437); }
  button { font: inherit; color: #fff; background: var(--hm-accent-strong, #23804a); border: 0; border-radius: 8px; padding: 6px 12px; min-height: 36px; cursor: pointer; }
  button.plain { color: var(--primary-text-color); background: transparent; border: 1px solid var(--divider-color); min-width: 44px; }
  button:focus-visible { outline: 2px solid var(--hm-accent); outline-offset: 2px; }
  .row { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-top: 10px; }
  .scene-box { border-radius: 14px; overflow: hidden; cursor: pointer; }
  .scene-box:focus-visible { outline: 2px solid var(--hm-accent); outline-offset: 2px; }
  .scene-box svg { display: block; width: 100%; height: auto; max-height: 320px; }
  table { border-collapse: collapse; width: 100%; font-size: 0.95em; }
  th, td { text-align: left; padding: 3px 8px 3px 0; border-bottom: 1px solid var(--divider-color); }
  td.num, th.num { text-align: right; }
  .scroll { overflow-x: auto; }
  .months { display: grid; grid-template-columns: repeat(12, minmax(0, 1fr)); gap: 2px; font-size: 0.8em; text-align: center; }
  .months .m { color: var(--secondary-text-color); }
  .tech-lane { margin-bottom: 8px; }
  .dot { display: inline-block; width: 0.7em; height: 0.7em; border-radius: 50%; margin-right: 6px; vertical-align: baseline; }
  .dot.ok { background: var(--success-color, #2e9e5b); }
  .dot.unknown { background: transparent; border: 1px solid var(--secondary-text-color); box-sizing: border-box; }
  .dot.alarm { background: var(--error-color, #db4437); }
`;

function navigate(path) {
  history.pushState(null, "", path);
  window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
}

function node(tag, className, text) {
  const n = document.createElement(tag);
  if (className) n.className = className;
  if (text !== undefined && text !== null) n.textContent = text;
  return n;
}

function pct(x, lang) {
  if (typeof x !== "number" || !Number.isFinite(x)) return "-";
  return `${x.toLocaleString(lang, { maximumFractionDigits: Math.abs(x) < 10 && x !== 0 ? 1 : 0, useGrouping: false })} %`;
}

function kg(x, lang) {
  if (typeof x !== "number" || !Number.isFinite(x)) return "-";
  return x.toLocaleString(lang, { maximumFractionDigits: 2, useGrouping: false });
}

// Element symbols of the nutrient quantities (the same in every language).
const ELEMENTS = {
  ph: "pH", ec: "EC", nutrient_n: "N", nutrient_no3_n: "NO3-N", nutrient_nh4_n: "NH4-N", nutrient_p: "P", nutrient_k: "K", nutrient_ca: "Ca",
  nutrient_mg: "Mg", nutrient_s: "S", nutrient_fe: "Fe", nutrient_mn: "Mn", nutrient_zn: "Zn", nutrient_b: "B", nutrient_cu: "Cu", nutrient_mo: "Mo",
  nutrient_na: "Na", nutrient_cl: "Cl",
};

// Display name of a crop id (stage L10N): the German common name in the German view, else the library's name (the rule of the panel);
// a crop the library does not know is shown by the name inside its id ("crop:cucumis_sativus" -> "Cucumis sativus"), never as the raw id.
function cropName(inv, cropId, lang) {
  for (const group of (inv && inv.library) || []) {
    for (const c of group.crops || []) {
      if (c.id !== cropId) continue;
      const de = lang === "de" && Array.isArray(c.common_names_de) && c.common_names_de.length ? c.common_names_de[0] : "";
      return de || c.name;
    }
  }
  const plain = String(cropId).replace(/^crop:/, "").replace(/_/g, " ");
  return plain ? plain.charAt(0).toUpperCase() + plain.slice(1) : "-";
}

// Readable name of a stock id from `list_inventory` (plantings by their crop), or the id itself.
function nameFrom(inv, id, lang) {
  if (id === null || id === undefined || id === "") return "-";
  if (!inv) return String(id);
  for (const key of ["circuits", "spots", "light_zones", "grow_lights", "fertilizers", "reminders", "tanks", "valves", "recipes", "supply_targets", "demands"]) {
    const found = (inv[key] || []).find((x) => x.id === id);
    if (found && found.name) return found.name;
  }
  const planting = (inv.plantings || []).find((x) => x.id === id);
  if (planting) {
    const crop = planting.crop_id ? cropName(inv, planting.crop_id, lang) : String(planting.crop || id);
    return planting.variety ? `${crop} (${planting.variety})` : crop;
  }
  if (String(id).startsWith("crop:")) return cropName(inv, id, lang);
  return String(id);
}

class HydroponicsCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = null;
    this._hass = null;
    this._data = null; // { ok } or { error }
    this._entry = null;
    this._busy = false;
    this._loadedAt = 0;
    this._width = 0;
  }

  setConfig(config) {
    if (!config || typeof config !== "object") throw new Error("Invalid configuration");
    this._config = { ...config };
    this._entry = null;
    this._data = null;
    this._loadedAt = 0;
    this._rendered = false;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    const id = this._resolve();
    if (id !== this._entry) {
      this._entry = id;
      this._data = null;
      this._loadedAt = 0;
      this._rendered = false;
    }
    if (id && !this._busy && Date.now() - this._loadedAt > REFRESH_MS) this._load();
    else this._live();
    if (!this._rendered) this._render(); // later renders follow a finished load, not every state change
  }

  get hass() {
    return this._hass;
  }

  getCardSize() {
    return this._size || 4;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6, rows: "auto" };
  }

  connectedCallback() {
    // hass set before the (top-level-await delayed) define is a plain own property hiding the setter: move it through
    if (Object.prototype.hasOwnProperty.call(this, "hass")) {
      const value = this.hass;
      delete this.hass;
      this.hass = value;
    }
    if (typeof ResizeObserver === "function" && !this._observer) {
      this._observer = new ResizeObserver(() => {
        const w = this.clientWidth || 0;
        if (Math.abs(w - this._width) > 24 && this._data && this._data.ok) this._render();
      });
      this._observer.observe(this);
    }
  }

  disconnectedCallback() {
    if (this._observer) { this._observer.disconnect(); this._observer = null; }
    if (this._redraw) { clearTimeout(this._redraw); this._redraw = null; }
  }

  // The configured greenhouse, or the only one; null when there is none, several, or the configured one is gone.
  _resolve() {
    const list = hmGreenhouses(this._hass);
    const wanted = this._config && this._config.entry_id;
    if (wanted) return list.some((e) => e.id === wanted) ? wanted : null;
    return list.length === 1 ? list[0].id : null;
  }

  // The only way to call a service: reads only.
  async _read(service, data) {
    if (!READ_SERVICES.has(service)) throw new Error(`not a read service: ${service}`);
    const reply = await this._hass.callWS({ type: "call_service", domain: DOMAIN, service, service_data: data, return_response: true });
    return reply ? reply.response : undefined;
  }

  // `list_inventory` with the crop library merged in as `library` (as the panel does), so crops are named, not shown by id.
  async _inventory(id) {
    const [inv, lib] = await Promise.all([this._read("list_inventory", { entry_id: id }), this._read("list_library", {}).catch(() => null)]);
    return inv ? { ...inv, library: (lib && lib.groups) || [] } : inv;
  }

  async _load() {
    const id = this._entry;
    this._busy = true;
    try {
      const ok = await this._fetch(id);
      if (id === this._entry) this._data = { ok };
    } catch (err) {
      if (id === this._entry) this._data = { error: (err && err.message) || String(err) };
    }
    this._busy = false;
    this._loadedAt = Date.now();
    this._render();
  }

  _live() {
    // overridden by the scene card (live lamps)
  }

  _message(text, bad) {
    return node("p", bad ? "bad" : "muted", text);
  }

  _render() {
    const root = this.shadowRoot;
    const theme = themeOf(this._config);
    const { lang, t } = textsFor(this._hass);
    this._lang = lang;
    this._t = t;
    this._theme = theme;
    this._rendered = true;
    root.replaceChildren();
    const style = node("style", null, `${themeCss(theme)}\n${CARD_CSS}\n${HM_TECH_CSS}\n${HM_SPARK_CSS}`);
    const card = document.createElement("ha-card");
    root.append(style, card);
    this._width = this.clientWidth || 0;
    card.appendChild(node("h2", null, this._title(t)));
    if (!this._hass) { card.appendChild(this._message(t.loading)); return; }
    const list = hmGreenhouses(this._hass);
    if (!this._entry) {
      const wanted = this._config && this._config.entry_id;
      card.appendChild(this._message(wanted ? t.unknown_entry : list.length ? t.pick_greenhouse : t.no_greenhouse, true));
      return;
    }
    if (!this._data) { card.appendChild(this._message(t.loading)); return; }
    if (this._data.error) { card.appendChild(this._message(`${t.failed}: ${this._data.error}`, true)); return; }
    this._body(card, this._data.ok, t, lang);
  }

  _openButton(card, t) {
    const row = node("div", "row");
    const open = node("button", null, t.open_panel);
    open.type = "button";
    open.addEventListener("click", () => navigate(PANEL_PATH));
    row.appendChild(open);
    card.appendChild(row);
  }
}

// ---- to do today and warnings -------------------------------------------------------------------------------------------
class HydroponicsTodayCard extends HydroponicsCard {
  _title(t) {
    return (this._config && this._config.title) || t.today_title;
  }

  async _fetch(id) {
    const args = { entry_id: id };
    const [tasks, due, overview, risks, inventory] = await Promise.allSettled([
      this._read("upcoming_tasks", { ...args, limit: 10 }), this._read("due_reminders", args), this._read("overview", args),
      this._read("climate_risks", args), this._inventory(id),
    ]);
    const val = (r) => (r.status === "fulfilled" ? r.value : null);
    if (tasks.status === "rejected" && due.status === "rejected" && overview.status === "rejected") throw tasks.reason;
    return { tasks: val(tasks), due: val(due), overview: val(overview), risks: val(risks), inv: val(inventory) };
  }

  // Stage C1: the status of the greenhouse from `overview` (spots, occupied slots, self-sufficiency of the year and the light of
  // every circuit: ok, unknown or alarm). A value the overview does not have is "not computed", never 0. Hidden with
  // `show_overview: false` in the card configuration.
  _overview(card, ov, t, lang, inv) {
    card.appendChild(node("h3", null, t.today_ov_title));
    if (!ov) { card.appendChild(node("p", "muted", t.unknown_result)); return; }
    const count = (x) => (typeof x === "number" && Number.isFinite(x) ? String(x) : t.today_ov_not_computed);
    const free = typeof ov.kept_free_slot_count === "number" && ov.kept_free_slot_count > 0 ? ` (${t.today_ov_kept_free.replace("{n}", String(ov.kept_free_slot_count))})` : "";
    card.appendChild(node("p", null, `${t.today_ov_spots}: ${count(ov.spot_count)} · ${t.today_ov_occupied}: ${count(ov.occupied_slot_count)}${free}`));
    const self = typeof ov.self_sufficiency === "number" && Number.isFinite(ov.self_sufficiency) ? pct(ov.self_sufficiency, lang) : t.today_ov_not_computed;
    card.appendChild(node("p", null, `${t.today_ov_self}: ${self}`));
    const circuits = Array.isArray(ov.circuits) ? ov.circuits : [];
    const list = node("ul");
    for (const c of circuits) {
      const state = ["ok", "unknown", "alarm"].includes(c.state) ? c.state : "unknown";
      const item = node("li", state === "alarm" ? "bad" : state === "unknown" ? "muted" : null);
      item.appendChild(node("span", `dot ${state}`));
      item.appendChild(document.createTextNode(`${t.today_ov_circuit.replace("{name}", nameFrom(inv, c.circuit_id, lang))}: ${t[`today_ov_${state}`]}`));
      list.appendChild(item);
    }
    if (!circuits.length) list.appendChild(node("li", "muted", t.today_ov_no_circuits));
    card.appendChild(list);
  }

  _body(card, d, t, lang) {
    this._size = 4;
    const inv = d.inv;
    const now = Date.now();
    if (!(this._config && this._config.show_overview === false)) {
      this._size = 6;
      this._overview(card, d.overview && d.overview.value && typeof d.overview.value === "object" ? d.overview.value : null, t, lang, inv);
    }
    const endOfToday = new Date();
    endOfToday.setHours(23, 59, 59, 999);
    const day = (iso) => {
      const when = new Date(iso);
      return Number.isNaN(when.getTime()) ? "-" : when.toLocaleDateString(lang);
    };
    const tasks = d.tasks && Array.isArray(d.tasks.value) ? d.tasks.value : [];
    const dueNow = tasks.filter((x) => new Date(x.due).getTime() <= endOfToday.getTime());
    const later = tasks.filter((x) => new Date(x.due).getTime() > endOfToday.getTime()).slice(0, 5);
    const reminders = d.due && Array.isArray(d.due.value) ? d.due.value : [];

    card.appendChild(node("h3", null, t.today_due));
    const list = node("ul");
    for (const r of reminders) {
      const text = `${nameFrom(inv, r.reminder_id, lang)}: ${t.today_since} ${day(r.due_since)}${r.escalation_level > 0 ? `, ${t.today_escalation} ${r.escalation_level}` : ""}`;
      list.appendChild(node("li", r.escalation_level > 0 ? "bad" : null, text));
    }
    for (const x of dueNow) {
      const label = t[`task_${x.title_key}`] || x.title_key;
      list.appendChild(node("li", new Date(x.due).getTime() < now ? "bad" : null, `${day(x.due)}: ${label} (${nameFrom(inv, x.subject_id, lang)})`));
    }
    if (!reminders.length && !dueNow.length) list.appendChild(node("li", "muted", d.tasks || d.due ? t.today_none : t.unknown_result));
    card.appendChild(list);

    card.appendChild(node("h3", null, t.today_warnings));
    const warn = node("ul");
    const ov = d.overview && d.overview.value && typeof d.overview.value === "object" ? d.overview.value : null;
    let count = 0;
    if (ov) {
      for (const c of Array.isArray(ov.circuits) ? ov.circuits : []) {
        if (c.state === "alarm") { warn.appendChild(node("li", "bad", `${t.today_alarm}: ${nameFrom(inv, c.circuit_id, lang)}`)); count++; }
      }
      for (const w of Array.isArray(ov.surplus_warnings) ? ov.surplus_warnings : []) {
        const target = String(w).replace(/^oversupply:/, "");
        warn.appendChild(node("li", null, `${t.dash_oversupply}: ${target.startsWith("crop:") || (inv && nameFrom(inv, target, lang) !== target) ? nameFrom(inv, target, lang) : target}`)); count++;
      }
      // the warnings of the nutrient solution (a crop that probably does not tolerate the solution of its circuit), short and in the card's language
      for (const w of Array.isArray(ov.nutrient_warnings_keys) ? ov.nutrient_warnings_keys : []) {
        const p = (w && w.params) || {};
        const circuit = p.circuit ? nameFrom(inv, p.circuit, lang) : "-";
        const text = w && w.key === "nutrient_compromise.not_tolerated"
          ? t.today_nutrient.replace("{crop}", cropName(inv, p.crop_id, lang)).replace("{circuit}", circuit).replace("{element}", ELEMENTS[p.element] || String(p.element)).replace("{percent}", kg(Number(p.percent), lang))
          : t.today_nutrient_other.replace("{circuit}", circuit);
        warn.appendChild(node("li", "bad", text)); count++;
      }
    }
    const rows = d.risks && Array.isArray(d.risks.value) ? d.risks.value : [];
    for (const x of rows.slice(0, 4)) {
      const template = t.cl_risk[x.kind];
      if (!template) continue;
      const crop = ((inv && inv.plantings) || []).find((p) => p.crop_id === x.crop_id);
      const name = x.planting_name || (crop && crop.crop_id ? cropName(inv, crop.crop_id, lang) : cropName(inv, x.crop_id, lang));
      const dayText = new Date(x.day).toLocaleDateString(lang, { weekday: "short", day: "numeric", month: "numeric" });
      let text = template.replace("{day}", dayText).replace("{name}", name).replace("{in}", kg(x.inside_c, lang)).replace("{thr}", kg(x.threshold_c, lang));
      if (x.days > 1) text += ` ${t.cl_risk_more.replace("{n}", String(x.days - 1))}`;
      warn.appendChild(node("li", x.kind === "growth_stops" || x.kind === "frost_unchecked" ? "muted" : "bad", text)); count++;
    }
    if (!count) warn.appendChild(node("li", "muted", ov ? t.today_no_warnings : t.unknown_result));
    card.appendChild(warn);

    if (later.length) {
      card.appendChild(node("h3", null, t.today_next));
      const next = node("ul");
      for (const x of later) next.appendChild(node("li", null, `${day(x.due)}: ${t[`task_${x.title_key}`] || x.title_key} (${nameFrom(inv, x.subject_id, lang)})`));
      card.appendChild(next);
    }
    this._openButton(card, t);
  }
}

// ---- 3D view (read-only; a tap opens the panel) ------------------------------------------------------------------------------
class HydroponicsSceneCard extends HydroponicsCard {
  _title(t) {
    return (this._config && this._config.title) || t.scene_title;
  }

  async _fetch(id) {
    const scene = await this._read("greenhouse_scene", { entry_id: id });
    let sky = null;
    try {
      sky = await this._read("sky_state", { entry_id: id });
    } catch (ignored) {
      sky = null; // the picture is drawn without sky, as in the panel
    }
    const value = scene && scene.value && typeof scene.value === "object" ? scene.value : null;
    const raw = (sky && sky.options) || (scene && scene.options) || {};
    const options = {};
    for (const [key, o] of Object.entries(raw)) options[key] = o && typeof o.value === "string" ? o.value : Boolean(o && o.value); // the same switches as the panel
    return { scene: value, sky, options };
  }

  _stateOf(id) {
    const s = id && this._hass && this._hass.states ? this._hass.states[id] : null;
    if (!s) return null;
    const a = s.attributes || {};
    return [s.state, a.brightness, a.rgb_color, a.hs_color, a.color_temp_kelvin, a.color_temp];
  }

  _signature(scene) {
    return JSON.stringify(((scene && scene.lights) || []).map((l) => [this._stateOf(l.entity_id), this._stateOf(l.dim_entity_id)]));
  }

  // Live lamps: a changed lamp state redraws, at most twice a second.
  _live() {
    const ok = this._data && this._data.ok;
    if (!ok || !ok.scene || this._sig === undefined || this._redraw) return;
    if (this._signature(ok.scene) !== this._sig) this._redraw = setTimeout(() => { this._redraw = null; this._render(); }, 500);
  }

  _turn(step) {
    const ok = this._data && this._data.ok;
    const now = this._rot === undefined || this._rot === null ? hmDefaultRotation(ok.scene, ok.sky) : this._rot;
    this._rot = (now + step + 4) % 4;
    this._render();
  }

  _body(card, d, t, lang) {
    this._size = 5;
    if (!d.scene) { card.appendChild(this._message(t.unknown_result)); return; }
    this._sig = this._signature(d.scene);
    const width = Math.max(240, Math.min((this.clientWidth || 480) - 32, 520));
    const rotation = this._rot === undefined || this._rot === null ? hmDefaultRotation(d.scene, d.sky) : this._rot;
    const open = () => navigate(PANEL_PATH);
    const drawn = hmRenderScene({
      scene: d.scene, sky: d.sky, options: d.options, states: (this._hass && this._hass.states) || {}, t, lang, look: lookOf(this._theme, this._hass),
      rotation, spotId: null, slotId: null, widthPx: width, heightPx: 280, compact: true, onSpot: open, onSlot: open,
    });
    const box = node("div", "scene-box");
    box.setAttribute("role", "button");
    box.tabIndex = 0;
    box.setAttribute("aria-label", `${drawn.label}. ${t.scene_hint}`);
    box.appendChild(drawn.svg);
    box.addEventListener("click", open);
    box.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") { event.preventDefault(); open(); }
    });
    card.appendChild(box);
    card.appendChild(node("p", "muted", `${drawn.compassKnown ? t.sc_view_from.replace("{dir}", drawn.viewFrom) : t.sc_orientation_unknown}. ${t.scene_hint}`));
    const row = node("div", "row");
    for (const [label, step, glyph] of [[t.scene_left, -1, "⟲"], [t.scene_right, 1, "⟳"]]) {
      const b = node("button", "plain", glyph);
      b.type = "button";
      b.title = label;
      b.setAttribute("aria-label", label);
      b.addEventListener("click", () => this._turn(step));
      row.appendChild(b);
    }
    const panel = node("button", null, t.open_panel);
    panel.type = "button";
    panel.addEventListener("click", open);
    row.appendChild(panel);
    card.appendChild(row);
  }
}

// ---- technology schematic -------------------------------------------------------------------------------------------------
class HydroponicsSchematicCard extends HydroponicsCard {
  _title(t) {
    return (this._config && this._config.title) || t.schematic_title;
  }

  async _fetch(id) {
    return this._read("technology_schematic", { entry_id: id });
  }

  _body(card, result, t, lang) {
    this._size = 6;
    if (!result || !Array.isArray(result.lanes)) { card.appendChild(this._message(t.unknown_result)); return; }
    if (!result.lanes.length) { card.appendChild(this._message(t.tech_none)); return; }
    const legend = node("p", "muted");
    for (const [cls, text] of [["f-flowing", t.tech_legend_flowing], ["f-idle", t.tech_legend_idle], ["f-unknown", t.tech_legend_unknown]]) {
      const sw = hmSvg("svg", { viewBox: "0 0 28 8", width: 28, height: 8, "aria-hidden": "true" });
      hmSvg("path", { d: "M 1 4 L 27 4", class: `te te-water ${cls}` }, sw);
      const item = node("span");
      item.append(sw, document.createTextNode(` ${text}   `));
      legend.appendChild(item);
    }
    card.appendChild(legend);
    const narrow = (this.clientWidth || 1000) < TECH_NARROW_PX;
    const labels = {
      kinds: t.tech_kinds, quantities: t.tech_quantities, states: t.tech_states, reasons: t.tech_reasons,
      unassigned: t.tech_unassigned, valve_open: t.tech_valve_open, valve_closed: t.tech_valve_closed,
    };
    for (const lane of result.lanes) {
      const template = lane.kind === "circuit" ? t.tech_lane_circuit : lane.kind === "heat" ? t.tech_lane_heat : null;
      const prefix = template ? template.replace("{name}", "").trim().toLowerCase() : "";
      const name = !template ? t.tech_lane_unplaced : (lane.name || "").toLowerCase().startsWith(prefix) ? lane.name : template.replace("{name}", lane.name || "");
      const wrap = node("div", "tech-lane");
      wrap.appendChild(node("h3", null, name));
      const holder = node("div", "scroll");
      holder.appendChild(hmTechLane(result, lane, labels, { narrow, lang, aria: name, pick: () => navigate(PANEL_PATH) }));
      wrap.appendChild(holder);
      card.appendChild(wrap);
    }
    if (result.counts && result.counts.unassigned) card.appendChild(node("p", "muted", t.tech_counts.replace("{n}", String(result.counts.unassigned))));
    this._openButton(card, t);
  }
}

// ---- supply per crop and month ---------------------------------------------------------------------------------------------
class HydroponicsSupplyCard extends HydroponicsCard {
  _title(t) {
    return (this._config && this._config.title) || t.supply_title;
  }

  async _fetch(id) {
    const basis = this._config && this._config.basis === "actual" ? "actual" : "forecast";
    const year = this._config && Number.isInteger(this._config.year) ? this._config.year : new Date().getFullYear();
    const [breakdown, inventory] = await Promise.allSettled([this._read("supply_breakdown", { entry_id: id, year, basis }), this._inventory(id)]);
    if (breakdown.status === "rejected") throw breakdown.reason;
    return { breakdown: breakdown.value, inv: inventory.status === "fulfilled" ? inventory.value : null, basis, year };
  }

  _targetName(t, key, inv) {
    const [kind, ...rest] = String(key).split(":");
    const id = rest.join(":");
    // the key is "crop:" + the crop id, and a crop id itself starts with "crop:" ("crop:crop:cucumis_sativus")
    if (kind === "crop") return cropName(inv, id.startsWith("crop:") ? id : `crop:${id}`, this._lang);
    return id ? (t.lib_groups && t.lib_groups[id]) || id : t.sb_no_category;
  }

  _body(card, d, t, lang) {
    this._size = 5;
    const v = d.breakdown && d.breakdown.value && typeof d.breakdown.value === "object" ? d.breakdown.value : null;
    if (!v) { card.appendChild(this._message(t.unknown_result)); return; }
    const byMonth = Array.isArray(v.by_month) ? v.by_month : [];
    const byTarget = Array.isArray(v.by_target) ? v.by_target : [];
    if (!byMonth.length && !byTarget.length) { card.appendChild(this._message(t.supply_none)); return; }
    card.appendChild(node("p", "muted", `${d.basis === "actual" ? t.supply_actual : t.supply_forecast}, ${d.year}`));

    // covered share per month: a sparkline above the twelve values (a month without demand stays a gap)
    card.appendChild(node("h3", null, t.supply_by_month));
    const values = Array.from({ length: 12 }, (_, i) => {
      const row = byMonth.find((x) => Number(x.key) === i + 1);
      return row && hmFinite(row.percent) ? row.percent : null;
    });
    const known = values.filter((x) => x !== null);
    if (known.length) {
      const label = `${t.supply_by_month}: ${values.map((x, i) => `${(t.months || [])[i]} ${pct(x, lang)}`).join(", ")}`;
      card.appendChild(hmSparkline({ values, min: Math.min(0, ...known), max: Math.max(100, ...known) }, label));
    }
    const grid = node("div", "months");
    values.forEach((x, i) => {
      const cell = node("div");
      cell.append(node("div", "m", (t.months || [])[i] || String(i + 1)), node("div", null, x === null ? "-" : `${Math.round(x)}`));
      grid.appendChild(cell);
    });
    card.appendChild(grid);

    card.appendChild(node("h3", null, t.supply_by_target));
    const holder = node("div", "scroll");
    const table = node("table");
    const head = node("tr");
    [["", ""], [t.eval_demand, "num"], [d.basis === "actual" ? t.sb_harvested : t.sb_expected, "num"], [t.eval_covered, "num"]].forEach(([h, cls]) => head.appendChild(node("th", cls, h)));
    table.appendChild(head);
    for (const x of byTarget) {
      const tr = node("tr");
      tr.append(node("td", null, this._targetName(t, x.key, d.inv)), node("td", "num", kg(x.demand_kg, lang)), node("td", "num", kg(x.harvested_kg, lang)), node("td", "num", pct(x.percent, lang)));
      table.appendChild(tr);
    }
    holder.appendChild(table);
    card.appendChild(holder);
    this._openButton(card, t);
  }
}

// ---- dashboard strategy `custom:hydroponics` -------------------------------------------------------------------------------
// One view per greenhouse, in the order: to do today and warnings, 3D view, technology schematic, supply. The strategy is
// evaluated each time the dashboard loads, so a new greenhouse shows up by itself (its tanks come with the schematic).
export class HydroponicsDashboardStrategy extends HTMLElement {
  static async generate(config, hass) {
    const { t } = textsFor(hass);
    const theme = config && THEMES.includes(config.theme) ? { theme: config.theme } : {};
    const houses = hmGreenhouses(hass);
    if (!houses.length) {
      return { title: "Hydroponics", views: [{ title: "Hydroponics", path: "hydroponics", icon: "mdi:sprout", cards: [{ type: "markdown", content: t.no_greenhouse }] }] };
    }
    const views = houses.map((h) => {
      const base = { entry_id: h.id, ...theme };
      return {
        title: h.name, path: String(h.id).toLowerCase().replace(/[^a-z0-9_-]/g, "-"), icon: "mdi:sprout", type: "sections", max_columns: 2,
        sections: [
          { type: "grid", column_span: 2, cards: [{ type: "custom:hydroponics-today-card", ...base }] },
          { type: "grid", cards: [{ type: "custom:hydroponics-scene-card", ...base }] },
          { type: "grid", cards: [{ type: "custom:hydroponics-schematic-card", ...base }] },
          { type: "grid", column_span: 2, cards: [{ type: "custom:hydroponics-supply-card", ...base }] },
        ],
      };
    });
    return { title: "Hydroponics", views };
  }
}

class HydroponicsDashboardStrategyLegacy extends HydroponicsDashboardStrategy {}

// ---- registration ----------------------------------------------------------------------------------------------------------------
function defineOnce(name, cls) {
  if (!customElements.get(name)) customElements.define(name, cls);
}

function stub(hass) {
  const list = hmGreenhouses(hass);
  return list.length > 1 ? { entry_id: list[0].id } : {};
}

const CARDS = [
  ["hydroponics-today-card", HydroponicsTodayCard, "Hydroponics: to do today", "The status of a greenhouse (spots, occupied slots, self-sufficiency, the light of every circuit), today's tasks, due reminders and warnings. Reads only."],
  ["hydroponics-scene-card", HydroponicsSceneCard, "Hydroponics: 3D view", "The 3D view of the greenhouse with live lamps and sky. A tap opens the panel."],
  ["hydroponics-schematic-card", HydroponicsSchematicCard, "Hydroponics: technology schematic", "Tank, pumps, valves, sensors and heat system as a flow schematic. Reads only."],
  ["hydroponics-supply-card", HydroponicsSupplyCard, "Hydroponics: supply per crop and month", "Self-sufficiency per crop and month from the forecast. Reads only."],
];
for (const [name, cls] of CARDS) {
  cls.getStubConfig = stub;
  defineOnce(name, cls);
}
// a dashboard strategy `custom:hydroponics`: the current tag and the legacy tag of older Home Assistant versions
defineOnce("ll-strategy-dashboard-hydroponics", HydroponicsDashboardStrategy);
defineOnce("ll-strategy-hydroponics", HydroponicsDashboardStrategyLegacy);

window.customCards = window.customCards || [];
for (const [type, , name, description] of CARDS) {
  if (!window.customCards.some((c) => c.type === type)) window.customCards.push({ type, name, description, preview: true });
}
