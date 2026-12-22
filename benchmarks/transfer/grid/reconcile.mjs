/** Rebuild the public equipment relationships directly from the fixed offline archive.
 * Only anonymized totals go into the report. No Python, solver or inference modules. */
import { readFileSync, writeFileSync, existsSync } from "node:fs";
import { join } from "node:path";
import { createHash } from "node:crypto";
import { fileURLToPath } from "node:url";

const [work, split, run, dest] = process.argv.slice(2);
const sha = (b) => "sha256:" + createHash("sha256").update(b).digest("hex");
const source = readFileSync(join(work, "batch.json"));
if (sha(source) !== "sha256:7be1bb9bd89125cf6477b43b66f4c4cc1bbaf23620c518f3543fda7645a7578a")
  throw Error("foreign record registry");
const read = (...p) => JSON.parse(readFileSync(join(...p), "utf8"));
const files = JSON.parse(source).batches[split].records;
const sites = new Map();
const values = (x) => (Array.isArray(x) ? x : [x]);
const str = (v) => typeof v === "string" && v.length > 0 && v === v.trim();
const sorted = (v) => [...v].sort();
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const sum = (a) => a.reduce((t, v) => t + v, 0);
const key = (x) => JSON.stringify(x);
const eq = (a, b) => same(sorted(a), sorted(b));
const totalClaims = (m) => sum(Array.from(m.values(), (v) => v.length));
const add = (m, k, v) => {
  if (!m.has(k)) m.set(k, []);
  m.get(k).push(v);
};
for (const [f, v] of Object.entries(files)) {
  const name = "S" + String(v.site + 1).padStart(2, "0");
  const original = readFileSync(join(work, "refs", v.file));
  if (sha(original) !== v.digest || !original.equals(readFileSync(join(work, split, name, f))))
    throw Error("input mismatch");
  add(sites, name, { kind: v.kind, seal: v.digest, data: JSON.parse(original.toString("utf8")) });
}

function power(text) {
  if (typeof text !== "string") return null;
  const m = /^(\d+)(?:\.(\d+))?\s*(W|kW|mW)$/.exec(text.trim());
  if (!m) return null;
  const places = BigInt(10) ** BigInt((m[2] || "").length);
  const digits = BigInt(m[1] + (m[2] || ""));
  const fixed = digits * { W: 1000n, kW: 1000000n, mW: 1n }[m[3]];
  if (fixed % places !== 0n || fixed <= 0n || fixed / places > 100000000n) return null;
  return Number(fixed / places);
}

function moduleList(n) {
  const chips = Object.values(n.gpu_devices ?? {});
  if (
    !chips.length ||
    chips.length > 32 ||
    chips.some(
      (d) =>
        !str(d.device) ||
        !str(d.model) ||
        !str(d.vendor) ||
        !Number.isSafeInteger(d.memory) ||
        d.memory <= 0,
    )
  )
    return null;
  if (new Set(chips.map((v) => v.device)).size !== chips.length) return null;
  return chips;
}

