// Prints the German user texts of the panel, the shared module and the dashboard cards as JSON (stage L10N audit helper):
// node static_texts.mjs <www folder>. {panel, notes, cards, shared}: each a nested object of strings, language de only.
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const dir = path.resolve(process.argv[2]);
const panelSrc = fs.readFileSync(path.join(dir, "hydroponics-panel.js"), "utf8").split("\n");
const a = panelSrc.findIndex((l) => l.startsWith("const STRINGS = {"));
const b = panelSrc.findIndex((l, i) => i > a && l.startsWith("const THEME_KEY"));
const mods = panelSrc.slice(panelSrc.findIndex((l) => l.startsWith("const MODULES")), panelSrc.findIndex((l) => l.startsWith("const NAV"))).join("\n");
const START = panelSrc.find((l) => l.startsWith("const START_STEPS"));
const careA = panelSrc.findIndex((l) => l.startsWith("// CARE_TEXTS BEGIN"));
const careB = panelSrc.findIndex((l, i) => i > careA && l.startsWith("// CARE_TEXTS END"));
const care = panelSrc.slice(careA, careB + 1).join("\n");
const shared = await import(pathToFileURL(path.join(dir, "hydroponics-shared.js")).href);
const strings = new Function("HM_TEXT", `${care}\n${mods}\n${START}\n${panelSrc.slice(a, b).join("\n")}\nreturn STRINGS;`)(shared.HM_TEXT);

const notesStart = panelSrc.findIndex((l) => l.startsWith("const NOTE_TEXTS = {"));
const notesEnd = panelSrc.findIndex((l, i) => i > notesStart && l.startsWith("};"));
const notes = new Function(`${panelSrc.slice(notesStart, notesEnd + 1).join("\n")}\nreturn NOTE_TEXTS;`)();

const cardSrc = fs.readFileSync(path.join(dir, "hydroponics-cards.js"), "utf8").split("\n");
const c0 = cardSrc.findIndex((l) => l.startsWith("const CARD_TEXT = {"));
const c1 = cardSrc.findIndex((l, i) => i > c0 && l.startsWith("};"));
const cards = new Function(`${cardSrc.slice(c0, c1 + 1).join("\n")}\nreturn CARD_TEXT;`)();

process.stdout.write(JSON.stringify({ panel: strings.de, panel_en: strings.en, notes: notes.de, notes_en: notes.en, cards: cards.de, cards_en: cards.en, shared: shared.HM_TEXT.de, shared_en: shared.HM_TEXT.en }));
