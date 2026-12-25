// Builds widget.ts into static/widget.js, which is committed: the server needs no Node.js.
//   node build.mjs           build
//   node build.mjs --check   fail when static/widget.js is not what the source gives
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";
import { build } from "esbuild";

const MAX_GZIP_BYTES = 12 * 1024;
const source = fileURLToPath(new URL("widget.ts", import.meta.url));
const target = fileURLToPath(new URL("../static/widget.js", import.meta.url));

const result = await build({
  entryPoints: [source],
  bundle: true,
  minify: true,
  format: "iife",
  target: ["es2020"],
  platform: "browser",
  legalComments: "none",
  write: false,
});
const code = result.outputFiles[0].text;
const gzipBytes = gzipSync(code, { level: 9 }).length;

if (gzipBytes >= MAX_GZIP_BYTES) {
  console.error(`The widget is too large: ${gzipBytes} B gzipped, the limit is ${MAX_GZIP_BYTES} B.`);
  process.exit(1);
}
if (process.argv.includes("--check")) {
  if (readFileSync(target, "utf8") !== code) {
    console.error("static/widget.js is out of date. Run: npm run build --prefix widget");
    process.exit(1);
  }
} else {
  writeFileSync(target, code);
}
console.log(`static/widget.js: ${code.length} characters, ${gzipBytes} B gzipped`);
