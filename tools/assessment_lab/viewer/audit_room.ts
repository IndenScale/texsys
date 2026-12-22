/** Functional and responsive tests for the offline distribution. Only Google Chrome is accepted. */
import { chromium, type Page } from "playwright-core";
import { readFileSync, writeFileSync, mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { join, resolve } from "node:path";
import { tmpdir } from "node:os";
import { pathToFileURL } from "node:url";
import { unzipSync } from "fflate";

const [site, dest] = Bun.argv.slice(2);
if (!dest) throw Error("usage: bun audit_room.ts site.html output-folder");
mkdirSync(dest, { recursive: true });
const dir = mkdtempSync(join(tmpdir(), "tx-reader-"));
const chrome = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const launch = (gpu: boolean) =>
  chromium.launch({
    headless: true,
    executablePath: chrome,
    args: [gpu ? "--enable-unsafe-swiftshader" : "--disable-webgl"],
  });
const browser = await launch(true);
const page = pathToFileURL(resolve(site)).href;
const sha = (data: Uint8Array) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(data).digest("hex");
const metrics = {
  browser: browser.version(),
  page: sha(readFileSync(site)),
  visits: 0,
  comparisons: 0,
  geometries: 0,
  reviewForms: 0,
  downloaded: [] as string[],
  captures: {} as Record<string, string>,
  layouts: [] as number[],
  issues: [] as string[],
};
const issue = (msg: string) => {
  metrics.issues.push(msg);
  if (metrics.issues.length <= 10) console.error(msg);
};
function check(ok: any, message: string) {
  if (!ok) issue(message);
  metrics.comparisons++;
}
const save = (path: string) =>
  writeFileSync(join(dest, path), JSON.stringify(metrics, null, 2) + "\n");
async function open(p: Page, url = page) {
  p.setDefaultTimeout(7000);
  p.on("console", (n) => {
    if (n.type() === "error") issue("console " + n.text().slice(0, 180));
  });
  p.on("pageerror", (e) => issue(e.message.slice(0, 180)));
  await p.route(/https?:\/\//, (r) => {
    issue("external request");
    return r.abort();
  });
  await p.goto(url);
  await p.waitForSelector(".metrics");
}
async function capture(p: Page, name: string, sel = "") {
  const path = join(dest, name + ".png");
  if (sel) await p.locator(sel).screenshot({ path });
  else await p.screenshot({ path });
  metrics.captures[name] = sha(readFileSync(path));
}
async function go(p: Page, id: string, sel: string) {
  await p.evaluate((hash) => (location.hash = hash), id);
  await p.waitForFunction(
    ([hash, s]) =>
      location.hash.slice(1) === hash &&
      !!document.querySelector(s) &&
      document.querySelector("[aria-current=page][data-route]")?.getAttribute("data-route") ===
        hash.split("/")[0],
    [id, sel],
  );
  await p.evaluate(() => document.fonts.ready.then(() => 0));
  metrics.visits++;
}
async function verify(p: Page, where: string) {
  const checks = await p.evaluate(() => {
    const q = (s: string) => Array.from(document.querySelectorAll<HTMLElement>(s));
    const overflow = q(
      ".page,.panel,.hero,.metrics,.toolbar,.reader,.engineering-body,.sliders,.stage,.compare,.nav-shell,.top,.top nav,.dir-row,.bar-title,.state-buttons,.compare-options,.bottom-nav,.rating,.item,.yield-row,.sliders,.trace-grid",
    ).filter(
      (n) =>
        n.clientWidth &&
        n.scrollWidth > n.clientWidth + 3 &&
        !n.matches(".scroll") &&
        getComputedStyle(n).overflowX === "visible",
    );
    const miss = q("button,a,input,select").filter(
      (el) =>
        el.clientWidth &&
        !el.getAttribute("aria-label") &&
        !el.textContent?.trim() &&
        !el.closest("label") &&
        !document.querySelector("label[for='" + el.id + "']"),
    );
    return {
      width: innerWidth,
      horizontal: document.documentElement.scrollWidth - innerWidth,
      overflow: overflow.map((o) => [o.className, o.scrollWidth - o.clientWidth]).slice(0, 3),
      empty: miss.map((x) => x.outerHTML.slice(0, 80)).slice(0, 3),
      dup: q("[id]")
        .map((n) => n.id)
        .filter((id, i, all) => all.indexOf(id) !== i),
      missing:
        q("[role=alert]").length ||
        /(?:undefined|NaN|Infinity|\[object Object\])/.test(document.body.innerText),
    };
  });
  check(
    checks.horizontal <= 2 &&
      !checks.overflow.length &&
      !checks.empty.length &&
      !checks.dup.length &&
      !checks.missing,
    where + " " + JSON.stringify(checks),
  );
}
async function download(p: Page, s: string) {
  const [receipt] = await Promise.all([p.waitForEvent("download"), p.click(s)]);
  const path = await receipt.path();
  const name = receipt.suggestedFilename();
  metrics.downloaded.push(name.startsWith("review-") ? "reader JSON" : name);
  const bytes = readFileSync(path);
  await receipt.delete();
  check(bytes.length > 100, "short download " + name);
  return bytes;
}
const range = async (p: Page, id: string, value: number) =>
  p.locator("#" + id).evaluate((el: HTMLInputElement, v) => {
    el.value = String(v);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
  }, value);
