import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { loadEsbuild } from "../../src/texsys/assets/studio/esbuild.mjs";

const here = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(here, "..", "..");
const esbuild = loadEsbuild(path.join(repoRoot, "package.json"));

// 1. Export authoritative JSON Schemas from Python kernel
const pythonCandidates = [
  path.join(
    repoRoot,
    ".venv",
    process.platform === "win32" ? "Scripts" : "bin",
    process.platform === "win32" ? "python.exe" : "python",
  ),
  "python3",
];
const py = pythonCandidates.find((c) => c === "python3" || fs.existsSync(c)) ?? "python3";
const schemasDir = path.join(here, "schemas");
execFileSync(py, ["-m", "texsys", "schema", "export", "-o", schemasDir], {
  cwd: repoRoot,
  stdio: "inherit",
});

// 2. Bundle thin VS Code / Antigravity extension with esbuild
const distDir = path.join(here, "dist");
fs.mkdirSync(distDir, { recursive: true });
await esbuild.build({
  entryPoints: [path.join(here, "src", "extension.ts")],
  outfile: path.join(distDir, "extension.js"),
  bundle: true,
  platform: "node",
  format: "cjs",
  target: "node20",
  external: ["vscode"],
  sourcemap: true,
});

// 3. Bundle shared host-agnostic ViewBridge Webviews (3D Scene/Drawio/SVG + Editable LayoutEditor)
await esbuild.build({
  entryPoints: [path.join(here, "webview", "artifact-viewer.tsx")],
  outfile: path.join(distDir, "webview.js"),
  bundle: true,
  platform: "browser",
  format: "iife",
  target: "es2022",
  jsx: "automatic",
  minify: true,
  nodePaths: [path.join(repoRoot, "node_modules")],
});

await esbuild.build({
  entryPoints: [path.join(here, "webview", "layout-editor.tsx")],
  outfile: path.join(distDir, "layout-webview.js"),
  bundle: true,
  platform: "browser",
  format: "iife",
  target: "es2022",
  jsx: "automatic",
  minify: true,
  nodePaths: [path.join(repoRoot, "node_modules")],
});

await esbuild.build({
  entryPoints: [path.join(here, "webview", "rack-planner.tsx")],
  outfile: path.join(distDir, "rack-planner-webview.js"),
  bundle: true,
  platform: "browser",
  format: "iife",
  target: "es2022",
  jsx: "automatic",
  minify: true,
  nodePaths: [path.join(repoRoot, "node_modules")],
});

console.log(
  `Built texsys-vscode extension + ViewBridge webviews into ${path.relative(repoRoot, distDir)}`,
);
