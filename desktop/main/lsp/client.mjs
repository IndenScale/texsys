import path from "node:path";
import { LspTransport } from "./transport.mjs";

const MAX_RESTARTS = 3;
const RESTART_WINDOW_MS = 60_000;

export const CLIENT_CAPABILITIES = {
  workspace: {
    applyEdit: true,
    workspaceEdit: {
      documentChanges: true,
      resourceOperations: ["create", "rename", "delete"],
      failureHandling: "textOnlyTransactional",
    },
    didChangeConfiguration: { dynamicRegistration: true },
    didChangeWatchedFiles: { dynamicRegistration: false },
    symbol: {
      dynamicRegistration: false,
      symbolKind: {
        valueSet: Array.from({ length: 26 }, (_, i) => i + 1),
      },
    },
    executeCommand: { dynamicRegistration: false },
    configuration: true,
    workspaceFolders: true,
    semanticTokens: { refreshSupport: false },
    inlayHint: { refreshSupport: false },
  },
  textDocument: {
    synchronization: {
      dynamicRegistration: false,
      willSave: false,
      willSaveWaitUntil: false,
      didSave: true,
    },
    completion: {
      dynamicRegistration: false,
      completionItem: {
        snippetSupport: true,
        commitCharactersSupport: true,
        documentationFormat: ["markdown", "plaintext"],
        deprecatedSupport: true,
        preselectSupport: true,
        tagSupport: { valueSet: [1] },
        insertReplaceSupport: true,
        resolveSupport: {
          properties: ["documentation", "detail", "additionalTextEdits"],
        },
        labelDetailsSupport: true,
      },
      completionItemKind: {
        valueSet: Array.from({ length: 25 }, (_, i) => i + 1),
      },
      contextSupport: true,
    },
    hover: {
      dynamicRegistration: false,
      contentFormat: ["markdown", "plaintext"],
    },
    signatureHelp: {
      dynamicRegistration: false,
      signatureInformation: {
        documentationFormat: ["markdown", "plaintext"],
        parameterInformation: { labelOffsetSupport: true },
        activeParameterSupport: true,
      },
      contextSupport: true,
    },
    declaration: { dynamicRegistration: false, linkSupport: true },
    definition: { dynamicRegistration: false, linkSupport: true },
    typeDefinition: { dynamicRegistration: false, linkSupport: true },
    implementation: { dynamicRegistration: false, linkSupport: true },
    references: { dynamicRegistration: false },
    documentHighlight: { dynamicRegistration: false },
    documentSymbol: {
      dynamicRegistration: false,
      symbolKind: {
        valueSet: Array.from({ length: 26 }, (_, i) => i + 1),
      },
      hierarchicalDocumentSymbolSupport: true,
    },
    codeAction: {
      dynamicRegistration: false,
      codeActionLiteralSupport: {
        codeActionKind: {
          valueSet: [
            "",
            "quickfix",
            "refactor",
            "refactor.extract",
            "refactor.inline",
            "refactor.rewrite",
            "source",
            "source.organizeImports",
            "source.fixAll",
          ],
        },
      },
      isPreferredSupport: true,
      disabledSupport: true,
      dataSupport: true,
      resolveSupport: { properties: ["edit"] },
    },
    formatting: { dynamicRegistration: false },
    rangeFormatting: { dynamicRegistration: false },
    rename: {
      dynamicRegistration: false,
      prepareSupport: true,
    },
    publishDiagnostics: {
      relatedInformation: true,
      versionSupport: true,
      tagSupport: { valueSet: [1, 2] },
      codeDescriptionSupport: true,
      dataSupport: true,
    },
    foldingRange: {
      dynamicRegistration: false,
      lineFoldingOnly: true,
    },
    semanticTokens: {
      dynamicRegistration: false,
      requests: {
        range: false,
        full: { delta: false },
      },
      tokenTypes: [
        "namespace",
        "type",
        "class",
        "enum",
        "interface",
        "struct",
        "typeParameter",
        "parameter",
        "variable",
        "property",
        "enumMember",
        "event",
        "function",
        "method",
        "macro",
        "keyword",
        "modifier",
        "comment",
        "string",
        "number",
        "regexp",
        "operator",
        "decorator",
      ],
      tokenModifiers: [
        "declaration",
        "definition",
        "readonly",
        "static",
        "deprecated",
        "abstract",
        "async",
        "modification",
        "documentation",
        "defaultLibrary",
      ],
      formats: ["relative"],
      overlappingTokenSupport: false,
      multilineTokenSupport: false,
    },
    inlayHint: {
      dynamicRegistration: false,
      resolveSupport: { properties: ["tooltip", "textEdits", "label.tooltip", "label.location"] },
    },
  },
  window: {
    workDoneProgress: true,
    showMessage: { messageActionItem: { additionalPropertiesSupport: false } },
  },
};

