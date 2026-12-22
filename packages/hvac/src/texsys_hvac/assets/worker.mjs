import fs from "node:fs";
import path from "node:path";
import crypto from "node:crypto";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const root = process.argv[2];
const elkPath = process.argv[3];
const require = createRequire(path.join(root, "package.json"));
if (typeof globalThis.Bun === "undefined") throw new Error("Bun is required");
const ELK = require(elkPath);
function createElk() {
  const savedSelf = globalThis.self;
  try {
    delete globalThis.self;
    return new ELK();
  } finally {
    if (savedSelf !== undefined) globalThis.self = savedSelf;
  }
}
const assets = path.dirname(fileURLToPath(import.meta.url));
const request = JSON.parse(fs.readFileSync(0, "utf8"));
if (request.schema_version !== 1) throw new Error("Unsupported graphics worker protocol.");
const inputs = [
  "graphics-lock.json",
  "locale.ts",
  "analysis.ts",
  "types.ts",
  "symbols.ts",
  "graphics.tsx",
  "viewer.tsx",
  "simulation.tsx",
  "server.tsx",
  "style.css",
  "worker.mjs",
];
const hash = crypto.createHash("sha256");
for (const name of inputs) hash.update(name).update(fs.readFileSync(path.join(assets, name)));
hash.update(fs.readFileSync(elkPath));
hash.update(Bun.version);
const sourceDigest = hash.digest("hex");

async function compile(entry, platform, filename) {
  const destination = path.join(root, filename);
  const built = await Bun.build({
    entrypoints: [path.join(assets, entry)],
    target: platform,
    format: platform === "node" ? "cjs" : "iife",
    minify: true,
    define: { "process.env.NODE_ENV": '"production"' },
  });
  if (!built.success || built.outputs.length !== 1) {
    throw new Error(built.logs.map((item) => item.message).join("\n") || "Bun.build failed");
  }
  fs.writeFileSync(destination, Buffer.from(await built.outputs[0].arrayBuffer()), { flag: "wx" });
  return destination;
}

const serverFile = await compile("server.tsx", "node", "server.cjs");
const server = require(serverFile);
const document = request.document;
const metadata = {
  renderer: "react-svg/1",
  source_digest: `sha256:${sourceDigest}`,
  react: require("react/package.json").version,
  react_dom: require("react-dom/package.json").version,
  bun_version: Bun.version,
  scheduler: require("scheduler/package.json").version,
  server_digest: `sha256:${crypto.createHash("sha256").update(fs.readFileSync(serverFile)).digest("hex")}`,
};

if (request.operation === "prepare") {
  server.prepareGraphics(document);
  const options = request.layout_options;
  const graph = {
    id: "system",
    layoutOptions: options,
    children: document.nodes.map((node) => ({
      id: node.id,
      width: node.width,
      height: node.height,
      layoutOptions: { "elk.portConstraints": "FIXED_POS" },
      ports: node.ports.map((port) => ({
        id: port.id,
        x: port.x,
        y: port.y,
        width: 0,
        height: 0,
        layoutOptions: { "elk.port.side": port.side },
      })),
    })),
    edges: document.edges.map((edge) => ({
      id: edge.id,
      sources: [edge.source],
      targets: [edge.target],
    })),
  };
  const result = await createElk().layout(graph);
  const nodes = new Map(result.children.map((node) => [node.id, node]));
  const edges = new Map(result.edges.map((edge) => [edge.id, edge]));
  const round = (value) => Math.round(value * 1000) / 1000;
  for (const node of document.nodes) {
    node.x = round(nodes.get(node.id).x);
    node.y = round(nodes.get(node.id).y);
  }
  for (const edge of document.edges) {
    const sections = edges.get(edge.id).sections ?? [];
    if (sections.length !== 1) throw new Error(`Expected one routed section: ${edge.id}`);
    const section = sections[0];
    edge.points = [section.startPoint, ...(section.bendPoints ?? []), section.endPoint].map(
      (point) => ({ x: round(point.x), y: round(point.y) }),
    );
    const pair = edge.points
      .slice(1)
      .map((point, index) => [edge.points[index], point])
      .sort(
        (a, b) =>
          Math.abs(b[0].x - b[1].x) +
          Math.abs(b[0].y - b[1].y) -
          (Math.abs(a[0].x - a[1].x) + Math.abs(a[0].y - a[1].y)),
      )[0];
    edge.label_position = {
      x: round((pair[0].x + pair[1].x) / 2),
      y: round((pair[0].y + pair[1].y) / 2 - 15),
    };
  }
  process.stdout.write(JSON.stringify({ schema_version: 1, document, metadata }));
} else if (request.operation === "render") {
  const browser = fs.readFileSync(await compile("viewer.tsx", "browser", "viewer.js"), "utf8");
  const style = fs.readFileSync(path.join(assets, "style.css"), "utf8");
  process.stdout.write(
    JSON.stringify({
      schema_version: 1,
      svg: server.renderSvg(document),
      html: server.renderHtml(document, browser, style, request.results),
      metadata,
    }),
  );
} else {
  throw new Error(`Unknown graphics operation: ${request.operation}`);
}
