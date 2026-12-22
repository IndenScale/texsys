/** Exercise the offline product and compare the DOM and browser exports against sealed data. */
import { chromium, type Page } from "playwright-core";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { resolve, join } from "node:path";
import { pathToFileURL } from "node:url";
const [site, source, dir, subset] = Bun.argv.slice(2);
const hash = (path: string) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(readFileSync(path)).digest("hex");
const read = (path: string) => JSON.parse(readFileSync(path, "utf8"));
const root = resolve(import.meta.dir, "../../../benchmarks/transfer/evidence");
const book = read(join(root, "delivery/lineage/manifest.json"));
const record = read(join(root, "reporting/summary.json"));
const catalog = read(join(source, "catalog.json"));
if (
  hash(join(source, "catalog.json")) !== book.catalog ||
  hash(join(root, "reporting/summary.json")) !== book.summary
)
  throw Error("Study was modified");
const browser = await chromium.launch({
  executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  headless: true,
  args: ["--disable-webgl"],
});
const base = pathToFileURL(resolve(site)).href;
mkdirSync(join(dir, "exports"), { recursive: true });
const result = {
  format: "texsys.lineage.chrome/1",
  page: hash(site),
  checker: hash(import.meta.path),
  version: browser.version(),
  checks: 0,
  errors: [] as string[],
  captures: {} as Record<string, string>,
  downloads: {} as Record<string, string>,
  widths: [] as number[],
};
function expect(v: unknown, label: string) {
  result.checks++;
  if (!v) {
    result.errors.push(label);
    console.error(label);
  }
}
async function audit(p: Page, label: string, capture = false) {
  const errors = await p.evaluate(() => {
    const oversized = Array.from(
      document.querySelectorAll<HTMLElement>(
        ".l-summary,.l-dashboard,.l-detail,.l-stage,.l-wrap,.l-result,.l-index,.l-roles,.l-head,.l-zones,.l-progress,.l-tools,.l-plan,.l-numbers,.l-diagram,.l-motion,.l-form,.l-roles button,.l-tools button,.l-wrap select,.l-blueprints,.l-cables,.l-checks,.l-path,.l-heading,.l-facts",
      ),
    )
      .filter(
        (r) =>
          r.getClientRects().length && r.scrollWidth > r.clientWidth + 2 && r.tagName !== "SELECT",
      )
      .map((r) => r.className + " " + r.scrollWidth + "/" + r.clientWidth);
    const noNames = Array.from(document.querySelectorAll<HTMLElement>("button,a[href]")).filter(
      (r) => !r.getAttribute("aria-label") && !r.innerText.trim() && r.getClientRects().length,
    );
    const ids = Array.from(document.querySelectorAll("[id]")).map((r) => r.id);
    return [
      document.documentElement.scrollWidth > innerWidth ? "page overflow" : "",
      ...oversized,
      noNames.length ? "no name" : "",
      ids.length !== new Set(ids).size ? "duplicate id" : "",
      "",
    ].filter(Boolean);
  });
  expect(!errors.length, label + " " + errors.join(", "));
  if (capture) {
    const f = join(dir, label + ".png");
    await p.screenshot({ path: f });
    result.captures[label] = hash(f);
  }
}
async function open(width: number, height: number) {
  result.widths.push(width);
  const p = await browser.newPage({
    viewport: { width, height },
    hasTouch: width < 768,
    reducedMotion: "reduce",
    colorScheme: width < 768 ? "dark" : "light",
    deviceScaleFactor: 1,
  });
  p.on("pageerror", (e) => expect(false, e.message));
  p.on("console", (m) => {
    if (m.type() === "error") expect(false, m.text().slice(0, 155));
  });
  await p.route(/https?:\/\//, (r) => {
    expect(false, "remote");
    return r.abort();
  });
  p.setDefaultTimeout(10000);
  await p.goto(base);
  await p.waitForSelector("[data-card=keyboard]");
  return p;
}
const kind = (r: any) =>
  r.version === 43
    ? "planes"
    : r.version === 45
      ? "publication"
      : r.kind === "qmk" || r.kind === "wireless"
        ? "keyboard"
        : "dispatch";
function cohort(k: string, p: string) {
  return Object.values<any>(catalog.groups).filter(
    (v) => kind(v) === k && (p === "all" || (p === "blind" ? v.phase !== "dev" : p === v.phase)),
  );
}
async function numbers(p: Page, lane: string, phase: string) {
  const a = cohort(lane, phase),
    fresh = a.filter((r) => r.links.length);
  const stats = [
    a.length,
    a.filter((r) => r.prior).length,
    fresh.length,
    fresh.filter((r) => !r.prior).length,
    a.filter((r) => r.prior || r.links.length).length,
    new Set(a.flatMap((r) => r.links.map((l: any) => l.scope + "/" + l.form))).size,
  ];
  const actual = (await p.locator("#l-totals b").allTextContents()).map((v) =>
    Number(v.replaceAll(",", "")),
  );
  expect(stats.join() === actual.join(), "totals " + lane + phase);
}
let cache = "",
  pack: any;