function readConfigSection(settings, section) {
  if (!settings || typeof settings !== "object") return {};
  if (!section) return settings;
  let cursor = settings;
  for (const part of String(section).split(".")) {
    if (!cursor || typeof cursor !== "object" || !(part in cursor)) return {};
    cursor = cursor[part];
  }
  return cursor;
}

function logLevelFromType(type) {
  if (type === 1) return "error";
  if (type === 2) return "warn";
  if (type === 3) return "info";
  return "debug";
}

/**
 * Manages one Language Server process lifecycle and protocol session.
 */
export class LspClient {
  constructor(spec, { root, rootUri, onDiagnostics, onStatus, onLog, getOpenDocuments }) {
    this.spec = spec;
    this.root = root;
    this.rootUri = rootUri;
    this.onDiagnostics = onDiagnostics;
    this.onStatus = onStatus;
    this.onLog = onLog;
    this.getOpenDocuments = getOpenDocuments;

    this.state = "idle"; // idle | starting | ready | error | stopped
    this.lastError = null;
    this.transport = null;
    this.capabilities = {};
    this.dynamicMethods = new Set();
    this.serverInfo = null;
    this.startPromise = null;
    this.disposed = false;
    this.restarts = [];
  }

  get id() {
    return this.spec.id;
  }

  statusSnapshot() {
    return {
      id: this.spec.id,
      name: this.spec.name,
      languages: this.spec.languages,
      available: this.spec.available,
      command: this.spec.command,
      state: this.state,
      error: this.lastError,
      serverInfo: this.serverInfo,
      capabilities: this.capabilitySummary(),
    };
  }

  capabilitySummary() {
    const c = this.capabilities ?? {};
    return {
      completion: Boolean(
        c.completionProvider || this.dynamicMethods.has("textDocument/completion"),
      ),
      hover: Boolean(c.hoverProvider || this.dynamicMethods.has("textDocument/hover")),
      definition: Boolean(
        c.definitionProvider || this.dynamicMethods.has("textDocument/definition"),
      ),
      declaration: Boolean(
        c.declarationProvider || this.dynamicMethods.has("textDocument/declaration"),
      ),
      typeDefinition: Boolean(
        c.typeDefinitionProvider || this.dynamicMethods.has("textDocument/typeDefinition"),
      ),
      implementation: Boolean(
        c.implementationProvider || this.dynamicMethods.has("textDocument/implementation"),
      ),
      references: Boolean(
        c.referencesProvider || this.dynamicMethods.has("textDocument/references"),
      ),
      documentHighlight: Boolean(
        c.documentHighlightProvider || this.dynamicMethods.has("textDocument/documentHighlight"),
      ),
      documentSymbol: Boolean(
        c.documentSymbolProvider || this.dynamicMethods.has("textDocument/documentSymbol"),
      ),
      workspaceSymbol: Boolean(
        c.workspaceSymbolProvider || this.dynamicMethods.has("workspace/symbol"),
      ),
      signatureHelp: Boolean(
        c.signatureHelpProvider || this.dynamicMethods.has("textDocument/signatureHelp"),
      ),
      rename: Boolean(c.renameProvider || this.dynamicMethods.has("textDocument/rename")),
      prepareRename: Boolean(
        typeof c.renameProvider === "object" && c.renameProvider?.prepareProvider,
      ),
      codeAction: Boolean(
        c.codeActionProvider || this.dynamicMethods.has("textDocument/codeAction"),
      ),
      formatting: Boolean(
        c.documentFormattingProvider || this.dynamicMethods.has("textDocument/formatting"),
      ),
      rangeFormatting: Boolean(
        c.documentRangeFormattingProvider ||
        this.dynamicMethods.has("textDocument/rangeFormatting"),
      ),
      inlayHint: Boolean(c.inlayHintProvider || this.dynamicMethods.has("textDocument/inlayHint")),
      semanticTokens: Boolean(
        c.semanticTokensProvider || this.dynamicMethods.has("textDocument/semanticTokens/full"),
      ),
      semanticTokensLegend: c.semanticTokensProvider?.legend ?? null,
      foldingRange: Boolean(
        c.foldingRangeProvider || this.dynamicMethods.has("textDocument/foldingRange"),
      ),
      triggerCharacters: c.completionProvider?.triggerCharacters ?? [],
      signatureTriggerCharacters: c.signatureHelpProvider?.triggerCharacters ?? [],
      signatureRetriggerCharacters: c.signatureHelpProvider?.retriggerCharacters ?? [],
    };
  }

