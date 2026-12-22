/** Read-only fault injection on disposable copies of the portable report. */
import { chromium } from "playwright-core";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { resolve, join } from "node:path";
import { pathToFileURL } from "node:url";
const [site, out] = Bun.argv.slice(2);
if (!out) throw Error("supply html and an output directory");
const file = resolve(site);
const digest = (x: string) => "sha256:" + new Bun.CryptoHasher("sha256").update(x).digest("hex");
const html = readFileSync(file, "utf8");
const page = digest(html);
if (JSON.parse(readFileSync(file + ".json", "utf8")).html !== page)
  throw Error("Unexpected baseline");
const chrome = await chromium.launch({
  headless: true,
  executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  args: ["--disable-webgl"],
});
const folder = mkdtempSync(join(tmpdir(), "texsys-review-"));
const data = {
  page,
  browser: chrome.version(),
  format: "texsys.review.file-checks/1",
  rejected: {} as Record<string, string>,
  recovered: 0,
  network: 0,
  errors: 0,
};
try {
  mkdirSync(out, { recursive: true });
  const blocks = ["index", "catalogue", "packets", "native", "actions", "inventory", "proposals"];
  for (const [i, id] of blocks.entries()) {
    const p = await chrome.newPage({
      viewport: { width: i % 2 === 0 ? 720 : 390, height: i % 2 === 0 ? 450 : 844 },
      colorScheme: i < 2 ? "light" : "dark",
      deviceScaleFactor: 2,
    });
    p.on("pageerror", () => data.errors++);
    await p.route(/https?:\/\//, (req) => {
      data.network++;
      return req.abort();
    });
    p.setDefaultTimeout(18000);
    const marker = ' id="' + id + '">';
    if (html.split(marker).length !== 2) throw Error("Unknown block");
    const at = html.indexOf(marker) + marker.length + 19;
    const mutated = html.slice(0, at) + (html[at] === "k" ? "l" : "k") + html.slice(at + 1);
    const alt = join(folder, id + ".html");
    writeFileSync(alt, mutated, { flag: "wx" });
    await p.goto(pathToFileURL(alt).href + "#study/choices/device/all");
    await p.waitForSelector("main#invalid-review[role=alert]");
    if (
      (await p.locator("button,a,input,select,table,#x-main,.status").count()) ||
      !(await p.innerText("body")).includes("无法校验")
    )
      throw Error("Accepted altered " + id);
    data.rejected[id] = digest(mutated);
    if (i === 0) await p.screenshot({ path: join(out, "invalid.png") });
    await p.goto(pathToFileURL(file).href + "#study/choices/keyboard/all");
    await p.waitForSelector("#x-choice");
    if ((await p.locator("#x-decision").textContent())?.length !== 71)
      throw Error("No restored decision");
    await p.selectOption("#x-choice", "initial");
    if (!(await p.innerText(".x-verdict")).includes("未通过"))
      throw Error("Wrong restored decision");
    if (i === 0) await p.screenshot({ path: join(out, "restored.png") });
    data.recovered++;
    await p.close();
  }
  if (data.errors || data.network || data.recovered !== blocks.length)
    throw Error(JSON.stringify(data));
  writeFileSync(join(out, "integrity.json"), JSON.stringify(data, null, 2) + "\n", { flag: "wx" });
  console.log(data);
} finally {
  rmSync(folder, { recursive: true, force: true });
  await chrome.close();
}
