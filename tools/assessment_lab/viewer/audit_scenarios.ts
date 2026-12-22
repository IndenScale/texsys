/** Run in full Google Chrome. Exercise issued decisions with the same controls as a reader. */
import { chromium, type Page } from "playwright-core";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
const [file, book, target, mode = "full"] = Bun.argv.slice(2);
if (!target || !["full", "controls", "all"].includes(mode))
  throw Error("Expected page, signed scenarios, output and optional mode");
type Dict = Record<string, any>;
const read = (name: string) => JSON.parse(readFileSync(name, "utf8"));
const sha = (name: string) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(readFileSync(name)).digest("hex");
const receipt = read(
  join(import.meta.dir, "../../../benchmarks/transfer/evidence/delivery/scenarios/approval.json"),
);
if (receipt.content !== sha(book) || read(file + ".json").html !== sha(file))
  throw Error("Not the signed package");
const data = read(book);
const full = data.scenarios as Record<string, Dict>;
const root = pathToFileURL(resolve(file)).href + "#study/scenarios";
const chrome = await chromium.launch({
  executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  headless: true,
  args: ["--disable-webgl"],
});
const log = {
  format: "texsys.action.interface/1",
  page: sha(file),
  source: receipt.content,
  mode,
  browser: chrome.version(),
  program: sha(import.meta.path),
  checks: 0,
  errors: [] as string[],
  cases: 0,
  roles: 0,
  states: 0,
  layouts: 0,
  rules: 0,
  widths: [] as number[],
  exports: {} as Dict,
  screens: {} as Dict,
};
const output = join(target, "designs");
mkdirSync(output, { recursive: true });
function test(value: unknown, label: string) {
  log.checks++;
  if (!value) {
    if (log.errors.length < 12) console.error(label);
    log.errors.push(label);
    if (log.errors.length > 150) throw Error("Too many deviations");
  }
}
async function start(width: number, height: number, id: string, touch = false) {
  const p = await chrome.newPage({
    viewport: { width, height },
    hasTouch: touch,
    reducedMotion: "reduce",
    colorScheme: touch ? "dark" : "light",
    deviceScaleFactor: 1,
  });
  p.on("pageerror", (e) => test(false, "page " + String(e).slice(0, 142)));
  p.on("console", (m) => {
    if (m.type() === "error") test(false, "console " + m.text().slice(0, 120));
  });
  await p.route(/https?:\/\//, (r) => {
    test(false, "offline");
    return r.abort();
  });
  p.setDefaultTimeout(16000);
  await p.goto(root + id);
  await p.waitForSelector("[data-verdict]");
  return p;
}
async function screen(p: Page, id: string, selector?: string) {
  const path = join(target, id + ".png");
  if (selector) await p.locator(selector).screenshot({ path });
  else await p.screenshot({ path });
  log.screens[id] = sha(path);
}
async function fit(p: Page, name: string) {
  const result = await p.evaluate(() => {
    const list = (selector: string) => Array.from(document.querySelectorAll<HTMLElement>(selector));
    const overflow = list(
      ".a-heading, .a-settings, .a-pick, .a-glance, .a-score, .a-pair, .a-inspect, .a-tests, .a-compare, .a-summary, .a-legend, .a-switch, .a-provenance, .a-constraints, .a-stepper, .page, .x-index, .a-now",
    )
      .filter((el) => el.offsetWidth && el.scrollWidth > el.clientWidth + 1)
      .map((v) => v.className);
    if (innerWidth + 1 < document.documentElement.scrollWidth) overflow.push("document");
    const unlabeled = list("#x-main input,#x-main select,#x-main button").filter(
      (el) =>
        !(el.getAttribute("aria-label") || el.closest("label")?.innerText || el.innerText.trim()),
    );
    const compact = list(
      ".a-pick button,.a-stepper button, .a-tests button, .a-switch button,.a-heading button,.a-selector button, .a-pick input,.a-pick select, .a-settings select",
    ).filter((el) => el.offsetWidth > 0 && (el.offsetHeight < 44 || el.offsetWidth < 44));
    return {
      overflow,
      small: innerWidth <= 750 ? compact.length : 0,
      labels: unlabeled.length,
      invalid: /NaN|undefined|Infinity|\[object Object\]|占位符|桩数据|口径说明/.test(
        document.body.innerText,
      ),
    };
  });
  test(
    !result.overflow.length && !result.small && !result.labels && !result.invalid,
    name + " " + JSON.stringify(result),
  );
}
async function save(p: Page) {
  const uid = await p.inputValue("#a-task");
  const role = (await p
    .locator('[data-role][aria-pressed="true"]')
    .getAttribute("data-role")) as string;
  const s = full[uid];
  test(p.url().endsWith("/" + uid + "/" + role), "address " + uid);
  const expected = "texsys-" + s.item.scope + "-" + uid + "-" + role + ".json";
  await Bun.sleep(380);
  const [download] = await Promise.all([p.waitForEvent("download"), p.click("#a-download")]);
  test(download.suggestedFilename() === expected, "export name " + expected);
  const local = join(output, expected);
  if (log.exports[expected]) throw Error("Repeated download");
  await download.saveAs(local);
  const got = read(local);
  test(
    got.uid === uid &&
      got.identity === data.identity &&
      got.role === role &&
      JSON.stringify(got.item) === JSON.stringify(s.item) &&
      JSON.stringify(got.result) === JSON.stringify(s.options[role]),
    "export " + expected,
  );
  log.exports[expected] = sha(local);
}
const scopes = ["joint", "paired", "declared", "clearance"];
async function controls() {
  for (const [width, height, touch] of [
    [1440, 990, false],
    [390, 844, true],
    [1024, 768, false],
    [320, 720, true],
    [768, 960, true],
  ] as const) {
    const p = await start(width, height, "", touch);
    log.widths.push(width);
    const hit = (selector: string) => (touch ? p.tap(selector) : p.click(selector));
    for (const scope of scopes) {
      const ids = Object.keys(full).filter((id) => full[id].item.scope === scope);
      await hit('[data-scenario="' + scope + '"]');
      const first = await p.inputValue("#a-task");
      test(
        ids.includes(first) && (await p.locator("#a-task option").count()) === ids.length,
        scope + " count",
      );
      await fit(p, scope + width);
      const isKeys = scope === "paired" || scope === "declared";
      if (touch || width === 1440) {
        await p.locator(".a-inspect").evaluate((o) => o.scrollIntoView());
        await screen(p, scope + "-" + width);
      }
      await hit("#a-prev");
      test(first !== (await p.inputValue("#a-task")), "previous");
      await hit("#a-next");
      test(first === (await p.inputValue("#a-task")), "next");
      await p.fill("#a-search", "no-such-test@@");
      test(
        (await p.isDisabled("#a-download")) &&
          (await p.isDisabled("#a-prev")) &&
          (await p.isDisabled("#a-next")) &&
          (await p.locator("[data-verdict]").count()) === 0,
        "empty search",
      );
      await hit("#a-clear");
      await p.fill("#a-search", first);
      test(
        (await p.locator("#a-task option").count()) === 1 && (await p.isDisabled("#a-prev")),
        "isolated result",
      );
      await p.fill("#a-search", "");
      await hit(".a-provenance summary");
      test(
        (await p.innerText(".a-provenance")).includes(full[first].item.engine),
        "evaluator attribution",
      );
      await fit(p, scope + width + " source");
      await hit(".a-provenance summary");
      if (isKeys) {
        await hit("#a-plus");
        test((await p.inputValue("#a-motion")) === "1", "next stroke");
        await hit("#a-minus");
        await hit("#a-play");
        await p.waitForFunction(
          () => Number((document.querySelector("#a-motion") as HTMLInputElement).value) > 0,
        );
        await hit("#a-play");
        test((await p.getAttribute("#a-play", "aria-pressed")) === "false", "paused");
        if (touch) await p.selectOption("#a-key", "1");
        else await hit('[data-position="1"] rect:first-child, [data-position="1"] text');
        test((await p.inputValue("#a-key")) === "1", "contact");
        await p.focus("#a-motion");
        await p.keyboard.press("End");
        test(
          (await p.inputValue("#a-motion")) === (await p.getAttribute("#a-motion", "max")),
          "last stroke",
        );
        await hit("#a-plus");
        test((await p.inputValue("#a-motion")) === "0", "step wrap");
        await hit('[data-configuration="0"]:first-child');
      } else if (scope === "joint") {
        await hit('[data-power="0"]');
        test((await p.getAttribute("[data-deficit]", "data-deficit")) === "0", "normal");
        await hit('[data-outage="3"]');
        await hit('[data-candidate="best"]');
        test(
          (await p.getAttribute('[data-power="3"]', "aria-pressed")) === "true" &&
            (await p.getAttribute("[data-deficit]", "data-deficit")) === "0",
          "retained loss",
        );
        await hit(".a-details summary");
        test((await p.locator(".a-details tbody tr").count()) === 5, "power rows");
        await fit(p, scope + width + " allocation");
        if (width === 1440) {
          await p.setViewportSize({ width, height: 1800 });
          await p.locator(".a-inspect").evaluate((o) => o.scrollIntoView());
          await screen(p, "transfer", ".a-inspect");
          await p.setViewportSize({ width, height });
        }
      } else {
        await hit("#a-reference");
        test((await p.locator(".a-panel g rect").count()) === 2, "positioning frames");
      }
      if (width === 1440) {
        for (const key of Object.keys(full[first].options)) {
          await p.focus('[data-role="' + key + '"]');
          await p.keyboard.press("Enter");
          test(
            (await p.getAttribute("[data-verdict]", "data-verdict")) ===
              full[first].options[key].decision.status,
            "select " + key,
          );
          await save(p);
        }
      }
      if (width === 390) {
        await p.selectOption(
          "#a-task",
          ids.find((id) => id !== first)!,
        );
        await hit('[data-role="best"]');
        await save(p);
      }
      const prior = await p.inputValue("#a-task");
      await hit('[data-candidate="other"]');
      await fit(p, scope + width + " other");
      test(prior === (await p.inputValue("#a-task")), "retain sample");
    }
    const hash = p.url();
    await p.reload();
    await p.waitForSelector("[data-verdict]");
    test(
      p.url() === hash && (await p.getAttribute('[data-role="other"]', "aria-pressed")) === "true",
      "restored",
    );
    await p.close();
  }
}
async function sweep() {
  for (const scope of scopes) {
    const ids = Object.keys(full).filter((id) => full[id].item.scope === scope);
    const length = Math.floor(80 / (Object.keys(full[ids[0]].options).length + 1));
    const cases = ids.map((uid) => ({ uid, roles: Object.keys(full[uid].options) }));
    for (let from = 0; from < ids.length; from += length) {
      const p = await start(1200, 850, "/" + scope);
      const views = await p.evaluate(
        ({ items, scope }) => {
          const q = <T extends HTMLElement = HTMLElement>(k: string) =>
            document.querySelector<T>(k)!;
          const list = (k: string) => Array.from(document.querySelectorAll<HTMLElement>(k));
          const choose = (k: string, v: string) => {
            const el = q<HTMLSelectElement>(k);
            el.value = v;
            el.dispatchEvent(new Event("change", { bubbles: true }));
          };
          const result = [];
          for (const { uid, roles } of items) {
            choose("#a-task", uid);
            for (const role of roles) {
              q('[data-role="' + role + '"]').click();
              const codes = list(".a-provenance dd").map((v) => v.textContent);
              const checks = list("[data-hard]").map((n) => [n.dataset.hard, n.dataset.condition]);
              const layers = [];
              const outage = [];
              const geometry = [];
              if (scope === "joint") {
                for (const n of list("[data-power]")) {
                  n.click();
                  outage.push({
                    deficit: Number(q("[data-deficit]").dataset.deficit),
                    display: q("[data-deficit]").textContent,
                    legs: list(".a-flow path").length,
                    table: list(".a-details tbody td").map((td) => td.textContent),
                  });
                }
              } else if (scope === "clearance") {
                geometry.push(...list(".a-summary dd").map((c) => c.textContent));
                geometry.push(
                  ...list(".a-panel g path").map((e) => e.parentElement?.getAttribute("transform")),
                );
              } else {
                for (const node of list("#a-layout option")) {
                  choose("#a-layout", (node as HTMLOptionElement).value);
                  const s = q<HTMLInputElement>("#a-motion");
                  layers.push([
                    list("[data-position]").length,
                    Number(s.max) + 1,
                    q(".a-visual .a-glance strong").textContent,
                  ]);
                }
              }
              result.push({
                uid,
                role,
                hash: location.hash,
                codes,
                checks,
                status: q("[data-verdict]").dataset.verdict,
                layers,
                outage,
                geometry,
                summary: q(".a-assessment").textContent,
                bad: /NaN|undefined|Infinity|\[object Object\]/.test(
                  q(".a-content").textContent || "",
                ),
              });
            }
          }
          return result;
        },
        { items: cases.slice(from, from + length), scope },
      );
      for (const row of views) {
        const id = row.uid + " " + row.role;
        const task = full[row.uid].item;
        const record = full[row.uid].options[row.role];
        const v = record.view;
        test(
          !row.bad &&
            row.hash.endsWith("/" + row.uid + "/" + row.role) &&
            row.status === record.decision.status,
          "verdict " + id,
        );
        test(
          [
            task.task,
            task.profile.digest,
            task.engine,
            record.decision.digest,
            task.certificate.digest,
            JSON.stringify(record.design),
          ].every((n) => row.codes.includes(n)),
          "provenance " + id,
        );
        test(
          JSON.stringify(record.decision.checks.map((n: Dict) => [n.rule, n.status])) ===
            JSON.stringify(row.checks),
          "conditions " + id,
        );
        log.rules += row.checks.length;
        const digits = (n: number, d = 4) =>
          n.toLocaleString("zh-CN", { maximumFractionDigits: d });
        const f = record.merit.exact_ratio;
        test(
          f
            ? row.summary?.includes(digits((100 * f[0]) / f[1], 3) + "%")
            : row.summary?.includes("不计分"),
          "quality " + id,
        );
        if (scope === "joint") {
          test(row.outage.length === 4, "power coverage " + id);
          for (const [j, state] of row.outage.entries()) {
            const step = v.states[j];
            const pump = v.pump_w * 30;
            const matrix = [...step.loads, [0, 1, 2].map((n) => (n === step.zone ? step.draw : 0))];
            const gaps = [...step.missing, pump - step.draw];
            const table = matrix
              .flatMap((r, i) => [...r, gaps[i]])
              .concat(v.capacity.map((c: number, i: number) => (i === j - 1 ? 0 : c)))
              .map((x: number) => digits(x / 30000))
              .concat(["—"]);
            test(
              state.deficit === step.deficit &&
                state.legs === matrix.flat().filter((n) => n > 0).length &&
                JSON.stringify(table) === JSON.stringify(state.table),
              "allocation " + j + " " + id,
            );
            log.states++;
          }
        } else if (scope === "clearance") {
          const expected = [
            digits(v.gap_nm / 1e6, 6) + " mm",
            digits(v.edge_nm / 1e6, 6) + " mm",
            ...v.combined_um.map((n: number) => digits(n / 1000, 3) + " mm"),
          ];
          const places = [v.first, v.second].map(
            (xy, i) =>
              "translate(" +
              xy[0] / 2000 +
              " " +
              xy[1] / 2000 +
              ") rotate(" +
              i * record.design.plan[0] * 90 +
              ")",
          );
          test(
            JSON.stringify([...expected, ...places]) === JSON.stringify(row.geometry),
            "geometry " + id,
          );
        } else {
          test(row.layers.length === v.layouts.length, "layout count " + id);
          for (const [j, [keys, length, title]] of row.layers.entries()) {
            const layer = v.layouts[j];
            test(
              keys === task.profile.recipe.observed.variants[j].length &&
                length === layer.program.length &&
                String(title).includes(layer.missed.length ? "互换不能区分" : "可识别全部规定故障"),
              "trace " + j + " " + id,
            );
            log.layouts++;
          }
        }
        log.roles++;
      }
      log.cases += cases.slice(from, from + length).length;
      await p.close();
    }
    console.log(scope, log.cases, log.roles, log.errors.length);
  }
  test(
    log.cases === Object.keys(receipt.records).length &&
      log.roles ===
        Object.values<Dict>(receipt.records).reduce((n, q) => n + Object.keys(q.roles).length, 0),
    "incomplete",
  );
}
try {
  if (mode !== "all") await controls();
  if (mode !== "controls") await sweep();
} finally {
  writeFileSync(join(target, "actions.json"), JSON.stringify(log) + "\n", { flag: "wx" });
  console.log(log.cases, log.roles, log.checks, log.errors.length, Object.keys(log.exports).length);
  await chrome.close();
}
if (log.errors.length) throw Error(log.errors.slice(0, 5).join("\n"));
