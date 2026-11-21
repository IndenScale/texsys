import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import {
  createDebugLogger,
  readBuildDebugConfig,
  resolveDebugOptions,
  setupDebugSwitches,
} from "../main/debug.mjs";

function fakeApp(userData, initialSwitches = {}) {
  const switches = new Map(Object.entries(initialSwitches));
  return {
    getPath: (name) => (name === "userData" ? userData : userData),
    commandLine: {
      hasSwitch: (key) => switches.has(key),
      getSwitchValue: (key) => switches.get(key) ?? "",
      appendSwitch: (key, value = "") => {
        switches.set(key, String(value));
      },
      switches,
    },
  };
}

test("resolveDebugOptions defaults to enabled on port 9229", () => {
  assert.deepEqual(resolveDebugOptions({ argv: [], env: {}, buildConfig: null }), {
    enabled: true,
    port: "9229",
  });
});

test("resolveDebugOptions respects release build config and runtime overrides", () => {
  const release = { enabled: false, port: null };
  assert.deepEqual(resolveDebugOptions({ argv: [], env: {}, buildConfig: release }), {
    enabled: false,
    port: null,
  });
  assert.deepEqual(
    resolveDebugOptions({ argv: ["--debug", "--debug-port=9333"], env: {}, buildConfig: release }),
    { enabled: true, port: "9333" },
  );
  assert.deepEqual(
    resolveDebugOptions({
      argv: [],
      env: { TEX_STUDIO_DEBUG: "1", TEX_STUDIO_DEBUG_PORT: "9444" },
      buildConfig: release,
    }),
    { enabled: true, port: "9444" },
  );
  assert.deepEqual(
    resolveDebugOptions({
      argv: ["--no-debug"],
      env: { TEX_STUDIO_DEBUG: "1" },
      buildConfig: { enabled: true, port: "9229" },
    }),
    { enabled: false, port: null },
  );
});

test("readBuildDebugConfig parses debug-config.json", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "tex-debug-cfg-"));
  try {
    const file = path.join(dir, "debug-config.json");
    assert.equal(readBuildDebugConfig(file), null);
    fs.writeFileSync(file, JSON.stringify({ enabled: false, port: null }));
    assert.deepEqual(readBuildDebugConfig(file), { enabled: false, port: null });
    fs.writeFileSync(file, JSON.stringify({ enabled: true, port: "9555" }));
    assert.deepEqual(readBuildDebugConfig(file), { enabled: true, port: "9555" });
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("setupDebugSwitches appends file logging and loopback CDP only when enabled", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "tex-debug-switches-"));
  try {
    const enabledApp = fakeApp(dir);
    const on = setupDebugSwitches(enabledApp, {
      argv: [],
      env: {},
      buildConfig: { enabled: true, port: "9229" },
    });
    assert.equal(on.enabled, true);
    assert.equal(on.port, "9229");
    assert.equal(enabledApp.commandLine.getSwitchValue("enable-logging"), "file");
    assert.equal(
      enabledApp.commandLine.getSwitchValue("log-file"),
      path.join(dir, "logs", "chromium.log"),
    );
    assert.equal(enabledApp.commandLine.getSwitchValue("remote-debugging-port"), "9229");
    assert.equal(enabledApp.commandLine.getSwitchValue("remote-debugging-address"), "127.0.0.1");

    const releaseApp = fakeApp(dir);
    const off = setupDebugSwitches(releaseApp, {
      argv: [],
      env: {},
      buildConfig: { enabled: false, port: null },
    });
    assert.equal(off.enabled, false);
    assert.equal(releaseApp.commandLine.switches.size, 0);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test("createDebugLogger writes sanitized entries and rotates oversized logs", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "tex-debug-log-"));
  try {
    const file = path.join(dir, "logs", "studio.log");
    const logger = createDebugLogger(file, { maxBytes: 64 });
    logger.info("main", "line1\nline2", { ok: true });
    logger.error("ipc", "boom", new Error("failed"));
    logger.close();

    const first = fs.readFileSync(file, "utf8");
    assert.match(first, /\[INFO\] \[main\] line1\\nline2 \{"ok":true\}/);
    assert.match(first, /\[ERROR\] \[ipc\] boom Error: failed/);

    const rotated = createDebugLogger(file, { maxBytes: 64 });
    rotated.info("main", "fresh");
    rotated.close();

    const prev = path.join(dir, "logs", "studio.prev.log");
    assert.equal(fs.existsSync(prev), true);
    assert.match(fs.readFileSync(file, "utf8"), /\[INFO\] \[main\] fresh/);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
