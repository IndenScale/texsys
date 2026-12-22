/** Independent literal and unit check. No imports from the Python extractor, solution or constraint compiler. */
import { readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
const [work, split, version, out] = process.argv.slice(2);
const read = (...p) => readFileSync(join(...p));
const obj = (...p) => JSON.parse(read(...p));
const hash = (x) => "sha256:" + createHash("sha256").update(x).digest("hex");
const check = (flag, text) => {
  if (!flag) throw Error(text);
};
const pages = read(work, "indexed/snapshot.json");
const snapshot = hash(pages);
const inventory = JSON.parse(pages).records;
const dir = join(work, version, "release");
const submitted = obj(dir, "inputs.json");
const receipt = obj(work, version, "receipt.json");
const compilation = obj(dir, "catalog.json");
const rawSheet = read(work, "catalog/SL-70808.pdf");
const path = "/opt/homebrew/bin/pdftotext";
const poppler = hash(read(path));
check(
  snapshot === "sha256:311aa8d5fa5581ff79fb8951771389bc88e2e42df29d2c8abda0a1f16608806f",
  "Snapshot drift",
);
check(
  poppler === "sha256:8ab497befcc79db8bb521cd29051cab464e139ce2119570b03a6ad364ac6e796",
  "Poppler drift",
);
check(
  hash(rawSheet) === "sha256:a161bf0c925ed97d18e6f23e0496e764fa476a2d4c8585edc901d28c2529295d",
  "Reference PDF drift",
);
const processSheet = spawnSync(path, ["-layout", "-", "-"], {
  input: rawSheet,
  timeout: 20000,
  maxBuffer: 2_000_000,
  encoding: "utf8",
});
check(!processSheet.status && processSheet.stdout, "No independent PDF extraction");
const text = processSheet.stdout.split("\n");
const cols = (re) => {
  const line = text.filter((s) => re.test(s));
  check(line.length === 1, "Nonunique reference row");
  return line[0].trim().split(/ {2,}/);
};
const names = cols(/Specification:/);
const ratings = cols(/^Nominal Cooling Capacity/).slice(1);
const shells = cols(/^Dimensions \(H/).slice(1);
const catalog = names.map((n, i) => {
  const label = n.split(" Specification:")[0];
  const power = Number(ratings[i].split(" kW")[0]);
  const approach = Number(ratings[i].split("(")[1].split("°")[0].trim()) * 1000;
  const dimensions = Array.from(shells[i].matchAll(/(\d+)\s*mm/g), (x) => Number(x[1]));
  const v = submitted.catalog.entries[i];
  check(
    v.model === label &&
      power === v.kw &&
      approach === v.approach_mk &&
      dimensions.length === 3 &&
      [v.height_mm, v.width_mm, v.depth_mm].every((x, j) => x === dimensions[j]),
    "Independent catalog mismatch",
  );
  return { kw: power, approach_mk: approach, mm: dimensions, label };
});
check(
  catalog.length === submitted.catalog.entries.length &&
    hash(rawSheet) === submitted.catalog.source,
  "Catalog scope",
);
const multiply = (s, n) => {
  const [val, decimal = ""] = s.split(".");
  const denominator = 10n ** BigInt(decimal.length);
  const parts = BigInt(val + decimal) * BigInt(n);
  if (parts % denominator !== 0n || parts / denominator > BigInt(Number.MAX_SAFE_INTEGER))
    return null;
  return Number(parts / denominator);
};
const energy = new Map([
  ["万吉焦", 1e10],
  ["吉焦", 1e6],
  ["吉焦耳", 1e6],
  ["GJ", 1e6],
  ["兆焦", 1e3],
  ["兆焦耳", 1e3],
  ["MJ", 1e3],
  ["千焦", 1],
  ["千焦耳", 1],
  ["kJ", 1],
  ["kWh", 3600],
  ["千瓦时", 3600],
  ["万千瓦时", 36e6],
  ["MWh", 36e5],
]);
const watt = new Map([
  ["千瓦", 1e3],
  ["kW", 1e3],
  ["瓦", 1],
  ["W", 1],
  ["MW", 1e6],
  ["兆瓦", 1e6],
]);
const va = new Map([
  ["千伏安", 1e3],
  ["kVA", 1e3],
  ["伏安", 1],
  ["VA", 1],
  ["MVA", 1e6],
  ["兆伏安", 1e6],
]);
const value = (v, table) => {
  const r = /^(\d+(?:\.\d+)?)([a-zA-Z\u4e00-\u9fa5]+)/.exec(v);
  if (!r || !table.has(r[2])) return null;
  return multiply(r[1], table.get(r[2]));
};
const sorted = (v) => JSON.stringify(v.map((x) => JSON.stringify(x)).sort());
const inOrder = (v) => JSON.stringify(v);
function scan(content) {
  const s = content.normalize("NFKC").replaceAll(/[\t \u3000]/g, "");
  const rows = s.split(/[\n;。]/);
  const thermal = [];
  const prose = [];
  const list = [];
  const devices = [];
  const totals = [];
  const counts = [];
  for (const row of rows) {
    if (row.includes("余热回收能力")) {
      const part = row.slice(row.indexOf("余热回收能力") + "余热回收能力".length);
      const start = part.search(/\d/);
      if (start >= 0) {
        const v = value(part.slice(start), energy);
        if (v) thermal.push(v);
      }
    }
    if (row.includes("物理机柜"))
      for (const m of row.matchAll(/(\d+)个物理机柜/g)) counts.push(Number(m[1]));
    const entries = row.matchAll(
      /(\d+)(?:个|面|台)(\d+(?:\.\d+)?(?:千瓦|瓦|kW|MW|兆瓦|W))?(风冷|液冷)机柜/g,
    );
    for (const m of entries) {
      let watts;
      if (m[2]) watts = value(m[2], watt);
      else {
        const after = row.slice(m.index + m[0].length).split(")")[0];
        const idx = after.search(/[0-9]/);
        if (idx >= 0) watts = value(after.slice(idx), watt);
      }
      if (watts)
        (m[2] ? prose : list).push([Number(m[1]), watts, m[3] === "风冷" ? "air" : "liquid"]);
    }
    if (row.includes("机柜"))
      for (const m of row.matchAll(/(?:合计|总装机功率为?|总功率为?)([\d.]+[千兆瓦kMW]+)/g)) {
        const t = value(m[1], watt);
        if (t) totals.push(t);
      }
    if (row.includes("UPS"))
      for (const m of row.matchAll(/(\d+)(?:台|套)UPS[^()]*\([^\d()]*([\d.]+[千兆伏安kMVA]+)/g)) {
        const apparent = value(m[2], va);
        if (apparent) devices.push([Number(m[1]), apparent]);
      }
  }
  return { thermal, prose, list, devices, totals, counts };
}
function inspect(source, entry) {
  const problems = [];
  const raw = read(work, "indexed", entry.path);
  const text = raw.toString("utf8");
  const lines = text.split(/\r?\n/);
  const index = submitted.inputs.entries[source + ".raw"];
  check(index.seal === hash(raw) && index.seal === entry.digest, "Raw drift");
  const observed = scan(text);
  const k = index.subject;
  const row = compilation.subjects[k];
  const reference = row.read === "pass" ? obj(dir, "parts", k, "claims.json") : null;
  function receipts(z) {
    if (Array.isArray(z)) return z.forEach(receipts);
    if (z && typeof z === "object") {
      if (z.sha && z.line) {
        if (hash(lines[z.line - 1]) !== z.sha) problems.push("incorrect_anchor");
        return;
      }
      Object.values(z).forEach(receipts);
    }
  }
  receipts(reference);
  const admitted = [];
  for (const [key, m] of Object.entries(reference?.claims ?? {})) {
    if (m.status !== "pass") continue;
    const f = m.observed;
    admitted.push(key);
    if (key === "recovery") {
      if (observed.thermal.length !== 1 || observed.thermal[0] !== f.target_kj)
        problems.push("recovery_disagreement");
    } else if (key === "reserve") {
      const tiers = f.racks.map((v) => [v.count, v.w, v.cooling]);
      if (sorted(observed.prose) !== sorted(tiers) || inOrder(observed.list) !== inOrder(tiers))
        problems.push("inventory_disagreement");
      if (inOrder(observed.devices) !== inOrder(f.ups.map((x) => [x.count, x.va])))
        problems.push("rating_disagreement");
      const sum = observed.list.reduce((n, [cnt, w]) => n + cnt * w, 0);
      const count = observed.list.reduce((n, [cnt]) => n + cnt, 0);
      if (
        observed.totals.length !== 1 ||
        observed.totals[0] !== sum ||
        f.total_w !== sum ||
        observed.counts.some((x) => x !== count)
      )
        problems.push("total_disagreement");
    } else problems.push("unknown_family");
    if (row.tasks[key]?.status === "pass") {
      const base = join(dir, "parts", k, key);
      const profile = obj(base, "contract.json");
      const actual = profile.recipe.observed;
      if (
        profile.source.seal !== entry.digest ||
        Object.entries(f).some(([key, v]) => inOrder(actual[key]) !== inOrder(v))
      )
        problems.push("contract_drift");
      if (key === "recovery" && inOrder(actual.equipment) !== inOrder(submitted.catalog.entries))
        problems.push("catalog_drift");
    }
  }
  return { subject: k, observed, read: row.read, admission: row.admission, admitted, problems };
}
const rows = Object.fromEntries(
  Object.entries(inventory)
    .filter(([, x]) => x.split === split)
    .map(([n, e]) => [n, inspect(n, e)]),
);
check(
  Object.keys(rows).length === Object.keys(submitted.inputs.entries).length,
  "Omitted materials",
);
const errors = Object.keys(rows).filter((k) => rows[k].problems.length);
const report = {
  engine: hash(read(fileURLToPath(import.meta.url))),
  snapshot,
  content: receipt.content,
  poppler,
  catalog,
  rows,
  errors,
};
writeFileSync(out, JSON.stringify(report, null, 2) + "\n", { flag: "wx" });
console.log(split, Object.keys(rows).length, errors, hash(read(out)));
