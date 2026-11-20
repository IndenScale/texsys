import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { LspClient } from "./client.mjs";
import { resolveServerSpecs } from "./registry.mjs";

function normalizeRelPath(relPath) {
  return String(relPath ?? "")
    .replace(/\\/g, "/")
    .replace(/^\/+/, "");
}

function asArray(value) {
  if (!value) return [];
  return Array.isArray(value) ? value : [value];
}

function tagServer(item, serverId) {
  if (!item || typeof item !== "object") return item;
  return { ...item, _serverId: serverId };
}

/**
 * Per-workspace LSP coordinator that manages multiple language servers,
 * document synchronization, diagnostics aggregation, and request routing.
 */
export class LspManager {
  constructor({ root, emit, config = null }) {
    this.root = path.resolve(root);
    this.rootUri = pathToFileURL(this.root).href;
    this.emit = emit ?? (() => {});
    this.config = config;
    this.specs = resolveServerSpecs(this.root, this.config);
    this.clients = new Map();
    this.openDocs = new Map(); // uri -> { path, uri, languageId, version, text }
    this.diagnostics = new Map(); // serverId -> Map<uri, { path, uri, diagnostics }>
    this.disposed = false;

    for (const spec of this.specs) {
      this.clients.set(
        spec.id,
        new LspClient(spec, {
          root: this.root,
          rootUri: this.rootUri,
          onDiagnostics: (serverId, uri, list) => this.#onDiagnostics(serverId, uri, list),
          onStatus: () => this.#emitStatus(),
          onLog: (serverId, level, message) => this.emit({ type: "log", serverId, level, message }),
          getOpenDocuments: () => [...this.openDocs.values()],
        }),
      );
    }
  }

  toUri(relPath) {
    const clean = normalizeRelPath(relPath);
    const abs = path.resolve(this.root, clean);
    return pathToFileURL(abs).href;
  }

  toRelPath(uri) {
    try {
      const abs = fileURLToPath(uri);
      const rel = path.relative(this.root, abs);
      if (rel && !rel.startsWith("..") && !path.isAbsolute(rel)) {
        return rel.split(path.sep).join("/");
      }
      return abs;
    } catch {
      return uri;
    }
  }

