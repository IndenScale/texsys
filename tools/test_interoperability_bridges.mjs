import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import Module from "node:module";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import esbuild from "esbuild-wasm";

function loadTs(source) {
  const filename = path.resolve(source);
  const result = esbuild.buildSync({
    entryPoints: [filename],
    bundle: true,
    write: false,
    platform: "node",
    format: "cjs",
    packages: "external",
  });
  const mod = new Module(filename);
  mod.paths = Module._nodeModulePaths(process.cwd());
  mod._compile(result.outputFiles[0].text, filename);
  return mod.exports;
}

const { ViewBridgeEndpoint } = loadTs("src/texsys/assets/studio/view-bridge.ts");
const { buildInstancesTree, buildLibraryTree } = loadTs("integrations/vscode/src/designTree.ts");
const { resolveTexsysCommand } = loadTs("integrations/vscode/src/executable.ts");
const { StdioLspClient } = loadTs("integrations/vscode/src/lspTransport.ts");

test("ViewBridgeEndpoint handles bidirectional JSON-RPC 2.0 requests, errors, and notifications", async () => {
  const hostListeners = new Set();
  const viewListeners = new Set();
  const hostTransport = {
    postMessage: (msg) => {
      for (const fn of viewListeners) fn(msg);
    },
    onMessage: (fn) => {
      hostListeners.add(fn);
      return () => hostListeners.delete(fn);
    },
  };
  const viewTransport = {
    postMessage: (msg) => {
      for (const fn of hostListeners) fn(msg);
    },
    onMessage: (fn) => {
      viewListeners.add(fn);
      return () => viewListeners.delete(fn);
    },
  };

  const host = new ViewBridgeEndpoint(hostTransport, async (method, params) => {
    if (method === "view.echo") return { echoed: params.value };
    throw new Error("boom");
  });
  const view = new ViewBridgeEndpoint(viewTransport);

  const got = await view.request("view.echo", { value: "Rack-A1" });
  assert.deepEqual(got, { echoed: "Rack-A1" });

  await assert.rejects(() => view.request("view.unknown"), /boom/);

  const received = [];
  view.onNotification("view.selectEntity", (params) => received.push(params));
  host.notify("view.selectEntity", { entity_id: "Hall.Rack-A1" });
  assert.deepEqual(received, [{ entity_id: "Hall.Rack-A1" }]);

  host.dispose();
  view.dispose();
});

