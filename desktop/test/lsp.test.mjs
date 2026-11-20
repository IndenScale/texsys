import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";
import { LspManager } from "../main/lsp/manager.mjs";
import { resolveExecutable } from "../main/lsp/registry.mjs";

const FIXTURE = fileURLToPath(new URL("./fixtures/mock-lsp-server.mjs", import.meta.url));

function waitForEvent(events, predicate, timeoutMs = 5000) {
  const existing = events.find(predicate);
  if (existing) return Promise.resolve(existing);
  return new Promise((resolve, reject) => {
    const start = Date.now();
    const timer = setInterval(() => {
      const hit = events.find(predicate);
      if (hit) {
        clearInterval(timer);
        resolve(hit);
      } else if (Date.now() - start > timeoutMs) {
        clearInterval(timer);
        reject(new Error("Timed out waiting for LSP event."));
      }
    }, 20);
  });
}

test("LspManager orchestrates full LSP 3.17 lifecycle, incremental sync, diagnostics and features", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "texstudio-lsp-mock-"));
  const events = [];
  const manager = new LspManager({
    root,
    emit: (event) => events.push(event),
    config: {
      servers: {
        basedpyright: { enabled: false },
        ruff: { enabled: false },
        "mock-py": {
          name: "Mock Python LSP",
          languages: ["python"],
          command: process.execPath,
          args: [FIXTURE],
          priority: 100,
        },
      },
    },
  });

  try {
    const initial = await manager.handle("lsp.state");
    assert.ok(initial.rootUri.startsWith("file://"));
    assert.ok(initial.servers.some((s) => s.id === "mock-py" && s.available));

    const openResult = await manager.handle(
      "lsp.didOpen",
      {},
      {
        path: "src/app.py",
        languageId: "python",
        version: 1,
        text: "def compute_flow(rate):\n    return TODO_ERROR\ncompute_flow(1.0)\n",
      },
    );
    assert.equal(openResult.ok, true);
    assert.deepEqual(openResult.servers, ["mock-py"]);

    const diag1 = await waitForEvent(
      events,
      (e) => e.type === "diagnostics" && e.serverId === "mock-py" && e.diagnostics.length === 1,
    );
    assert.equal(diag1.path, "src/app.py");
    assert.equal(diag1.diagnostics[0].code, "E001");

    // Incremental didChange replaces TODO_ERROR with TODO_WARN
    events.length = 0;
    await manager.handle(
      "lsp.didChange",
      {},
      {
        path: "src/app.py",
        version: 2,
        text: "def compute_flow(rate):\n    return TODO_WARN\ncompute_flow(1.0)\n",
        changes: [
          {
            range: { start: { line: 1, character: 11 }, end: { line: 1, character: 21 } },
            text: "TODO_WARN",
          },
        ],
      },
    );
    const diag2 = await waitForEvent(
      events,
      (e) => e.type === "diagnostics" && e.diagnostics[0]?.code === "W001",
    );
    assert.equal(diag2.diagnostics[0].severity, 2);

    // Completion + resolve
    const completion = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "completion",
        path: "src/app.py",
        position: { line: 2, character: 4 },
      },
    );
    assert.equal(completion.items.length, 1);
    assert.equal(completion.items[0].label, "compute_flow");
    assert.equal(completion.items[0]._serverId, "mock-py");

    const resolved = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "completionResolve",
        serverId: completion.items[0]._serverId,
        item: completion.items[0],
      },
    );
    assert.match(resolved.documentation.value, /compute_flow/);

    // Hover, definition, references, symbols, signature, rename, codeAction, formatting, inlay, semantic, folding
    const hover = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "hover",
        path: "src/app.py",
        position: { line: 0, character: 6 },
      },
    );
    assert.equal(hover.contents.length, 1);

    const defs = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "definition",
        path: "src/app.py",
        position: { line: 2, character: 4 },
      },
    );
    assert.equal(defs.length, 1);

    const refs = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "references",
        path: "src/app.py",
        position: { line: 0, character: 6 },
      },
    );
    assert.equal(refs.length, 2);

    const docSymbols = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "documentSymbol",
        path: "src/app.py",
      },
    );
    assert.equal(docSymbols[0].name, "compute_flow");

    const wsSymbols = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "workspaceSymbol",
        query: "compute",
      },
    );
    assert.equal(wsSymbols[0].path, "src/app.py");

    const sig = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "signatureHelp",
        path: "src/app.py",
        position: { line: 2, character: 13 },
      },
    );
    assert.equal(sig.signatures[0].label, "compute_flow(rate: float) -> float");

    const prep = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "prepareRename",
        path: "src/app.py",
        position: { line: 0, character: 6 },
      },
    );
    assert.equal(prep.placeholder, "compute_flow");

    const renamed = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "rename",
        path: "src/app.py",
        position: { line: 0, character: 6 },
        newName: "calc_flow",
      },
    );
    assert.equal(Object.values(renamed.changes)[0][0].newText, "calc_flow");

    const actions = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "codeAction",
        path: "src/app.py",
        range: { start: { line: 0, character: 0 }, end: { line: 0, character: 10 } },
        context: { diagnostics: diag2.diagnostics },
      },
    );
    assert.equal(actions[0].title, "Fix TODO_ERROR");

    const edits = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "formatting",
        path: "src/app.py",
        options: { tabSize: 4, insertSpaces: true },
      },
    );
    assert.equal(edits[0].newText, "# formatted\n");

    const hints = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "inlayHint",
        path: "src/app.py",
        range: { start: { line: 0, character: 0 }, end: { line: 2, character: 0 } },
      },
    );
    assert.equal(hints[0].label, ": float");

    const sem = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "semanticTokensFull",
        path: "src/app.py",
      },
    );
    assert.deepEqual(sem.data, [0, 4, 12, 0, 1]);

    const folds = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "foldingRange",
        path: "src/app.py",
      },
    );
    assert.equal(folds[0].endLine, 2);

    await manager.handle("lsp.didClose", {}, { path: "src/app.py" });
  } finally {
    await manager.dispose();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("LspManager integrates with real ruff server for Python diagnostics, code actions and formatting", async (t) => {
  const ruffBin = resolveExecutable("ruff", process.cwd());
  if (!ruffBin) {
    t.skip("ruff executable not available in environment");
    return;
  }
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "texstudio-lsp-ruff-"));
  const filePath = path.join(root, "sample.py");
  const initialCode = "import os\n\nx=1+2\n";
  fs.writeFileSync(filePath, initialCode, "utf8");

  const events = [];
  const manager = new LspManager({
    root,
    emit: (event) => events.push(event),
    config: {
      servers: {
        basedpyright: { enabled: false },
      },
    },
  });

  try {
    await manager.handle(
      "lsp.didOpen",
      {},
      {
        path: "sample.py",
        languageId: "python",
        version: 1,
        text: initialCode,
      },
    );

    const diagEvent = await waitForEvent(
      events,
      (e) =>
        e.type === "diagnostics" &&
        e.serverId === "ruff" &&
        e.diagnostics.some((d) => String(d.code) === "F401"),
      8000,
    );
    assert.equal(diagEvent.path, "sample.py");

    const edits = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "formatting",
        path: "sample.py",
        options: { tabSize: 4, insertSpaces: true },
      },
    );
    assert.ok(Array.isArray(edits) && edits.length > 0);

    // Fix the unused import and verify diagnostics clear
    events.length = 0;
    await manager.handle(
      "lsp.didChange",
      {},
      {
        path: "sample.py",
        version: 2,
        text: "x = 1 + 2\n",
      },
    );
    const cleared = await waitForEvent(
      events,
      (e) => e.type === "diagnostics" && e.serverId === "ruff" && e.diagnostics.length === 0,
      8000,
    );
    assert.equal(cleared.diagnostics.length, 0);
  } finally {
    await manager.dispose();
    fs.rmSync(root, { recursive: true, force: true });
  }
});