async function reader(p: Page, w: number) {
  await go(p, "review", "#begin");
  await p.click("#begin");
  for (let i = 0; i < 4; i++) {
    await p.getByText("评阅 " + (i + 1) + " / 4", { exact: true }).waitFor();
    await verify(p, "reader-" + i);
    if (!i && (w === 1440 || w === 390)) await capture(p, "reader-" + w);
    await p.fill("input[name=margin]", "-12345");
    await p.selectOption("select[name=status]", "fail");
    await p.fill("input[name=seal]", "ab12fe");
    for (const r of ["find", "look"])
      await p
        .locator("input[name=" + r + "]")
        .nth(i)
        .check();
    await p.click("button[type=submit]");
    metrics.reviewForms++;
  }
  await p.waitForSelector("#save-review");
  await verify(p, "review complete");
  const data = JSON.parse((await download(p, "#save-review")).toString());
  check(
    data.format === "texsys.reader/1" &&
      data.records.length === 4 &&
      data.records.every((r: any) => !r.ok && r.answer.margin === -12345),
    "rejected incorrect review",
  );
  check(new Set(data.records.map((r: any) => r.key.split("/")[0])).size === 4, "different sources");
  check(
    data.records[0].projection === data.records[3].projection &&
      data.records[1].projection === data.records[2].projection &&
      data.records[0].projection !== data.records[1].projection,
    "balanced order",
  );
  for (let i = 0; i < 2; i++)
    check(
      new Set(data.records.filter((r: any) => r.pair === i).map((r: any) => r.projection)).size ===
        2,
      "within pair comparison",
    );
  await p.click("#again");
}
async function workflows(p: Page) {
  await p.keyboard.press("Tab");
  check(await p.locator(".skip:focus").count(), "skip link");
  await p.keyboard.press("Enter");
  check(await p.locator("#content:focus").count(), "main focus");
  await p.keyboard.press("Control+k");
  await p.waitForSelector("#query:focus");
  await p.fill("#query", "missing case 00000000");
  await p.waitForSelector("[data-clear]");
  await p.click("[data-clear]");
  await p.selectOption("#cohort", "launch");
  check((await p.locator(".dir-row.item").count()) === 20, "launch first page");
  await p.click("[data-page='2']");
  await p.waitForSelector("[data-page='1']:enabled");
  await p.fill("#query", "R01");
  await p.click(".dir-row.item");
  await p.waitForSelector(".rack-grid");
  check(
    (await p.locator(".check-location").innerText()).includes("退出 T0"),
    "default rack outage",
  );
  const size = await p.locator(".rack-unit").count();
  check(size === 56, "recorded racks");
  await p.click("[data-solution=initial]");
  check(!!(await p.locator("#score .fail").count()), "initial defect");
  await p.click("[data-next]");
  await p.click("[data-solution=best]");
  await p.click(".rack-unit[data-rack='4']");
  await p.waitForSelector(".selected-object");
  await p.locator("[data-show-obj]").first().click();
  await p.waitForSelector("[data-obj]");
  await p.locator("[data-reference]").first().click();
  await p.click("[data-deck=objects]");
  await download(p, "[data-save]");
  await p.click("[data-deck=calc]");
  await download(p, "[data-save]");
  await p.click("[data-deck=sheet]");
  await p.waitForFunction(() => document.querySelector<HTMLImageElement>(".sheet")?.naturalWidth);
  await download(p, "[data-save]");
  await p.click("[data-deck=evidence]");
  check((await p.locator("#info").innerText()).includes("sha256:"), "source trail");
  const bytes = await download(p, "#save");
  const files = unzipSync(new Uint8Array(bytes));
  check(Object.keys(files).length === 9 && !!files["record.json"], "complete delivery");
  await p.click(".trail>a");
  check((await p.inputValue("#query")) === "R01", "restored catalog");
  await p.fill("#query", "K19");
  await p.click(".item");
  await p.waitForSelector(".blocked");
  check(!(await p.locator("#save").count()), "blocked has no release");
  await go(p, "matrix", "#matrixDetail");
  await p.click("[data-row='23']");
  check((await p.innerText("#matrixDetail")).includes("KBD-12"), "matrix index");
  await go(p, "study/history", ".metrics");
  for (const tab of ["model", "cost", "reach"]) {
    await p.click("[data-section=" + tab + "]");
    await verify(p, "study " + tab);
    await capture(p, tab);
  }
}

