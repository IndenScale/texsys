import { spawnSync } from "node:child_process";
import { copyFile, mkdir, writeFile } from "node:fs/promises";
import path from "node:path";
import { pathToFileURL } from "node:url";
import {
  assets,
  desktop,
  pythonExecutable,
  renderer as productionRenderer,
  repo,
} from "./main/paths.mjs";

const devIndex = process.argv.indexOf("--dev-output");
const watching = devIndex !== -1;
const renderer = watching ? path.resolve(process.argv[devIndex + 1]) : productionRenderer;
const { loadEsbuild } = await import(pathToFileURL(path.join(assets, "esbuild.mjs")).href);
const esbuild = loadEsbuild(path.join(repo, "package.json"));
function capture(bin, args, input) {
  const result = spawnSync(bin, args, {
    cwd: repo,
    input,
    encoding: "utf8",
    maxBuffer: 8 * 1024 * 1024,
  });
  if (result.error) throw result.error;
  if (result.status !== 0) throw new Error(result.stderr || `${bin} exited with ${result.status}`);
  return result.stdout;
}
const discovered = JSON.parse(
  capture(pythonExecutable(), ["-I", "-m", "texsys.studio.sidecar", "--plugins"]),
);
await mkdir(renderer, { recursive: true });
capture(
  process.execPath,
  [path.join(assets, "build.mjs")],
  JSON.stringify({
    root: repo,
    host: path.join(desktop, "renderer", "init.ts"),
    output: renderer,
    watchInputs: watching,
    plugins: discovered.plugins.map((plugin) => plugin.frontend),
  }),
);
const preload = await esbuild.build({
  entryPoints: [path.join(desktop, "preload.ts")],
  bundle: true,
  format: "cjs",
  platform: "node",
  external: ["electron"],
  metafile: watching,
  absWorkingDir: repo,
  outfile: path.join(renderer, "preload.cjs"),
});
const routes = await esbuild.build({
  entryPoints: [path.join(assets, "studio-routes.ts")],
  format: "esm",
  write: false,
});
const moduleUrl =
  "data:text/javascript;base64," + Buffer.from(routes.outputFiles[0].contents).toString("base64");
const { studioRoutes } = await import(moduleUrl);
await writeFile(path.join(renderer, "routes.json"), JSON.stringify(Object.keys(studioRoutes)));
await copyFile(path.join(assets, "favicon.svg"), path.join(renderer, "favicon.svg"));
for (const name of ["index.html", "preview.html"])
  await copyFile(path.join(desktop, "renderer", name), path.join(renderer, name));
await writeFile(path.join(renderer, "plugins.json"), JSON.stringify(discovered));
if (watching) {
  const { readFile } = await import("node:fs/promises");
  const inputs = new Set(
    JSON.parse(await readFile(path.join(renderer, "watch-inputs.json"), "utf8")),
  );
  for (const entry of Object.keys(preload.metafile.inputs)) inputs.add(path.resolve(repo, entry));
  for (const entry of ["index.html", "preview.html"])
    inputs.add(path.join(desktop, "renderer", entry));
  inputs.add(path.join(assets, "favicon.svg"));
  inputs.add(path.join(assets, "studio-routes.ts"));
  await writeFile(path.join(renderer, "watch-inputs.json"), JSON.stringify([...inputs]));
}
console.log(
  `Built Tex Studio renderer and preload with ${discovered.plugins.length} workbench(es).`,
);
