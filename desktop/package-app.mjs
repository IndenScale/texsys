// Assemble the current platform's Electron distribution with only locked runtime dependencies.
import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { createRequire } from "node:module";
import { desktop, pythonExecutable, renderer, sharedAssets } from "./main/paths.mjs";
import { managedRuntime } from "./main/agent/common.mjs";

const require = createRequire(import.meta.url);
const manifest = require("./package.json");
const { packages } = require("./package-lock.json");
const { platform, arch } = process;
const args = process.argv.slice(2);
if (args.some((arg) => arg !== "--with-agent"))
  throw new Error("Usage: npm run package:app -- [--with-agent]");
const agent = args.includes("--with-agent") && managedRuntime();
if (args.includes("--with-agent") && !agent) throw new Error("Run npm run setup:agent first.");
const buildDirectory = path.join(desktop, "build");
const output = path.join(buildDirectory, platform + "-" + arch);
const mac = platform === "darwin";
const appBundleName = manifest.productName + ".app";
const marker = "tex-studio-package.json";
if (fs.existsSync(output) && !fs.existsSync(path.join(output, marker)))
  throw new Error(
    "Output directory already exists and is not a generated Tex Studio package: " + output,
  );
function findAdditionalBundles(directory, canonicalBundle) {
  const matches = [];
  for (const entry of fs.readdirSync(directory, { withFileTypes: true })) {
    const candidate = path.join(directory, entry.name);
    if (entry.name.toLowerCase() === appBundleName.toLowerCase() && candidate !== canonicalBundle)
      matches.push(candidate);
    if (entry.isDirectory() && !entry.name.toLowerCase().endsWith(".app"))
      matches.push(...findAdditionalBundles(candidate, canonicalBundle));
  }
  return matches;
}
if (mac && fs.existsSync(buildDirectory)) {
  const duplicates = findAdditionalBundles(buildDirectory, path.join(output, appBundleName));
  if (duplicates.length)
    throw new Error(
      "Remove these duplicate Tex Studio app bundles before packaging:\n" + duplicates.join("\n"),
    );
}
execFileSync(process.execPath, [path.join(desktop, "build.mjs")], { stdio: "inherit" });
fs.mkdirSync(buildDirectory, { recursive: true });
const staging = fs.mkdtempSync(path.join(buildDirectory, ".package-"));
function copy(from, to, filter) {
  fs.mkdirSync(path.dirname(to), { recursive: true });
  fs.cpSync(from, to, {
    recursive: true,
    verbatimSymlinks: true,
    mode: fs.constants.COPYFILE_FICLONE,
    filter,
  });
}
try {
  const distribution = path.join(path.dirname(require.resolve("electron/package.json")), "dist");
  let resources, executable;
  if (mac) {
    const bundle = path.join(staging, appBundleName);
    copy(path.join(distribution, "Electron.app"), bundle);
    const plist = path.join(bundle, "Contents/Info.plist");
    for (const [key, value] of Object.entries({
      CFBundleName: manifest.productName,
      CFBundleDisplayName: manifest.productName,
      CFBundleIdentifier: "org.texsys.studio",
      CFBundleIconFile: "TexStudio.icns",
      CFBundleShortVersionString: manifest.version,
      CFBundleVersion: manifest.version,
    }))
      execFileSync("/usr/bin/plutil", ["-replace", key, "-string", value, plist]);
    resources = path.join(bundle, "Contents/Resources");
    copy(path.join(desktop, "assets/TexStudio.icns"), path.join(resources, "TexStudio.icns"));
    executable = appBundleName + "/Contents/MacOS/Electron";
    copy(path.join(distribution, "LICENSE"), path.join(staging, "LICENSE.electron"));
    copy(
      path.join(distribution, "LICENSES.chromium.html"),
      path.join(staging, "LICENSES.chromium.html"),
    );
  } else {
    copy(distribution, staging);
    const extension = platform === "win32" ? ".exe" : "";
    executable = "tex-studio" + extension;
    fs.renameSync(path.join(staging, "electron" + extension), path.join(staging, executable));
    resources = path.join(staging, "resources");
  }
  const app = path.join(resources, "app");
  fs.rmSync(path.join(resources, "default_app.asar"), { force: true });
  copy(path.join(desktop, "entry.mjs"), path.join(app, "entry.mjs"));
  copy(
    path.join(desktop, "main"),
    path.join(app, "main"),
    (file) => path.basename(file) !== "dev-reload.mjs",
  );
  copy(
    renderer,
    path.join(app, "dist"),
    (file) => !["watch-inputs.json", "plugins.json"].includes(path.basename(file)),
  );
  for (const name of ["distribution-policy.json", "studio/file-visibility.mjs"])
    copy(path.join(sharedAssets, name), path.join(app, "app-assets", name));
  const packageInfo = {
    name: manifest.name,
    productName: manifest.productName,
    version: manifest.version,
    private: true,
    type: "module",
    main: "entry.mjs",
  };
  fs.writeFileSync(path.join(app, "package.json"), JSON.stringify(packageInfo, null, 2) + "\n");
  const buildPython = pythonExecutable();
  if (path.isAbsolute(buildPython) && fs.existsSync(buildPython)) {
    fs.writeFileSync(
      path.join(app, "runtime-python.json"),
      JSON.stringify({ python: buildPython }, null, 2) + "\n",
    );
  }
  for (const [name, info] of Object.entries(packages)) {
    if (!name || info.dev) continue;
    copy(path.join(desktop, name), path.join(app, name), (file) => {
      const relative = path.relative(path.join(desktop, name), file).split(path.sep);
      if (relative[0] === "node_modules") return false; // Copied from its own lockfile entry.
      return (
        name !== "node_modules/node-pty" ||
        relative[0] !== "prebuilds" ||
        !relative[1] ||
        relative[1] === platform + "-" + arch
      );
    });
  }
  if (agent) {
    const runtime = path.join(app, "agent-runtime");
    copy(
      path.join(desktop, "agent-runtime/node_modules"),
      path.join(runtime, "node_modules"),
      (file) => path.basename(file) !== ".studio-node",
    );
    copy(agent.node, path.join(runtime, "bin", platform === "win32" ? "node.exe" : "node"));
    const license = [path.dirname(agent.node), path.resolve(path.dirname(agent.node), "..")]
      .map((dir) => path.join(dir, "LICENSE"))
      .find((file) => fs.existsSync(file));
    if (!license)
      throw new Error("The Node distribution LICENSE is required when bundling --with-agent.");
    copy(license, path.join(runtime, "LICENSE.node"));
  }
  if (mac) {
    // Local ad hoc Mach-O signature for Apple Silicon. This uses no distribution identity.
    execFileSync(
      "/usr/bin/codesign",
      ["--force", "--sign", "-", path.join(staging, appBundleName)],
      { stdio: "inherit" },
    );
  }
  fs.writeFileSync(
    path.join(staging, marker),
    JSON.stringify({ platform, arch, executable, managedAgent: Boolean(agent) }) + "\n",
  );
  const previous = staging + ".previous";
  if (fs.existsSync(output)) fs.renameSync(output, previous);
  try {
    fs.renameSync(staging, output);
  } catch (error) {
    if (fs.existsSync(previous)) fs.renameSync(previous, output);
    throw error;
  }
  fs.rmSync(previous, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 });
  console.log(path.join(output, executable));
} finally {
  fs.rmSync(staging, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 });
}
