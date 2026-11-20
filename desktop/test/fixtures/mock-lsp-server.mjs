import process from "node:process";

const DELIM = Buffer.from("\r\n\r\n", "ascii");
let buf = Buffer.alloc(0);
const docs = new Map();

function send(msg) {
  const json = JSON.stringify(msg);
  const len = Buffer.byteLength(json, "utf8");
  process.stdout.write(`Content-Length: ${len}\r\n\r\n${json}`);
}

function publishDiagnostics(uri, text) {
  const diagnostics = [];
  const lines = text.split("\n");
  lines.forEach((line, idx) => {
    const pos = line.indexOf("TODO_ERROR");
    if (pos >= 0) {
      diagnostics.push({
        range: {
          start: { line: idx, character: pos },
          end: { line: idx, character: pos + "TODO_ERROR".length },
        },
        severity: 1,
        code: "E001",
        source: "mock-lsp",
        message: "Mock syntax error: TODO_ERROR",
      });
    }
    const warn = line.indexOf("TODO_WARN");
    if (warn >= 0) {
      diagnostics.push({
        range: {
          start: { line: idx, character: warn },
          end: { line: idx, character: warn + "TODO_WARN".length },
        },
        severity: 2,
        code: "W001",
        source: "mock-lsp",
        message: "Mock warning: TODO_WARN",
      });
    }
  });
  send({
    jsonrpc: "2.0",
    method: "textDocument/publishDiagnostics",
    params: { uri, diagnostics },
  });
}

function applyIncrementalChange(text, change) {
  if (!change.range) return change.text;
  const lines = text.split("\n");
  const toOffset = (pos) => {
    let offset = 0;
    for (let i = 0; i < pos.line; i++) offset += (lines[i]?.length ?? 0) + 1;
    return offset + pos.character;
  };
  const start = toOffset(change.range.start);
  const end = toOffset(change.range.end);
  return text.slice(0, start) + change.text + text.slice(end);
}

