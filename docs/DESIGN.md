# Design

A unified look that fits hydroponics and stays inside the Home Assistant theme (spec section 6, step 6).

## Principles

- Never override HA theme colours. Light and dark mode come from HA's CSS variables (`--primary-text-color`,
  `--card-background-color`, `--divider-color`, ...).
- One accent for "plants / growing": green, defined once as `--hm-accent` (`#2e9e5b`). It marks headings, active
  state and primary actions. Warnings keep HA's `--warning-color`, errors `--error-color`.
- Text reaches WCAG AA (4.5:1) in the light and the dark theme (stage S-final, W1 final review): white text sits on the
  darker shade `--hm-accent-strong`; accent text (headings, the active menu item) uses `--hm-accent-text`, the accent
  mixed 70 % with the theme's text colour (darker in a light theme, lighter in a dark one); error text is HA's
  `--error-color` mixed 80 % with the text colour; status chips use the text colour. Browsers without `color-mix()` show
  the plain accent and error colour.
- The floating menu button and its menu are fixed to the top of the screen but keep their horizontal place in the panel
  (no `left`), so they sit next to HA's sidebar and never on its menu button (checked in the browser bench's emulation of
  the sidebar, not yet on the live instance).
- Units are written with their symbols (`°C`, `m²`, `µmol/m²/s`, `W/m²/K`); numbers follow the language of the view.
- "Not implemented" is always shown as a labelled notice with the warning colour, never as a normal value.
- Radius follows HA (`--ha-card-border-radius`), exposed as `--hm-radius`.

## Tokens (panel, `www/hydroponics-panel.js`)

| Token | Value | Use |
|---|---|---|
| `--hm-accent` | `#2e9e5b` | base accent: borders, the heading rule, month highlights |
| `--hm-accent-strong` | `#23804a` | background of buttons and the floating menu button (white text, 4.9:1), check boxes |
| `--hm-accent-text` | accent mixed 70 % with `--primary-text-color` | headings (h2), the active menu item |
| `--hm-accent-soft` | 14 % accent | highlights, selected rows, status chips (text in `--primary-text-color`) |
| `--hm-radius` | HA card radius | cards |

