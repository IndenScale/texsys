/** Check which table a visible caption belongs to, retaining the digest of its full ordered cell grid. */
import { chromium } from "../declarations/node_modules/playwright-core/index.mjs";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";
import { resolve, join } from "node:path";

const home = resolve(process.argv[2]),
  phase = process.argv[3];
const sha = (b) => "sha256:" + createHash("sha256").update(b).digest("hex");
const archive = readFileSync(join(home, "library.json"));
if (
  sha(archive) !== "sha256:4c555f4e33626ec7dfa059e9ab64104d4d66fda5bffb658104d5fdae90a1a9ca" ||
  !["dev", "first", "second"].includes(phase)
)
  throw Error("Unregistered library");
const registry = JSON.parse(archive);
const exe = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const result = {
  format: "texsys.corridor.captions/1",
  library: sha(archive),
  phase,
  program: sha(readFileSync(import.meta.path)),
  records: {},
};
const browser = await chromium.launch({ executablePath: exe, headless: true });
try {
  result.browser = browser.version();
  const ctx = await browser.newContext({
    viewport: { width: 1960, height: 1140 },
    javaScriptEnabled: false,
    serviceWorkers: "block",
    acceptDownloads: false,
  });
  await ctx.route("**/*", (r) => r.abort());
  for (const [key, item] of Object.entries(registry.books)) {
    if (item.split !== phase) continue;
    for (const record of Object.values(item.files)) {
      if (record.kind !== "html" || !record.seal) continue;
      const raw = readFileSync(join(home, "books", key, record.name));
      if (sha(raw) !== record.seal) throw Error("Different raw data");
      const page = await ctx.newPage();
      try {
        await page.setContent(raw.toString("utf8"), { waitUntil: "domcontentloaded" });
        const collection = await page.evaluate(() =>
          Array.from(document.querySelectorAll("table"), (table) => {
            const item = table.caption;
            if (!item) return null;
            const shown =
              item.checkVisibility({
                opacityProperty: true,
                visibilityProperty: true,
                contentVisibilityAuto: true,
              }) &&
              item.getBoundingClientRect().width > 0 &&
              item.getBoundingClientRect().height > 0 &&
              parseFloat(getComputedStyle(item).fontSize) >= 7;
            return {
              shown,
              caption: item.innerText.replace(/\s+/gu, ""),
              cells: Array.from(table.rows, (r) =>
                Array.from(r.cells, (c) => [
                  c.rowSpan,
                  c.colSpan,
                  c.innerText.replace(/\s+/gu, ""),
                ]),
              ),
            };
          }),
        );
        result.records[record.seal] = collection.map(
          (t) => t && { shown: t.shown, caption: t.caption, grid: sha(JSON.stringify(t.cells)) },
        );
      } finally {
        await page.close();
      }
    }
  }
  process.stdout.write(JSON.stringify(result) + "\n");
} finally {
  await browser.close();
}
