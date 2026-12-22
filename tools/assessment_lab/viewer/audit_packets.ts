/** Validate projections in the shipping page against records independently read from the delivery directory. */
import { chromium } from "playwright-core";
import { readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { unzipSync, strFromU8 } from "fflate";

const [site, packets, receipt, filter] = Bun.argv.slice(2);
if (!receipt) throw Error("usage: bun audit_packets.ts site.html packet-dir report.json [filter]");
const catalog = JSON.parse(readFileSync(join(packets, "catalog.json"), "utf-8"));
const fingerprint = (p: string) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(readFileSync(p)).digest("hex");
const failures: any[] = [];
const browser = await chromium.launch({
  headless: true,
  executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
});
const tasks = Object.keys(catalog.tasks).filter((k) => !filter || new RegExp(filter).test(k));
const blocked = Object.keys(catalog.subjects).filter(
  (k) => !filter && !catalog.subjects[k].tasks.length,
);
const counts = {
  blocked: 0,
  routes: 0,
  versions: 0,
  points: 0,
  conditions: 0,
  matched: 0,
  downloads: 0,
  sourceViews: 0,
  tables: 0,
};
const packetsRead = new Set<string>();
const total = [...tasks, ...blocked];
const summary = () => ({
  page: fingerprint(site),
  catalog: fingerprint(join(packets, "catalog.json")),
  version: browser.version(),
  planned: total.length,
  counts,
  packets: packetsRead.size,
  failures: failures.length,
  examples: failures.slice(0, 15),
});
const run = async (i: number) => {
  const p = await browser.newPage({ viewport: { width: 1320, height: 855 }, colorScheme: "light" });
  let work = "";
  p.on("pageerror", (e) => failures.push([work, "uncaught", e.message]));
  p.on("console", (m) => {
    if (m.type() === "error") failures.push([work, "console", m.text().slice(0, 180)]);
  });
  await p.route(/https?:\/\//, (r) => {
    failures.push([work, "remote request"]);
    return r.abort();
  });
  const base = pathToFileURL(resolve(site)).href;
  await p.goto(base);
    await p.waitForSelector(".x-metrics");
  for (let t = i; t < total.length; t += 3) {
    if (t !== i && (t - i) % 60 === 0) {
      await p.goto("about:blank");
      await p.goto(base);
    await p.waitForSelector(".x-metrics");
    }
    const key = (work = total[t]);
    const code = key.split("/")[0],
      source = catalog.subjects[code];
    if (t % 150 === 0) console.log(t, key, failures.length);
    const file = join(packets, "tasks", key + ".zip");
    const packet = catalog.tasks[key]
      ? JSON.parse(
          strFromU8(
            unzipSync(new Uint8Array(readFileSync(file)), {
              filter: (x) => x.name === "record.json",
            })["record.json"],
          ),
        )
      : null;
    if (packet && fingerprint(file) !== catalog.tasks[key].archive) throw Error(key);
    const result = await p.evaluate(
      async ({ key, source, packet }) => {
        const q = (s: string) => document.querySelector<HTMLElement>(s);
        const many = (s: string) => [...document.querySelectorAll<HTMLElement>(s)];
        const txt = (s: string) => q(s)?.textContent ?? "";
        const issues: string[] = [];
        const counters = {
          blocked: 0,
          routes: 0,
          versions: 0,
          points: 0,
          conditions: 0,
          matched: 0,
          downloads: 0,
          sourceViews: 0,
          tables: 0,
        };
        let version = "route";
        const check = (b: unknown, label: string) => {
          if (!b) issues.push(version + " " + label);
        };
        const visible = () => {
          const words = txt("main");
          check(!/(?:undefined|NaN|Infinity|\[object Object\])/.test(words), "unresolved field");
          check(!q("[role=alert]"), "error panel");
        };
        const ready = await new Promise<boolean>((resolve) => {
          const prior = q(".lab");
          const observer = new MutationObserver(() => {
            if (q(".lab") !== prior && (q("#score") || q(".blocked") || q("[role=alert]"))) {
              observer.disconnect();
              window.clearTimeout(timeout);
              resolve(true);
            }
          });
          const timeout = window.setTimeout(() => {
            observer.disconnect();
            resolve(false);
          }, 3500);
          observer.observe(q("main")!, { childList: true, subtree: true });
          location.hash = "library/" + key;
        });
        check(ready, "wait");
        check(txt("h1") === source.label, "source name");
        visible();
        if (!packet) {
          check(!!q(".blocked") && !q("#save"), "blocked view");
          counters.blocked++;
        } else if (ready) {
          counters.routes++;
          check(q(".lab")?.dataset.review === key, "task");
          check(!!q("#save:enabled"), "download");
          if (q("#save:enabled")) counters.downloads++;
          for (const variant of ["best", "initial", "reference", "alternative", "program"]) {
            version = variant;
            const btn = q('[data-solution="' + version + '"]');
            if (!btn) {
              issues.push(version + " missing");
              continue;
            }
            btn.click();
            counters.versions++;
            check(btn.getAttribute("aria-pressed") === "true", "inactive");
            const report = packet.assessments[version],
              rows = report?.checks ?? [];
            check(
              q("#score .status")?.classList.contains(report?.status ?? packet.program.status),
              "verdict",
            );
            visible();
            if (!report || report.issue || !rows.length) {
              check(!q("[data-focus]") && !q(".check-title"), "unsupported view");
              continue;
            }
            const compare = () => {
              const idx = Number(txt("#point .kicker").match(/C(\d+)/)?.[1]);
              const row = rows[idx];
              if (!row) {
                issues.push(version + " missing row");
                return;
              }
              const from = (s: string) => Number(s.split(" ")[0].replaceAll(",", ""));
              const values = many("#point .values dd").map((e) => from(e.textContent ?? ""));
              const want = [row.value, row.limit, Math.abs(row.margin)];
              check(
                values.length === 3 && values.every((n, i) => Math.abs(n - want[i]) < 0.00501),
                "values " + idx,
              );
              check(q("#point .status")?.classList.contains(row.status), "row verdict");
              const state = (q("#condition") as HTMLSelectElement)?.value;
              const family = packet.family;
              const applied =
                family === "diagnose"
                  ? String(packet.contract.recipe.study.endpoints.indexOf(row.target))
                  : family === "fabric"
                    ? row.target.split(/^pod /)[1]
                    : family === "fixture"
                      ? row.case.split(/^frame /)[1]
                      : family === "thermal"
                        ? row.target
                        : row.case;
              if (state && applied && applied !== "all pods" && applied !== "plant")
                check(state === applied, "condition " + state + " vs " + applied);
              counters.matched++;
            };
            compare();
            const points = many("[data-focus]");
            check(
              !!points.length && points.every((b) => Object.hasOwn(rows, b.dataset.focus!)),
              "missing target",
            );
            counters.points += points.length;
            const change = q('[aria-label="下一工况"]');
            if (change) {
              change.click();
              compare();
              counters.conditions++;
            }
            const last = many("[data-focus]").at(-1);
            if (last) {
              last.click();
              compare();
            }
          }
          for (const deck of ["objects", "calc", "evidence"]) {
            q('[data-deck="' + deck + '"]')?.click();
            visible();
            if (deck === "objects") {
              check(
                many("#info [data-obj]").length === Math.min(15, packet.schedule.length),
                "objects",
              );
              counters.tables++;
            }
            if (deck === "evidence") {
              check(txt("#info").includes(packet.contract.digest), "source contract");
              counters.sourceViews++;
            }
          }
        }
        return { issues, counters };
      },
      { key, source, packet },
    );
    for (const k of Object.keys(counts) as (keyof typeof counts)[]) counts[k] += result.counters[k];
    if (packet) packetsRead.add(key);
    if (result.issues.length) {
      failures.push([key, ...result.issues.slice(0, 10)]);
      if (failures.length < 5) console.error(JSON.stringify(failures.at(-1)));
    }
    if (t % 60 === 0) writeFileSync(receipt + ".running", JSON.stringify(summary()));
  }
  await p.close();
};
try {
  await Promise.all([run(0), run(1), run(2)]);
  const result = summary();
  writeFileSync(receipt, JSON.stringify(result, null, 2) + "\n", { flag: "wx" });
  console.log(JSON.stringify(result).slice(0, 1300));
  if (result.failures || counts.routes !== tasks.length || counts.blocked !== blocked.length)
    process.exitCode = 1;
} finally {
  await browser.close();
}
// The browser is closed and the final receipt has been synchronously written.
// Bun may retain idle transport timers after thousands of Playwright evaluations.
process.exit(Number(process.exitCode ?? 0));
