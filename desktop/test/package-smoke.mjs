// Run the built native executable after relocating it outside the source tree.
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFileSync, spawn } from "node:child_process";
import { once } from "node:events";
import { setTimeout as delay } from "node:timers/promises";
import { pathToFileURL } from "node:url";
import { desktop, pythonExecutable } from "../main/paths.mjs";

const source = path.join(desktop, "build", process.platform + "-" + process.arch);
const marker = path.join(source, "tex-studio-package.json");
if (!fs.existsSync(marker)) throw new Error("Run npm run package:app first.");
const meta = JSON.parse(fs.readFileSync(marker, "utf8"));
const isolated = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "texsys-relocated-app-")));
const project = path.join(isolated, "portable-project");
const secondProject = path.join(isolated, "second-project");
const profile = path.join(isolated, "profile");
const home = path.join(isolated, "home");
const copy = path.join(isolated, "relocated");
let proc, exited;
try {
  fs.cpSync(source, copy, {
    recursive: true,
    verbatimSymlinks: true,
    mode: fs.constants.COPYFILE_FICLONE,
  });
  fs.mkdirSync(home);
  const app = path.join(
    copy,
    process.platform === "darwin" ? "Tex Studio.app/Contents/Resources/app" : "resources/app",
  );
  let python = pythonExecutable();
  const env = {
    ...process.env,
    HOME: home,
    XDG_CONFIG_HOME: path.join(home, "config"),
    XDG_STATE_HOME: path.join(home, "state"),
    XDG_CACHE_HOME: path.join(home, "cache"),
    DSH_HOME: path.join(home, "dsh"),
  };
  if (meta.bundledPython) {
    delete env.TEXSYS_PYTHON;
    const runtimeManifest = JSON.parse(
      fs.readFileSync(path.join(app, "runtime-python.json"), "utf8"),
    );
    assert.equal(typeof runtimeManifest.bundledPython, "string");
    assert.equal("python" in runtimeManifest, false);
    python = path.resolve(app, runtimeManifest.bundledPython);
    assert.ok(fs.existsSync(python), `Bundled Python executable missing at ${python}`);
    const bundledTexsys = path.join(
      app,
      process.platform === "win32"
        ? "python-runtime/Scripts/texsys.exe"
        : "python-runtime/bin/texsys",
    );
    assert.ok(fs.existsSync(bundledTexsys), `Bundled texsys CLI missing at ${bundledTexsys}`);
    const cliVersion = execFileSync(bundledTexsys, ["--version"], {
      cwd: isolated,
      env,
      encoding: "utf8",
    });
    assert.match(cliVersion, /texsys\s+\d+\.\d+\.\d+/);
    const pluginCheck = execFileSync(
      python,
      [
        "-I",
        "-c",
        "from importlib.metadata import entry_points; eps = sorted(ep.name for ep in entry_points(group='texsys.studio')); assert 'hvac' in eps and 'rack-planner' in eps, eps",
      ],
      { cwd: isolated, env, encoding: "utf8" },
    );
    assert.equal(pluginCheck, "");
  } else {
    env.TEXSYS_PYTHON = python;
  }
  execFileSync(
    python,
    [
      "-I",
      "-c",
      "from texsys.project import initialize_project; from pathlib import Path; import sys\nfor folder in sys.argv[1:]: initialize_project(Path(folder))",
      project,
      secondProject,
    ],
    { cwd: isolated, env },
  );
  if (meta.bundledPython) {
    const bundledTexsys = path.join(
      app,
      process.platform === "win32"
        ? "python-runtime/Scripts/texsys.exe"
        : "python-runtime/bin/texsys",
    );
    execFileSync(bundledTexsys, ["check", "-p", project], { cwd: isolated, env });
  }
  const executable = path.join(copy, meta.executable);
  // Verify that the runtime, worker dependencies and native addon resolve inside this app.
  const test = `const imports = await Promise.all(["files","git","search"].map((n) => import("./main/" + n + ".mjs")));
    const ctx = { root:process.argv[1], build:"build" };
    const files = await imports[0].handleFiles(ctx,"files.read",{path:"texsys.toml"});
    if (!files.content.includes("[project]")) throw new Error("Packaged workspace files unavailable");
    const { createRequire } = await import("node:module");
    const require = createRequire(import.meta.url);
    require("node-pty"); await import("pcre2-wasm"); await import("jsonc-parser"); await import("yauzl");`;
  execFileSync(executable, ["--input-type=module", "-e", test, project], {
    cwd: app,
    env: { ...env, ELECTRON_RUN_AS_NODE: "1" },
  });
  if (meta.managedAgent) {
    const { managedRuntime } = await import(pathToFileURL(path.join(app, "main/agent/common.mjs")));
    const agent = managedRuntime();
    assert.ok(agent?.node.startsWith(app + path.sep) && agent.dsh.startsWith(app + path.sep));
    const version = execFileSync(agent.node, [agent.dsh, "--version"], {
      cwd: home,
      env,
      encoding: "utf8",
    });
    assert.match(version, /0\.2\.2-rc\.1/);
  }
  const domainStore = path.join(project, "build", "studio");
  assert.equal(fs.existsSync(domainStore), false);
  // Only a renderer request can acquire a Sidecar lease and initialize its domain context.
  proc = spawn(executable, ["--user-data-dir=" + profile, "--workspace", project], {
    cwd: isolated,
    env,
    stdio: ["ignore", "ignore", "pipe"],
  });
  let diagnostic = "";
  proc.stderr.setEncoding("utf8").on("data", (chunk) => {
    diagnostic = (diagnostic + chunk).slice(-2000);
  });
  exited = once(proc, "exit");
  const deadline = Date.now() + 45000;
  while (!fs.existsSync(domainStore)) {
    assert.ok(
      proc.exitCode === null && proc.signalCode === null && Date.now() < deadline,
      "Packaged renderer did not open its project: " + diagnostic,
    );
    await delay(100);
  }
  const recent = JSON.parse(fs.readFileSync(path.join(profile, "recent.json"), "utf8"));
  assert.equal(recent[0].path, fs.realpathSync(project));
  const secondProfile = path.join(isolated, "second-profile");
  const secondDomainStore = path.join(secondProject, "build", "studio");
  assert.equal(fs.existsSync(secondDomainStore), false);
  execFileSync(executable, ["--user-data-dir=" + secondProfile, "--workspace", secondProject], {
    cwd: isolated,
    env,
    timeout: 10000,
  });
  const handoffDeadline = Date.now() + 15000;
  while (!fs.existsSync(secondDomainStore)) {
    assert.ok(
      proc.exitCode === null && proc.signalCode === null && Date.now() < handoffDeadline,
      "The primary instance did not load the second project's renderer: " + diagnostic,
    );
    await delay(100);
  }
  const handoff = JSON.parse(fs.readFileSync(path.join(profile, "recent.json"), "utf8"));
  assert.equal(handoff[0].path, fs.realpathSync(secondProject));
  assert.equal(fs.existsSync(path.join(secondProfile, "recent.json")), false);
  console.log(
    "PASS: relocated native executable, cross-profile single-instance handoff, packaged Node dependencies and renderer-initiated Python domain context" +
      (meta.managedAgent ? ", bundled DSH runtime." : "."),
  );
} finally {
  if (proc && proc.exitCode === null && proc.signalCode === null) {
    proc.kill("SIGTERM");
    const timer = setTimeout(() => proc.kill("SIGKILL"), 5000);
    try {
      await exited;
    } finally {
      clearTimeout(timer);
    }
  }
  if (process.platform === "darwin") {
    const lsregister =
      "/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister";
    if (fs.existsSync(lsregister)) {
      try {
        execFileSync(lsregister, ["-u", path.join(copy, "Tex Studio.app")], { stdio: "ignore" });
      } catch {
        // Best-effort cleanup of LaunchServices entry for temporary smoke-test bundle.
      }
    }
  }
  fs.rmSync(isolated, { recursive: true, force: true, maxRetries: 5, retryDelay: 150 });
}
