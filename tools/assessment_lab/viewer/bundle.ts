/** Build a portable read-only review room. Zip entries are the independently regenerated delivery packages. */
import { readFileSync, writeFileSync, existsSync, mkdirSync } from "node:fs";
import { join, resolve, dirname, relative } from "node:path";
import { gzipSync, zipSync } from "fflate";

const [work, bundle, dest] = Bun.argv.slice(2);
if (!dest) throw Error("usage: bun bundle.ts work study-folder out.html");
const here = import.meta.dir;
const src = resolve(here, "../../..");
const archive = join(src, "benchmarks/transfer/evidence");
const bytes = (p: string) => readFileSync(p);
const read = (p: string) => JSON.parse(readFileSync(p, "utf8"));
const memo = (name: string) => read(join(archive, name + ".json"));
const sha = (data: Uint8Array | string) =>
  "sha256:" + new Bun.CryptoHasher("sha256").update(data).digest("hex");
function need(v: unknown, label: string) {
  if (!v) throw Error(label);
}
const inputs: Record<string, string> = {};
const fixed = (name: string, path: string, want?: string) => {
  const data = bytes(path);
  const id = sha(data);
  if (want) need(want === id, "Changed input " + name);
  inputs[name] = id;
  return data;
};
const portable = (data: Uint8Array) => Buffer.from(data).toString("base64");
const pack = (data: any) =>
  portable(gzipSync(new TextEncoder().encode(JSON.stringify(data)), { level: 6, mtime: 0 }));
const products = memo("delivery/products");
const book = JSON.parse(
  fixed("catalog", join(bundle, "catalog.json"), products.summary).toString(),
);
need(
  products.identities === read(join(bundle, "receipt.json")).identities,
  "New delivery not checked",
);
for (const [path, seal] of Object.entries<string>(products.policy))
  fixed(path, join(src, path), seal);