function handle(msg) {
  if (msg.method === "initialize") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        serverInfo: { name: "mock-lsp", version: "1.0.0" },
        capabilities: {
          textDocumentSync: { openClose: true, change: 2, save: { includeText: true } },
          completionProvider: { resolveProvider: true, triggerCharacters: ["."] },
          hoverProvider: true,
          definitionProvider: true,
          referencesProvider: true,
          documentHighlightProvider: true,
          documentSymbolProvider: true,
          workspaceSymbolProvider: true,
          signatureHelpProvider: { triggerCharacters: ["(", ","] },
          renameProvider: { prepareProvider: true },
          codeActionProvider: { resolveProvider: true },
          documentFormattingProvider: true,
          inlayHintProvider: true,
          foldingRangeProvider: true,
          semanticTokensProvider: {
            legend: { tokenTypes: ["function", "variable"], tokenModifiers: ["declaration"] },
            full: true,
          },
        },
      },
    });
    return;
  }

  if (msg.method === "initialized") {
    send({
      jsonrpc: "2.0",
      method: "window/logMessage",
      params: { type: 3, message: "mock-lsp ready" },
    });
    return;
  }

  if (msg.method === "textDocument/didOpen") {
    const { uri, text } = msg.params.textDocument;
    docs.set(uri, text);
    publishDiagnostics(uri, text);
    return;
  }

  if (msg.method === "textDocument/didChange") {
    const { uri } = msg.params.textDocument;
    let text = docs.get(uri) ?? "";
    for (const change of msg.params.contentChanges ?? []) {
      text = applyIncrementalChange(text, change);
    }
    docs.set(uri, text);
    publishDiagnostics(uri, text);
    return;
  }

  if (msg.method === "textDocument/didSave") {
    const { uri } = msg.params.textDocument;
    if (typeof msg.params.text === "string") docs.set(uri, msg.params.text);
    publishDiagnostics(uri, docs.get(uri) ?? "");
    return;
  }

  if (msg.method === "textDocument/didClose") {
    docs.delete(msg.params.textDocument.uri);
    return;
  }

  if (msg.method === "textDocument/completion") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        isIncomplete: false,
        items: [
          {
            label: "compute_flow",
            kind: 3,
            detail: "(rate: float) -> float",
            insertText: "compute_flow(${1:rate})",
            insertTextFormat: 2,
            data: { id: "compute_flow" },
          },
        ],
      },
    });
    return;
  }

  if (msg.method === "completionItem/resolve") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        ...msg.params,
        documentation: { kind: "markdown", value: "Resolved docs for `compute_flow`." },
      },
    });
    return;
  }

  if (msg.method === "textDocument/hover") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        contents: {
          kind: "markdown",
          value: "```python\ndef compute_flow(rate: float) -> float\n```",
        },
      },
    });
    return;
  }

  if (msg.method === "textDocument/definition") {
    const uri = msg.params.textDocument.uri;
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [
        {
          uri,
          range: { start: { line: 0, character: 4 }, end: { line: 0, character: 16 } },
        },
      ],
    });
    return;
  }

  if (msg.method === "textDocument/references") {
    const uri = msg.params.textDocument.uri;
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [
        { uri, range: { start: { line: 0, character: 4 }, end: { line: 0, character: 16 } } },
        { uri, range: { start: { line: 2, character: 0 }, end: { line: 2, character: 12 } } },
      ],
    });
    return;
  }

  if (msg.method === "textDocument/documentSymbol") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [
        {
          name: "compute_flow",
          detail: "(rate: float) -> float",
          kind: 12,
          range: { start: { line: 0, character: 0 }, end: { line: 1, character: 19 } },
          selectionRange: { start: { line: 0, character: 4 }, end: { line: 0, character: 16 } },
          children: [],
        },
      ],
    });
    return;
  }

  if (msg.method === "workspace/symbol") {
    const uri = [...docs.keys()][0] ?? "file:///tmp/app.py";
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [
        {
          name: "compute_flow",
          kind: 12,
          location: {
            uri,
            range: { start: { line: 0, character: 4 }, end: { line: 0, character: 16 } },
          },
        },
      ],
    });
    return;
  }

  if (msg.method === "textDocument/signatureHelp") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        signatures: [
          {
            label: "compute_flow(rate: float) -> float",
            parameters: [{ label: "rate: float" }],
          },
        ],
        activeSignature: 0,
        activeParameter: 0,
      },
    });
    return;
  }

  if (msg.method === "textDocument/prepareRename") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        range: { start: { line: 0, character: 4 }, end: { line: 0, character: 16 } },
        placeholder: "compute_flow",
      },
    });
    return;
  }

  if (msg.method === "textDocument/rename") {
    const uri = msg.params.textDocument.uri;
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: {
        changes: {
          [uri]: [
            {
              range: { start: { line: 0, character: 4 }, end: { line: 0, character: 16 } },
              newText: msg.params.newName,
            },
          ],
        },
      },
    });
    return;
  }

  if (msg.method === "textDocument/codeAction") {
    const uri = msg.params.textDocument.uri;
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [
        {
          title: "Fix TODO_ERROR",
          kind: "quickfix",
          isPreferred: true,
          edit: {
            changes: {
              [uri]: [
                {
                  range: { start: { line: 0, character: 0 }, end: { line: 0, character: 10 } },
                  newText: "FIXED",
                },
              ],
            },
          },
        },
      ],
    });
    return;
  }

  if (msg.method === "textDocument/formatting") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [
        {
          range: { start: { line: 0, character: 0 }, end: { line: 0, character: 0 } },
          newText: "# formatted\n",
        },
      ],
    });
    return;
  }

  if (msg.method === "textDocument/inlayHint") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [
        {
          position: { line: 0, character: 16 },
          label: ": float",
          kind: 1,
        },
      ],
    });
    return;
  }

  if (msg.method === "textDocument/semanticTokens/full") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: { data: [0, 4, 12, 0, 1] },
    });
    return;
  }

  if (msg.method === "textDocument/foldingRange") {
    send({
      jsonrpc: "2.0",
      id: msg.id,
      result: [{ startLine: 0, endLine: 2, kind: "region" }],
    });
    return;
  }

  if (msg.method === "shutdown") {
    send({ jsonrpc: "2.0", id: msg.id, result: null });
    return;
  }

  if (msg.method === "exit") {
    process.exit(0);
  }
}

process.stdin.on("data", (chunk) => {
  buf = Buffer.concat([buf, chunk]);
  while (true) {
    const idx = buf.indexOf(DELIM);
    if (idx === -1) return;
    const header = buf.subarray(0, idx).toString("ascii");
    const match = /content-length:\s*(\d+)/i.exec(header);
    const start = idx + DELIM.length;
    if (!match) {
      buf = buf.subarray(start);
      continue;
    }
    const len = Number(match[1]);
    if (buf.length < start + len) return;
    const body = buf.subarray(start, start + len).toString("utf8");
    buf = buf.subarray(start + len);
    handle(JSON.parse(body));
  }
});
