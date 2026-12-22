/** A second field computation, with no calls to the extraction, grouping, solver or evaluator code. */
import { readFileSync, writeFileSync } from "node:fs";
import { basename, join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { createHash } from "node:crypto";

const [panel, split, out, dest] = process.argv.slice(2);
const path = fileURLToPath(import.meta.url);
const hash = (data) => "sha256:" + createHash("sha256").update(data).digest("hex");
const read = (...fields) => JSON.parse(readFileSync(join(...fields), "utf8"));
const pinned = readFileSync(join(dirname(path), "panel.json"));
if (!pinned.equals(readFileSync(join(panel, "panel.json")))) throw Error("Unexpected panel");
const raw = JSON.parse(pinned);
const receipt = read(out, "receipt.json");
const idx = read(out, "release", "inputs.json").entries;
const report = read(out, "release", "compiled", "report.json").subjects;

function decimal(value, maximum) {
  const s = String(value).trim();
  if (!["string", "number"].includes(typeof value) || !/^[1-9]\d*$/.test(s)) return null;
  const count = Number(s);
  return Number.isSafeInteger(count) && count <= maximum ? count : null;
}

function inference(doc, facts) {
  const hosts = decimal(doc.number_of_nodes, 100000);
  const chips = decimal(doc.accelerators_per_node, 32);
  if (!chips || !hosts) return { state: "invalid_count" };
  const packages = Array.from({ length: hosts }, () => chips).reduce((n, k) => n + k, 0);
  for (const total of [
    "total_accelerators",
    "number_of_accelerators",
    "aggregate_packages",
    "accelerator_count_total",
    "total_gpus",
  ]) {
    if (total in doc && decimal(doc[total], 3200000) !== packages) return { state: "conflict" };
  }
  if (hosts === 1) return { state: "single" };
  if (
    String(doc.status).toLowerCase().trim() !== "available" ||
    !["open", "closed"].includes(doc.division)
  )
    return { state: "outside_declaration" };
  if (!facts) return { state: "count_only", hosts, chips, packages };
  const data = facts.compute_pool;
  return {
    state:
      data.nodes === hosts &&
      data.packages_per_node === chips &&
      data.aggregate_packages === packages
        ? "agree"
        : "disagree",
    hosts,
    chips,
    packages,
  };
}

function twoFields(x) {
  const f = x.trim().split(",");
  return f.length === 2 && f.every((a) => /^\d+$/.test(a) && Number.isSafeInteger(Number(a)))
    ? f.map(Number)
    : null;
}

function via(doc, facts) {
  const n = doc.matrix.rows;
  const m = doc.matrix.cols;
  if (![n, m].every((k) => Number.isInteger(k) && k > 0 && k <= 128))
    return { state: "invalid_matrix" };
  const occupied = new Uint8Array(n * m);
  const entries = doc.layouts.keymap;
  if (!Array.isArray(entries) || entries.some((row) => !Array.isArray(row)))
    return { state: "outside_keymap" };
  const addresses = [];
  for (const code of entries.flat()) {
    if (typeof code === "object" && code !== null && !Array.isArray(code)) continue;
    if (typeof code !== "string") return { state: "invalid_token" };
    if (!code.trim()) continue;
    const [label, , , selector] = code.split("\n");
    if (selector?.trim()) {
      const pair = twoFields(selector);
      if (!pair || pair[0] >= (doc.layouts.labels?.length ?? 0)) return { state: "unknown_option" };
      if (pair[1] !== 0) continue;
    }
    const site = twoFields(label);
    if (!site || site[0] >= n || site[1] >= m) return { state: "outside_contact" };
    const idx = site[0] * m + site[1];
    if (occupied[idx] !== 0) return { state: "repeated_contact" };
    occupied[idx] = 1;
    addresses.push(site);
  }
  if (!addresses.length) return { state: "empty" };
  const details = {
    contacts: occupied.reduce((a, b) => a + b, 0),
    size: [n, m],
    coordinates: hash(JSON.stringify(addresses)),
  };
  if (!facts) return { state: "coordinates_only", ...details };
  const data = facts.matrix;
  const same =
    data.rows === n &&
    data.columns === m &&
    details.coordinates === hash(JSON.stringify(data.sites));
  return { state: same ? "agree" : "disagree", ...details };
}
const cases = {};
const counts = {};
for (const [code, row] of Object.entries(raw.entries)) {
  if (row.split !== split || row.kind === "qmk") continue;
  const bytes = readFileSync(join(panel, row.member));
  const meta = idx[basename(row.member)];
  if (hash(bytes) !== row.seal || meta.seal !== row.seal) throw Error("Source mismatch");
  const decision = report[meta.subject];
  const admitted = decision.admission === "pass";
  const facts = admitted
    ? read(out, "release", "compiled", meta.subject, "source.json").facts
    : null;
  let result;
  try {
    const doc = JSON.parse(bytes.toString("utf8"));
    result = row.kind === "via" ? via(doc, facts) : inference(doc, facts);
  } catch (e) {
    result = { state: "unresolved", issue: e.name };
  }
  cases[code] = { ...result, admitted };
  const key = row.kind + "/" + result.state;
  counts[key] = (counts[key] || 0) + 1;
}
writeFileSync(
  dest,
  JSON.stringify(
    { split, reader: hash(readFileSync(path)), content: receipt.content, counts, cases },
    null,
    2,
  ) + "\n",
  { flag: "wx" },
);
console.log(counts);