function packet(id: string) {
  const part = catalog.index[id];
  if (cache !== part) {
    cache = part;
    const path = join(source, part + ".json");
    if (hash(path) !== book.parts[part]) throw Error("Stale packet");
    pack = read(path);
  }
  return pack[id];
}
const origin = (p: Page) => p.getAttribute("[data-origin]", "data-origin");
const exact = (a: unknown, b: unknown): boolean => JSON.stringify(a) === JSON.stringify(b);
async function exportDoc(p: Page, label: string) {
  await Bun.sleep(380);
  const [f] = await Promise.all([p.waitForEvent("download"), p.click("#l-export")]);
  const dest = join(dir, "exports", label + ".json");
  await f.saveAs(dest);
  const obj = read(dest);
  result.downloads[label] = hash(dest);
  expect(
    obj.group.uid === (await origin(p)) &&
      exact(obj.group, catalog.groups[obj.group.uid]) &&
      obj.receipt === record.inputs[obj.group.receipt],
    label + " group",
  );
  return obj;
}
async function focus(p: Page, tag: string) {
  const loc = p.locator(tag);
  await loc.evaluate((r) => r.scrollIntoView({ block: "center", behavior: "instant" }));
}
async function grade(p: Page, scope: string, shouldSave: boolean) {
  const key = (await origin(p))!;
  const entry = catalog.groups[key].links.find((r: any) => r.scope === scope);
  const original = packet(entry.id);
  const names = Object.keys(original.options);
  expect((await p.locator("[data-plan]").count()) === names.length, "actions " + scope);
  for (const name of names) {
    const proof = original.options[name],
      label = scope + "-" + name;
    await p.click("[data-plan=" + name + "]");
    expect(
      (await p.getAttribute("[data-verdict]", "data-verdict")) === proof.decision.status,
      label + " verdict",
    );
    expect(
      (await p.locator("tr[data-rule]").count()) === proof.decision.checks.length,
      label + " rows",
    );
    const grades = (await p.locator(".l-result b").allInnerTexts()).map((t) =>
      t.replaceAll(",", ""),
    );
    const value = proof.decision.quality?.value;
    expect(
      grades[3] === String(proof.decision.reward) &&
        grades[1] ===
          (value == null
            ? "未计分"
            : scope === "dualfeed"
              ? String(value / 1000) + " kg"
              : String(value)),
      label + " quality",
    );
    if (scope === "declared") {
      await p.selectOption("#l-variant", String(proof.view.layouts.length - 1));
      expect(
        (await p.locator("[data-position]").count()) ===
          original.item.profile.recipe.observed.variants.at(-1).length,
        label + " positions",
      );
      await p.click("[data-position='1']");
      expect((await p.inputValue("#l-key")) === "1", label + " hit");
      await p.click("#l-forward");
      await p.locator("#l-step").press("End");
      expect(
        (await p.inputValue("#l-step")) === String(proof.view.layouts.at(-1).program.length - 1),
        label + " step",
      );
      const visible = async (i: number) =>
        p.locator('[data-position="' + i + '"]').evaluate((el) => {
          const full = el.closest(".a-figure")!.getBoundingClientRect(),
            actual = el.getBoundingClientRect();
          return actual.left >= full.left - 1 && actual.right <= full.right + 1;
        });
      const last = proof.view.layouts.at(-1).program.at(-1);
      if (last[0] !== "change") expect(await visible(last[1]), label + " step visible");
      await p.selectOption("#l-key", "0");
      expect(await visible(0), label + " left key visible");
      await p.selectOption(
        "#l-key",
        String(original.item.profile.recipe.observed.variants.at(-1).length - 1),
      );
      expect(
        await visible(original.item.profile.recipe.observed.variants.at(-1).length - 1),
        label + " right key visible",
      );
      expect(
        (await p.locator("#l-motion .a-glance").innerText()).includes(
          "布局 " + proof.view.layouts.length + " ·",
        ),
        label + " identified variant",
      );
      await p.click("#l-back");
      if (name === "alias")
        await p.selectOption(
          "#l-variant",
          String(proof.view.layouts.findIndex((v: any) => v.missed.length)),
        );
    }
    if (scope === "joint" && name !== "overbook") {
      for (let i = 0; i < 4; i++) {
        await p.click('[data-zone="' + i + '"]');
        expect(
          (await p.getAttribute("[data-deficit]", "data-deficit")) ===
            String(proof.view.states[i].deficit),
          label + " lost " + i,
        );
      }
      if (name === "reduced") {
        const i = proof.view.states.findIndex((r: any) => r.deficit);
        await p.click('[data-zone="' + i + '"]');
      }
    }
    if (scope === "cabinet") {
      for (const n of [1, 2]) {
        await p.click('[data-loss="' + n + '"]');
        for (const k of ["A", "B"]) {
          const r = proof.decision.checks.find((c: any) => c.rule === k + "/after_loss_" + n);
          expect(
            (await p.innerText("[data-survive=" + k + "] b")) === r.value + " 份",
            label + " loss" + n + k,
          );
        }
      }
    }
    if (shouldSave) {
      const obj = await exportDoc(p, label);
      expect(
        obj.role === name && exact(obj.item, original.item) && exact(obj.result, proof),
        label + " downloaded wrong result",
      );
    }
    await focus(p, ".l-diagram");
    await audit(
      p,
      label + "-" + p.viewportSize()!.width,
      ["alias", "nominal", "reduced", "deficit"].includes(name),
    );
  }
}

