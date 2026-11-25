import { execFile } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { promisify } from "node:util";
import * as vscode from "vscode";
import {
  buildInstancesTree,
  buildLibraryTree,
  type DesignIndexPayload,
  type DesignTreeNode,
} from "./designTree";
import { resolveTexsysCommand, type ResolvedTexsysCommand } from "./executable";
import { StdioLspClient } from "./lspTransport";

const execFileAsync = promisify(execFile);

type KernelTask = {
  id: string;
  name: string;
  category: string;
  source: string;
  badge: string;
  command: string;
  argv: string[];
  description?: string;
};

type LspPos = { line: number; character: number };
type LspRange = { start: LspPos; end: LspPos };

const DOCUMENT_SELECTOR: vscode.DocumentSelector = [
  { scheme: "file", pattern: "**/texsys.toml" },
  { scheme: "file", pattern: "**/texsys.lock" },
  { scheme: "file", pattern: "**/*.sdl.json" },
  { scheme: "file", pattern: "**/*.ir.json" },
  { scheme: "file", pattern: "**/*.placement.json" },
  { scheme: "file", pattern: "**/*.routing.json" },
  { scheme: "file", pattern: "**/*.intent.json" },
];

function isTexsysDocument(doc: vscode.TextDocument): boolean {
  if (doc.uri.scheme !== "file") return false;
  const lower = doc.fileName.replace(/\\/g, "/").toLowerCase();
  return (
    lower.endsWith("/texsys.toml") ||
    lower.endsWith("/texsys.lock") ||
    lower.endsWith(".sdl.json") ||
    lower.endsWith(".ir.json") ||
    lower.endsWith(".placement.json") ||
    lower.endsWith(".routing.json") ||
    lower.endsWith(".intent.json") ||
    lower.endsWith("/src/hvac.json")
  );
}

function toVscodeRange(range: LspRange): vscode.Range {
  return new vscode.Range(
    new vscode.Position(range.start.line, range.start.character),
    new vscode.Position(range.end.line, range.end.character),
  );
}

function toVscodeSeverity(severity?: number): vscode.DiagnosticSeverity {
  if (severity === 1) return vscode.DiagnosticSeverity.Error;
  if (severity === 2) return vscode.DiagnosticSeverity.Warning;
  if (severity === 3) return vscode.DiagnosticSeverity.Information;
  return vscode.DiagnosticSeverity.Hint;
}

function workspaceRoot(uri?: vscode.Uri): string | undefined {
  if (uri) {
    const folder = vscode.workspace.getWorkspaceFolder(uri);
    if (folder) return folder.uri.fsPath;
  }
  const activeUri = vscode.window.activeTextEditor?.document.uri;
  if (activeUri) {
    const folder = vscode.workspace.getWorkspaceFolder(activeUri);
    if (folder) return folder.uri.fsPath;
  }
  return vscode.workspace.workspaceFolders?.[0]?.uri.fsPath;
}

function resolveCli(root?: string): ResolvedTexsysCommand {
  const configured = vscode.workspace.getConfiguration("texsys").get<string>("executablePath", "");
  return resolveTexsysCommand(root ?? workspaceRoot(), configured);
}

async function fetchDesignIndex(root: string): Promise<DesignIndexPayload> {
  const cli = resolveCli(root);
  try {
    const { stdout } = await execFileAsync(
      cli.command,
      [...cli.baseArgs, "design", "index", "-p", root, "--json"],
      { cwd: root, timeout: 15000, maxBuffer: 16 * 1024 * 1024 },
    );
    return JSON.parse(stdout) as DesignIndexPayload;
  } catch {
    return {};
  }
}

type LspDocSymbol = {
  name: string;
  detail?: string;
  kind?: number;
  range: LspRange;
  selectionRange: LspRange;
  children?: LspDocSymbol[];
};

function mapDocSymbol(sym: LspDocSymbol): vscode.DocumentSymbol {
  const kindMap: Record<number, vscode.SymbolKind> = {
    2: vscode.SymbolKind.Module,
    5: vscode.SymbolKind.Class,
    7: vscode.SymbolKind.Property,
    13: vscode.SymbolKind.Variable,
  };
  const node = new vscode.DocumentSymbol(
    sym.name,
    sym.detail ?? "",
    kindMap[sym.kind ?? 13] ?? vscode.SymbolKind.Variable,
    toVscodeRange(sym.range),
    toVscodeRange(sym.selectionRange),
  );
  if (Array.isArray(sym.children)) {
    node.children = sym.children.map(mapDocSymbol);
  }
  return node;
}

