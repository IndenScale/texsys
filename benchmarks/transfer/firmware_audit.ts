/** Independent declaration checks. No import from QMK, environment compiler, or solver. */
import Hjson from "hjson";
import { existsSync, readFileSync, writeFileSync, realpathSync } from "node:fs";
import { join, resolve, relative, dirname, basename } from "node:path";
import { isDeepStrictEqual as equal } from "node:util";

const [corpus, output, ...roots] = Bun.argv.slice(2);
if (!roots.length) throw Error("usage: bun firmware_audit.ts corpus report.json compiled...");
const digest = (path: string) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(readFileSync(path)).digest("hex");
const read = (p: string) => JSON.parse(readFileSync(p, "utf-8"));
const rootDir = realpathSync(corpus);
const material = (key: string) => {
  const p = realpathSync(resolve(rootDir, key));
  if (!p.startsWith(rootDir + "/") || relative(rootDir, p) !== key)
    throw Error("Untrusted locator");
  return p;
};
const subjects: Record<string, any> = {};
function qmk(item: any, m: any, receipts: Record<string, string>) {
  let p = material(item.path);
  const stop = material(item.archive + "/keyboards");
  if (!p.startsWith(stop + "/")) throw Error("Invalid firmware path");
  const sources = [];
  const parseErrors = [];
  const hjson = [];
  while (p !== stop) {
    for (const name of ["keyboard.json", "info.json"]) {
      const path = join(p, name);
      if (!existsSync(path)) continue;
      const key = relative(rootDir, path);
      if (digest(material(key)) !== receipts[key]) throw Error("Declaration hash drift: " + key);
      try {
        sources.push({ key, data: Bun.JSONC.parse(readFileSync(path, "utf-8")) });
      } catch {
        try {
          sources.push({ key, data: Hjson.parse(readFileSync(path, "utf-8")) });
          hjson.push(key);
        } catch {
          parseErrors.push(key);
        }
      }
    }
    p = dirname(p);
  }
  const layout = sources.find((x) => Array.isArray(x.data.layouts?.[m.layout]?.layout));
  const members = layout?.data.layouts[m.layout].layout;
  const matrix = members?.map((x: any) => x.matrix);
  const contacts =
    !matrix || matrix.some((x: any) => !x)
      ? "unresolved"
      : equal(matrix, m.sites)
        ? "match"
        : "conflict";
  const tags = [];
  if (layout) tags.push(layout.key);
  const tests: Record<string, string> = {};
  for (const [key, readActual, expected] of [
    ["row_pins", (s: any) => s.matrix_pins?.rows, m.pins?.rows],
    ["column_pins", (s: any) => s.matrix_pins?.cols, m.pins?.cols],
    ["diode_direction", (s: any) => s.diode_direction, m.direction],
    ["direct_pins", (s: any) => s.matrix_pins?.direct, m.pins?.direct],
  ] as const) {
    if (!expected) continue;
    const s = sources.find((s) => readActual(s.data) !== undefined);
    tests[key] = !s ? "unresolved" : equal(readActual(s.data), expected) ? "match" : "conflict";
    if (s) tags.push(s.key);
  }
  return { contacts, tests, locations: [...new Set(tags)], parseErrors, hjson, variant: m.layout };
}

function via(item: any, m: any) {
  const raw = read(material(item.path));
  const labels = raw.layouts.keymap.flat().filter((v: any) => typeof v === "string");
  const coords = labels
    .filter((v: string) => {
      const sel = v.split("\n")[3];
      return v.trim() && (!sel?.trim() || Number(sel.split(",")[1]) === 0);
    })
    .map((v: string) => v.split("\n")[0].trim().split(",").map(Number));
  return {
    contacts: equal(coords, m.sites) ? "match" : "conflict",
    tests: {
      dimensions:
        raw.matrix.rows === m.rows && raw.matrix.cols === m.columns ? "match" : "conflict",
    },
    locations: [item.path],
  };
}