Look "light utopia" (owner request 2026-11-02, commit 05ff06f): the panel sets `data-theme` = `ha` (default: the colours of the
active Home Assistant theme), `light` or `dark` (the panel's own design) on its host. Settings > Appearance has the checkbox
"Use the Home Assistant theme" (default on); without the tick the buttons light / dark appear. Kept per browser
(`hydroponics_manager.use_ha_theme` = `0` for the own design, else the HA theme; `hydroponics_manager.theme` holds the own look
(light or dark); since 2026-11-20). It overrides the accent to
`#14b8a6` / `#0f766e` and adds `--hm-grad` (teal to green, buttons, the floating button, "Start here"), `--hm-glow`
(sky to leaf, the heading rule, the current menu item's bar, the start path's progress) and `--hm-shadow` (cards, menu).

## Navigation (stage W2-E, developer decision 106)

The product is a guide: the menu answers "what do I want to do?", in the order of the journey, not "which record type
is stored where". Variants weighed:

| Variant | For a first-time user | For a daily user | Verdict |
|---|---|---|---|
| A: flat list of the 15 views (until W2-C) | no starting point, technical names | finds a view by its name only | replaced |
| B: groups by data area (facility, crops, nutrients, light, heat ...) | mirrors the data model, still no starting point | stable, but "what is due?" needs three views | rejected |
| C: groups by task + a start path (chosen) | "Start here" first, then the group that fits the question | "Today" with a count first; everything else one tap away | chosen |

Menu (the `NAV` constant in `www/hydroponics-panel.js`; labels de/en in `STRINGS`):

| Group | Items (view / section) |
|---|---|
| Start here (only while the start path is open, with "2 of 5") | overview, start path |
| Today (count badge) | Overview · 3D view (stage W3-B) · Steps due today (assistant) · Due reminders (operations) |
| Plan | Planting assistant · Your wishes · Proposal · Planting calendar · Season and climate · Household and demand (evaluation) |
| Grow | Plantings and harvest · Plant and move · Growth space (growth) · Nutrients and tank · Tasks and irrigation · Lighting |
| Set up the facility | Greenhouse · Container types · Spots · Circuits · Light zones and grow lights (facility) · Fertilizers, recipes and tanks (nutrient) · Sensors · Heat system |
| Evaluate | Self-sufficiency · Supply gaps · Yield per crop (evaluation) |
| Crop library | (a group of one is a plain entry) |
| Settings | Appearance · Reminders and notifications · Limits, tank change and lock · 3D view display (settings) · Modules · Demo data (growth) |
| Back to Home Assistant (and the HA sidebar on phones) | |

Rules:

- Every view is reachable; an item may point to a section of a view (its h2), which is scrolled to once the view's loads
  are done (`scroll-margin-top` keeps it below the floating button). A section that does not exist in the current state
  (the proposal while a plan runs) leaves the view at its top. View content is not duplicated.
- Disclosure groups as an accordion: opening a group closes the others; every opening of the menu shows the group of the
  current item. The current item has `aria-current="page"`; the item chosen last stays marked while its view is shown,
  otherwise the view's own item. `<nav aria-label>`, group buttons with `aria-expanded` / `aria-controls`, no ARIA menu
  roles; opening by click or keyboard puts the focus on the current item, arrow keys / Home / End move, Escape closes and
  gives the focus back to the menu button. The menu is 300 px wide (never wider than the screen) and scrolls inside.
- The "today" count = due steps of the planting assistant + due reminders + circuits in alarm (last known answers; a
  reload keeps them). Shown on the menu button (amber `#b45309`, white text 5.0:1) and on the group "Today", and part of
  their accessible names.
- Start path on the overview: 1 greenhouse entry exists · 2 the greenhouse has a spot · 3 the household has a wish · 4 a
  plan is accepted · 5 a step of the plan is confirmed. Ticks come from the stock and `assistant_plan_steps`; not loaded
  yet = "checking", failed = "unknown", never ticked by guess. The first open step is highlighted with its button (HA
  integration page, facility > container types, wishes, proposal, steps). With the demo switched on, step 2 says that its
  containers and spots may be the demo's (inventory rows carry no demo flag). When all five are done the card becomes
  "To do today" (due steps, due reminders, alarms, the way to them) with the start path folded below it. It replaces the
  earlier "first steps" card, the assistant's overview card and the no-greenhouse notice on the overview.
- Look: "Start here" and the next step use `--hm-grad` with white text, the current item `--hm-accent-soft` with a
  `--hm-glow` bar, the progress bar `--hm-glow`; all in the light (default), dark and "ha" looks.

## 3D view (stage W3-B, developer decisions 114-118)

The greenhouse as a stylised picture (SVG, no library; perspective by default, isometric as a setting), menu "Today > 3D view"
plus a small picture on the overview. The tables under "Set up the facility" stay the text alternative.

- **Renderer**: `hmRenderScene(input)` in `www/hydroponics-panel.js`, a module-level function without panel state, so the
  Lovelace cards (W3-D) can reuse it. Input: `scene` (value of `greenhouse_scene`), `sky` (response of `sky_state`),
  `options` (booleans), `states` (`hass.states`), `t` (strings of one language), `look` (`light`/`dark`), `rotation`
  (0..3), `spotId`/`slotId` (detail view), `widthPx`/`heightPx` (screen size, for text sizes), `compact` (preview),
  `onSpot`/`onSlot`. Output: `{ svg, label, notes, counts, viewFrom, lamps, slots, compassKnown }`. Rotation, the open
  container and the chosen slot live in the caller, so a live redraw keeps them.
- **Projection** (stage W3-D2): the scene option `projection` (Settings > "3D view display", service `scene_options`) is
  `perspective` (the default, owner decision 2026-11-03) or `isometric`. Four turns of 90 degrees (buttons, arrow keys, swipe).
  The view text names the nearest of eight compass points ("Blick von Südosten"). The first turn looks towards today's
  highest sun.
  - *Isometric*: 2:1 (camera 30 degrees above the ground) on the plan diagonal; the sun on a dome around the greenhouse (below).
  - *Perspective*: a pinhole camera outside the greenhouse on the viewing axis, `2.6` ground radii from the middle, `1.7` m above
    the floor ("about eye height"), looking at 45 % of the highest point (house or container; in the container's view at its
    middle); focal length so that one metre at the target is as long as in the isometric picture. Developer defaults (`PERSP`
    in the panel file), changeable in code only. Depth sorting is the painter's order (containers by distance from the camera,
    slots within a container by distance); a wall or roof face is "front" when the camera sees its outer side (drawn over the
    containers, as clear glass), else "back". Circles (ground disc, cylinder rings, light pool) are rings of projected
    points, slot markers and the light cone scale with the distance. The picture is fitted to the frame (viewBox of everything
    drawn). The ground beyond the disc runs from the horizon line (the picture of the horizontal direction ahead) down, the sky
    above it; a haze blends sky and ground colour at the horizon.
  - *Sun and moon in perspective* are at infinity: their azimuth and elevation (relative to the compass angle) become a
    direction, projected through the camera; a bright limb of the moon is turned through the same projection. Drawn when the
    point lies inside the picture (its width and, above the content, 45 % of its width; the frame grows as far as the highest thing drawn). Otherwise a marker at the bottom
    edge says where they are: "Sonne hinter dir" (more than about 100 degrees off the viewing direction) or "Sonne außerhalb
    des Bildes" (in front, but out of the picture, e.g. a high summer sun). The sun path is drawn only where its points are
    inside the picture. Night: the grey ring of the sun below the horizon sits on the horizon line.
