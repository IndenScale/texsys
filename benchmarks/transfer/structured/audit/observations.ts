/** Independent read of system declarations, allocated host counts and unwrapped observations. No compiler import. */
import { readFileSync, writeFileSync } from "node:fs";
import { resolve, join } from "node:path";
import { parseTree, type ParseError, type Node } from "jsonc-parser";
import { isDeepStrictEqual as eq } from "node:util";

const [root, output] = Bun.argv.slice(2);
if (!output) throw Error("usage: bun observations.ts corpus audit.json");
const project = resolve(import.meta.dir, "..");
const raw = (p: string) => readFileSync(p);
const load = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const digest = (b: Uint8Array) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(b).digest("hex");
const subjects = load(join(project, "sources.json")).subjects;
const results: Record<string, any> = {};
const discrepancies: Record<string, string[]> = {};
const need = (ok: boolean, why: string) => {
  if (!ok) throw Error(why);
};
const targets = ["number_of_nodes", "host_processors_per_node", "accelerators_per_node"];
const names = ["host_processor_model_name", "accelerator_model_name"];
const reports: Record<string, any> = {};
for (const group of ["V51", "V60", "V61"])
  reports[group] = load(join(project, "../evidence/transfer-6", group + ".json")).subjects;
const text = (v: any) => (typeof v === "string" ? v.trim() : null);
function quantity(val: any) {
  if (
    !["string", "number"].includes(typeof val) ||
    !Number.isSafeInteger(+val) ||
    +val < 1 ||
    String(+val) !== String(val).trim()
  )
    return null;
  return +val;
}
function declaration(input: string) {
  const errors: ParseError[] = [];
  const tree = parseTree(input, errors, { allowTrailingComma: false, disallowComments: true });
  if (!tree || errors.length || tree.type !== "object")
    throw Error("Unexpected declaration format");
  const duplicate: string[] = [];
  const inspect = (node: Node) => {
    if (node.type === "object") {
      const keys = new Set();
      for (const child of node.children ?? []) {
        const k = child.children?.[0].value;
        if (keys.has(k)) duplicate.push(k);
        keys.add(k);
      }
    }
    node.children?.forEach(inspect);
  };
  inspect(tree);
  return { duplicate, data: JSON.parse(input) };
}
function evidence(path: string, seal: any) {
  const buf = raw(path);
  need(buf.byteLength === seal.size && digest(buf) === seal.seal, "unbound file " + path);
  return buf;
}
function allocated(text: string) {
  // Slurm host subset. Count without running host commands and without the generator's hostlist library.
  const fields = text.trim().split(/\s+/);
  if (fields.length < 5 || fields[0] !== ":::DLPAL" || !/^\d+$/.test(fields[2])) return null;
  const n = quantity(fields[3]);
  if (!n || n > 100000) return null;
  const host = fields[4];
  if (host.length > 1024) return null;
  const parsed = host.match(/[^[\],]+(?:\[[0-9,-]+\])?/g);
  if (!parsed || parsed.join(",") !== host) return null;
  const expanded = new Set<string>();
  for (const token of parsed) {
    const [name, list] = token.split("[");
    if (!list) {
      if (expanded.has(name)) return null;
      expanded.add(name);
    } else {
      for (const block of list.slice(0, -1).split(",")) {
        const range = block.split("-");
        const begin = Number(range[0]),
          end = Number(range[1] ?? range[0]);
        if (
          range.length > 2 ||
          !Number.isSafeInteger(begin) ||
          !Number.isSafeInteger(end) ||
          begin > end ||
          end - begin > n
        )
          return null;
        for (let v = begin; v <= end; v++) {
          const key = name + String(v).padStart(range[0].length, "0");
          if (expanded.has(key) || expanded.size >= n) return null;
          expanded.add(key);
        }
      }
    }
  }
  return expanded.size === n ? n : null;
}
function hardware(record: any) {
  return [...targets.map((k) => quantity(record[k])), ...names.map((k) => text(record[k]))];
}
function inspectLog(body: Buffer, expected: any[], complete: boolean) {
  const lines = body.toString("utf8").split("\n");
  const rows: any[] = [];
  let latest: any = null;
  const headers: any[] = [];
  for (let at = 0; at < lines.length; at++) {
    const line = lines[at];
    if (line.startsWith(":::DLPAL ")) {
      latest = { line: at + 1, units: allocated(line) };
      headers.push(latest);
    }
    if (!line.startsWith(":::SYSJSON ")) continue;
    const report: any = { line: at + 1 };
    if (latest && at + 1 - latest.line <= 10) report.allocation = latest;
    const exe = lines[at - 2] ?? "";
    report.single =
      /^\++ (?:[^\s]+\/)?srun .*mlperf-sysjson\.sh\s*$/.test(exe) &&
      /\s(-N1|--nodes=1)\s/.test(exe) &&
      /\s(-n1|--ntasks=1)\s/.test(exe) &&
      (lines[at - 1] ?? "").includes(line.trimEnd());
    try {
      const obj = declaration(line.slice(":::SYSJSON ".length));
      if (obj.duplicate.length) throw Error("duplicate");
      const values = hardware(obj.data);
      report.missing = values.flatMap((v, i) => (v === null ? [i] : []));
      report.mismatch = values.flatMap((v, i) => (v !== null && v !== expected[i] ? [i] : []));
      report.local =
        report.single &&
        values[0] === 1 &&
        expected[0] > 1 &&
        report.allocation?.units === expected[0];
      report.disputed = report.mismatch.filter((i: number) => i < 3 && !(i === 0 && report.local));
      report.counts = values.slice(0, 3);
    } catch {
      report.issue = !complete && at === lines.length - 1 ? "incomplete" : "malformed";
    }
    rows.push(report);
  }
  return { headers, rows };
}
for (const [id, entry] of Object.entries<any>(subjects)) {
  if (!/^V\d{5}$/.test(id)) throw Error("bad label");
  const data = reports[id.slice(0, 3)][id];
  const source = evidence(join(root, "systems", id + ".json"), entry.system);
  const doc = declaration(source.toString("utf8"));
  const unit = hardware(doc.data);
  const error: string[] = [];
  if (doc.duplicate.length && data.stage !== "error") error.push("duplicate_accepted");
  if (data.stage === "error" && !doc.duplicate.length) error.push("no_duplicate");
  if (data.fields) {
    const f = data.fields;
    if (
      !eq(unit, [f.units, f.cpus, f.devices, f.cpu_model, f.device_model]) ||
      f.owner !== text(doc.data.submitter) ||
      f.model !== text(doc.data.system_name) ||
      f.availability !== text(doc.data.status)
    )
      error.push("typed_field_difference");
  }
  const signature = unit.slice(0, 3);
  const report: any = {
    duplicate: doc.duplicate,
    stage: data.stage,
    comparison: data.comparison ?? null,
    counts: signature,
  };
  if (entry.run?.seal) {
    const buf = evidence(join(root, "logs", id + ".txt"), entry.run);
    Object.assign(report, inspectLog(buf, unit, entry.run.complete));
    report.full = entry.run.complete;
    if (data.stage === "verified") {
      if (report.rows.some((r: any) => r.issue || r.disputed?.length))
        error.push("contradictory_or_invalid_counts");
      if (report.headers.some((r: any) => r.units && r.units !== unit[0]))
        error.push("job_disagreement");
      if (data.allocation_supported && !report.headers.some((r: any) => r.units === unit[0]))
        error.push("unsupported_job");
      if (data.local_probe && !report.rows.some((r: any) => r.single))
        error.push("unsupported_probe");
      if (report.rows.length !== data.observations) error.push("log_coverage");
    }
    if (
      report.rows.some((r: any) => r.local) &&
      data.stage === "quarantine" &&
      data.comparison === "count_conflict" &&
      report.rows.every((r: any) => !r.disputed?.length)
    )
      report.scopeReview = true;
  }
  if (data.stage === "verified") {
    const path = join(root, "paired" + id.slice(1, 3), id);
    const facts = load(join(path, "source.json")).facts.compute_pool;
    const projected = load(join(path, "fabric/contract.json")).recipe.observed;
    const diagnostic = load(join(path, "diagnose-fabric/contract.json")).recipe.observed;
    if (!unit[0] || !unit[1] || !unit[2] || unit[0] < 2) error.push("missing_or_invalid_count");
    for (const role of [facts, projected, diagnostic]) {
      if (role.nodes !== unit[0] || role.packages_per_node !== unit[2])
        error.push("wrong_projection");
    }
    if (facts.aggregate_packages !== Number(unit[0]) * Number(unit[2]))
      error.push("aggregate_mismatch");
  }
  if (error.length) discrepancies[id] = error;
  results[id] = report;
}
const rows = Object.values(results);
const stats = {
  subjects: rows.length,
  recorded: rows.filter((v) => !!v.rows).length,
  truncated: rows.filter((v) => v.full === false).length,
  duplicate: rows.filter((v) => v.duplicate.length > 0).length,
  compared: rows.filter((v) => v.comparison !== null).length,
  usable: rows.filter((v) => v.stage === "verified").length,
  observations: rows.filter((v) => v.stage === "verified" && v.rows?.length).length,
  verifiedFullNames: rows.filter(
    (v) =>
      v.stage === "verified" &&
      v.rows?.length &&
      v.rows.every((r: any) => !r.mismatch?.length && !r.missing?.length && !r.issue),
  ).length,
  scopeReview: Object.keys(results).filter((k) => results[k].scopeReview),
  disputes: Object.keys(discrepancies).length,
};
writeFileSync(
  output,
  JSON.stringify(
    {
      code: digest(raw(import.meta.path)),
      lock: digest(raw(join(import.meta.dir, "bun.lock"))),
      stats,
      discrepancies,
      results,
    },
    null,
    2,
  ) + "\n",
  { flag: "wx" },
);
console.log(stats, Object.entries(discrepancies).slice(0, 3));
if (stats.disputes) process.exitCode = 1;