function recheck(records, folder, decision) {
  const issues = [];
  const discrepancies = [];
  const counts = {};
  const push = (a, b) => {
    if (!same(a, b)) discrepancies.push([a, b]);
  };
  const byRole = (k) => records.filter((r) => r.kind === k);
  const nodes = byRole("node");
  const feeders = byRole("pdu");
  const terminal = new Map();
  const powerPorts = new Map();
  const grouped = new Map();
  const operator = new Map();
  const relation = new Map();
  const meters = new Set();
  const feeds = new Set();
  const byId = new Map(nodes.map((v) => [v.data.uid, v]));
  if (new Set(records.map((r) => r.seal)).size !== records.length)
    issues.push("duplicate_document");
  if (records.some((r) => r.data.type !== r.kind)) issues.push("role_disagreement");
  if (byId.size !== nodes.length) issues.push("repeated_equipment");
  if (new Set(feeders.map((r) => r.data.uid)).size !== feeders.length)
    issues.push("repeated_resource");
  for (const { data: p } of feeders) {
    if (!p.ports) continue;
    for (const [addr, target] of Object.entries(p.ports)) {
      for (const v of values(target)) {
        const name = typeof v === "string" ? v : v.uid;
        const term = key([p.uid, addr]);
        if (!str(name)) issues.push("unreadable_receipt");
        add(terminal, term, name);
        add(operator, name, term);
      }
    }
  }
  const declared = new Map();
  let gaugeCount = 0;
  let outletCount = 0;
  for (const { data: n, seal } of nodes) {
    if (str(n.nodeset)) add(grouped, n.nodeset, { n, seal });
    const sockets = n.pdu || [];
    for (const r of sockets) {
      const position = key([r.uid, String(r.port)]);
      add(declared, n.uid, position);
      if (!("kind" in r)) {
        add(powerPorts, n.uid, r.uid);
        feeds.add(r.uid);
        outletCount++;
      } else if (r.kind === "wattmetre-only") {
        meters.add(r.uid);
        gaugeCount++;
      } else issues.push("unknown_connector");
    }
  }
  const ambiguous = new Set([...meters].filter((v) => feeds.has(v)));
  for (const { data: n, seal } of nodes) {
    const chips = moduleList(n);
    const requested = declared.get(n.uid) ?? [];
    if (
      !chips ||
      !powerPorts.has(n.uid) ||
      !eq(requested, operator.get(n.uid) ?? []) ||
      requested.some(
        (k) =>
          ambiguous.has(JSON.parse(k)[0]) ||
          terminal.get(k).some((v) => !declared.get(v)?.includes(k)),
      )
    )
      continue;
    const estimates = chips.map((c) => power(c.power_default_limit));
    if (estimates.includes(null) || new Set(requested).size !== requested.length) continue;
    relation.set(seal, {
      load: sum(estimates),
      count: chips.length,
      groups: new Set(powerPorts.get(n.uid)),
      pins: powerPorts.get(n.uid).length,
    });
  }
  const complete = [];
  for (const group of grouped.values()) {
    if (group.length < 2) continue;
    const rows = group.map(({ n }) => moduleList(n));
    if (rows.some((v) => v === null) || new Set(rows.map((v) => v.length)).size !== 1) continue;
    const all = new Set(rows.flat().map((v) => key([v.vendor, v.model, v.memory])));
    if (all.size !== 1) continue;
    complete.push(key([sorted(group.map((v) => v.seal)), group.length, rows[0].length]));
  }
  const verified = [];
  for (const code of Object.keys(decision.populations)) {
    const pub = read(folder, "groups", code, "source.json");
    const g = pub.facts.compute_pool;
    push(g.aggregate_packages, g.nodes * g.packages_per_node);
    verified.push(key([sorted(pub.evidence.members), g.nodes, g.packages_per_node]));
  }
  const matched = join(folder, "physical/matched.json");
  let passed = 0;
  let expanded = 0;
  let conflictEdges = 0;
  if (existsSync(matched)) {
    const { evidence: e, observed: o } = read(matched);
    push(e.members.length, new Set(e.members).size);
    push(e.members.length, o.weights.length);
    push(e.members.length, o.exclusive.length);
    const supplied = new Map();
    const actual = new Map();
    for (const [i, id] of e.members.entries()) {
      const job = relation.get(id);
      if (!job) {
        issues.push("unconfirmed_job");
        continue;
      }
      push(job.load, o.weights[i]);
      push(job.count, e.modules[i]);
      push(job.pins, e.connector_counts[i]);
      for (const r of job.groups) add(supplied, r, i);
      for (const r of o.exclusive[i]) add(actual, r, i);
      passed++;
      expanded += job.count;
    }
    if (!eq(Array.from(supplied.values(), key), Array.from(actual.values(), key)))
      issues.push("mismatched_resources");
    push(actual.size, e.n_resources);
    for (let a = 0; a < e.members.length; a++)
      for (let b = 0; b < a; b++) {
        const x = relation.get(e.members[a]),
          y = relation.get(e.members[b]);
        if (!x || !y) continue;
        const overlap = Array.from(x.groups).some((v) => y.groups.has(v));
        if (overlap) conflictEdges++;
        push(
          overlap,
          o.exclusive[a].some((v) => o.exclusive[b].includes(v)),
        );
      }
  }
  const extras = verified.filter((a) => !complete.includes(a)).length;
  if (extras) issues.push("unconfirmed_populations");
  const declaredOnly = complete.filter((a) => !verified.includes(a)).length;
  const outside = Array.from(operator.keys()).filter((x) => !byId.has(x));
  const st = decision.stats;
  const totals = st.connections;
  const gpu = nodes.map((r) => moduleList(r.data)).filter((v) => v);
  const quantities = [
    [nodes.length, st.devices],
    [feeders.length, st.resources],
    [gpu.length, st.with_modules],
    [sum(gpu.map((v) => v.length)), st.modules],
    [outletCount, totals.supply_claims],
    [gaugeCount, totals.instrument_claims],
    [totalClaims(operator), totals.reverse_claims],
    [outside.length, totals.out_of_scope_loads],
  ];
  const classDifferences = quantities.filter(([a, b]) => a !== b);
  Object.assign(counts, {
    nodes: nodes.length,
    feeders: feeders.length,
    groups: grouped.size,
    supply: outletCount,
    gauges: gaugeCount,
    claims: totalClaims(operator),
    outOfScope: outside.length,
    withDevices: gpu.length,
    devices: sum(gpu.map((v) => v.length)),
    confirmedGroups: verified.length - extras,
    excessGroups: extras,
    skippedGroups: declaredOnly,
    joined: passed,
    devicesInJoined: expanded,
    potential: relation.size,
    conflictEdges,
  });
  return {
    counts,
    issues: [...new Set(issues)],
    disagreements: discrepancies.length,
    countDifferences: classDifferences,
    scope: decision.scope,
  };
}

const cases = {};
const index = read(run, "release", "catalog.json").groups;
for (const [site, rows] of [...sites.entries()].sort(([a], [b]) => a.localeCompare(b))) {
  const options = Object.keys(index).filter((id) => {
    const candidate = read(run, "release/parts", id, "summary.json");
    return eq(
      Object.values(candidate.packet.materials).map((r) => r.primary),
      new Set(rows.map((r) => r.seal)),
    );
  });
  if (options.length !== 1) throw Error("scope mismatch");
  const name = options[0];
  const item = recheck(rows, join(run, "release/parts", name), index[name]);
  cases[site] = item;
  console.log(
    site,
    item.counts.confirmedGroups,
    item.counts.joined,
    item.counts.potential,
    item.issues,
    item.disagreements,
    item.countDifferences,
  );
}
const result = {
  split,
  cases,
  engine: sha(readFileSync(fileURLToPath(import.meta.url))),
  content: read(run, "receipt.json").content,
};
writeFileSync(dest, JSON.stringify(result, null, 2) + "\n", { flag: "wx" });
