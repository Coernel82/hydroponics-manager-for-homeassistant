// Prints the STRINGS table of www/hydroponics-panel.js as JSON (stage UX test helper): node panel_strings.mjs <path to hydroponics-panel.js>
import fs from "node:fs";
import { pathToFileURL } from "node:url";
const panel = process.argv[2];
const src = fs.readFileSync(panel, "utf8").split("\n");
const a = src.findIndex((l) => l.startsWith("const STRINGS = {"));
const b = src.findIndex((l, i) => i > a && l.startsWith("const THEME_KEY"));
const body = src.slice(a, b).join("\n");
const mods = src.slice(src.findIndex((l) => l.startsWith("const MODULES")), src.findIndex((l) => l.startsWith("const NAV"))).join("\n");
const START = src.find((l) => l.startsWith("const START_STEPS"));
const careA = src.findIndex((l) => l.startsWith("// CARE_TEXTS BEGIN"));
const careB = src.findIndex((l, i) => i > careA && l.startsWith("// CARE_TEXTS END"));
const care = src.slice(careA, careB + 1).join("\n"); // STRINGS shares the names of the rules with the background messages
const HM_TEXT = (await import(pathToFileURL(panel.replace("hydroponics-panel.js", "hydroponics-shared.js")).href)).HM_TEXT;
const f = new Function("HM_TEXT", `${care}\n${mods}\n${START}\n${body}\nreturn STRINGS;`);
const S = f(HM_TEXT);
process.stdout.write(JSON.stringify(S));