  #matchingClients(languageId) {
    const result = [];
    for (const client of this.clients.values()) {
      if (client.spec.available && client.spec.languages.includes(languageId)) {
        result.push(client);
      }
    }
    return result;
  }

  #onDiagnostics(serverId, uri, diagnostics) {
    if (this.disposed) return;
    let byUri = this.diagnostics.get(serverId);
    if (!byUri) {
      byUri = new Map();
      this.diagnostics.set(serverId, byUri);
    }
    const relPath = this.toRelPath(uri);
    if (diagnostics.length) {
      byUri.set(uri, { path: relPath, uri, diagnostics });
    } else {
      byUri.delete(uri);
    }
    this.emit({
      type: "diagnostics",
      serverId,
      uri,
      path: relPath,
      diagnostics,
    });
  }

  #emitStatus() {
    if (this.disposed) return;
    this.emit({
      type: "status",
      servers: this.serverStatuses(),
    });
  }

  serverStatuses() {
    return [...this.clients.values()].map((client) => client.statusSnapshot());
  }

  diagnosticsSnapshot() {
    const items = [];
    for (const [serverId, byUri] of this.diagnostics.entries()) {
      for (const entry of byUri.values()) {
        items.push({ serverId, ...entry });
      }
    }
    return items;
  }

  async handle(method, _query = {}, body = {}, signal) {
    if (this.disposed) throw new Error("LSP manager disposed.");
    switch (method) {
      case "lsp.state": {
        const texsysClient = this.clients.get("texsys");
        if (
          texsysClient &&
          texsysClient.spec.available &&
          texsysClient.state === "idle" &&
          fs.existsSync(path.join(this.root, "texsys.toml"))
        ) {
          void texsysClient.ensureStarted();
        }
        return {
          rootUri: this.rootUri,
          servers: this.serverStatuses(),
          diagnostics: this.diagnosticsSnapshot(),
        };
      }
      case "lsp.didOpen":
        return this.didOpen(body);
      case "lsp.didChange":
        return this.didChange(body);
      case "lsp.didSave":
        return this.didSave(body);
      case "lsp.didClose":
        return this.didClose(body);
      case "lsp.request":
        return this.request(body, signal);
      case "lsp.restart":
        return this.restart(body?.serverId);
      default:
        throw new Error(`Unknown LSP method: ${method}`);
    }
  }

  async didOpen({ path: relPath, languageId, version = 1, text = "" }) {
    if (typeof relPath !== "string" || !relPath) return { ok: false };
    const uri = this.toUri(relPath);
    const doc = { path: normalizeRelPath(relPath), uri, languageId, version, text };
    this.openDocs.set(uri, doc);
    const clients = this.#matchingClients(languageId);
    await Promise.allSettled(
      clients.map(async (client) => {
        const wasReady = client.state === "ready";
        const ok = await client.ensureStarted();
        // ensureStarted replays all openDocs on fresh startup; avoid duplicate didOpen.
        if (ok && wasReady) client.didOpen(doc);
      }),
    );
    return { ok: true, uri, servers: clients.map((c) => c.id) };
  }

  didChange({ path: relPath, version, text, changes }) {
    if (typeof relPath !== "string" || !relPath) return { ok: false };
    const uri = this.toUri(relPath);
    const doc = this.openDocs.get(uri);
    if (!doc) return { ok: false };
    doc.version = typeof version === "number" ? version : doc.version + 1;
    if (typeof text === "string") doc.text = text;
    for (const client of this.#matchingClients(doc.languageId)) {
      client.didChange({ uri, version: doc.version, text: doc.text, changes });
    }
    return { ok: true };
  }

  didSave({ path: relPath, text }) {
    if (typeof relPath !== "string" || !relPath) return { ok: false };
    const uri = this.toUri(relPath);
    const doc = this.openDocs.get(uri);
    if (!doc) return { ok: false };
    if (typeof text === "string") doc.text = text;
    for (const client of this.#matchingClients(doc.languageId)) {
      client.didSave({ uri, text: doc.text });
    }
    return { ok: true };
  }

  didClose({ path: relPath }) {
    if (typeof relPath !== "string" || !relPath) return { ok: false };
    const uri = this.toUri(relPath);
    const doc = this.openDocs.get(uri);
    if (!doc) return { ok: false };
    this.openDocs.delete(uri);
    for (const client of this.#matchingClients(doc.languageId)) {
      client.didClose({ uri });
    }
    return { ok: true };
  }

  async restart(serverId) {
    if (serverId) {
      const client = this.clients.get(serverId);
      if (!client) throw new Error(`Unknown LSP server: ${serverId}`);
      this.diagnostics.delete(serverId);
      await client.restart();
    } else {
      this.diagnostics.clear();
      await Promise.allSettled(
        [...this.clients.values()]
          .filter((c) => c.state === "ready" || c.state === "error")
          .map((c) => c.restart()),
      );
    }
    return { servers: this.serverStatuses() };
  }

  async #readyClientsForPath(relPath, feature) {
    const uri = this.toUri(relPath);
    const doc = this.openDocs.get(uri);
    if (!doc) return { uri, clients: [] };
    const candidates = this.#matchingClients(doc.languageId);
    const ready = [];
    for (const client of candidates) {
      if (client.state === "ready" && (!feature || client.supports(feature))) {
        ready.push(client);
      }
    }
    return { uri, clients: ready };
  }

  async request(body, signal) {
    const {
      kind,
      path: relPath,
      position,
      range,
      context,
      options,
      newName,
      query,
      item,
      serverId,
    } = body ?? {};

    // Single-server routed requests (resolve / executeCommand)
    if (kind === "completionResolve") {
      const client = serverId ? this.clients.get(serverId) : null;
      if (!client || client.state !== "ready") return item ?? null;
      const clean = { ...item };
      delete clean._serverId;
      return (
        (await client.request("completionItem/resolve", clean, { signal }).catch(() => clean)) ??
        clean
      );
    }
    if (kind === "codeActionResolve") {
      const client = serverId ? this.clients.get(serverId) : null;
      if (!client || client.state !== "ready") return item ?? null;
      const clean = { ...item };
      delete clean._serverId;
      return (
        (await client.request("codeAction/resolve", clean, { signal }).catch(() => clean)) ?? clean
      );
    }
    if (kind === "executeCommand") {
      const client = serverId ? this.clients.get(serverId) : null;
      if (!client || client.state !== "ready") return null;
      return client
        .request(
          "workspace/executeCommand",
          { command: body.command, arguments: body.arguments ?? [] },
          { signal },
        )
        .catch(() => null);
    }

    // Workspace-level symbol search across all active servers
    if (kind === "workspaceSymbol") {
      const active = [...this.clients.values()].filter(
        (c) => c.state === "ready" && c.supports("workspaceSymbol"),
      );
      const settled = await Promise.allSettled(
        active.map((c) =>
          c.request("workspace/symbol", { query: String(query ?? "") }, { signal }),
        ),
      );
      const symbols = [];
      for (const res of settled) {
        if (res.status === "fulfilled" && Array.isArray(res.value)) {
          for (const sym of res.value) {
            const symUri = sym?.location?.uri;
            symbols.push({
              ...sym,
              path: symUri ? this.toRelPath(symUri) : undefined,
            });
          }
        }
      }
      return symbols;
    }

    if (typeof relPath !== "string" || !relPath) return null;

    switch (kind) {
      case "completion": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "completion");
        if (!clients.length) return { isIncomplete: false, items: [] };
        const settled = await Promise.allSettled(
          clients.map(async (c) => ({
            id: c.id,
            result: await c.request(
              "textDocument/completion",
              { textDocument: { uri }, position, ...(context ? { context } : {}) },
              { signal },
            ),
          })),
        );
        let isIncomplete = false;
        const items = [];
        for (const res of settled) {
          if (res.status !== "fulfilled" || !res.value.result) continue;
          const payload = res.value.result;
          const list = Array.isArray(payload) ? payload : (payload.items ?? []);
          if (!Array.isArray(payload) && payload.isIncomplete) isIncomplete = true;
          for (const entry of list) items.push(tagServer(entry, res.value.id));
        }
        return { isIncomplete, items };
      }

      case "hover": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "hover");
        if (!clients.length) return null;
        const settled = await Promise.allSettled(
          clients.map((c) =>
            c.request("textDocument/hover", { textDocument: { uri }, position }, { signal }),
          ),
        );
        const contents = [];
        let hoverRange = null;
        for (const res of settled) {
          if (res.status !== "fulfilled" || !res.value?.contents) continue;
          if (!hoverRange && res.value.range) hoverRange = res.value.range;
          const part = res.value.contents;
          if (Array.isArray(part)) contents.push(...part);
          else contents.push(part);
        }
        return contents.length ? { contents, ...(hoverRange ? { range: hoverRange } : {}) } : null;
      }

      case "definition":
      case "declaration":
      case "typeDefinition":
      case "implementation": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, kind);
        if (!clients.length) return [];
        const settled = await Promise.allSettled(
          clients.map((c) =>
            c.request(`textDocument/${kind}`, { textDocument: { uri }, position }, { signal }),
          ),
        );
        const locations = [];
        for (const res of settled) {
          if (res.status === "fulfilled" && res.value) {
            locations.push(...asArray(res.value));
          }
        }
        return locations;
      }

      case "references": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "references");
        if (!clients.length) return [];
        const settled = await Promise.allSettled(
          clients.map((c) =>
            c.request(
              "textDocument/references",
              {
                textDocument: { uri },
                position,
                context: { includeDeclaration: context?.includeDeclaration ?? true },
              },
              { signal },
            ),
          ),
        );
        const locations = [];
        for (const res of settled) {
          if (res.status === "fulfilled" && Array.isArray(res.value)) {
            locations.push(...res.value);
          }
        }
        return locations;
      }

      case "documentHighlight": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "documentHighlight");
        if (!clients.length) return [];
        return (
          (await clients[0]
            .request(
              "textDocument/documentHighlight",
              { textDocument: { uri }, position },
              { signal },
            )
            .catch(() => [])) ?? []
        );
      }

      case "documentSymbol": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "documentSymbol");
        if (!clients.length) return [];
        for (const client of clients) {
          const result = await client
            .request("textDocument/documentSymbol", { textDocument: { uri } }, { signal })
            .catch(() => null);
          if (Array.isArray(result) && result.length) return result;
        }
        return [];
      }

      case "signatureHelp": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "signatureHelp");
        if (!clients.length) return null;
        return (
          (await clients[0]
            .request(
              "textDocument/signatureHelp",
              { textDocument: { uri }, position, ...(context ? { context } : {}) },
              { signal },
            )
            .catch(() => null)) ?? null
        );
      }

      case "prepareRename": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "rename");
        const client = clients.find((c) => c.supports("prepareRename"));
        if (!client) return null;
        return client
          .request("textDocument/prepareRename", { textDocument: { uri }, position }, { signal })
          .catch(() => null);
      }

      case "rename": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "rename");
        if (!clients.length) return null;
        return clients[0]
          .request(
            "textDocument/rename",
            { textDocument: { uri }, position, newName: String(newName ?? "") },
            { signal },
          )
          .catch(() => null);
      }

      case "codeAction": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "codeAction");
        if (!clients.length) return [];
        const settled = await Promise.allSettled(
          clients.map(async (c) => ({
            id: c.id,
            result: await c.request(
              "textDocument/codeAction",
              {
                textDocument: { uri },
                range,
                context: context ?? { diagnostics: [] },
              },
              { signal },
            ),
          })),
        );
        const actions = [];
        for (const res of settled) {
          if (res.status === "fulfilled" && Array.isArray(res.value.result)) {
            for (const act of res.value.result) actions.push(tagServer(act, res.value.id));
          }
        }
        return actions;
      }

      case "formatting": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "formatting");
        if (!clients.length) return [];
        return (
          (await clients[0]
            .request(
              "textDocument/formatting",
              {
                textDocument: { uri },
                options: options ?? { tabSize: 2, insertSpaces: true },
              },
              { signal },
            )
            .catch(() => [])) ?? []
        );
      }

      case "rangeFormatting": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "rangeFormatting");
        if (!clients.length) return [];
        return (
          (await clients[0]
            .request(
              "textDocument/rangeFormatting",
              {
                textDocument: { uri },
                range,
                options: options ?? { tabSize: 2, insertSpaces: true },
              },
              { signal },
            )
            .catch(() => [])) ?? []
        );
      }

      case "inlayHint": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "inlayHint");
        if (!clients.length) return [];
        const settled = await Promise.allSettled(
          clients.map((c) =>
            c.request("textDocument/inlayHint", { textDocument: { uri }, range }, { signal }),
          ),
        );
        const hints = [];
        for (const res of settled) {
          if (res.status === "fulfilled" && Array.isArray(res.value)) hints.push(...res.value);
        }
        return hints;
      }

      case "semanticTokensFull": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "semanticTokens");
        if (!clients.length) return null;
        const client = clients[0];
        const tokens = await client
          .request("textDocument/semanticTokens/full", { textDocument: { uri } }, { signal })
          .catch(() => null);
        if (!tokens) return null;
        return {
          ...tokens,
          legend: client.capabilitySummary().semanticTokensLegend,
        };
      }

      case "foldingRange": {
        const { uri, clients } = await this.#readyClientsForPath(relPath, "foldingRange");
        if (!clients.length) return [];
        return (
          (await clients[0]
            .request("textDocument/foldingRange", { textDocument: { uri } }, { signal })
            .catch(() => [])) ?? []
        );
      }

      default:
        return null;
    }
  }

  async dispose() {
    if (this.disposed) return;
    this.disposed = true;
    await Promise.allSettled([...this.clients.values()].map((c) => c.dispose()));
    this.clients.clear();
    this.openDocs.clear();
    this.diagnostics.clear();
  }
}
