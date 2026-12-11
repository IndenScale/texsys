// Assemble the current platform's Electron distribution with only locked runtime dependencies.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import {
  assets as studioAssets,
  desktop,
  pythonExecutable,
  renderer,
  repo,
  sharedAssets,
} from "./main/paths.mjs";
import { managedRuntime } from "./main/agent/common.mjs";

const require = createRequire(import.meta.url);
const manifest = require("./package.json");
const { packages } = require("./package-lock.json");
const { platform, arch } = process;
const args = process.argv.slice(2);
let withAgent = false;
let withPython = false;
let pythonRuntimeDir = null;
let debug = true;
let debugPort = "9229";
for (const arg of args) {
  if (arg === "--with-agent") {
    withAgent = true;
  } else if (arg === "--with-python") {
    withPython = true;
  } else if (arg === "--standalone") {
    debug = false;
    withPython = true;
  } else if (arg.startsWith("--python-runtime=")) {
    withPython = true;
    pythonRuntimeDir = path.resolve(arg.slice("--python-runtime=".length));
  } else if (arg === "--debug") {
    debug = true;
  } else if (arg === "--no-debug" || arg === "--release") {
    debug = false;
  } else if (arg.startsWith("--debug-port=")) {
    const raw = arg.slice("--debug-port=".length).trim().toLowerCase();
    if (["0", "off", "false", "none"].includes(raw)) {
      debugPort = null;
    } else {
      const num = Number(raw);
      if (!Number.isInteger(num) || num < 1 || num > 65535)
        throw new Error("Invalid --debug-port value: " + raw);
      debugPort = String(num);
    }
  } else {
    throw new Error(
      "Usage: npm run package:app -- [--with-agent] [--with-python|--standalone] [--python-runtime=<dir>] [--debug|--no-debug|--release] [--debug-port=<port>]",
    );
  }
}
if (pythonRuntimeDir && !fs.existsSync(pythonRuntimeDir)) {
  throw new Error("Portable Python runtime directory not found: " + pythonRuntimeDir);
}
const agent = withAgent && managedRuntime();
if (withAgent && !agent) throw new Error("Run npm run setup:agent first.");
const buildDirectory = path.join(desktop, "build");
const output = path.join(buildDirectory, platform + "-" + arch);
const mac = platform === "darwin";
const appBundleName = manifest.productName + ".app";
const bundleIdentifier = "org.texsys.studio";
const lsregister =
  "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister";
const marker = "tex-studio-package.json";
if (fs.existsSync(output) && !fs.existsSync(path.join(output, marker)))
  throw new Error(
    "Output directory already exists and is not a generated Tex Studio package: " + output,
  );

function sleepMs(ms) {
  Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms);
}

function runningMacAppPids() {
  const result = spawnSync("/usr/bin/pgrep", ["-f", `${appBundleName}/Contents/MacOS/`], {
    encoding: "utf8",
  });
  if (result.status !== 0 || !result.stdout) return [];
  return result.stdout
    .split(/\s+/)
    .map((line) => Number(line.trim()))
    .filter((pid) => Number.isInteger(pid) && pid > 0 && pid !== process.pid);
}

function stopRunningMacApp() {
  if (!mac || runningMacAppPids().length === 0) return;
  spawnSync("/usr/bin/osascript", ["-e", `tell application id "${bundleIdentifier}" to quit`], {
    stdio: "ignore",
  });
  const gracefulDeadline = Date.now() + 3000;
  while (Date.now() < gracefulDeadline && runningMacAppPids().length > 0) sleepMs(100);
  if (runningMacAppPids().length > 0) {
    spawnSync("/usr/bin/pkill", ["-TERM", "-f", `${appBundleName}/Contents/MacOS/`], {
      stdio: "ignore",
    });
    const termDeadline = Date.now() + 1500;
    while (Date.now() < termDeadline && runningMacAppPids().length > 0) sleepMs(100);
  }
  if (runningMacAppPids().length > 0) {
    spawnSync("/usr/bin/pkill", ["-KILL", "-f", `${appBundleName}/Contents/MacOS/`], {
      stdio: "ignore",
    });
    sleepMs(200);
  }
}

function unregisterMacBundle(bundlePath) {
  if (!mac || !fs.existsSync(lsregister)) return;
  spawnSync(lsregister, ["-u", bundlePath], { stdio: "ignore" });
}

