// Compiles Tailwind into one small static file. From the project root:
//   npm install --no-save tailwindcss@4
//   node tools/build_css.mjs
import { readFileSync, writeFileSync, readdirSync, statSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";

const require = createRequire(import.meta.url);
const twDir = process.env.TAILWIND_DIR || dirname(require.resolve("tailwindcss/package.json"));
const tw = require(join(twDir, "dist/lib.js"));

const walk = (dir) => readdirSync(dir).flatMap((name) => {
  const path = join(dir, name);
  return statSync(path).isDirectory() ? walk(path) : [path];
});
const sources = [...walk("clearance/templates"), "clearance/forms.py"];
const candidates = new Set(sources.flatMap((f) => readFileSync(f, "utf8").split(/[\s"'`<>{}=;]+/)).filter(Boolean));

const compiler = await tw.compile(readFileSync("clearance/static/css/ascms.src.css", "utf8"), {
  base: ".",
  loadStylesheet: async (id) => {
    const file = join(twDir, id === "tailwindcss" ? "index.css" : id.replace(/^tailwindcss\//, ""));
    return { path: file, base: dirname(file), content: readFileSync(file, "utf8") };
  },
});
const css = compiler.build([...candidates]);
writeFileSync("clearance/static/css/ascms.css", css);
console.log(`ascms.css written: ${(css.length / 1024).toFixed(1)} KB`);