const tasks: Record<string, string> = {};
for (const [key, row] of Object.entries<any>(book.tasks)) {
  need(
    /^[A-Z][0-9]{2,6}\/(?:diagnose-)?(?:fixture|transfer|fabric|thermal)(?:-\d{2,4})?$/.test(key),
    "Bad lookup key",
  );
  const file = bytes(join(bundle, "tasks", key + ".zip"));
  need(sha(file) === row.archive, "Corrupt package " + key);
  tasks[key] = portable(file);
}
need(
  products.counts.packets === Object.keys(tasks).length &&
    products.sources === Object.keys(book.subjects).length,
  "Incomplete corpus",
);
const matrix: any = Bun.TOML.parse(
  fixed("maturity", join(src, "benchmarks/engineering/maturity.toml")).toString(),
);
for (const topic of matrix.topics) {
  need(
    topic.scores.length === matrix.axes.length &&
      topic.scores.every(
        (x: number) => Number.isInteger(x) && x >= 0 && x < matrix.levels.length,
      ) &&
      Number.isInteger(topic.grade) &&
      topic.grade >= 0 &&
      topic.grade < matrix.levels.length,
    "Invalid grade",
  );
  for (const path of topic.refs) need(existsSync(join(src, path)), "No matrix evidence " + path);
}
const v5 = memo("measure-v5").runs;
const v6 = memo("transfer-6/index");
const v6ml = memo("transfer-6/interfaces");
const v4ml = ["program", "program-diagnostics"].map((k) => {
  const t = memo("transfer-4/" + k);
  return { model: t.model, counts: t.counts };
});
const groups: Record<string, any> = {};
for (const [key, row] of Object.entries<any>(v5.v5.groups)) {
  groups[key] = {
    n: row.subjects,
    verified: row.verified,
    distinct: row.distinct,
    raw: row.tasks,
    time: row.costs.wall_ms,
    read: row.costs.read_ms,
    solve: row.costs.solve_ms,
    qa: row.costs.qa_ms,
    prior: v5.v4.groups[key]?.verified,
  };
}
for (const [key, row] of Object.entries<any>(v6.groups)) {
  groups[key] = {
    n: row.total,
    verified: row.subjects,
    distinct: row.unique,
    raw: row.tasks,
    time: row.first_run.wall_ms,
    read: row.first_run.read_ms,
    solve: row.first_run.solve_ms,
    qa: row.first_run.qa_ms,
    native: row.first_run.native_s,
    first: row.first,
  };
}
const reviews: Record<string, any> = {};
for (const name of ["reviewed", "reviewed-extra", "reviewed-tables"]) {
  for (const [key, note] of Object.entries<any>(
    read(join(src, "benchmarks/transfer", name + ".json")).subjects,
  ))
    reviews[key] = { position: note.position, note: note.note };
}
const logs = {
  reviews,
  groups,
  interfaces: {
    metrics: v6ml.metrics,
    model: v4ml[0].model,
    previous: v4ml.map((q) => q.counts),
    algorithms: v6ml.algorithms,
    failed: v6ml.failed_classes,
  },
  ordering: memo("transfer-5/order").counts,
  delivery: memo("delivery/opposition").counts,
  v5: {
    previous: v5.v4.verified,
    current: v5.v5.verified,
    distinct: v5.v5.distinct,
    raw: v5.v5.tasks,
    n: v5.v5.total,
  },
  v6: { distinct: v6.classes, raw: v6.variants, prior: v6.prior },
  structured: memo("structured/independent").stats,
  native: memo("native/controls").report,
  regressions: [] as any[],
};
for (const name of ["kd4", "ad1", "kd4-negative", "ad1-negative"]) {
  const d = join(work, name);
  const manifest = read(join(d, "manifest.json"));
  const file = (k: string) => fixed(name + "/" + k, join(d, k), manifest.files[k].sha256);
  const model = JSON.parse(file("report.json").toString());
  const lookup = JSON.parse(file("objects.json").toString());
  need(manifest.report === model.digest && model.digest === lookup.report, "Detached geometry");
  const sheets = Object.fromEntries(
    Object.keys(manifest.files)
      .filter((k) => k.endsWith(".svg"))
      .map((k) => [k, portable(file(k))]),
  );
  logs.regressions.push({
    name,
    sheets,
    digest: model.digest,
    status: model.status,
    parts: lookup.targets,
    boxes: model.geometry,
    conditions: model.facts.scenarios,
    sequence: model.facts.sequence,
    metrics: model.metrics,
    checks: model.checks,
    bom: model.bom,
    keyData: model.facts.keys,
    assumptions: model.assumptions,
    source: model.input_digest,
    scope: model.scope,
  });
}
const accessories: Record<string, any> = {};
function accessory(name: string, sources: Record<string, Uint8Array>) {
  const blob = zipSync(sources, { level: 5, mtime: new Date(2020, 0, 1) });
  accessories[name] = { digest: sha(blob), body: portable(blob) };
}
const native = read(join(work, "kinative3/result.json"));
const nativePack: Record<string, Uint8Array> = {};
for (const [name, seal] of Object.entries<string>(native.artifacts)) {
  if (
    !/^build\/(manufacturing\/)?matrix[\w.-]*\.(?:kicad_pcb|kicad_pro|kicad_sch|step|gbr|drl|glb|gbrjob|d356)$/.test(
      name,
    ) &&
    !/^build\/(?:fp-lib-table|lib\/[A-Za-z0-9_./-]+)$/.test(name)
  )
    continue;
  need(!name.split("/").includes(".."), "Invalid part name");
  nativePack[name.slice(6)] = fixed("native/" + name, join(work, "kinative3", name), seal);
}
need(nativePack["matrix.glb"] && native.status === "pass", "Missing native mesh");
for (const name of ["plate.step", "plate.dxf", "readback.json"])
  nativePack["plate/" + name] = fixed("plate/" + name, join(work, "plate-final", name));