async function fetchKernelTasks(root: string): Promise<KernelTask[]> {
  const cli = resolveCli(root);
  try {
    const { stdout } = await execFileAsync(
      cli.command,
      [...cli.baseArgs, "run", "--list", "--json", "-p", root],
      { cwd: root, timeout: 15000 },
    );
    const parsed = JSON.parse(stdout) as { tasks?: KernelTask[] };
    return Array.isArray(parsed.tasks) ? parsed.tasks : [];
  } catch {
    return [];
  }
}

function buildWebviewShell(
  webview: vscode.Webview,
  extensionUri: vscode.Uri,
  scriptName: string,
  styleName: string,
): string {
  const scriptUri = webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, "dist", scriptName));
  const styleUri = webview.asWebviewUri(vscode.Uri.joinPath(extensionUri, "dist", styleName));
  const csp = [
    `default-src 'none'`,
    `img-src ${webview.cspSource} data: blob:`,
    `style-src ${webview.cspSource} 'unsafe-inline'`,
    `script-src ${webview.cspSource}`,
  ].join("; ");

  return `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta http-equiv="Content-Security-Policy" content="${csp}" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link rel="stylesheet" href="${styleUri.toString()}" />
</head>
<body>
  <div id="root"></div>
  <script src="${scriptUri.toString()}"></script>
</body>
</html>`;
}

async function revealEntityInWorkspace(root: string, entityId: string): Promise<void> {
  const shortName = entityId.includes(".") ? (entityId.split(".").pop() ?? entityId) : entityId;
  const candidates = await vscode.workspace.findFiles(
    "{src/**/*.sdl.json,src/**/*.ir.json,src/**/*.placement.json}",
    "**/node_modules/**",
    40,
  );
  for (const uri of candidates) {
    const doc = await vscode.workspace.openTextDocument(uri);
    const text = doc.getText();
    const idx =
      text.indexOf(`"${entityId}"`) >= 0
        ? text.indexOf(`"${entityId}"`)
        : text.indexOf(`"${shortName}"`);
    if (idx >= 0) {
      const pos = doc.positionAt(idx);
      const editor = await vscode.window.showTextDocument(doc, vscode.ViewColumn.Beside);
      editor.selection = new vscode.Selection(pos, pos);
      editor.revealRange(new vscode.Range(pos, pos), vscode.TextEditorRevealType.InCenter);
      return;
    }
  }
  void vscode.window.showInformationMessage(
    `Texsys entity ${entityId} not found in src/ JSON files (workspace: ${root}).`,
  );
}

