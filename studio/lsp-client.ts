import { getStudioHost } from "./studio-host";
import type { LspStreamEvent } from "./studio-streams";
import type {
  LspContentChange,
  LspDiagnostic,
  LspDiagnosticsEntry,
  LspLogEntry,
  LspServerStatus,
  LspStateSnapshot,
} from "./lsp-types";

export type LspProblem = {
  path: string;
  line: number;
  column: number;
  endLine: number;
  endColumn: number;
  message: string;
  severity: "error" | "warning";
  source?: string;
  code?: string;
  serverId: string;
  uri: string;
};

function normalizePath(path: string): string {
  return path.replace(/\\/g, "/").replace(/^\/+/, "");
}

function encodeUriPath(relPath: string): string {
  return normalizePath(relPath)
    .split("/")
    .map((segment) => encodeURIComponent(segment))
    .join("/");
}

/**
 * Frontend LSP client coordinating document synchronization, workspace-wide diagnostics,
 * server status, and typed LSP requests over StudioHost.
 */
export class StudioLspClient {
  private rootUri = "";
  private servers: LspServerStatus[] = [];
  // serverId -> Map<path, LspDiagnosticsEntry>
  private diagnostics = new Map<string, Map<string, LspDiagnosticsEntry>>();
  private openDocs = new Map<string, { languageId: string; version: number }>();
  private statusListeners = new Set<(servers: LspServerStatus[]) => void>();
  private diagnosticsListeners = new Set<(entry: LspDiagnosticsEntry) => void>();
  private problemsListeners = new Set<(problems: LspProblem[]) => void>();
  private logListeners = new Set<(entry: LspLogEntry) => void>();
  private unsubscribeStream: (() => void) | undefined;
  private initialized = false;
  private initPromise: Promise<void> | undefined;

  async start(): Promise<void> {
    if (this.initialized) return;
    if (this.initPromise) return this.initPromise;
    this.initPromise = this.bootstrap().finally(() => {
      this.initPromise = undefined;
    });
    return this.initPromise;
  }

  private async bootstrap(): Promise<void> {
    let host;
    try {
      host = getStudioHost();
    } catch {
      return;
    }
    this.unsubscribeStream?.();
    this.unsubscribeStream = host.streams.subscribeLsp?.((event) => this.handleStreamEvent(event));
    try {
      const snapshot = (await host.request({
        method: "lsp.state",
        query: {},
      })) as LspStateSnapshot;
      this.rootUri = (snapshot.rootUri ?? "").replace(/\/+$/, "");
      this.servers = snapshot.servers ?? [];
      this.diagnostics.clear();
      for (const entry of snapshot.diagnostics ?? []) {
        this.storeDiagnostics(entry);
      }
      this.initialized = true;
      this.emitStatus();
      this.emitProblems();
    } catch {
      // No open workspace folder or LSP unavailable; stay inert without throwing.
    }
  }

  dispose(): void {
    this.unsubscribeStream?.();
    this.unsubscribeStream = undefined;
    this.openDocs.clear();
    this.diagnostics.clear();
    this.servers = [];
    this.initialized = false;
  }

  getRootUri(): string {
    return this.rootUri;
  }

  pathToUri(relPath: string): string {
    const clean = normalizePath(relPath);
    if (!this.rootUri) return `inmemory://texstudio/${encodeUriPath(clean)}`;
    return `${this.rootUri}/${encodeUriPath(clean)}`;
  }

  uriToPath(uri: string): string | null {
    if (!uri) return null;
    if (this.rootUri && uri.startsWith(`${this.rootUri}/`)) {
      const rest = uri.slice(this.rootUri.length + 1);
      try {
        return decodeURIComponent(rest);
      } catch {
        return rest;
      }
    }
    if (uri.startsWith("inmemory://texstudio/")) {
      const rest = uri.slice("inmemory://texstudio/".length);
      try {
        return decodeURIComponent(rest);
      } catch {
        return rest;
      }
    }
    return null;
  }

  getServers(): LspServerStatus[] {
    return this.servers;
  }

  serversForLanguage(languageId: string): LspServerStatus[] {
    return this.servers.filter((server) => server.languages.includes(languageId));
  }

  hasReadyCapability(
    languageId: string,
    capability: keyof LspServerStatus["capabilities"],
  ): boolean {
    return this.servers.some(
      (server) =>
        server.state === "ready" &&
        server.languages.includes(languageId) &&
        Boolean(server.capabilities?.[capability]),
    );
  }

  getDiagnosticsForPath(path: string): LspDiagnosticsEntry[] {
    const normalized = normalizePath(path);
    const result: LspDiagnosticsEntry[] = [];
    for (const byPath of this.diagnostics.values()) {
      const entry = byPath.get(normalized);
      if (entry) result.push(entry);
    }
    return result;
  }

