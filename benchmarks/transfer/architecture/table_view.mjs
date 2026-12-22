/** Verify table cells in an offline Chrome session. No document script, downloads, stylesheets or network. */
import { chromium } from "../declarations/node_modules/playwright-core/index.mjs";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { resolve, join } from "node:path";
const exe = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
if (!existsSync(exe)) throw Error("Google Chrome is required");
const sha = (b) => "sha256:" + createHash("sha256").update(b).digest("hex");
const base = resolve(process.argv[2]);
const phase = process.argv[3];
if (!["dev", "first", "second"].includes(phase)) throw Error("Bad phase");
const registry = readFileSync(join(base, "library.json"));
if (sha(registry) !== "sha256:4c555f4e33626ec7dfa059e9ab64104d4d66fda5bffb658104d5fdae90a1a9ca")
  throw Error("Unbound intake");
const browser = await chromium.launch({ executablePath: exe, headless: true });
const records = {};
try {
  const session = await browser.newContext({
    viewport: { width: 1960, height: 1140 },
    javaScriptEnabled: false,
    serviceWorkers: "block",
    acceptDownloads: false,
  });
  await session.route("**/*", (r) => r.abort());
  for (const [name, item] of Object.entries(JSON.parse(registry).books)) {
    if (item.split !== phase) continue;
    for (const rec of Object.values(item.files)) {
      if (rec.kind !== "html") continue;
      const raw = readFileSync(join(base, "books", name, rec.name));
      if (sha(raw) !== rec.seal) throw Error("Changed document");
      const tab = await session.newPage();
      try {
        await tab.setContent(raw.toString("utf-8"), { waitUntil: "domcontentloaded" });
        records[rec.seal] = await tab.evaluate(() => {
          const text = (s) => s.replace(/\s+/gu, " ").trim();
          const inspect = (el) => {
            const rect = el.getBoundingClientRect();
            const style = window.getComputedStyle(el);
            const range = document.createRange();
            range.selectNodeContents(el);
            const lines = Array.from(range.getClientRects());
            const readable =
              el.checkVisibility({
                opacityProperty: true,
                visibilityProperty: true,
                contentVisibilityAuto: true,
              }) &&
              rect.width > 0 &&
              rect.height > 0 &&
              parseFloat(style.fontSize) >= 7 &&
              !/rgba\(.*?, 0\)$/.test(style.color) &&
              style.color !== style.backgroundColor &&
              (!el.innerText.trim() || lines.some((r) => r.width > 0 && r.height > 0));
            return {
              rows: el.rowSpan,
              cols: el.colSpan,
              shown: readable,
              words: text(el.innerText),
            };
          };
          return Array.from(document.querySelectorAll("table"), (t) =>
            Array.from(t.rows, (r) => Array.from(r.cells, inspect)),
          );
        });
      } finally {
        await tab.close();
      }
    }
  }
  process.stdout.write(JSON.stringify({ version: browser.version(), records }));
} finally {
  await browser.close();
}