export async function activate(context: vscode.ExtensionContext): Promise<void> {
  const root = workspaceRoot();
  const output = vscode.window.createOutputChannel("Texsys");
  const diagnostics = vscode.languages.createDiagnosticCollection("texsys");
  context.subscriptions.push(output, diagnostics);

  let lspClient: StdioLspClient | null = null;
  const enableLsp = vscode.workspace.getConfiguration("texsys").get<boolean>("enableLsp", true);

  if (root && enableLsp) {
    const cli = resolveCli(root);
    lspClient = new StdioLspClient(cli.command, [...cli.baseArgs, "lsp", "-p", root], root, (err) =>
      output.append(err),
    );
    lspClient.start();

    lspClient.onNotification((method, params) => {
      if (method !== "textDocument/publishDiagnostics" || !params || typeof params !== "object") {
        return;
      }
      const payload = params as {
        uri?: string;
        diagnostics?: Array<{
          range: LspRange;
          severity?: number;
          code?: string;
          source?: string;
          message: string;
          relatedInformation?: Array<{
            location: { uri: string; range: LspRange };
            message: string;
          }>;
        }>;
      };
      if (!payload.uri) return;
      const uri = vscode.Uri.parse(payload.uri);
      const mapped = (payload.diagnostics ?? []).map((item) => {
        const diag = new vscode.Diagnostic(
          toVscodeRange(item.range),
          item.message,
          toVscodeSeverity(item.severity),
        );
        if (item.code) diag.code = item.code;
        diag.source = item.source ?? "texsys";
        if (Array.isArray(item.relatedInformation)) {
          diag.relatedInformation = item.relatedInformation.map(
            (rel) =>
              new vscode.DiagnosticRelatedInformation(
                new vscode.Location(
                  vscode.Uri.parse(rel.location.uri),
                  toVscodeRange(rel.location.range),
                ),
                rel.message,
              ),
          );
        }
        return diag;
      });
      diagnostics.set(uri, mapped);
    });

    try {
      await lspClient.request("initialize", {
        processId: process.pid,
        rootUri: vscode.Uri.file(root).toString(),
        capabilities: {},
      });
      lspClient.notify("initialized", {});
      for (const doc of vscode.workspace.textDocuments) {
        if (isTexsysDocument(doc)) {
          lspClient.notify("textDocument/didOpen", {
            textDocument: {
              uri: doc.uri.toString(),
              languageId: doc.languageId,
              version: doc.version,
              text: doc.getText(),
            },
          });
        }
      }
    } catch (error) {
      output.appendLine(`[texsys-vscode] Failed to initialize texsys lsp: ${String(error)}`);
    }

    context.subscriptions.push(
      vscode.workspace.onDidOpenTextDocument((doc) => {
        if (!isTexsysDocument(doc)) return;
        lspClient?.notify("textDocument/didOpen", {
          textDocument: {
            uri: doc.uri.toString(),
            languageId: doc.languageId,
            version: doc.version,
            text: doc.getText(),
          },
        });
      }),
      vscode.workspace.onDidChangeTextDocument((event) => {
        if (!isTexsysDocument(event.document)) return;
        lspClient?.notify("textDocument/didChange", {
          textDocument: { uri: event.document.uri.toString(), version: event.document.version },
          contentChanges: [{ text: event.document.getText() }],
        });
      }),
      vscode.workspace.onDidSaveTextDocument((doc) => {
        if (!isTexsysDocument(doc)) return;
        lspClient?.notify("textDocument/didSave", {
          textDocument: { uri: doc.uri.toString() },
          text: doc.getText(),
        });
      }),
      vscode.workspace.onDidCloseTextDocument((doc) => {
        if (!isTexsysDocument(doc)) return;
        lspClient?.notify("textDocument/didClose", {
          textDocument: { uri: doc.uri.toString() },
        });
      }),
      vscode.languages.registerHoverProvider(DOCUMENT_SELECTOR, {
        async provideHover(doc, position) {
          const res = await lspClient?.request<{
            contents?: { value?: string };
            range?: LspRange;
          } | null>("textDocument/hover", {
            textDocument: { uri: doc.uri.toString() },
            position: { line: position.line, character: position.character },
          });
          if (!res?.contents?.value) return undefined;
          return new vscode.Hover(
            new vscode.MarkdownString(res.contents.value),
            res.range ? toVscodeRange(res.range) : undefined,
          );
        },
      }),
      vscode.languages.registerDefinitionProvider(DOCUMENT_SELECTOR, {
        async provideDefinition(doc, position) {
          const res = await lspClient?.request<{ uri: string; range: LspRange } | null>(
            "textDocument/definition",
            {
              textDocument: { uri: doc.uri.toString() },
              position: { line: position.line, character: position.character },
            },
          );
          if (!res?.uri) return undefined;
          return new vscode.Location(vscode.Uri.parse(res.uri), toVscodeRange(res.range));
        },
      }),
      vscode.languages.registerCompletionItemProvider(
        DOCUMENT_SELECTOR,
        {
          async provideCompletionItems(doc, position) {
            const res = await lspClient?.request<{
              items?: Array<{ label: string; detail?: string }>;
            } | null>("textDocument/completion", {
              textDocument: { uri: doc.uri.toString() },
              position: { line: position.line, character: position.character },
            });
            return (res?.items ?? []).map((item) => {
              const ci = new vscode.CompletionItem(item.label);
              if (item.detail) ci.detail = item.detail;
              return ci;
            });
          },
        },
        '"',
        ".",
        ":",
        "/",
      ),
      vscode.languages.registerDocumentFormattingEditProvider(DOCUMENT_SELECTOR, {
        async provideDocumentFormattingEdits(doc) {
          const res = await lspClient?.request<Array<{ range: LspRange; newText: string }> | null>(
            "textDocument/formatting",
            {
              textDocument: { uri: doc.uri.toString() },
              options: { tabSize: 2, insertSpaces: true },
            },
          );
          return (res ?? []).map((edit) =>
            vscode.TextEdit.replace(toVscodeRange(edit.range), edit.newText),
          );
        },
      }),
      vscode.languages.registerInlayHintsProvider(DOCUMENT_SELECTOR, {
        async provideInlayHints(doc, range) {
          const res = await lspClient?.request<
            Array<{ position: LspPos; label: string; tooltip?: string; paddingLeft?: boolean }>
          >("textDocument/inlayHint", {
            textDocument: { uri: doc.uri.toString() },
            range: {
              start: { line: range.start.line, character: range.start.character },
              end: { line: range.end.line, character: range.end.character },
            },
          });
          return (res ?? []).map((h) => {
            const hint = new vscode.InlayHint(
              new vscode.Position(h.position.line, h.position.character),
              h.label,
              vscode.InlayHintKind.Parameter,
            );
            hint.paddingLeft = Boolean(h.paddingLeft);
            if (h.tooltip) hint.tooltip = h.tooltip;
            return hint;
          });
        },
      }),
      vscode.languages.registerDocumentSymbolProvider(DOCUMENT_SELECTOR, {
        async provideDocumentSymbols(doc) {
          const res = await lspClient?.request<LspDocSymbol[] | null>(
            "textDocument/documentSymbol",
            { textDocument: { uri: doc.uri.toString() } },
          );
          return (res ?? []).map(mapDocSymbol);
        },
      }),
      vscode.languages.registerCodeActionsProvider(DOCUMENT_SELECTOR, {
        async provideCodeActions(doc, range, ctx) {
          const res = await lspClient?.request<Array<{
            title: string;
            kind?: string;
            isPreferred?: boolean;
            edit?: { changes?: Record<string, Array<{ range: LspRange; newText: string }>> };
            command?: { title: string; command: string; arguments?: unknown[] };
          }> | null>("textDocument/codeAction", {
            textDocument: { uri: doc.uri.toString() },
            range: {
              start: { line: range.start.line, character: range.start.character },
              end: { line: range.end.line, character: range.end.character },
            },
            context: {
              diagnostics: ctx.diagnostics.map((d) => ({
                range: {
                  start: { line: d.range.start.line, character: d.range.start.character },
                  end: { line: d.range.end.line, character: d.range.end.character },
                },
                code: typeof d.code === "object" && d.code !== null ? d.code.value : d.code,
                message: d.message,
              })),
            },
          });
          return (res ?? []).map((item) => {
            const action = new vscode.CodeAction(
              item.title,
              item.kind === "quickfix"
                ? vscode.CodeActionKind.QuickFix
                : vscode.CodeActionKind.Source,
            );
            action.isPreferred = Boolean(item.isPreferred);
            if (item.edit?.changes) {
              const wsEdit = new vscode.WorkspaceEdit();
              for (const [editUri, edits] of Object.entries(item.edit.changes)) {
                const targetUri = vscode.Uri.parse(editUri);
                for (const e of edits) {
                  wsEdit.replace(targetUri, toVscodeRange(e.range), e.newText);
                }
              }
              action.edit = wsEdit;
            }
            if (item.command) {
              action.command = {
                title: item.command.title,
                command: item.command.command,
                arguments: item.command.arguments,
              };
            }
            return action;
          });
        },
      }),
      vscode.languages.registerCodeLensProvider(DOCUMENT_SELECTOR, {
        async provideCodeLenses(doc) {
          const res = await lspClient?.request<
            Array<{
              range: LspRange;
              command?: { title: string; command: string; arguments?: unknown[] };
            }>
          >("textDocument/codeLens", { textDocument: { uri: doc.uri.toString() } });
          return (res ?? []).map(
            (lens) =>
              new vscode.CodeLens(
                toVscodeRange(lens.range),
                lens.command
                  ? {
                      title: lens.command.title,
                      command: lens.command.command,
                      arguments: lens.command.arguments,
                    }
                  : undefined,
              ),
          );
        },
      }),
      {
        dispose: () => {
          void lspClient?.dispose();
        },
      },
    );
  }

  // Native VS Code / Antigravity TaskProvider backed by `texsys run --list --json`
  context.subscriptions.push(
    vscode.tasks.registerTaskProvider("texsys", {
      async provideTasks() {
        const folder = vscode.workspace.workspaceFolders?.[0];
        if (!folder) return [];
        const tasks = await fetchKernelTasks(folder.uri.fsPath);
        const cli = resolveCli(folder.uri.fsPath);
        return tasks.map((item) => {
          const exec = new vscode.ShellExecution(cli.command, [
            ...cli.baseArgs,
            "run",
            item.id,
            "-p",
            folder.uri.fsPath,
          ]);
          const task = new vscode.Task(
            { type: "texsys", taskId: item.id },
            folder,
            item.name,
            "texsys",
            exec,
            "$texsys",
          );
          task.detail = item.description ?? item.command;
          return task;
        });
      },
      resolveTask(task) {
        const folder = vscode.workspace.workspaceFolders?.[0];
        const taskId = (task.definition as { taskId?: string }).taskId;
        if (!folder || !taskId) return undefined;
        const cli = resolveCli(folder.uri.fsPath);
        return new vscode.Task(
          task.definition,
          folder,
          task.name || taskId,
          "texsys",
          new vscode.ShellExecution(cli.command, [
            ...cli.baseArgs,
            "run",
            taskId,
            "-p",
            folder.uri.fsPath,
          ]),
          "$texsys",
        );
      },
    }),
  );

  // Shared ViewBridge Custom Editor (Three.js SceneRenderer + DrawioPreview + SVG) with save hot-reload
  const openPreviewPanels = new Set<vscode.WebviewPanel>();
  context.subscriptions.push(
    vscode.workspace.onDidSaveTextDocument(() => {
      for (const panel of openPreviewPanels) {
        void panel.webview.postMessage({ jsonrpc: "2.0", method: "view.reload", params: {} });
      }
    }),
    vscode.window.registerCustomEditorProvider(
      "texsys.artifactPreview",
      {
        openCustomDocument(uri) {
          return { uri, dispose() {} };
        },
        resolveCustomEditor(document, webviewPanel) {
          openPreviewPanels.add(webviewPanel);
          webviewPanel.onDidDispose(() => openPreviewPanels.delete(webviewPanel));
          webviewPanel.webview.options = {
            enableScripts: true,
            localResourceRoots: [vscode.Uri.joinPath(context.extensionUri, "dist")],
          };
          webviewPanel.webview.html = buildWebviewShell(
            webviewPanel.webview,
            context.extensionUri,
            "webview.js",
            "webview.css",
          );
          webviewPanel.webview.onDidReceiveMessage(
            async (msg: {
              jsonrpc?: string;
              id?: number;
              method?: string;
              params?: Record<string, unknown>;
            }) => {
              if (!msg || msg.jsonrpc !== "2.0") return;
              if (msg.method === "view.openSource") {
                void vscode.commands.executeCommand("vscode.openWith", document.uri, "default");
                return;
              }
              if (msg.method === "view.revealEntity") {
                const entityId = String(msg.params?.entity_id ?? "");
                const currentRoot = workspaceRoot(document.uri);
                if (currentRoot && entityId) {
                  await revealEntityInWorkspace(currentRoot, entityId);
                }
                return;
              }
              if (msg.method === "view.init" && typeof msg.id === "number") {
                const fsPath = document.uri.fsPath;
                const currentRoot = workspaceRoot(document.uri) ?? path.dirname(fsPath);
                const relPath = path.relative(currentRoot, fsPath).replace(/\\/g, "/");
                const lower = fsPath.toLowerCase();
                try {
                  if (lower.endsWith(".usda")) {
                    const cli = resolveCli(currentRoot);
                    const { stdout } = await execFileAsync(
                      cli.command,
                      [...cli.baseArgs, "scene", "inspect", fsPath, "-p", currentRoot, "--json"],
                      { cwd: currentRoot, maxBuffer: 64 * 1024 * 1024, timeout: 30000 },
                    );
                    const scene = JSON.parse(stdout);
                    await webviewPanel.webview.postMessage({
                      jsonrpc: "2.0",
                      id: msg.id,
                      result: {
                        kind: "usda",
                        fileName: path.basename(fsPath),
                        relPath,
                        scene,
                      },
                    });
                  } else if (lower.endsWith(".drawio") || lower.endsWith(".svg")) {
                    const content = fs.existsSync(fsPath) ? fs.readFileSync(fsPath, "utf8") : "";
                    await webviewPanel.webview.postMessage({
                      jsonrpc: "2.0",
                      id: msg.id,
                      result: {
                        kind: lower.endsWith(".drawio") ? "drawio" : "svg",
                        fileName: path.basename(fsPath),
                        relPath,
                        content,
                      },
                    });
                  } else {
                    throw new Error(`Unsupported artifact: ${path.basename(fsPath)}`);
                  }
                } catch (error) {
                  await webviewPanel.webview.postMessage({
                    jsonrpc: "2.0",
                    id: msg.id,
                    result: {
                      kind: lower.endsWith(".drawio")
                        ? "drawio"
                        : lower.endsWith(".svg")
                          ? "svg"
                          : "usda",
                      fileName: path.basename(fsPath),
                      relPath,
                      error: error instanceof Error ? error.message : String(error),
                    },
                  });
                }
              }
            },
          );
        },
      },
      { supportsMultipleEditorsPerDocument: true },
    ),
  );

  // Editable Authoritative `.placement.json` CustomTextEditorProvider (ADR-0036 + ViewBridge)
  context.subscriptions.push(
    vscode.window.registerCustomEditorProvider(
      "texsys.layoutEditor",
      {
        resolveCustomTextEditor(document, webviewPanel) {
          webviewPanel.webview.options = {
            enableScripts: true,
            localResourceRoots: [vscode.Uri.joinPath(context.extensionUri, "dist")],
          };
          webviewPanel.webview.html = buildWebviewShell(
            webviewPanel.webview,
            context.extensionUri,
            "layout-webview.js",
            "layout-webview.css",
          );
          let applyingFromWebview = false;
          const changeSub = vscode.workspace.onDidChangeTextDocument((event) => {
            if (event.document.uri.toString() !== document.uri.toString() || applyingFromWebview)
              return;
            void webviewPanel.webview.postMessage({
              jsonrpc: "2.0",
              method: "document.changed",
              params: { text: document.getText() },
            });
          });
          webviewPanel.onDidDispose(() => changeSub.dispose());
          webviewPanel.webview.onDidReceiveMessage(
            async (msg: {
              jsonrpc?: string;
              id?: number;
              method?: string;
              params?: Record<string, unknown>;
            }) => {
              if (!msg || msg.jsonrpc !== "2.0") return;
              if (msg.method === "view.openSource") {
                void vscode.commands.executeCommand("vscode.openWith", document.uri, "default");
                return;
              }
              if (msg.method === "layout.init" && typeof msg.id === "number") {
                const currentRoot =
                  workspaceRoot(document.uri) ?? path.dirname(document.uri.fsPath);
                const relPath = path.relative(currentRoot, document.uri.fsPath).replace(/\\/g, "/");
                await webviewPanel.webview.postMessage({
                  jsonrpc: "2.0",
                  id: msg.id,
                  result: {
                    fileName: path.basename(document.uri.fsPath),
                    relPath,
                    text: document.getText(),
                  },
                });
                return;
              }
              if (msg.method === "layout.applyEdit" && typeof msg.params?.text === "string") {
                const nextText = msg.params.text;
                if (nextText === document.getText()) return;
                applyingFromWebview = true;
                try {
                  const fullRange = new vscode.Range(
                    document.positionAt(0),
                    document.positionAt(document.getText().length),
                  );
                  const edit = new vscode.WorkspaceEdit();
                  edit.replace(document.uri, fullRange, nextText);
                  await vscode.workspace.applyEdit(edit);
                } finally {
                  applyingFromWebview = false;
                }
              }
            },
          );
        },
      },
      { supportsMultipleEditorsPerDocument: true },
    ),
  );

  // Native Activity Bar TreeViews: Template Library & Project Instances
  class DesignIndexTreeProvider implements vscode.TreeDataProvider<DesignTreeNode> {
    private readonly emitter = new vscode.EventEmitter<DesignTreeNode | undefined>();
    readonly onDidChangeTreeData = this.emitter.event;
    private cache: DesignTreeNode[] = [];

    constructor(private readonly builder: (index: DesignIndexPayload) => DesignTreeNode[]) {}

    refresh(index: DesignIndexPayload): void {
      this.cache = this.builder(index);
      this.emitter.fire(undefined);
    }

    getTreeItem(element: DesignTreeNode): vscode.TreeItem {
      const item = new vscode.TreeItem(
        element.label,
        element.children.length > 0
          ? vscode.TreeItemCollapsibleState.Expanded
          : vscode.TreeItemCollapsibleState.None,
      );
      if (element.description) item.description = element.description;
      if (element.file) {
        const currentRoot = workspaceRoot();
        const targetPath = currentRoot ? path.join(currentRoot, element.file) : element.file;
        item.command = {
          title: "Open Definition",
          command: "vscode.open",
          arguments: [vscode.Uri.file(targetPath)],
        };
      }
      return item;
    }

    getChildren(element?: DesignTreeNode): DesignTreeNode[] {
      return element ? element.children : this.cache;
    }
  }

  const libraryTree = new DesignIndexTreeProvider(buildLibraryTree);
  const instancesTree = new DesignIndexTreeProvider(buildInstancesTree);
  const reloadDesignTrees = async () => {
    const currentRoot = workspaceRoot();
    if (!currentRoot) return;
    const index = await fetchDesignIndex(currentRoot);
    libraryTree.refresh(index);
    instancesTree.refresh(index);
  };
  void reloadDesignTrees();

  context.subscriptions.push(
    vscode.window.registerTreeDataProvider("texsys.libraryView", libraryTree),
    vscode.window.registerTreeDataProvider("texsys.instancesView", instancesTree),
    vscode.workspace.onDidSaveTextDocument((doc) => {
      if (isTexsysDocument(doc)) void reloadDesignTrees();
    }),
  );

  // Auto-register MCP Server on VS Code 1.99+ / Antigravity IDE (feature-detected)
  const lmAny = vscode.lm as unknown as {
    registerMcpServerDefinitionProvider?: (
      id: string,
      provider: { provideMcpServerDefinitions: () => unknown[] },
    ) => vscode.Disposable;
  };
  const McpStdioDef = (vscode as unknown as Record<string, unknown>).McpStdioServerDefinition as
    (new (label: string, command: string, args?: string[]) => unknown) | undefined;
  if (typeof lmAny?.registerMcpServerDefinitionProvider === "function" && McpStdioDef) {
    context.subscriptions.push(
      lmAny.registerMcpServerDefinitionProvider("texsys.mcpServer", {
        provideMcpServerDefinitions() {
          const currentRoot = workspaceRoot();
          if (!currentRoot) return [];
          const cli = resolveCli(currentRoot);
          return [
            new McpStdioDef("texsys", cli.command, [...cli.baseArgs, "mcp", "-p", currentRoot]),
          ];
        },
      }),
    );
  }

  // Commands
  context.subscriptions.push(
    vscode.commands.registerCommand("texsys.runTask", async (taskIdArg?: string) => {
      const currentRoot = workspaceRoot();
      if (!currentRoot) {
        void vscode.window.showWarningMessage("Open a Texsys workspace folder first.");
        return;
      }
      let chosenId = typeof taskIdArg === "string" ? taskIdArg : undefined;
      if (!chosenId) {
        const tasks = await fetchKernelTasks(currentRoot);
        const picked = await vscode.window.showQuickPick(
          tasks.map((t) => ({
            label: `[${t.badge}] ${t.name}`,
            description: t.command,
            taskId: t.id,
          })),
          { placeHolder: "Select a Texsys verification, PEX, or SysDA task to run" },
        );
        chosenId = picked?.taskId;
      }
      if (!chosenId) return;
      const cli = resolveCli(currentRoot);
      const terminal =
        vscode.window.terminals.find((t) => t.name === "Texsys") ??
        vscode.window.createTerminal("Texsys");
      terminal.show(true);
      terminal.sendText(`${[cli.command, ...cli.baseArgs, "run", chosenId].join(" ")}`);
    }),
    vscode.commands.registerCommand("texsys.refreshDiagnostics", async () => {
      await lspClient?.request("workspace/executeCommand", {
        command: "texsys.refreshDiagnostics",
      });
    }),
    vscode.commands.registerCommand("texsys.syncIdeConfigs", async () => {
      const currentRoot = workspaceRoot();
      if (!currentRoot) return;
      const cli = resolveCli(currentRoot);
      try {
        const { stdout } = await execFileAsync(
          cli.command,
          [...cli.baseArgs, "ide", "sync", "--vscode", "--mcp", "-p", currentRoot],
          { cwd: currentRoot },
        );
        void vscode.window.showInformationMessage(
          stdout.trim() || "Synced .vscode/tasks.json, launch.json & mcp.json.",
        );
      } catch (error) {
        void vscode.window.showErrorMessage(`texsys ide sync failed: ${String(error)}`);
      }
    }),
    vscode.commands.registerCommand("texsys.exportSarif", async () => {
      const currentRoot = workspaceRoot();
      if (!currentRoot) return;
      const cli = resolveCli(currentRoot);
      try {
        await execFileAsync(
          cli.command,
          [
            ...cli.baseArgs,
            "diagnostics",
            "--format",
            "sarif",
            "-o",
            "build/diagnostics.sarif",
            "-p",
            currentRoot,
          ],
          { cwd: currentRoot },
        );
      } catch {
        // Exit code 1 means diagnostics contain errors, SARIF file is still written.
      }
      const sarifUri = vscode.Uri.file(path.join(currentRoot, "build", "diagnostics.sarif"));
      if (fs.existsSync(sarifUri.fsPath)) {
        void vscode.window.showTextDocument(sarifUri);
      }
    }),
    vscode.commands.registerCommand("texsys.semanticDiff", async () => {
      const currentRoot = workspaceRoot();
      if (!currentRoot) return;
      const cli = resolveCli(currentRoot);
      try {
        const { stdout } = await execFileAsync(
          cli.command,
          [...cli.baseArgs, "diff", "--base", "HEAD", "--format", "markdown", "-p", currentRoot],
          { cwd: currentRoot, timeout: 20000 },
        );
        const doc = await vscode.workspace.openTextDocument({
          content: stdout,
          language: "markdown",
        });
        await vscode.window.showTextDocument(doc, vscode.ViewColumn.Beside);
      } catch (error) {
        void vscode.window.showErrorMessage(`texsys diff failed: ${String(error)}`);
      }
    }),
    vscode.commands.registerCommand("texsys.refreshDesignIndex", async () => {
      await reloadDesignTrees();
    }),
    vscode.commands.registerCommand("texsys.openRackPlanner", async () => {
      const currentRoot = workspaceRoot();
      if (!currentRoot) {
        void vscode.window.showWarningMessage(
          "Open a workspace folder before opening Rack Planner.",
        );
        return;
      }
      const panel = vscode.window.createWebviewPanel(
        "texsys.rackPlanner",
        "Texsys Rack Planner",
        vscode.ViewColumn.Active,
        {
          enableScripts: true,
          retainContextWhenHidden: true,
          localResourceRoots: [vscode.Uri.joinPath(context.extensionUri, "dist")],
        },
      );
      panel.webview.html = buildWebviewShell(
        panel.webview,
        context.extensionUri,
        "rack-planner-webview.js",
        "rack-planner-webview.css",
      );

      const digestOf = (buf: Buffer) =>
        `sha256:${crypto.createHash("sha256").update(buf).digest("hex")}`;
      const resolveSafeFile = (relPath: string): string => {
        const target = path.resolve(currentRoot, relPath);
        if (target !== currentRoot && !target.startsWith(currentRoot + path.sep)) {
          throw new Error("Path escapes workspace root.");
        }
        return target;
      };

      panel.webview.onDidReceiveMessage(
        async (msg: {
          jsonrpc?: string;
          id?: number;
          method?: string;
          params?: Record<string, unknown>;
        }) => {
          if (!msg || msg.jsonrpc !== "2.0" || typeof msg.id !== "number") return;
          try {
            if (msg.method === "workbench.init") {
              await panel.webview.postMessage({
                jsonrpc: "2.0",
                id: msg.id,
                result: { projectPath: currentRoot },
              });
              return;
            }
            if (msg.method === "workbench.exportText") {
              const name = String(msg.params?.name ?? "export.txt");
              const content = String(msg.params?.content ?? "");
              const uri = await vscode.window.showSaveDialog({
                defaultUri: vscode.Uri.file(path.join(currentRoot, name)),
              });
              if (!uri) {
                await panel.webview.postMessage({
                  jsonrpc: "2.0",
                  id: msg.id,
                  result: { saved: false },
                });
                return;
              }
              fs.writeFileSync(uri.fsPath, content, "utf8");
              await panel.webview.postMessage({
                jsonrpc: "2.0",
                id: msg.id,
                result: { saved: true },
              });
              return;
            }
            if (msg.method === "workbench.api") {
              const apiPath = String(msg.params?.path ?? "");
              const body = msg.params?.body as Record<string, unknown> | undefined;
              const [pathname, queryStr = ""] = apiPath.split("?", 2);
              const query = new URLSearchParams(queryStr);
              if (pathname === "/api/file" && body === undefined) {
                const rel = query.get("path") ?? "";
                const target = resolveSafeFile(rel);
                if (!fs.existsSync(target)) {
                  await panel.webview.postMessage({
                    jsonrpc: "2.0",
                    id: msg.id,
                    error: { code: 404, message: `ENOENT: ${rel}` },
                  });
                  return;
                }
                const bytes = fs.readFileSync(target);
                await panel.webview.postMessage({
                  jsonrpc: "2.0",
                  id: msg.id,
                  result: {
                    path: rel,
                    size: bytes.length,
                    previewable: true,
                    content: bytes.toString("utf8"),
                    version: digestOf(bytes),
                  },
                });
                return;
              }
              if (pathname === "/api/file" && body) {
                const action = String(body.action ?? "");
                const rel = String(body.path ?? "");
                const content = String(body.content ?? "");
                const target = resolveSafeFile(rel);
                if (action === "save" || action === "create_text") {
                  if (action === "save" && body.version && fs.existsSync(target)) {
                    const currentVer = digestOf(fs.readFileSync(target));
                    if (currentVer !== body.version) {
                      await panel.webview.postMessage({
                        jsonrpc: "2.0",
                        id: msg.id,
                        error: {
                          code: 409,
                          message: "File modified externally; refresh before saving.",
                        },
                      });
                      return;
                    }
                  }
                  fs.mkdirSync(path.dirname(target), { recursive: true });
                  const buf = Buffer.from(content, "utf8");
                  fs.writeFileSync(target, buf);
                  await panel.webview.postMessage({
                    jsonrpc: "2.0",
                    id: msg.id,
                    result: {
                      path: rel,
                      size: buf.length,
                      previewable: true,
                      content,
                      version: digestOf(buf),
                    },
                  });
                  return;
                }
              }
              throw new Error(`Unsupported workbench API route: ${apiPath}`);
            }
          } catch (error) {
            await panel.webview.postMessage({
              jsonrpc: "2.0",
              id: msg.id,
              error: {
                code: -32603,
                message: error instanceof Error ? error.message : String(error),
              },
            });
          }
        },
      );
    }),
  );
}

export async function deactivate(): Promise<void> {
  // Subscriptions clean up LSP client and channels.
}
