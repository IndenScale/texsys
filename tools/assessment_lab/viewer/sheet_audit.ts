/** Whole-corpus layout regression, executed with the installed Google Chrome and no network. */
import { chromium } from "playwright-core";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { unzipSync, strFromU8 } from "fflate";

const [base, output, ...samples] = process.argv.slice(2);
const catalog = JSON.parse(readFileSync(join(base, "catalog.json"), "utf8"));
const out = resolve(output);
mkdirSync(out, { recursive: true });
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const browser = await chromium.launch({ headless: true, executablePath: chrome });
const issues: Record<string, unknown> = {};
const charts = Object.keys(catalog.tasks).sort();
const byfamily: Record<string, number> = {};
let words = 0;
try {
  const page = await browser.newPage({
    viewport: { width: 1600, height: 1100 },
    colorScheme: "light",
  });
  await page.route("**/*", (route) => route.abort());
  await page.setContent("<style>body{margin:0;background:white}</style><main></main>");
  for (const name of charts) {
    const f = join(base, "tasks", name + ".zip");
    const entry = unzipSync(new Uint8Array(readFileSync(f)), {
      filter(q) {
        return q.name === "sheet.svg";
      },
    });
    const svg = strFromU8(entry["sheet.svg"]);
    const metrics = await page.evaluate(async (raw) => {
      const tree = new DOMParser().parseFromString(raw, "image/svg+xml");
      const node = tree.documentElement;
      if (node.localName !== "svg" || node.querySelector("script,image,foreignObject,iframe,a,use"))
        throw Error("Invalid SVG");
      document.querySelector("main")!.replaceChildren(document.importNode(node, true));
      await document.fonts.ready;
      const phrases = [...document.querySelectorAll("text")].map((el) => {
        const r = el.getBoundingClientRect();
        return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, text: el.textContent };
      });
      const clipped = phrases.filter(
        (t) => t.left < 12 || t.right > 1588 || t.top < 15 || t.bottom > 1080 || t.right <= t.left,
      );
      const conflicts = [];
      for (let i = 0; i < phrases.length; i++) {
        const a = phrases[i];
        for (const b of phrases.slice(i + 1)) {
          const dx = Math.min(a.right, b.right) - Math.max(a.left, b.left),
            dy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
          if (dx > 1.2 && dy > 1.2)
            conflicts.push([a.text, b.text, Math.round(dx), Math.round(dy)]);
        }
      }
      return { length: phrases.length, clipped, conflicts };
    }, svg);
    if (metrics.clipped.length || metrics.conflicts.length) issues[name] = metrics;
    words += metrics.length;
    const family = catalog.tasks[name].family;
    byfamily[family] = (byfamily[family] ?? 0) + 1;
    if (samples.includes(name))
      await page.screenshot({ path: join(out, name.replaceAll("/", "-") + ".png") });
  }
} finally {
  await browser.close();
}
const info = {
  chrome: browser.version(),
  catalog:
    "sha256:" +
    new Bun.CryptoHasher("sha256").update(readFileSync(join(base, "catalog.json"))).digest("hex"),
  sheets: charts.length,
  words,
  byfamily,
  issues,
};
writeFileSync(join(out, "sheet-review.json"), JSON.stringify(info, null, 2) + "\n", { flag: "wx" });
console.log(
  info.sheets,
  words,
  byfamily,
  Object.keys(issues).length,
  Object.entries(issues).slice(0, 1),
);
if (Object.keys(issues).length) process.exitCode = 1;
