# Hydroponics Manager

![Hydroponics Manager for Home Assistant (AI-generated illustration)](docs/images/banner.jpg)

[![Release](https://img.shields.io/github/v/release/Coernel82/hydroponics-manager-for-homeassistant)](https://github.com/Coernel82/hydroponics-manager-for-homeassistant/releases)
[![Validate](https://github.com/Coernel82/hydroponics-manager-for-homeassistant/actions/workflows/validate.yml/badge.svg)](https://github.com/Coernel82/hydroponics-manager-for-homeassistant/actions/workflows/validate.yml)
![Status: alpha](https://img.shields.io/badge/status-alpha-orange)
![AI coded with Claude Code](https://img.shields.io/badge/AI--coded-Claude%20Code-8A2BE2)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm%20Noncommercial%201.0.0-blue)](LICENSE)

Plan and run a hydroponic greenhouse in Home Assistant: the facility and its plant slots, what to grow and when,
nutrient solution, grow lights, reminders, monitoring, harvest and self-sufficiency, and the heat balance of the
greenhouse. It comes with a sidebar panel (German and English), dashboard cards and a drawn and 3D view.

> [!WARNING]
> **Alpha software.** Version 0.x has not yet been through a full growing season. Expect bugs and breaking changes, and
> keep a backup of your Home Assistant. Do not rely on it alone for anything that can damage plants or equipment
> (heating, frost protection, lamps, pumps). There is no warranty, see [LICENSE](LICENSE).

## Screenshots

All screenshots show the built-in demo (example data).

![Realistic 3D view of the demo greenhouse with sky, sun path and compass](docs/images/screenshots/3d-view.jpg)

| Start page | Planting calendar |
| --- | --- |
| ![Start page with the five setup steps and the AI card](docs/images/screenshots/start.jpg) | ![Planting calendar with slots, crops and dates](docs/images/screenshots/planting-calendar.jpg) |
| **Technology schematic** | **Light control** |
| ![Schematic of an irrigation circuit with tank, pump, valve and containers](docs/images/screenshots/technology-schematic.jpg) | ![Light control with release switch and approvals per light zone](docs/images/screenshots/light-control.jpg) |
| **Heat system** | |
| ![Heat system with collector types, collector arrays, storages and consumers](docs/images/screenshots/heat-system.jpg) | |

## What it does

- **Facility:** greenhouses with their envelope (glazing, insulation layers), container types (towers, walls, buckets,
  trays) with generated plant slots, spots on the floor plan, irrigation circuits, light zones, grow lights, tanks and
  generic sensor assignments. A drawn plan, a perspective view and a realistic 3D view (WebGL, with sun, moon, stars,
  shadows and weather) show it.
- **Planning:** an assistant turns the household's wishes into a planting proposal; year calendar, backward planning
  from a wanted harvest, crop rotation, planting windows from the local climate, tank and light-zone conflicts,
  growth-space checks, over- and undersupply.
- **Growing:** plantings with phases, harvests, nutrient recipes per circuit and phase with doses from the user's own
  fertilizers, fertilizer stock, tank forecast and tank change advice, probe drift, light plans with daily light
  integral, season modes with checklists.
- **Reminders and monitoring:** interval and phase reminders with escalation, delivered through Home Assistant
  notifications or to-do lists (opt-in); irrigation watchdog, water uptake, disease risk.
- **Evaluation:** actual and forecast self-sufficiency, yield comparison, gaps per crop and month.
- **Heat:** heat demand of the greenhouse, solar collector yield (EN ISO 9806), storages and consumers with priorities,
  heat sources that can be switched available or not.
- **EMHASS:** electricity price optimisation is left to [EMHASS](https://emhass.readthedocs.io/). Per light zone you
  choose a deferrable load index; the integration publishes the load the zone offers (hours still needed for the daily
  light integral, nominal power, the allowed lit window) as a sensor and shows a prompt an AI can read to build your
  EMHASS automation. It never calls EMHASS or edits its configuration. An optional follow mode lets the light control
  follow the EMHASS plan, but only inside the zone's fixed lit window, never in the dark phase. An electric heater of the
  greenhouse (its own heating power, or an auxiliary heater of a linked heat system) can be offered as a thermal load:
  the integration publishes the thermal parameters (cooling constant from the night-cooling calibration, else from the
  envelope; heating rate from the nominal power and the heat capacity; start temperature; minimum and maximum per hour
  from the heating set temperature, the frost limit of the crops and their maximum; outdoor forecast) and the prompt gets
  a heater section. A separate heater control (own release switch, default off; per-heater approvals) keeps frost
  protection first and can follow the EMHASS plan.
- **Crop register:** 49 crops and 106 varieties with sourced values (offline copy `offline-10`), each value with its
  source and evidence; own values and notes override them.
- **AI (MCP):** the integration registers its own tools for AI apps (LLM API `hydroponics_manager`). Home Assistant's
  own *Model Context Protocol Server* integration serves them at `/api/mcp/hydroponics_manager` to Claude, ChatGPT,
  Codex and other MCP clients, administrators only: in the home network directly over http with a long-lived access
  token in the `Authorization` header (for example Claude Code in VS Code); cloud apps sign in with OAuth and need an
  HTTPS address reachable from the internet. Read: what is due today, self-sufficiency, tanks, the plan and every read action; write, after
  asking (the write tools say so to the AI): everything the user can do in the panel, also switching, control approvals, the
  maintenance lock and the demo switch; while the demo is on,
  every answer is marked as demo data and the AI asks whether the demo is intended. The start page of the panel shows the setup steps.
- **Demo:** a separate demo greenhouse to try everything; it is never stored and never mixed with real data.

## Principles

- **No invented numbers.** A value is either sourced (with source and evidence mark), a labelled developer default for
  behaviour (thresholds, intervals) that the user can change, or the user's own value. Everything else stays unset.
- **No silent defaults.** Missing input gives the status `unknown`, never a made-up replacement. Every result carries a
  status: valid, estimated, unknown, contradictory or not implemented.
- **Nothing is switched by default.** Light control is off until it is released per greenhouse and approved per light
  zone; the InfluxDB write is off as well, and notifications are opt-in. The maintenance lock acts only when the user
  requests it for a device.
- **History is kept.** Objects with history are archived, not deleted.

## Installation

With HACS:

1. In HACS, open the menu and choose "Custom repositories".
2. Add `https://github.com/Coernel82/hydroponics-manager-for-homeassistant` with the category "Integration".
3. Install "Hydroponics Manager" and restart Home Assistant.

By hand: copy `custom_components/hydroponics_manager` into the `custom_components` folder of your Home Assistant
configuration and restart.

Then add the integration under Settings > Devices & services. It offers two entry types: a **greenhouse** and a
**heat system**. The panel "Hydroponics" appears in the sidebar; its overview shows the first steps. To look around
first, switch on the demo under Settings > Demo data in the panel.

## Requirements

- Home Assistant 2026.10 or newer.
- No third-party Python packages.
- The realistic 3D view needs a browser with WebGL 2; without it the panel falls back to the drawn view.

## Data and privacy

- All records are stored in Home Assistant's own storage (`.storage`), per entry. A store migration runs on every
  update, so settings and records are kept.
- Weather, climate and irradiance come from [Open-Meteo](https://open-meteo.com/) for the home location of Home
  Assistant; the coordinates are sent to Open-Meteo for that. Secrets (InfluxDB token) stay in Home Assistant and are
  never shown or logged.
- History is read from InfluxDB 2 (optional, configured in the greenhouse entry's options) or from the recorder.

## Development

The pure core package (`custom_components/hydroponics_manager/core`) has no Home Assistant dependency; the Home
Assistant glue lives in `ha/`. The specification is
[docs/Hydroponik-Software-Anforderungen.md](docs/Hydroponik-Software-Anforderungen.md) (German).

- Core tests: `pip install -r requirements_core_test.txt`, then `python -m pytest tests/core`
- Home Assistant tests: `pip install -r requirements_test.txt`, then `python -m pytest tests/ha` (Linux only)

Bug reports and ideas are welcome in the [issues](https://github.com/Coernel82/hydroponics-manager-for-homeassistant/issues).

## License

[PolyForm Noncommercial 1.0.0](LICENSE): you may use, change and share the software for any noncommercial purpose.
**Commercial use is not permitted.** The source is public, but because of this restriction it is not "open source" in the
sense of the Open Source Initiative. Versions up to and including 0.1.108 were released under the MIT license and stay
available under it.

Third-party parts keep their own licenses: the project structure is based on the integration blueprint by Julian Pawlowski
([MIT](LICENSES/MIT-integration-blueprint.txt)), and three.js is bundled under `www/vendor/` with its MIT license.

## Data attribution

The data below is not covered by the license of the software; its own terms apply.

- **Weather data by Open-Meteo.com** (CC BY 4.0). The panel shows the attribution next to every result derived from it.
- **Star positions** from the HYG Database v4.1 (CC BY-SA 4.0), https://github.com/astronexus/HYG-Database.
- **Per-capita consumption** values from BMEL-Statistik (tables 4040500 and 4040800): "Quelle: BLE (624)." Reproduction
  is allowed for non-commercial purposes with attribution; commercial use is not permitted.
- **Crop register:** every value names its source. The license of most sources is not clarified yet (202 of 238);
  details per source are in the register and in [docs/Datenquellen.md](docs/Datenquellen.md).