- **Taps and swipe** (stage W3-D2): nothing in the picture takes pointer events (`pointer-events: none` on the svg root, so
  glass, walls, roof, ground, sky, weather, texts, compass, light glow pass the touch through) except the `.hm-click` groups.
  A container has an invisible hit area (`.hm-hit`, own layer `hits` below all containers, far to near) over its body and its
  label, at least 44 x 44 px; so a visible body or slot always takes the tap before an invisible area; a slot of the container view has a hit circle of up to 22 px, at most half the distance to its nearest
  neighbour (a slot behind an opaque body is not tappable). A mostly horizontal drag of at least 40 px (|dx| at least 1.5 |dy|,
  developer defaults) on the picture turns it by 90 degrees, to the right like the button "turn right" (a turntable);
  `touch-action: pan-y` leaves the vertical page scroll to the browser; the click after a swipe is swallowed, a short tap still
  selects. No swipe on the overview's small picture (it scrolls with the page and opens the view).
- **Orientation**: compass rose on the ground at the front right of the picture (plan circle, N red and bold, letters
  N/O/S/W in German, N/E/S/W in English); without the compass angle "Ausrichtung unbekannt" and no sun or moon in the
  picture (a note says why).
- **Sky**: sun and moon on a dome around the greenhouse (plan direction from the azimuth, height from the elevation),
  behind or in front of the house as seen from the camera; the sun path is solid behind the house, dashed in front. Night:
  the sun is a grey dashed ring on the horizon with "below the horizon". Moon: lit disc with an elliptical terminator
  (semi-axis |2k-1| r), the bright limb turned by the zenith angle of the bright limb through the projection; label
  "zunehmend, 62 %". Sky colours per `sky.phase` and look:

  | Phase | light look (top, horizon) | dark look |
  |---|---|---|
  | day | `#8ccdf4`, `#e1f3fc` | `#2b6c99`, `#5d9cc6` |
  | golden hour | `#f3a76a`, `#fde7bf` | `#9a5129`, `#cf8b55` |
  | blue hour | `#4565b0`, `#a9bde8` | `#1f356f`, `#4a62a0` |
  | nautical twilight | `#283d78`, `#5f74ad` | `#14234f`, `#2b3b6e` |
  | astronomical twilight | `#18234a`, `#36446f` | `#0b1430`, `#1b2650` |
  | night (with a few decorative stars) | `#0d1533`, `#212d52` | `#050a1c`, `#101b3a` |

  Under a dark sky the ground, glass and compass take the dark look's colours; texts in the picture have a halo.
- **Weather** (only with a weather entity and the switch on): clouds (two light ones for partly cloudy, three grey ones),
  rain lines, snow dots, a lightning bolt, fog bands, wind lines; "unknown" draws nothing and says why.
- **Envelope and look** (stage W3-D5, decision 169): every wall and roof face is clear glass whatever its covering (a cool,
  mostly transparent gradient with a little of the sky reflected, an aluminium profile, a soft reflection on the near faces),
  so every container stays visible. The covering is hinted in the outer lower corner of each face (the one farther from the
  middle of the picture), clipped to the face and in its perspective: masonry courses for a solid wall, channel lines for a
  twin-wall sheet, folds for a film, nothing for glass or no material; the line under the picture names each material
  present with a small swatch. Realism without filters: soft contact and cast shadows (sun azimuth, at most 1.5 body
  heights, kept on the floor in the house; without sun or under clouds only straight down and faint), white plastic bodies
  with a lit and a shade side by the light direction (warm low sun, cool shade), paving joints every 0.5 m, a gravel strip,
  a slight perspective haze on far containers, a slight vignette, a leaf rosette on planted slots (75 to 115 % over the
  first 42 days). Drawing defaults in `SCENE_STYLE`; every gradient once per picture; the four-turn probe skips them.