const cad = read(join(work, "plate-final/readback.json"));
const bim = read(join(work, "bim2/readback.json"));
need(bim.status === "pass" && cad.release === false, "Unexpected CAD scope");
need(
  bim.input === logs.regressions[1].source &&
    cad.input === native.results.build.input &&
    cad.input === logs.regressions[0].source,
  "CAD source drift",
);
nativePack["README.txt"] = Buffer.from(
  "KiCad 9.0.2 · 试验件。KiSwitch Kailh MX 资源与许可见 lib，来源 https://github.com/perigoso/keyswitch-kicad-library 。本工程使用 lib 作为 KICAD6_3RD_PARTY 的值。二极管外形引用 KiCad 9 标准库。定位板读回数据和二维图见 plate。\n",
);
accessory("board", nativePack);
accessory("facility", {
  "service.ifc": fixed("IFC", join(work, "bim2/service.ifc"), bim.file),
  "readback.json": bytes(join(work, "bim2/readback.json")),
});
const approved = fixed("research", join(archive, "reporting/summary.json"));
const evidence = JSON.parse(approved.toString());
for (const [k, v] of Object.entries<string>(evidence.inputs)) {
  need(!k.split("/").includes("..") && /^[a-zA-Z0-9_./-]+$/.test(k), "Unexpected evidence key");
  need(sha(bytes(join(archive, k))) === v, "Changed study " + k);
}
const review = JSON.parse(
  fixed("projection-receipt", join(archive, "delivery/catalogue.json")).toString(),
);
fixed(
  "projection-source",
  join(src, "tools/assessment_lab/studies/review_sources.py"),
  review.program,
);
const designMedia = fixed("projected-choices", join(work, "visual31/designs.json"), review.digest);
need(
  evidence.inputs["transfer-31/method.json"] === review.policy &&
    Object.values<any>(evidence.catalogues.totals).reduce((s, x) => s + x.tasks, 0) ===
      review.counts.executable &&
    Object.values<any>(evidence.catalogues.totals).reduce((s, x) => s + x.n, 0) ===
      review.counts.raw,
  "Incomplete study",
);
const attempts = fixed(
  "three-repeats",
  join(archive, "transfer-30/repeatability.json"),
  evidence.inputs["transfer-30/repeatability.json"],
);
const library = portable(gzipSync(designMedia, { level: 6, mtime: 0 }));
const data = pack({
  evidence,
  catalogueReceipt: review,
  records: JSON.parse(attempts.toString()).records,
  book,
  matrix,
  logs,
  exchange: {
    bodies: bim.geometry_checked,
    connections: bim.connections_checked,
    schema: bim.schema,
    board: cad.board,
    plate: cad.plate,
  },
});
async function script() {
  const result = await Bun.build({
    entrypoints: [join(here, "app.ts")],
    target: "browser",
    format: "iife",
    minify: true,
  });
  if (!result.success) throw Error(result.logs.map((l) => l.message).join("\n"));
  need(result.outputs.length === 1, "Expected self-contained JavaScript");
  return (await result.outputs[0].text()).replace(/<\/script/gi, "<\\/script");
}
const notices = ["three", "fflate"]
  .map((k) => k + "\n" + readFileSync(join(here, "node_modules", k, "LICENSE"), "utf8"))
  .join("\n\n");
const assisted = fixed("export-receipt", join(archive, "delivery/replayed.json"));
const offline = JSON.parse(assisted.toString());
fixed("exports", join(archive, "delivery/exports.json"), offline.index);
for (const [file, pin] of Object.entries<string>(offline.program)) {
  need(/^[a-z_]+\.py$/.test(file), "Unexpected export verifier path");
  fixed("export-" + file, join(src, "tools/assessment_lab/studies", file), pin);
}
need(
  offline.mode === "catalogue" &&
    offline.input === review.digest &&
    offline.records === review.counts.decisions + review.counts.raw - review.counts.executable,
  "Missing replay",
);
const scenarioFolder = join(archive, "delivery/scenarios");
const approval = JSON.parse(
  fixed(
    "action-approval",
    join(scenarioFolder, "approval.json"),
    "sha256:b8b161dc19b387dfd0f5e89eed5ef15b28e54e687f68a5cf47babad5750ad348",
  ).toString(),
);
const checked = JSON.parse(
  fixed(
    "action-replay",
    join(scenarioFolder, "recompute.json"),
    "sha256:56ec5809502c272b58aa28d1a3772530cf6b14faada02de09d7d32741afa550a",
  ).toString(),
);
const tests = JSON.parse(
  fixed(
    "action-repeatability",
    join(scenarioFolder, "repeatability.json"),
    "sha256:21da295d8eba1577cc2f880c6321a4f26a1c2c72a44fb305dff1331d4fa9e04f",
  ).toString(),
);
const programs = {
  "replay.py": checked.replayer,
  "validate_scene.py": checked.audit,
  "publish.py": approval.issuer,
  "repeatability.py": tests.method,
};
for (const [file, pin] of Object.entries<string>(programs))
  fixed("action-" + file, join(src, "tools/assessment_lab/scenarios", file), pin);
for (const [file, pin] of Object.entries<string>(approval.inputs))
  fixed("source-" + file, join(archive, file), pin);
for (const [file, pin] of Object.entries<string>(approval.closure.files))
  fixed("source-" + file, join(src, file), pin);
