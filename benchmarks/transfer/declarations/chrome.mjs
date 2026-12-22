/** Standard desktop Google Chrome with a temporary profile. Preserve failures and store only public responses. */
import { chromium } from "playwright-core";
import { createHash } from "node:crypto";
import { mkdirSync, writeFileSync, readFileSync, existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(process.argv[2]);
const out = resolve(process.argv[3]);
const hash = (b) => "sha256:" + createHash("sha256").update(b).digest("hex");
const registry = readFileSync(join(root, "selection.json"));
if (hash(registry) !== "sha256:7e6747d82a4379939309a46300282dd045f827f5d249c15ff623ba3c5f0c73d2")
  throw Error("Unexpected selection");
const selection = JSON.parse(registry).records;
const exe = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
if (!existsSync(exe) || existsSync(out))
  throw Error("Require Google Chrome and a fresh destination");
mkdirSync(out);
const stats = {};
const records = {};
const costs = {};
const save = (p, bytes) => writeFileSync(join(out, p), bytes, { flag: "wx" });
const browser = await chromium.launch({ executablePath: exe, headless: true });
const version = browser.version();
try {
  const session = await browser.newContext({ acceptDownloads: false, serviceWorkers: "block" });
  for (const [k, v] of Object.entries(selection)) {
    const tab = await session.newPage();
    const t = performance.now();
    const row = { ...v };
    try {
      const response = await tab.goto(v.url, { waitUntil: "domcontentloaded", timeout: 20000 });
      row.status = response?.status() ?? 0;
      if (new URL(tab.url()).origin !== new URL(v.url).origin) {
        row.acquisition = "redirect";
      } else if (!response?.ok()) {
        row.acquisition = "http_" + row.status;
      } else {
        const bytes = await response.body();
        if (bytes.length > 4194304) throw Error("oversize");
        const plain = await tab.locator("body").innerText({ timeout: 5000 });
        row.acquisition =
          plain.includes(v.title) && plain.includes("节能") ? "received" : "unexpected_page";
        if (row.acquisition === "received") {
          const folder = v.split;
          mkdirSync(join(out, folder), { recursive: true });
          row.bytes = bytes.length;
          row.digest = hash(bytes);
          row.path = folder + "/" + k + ".raw";
          save(row.path, bytes);
          row.rendered = hash(plain);
          save("text-" + k + ".txt", plain);
        }
      }
    } catch (e) {
      row.acquisition = e.name === "TimeoutError" ? "timeout" : "navigation_error";
    } finally {
      await tab.close();
    }
    const key = row.split + " " + row.acquisition;
    stats[key] = (stats[key] ?? 0) + 1;
    costs[k] = Math.round(performance.now() - t);
    records[k] = row;
    if (v.split === "dev") console.log(k, row.acquisition, row.bytes);
  }
} finally {
  await browser.close();
}
const snapshot = {
  registry: hash(registry),
  format: "texsys.declarations.browser/1",
  version,
  program: hash(readFileSync(fileURLToPath(import.meta.url))),
  records,
};
save("snapshot.json", JSON.stringify(snapshot, null, 2) + "\n");
save("timings.json", JSON.stringify(costs, null, 2) + "\n");
console.log(stats, hash(readFileSync(join(out, "snapshot.json"))));