async function assembly(p: Page) {
  await go(p, "assembly/board", "#space canvas");
  await p.waitForFunction(
    () => document.querySelector("#space")?.getAttribute("data-visible") === "15",
  );
  await p.selectOption("#object", "k3");
  await p.check("#solo");
  check((await p.getAttribute("#space", "data-visible")) === "2", "isolation");
  await p.uncheck("#solo");
  await p.uncheck("[data-layer=cap]");
  check((await p.getAttribute("#space", "data-visible")) === "9", "layer toggle");
  await p.check("[data-layer=cap]");
  await p.check("#clear");
  await range(p, "unfold", 85);
  await range(p, "sweep", 64);
  await capture(p, "cutaway", ".stage");
  await p.click("#reset");
  await p.click("#top");
  await p.click("#front");
  await p.click("#back");
  await p.click("#home");
  await p.locator("canvas").focus();
  await p.keyboard.press("ArrowDown");
  await p.keyboard.press("Home");
  await range(p, "time", 100);
  check((await p.innerText("#position")).includes("3.8 / 3.8"), "travel limit");
  await p.click("#animate");
  await p.waitForFunction(
    () => Number(document.querySelector<HTMLInputElement>("#time")?.value) < 100,
  );
  await p.click("#animate");
  await p.click("#native");
  await p.waitForSelector(".mesh");
  await p.click("#top");
  await capture(p, "native", ".stage");
  check((await p.innerText("#visual-key")).includes("GLB"), "glTF import");
  await p.click("#native");
  await p.click("#center");
  await p.click("[data-record=bom]");
  await p.locator("[data-part='PLATE']").first().click();
  check((await p.inputValue("#object")) === "PLATE", "bill of materials");
  await p.click("[data-record=drawing]");
  await p.waitForFunction(
    () => document.querySelector<HTMLImageElement>("img.sheet")?.naturalWidth,
  );
  await p.click("[data-record=geometry]");
  check((await p.locator("[data-part]").count()) === 15, "geometry rows");
  const art = unzipSync(new Uint8Array(await download(p, "#exchange")));
  check(
    [
      "matrix.glb",
      "matrix.step",
      "matrix.kicad_pcb",
      "lib/LICENSE-MIT",
      "plate/plate.dxf",
      "plate/plate.step",
    ].every((k) => art[k]),
    "native files",
  );
  const summary = JSON.parse((await download(p, "#report")).toString());
  check(summary.boxes.length === 15 && summary.checks.length === 166, "export report");
  await go(p, "assembly/board/negative", "#bad");
  check((await p.locator("#details .status").innerText()).includes("未通过"), "keyboard faults");
  await p.click("#bad");
  await go(p, "assembly/facility", "#event");
  await p.waitForFunction(
    () => document.querySelector("#space")?.getAttribute("data-visible") === "43",
  );
  await p.selectOption("#event", "B1");
  await range(p, "time", 97);
  check((await p.innerText("#position")).includes("480 s"), "recovery curve endpoint");
  await capture(p, "recovery", "#replay");
  await p.selectOption("#object", "UPS-A");
  check((await p.innerText("#details")).includes("没有直接绑定"), "no authority");
  await p.click("#reset");
  const bim = unzipSync(new Uint8Array(await download(p, "#exchange")));
  check(!!bim["service.ifc"] && !!bim["readback.json"], "IFC download");
  await go(p, "assembly/facility/negative", "#bad");
  check(
    !(await p.locator("#time,#exchange").count()) &&
      !!(await p.locator(".summary-row .indeterminate").count()),
    "indeterminate without inferred series",
  );
  for (const k of ["A1", "B1", "A2", "B2"]) {
    await p.selectOption("#event", k);
    check(
      !(await p.locator(".series").count()) &&
        !!(await p.locator("#details .indeterminate").count()),
      "negative transient " + k,
    );
  }
  metrics.geometries += 4;
}
async function sizes(p: Page, w: number) {
  const sample = w === 1440 || w === 390 || w === 800;
  await p.setViewportSize({ width: w, height: w >= 1000 ? 930 : w === 720 ? 450 : 844 });
  await p.emulateMedia({
    colorScheme: w === 390 || w === 720 ? "dark" : "light",
    reducedMotion: "reduce",
  });
  const paths = [
    ["study", ".metrics"],
    ["catalog/launch", ".item"],
    ["matrix", "#matrixDetail"],
    ["library/R01/transfer/initial", ".rack-grid"],
    ["library/K01/fixture", ".contacts"],
    ["library/P10/thermal", ".modules"],
    ["library/N05/fixture", ".contacts"],
    ["library/A01/fabric", ".lane-group"],
    ["library/R01/diagnose-transfer", ".end-grid"],
    ["library/V60009", ".blocked"],
    ["assembly/board", "#native"],
    ["assembly/facility", "#event"],
  ];
  for (const [id, sel] of paths) {
    await go(p, id, sel);
    await verify(p, id);
    if (
      sample &&
      [
        "study",
        "catalog/launch",
        "matrix",
        "library/K01/fixture",
        "library/R01/transfer/initial",
        "assembly/facility",
        "assembly/board",
      ].includes(id)
    ) {
      await capture(p, id.replaceAll("/", "-") + "-" + w);
    }
  }
  if ([1440, 390, 720, 320].includes(w)) await reader(p, w);
  metrics.layouts.push(w);
}
try {
  const p = await browser.newPage({ viewport: { width: 1440, height: 930 }, colorScheme: "light" });
  await open(p);
  await workflows(p);
  console.log("workflows", metrics.comparisons);
  await assembly(p);
  console.log("assembly", metrics.comparisons);
  save("partial.json");
  for (const width of [1440, 800, 720, 390, 320, 1024, 1180, 530, 900]) {
    await sizes(p, width);
    console.log(width, metrics.comparisons, metrics.issues.length);
    save("partial.json");
  }
  await p.click("#theme");
  check((await p.getAttribute("html", "data-theme")) === "dark", "theme toggle");
  await p.close();
  const other = await launch(false);
  try {
    const fallback = await other.newPage();
    await open(fallback);
    await go(fallback, "assembly/board", ".flat");
    check(
      !(await fallback.locator(".stage canvas").count()) &&
        (await fallback.innerText("#visual-key")).includes("平面投影"),
      "WebGL fallback",
    );
    await fallback.close();
  } finally {
    await other.close();
  }
  const source = readFileSync(site, "utf8");
  const broken = source.replace(
    /("K01\/fixture":")([A-Za-z0-9+/])/,
    (_, prefix, c) => prefix + (c === "X" ? "Y" : "X"),
  );
  check(source !== broken, "packet changed");
  const file = join(dir, "fault.html");
  writeFileSync(file, broken);
  const fault = await browser.newPage();
  await fault.goto(pathToFileURL(file).href + "#library/K01/fixture");
  await fault.waitForSelector("#invalid-review[role=alert]");
  metrics.visits++;
  check(
    (await fault.innerText("[role=alert]")).includes("无法校验") &&
      !(await fault.locator("#save:enabled,.status,table,button,a").count()),
    "corrupt bundle rejected",
  );
  await fault.close();
} catch (e) {
  issue(String(e).slice(0, 550));
  throw e;
} finally {
  await browser.close();
  rmSync(dir, { recursive: true, force: true });
  save("flows.json");
  console.log(
    JSON.stringify({
      ...metrics,
      captures: Object.keys(metrics.captures).length,
      issues: metrics.issues.slice(0, 3),
    }).slice(0, 1300),
  );
  if (metrics.issues.length) process.exitCode = 1;
}