const designs = Object.values<any>(approval.records).reduce(
  (n, v) => n + Object.keys(v.roles).length,
  0,
);
need(
  checked.approval === inputs["action-approval"] &&
    checked.mode === "all" &&
    checked.book === approval.content &&
    checked.records === designs &&
    tests.after === checked.approval &&
    tests.stats.checked === designs &&
    Object.values<any>(tests.seeds).every(
      (r) => r.checked === checked.scopes.joint && !r.changed.length,
    ),
  "Inconsistent replay of scenarios",
);
const actions = portable(
  gzipSync(fixed("action-views", join(work, "vision/fixed/scenarios.json"), approval.content), {
    level: 6,
    mtime: 0,
  }),
);
const lineage = join(archive, "delivery/lineage");
const replayPath = join(src, "tools/assessment_lab/lineage");
const register = JSON.parse(
  fixed(
    "trace-manifest",
    join(lineage, "manifest.json"),
    "sha256:7a16d4e386986c5b92db96361488f4668a22f355c3a8de30ab92100f2b2b6ae5",
  ).toString(),
);
const audit = JSON.parse(
  fixed(
    "trace-review",
    join(lineage, "audit.json"),
    "sha256:f4d44e90280acdfe2994fae7c1da83f36010bc208eb19bf9f537bf3b32578286",
  ).toString(),
);
need(
  audit.register === inputs["trace-manifest"] &&
    register.summary === inputs.research &&
    register.count === audit.count &&
    audit.items === Object.keys(register.items).length &&
    audit.totals.pass === register.decisions.pass &&
    audit.totals.fail === register.decisions.fail,
  "Invalid comparison table",
);
for (const [name, ref] of Object.entries<string>({
  "audit.py": audit.checker,
  "replay.py": audit.verifier,
  "binder.py": register.code,
  "rescore.py": register.closure.replay,
})) {
  fixed("trace-source-" + name, join(replayPath, name), ref);
}
const folder = join(work, "lineage45a");
const traceSource = (label: string, ref: string) =>
  portable(
    gzipSync(fixed("trace-" + label, join(folder, label + ".json"), ref), { level: 6, mtime: 0 }),
  );
const inventory = traceSource("catalog", register.catalog);
const proposals = JSON.stringify(
  Object.fromEntries(
    Object.entries<string>(register.parts).map(([k, v]) => [k, traceSource(k, v)]),
  ),
);
const blocks = {
  inventory,
  proposals,
  actions,
  index: data,
  catalogue: library,
  packets: JSON.stringify(tasks),
  native: JSON.stringify(accessories),
};
const anchors = Object.entries(blocks).map(([key, value]) => [key, sha(value).slice(7)]);
const js = `void (async()=>{
  for(const [key,pin] of ${JSON.stringify(anchors)}){
    const bytes=new TextEncoder().encode(document.getElementById(key).textContent);
    const digest=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",bytes))).map(x=>x.toString(16).padStart(2,"0")).join("");
    if(pin!==digest)throw Error("changed data");
  }
  ${await script()}
})().catch(()=>{
 const stop=document.createElement("main");
 stop.setAttribute("role","alert");
 stop.id="invalid-review";
 stop.textContent="无法校验工程资料。请使用完整的评阅文件重新打开。";
 document.body.replaceChildren(stop);
});`;
const style = ["room.css", "studies.css", "actions.css", "lineage.css"]
  .map((f) => readFileSync(join(here, f), "utf-8"))
  .join("\n");
const policyHash = new Bun.CryptoHasher("sha256").update(js).digest("base64");
const csp =
  "default-src 'none'; img-src blob: data:; style-src 'unsafe-inline'; script-src 'sha256-" +
  policyHash +
  "'; connect-src blob: data:; base-uri 'none'; form-action 'none'";
const html = [
  '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">',
  '<meta http-equiv="Content-Security-Policy" content="' +
    csp +
    '"><meta name="color-scheme" content="light dark"><title>TexSys · 工程环境库</title>',
  '<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,' +
    portable(bytes(join(here, "public/icon.svg"))) +
    '">',
  "<style>" +
    style +
    '</style></head><body><div id="app"></div><noscript>请启用 JavaScript 查看工程资料。</noscript>',
  '<script type="text/plain" id="licenses">' +
    notices.replace(/<\/script/gi, "<\\/script") +
    "</script>",
  '<script type="application/octet-stream" id="index">' + data + "</script>",
  '<script type="application/octet-stream" id="catalogue">' + library + "</script>",
  '<script type="application/octet-stream" id="actions">' + actions + "</script>",
  '<script type="application/octet-stream" id="inventory">' + inventory + "</script>",
  '<script type="application/json" id="proposals">' + proposals + "</script>",
  '<script type="application/json" id="packets">' + blocks.packets + "</script>",
  '<script type="application/json" id="native">' + blocks.native + "</script>",
  "<script>" + js + "</script></body></html>",
].join("\n");
mkdirSync(dirname(dest), { recursive: true });
writeFileSync(dest, html, { flag: "wx" });
const receipt = {
  html: sha(html),
  size: Buffer.byteLength(html),
  script: sha(js),
  style: sha(style),
  source: relative(src, here),
  packets: products.identities,
  inputs,
};
writeFileSync(dest + ".json", JSON.stringify(receipt, null, 2) + "\n", { flag: "wx" });
console.log(receipt.html, receipt.size);