  getAllProblems(): LspProblem[] {
    const items: LspProblem[] = [];
    for (const [serverId, byPath] of this.diagnostics.entries()) {
      for (const entry of byPath.values()) {
        for (const diag of entry.diagnostics) {
          if (diag.severity !== 1 && diag.severity !== 2) continue;
          items.push({
            path: entry.path,
            line: diag.range.start.line + 1,
            column: diag.range.start.character + 1,
            endLine: diag.range.end.line + 1,
            endColumn: diag.range.end.character + 1,
            message: diag.message,
            severity: diag.severity === 1 ? "error" : "warning",
            source: diag.source,
            code: diag.code !== undefined ? String(diag.code) : undefined,
            serverId,
            uri: entry.uri,
          });
        }
      }
    }
    items.sort(
      (a, b) =>
        a.path.localeCompare(b.path) ||
        a.line - b.line ||
        a.column - b.column ||
        a.message.localeCompare(b.message),
    );
    return items;
  }

  subscribeServers(listener: (servers: LspServerStatus[]) => void): () => void {
    this.statusListeners.add(listener);
    listener(this.servers);
    return () => {
      this.statusListeners.delete(listener);
    };
  }

  subscribeDiagnostics(listener: (entry: LspDiagnosticsEntry) => void): () => void {
    this.diagnosticsListeners.add(listener);
    return () => {
      this.diagnosticsListeners.delete(listener);
    };
  }

  subscribeProblems(listener: (problems: LspProblem[]) => void): () => void {
    this.problemsListeners.add(listener);
    listener(this.getAllProblems());
    return () => {
      this.problemsListeners.delete(listener);
    };
  }

  subscribeLogs(listener: (entry: LspLogEntry) => void): () => void {
    this.logListeners.add(listener);
    return () => {
      this.logListeners.delete(listener);
    };
  }

  async didOpen(path: string, languageId: string, version: number, text: string): Promise<void> {
    const clean = normalizePath(path);
    if (!clean) return;
    await this.start();
    if (!this.initialized) return;
    this.openDocs.set(clean, { languageId, version });
    try {
      await getStudioHost().request({
        method: "lsp.didOpen",
        query: {},
        body: { path: clean, languageId, version, text },
      });
    } catch {
      // Ignore transient host errors.
    }
  }

  didChange(path: string, version: number, text: string, changes?: LspContentChange[]): void {
    const clean = normalizePath(path);
    const existing = this.openDocs.get(clean);
    if (!existing || !this.initialized) return;
    existing.version = version;
    void getStudioHost()
      .request({
        method: "lsp.didChange",
        query: {},
        body: { path: clean, version, text, ...(changes?.length ? { changes } : {}) },
      })
      .catch(() => {});
  }

  didSave(path: string, text?: string): void {
    const clean = normalizePath(path);
    if (!this.openDocs.has(clean) || !this.initialized) return;
    void getStudioHost()
      .request({
        method: "lsp.didSave",
        query: {},
        body: { path: clean, ...(text !== undefined ? { text } : {}) },
      })
      .catch(() => {});
  }

  didClose(path: string): void {
    const clean = normalizePath(path);
    if (!this.openDocs.delete(clean) || !this.initialized) return;
    void getStudioHost()
      .request({
        method: "lsp.didClose",
        query: {},
        body: { path: clean },
      })
      .catch(() => {});
  }

  async request<T>(body: Record<string, unknown>, signal?: AbortSignal): Promise<T | null> {
    if (!this.initialized) return null;
    try {
      return (await getStudioHost().request(
        { method: "lsp.request", query: {}, body },
        signal,
      )) as T;
    } catch {
      return null;
    }
  }

  async restart(serverId?: string): Promise<void> {
    if (!this.initialized) return;
    try {
      const result = (await getStudioHost().request({
        method: "lsp.restart",
        query: {},
        body: serverId ? { serverId } : {},
      })) as { servers?: LspServerStatus[] };
      if (result?.servers) {
        this.servers = result.servers;
        this.emitStatus();
      }
    } catch {
      // Ignore restart errors; status event carries failure details.
    }
  }

  private handleStreamEvent(event: LspStreamEvent): void {
    if (event.type === "status") {
      this.servers = (event.servers ?? []) as LspServerStatus[];
      this.emitStatus();
      return;
    }
    if (event.type === "diagnostics") {
      const entry: LspDiagnosticsEntry = {
        serverId: event.serverId,
        uri: event.uri,
        path: normalizePath(event.path),
        diagnostics: (event.diagnostics ?? []) as LspDiagnostic[],
      };
      this.storeDiagnostics(entry);
      for (const listener of this.diagnosticsListeners) listener(entry);
      this.emitProblems();
      return;
    }
    if (event.type === "log") {
      const entry: LspLogEntry = {
        serverId: event.serverId,
        level: event.level,
        message: event.message,
        timestamp: Date.now(),
      };
      for (const listener of this.logListeners) listener(entry);
    }
  }

  private storeDiagnostics(entry: LspDiagnosticsEntry): void {
    let byPath = this.diagnostics.get(entry.serverId);
    if (!byPath) {
      byPath = new Map();
      this.diagnostics.set(entry.serverId, byPath);
    }
    if (entry.diagnostics.length) {
      byPath.set(entry.path, entry);
    } else {
      byPath.delete(entry.path);
    }
  }

  private emitStatus(): void {
    for (const listener of this.statusListeners) listener(this.servers);
  }

  private emitProblems(): void {
    const problems = this.getAllProblems();
    for (const listener of this.problemsListeners) listener(problems);
  }
}

let activeClient: StudioLspClient | null = null;

export function getLspClient(): StudioLspClient {
  if (!activeClient) activeClient = new StudioLspClient();
  return activeClient;
}
