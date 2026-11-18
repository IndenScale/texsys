import { spawn } from "node:child_process";
import { watch } from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { createRequire } from "node:module";
import { createHash } from "node:crypto";
import { desktop, repo } from "./main/paths.mjs";

const directory = await fs.mkdtemp(path.join(os.tmpdir(), "tex-studio-dev-"));
const published = path.join(directory, "current");
const watchers = new Map();
let child,
  compiler,
  timer,
  dirty = false,
  building = false,
  stopped = false,
  generation = 0,
  lastFiles = new Map(),
  previous;
async function stop() {
  if (stopped) return;
  stopped = true;
  clearTimeout(timer);
  for (const watcher of watchers.values()) watcher.close();
  compiler?.kill("SIGTERM");
  await fs.rm(directory, { force: true, recursive: true });
}
function quit() {
  if (child?.connected) {
    child.send({ type: "quit" });
    return;
  }
  void stop();
}
process.on("SIGINT", quit);
process.on("SIGTERM", quit);
function schedule() {
  if (stopped) return;
  dirty = true;
  clearTimeout(timer);
  timer = setTimeout(() => {
    void rebuild();
  }, 120);
}
function syncWatchers(files) {
  const parents = new Set(
    files
      .filter((name) => !name.split(path.sep).includes("node_modules"))
      .map((name) => path.dirname(name)),
  );
  for (const [name, watcher] of watchers)
    if (!parents.has(name)) {
      watcher.close();
      watchers.delete(name);
    }
  for (const name of parents) {
    if (watchers.has(name)) continue;
    const watcher = watch(name, (_kind, file) => {
      if (!file || /\.(?:[cm]?[jt]sx?|css|html|svg|json|ttf)$/i.test(file)) schedule();
    });
    watcher.on("error", (error) => console.error("Source watcher:", error.message));
    watchers.set(name, watcher);
  }
}
async function rebuild() {
  if (stopped || building) return;
  building = true;
  dirty = false;
  const stage = path.join(directory, String(++generation));
  try {
    await new Promise((resolve, reject) => {
      compiler = spawn(process.execPath, [path.join(desktop, "build.mjs"), "--dev-output", stage], {
        cwd: repo,
        stdio: "inherit",
      });
      compiler.once("error", reject);
      compiler.once("exit", (code) =>
        code === 0 ? resolve() : reject(new Error("Desktop build exited (" + code + ").")),
      );
    });
    compiler = undefined;
    if (stopped) return;
    const inputs = JSON.parse(await fs.readFile(path.join(stage, "watch-inputs.json"), "utf8"));
    syncWatchers(inputs);
    const hashes = new Map();
    for (const name of await fs.readdir(stage)) {
      if (name === "watch-inputs.json") continue;
      hashes.set(
        name,
        createHash("sha256")
          .update(await fs.readFile(path.join(stage, name)))
          .digest("hex"),
      );
    }
    const changed = [...hashes]
      .filter(([name, hash]) => lastFiles.get(name) !== hash)
      .map(([name]) => name);
    await fs.symlink(
      stage,
      path.join(directory, "next"),
      process.platform === "win32" ? "junction" : "dir",
    );
    await fs.rename(path.join(directory, "next"), published);
    const old = previous;
    previous = stage;
    lastFiles = hashes;
    if (!child) {
      const electron = createRequire(import.meta.url)("electron");
      const env = { ...process.env };
      delete env.ELECTRON_RUN_AS_NODE;
      child = spawn(electron, [desktop, "--dev-renderer=" + published, ...process.argv.slice(2)], {
        cwd: process.cwd(),
        stdio: ["inherit", "inherit", "inherit", "ipc"],
        env,
        detached: process.platform !== "win32",
      });
      child.once("error", (error) => {
        console.error(error.message);
        process.exitCode = 1;
        void stop();
      });
      child.once("exit", (code) => {
        process.exitCode = code ?? 1;
        void stop();
      });
    } else if (changed.length && child.connected)
      child.send({ type: "rebuild", cssOnly: changed.every((name) => name === "studio.css") });
    if (old) await fs.rm(old, { force: true, recursive: true });
  } catch (error) {
    if (!stopped) console.error(error.message);
    if (previous !== stage) await fs.rm(stage, { recursive: true, force: true });
    if (!child) {
      process.exitCode = 1;
      await stop();
    }
  } finally {
    compiler = undefined;
    building = false;
    if (dirty && !stopped) schedule();
  }
}
await rebuild();
