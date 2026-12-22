/** Offline Google Chrome. Compare displayed projections and downloaded evidence with a separate sealed source. */
import { chromium, type Page } from "playwright-core";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve, join } from "node:path";
import { pathToFileURL } from "node:url";
const [site, study, dest] = Bun.argv.slice(2);
if (!dest) throw Error("usage: bun audit_studies.ts page designs-directory audit-directory");
const meta = JSON.parse(readFileSync(join(study, "designs.receipt.json"), "utf8"));
const sha = (file: string) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(readFileSync(file)).digest("hex");
if (sha(join(study, "designs.json")) !== meta.digest) throw Error("Missing projection");
const db = JSON.parse(readFileSync(join(study, "designs.json"), "utf8"));
const evidence = JSON.parse(
  readFileSync(
    join(import.meta.dir, "../../../benchmarks/transfer/evidence/reporting/summary.json"),
    "utf8",
  ),
);
const chrome = await chromium.launch({
  headless: true,
  executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  args: ["--disable-webgl"],
});
const base = pathToFileURL(resolve(site)).href;
mkdirSync(join(dest, "exports"), { recursive: true });
const log = {
  format: "texsys.review.interaction/1",
  browser: chrome.version(),
  page: sha(site),
  data: meta.digest,
  assertions: 0,
  layouts: [] as number[],
  captures: {} as Record<string, string>,
  exports: {} as Record<string, string>,
  problems: [] as string[],
  placements: [] as number[],
  downloads: 0,
  checked: 0,
};
const requireMatch = (ok: unknown, label: string) => {
  log.assertions++;
  if (!ok) {
    log.problems.push(label);
    if (log.problems.length < 10) console.error(label);
  }
};
async function capture(p: Page, name: string, selector?: string) {
  const path = join(dest, name + ".png");
  if (selector) await p.locator(selector).screenshot({ path });
  else await p.screenshot({ path });
  log.captures[name] = sha(path);
}
async function save(p: Page, target: string, id: string) {
  // Chrome rate-limits bursts of downloads, even with a fresh gesture per file.
  await Bun.sleep(360);
  console.log("download", id);
  const [file] = await Promise.all([p.waitForEvent("download"), p.click(target)]);
  const path = join(dest, id.startsWith("case-") ? "exports" : "", id + ".json");
  await file.saveAs(path);
  log.exports[id] = sha(path);
  log.downloads++;
  return JSON.parse(readFileSync(path, "utf8"));
}
async function start(width: number, height: number, touch = false) {
  const p = await chrome.newPage({
    viewport: { width, height },
    colorScheme: touch ? "dark" : "light",
    hasTouch: touch,
    reducedMotion: "reduce",
    deviceScaleFactor: 1,
  });
  p.on("pageerror", (e) => requireMatch(false, "uncaught " + e.message.slice(0, 165)));
  p.on("console", (m) => {
    if (m.type() === "error") requireMatch(false, "console " + m.text().slice(0, 180));
  });
  p.setDefaultTimeout(13000);
  await p.route(/https?:\/\//, (r) => {
    requireMatch(false, "external");
    return r.abort();
  });
  await p.goto(base);
  await p.waitForSelector(".x-metrics");
  return p;
}
async function verify(p: Page, where: string) {
  const issues = await p.evaluate(() => {
    const panels = Array.from(
      document.querySelectorAll<HTMLElement>(
        ".page,.panel,.x-head,.x-projection,.x-source,.x-cells,.x-sources,.x-rack,.x-bus,.x-attempts,.x-statrow,.x-measure,.x-pick,.x-choose,.x-index,.x-domain,.x-title,.x-compare,.x-toolbar,.x-hash,.x-replay-choice,.x-chips,.x-attacks,.x-metrics,.x-log td,.x-log th",
      ),
    );
    const overflow = panels
      .filter((r) => r.clientWidth && r.scrollWidth > r.clientWidth + 2)
      .map((r) => r.className || r.tagName);
    if (document.documentElement.scrollWidth > innerWidth + 1) overflow.push("document");
    const unlabeled = Array.from(
      document.querySelectorAll<HTMLElement>(
        "#x-main button,#x-main a,#x-main select,#x-main input",
      ),
    ).filter(
      (el) =>
        !(el.getAttribute("aria-label") || el.closest("label")?.innerText || el.innerText.trim()),
    );
    const invalid = /NaN|undefined|\[object Object\]|Infinity|桩数据|占位符|口径说明/.test(
      document.body.innerText,
    );
    return { overflow, invalid, unlabeled: unlabeled.length };
  });
  requireMatch(!issues.overflow.length, where + " overflow " + issues.overflow.join(","));
  requireMatch(!issues.invalid, where + " invalid visible value");
  requireMatch(!issues.unlabeled, where + " unlabeled control");
}
async function route(p: Page, location: string, selector: string) {
  await p.evaluate((hash) => {
    window.location.hash = hash;
  }, location);
  await p.waitForFunction(
    ([hash, sel]) => window.location.hash.slice(1) === hash && document.querySelector(sel) != null,
    [location, selector],
  );
  await p.evaluate(() => document.fonts.ready.then(() => 0));
}
async function compare(p: Page, task: string, role: string) {
  const basis = db.subjects[task],
    unit = db.exercises[task],
    entry = unit.views[role],
    display = db.media[entry.view];
  const view = await p.evaluate(() => ({
    title: document.querySelector("#x-title")?.textContent,
    code: document.querySelector("#x-decision")?.textContent,
    conditions: Array.from(document.querySelectorAll("#x-view [data-fact]")).map((el) => [
      el.getAttribute("data-fact"),
      el.className,
      el.children[1].textContent,
      el.children[2].textContent,
    ]),
    pieces: Array.from(document.querySelectorAll(".x-rack")).map((el) => [
      el.querySelectorAll(".x-installed").length,
      el.querySelectorAll(".x-expand").length,
    ]),
    rackFacts: Array.from(document.querySelectorAll(".x-rack")).map((el) => ({
      head: el.querySelector(".x-free")?.textContent,
      mass: el.querySelector(".x-mass")?.textContent,
      excess: el.querySelector(".x-over")?.textContent,
      tooHigh: !!el.querySelector(".x-free.x-loss"),
      tooHeavy: !!el.querySelector(".x-mass.x-loss"),
      scale: (el.querySelector(".x-reserve") as HTMLElement).style.bottom,
    })),
    channels: Array.from(document.querySelectorAll(".x-bus .x-chips b")).map((el) =>
      Number(el.textContent?.slice(1)),
    ),
    controls: document.querySelector(".x-verdict")?.textContent,
  }));
  requireMatch(
    view.title === basis.label && entry.decision === view.code,
    "wrong exercise " + task + " " + role,
  );
  requireMatch(view.conditions.length === display.checks.length, "check count");
  const names: Record<string, string> = {
    item: "台",
    half_U: "U",
    g: "kg",
    address: "个",
    tick: "周期",
    channel: "路",
  };
  function measure(v: number, unit: string) {
    return (
      (v / (unit === "g" ? 1000 : unit === "half_U" ? 2 : 1)).toLocaleString("zh-CN", {
        maximumFractionDigits: 3,
      }) +
      " " +
      names[unit]
    );
  }
  for (const [i, r] of (display.racks ?? []).entries()) {
    const card = view.rackFacts[i];
    requireMatch(
      card?.head ===
        (r.headroom < 0 ? "超出" : "剩余") + " " + measure(Math.abs(r.headroom), "half_U") &&
        card?.mass === measure(r.after_second, "g") &&
        card.tooHigh === r.headroom < 0 &&
        card.tooHeavy === r.weight_left < 0 &&
        card.excess === (r.weight_left < 0 ? "超重 " + measure(-r.weight_left, "g") : undefined),
      "misattributed mass or space failure " + task + " " + role + " " + i,
    );
    const scale = Math.max(
      ...display.racks.map((v: any) => Math.max(v.height, (v.first + v.added) * v.size)),
    );
    requireMatch(
      Math.abs(parseFloat(card.scale) - (100 * (r.height - r.top)) / scale) < 0.001,
      "inconsistent scale",
    );
  }
  for (const [i, r] of display.checks.entries()) {
    const a = view.conditions[i];
    const text =
      r.minimum === r.maximum
        ? "= " + measure(r.minimum, r.unit)
        : r.minimum != null
          ? "≥ " + measure(r.minimum, r.unit)
          : "≤ " + measure(r.maximum, r.unit);
    requireMatch(
      a &&
        a[0] === r.id &&
        a[1] === "x-check-" + r.status &&
        a[2] === measure(r.value, r.unit) &&
        a[3] === text,
      "wrong criterion " + task + "/" + role + "/" + r.id + " " + String(a),
    );
    log.checked++;
  }
  requireMatch(
    display.status === "fail"
      ? view.controls?.includes("未通过") && !view.controls.includes("成本指数")
      : view.controls?.includes("通过") && view.controls.includes(String(display.quality.value)),
    "missing verdict",
  );
  const plan =
    basis.family === "racksteps"
      ? [...view.pieces.map((k) => k[0]), ...view.pieces.map((k) => k[1])]
      : view.channels;
  requireMatch(plan.join(",") === display.plan.join(","), "wrong rack or bus geometry " + role);
}
async function workflows(p: Page) {
  await verify(p, "home");
  // Start with the actual filter and its results in view. Playwright will
  // otherwise auto-scroll a partially visible button before the first click.
  await p
    .locator(".x-sources")
    .evaluate((el) => el.scrollIntoView({ block: "center", behavior: "instant" }));
  const startScroll = await p.evaluate(() => window.scrollY);
  const at = await p.locator(".x-sources").boundingBox();
  for (const f of ["dev", "first", "second", "all"]) {
    await p.click("[data-period=" + f + "]");
    const current =
      f === "all" ? evidence.catalogues.totals : evidence.catalogues.phases[f].sources;
    for (const kind of ["rack", "device", "keyboard"]) {
      const shown = await p.locator("[data-source=" + kind + "] .x-major").innerText();
      requireMatch(
        shown.replaceAll(",", "").includes(String(current[kind].tasks)) &&
          shown.replaceAll(",", "").includes(String(current[kind].n)),
        "source count " + f + kind,
      );
    }
    const pos = await p.locator(".x-sources").boundingBox();
    log.placements.push(
      Math.max(
        Math.abs(at!.x - pos!.x),
        Math.abs(at!.y - pos!.y),
        Math.abs(at!.height - pos!.height),
        Math.abs(at!.width - pos!.width),
        Math.abs(startScroll - (await p.evaluate(() => window.scrollY))),
      ),
    );
    requireMatch(log.placements.at(-1) === 0, "coverage shifted");
  }
  await p.click("[data-lane=directbanks]");
  requireMatch((await p.locator(".x-gap").count()) === 2, "no new classes");
  await p.fill("#x-term", "not-a-real-version");
  requireMatch(
    (await p.innerText("[data-rows]")).includes("没有匹配"),
    "missing search empty state",
  );
  await p.fill("#x-term", "V31");
  requireMatch(
    (await p.locator("[data-rows] tr").count()) ===
      evidence.rows.filter((r: any) => r.version === 31).length,
    "source filter",
  );
  const report = await save(p, "#save-scope", "coverage");
  requireMatch(
    report.run_count === evidence.trials.invocations &&
      report.counts.length === evidence.rows.length,
    "wrong report",
  );
  await p.click('[data-source="device"]');
  await p.waitForSelector("#x-choice");
  for (const kind of ["device", "rack", "keyboard"]) {
    await p.selectOption("#x-kind", kind);
    await p.selectOption("#x-mode", "ready");
    await p.selectOption("#x-phase", "all");
    const id = await p.inputValue("#x-item");
    const title = await p.innerText("#x-title");
    await p.click("#x-next");
    requireMatch(id !== (await p.inputValue("#x-item")), "next");
    await p.click("#x-prev");
    requireMatch(title === (await p.innerText("#x-title")), "previous");
    await p.click(".x-provenance summary");
    requireMatch(
      (await p.innerText(".x-provenance")).includes(db.subjects[id].raw),
      "source linkage",
    );
    for (const role of Object.keys(db.exercises[id].views)) {
      await p.selectOption("#x-choice", role);
      await compare(p, id, role);
      const record = await save(p, "#x-export", "case-" + kind + "-" + role);
      requireMatch(
        record.source.id === id &&
          record.key === role &&
          record.choice.decision === db.exercises[id].views[role].decision,
        "download mismatch",
      );
    }
    await p.selectOption("#x-choice", "reference");
    await p.locator("[data-location=B]").focus();
    await p.keyboard.press("Space");
    requireMatch(
      (await p.getAttribute("[data-location=B]", "aria-pressed")) === "true",
      "space key",
    );
    await p.keyboard.press("Shift+Tab");
    await p.keyboard.press("Enter");
    requireMatch(
      (await p.getAttribute("[data-location=A]", "aria-pressed")) === "true",
      "keyboard activation",
    );
    await capture(p, "design-" + kind, ".x-projection");
    await p.selectOption("#x-mode", "blocked");
    const blocked = await save(p, "#x-export", "case-" + kind + "-blocked");
    requireMatch(
      !blocked.profile &&
        !blocked.choice &&
        blocked.source.status === "indeterminate" &&
        !(await p.locator("#x-choice").count()),
      "unearned release",
    );
    await p.selectOption("#x-mode", "ready");
  }
  await p.selectOption("#x-kind", "all");
  await p.selectOption("#x-mode", "all");
  await p.fill("#x-jump", String(db.counts.raw));
  await p.press("#x-jump", "Enter");
  requireMatch(
    (await p.inputValue("#x-item")) === Object.keys(db.subjects).at(-1) &&
      (await p.isDisabled("#x-next")),
    "last item",
  );
  await p.fill("#x-jump", String(db.counts.raw + 1));
  await p.press("#x-jump", "Enter");
  requireMatch((await p.inputValue("#x-jump")) === String(db.counts.raw), "invalid position");
  await p.fill("#x-jump", "1");
  await p.press("#x-jump", "Enter");
  requireMatch(
    (await p.inputValue("#x-item")) === Object.keys(db.subjects)[0] &&
      (await p.isDisabled("#x-prev")),
    "first item",
  );
  await p.selectOption("#x-mode", "one");
  requireMatch(
    (await p.innerText("#x-case-count")).endsWith("/ " + db.counts.classes),
    "distinct classes",
  );
  let n = 0;
  for (const key of await p
    .locator("#x-item option")
    .evaluateAll((nodes) => nodes.map((el) => (el as HTMLOptionElement).value))) {
    await p.selectOption("#x-item", key);
    for (const role of Object.keys(db.exercises[key].views)) {
      await p.selectOption("#x-choice", role);
      await compare(p, key, role);
      n++;
    }
  }
  console.log("views", n, log.checked, log.problems.length);
  await p.selectOption("#x-mode", "miss");
  const missed = Object.values<any>(db.exercises).filter(
    (ex) => db.media[ex.views.uniform.view].status === "fail",
  ).length;
  requireMatch(
    (await p.innerText("#x-case-count")).endsWith("/ " + missed),
    "fixed plan counterexamples",
  );
  await p.selectOption("#x-choice", "uniform");
  await capture(p, "misleading", ".x-projection");
  await p.selectOption("#x-kind", "keyboard");
  requireMatch(await p.locator("#x-clear").isVisible(), "missing disputed keyboard");
  await p.click("#x-clear");
  await p.fill("#x-search", "<svg onload=unused>");
  requireMatch(
    !(await p.locator("#x-export").count()) && (await p.locator("#x-clear").isVisible()),
    "search isolation",
  );
  await p.click("#x-clear");
  await p.fill("#x-search", "Arista");
  requireMatch((await p.innerText("#x-title")).toLowerCase().includes("arista"), "search");
  await p.click('a[href="#study/repeats"]');
  await p.waitForSelector("#x-question");
  for (const a of ["direct", "program"]) {
    await p.click('[data-arm="' + a + '"]');
    for (const k of Object.keys(evidence.issuance.repetitions.groups)) {
      await p.click('[data-scope="' + k + '"]');
      const ids = await p
        .locator("#x-question option")
        .evaluateAll((nodes) => nodes.map((n) => (n as HTMLOptionElement).value));
      const answers = JSON.parse(
        readFileSync(
          join(
            import.meta.dir,
            "../../../benchmarks/transfer/evidence/transfer-30/repeatability.json",
          ),
          "utf8",
        ),
      ).records[k];
      for (const id of ids) {
        await p.selectOption("#x-question", id);
        const stats = answers[id].arms[a].history;
        const text = await p.locator(".x-attempts section").allTextContents();
        requireMatch(
          Object.values<any>(stats).every(
            (v, i) => text[i].includes(v.record.decision) && text[i].includes(v.record.merit),
          ),
          "repeat evidence",
        );
      }
    }
  }
  await p.click("[data-scope=power-channels]");
  await capture(p, "repeat");
  const repeated = await save(p, "#x-chain", "repeated");
  requireMatch(Object.keys(repeated.history.history).length === 3, "wrong repeat");
  await p.click('a[href="#study/replay"]');
  await p.selectOption("#x-run-filter", "29");
  const current = evidence.trials.series.filter((r: any) => r.version === 29);
  requireMatch((await p.locator("#x-runs tr").count()) === current.length, "isolated history");
  const file = await save(p, "#x-runs tr:first-child button", "harbor");
  requireMatch(file.seal === evidence.inputs[file.receipt], "changed seal");
}
async function sizes(p: Page, w: number) {
  await p.setViewportSize({ width: w, height: w === 720 ? 450 : w >= 1000 ? 900 : 844 });
  const take = w === 1440 || w === 390 || w === 720;
  await p.emulateMedia({ colorScheme: w <= 720 ? "dark" : "light", reducedMotion: "reduce" });
  for (const [id, sel, name] of [
    ["study/coverage", ".x-major", "home"],
    ["study/choices/device/all", "#x-choice", "device"],
    ["study/choices/keyboard/all", "#x-choice", "keyboard"],
    ["study/repeats", "#x-question", "repeat"],
    ["study/replay", "#x-runs", "runs"],
  ]) {
    await route(p, id, sel);
    if (id.includes("choices")) await p.locator("#x-view").scrollIntoViewIfNeeded();
    await verify(p, id + " " + w);
    if (take && name === "device") await capture(p, "choose-" + w, ".x-choose");
    if (take) await capture(p, name + "-" + w);
  }
  log.layouts.push(w);
}
try {
  const p = await start(1440, 900);
  await workflows(p);
  for (const w of [1440, 800, 720, 390, 320, 1024, 1180, 530, 900, 375, 567]) {
    await sizes(p, w);
    console.log(w, log.problems.length);
  }
  await p.close();
  const phone = await start(390, 844, true);
  await phone.tap("[data-source=keyboard]");
  await phone.waitForSelector("#x-choice");
  await phone.tap("[data-location=B]");
  requireMatch((await phone.getAttribute("[data-location=B]", "aria-pressed")) === "true", "touch");
  await phone.tap("#x-next");
  await phone.tap(".x-provenance summary");
  requireMatch(await phone.locator(".x-provenance[open]").count(), "touch record");
  await phone.close();
} catch (e) {
  requireMatch(false, String(e).slice(0, 440));
  console.error(e);
} finally {
  await chrome.close();
  writeFileSync(join(dest, "audit.json"), JSON.stringify(log, null, 2) + "\n");
  console.log(log.assertions, log.checked, log.problems.length);
}
if (log.problems.length) process.exitCode = 1;