function zmk(m: any, evidence: any) {
  // Count the literal declaration only. No board-level binding or configured device tree is inferred.
  const [name, path] = evidence.selector.split("#");
  const candidates = Object.keys(evidence.files).filter((k) => basename(k) === name);
  const unresolved = { contacts: "unresolved", tests: {}, locations: candidates };
  if (candidates.length !== 1 || path !== m.layout + "/map") return unresolved;
  const src = readFileSync(material(candidates[0]), "utf-8")
    .replace(/\/\*[^]*?\*\//g, "")
    .replace(/\/\/[^\n]*/g, "")
    .replace(/\s+/g, "");
  const bodies = src.split(m.layout + ":");
  if (bodies.length !== 2) return unresolved;
  const body = bodies[1].split("};")[0];
  const text = body.split("map=<")[1]?.split(">;")[0];
  if (!text) return unresolved;
  const canonical = m.sites.map(([r, c]: number[]) => "RC(" + r + "," + c + ")").join("");
  return {
    contacts: canonical === text ? "match" : "conflict",
    tests: {
      dimensions:
        body.includes("columns=<" + m.columns + ">;") && body.includes("rows=<" + m.rows + ">;")
          ? "match"
          : "conflict",
    },
    locations: candidates,
  };
}

const counts: Record<string, Record<string, number>> = {};
const controls = new Set<string>();
for (const root of roots) {
  const source = read(join(root, "material.json"));
  const results = read(join(root, "report.json"));
  for (const [id, item] of Object.entries<any>(source.subjects)) {
    if (!["qmk", "via", "zmk"].includes(item.source) || !results.subjects[id]) continue;
    if (controls.has(id)) throw Error("duplicate source " + id);
    controls.add(id);
    const c = (counts[item.source] ??= {});
    const count = (key: string) => {
      c[key] = (c[key] || 0) + 1;
    };
    count("intake");
    const file = join(root, id, "source.json");
    const row = results.subjects[id];
    if (!existsSync(file)) {
      subjects[id] = { contacts: "no_facts", stage: row.stage };
      count("no_facts");
      continue;
    }
    const {
      facts: { matrix: m },
      evidence,
      lineage,
    } = read(file);
    if (item.origin !== lineage.origin || item.seal !== lineage.seal) throw Error("origin drift");
    for (const [p, receipt] of Object.entries(evidence.files)) {
      if (digest(material(p)) !== receipt) throw Error("changed receipt " + p);
    }
    const audit =
      item.source === "qmk"
        ? qmk(item, m, evidence.files)
        : item.source === "via"
          ? via(item, m)
          : zmk(m, evidence);
    count("contacts_" + audit.contacts);
    if (audit.hjson?.length) count("hjson");
    if (row.stage === "verified") count("verified_" + audit.contacts);
    const all = Object.values(audit.tests);
    if (all.includes("conflict")) count("field_conflict");
    if (row.tasks["diagnose-fixture"]) {
      let status =
        audit.contacts === "match" &&
        ["row_pins", "column_pins", "diode_direction"].every((k) => audit.tests[k] === "match")
          ? "match"
          : "unresolved";
      if (all.includes("conflict") || audit.contacts === "conflict") status = "conflict";
      count("diagnostic_" + status);
      audit.diagnostic = status;
    }
    subjects[id] = {
      ...audit,
      stage: row.stage,
      scan: m.scan,
      source: item.source,
      n: m.sites.length,
      facts: lineage.facts,
    };
  }
}
const report = {
  format: "texsys.transfer.firmware-review/1",
  source: digest(import.meta.path),
  lock: digest(join(import.meta.dir, "bun.lock")),
  bun: Bun.version,
  counts,
  subjects,
};
writeFileSync(output, JSON.stringify(report, null, 2) + "\n", { flag: "wx" });
console.log(counts);