  syncKind() {
    const sync = this.capabilities?.textDocumentSync;
    if (typeof sync === "number") return sync;
    if (sync && typeof sync === "object" && typeof sync.change === "number") return sync.change;
    return 1; // Full sync fallback
  }

  supportsSave() {
    const sync = this.capabilities?.textDocumentSync;
    if (sync && typeof sync === "object") return Boolean(sync.save);
    return true;
  }

  supportsSaveIncludeText() {
    const sync = this.capabilities?.textDocumentSync;
    return Boolean(
      sync && typeof sync === "object" && typeof sync.save === "object" && sync.save.includeText,
    );
  }

  supports(feature) {
    return Boolean(this.capabilitySummary()[feature]);
  }

  async ensureStarted() {
    if (this.disposed) throw new Error(`LSP server "${this.id}" is disposed.`);
    if (!this.spec.available || !this.spec.command) {
      this.#setState("stopped", `Executable not found for ${this.spec.name}.`);
      return false;
    }
    if (this.state === "ready" && this.transport?.alive) return true;
    if (this.startPromise) return this.startPromise;
    this.startPromise = this.#startInternal().finally(() => {
      this.startPromise = null;
    });
    return this.startPromise;
  }

  async #startInternal() {
    this.#setState("starting", null);
    this.capabilities = {};
    this.dynamicMethods.clear();
    const env = { ...process.env, ...(this.spec.env ?? {}) };
    const transport = new LspTransport(this.spec.command, this.spec.args, {
      cwd: this.root,
      env,
    });
    this.transport = transport;

    transport.onNotification((method, params) => this.#onNotification(method, params));
    transport.onRequest((method, params) => this.#onServerRequest(method, params));
    transport.onStderr((text) => {
      const trimmed = text.trim();
      if (trimmed) this.onLog?.(this.id, "warn", trimmed);
    });
    transport.onExit((code, detail) => {
      if (this.transport !== transport) return;
      this.transport = null;
      if (this.disposed) {
        this.#setState("stopped", null);
        return;
      }
      const message = `Server exited (code=${code ?? "null"}${detail ? `, ${detail}` : ""}).`;
      this.onLog?.(this.id, "error", message);
      this.#setState("error", message);
      this.#maybeRestart();
    });

    try {
      transport.start();
      const initResult = await transport.sendRequest(
        "initialize",
        {
          processId: process.pid,
          clientInfo: { name: "Tex Studio", version: "0.1.1" },
          locale: "zh-CN",
          rootPath: this.root,
          rootUri: this.rootUri,
          workspaceFolders: [{ uri: this.rootUri, name: path.basename(this.root) || this.root }],
          initializationOptions: this.spec.initializationOptions ?? {},
          capabilities: CLIENT_CAPABILITIES,
        },
        { timeoutMs: 25_000 },
      );

      if (this.disposed || this.transport !== transport) {
        transport.dispose();
        return false;
      }

      this.capabilities = initResult?.capabilities ?? {};
      this.serverInfo = initResult?.serverInfo ?? null;
      transport.sendNotification("initialized", {});
      if (this.spec.settings) {
        transport.sendNotification("workspace/didChangeConfiguration", {
          settings: this.spec.settings,
        });
      }
      this.#setState("ready", null);
      this.onLog?.(
        this.id,
        "info",
        `Initialized ${this.serverInfo?.name ?? this.spec.name}${this.serverInfo?.version ? ` ${this.serverInfo.version}` : ""}.`,
      );

      // Replay already-open documents matching this server's languages.
      const openDocs = this.getOpenDocuments?.() ?? [];
      for (const doc of openDocs) {
        if (this.spec.languages.includes(doc.languageId)) {
          this.didOpen(doc);
        }
      }
      return true;
    } catch (error) {
      const msg = error instanceof Error ? error.message : String(error);
      this.onLog?.(this.id, "error", `Failed to initialize ${this.spec.name}: ${msg}`);
      transport.dispose();
      if (this.transport === transport) this.transport = null;
      this.#setState("error", msg);
      return false;
    }
  }

  #maybeRestart() {
    const now = Date.now();
    this.restarts = this.restarts.filter((t) => now - t < RESTART_WINDOW_MS);
    if (this.restarts.length >= MAX_RESTARTS) {
      this.onLog?.(
        this.id,
        "error",
        `Stopped auto-restarting ${this.spec.name} after ${MAX_RESTARTS} crashes.`,
      );
      return;
    }
    this.restarts.push(now);
    const openDocs = this.getOpenDocuments?.() ?? [];
    if (!openDocs.some((doc) => this.spec.languages.includes(doc.languageId))) return;
    setTimeout(() => {
      if (!this.disposed && this.state === "error") void this.ensureStarted();
    }, 1000).unref?.();
  }

  didOpen({ uri, languageId, version, text }) {
    if (this.state !== "ready" || !this.transport?.alive) return;
    this.transport.sendNotification("textDocument/didOpen", {
      textDocument: { uri, languageId, version, text },
    });
  }

  didChange({ uri, version, text, changes }) {
    if (this.state !== "ready" || !this.transport?.alive) return;
    const sync = this.syncKind();
    if (sync === 0) return;
    const contentChanges =
      sync === 2 && Array.isArray(changes) && changes.length ? changes : [{ text }];
    this.transport.sendNotification("textDocument/didChange", {
      textDocument: { uri, version },
      contentChanges,
    });
  }

  didSave({ uri, text }) {
    if (this.state !== "ready" || !this.transport?.alive || !this.supportsSave()) return;
    const params = { textDocument: { uri } };
    if (text !== undefined && this.supportsSaveIncludeText()) params.text = text;
    this.transport.sendNotification("textDocument/didSave", params);
  }

  didClose({ uri }) {
    if (this.state !== "ready" || !this.transport?.alive) return;
    this.transport.sendNotification("textDocument/didClose", {
      textDocument: { uri },
    });
  }

  async request(method, params, options) {
    if (this.state !== "ready" || !this.transport?.alive) return null;
    return this.transport.sendRequest(method, params, options);
  }

  async restart() {
    this.restarts = [];
    await this.stop();
    this.disposed = false;
    return this.ensureStarted();
  }

  async stop() {
    const transport = this.transport;
    this.transport = null;
    if (transport && transport.alive) {
      try {
        await transport.sendRequest("shutdown", null, { timeoutMs: 2500 });
        transport.sendNotification("exit");
      } catch {
        // Proceed with forceful dispose.
      }
      transport.dispose();
    }
    this.#setState("stopped", null);
  }

  async dispose() {
    if (this.disposed) return;
    this.disposed = true;
    await this.stop();
  }

  #onNotification(method, params) {
    if (method === "textDocument/publishDiagnostics" && params && typeof params.uri === "string") {
      this.onDiagnostics?.(
        this.id,
        params.uri,
        Array.isArray(params.diagnostics) ? params.diagnostics : [],
      );
      return;
    }
    if (method === "window/logMessage" || method === "window/showMessage") {
      if (params && typeof params.message === "string") {
        this.onLog?.(this.id, logLevelFromType(params.type), params.message);
      }
    }
  }

  #onServerRequest(method, params) {
    if (method === "workspace/configuration") {
      const items = Array.isArray(params?.items) ? params.items : [];
      return items.map((item) => readConfigSection(this.spec.settings, item?.section));
    }
    if (method === "client/registerCapability") {
      const registrations = Array.isArray(params?.registrations) ? params.registrations : [];
      for (const reg of registrations) {
        if (typeof reg?.method === "string") this.dynamicMethods.add(reg.method);
      }
      this.onStatus?.();
      return null;
    }
    if (method === "client/unregisterCapability") {
      const unregistrations = Array.isArray(params?.unregisterations)
        ? params.unregisterations
        : [];
      for (const reg of unregistrations) {
        if (typeof reg?.method === "string") this.dynamicMethods.delete(reg.method);
      }
      this.onStatus?.();
      return null;
    }
    if (method === "window/workDoneProgress/create" || method === "window/showMessageRequest") {
      return null;
    }
    return null;
  }

  #setState(state, error) {
    const changed = this.state !== state || this.lastError !== error;
    this.state = state;
    this.lastError = error;
    if (changed) this.onStatus?.();
  }
}
