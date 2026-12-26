// What the panel shows for the word parameters of core texts (stage L10N test helper):
// node param_words.mjs <path to hydroponics-panel.js> <lang> < {"parameter name": ["value", ...]}
// prints {"parameter name": {"value": "translation" | null}}: null = the panel does not translate the value (`_paramWord` gives undefined).
// It runs the real methods `_paramWord`, `_thresholdName` and `_careKey` of the panel class with the real tables.
import fs from "node:fs";
import { pathToFileURL } from "node:url";

const panel = process.argv[2];
const lang = process.argv[3] || "de";
const src = fs.readFileSync(panel, "utf8").split(/\r?\n/);
const between = (from, to) => {
  const a = src.findIndex((l) => l.startsWith(from));
  const b = src.findIndex((l, i) => i >= a && l.startsWith(to));
  return src.slice(a, b + 1).join("\n");
};
const method = (name) => {
  const a = src.findIndex((l) => l.startsWith(`  ${name}(`));
  const b = src.findIndex((l, i) => i > a && l === "  }");
  return src.slice(a, b + 1).join("\n");
};
const care = between("// CARE_TEXTS BEGIN", "// CARE_TEXTS END");
const param = between("// PARAM_WORDS BEGIN", "const PARAM_WORD_NAMES");
const mods = src.slice(src.findIndex((l) => l.startsWith("const MODULES")), src.findIndex((l) => l.startsWith("const NAV"))).join("\n");
const START = src.find((l) => l.startsWith("const START_STEPS"));
const a = src.findIndex((l) => l.startsWith("const STRINGS = {"));
const b = src.findIndex((l, i) => i > a && l.startsWith("const THEME_KEY"));
const HM_TEXT = (await import(pathToFileURL(panel.replace("hydroponics-panel.js", "hydroponics-shared.js")).href)).HM_TEXT;
const factory = new Function(
  "HM_TEXT",
  "lang",
  `${care}\n${param}\n${mods}\n${START}\n${src.slice(a, b).join("\n")}\nreturn { _lang: lang, ${method("_paramWord")},\n${method("_thresholdName")},\n${method("_careKey")} };`,
);
const obj = factory(HM_TEXT, lang);
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const out = {};
for (const [name, values] of Object.entries(input)) {
  out[name] = {};
  for (const value of values) {
    const word = obj._paramWord(name, value);
    out[name][value] = word === undefined ? null : word;
  }
}
process.stdout.write(JSON.stringify(out));