- **Slot states**: colour plus shape, never colour alone; the legend under the picture repeats the shapes with counts.

  | State | light | dark | shape |
  |---|---|---|---|
  | free | white | `#1e293b` | thin ring |
  | planted | `#15803d` | `#22a55a` | filled, with a leaf rosette (stage W3-D5) |
  | waiting for confirmation | `#e8a317` | `#e39b1b` | filled with a white dot |
  | booked | `#2563eb` | `#4f8ef7` | dashed ring |
  | blocked by growth | `#64748b` | `#94a3b8` | filled with a white cross |

  Green, amber and blue were checked with a colour-vision validator (normal-vision and CVD separation pass in the light
  look; the amber of the dark look is a little brighter than the validator's band, the shapes carry the state).
- **Missing sizes**: dashed outlines labelled "Höhe unbekannt" / "Maße unbekannt" (a container's outline follows its slot
  positions; the house's corner posts have a symbolic height that is only a drawing aid); a notice card names what is
  missing and leads to the form.
- **Lamps**: a coloured cone and pool of light over the containers a lamp covers (the floor tinted when it covers the
  greenhouse); off: nothing; unreachable: grey dashed ring and a note. Colour from the lamp entity, else its spectrum.

## Dashboard cards and strategy (stage DB, spike findings 2026-11-04)

Verified against the Home Assistant core source of the local venv (2026.10.4: `components/frontend`, `components/lovelace`)
and the frontend source (`src/panels/lovelace/strategies/get-strategy.ts`, read once from raw.githubusercontent.com). The docs
page on custom cards (developers.home-assistant.io) answered HTTP 522 once and was not asked again; the card contract below is the
long-standing one (`setConfig`, `set hass`, `getCardSize`, `getStubConfig`, `window.customCards`).

| Question | Finding |
|---|---|
| How does a custom integration ship a frontend module? | `homeassistant.components.frontend.add_extra_js_url(hass, url)` puts the URL into the set `DATA_EXTRA_MODULE_URL`; the frontend loads each entry as `<script type="module">` on every page (dashboards, panels, the card picker). `es5=True` would be the legacy script list. No Lovelace resource is needed (a resource is only for modules the user adds by hand). The file is served by the static path the panel already registers (`/hydroponics_manager_static`, `ha/panel.py`); the URL carries `?v=<integration version>` as cache-buster. `manifest.json` already depends on `frontend`. |
| How do custom cards register? | `customElements.define("<tag>", Class)` and an entry in `window.customCards` (`{type, name, description, preview}`; `type` without the `custom:` prefix). In YAML the card is `type: custom:<tag>`. The class has `setConfig(config)` (throws on a bad config), `set hass(hass)`, `getCardSize()` (and `getGridOptions()` for sections views); `static getStubConfig(hass)` returns the config the picker inserts. |
| How does a custom dashboard strategy register? | `get-strategy.ts` builds the tag as ``ll-strategy-${configType}-${name}`` (name = the part after `custom:`; `configType` is `dashboard` or `view`) and falls back to the legacy tag `ll-strategy-${name}`; it waits until either is defined and calls the static `generate(config, hass)`, which returns the dashboard config (`{title, views}`) for `strategy: {type: custom:<name>}`. So `custom:hydroponics` = `ll-strategy-dashboard-hydroponics` (we also define the legacy tag as a subclass). A dashboard is stored as `{strategy: {type: "custom:hydroponics"}}` and generated on every load, which is why new greenhouses appear by themselves. |
| Creating the dashboard from the panel | `lovelace/dashboards/list` (admin), `lovelace/dashboards/create` with `url_path` (must contain a hyphen), `title`, `mode: "storage"`, `icon`, `show_in_sidebar`, `require_admin`, then `lovelace/config/save` with `url_path` and `config`. `components/lovelace/websocket.py` marks save and the collection calls `require_admin`, so the button is for administrators; everyone else sees the YAML. The path `hydroponics-dashboard` is used (`hydroponics-manager` is the panel). |

Decisions of the stage:

- **One drawing code.** `www/hydroponics-shared.js` is an ES module with the scene renderer, floor plan, schematic lane, sparkline,
  their CSS and their texts (`HM_TEXT`, de/en). The panel and the cards import it with the cache-buster of their own URL
  (``await import(`./hydroponics-shared.js${new URL(import.meta.url).search}`)``), so after an update both load the same fresh instance.
  The panel merges `HM_TEXT` into its `STRINGS`; each text has one place.
- **Cards read only.** `hydroponics-cards.js` calls Home Assistant in one place (`_read`) that checks an allowlist of nine read
  services; a test greps the file. A card takes `entry_id` (or uses the only greenhouse), `title`, `theme` (`light`, `dark`, `ha`);
  the supply card also `basis` (`forecast`, `actual`) and `year`.
- **Look.** A card follows its own `theme`, else the panel's setting of this browser (`hydroponics_manager.theme` in
  localStorage), else Home Assistant's colours (a dark HA theme draws the scene dark). The scene switches (sun, moon, weather,
  glow ...) come from `sky_state.options`, the same ones as in the panel.