async function journey(width: number, height: number) {
  const p = await open(width, height);
  const main = width > 1100;
  await audit(p, "initial-" + width, true);
  for (const period of ["dev", "all", "first", "second", "blind"]) {
    await p.click("[data-discovery=" + period + "]");
    for (const lane of ["keyboard", "publication", "planes"]) {
      const rows = cohort(lane, period);
      const text = await p.locator("[data-card=" + lane + "] .l-big").innerText();
      expect(
        text.replace(/[,\s]/g, "") ===
          rows.filter((v) => v.links.length).length + "/" + rows.length,
        "cohort " + period + lane,
      );
    }
  }
  await p.click("[data-card=keyboard] a:first-child");
  await p.waitForSelector("#l-motion");
  await numbers(p, "keyboard", "blind");
  const id = await origin(p);
  await p.click("#l-next");
  expect((await origin(p)) !== id, "advance");
  await p.click("#l-prev");
  expect((await origin(p)) === id, "previous");
  await audit(p, "keyboard-" + width, true);
  await grade(p, "declared", main);
  await p.selectOption("#l-stage", "second");
  await numbers(p, "keyboard", "second");
  expect((await p.locator(".l-none").count()) === 1, "empty added set");
  await p.click(".l-none button");
  await p.selectOption("#l-why", "overlapping_keys");
  expect(catalog.groups[(await origin(p))!].reason === "overlapping_keys", "reason filter");
  if (main) await exportDoc(p, "unresolved");
  await p.fill("#l-query", "-not-in-this-sample-");
  expect((await p.locator("[data-origin]").count()) === 0, "stale details");
  await p.click("#l-reset");
  await numbers(p, "keyboard", "all");
  await p.fill("#l-query", id!);
  expect((await origin(p)) === id, "return to group");
  await p.click("[data-family=planes]");
  await p.selectOption("#l-stage", "first");
  await numbers(p, "planes", "first");
  await grade(p, "planes", main);
  await p.click("[data-family=dispatch]");
  await numbers(p, "dispatch", "first");
  await audit(p, "module-" + width);
  await p.click("[data-family=publication]");
  await p.selectOption("#l-stage", "blind");
  await p.selectOption("#l-state", "added");
  await numbers(p, "publication", "blind");
  await grade(p, "cabinet", main);
  await p.selectOption("#l-state", "ready");
  await p.click("#l-next");
  for (const scope of ["central", "dualfeed", "joint"]) {
    await p.click("[data-question=" + scope + "]");
    await grade(p, scope, main);
  }
  await p.click(".l-checks summary");
  await p.click(".l-provenance:not(.l-checks) summary");
  expect(
    (await p.locator(".l-provenance:not(.l-checks)").innerText()).includes(
      catalog.groups[(await origin(p))!].receipt,
    ),
    "evidence path",
  );
  await audit(p, "details-" + width);
  await p.selectOption("#l-state", "prior");
  await p.selectOption("#l-stage", "dev");
  expect(
    catalog.groups[(await origin(p))!].prior && !(await p.locator("[data-verdict]").count()),
    "old only",
  );
  if (main) await exportDoc(p, "earlier");
  await p.selectOption("#l-why", "http_404");
  await audit(p, "missing-" + width, true);
  if (main) await exportDoc(p, "missing");
  await p.close();
}
try {
  for (const [width, height] of [
    [1440, 1000],
    [390, 844],
    [820, 1050],
  ])
    if (!subset || subset === String(width)) await journey(width, height);
} catch (e) {
  result.errors.push(String(e).slice(0, 540));
  console.error(e);
} finally {
  await browser.close();
  writeFileSync(join(dir, "checks.json"), JSON.stringify(result, null, 2) + "\n", { flag: "wx" });
  console.log(
    result.checks,
    result.errors.length,
    result.widths,
    Object.keys(result.downloads).length,
  );
}
if (result.errors.length) process.exitCode = 1;