function pruneStaleMacRegistrations(canonicalBundle) {
  if (!mac || !fs.existsSync(lsregister)) return;
  const dump = spawnSync(lsregister, ["-dump"], {
    encoding: "utf8",
    maxBuffer: 32 * 1024 * 1024,
  });
  if (dump.status !== 0 || !dump.stdout) return;
  const seen = new Set();
  for (const line of dump.stdout.split("\n")) {
    const match = line.match(/^\s*path:\s+(.+?)\s+\(0x[0-9a-f]+\)\s*$/i);
    if (!match) continue;
    const registeredPath = match[1].trim();
    if (!registeredPath.toLowerCase().endsWith("/" + appBundleName.toLowerCase())) continue;
    if (registeredPath === canonicalBundle || seen.has(registeredPath)) continue;
    seen.add(registeredPath);
    if (!fs.existsSync(registeredPath)) unregisterMacBundle(registeredPath);
  }
}

function registerMacBundle(bundlePath) {
  if (!mac || !fs.existsSync(lsregister)) return;
  spawnSync(lsregister, ["-f", bundlePath], { stdio: "ignore" });
}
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
let tempPythonStaging = null;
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
  let portablePythonSource = pythonRuntimeDir;
  if (withPython && !portablePythonSource) {
    tempPythonStaging = fs.mkdtempSync(path.join(os.tmpdir(), "texsys-portable-py-"));
    execFileSync(
      "uv",
      ["run", "--locked", "tools/build_portable_python.py", "--output", tempPythonStaging],
      { cwd: repo, stdio: "inherit" },
    );
    portablePythonSource = tempPythonStaging;
  }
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
  copy(
    path.join(sharedAssets, "distribution-policy.json"),
    path.join(app, "app-assets", "distribution-policy.json"),
  );
  copy(
    path.join(studioAssets, "file-visibility.mjs"),
    path.join(app, "app-assets", "studio/file-visibility.mjs"),
  );
  const packageInfo = {
    name: manifest.name,
    productName: manifest.productName,
    version: manifest.version,
    private: true,
    type: "module",
    main: "entry.mjs",
  };
  fs.writeFileSync(path.join(app, "package.json"), JSON.stringify(packageInfo, null, 2) + "\n");
  fs.writeFileSync(
    path.join(app, "debug-config.json"),
    JSON.stringify({ enabled: debug, port: debug ? debugPort : null }, null, 2) + "\n",
  );
  if (withPython && portablePythonSource) {
    const destRuntime = path.join(app, "python-runtime");
    copy(portablePythonSource, destRuntime);
    let relativePython =
      platform === "win32" ? "python-runtime/python.exe" : "python-runtime/bin/python3";
    const rtManifestPath = path.join(destRuntime, "python-runtime-manifest.json");
    if (fs.existsSync(rtManifestPath)) {
      const rtManifest = JSON.parse(fs.readFileSync(rtManifestPath, "utf8"));
      if (typeof rtManifest?.python_executable === "string") {
        relativePython = "python-runtime/" + rtManifest.python_executable;
      }
    }
    fs.writeFileSync(
      path.join(app, "runtime-python.json"),
      JSON.stringify({ bundledPython: relativePython }, null, 2) + "\n",
    );
  } else {
    const buildPython = pythonExecutable();
    if (path.isAbsolute(buildPython) && fs.existsSync(buildPython)) {
      fs.writeFileSync(
        path.join(app, "runtime-python.json"),
        JSON.stringify({ python: buildPython }, null, 2) + "\n",
      );
    }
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
    const signingIdentity = process.env.APPLE_SIGNING_IDENTITY?.trim() || "-";
    const signArgs = ["--force", "--sign", signingIdentity];
    if (signingIdentity !== "-") {
      signArgs.push("--options", "runtime", "--deep");
    }
    signArgs.push(path.join(staging, appBundleName));
    execFileSync("/usr/bin/codesign", signArgs, { stdio: "inherit" });
  }
  fs.writeFileSync(
    path.join(staging, marker),
    JSON.stringify({
      platform,
      arch,
      executable,
      managedAgent: Boolean(agent),
      bundledPython: Boolean(withPython),
      debug,
      debugPort: debug ? debugPort : null,
    }) + "\n",
  );
  stopRunningMacApp();
  const canonicalBundle = path.join(output, appBundleName);
  if (mac && fs.existsSync(canonicalBundle)) unregisterMacBundle(canonicalBundle);
  if (fs.existsSync(output))
    fs.rmSync(output, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 });
  fs.renameSync(staging, output);
  if (mac) {
    pruneStaleMacRegistrations(canonicalBundle);
    registerMacBundle(canonicalBundle);
  }
  console.log(path.join(output, executable));
} finally {
  fs.rmSync(staging, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 });
  if (tempPythonStaging) {
    fs.rmSync(tempPythonStaging, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 });
  }
}