- **Refresh.** A card loads once, again after five minutes (a failed load too, never faster), and redraws the 3D view when a lamp
  state changes (at most twice a second). Cards show the real data; they do not follow the panel's demo switch.
- **Layout.** Sections view with at most two columns: "Heute zu tun" (full width), 3D view and schematic side by side, supply (full width).

## Icons (Material Design Icons, as used by HA)

| Thing | Icon |
|---|---|
| Sidebar panel / integration | `mdi:sprout` |
| Slot count sensor | `mdi:grid` |
| Active plantings sensor | `mdi:sprout` |
| Heat-system status (not implemented) | `mdi:progress-wrench` |
| Modules not implemented | `mdi:puzzle-outline` |
| Services | `mdi:map-marker-plus` (create spot), `mdi:cylinder` (container type), `mdi:leaf` (crop), `mdi:sprout` (plant), `mdi:swap-horizontal` (move), `mdi:flag-checkered` (end), `mdi:format-list-bulleted` (list) |

Entity, device and service icons live in `custom_components/hydroponics_manager/icons.json`.
Dashboard cards: see "Dashboard cards and strategy" above (stage DB). The Grundriss drawing style is an open point.

## Declutter (stage UX, W3-G): "no scientific paper, but a tool"

Owner wish (BACKLOG, stage W3-G): sources, evidence, assumptions and long explanations stay stored but leave the foreground. Nothing was
removed and no service call or behaviour changed: every text that left the foreground is behind an info button or inside a closed section
of the same card, and every action is still where it was.

### The primitives (`www/hydroponics-shared.js`, used in the panel through three small helpers)

| Primitive | Panel helper | What it is |
|---|---|---|
| `hmInfoButton(content, {label})`, `hmInfoAdd` | `_hint(parent, text)`, `_infoBtn(content)` | A round (i) button (32 px touch target, `aria-label`, `aria-expanded`, `aria-controls`) with an info popover. Tap opens it on a phone; on a desktop hover or keyboard focus opens it, a click keeps it open. Escape, a tap outside, scrolling or a second click close it. The popover sits in the top layer (Popover API; a plain fixed box without it), is placed inside the viewport, has `max-width: min(26rem, 100vw - 16px)` and takes its colours from tokens (`--hm-pop-bg`, solid in the light and the dark look). Several hints of one card share one popover. |
| `hmBadge(label, tone, {title})` | `_badge(label, tone, title)`, `_statusBadge(t, status)` | A small status word with a dot. Tones: `ok`, `warn`, `bad`, `info`, `estimated` (dashed), `unknown` (grey). The word is always text (never colour alone); the text colour stays the theme's text colour. |
| `hmDetails(summary, body, {id, view, open})` | `_details(summary, body, id, open)` | A closed `<details>` section; open or closed is kept per view and id in `localStorage` (`hydroponics_manager.details`; every access wrapped in try/catch, without storage it stays as given). |

Rules applied to all views:

- **Hint paragraphs** ("Nur lesende Anzeige", explanations of methods) became info buttons. The button sits at the end of the heading above
  the card (or of the card's own first heading); the texts are the same strings as before. 128 plain hints were moved by one pass over all
  views (151 `_hint` calls and 15 `_infoBtn` sites in all), the rest by hand where a hint was built from parts.
- **Result status** (`_notes`, used 55 times): the status is a badge (valid ok, estimated estimated, unknown unknown, contradictory bad,
  not implemented warn); the assumptions sit behind an info button on that line. The causes stay in the foreground (they say why a result is
  unknown): the first cause is shown, further ones are behind an info button on its line.
- **Sources and evidence** (library values, care rules, traits, climate source, heating note, heat storage, register values) are info
  buttons next to the value; the origin of a value is a badge (own value, register, unknown); "developer default" is a badge.
- **Secondary tables and logs** (register values with rationale, light-control log, approval log, slot directions, closed plan steps, technical
  notes, per-crop nutrient ranges with sources) are closed sections.
- **Stays in the foreground on purpose** (checked by the browser bench in every shot and by `tests/core/test_stage_ux.py`): the demo banner
  (`demo_banner`, `demo_banner_entities`, `start_demo`), the panel notice that nothing is switched on its own (`notice`), the light-control
  release marker and what it says (`lc_marker_on`, `lc_marker_off`, `lc_demo`, `lc_acting`, `lc_options_hint`), the maintenance lock note
  (`ml_request_note`), alarms (`today_alarms`, the red lines), "nothing is switched" of the simulation, the season mode and the heater
  capture (`sim_marker`, `sim_result`, `sm_hint`, `sp_hint`, `set_season_hint`, `hv1_heater_hint`, `dl_proposal_only`), the approval
  confirmations (`apr_record_only`, `apr_confirm`), the "unknown is no alarm" line (`unknown_result`), the weather data attribution and every
  error line. None of them is given to `_hint`, `_infoBtn` or `_details` (static test).

### How it is measured

- Browser bench (headless Edge, the project's real handlers with a fake Home Assistant; the bench files are in the scratchpad of the working
  session, not in the repository), variant `realdemo` (the seeded greenhouse with the demo on), language de, 1280 px and 390 px. The text is
  the same at both widths (one DOM), so one number per view; the 390 px shots check the layout (overflow, overlaps, touch targets).
- **Visible text** = characters of all text nodes of the panel (whitespace collapsed) whose element is rendered: not inside a closed
  `<details>`, not inside a closed info popover, not `display: none`; the floating menu and svg drawings are not counted. **net** = without the
  demo banner (341 characters on every view while the demo is on; it is a safety text and stays). **paras** = visible `p` and `li` with text;
  **long** = visible elements whose own text has 60 characters or more. The change column compares net values.
- In the demo the bench shows the heat view only as "Loads ..." (the stock call returns, the view stays on its loading line; this is the same
  before and after and was not investigated), so heat and the library are measured in the variant `real` as extra states (library with the
  tomato care rules and with the strawberry variety open). The "envelope" is a section of the facility view; its cards are listed below.
- Moved, not removed: the text of the popovers is in the DOM (closed), so the total text of a view stays about the same or grows a little
  (a source is named in the popover and again in the title); only the visible part shrinks.

A popover that is open during a bench shot (pick `info`) overlays the content on purpose; its `overlaps` findings are not layout faults. The info button of a card sits inside the heading, so the heading's `textContent` also holds the (closed) popover text; code that needs the title reads the heading's own text nodes (the menu's section scroll does).

### Before and after (panel 0.1.60, commit c575701, against the working tree of stage UX)

| View | before | before net | paras | long | after | after net | change (net) | paras | long | info buttons | badges | closed details | change in all text (visible + hidden) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **Today** | | | | | | | | | | | | | |
| overview | 5586 | 5245 | 32 | 19 | 2381 | 2040 | -61 % | 28 | 14 | 5 | 2 | 0 | -1 |
| scene | 2485 | 2144 | 18 | 5 | 994 | 653 | -70 % | 16 | 3 | 3 | 1 | 0 | 0 |
| **Plan** | | | | | | | | | | | | | |
| assistant | 11404 | 11063 | 80 | 51 | 5681 | 5340 | -52 % | 51 | 24 | 19 | 23 | 4 | 90 |
| planning | 2521 | 2180 | 6 | 4 | 1750 | 1409 | -35 % | 3 | 2 | 3 | 1 | 0 | 0 |
| season | 2471 | 2130 | 12 | 8 | 1791 | 1450 | -32 % | 9 | 5 | 3 | 1 | 0 | 0 |
| evaluation | 7201 | 6860 | 27 | 16 | 2114 | 1773 | -74 % | 16 | 5 | 10 | 3 | 0 | 0 |
| **Grow** | | | | | | | | | | | | | |
| growth | 2885 | 2544 | 13 | 12 | 826 | 485 | -81 % | 3 | 2 | 9 | 0 | 0 | 0 |
| nutrient | 5441 | 5100 | 20 | 17 | 2220 | 1879 | -63 % | 5 | 6 | 14 | 0 | 1 | 0 |
| operations | 2688 | 2347 | 9 | 6 | 1526 | 1185 | -50 % | 3 | 2 | 5 | 1 | 0 | 30 |
| lighting | 4965 | 4624 | 24 | 16 | 2932 | 2591 | -44 % | 12 | 8 | 9 | 0 | 2 | 0 |
| **Set up** | | | | | | | | | | | | | |
| facility | 14665 | 14324 | 43 | 43 | 6820 | 6479 | -55 % | 15 | 12 | 26 | 2 | 2 | 32 |
| technology | 1495 | 1154 | 5 | 5 | 1073 | 732 | -37 % | 3 | 3 | 2 | 0 | 0 | 0 |
| sensors | 1299 | 958 | 3 | 3 | 1054 | 713 | -26 % | 2 | 2 | 1 | 0 | 0 | 0 |
| heat | 564 | 223 | 4 | 3 | 394 | 53 | -76 % | 3 | 2 | 1 | 0 | 0 | 0 |
| **Library and settings** | | | | | | | | | | | | | |
| library | 630 | 289 | 3 | 3 | 473 | 132 | -54 % | 2 | 2 | 2 | 0 | 1 | 0 |
| settings | 6392 | 6051 | 29 | 29 | 2621 | 2280 | -62 % | 11 | 12 | 11 | 0 | 0 | 0 |
| modules | 1069 | 728 | 2 | 2 | 1069 | 728 | +0 % | 2 | 2 | 0 | 0 | 0 | 0 |
| simulation | 864 | 523 | 5 | 4 | 579 | 238 | -54 % | 4 | 3 | 1 | 0 | 0 | 0 |
| **Extra states** | | | | | | | | | | | | | |
| heat (variant real) | 3744 | 3744 | 13 | 11 | 2021 | 2021 | -46 % | 3 | 1 | 10 | 0 | 0 | 0 |
| library, tomato care rules (real) | 41344 | 41344 | 86 | 215 | 6413 | 6413 | -84 % | 40 | 9 | 87 | 19 | 3 | 3351 |
| library, strawberry variety (real) | 29621 | 29621 | 62 | 176 | 6902 | 6902 | -77 % | 28 | 19 | 83 | 18 | 3 | 3526 |

Per card of the facility view (visible chars; before -> after):

| Card (heading) | before | after | change |
|---|---:|---:|---:|
| Anlage einrichten | 373 | 0 | -100 % |
| Gewächshaus | 802 | 332 | -59 % |
| Hülle: Licht und Wärme | 2627 | 847 | -68 % |
| Hülle: Licht und Wärme (2) | 1610 | 1277 | -21 % |
| Hülle: Licht und Wärme (3) | 343 | 212 | -38 % |
| Hülle: Licht und Wärme (4) | 477 | 98 | -79 % |
| Nachtauskühlung | 507 | 68 | -87 % |
| Gefäßtypen | 1826 | 1065 | -42 % |
| Spots | 1814 | 914 | -50 % |
| Grundriss | 276 | 0 | -100 % |
| Kreisläufe | 238 | 137 | -42 % |
| Lichtzonen | 556 | 300 | -46 % |
| Growlights | 2126 | 735 | -65 % |
| Growlight-Typen | 512 | 257 | -50 % |


Result for the heavy views (net visible text): envelope cards (together 5057 -> 2434 characters, -52 %), assistant -52 %, heat system -46 %
(variant real), lighting -44 %, nutrient -63 %, library -84 % and -77 %; facility as a whole -55 %. The views with little prose change less
(modules +0 %, sensors -26 %, season -32 %, planning -35 %). No view lost an action: buttons, inputs and selects are all still there (the bench
reports the same 506 service calls before and after; the only failed call, `lovelace/dashboards/list` on the settings view, is unsupported in
the bench and fails the same way before). The list of controls (buttons, inputs, selects, text areas, summaries) of every view was compared
before and after in the bench: **no control lost in any of the 18 views**; the only additions are six summaries of the new closed sections.