test("LspManager integrates with real texsys lsp for tiered SDL + DRC diagnostics and features", async () => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "texstudio-lsp-texsys-"));
  fs.mkdirSync(path.join(root, "src"), { recursive: true });
  fs.mkdirSync(path.join(root, "assets"), { recursive: true });
  fs.mkdirSync(path.join(root, "build", "checks"), { recursive: true });
  fs.writeFileSync(
    path.join(root, "texsys.toml"),
    'schema_version = 1\n\n[project]\nname = "lsp-studio-test"\n\n[layout]\nsource = "src"\nassets = "assets"\nbuild = "build"\n',
  );
  const sdlText =
    JSON.stringify(
      {
        components: {
          Plant: {
            connections: [{ from: "p1.out", to: "p2.in" }],
            instances: {
              p1: { component: "Pump" },
              p2: { component: "Pump" },
            },
          },
          Pump: {
            ports: {
              in: { direction: "in", kind: "chilled_water" },
              out: { direction: "out", kind: "chilled_water" },
            },
          },
        },
        root: "Plant",
        schema_version: 1,
      },
      null,
      2,
    ) + "\n";
  fs.writeFileSync(path.join(root, "src", "system.sdl.json"), sdlText);
  const irText =
    JSON.stringify(
      {
        project: { id: "HALL-407" },
        aisles: [{ id: "CA-01", kind: "cold", width_m: 1.0 }],
      },
      null,
      2,
    ) + "\n";
  fs.writeFileSync(path.join(root, "src", "hall.ir.json"), irText);
  fs.writeFileSync(
    path.join(root, "build", "checks", "drc-signoff-report.json"),
    JSON.stringify(
      {
        project_id: "HALL-407",
        rules: [
          {
            rule_id: "DRC-01",
            category: "空间净距 (GB 50174)",
            severity: "MANDATORY",
            status: "FAIL",
            summary: "冷通道宽度 1.0 m < 1.2 m",
            suggested_fix: "加宽冷通道 CA-01 至 1.2 m",
            violations: [{ aisle: "CA-01", width_m: 1.0 }],
          },
        ],
      },
      null,
      2,
    ),
  );

  const events = [];
  const manager = new LspManager({
    root,
    emit: (event) => events.push(event),
  });

  try {
    const state = await manager.handle("lsp.state");
    assert.ok(state.servers.some((s) => s.id === "texsys" && s.available));

    // Eager startup on texsys.toml pushes Tier 3 DRC diagnostics for src/hall.ir.json
    const drcEvent = await waitForEvent(
      events,
      (e) =>
        e.type === "diagnostics" &&
        e.serverId === "texsys" &&
        e.path === "src/hall.ir.json" &&
        e.diagnostics.some((d) => String(d.code) === "DRC-01"),
      8000,
    );
    assert.equal(drcEvent.diagnostics[0].data.tier, "tier3");
    assert.equal(drcEvent.diagnostics[0].data.entity_id, "CA-01");

    // Open SDL file and test Hover + live Tier 1 error via didChange
    await manager.handle(
      "lsp.didOpen",
      {},
      {
        path: "src/system.sdl.json",
        languageId: "json",
        version: 1,
        text: sdlText,
      },
    );

    const pumpLine = sdlText.split("\n").findIndex((line) => line.includes('"component": "Pump"'));
    const pumpCol = sdlText.split("\n")[pumpLine].indexOf('"Pump"') + 2;
    const hover = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "hover",
        path: "src/system.sdl.json",
        position: { line: pumpLine, character: pumpCol },
      },
    );
    assert.ok(
      hover &&
        Array.isArray(hover.contents) &&
        hover.contents.some((item) => String(item?.value ?? "").includes("SDL Component `Pump`")),
    );

    const defs = await manager.handle(
      "lsp.request",
      {},
      {
        kind: "definition",
        path: "src/system.sdl.json",
        position: { line: pumpLine, character: pumpCol },
      },
    );
    assert.ok(Array.isArray(defs) && defs.length === 1);

    events.length = 0;
    await manager.handle(
      "lsp.didChange",
      {},
      {
        path: "src/system.sdl.json",
        version: 2,
        text: sdlText.replace('"component": "Pump"', '"component": "MissingPump"'),
      },
    );
    const tier1Event = await waitForEvent(
      events,
      (e) =>
        e.type === "diagnostics" &&
        e.serverId === "texsys" &&
        e.path === "src/system.sdl.json" &&
        e.diagnostics.length > 0,
      8000,
    );
    assert.equal(tier1Event.diagnostics[0].data.tier, "tier1");
  } finally {
    await manager.dispose();
    fs.rmSync(root, { recursive: true, force: true });
  }
});
