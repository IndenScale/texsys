/**
 * Host-agnostic ViewBridge (JSON-RPC 2.0 over postMessage) for sharing
 * engineering views across Tex Studio, VS Code / Antigravity Custom Editor
 * Webviews, and MCP Apps without coupling UI components to a single host.
 */

export const VIEW_BRIDGE_PROTOCOL = 1;

export type ViewBridgeRequest = {
  jsonrpc: "2.0";
  id: number;
  method: string;
  params?: Record<string, unknown>;
};

export type ViewBridgeResponse = {
  jsonrpc: "2.0";
  id: number;
  result?: unknown;
  error?: { code: number; message: string; data?: unknown };
};

export type ViewBridgeNotification = {
  jsonrpc: "2.0";
  method: string;
  params?: Record<string, unknown>;
};

export type ViewBridgeMessage = ViewBridgeRequest | ViewBridgeResponse | ViewBridgeNotification;

export interface ViewTransport {
  postMessage(message: unknown): void;
  onMessage(handler: (message: unknown) => void): () => void;
}

export type ViewBridgeHandler = (
  method: string,
  params: Record<string, unknown>,
) => Promise<unknown> | unknown;

export function isViewBridgeMessage(value: unknown): value is ViewBridgeMessage {
  return (
    Boolean(value) &&
    typeof value === "object" &&
    (value as { jsonrpc?: unknown }).jsonrpc === "2.0"
  );
}

/**
 * Bidirectional JSON-RPC 2.0 endpoint over any postMessage-like transport
 * (VS Code acquireVsCodeApi, Electron MessagePort, iframe window.postMessage, or test double).
 */
export class ViewBridgeEndpoint {
  private nextId = 1;
  private readonly pending = new Map<
    number,
    { resolve: (value: unknown) => void; reject: (error: Error) => void }
  >();
  private readonly listeners = new Map<string, Set<(params: Record<string, unknown>) => void>>();
  private readonly unsubscribe: () => void;

  constructor(
    private readonly transport: ViewTransport,
    private readonly handler?: ViewBridgeHandler,
  ) {
    this.unsubscribe = transport.onMessage((raw) => {
      if (!isViewBridgeMessage(raw)) return;
      if ("id" in raw && ("result" in raw || "error" in raw)) {
        const entry = this.pending.get(raw.id);
        if (!entry) return;
        this.pending.delete(raw.id);
        if (raw.error) {
          entry.reject(new Error(`${raw.error.code}: ${raw.error.message}`));
        } else {
          entry.resolve(raw.result);
        }
        return;
      }
      if ("method" in raw && "id" in raw && typeof raw.id === "number") {
        void this.dispatchRequest(raw as ViewBridgeRequest);
        return;
      }
      if ("method" in raw) {
        const set = this.listeners.get(raw.method);
        if (set) {
          const params = raw.params ?? {};
          for (const fn of set) fn(params);
        }
      }
    });
  }

  private async dispatchRequest(req: ViewBridgeRequest): Promise<void> {
    if (!this.handler) {
      const err: { code: number; message: string } = {
        code: -32601,
        ["message"]: `Method not found: ${req.method}`,
      };
      this.transport.postMessage({
        jsonrpc: "2.0",
        id: req.id,
        error: err,
      } satisfies ViewBridgeResponse);
      return;
    }
    try {
      const result = await this.handler(req.method, req.params ?? {});
      this.transport.postMessage({
        jsonrpc: "2.0",
        id: req.id,
        result,
      } satisfies ViewBridgeResponse);
    } catch (error) {
      this.transport.postMessage({
        jsonrpc: "2.0",
        id: req.id,
        error: {
          code: -32603,
          message: error instanceof Error ? error.message : String(error),
        },
      } satisfies ViewBridgeResponse);
    }
  }

  request<T = unknown>(method: string, params?: Record<string, unknown>): Promise<T> {
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, {
        resolve: (value) => resolve(value as T),
        reject,
      });
      const payload: ViewBridgeRequest = {
        jsonrpc: "2.0",
        id,
        method,
        ...(params ? { params } : {}),
      };
      this.transport.postMessage(payload);
    });
  }

  notify(method: string, params?: Record<string, unknown>): void {
    const payload: ViewBridgeNotification = {
      jsonrpc: "2.0",
      method,
      ...(params ? { params } : {}),
    };
    this.transport.postMessage(payload);
  }

  onNotification(method: string, listener: (params: Record<string, unknown>) => void): () => void {
    let set = this.listeners.get(method);
    if (!set) {
      set = new Set();
      this.listeners.set(method, set);
    }
    set.add(listener);
    return () => {
      set?.delete(listener);
    };
  }

  dispose(): void {
    this.unsubscribe();
    for (const entry of this.pending.values()) {
      entry.reject(new Error("ViewBridge disposed"));
    }
    this.pending.clear();
    this.listeners.clear();
  }
}