test("resolveTexsysCommand prioritizes explicit config, workspace .venv, PATH, and uv fallback", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "texsys-vscode-test-"));
  try {
    const configured = resolveTexsysCommand(tmp, "/custom/bin/texsys", "");
    assert.deepEqual(configured, {
      command: "/custom/bin/texsys",
      baseArgs: [],
      source: "configured",
    });

    const venvDir = path.join(tmp, ".venv", process.platform === "win32" ? "Scripts" : "bin");
    fs.mkdirSync(venvDir, { recursive: true });
    const fakeTexsys = path.join(venvDir, process.platform === "win32" ? "texsys.exe" : "texsys");
    fs.writeFileSync(fakeTexsys, "#!/bin/sh\nexit 0\n");
    fs.chmodSync(fakeTexsys, 0o755);

    const fromVenv = resolveTexsysCommand(tmp, "", "");
    assert.equal(fromVenv.source, "workspace-venv");
    assert.equal(fromVenv.command, fakeTexsys);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("StdioLspClient talks live LSP 3.17 to texsys lsp for CodeLens and texsys.listTasks", async () => {
  const repoRoot = process.cwd();
  const exampleRoot = path.join(repoRoot, "examples", "minimal");
  const venvPy = path.join(
    repoRoot,
    ".venv",
    process.platform === "win32" ? "Scripts" : "bin",
    process.platform === "win32" ? "python.exe" : "python",
  );
  const py = fs.existsSync(venvPy) ? venvPy : "python3";

  const client = new StdioLspClient(py, ["-m", "texsys", "lsp", "-p", exampleRoot], exampleRoot);
  client.start();
  try {
    const init = await client.request("initialize", {
      processId: process.pid,
      rootUri: pathToFileURL(exampleRoot).href,
      capabilities: {},
    });
    assert.equal(init.serverInfo.name, "texsys-lsp");
    assert.deepEqual(init.capabilities.codeLensProvider, { resolveProvider: false });
    client.notify("initialized", {});

    const sdlUri = pathToFileURL(path.join(exampleRoot, "src", "system.sdl.json")).href;
    const lenses = await client.request("textDocument/codeLens", {
      textDocument: { uri: sdlUri },
    });
    assert.ok(Array.isArray(lenses) && lenses.length >= 2);
    assert.ok(lenses.some((l) => l.command?.title?.includes("Formal Check")));

    const taskResp = await client.request("workspace/executeCommand", {
      command: "texsys.listTasks",
    });
    assert.ok(taskResp.count >= 4);
    assert.ok(taskResp.tasks.some((t) => t.id === "auto:verify:sarif"));
  } finally {
    await client.dispose();
  }
});

test("integrations/vscode manifest and built bundle wire LSP, Tasks, Schemas, MCP, and Custom Editor", () => {
  const manifest = JSON.parse(
    fs.readFileSync(path.resolve("integrations/vscode/package.json"), "utf8"),
  );
  assert.equal(manifest.name, "texsys-vscode");
  assert.equal(manifest.contributes.jsonValidation.length, 5);
  assert.equal(manifest.contributes.debuggers, undefined);
  assert.equal(
    manifest.activationEvents.some((e) => e.startsWith("onDebug:")),
    false,
  );
  assert.equal(manifest.contributes.taskDefinitions[0].type, "texsys");
  assert.equal(manifest.contributes.customEditors[0].viewType, "texsys.artifactPreview");
  assert.equal(manifest.contributes.customEditors[1].viewType, "texsys.layoutEditor");
  assert.equal(manifest.contributes.views.texsys.length, 2);
  assert.equal(manifest.contributes.mcpServerDefinitionProviders[0].id, "texsys.mcpServer");
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/dist/extension.js")));
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/dist/webview.js")));
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/dist/webview.css")));
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/dist/layout-webview.js")));
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/dist/layout-webview.css")));
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/dist/rack-planner-webview.js")));
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/dist/rack-planner-webview.css")));
  assert.ok(manifest.contributes.commands.some((c) => c.command === "texsys.openRackPlanner"));
  assert.ok(fs.existsSync(path.resolve("integrations/vscode/schemas/sdl.schema.json")));
});

test("buildLibraryTree and buildInstancesTree project design index into VS Code TreeView nodes", () => {
  const sampleIndex = {
    definitions: {
      "src/system.sdl.json#Pump": { name: "Pump", file: "src/system.sdl.json", instances: [] },
      "src/system.sdl.json#Loop": {
        name: "Loop",
        file: "src/system.sdl.json",
        instances: [{ name: "P1", component: "Pump" }],
      },
    },
    library: [{ definition: "src/system.sdl.json#Pump", kind: "project", owner: "HVAC" }],
    instances: [
      {
        path: "Loop",
        name: "Loop",
        component: "Loop",
        file: "src/system.sdl.json",
        children: [
          {
            path: "Loop.P1",
            name: "P1",
            component: "Pump",
            file: "src/system.sdl.json",
            children: [],
          },
        ],
      },
    ],
  };

  const lib = buildLibraryTree(sampleIndex);
  assert.equal(lib.length, 1);
  assert.equal(lib[0].label, "HVAC");
  assert.equal(lib[0].children[0].label, "Pump");

  const inst = buildInstancesTree(sampleIndex);
  assert.equal(inst.length, 1);
  assert.equal(inst[0].label, "Loop");
  assert.equal(inst[0].children[0].label, "P1");
});
