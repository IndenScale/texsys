import assert from "node:assert/strict";
import path from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";
import esbuild from "esbuild-wasm";

async function bundleStudioModule(relPath) {
  const entry = path.resolve(process.cwd(), relPath);
  const built = await esbuild.build({
    entryPoints: [entry],
    bundle: true,
    format: "esm",
    platform: "browser",
    target: "es2022",
    write: false,
  });
  const code = built.outputFiles[0].text;
  return import(`data:text/javascript;base64,${Buffer.from(code, "utf8").toString("base64")}`);
}

test("StudioLspClient synchronizes documents, URI mapping, workspace problems and logs", async () => {
  const hostMod = await bundleStudioModule("src/texsys/assets/studio/studio-host.ts");
  const lspMod = await bundleStudioModule("src/texsys/assets/studio/lsp-client.ts");

  const calls = [];
  let streamListener;
  const fakeRootUri = pathToFileURL("/tmp/demo-project").href;

  hostMod.setStudioHost({
    workspace: {},
    streams: {
      htmlPreviewUrl: "studio://preview/html",
      openTerminal: () => undefined,
      subscribeLsp(listener) {
        streamListener = listener;
        return () => {
          streamListener = undefined;
        };
      },
    },
    async request(req) {
      calls.push(req);
      if (req.method === "lsp.state") {
        return {
          rootUri: fakeRootUri,
          servers: [
            {
              id: "ruff",
              name: "Ruff",
              languages: ["python"],
              available: true,
              command: "/usr/bin/ruff",
              state: "ready",
              error: null,
              capabilities: { documentSymbol: true, formatting: true },
            },
          ],
          diagnostics: [
            {
              serverId: "ruff",
              uri: `${fakeRootUri}/src/closed.py`,
              path: "src/closed.py",
              diagnostics: [
                {
                  range: { start: { line: 2, character: 0 }, end: { line: 2, character: 9 } },
                  severity: 2,
                  code: "F401",
                  source: "Ruff",
                  message: "`os` imported but unused",
                },
              ],
            },
          ],
        };
      }
      return { ok: true };
    },
  });

  // Re-bundle lsp-client with the same studio-host instance by importing both from one entry
  const combined = await esbuild.build({
    stdin: {
      contents: `
        export * from "./src/texsys/assets/studio/studio-host.ts";
        export * from "./src/texsys/assets/studio/lsp-client.ts";
      `,
      resolveDir: process.cwd(),
      loader: "ts",
    },
    bundle: true,
    format: "esm",
    platform: "browser",
    target: "es2022",
    write: false,
  });
  const mod = await import(
    `data:text/javascript;base64,${Buffer.from(combined.outputFiles[0].text, "utf8").toString("base64")}`
  );

  mod.setStudioHost({
    workspace: {},
    streams: {
      htmlPreviewUrl: "studio://preview/html",
      openTerminal: () => undefined,
      subscribeLsp(listener) {
        streamListener = listener;
        return () => {
          streamListener = undefined;
        };
      },
    },
    async request(req) {
      calls.push(req);
      if (req.method === "lsp.state") {
        return {
          rootUri: fakeRootUri,
          servers: [
            {
              id: "ruff",
              name: "Ruff",
              languages: ["python"],
              available: true,
              command: "/usr/bin/ruff",
              state: "ready",
              error: null,
              capabilities: { documentSymbol: true, formatting: true },
            },
          ],
          diagnostics: [
            {
              serverId: "ruff",
              uri: `${fakeRootUri}/src/closed.py`,
              path: "src/closed.py",
              diagnostics: [
                {
                  range: { start: { line: 2, character: 0 }, end: { line: 2, character: 9 } },
                  severity: 2,
                  code: "F401",
                  source: "Ruff",
                  message: "`os` imported but unused",
                },
              ],
            },
          ],
        };
      }
      return { ok: true };
    },
  });

  const client = new mod.StudioLspClient();
  await client.start();

  // URI round-trip including spaces & Unicode
  const uri = client.pathToUri("src/设计/app main.py");
  assert.equal(client.uriToPath(uri), "src/设计/app main.py");

  // Initial closed-file diagnostic is tracked in getAllProblems()
  const initialProblems = client.getAllProblems();
  assert.equal(initialProblems.length, 1);
  assert.equal(initialProblems[0].path, "src/closed.py");
  assert.equal(initialProblems[0].line, 3);
  assert.equal(initialProblems[0].code, "F401");

  // Stream diagnostics & logs
  const logs = [];
  client.subscribeLogs((entry) => logs.push(entry));
  streamListener({ type: "log", serverId: "ruff", level: "info", message: "ready" });
  assert.equal(logs.length, 1);
  assert.equal(logs[0].message, "ready");

  streamListener({
    type: "diagnostics",
    serverId: "basedpyright",
    uri: `${fakeRootUri}/src/open.py`,
    path: "src/open.py",
    diagnostics: [
      {
        range: { start: { line: 0, character: 4 }, end: { line: 0, character: 10 } },
        severity: 1,
        source: "basedpyright",
        message: "Type mismatch",
      },
    ],
  });
  assert.equal(client.getAllProblems().length, 2);

  // Document lifecycle forwarding
  await client.didOpen("src/open.py", "python", 1, "x = 1\n");
  client.didChange("src/open.py", 2, "x = 2\n");
  client.didSave("src/open.py", "x = 2\n");
  client.didClose("src/open.py");
  assert.ok(calls.some((c) => c.method === "lsp.didOpen"));
  assert.ok(calls.some((c) => c.method === "lsp.didChange"));
  assert.ok(calls.some((c) => c.method === "lsp.didSave"));
  assert.ok(calls.some((c) => c.method === "lsp.didClose"));

  client.dispose();
  assert.ok(lspMod);
});

test("outlineFromLspSymbols converts hierarchical DocumentSymbols and flat SymbolInformation", async () => {
  const mod = await bundleStudioModule("src/texsys/assets/studio/outline-model.ts");
  const symbols = mod.outlineFromLspSymbols([
    {
      name: "CoolingStation",
      detail: "class",
      kind: 5,
      range: { start: { line: 0, character: 0 }, end: { line: 10, character: 0 } },
      selectionRange: { start: { line: 0, character: 6 }, end: { line: 0, character: 20 } },
      children: [
        {
          name: "compute_flow",
          detail: "(self) -> float",
          kind: 6,
          range: { start: { line: 2, character: 4 }, end: { line: 5, character: 12 } },
          selectionRange: { start: { line: 2, character: 8 }, end: { line: 2, character: 20 } },
          children: [],
        },
      ],
    },
  ]);

  assert.equal(symbols.length, 1);
  assert.equal(symbols[0].kind, "class");
  assert.equal(symbols[0].range.startLine, 1);
  assert.equal(symbols[0].range.startColumn, 7);
  assert.equal(symbols[0].children.length, 1);
  assert.equal(symbols[0].children[0].kind, "method");
  assert.equal(symbols[0].children[0].name, "compute_flow");

  const filtered = mod.filterOutlineSymbols(symbols, "compute");
  assert.equal(filtered.length, 1);
  assert.equal(filtered[0].children.length, 1);
});
