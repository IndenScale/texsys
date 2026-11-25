import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";

export type LspNotificationHandler = (method: string, params: unknown) => void;

/**
 * Lightweight, zero-dependency LSP 3.17 stdio JSON-RPC client using standard
 * `Content-Length` framing. Connects directly to `texsys lsp`.
 */
export class StdioLspClient {
  private proc: ChildProcessWithoutNullStreams | null = null;
  private buffer: Buffer = Buffer.alloc(0);
  private nextId = 1;
  private readonly pending = new Map<
    number,
    { resolve: (value: unknown) => void; reject: (error: Error) => void }
  >();
  private readonly notificationHandlers = new Set<LspNotificationHandler>();
  private disposed = false;

  constructor(
    private readonly command: string,
    private readonly args: string[],
    private readonly cwd: string,
    private readonly onStderr?: (text: string) => void,
  ) {}

  start(): void {
    if (this.proc || this.disposed) return;
    const child = spawn(this.command, this.args, {
      cwd: this.cwd,
      stdio: ["pipe", "pipe", "pipe"],
    });
    this.proc = child;
    child.stdout.on("data", (chunk: Buffer) => this.onData(chunk));
    child.stderr.on("data", (chunk: Buffer) => this.onStderr?.(chunk.toString("utf8")));
    child.on("exit", (code) => {
      this.proc = null;
      for (const entry of this.pending.values()) {
        entry.reject(new Error(`texsys lsp exited with code ${code ?? "unknown"}`));
      }
      this.pending.clear();
    });
  }

  onNotification(handler: LspNotificationHandler): () => void {
    this.notificationHandlers.add(handler);
    return () => this.notificationHandlers.delete(handler);
  }

  private writeFrame(payload: Record<string, unknown>): void {
    if (!this.proc || !this.proc.stdin.writable) {
      throw new Error("texsys lsp process is not running");
    }
    const body = Buffer.from(JSON.stringify(payload), "utf8");
    const header = Buffer.from(`Content-Length: ${body.length}\r\n\r\n`, "ascii");
    this.proc.stdin.write(Buffer.concat([header, body]));
  }

  request<T = unknown>(method: string, params?: unknown): Promise<T> {
    const id = this.nextId++;
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, {
        resolve: (value) => resolve(value as T),
        reject,
      });
      try {
        this.writeFrame({ jsonrpc: "2.0", id, method, params: params ?? {} });
      } catch (error) {
        this.pending.delete(id);
        reject(error instanceof Error ? error : new Error(String(error)));
      }
    });
  }

  notify(method: string, params?: unknown): void {
    if (!this.proc || !this.proc.stdin.writable) return;
    this.writeFrame({ jsonrpc: "2.0", method, params: params ?? {} });
  }

  private onData(chunk: Buffer): void {
    this.buffer = Buffer.concat([this.buffer, chunk]);
    while (true) {
      const sepIndex = this.buffer.indexOf("\r\n\r\n");
      if (sepIndex < 0) return;
      const headerText = this.buffer.subarray(0, sepIndex).toString("ascii");
      const match = /Content-Length:\s*(\d+)/i.exec(headerText);
      if (!match) {
        this.buffer = this.buffer.subarray(sepIndex + 4);
        continue;
      }
      const contentLength = Number(match[1]);
      const frameEnd = sepIndex + 4 + contentLength;
      if (this.buffer.length < frameEnd) return;
      const bodyBytes = this.buffer.subarray(sepIndex + 4, frameEnd);
      this.buffer = this.buffer.subarray(frameEnd);
      try {
        const message = JSON.parse(bodyBytes.toString("utf8")) as Record<string, unknown>;
        this.handleMessage(message);
      } catch {
        // Ignore malformed frame.
      }
    }
  }

  private handleMessage(message: Record<string, unknown>): void {
    if (typeof message.id === "number" && ("result" in message || "error" in message)) {
      const entry = this.pending.get(message.id);
      if (!entry) return;
      this.pending.delete(message.id);
      if (message.error && typeof message.error === "object") {
        const err = message.error as { message?: string };
        entry.reject(new Error(err.message ?? "LSP request failed"));
      } else {
        entry.resolve(message.result);
      }
      return;
    }
    if (typeof message.method === "string") {
      for (const handler of this.notificationHandlers) {
        handler(message.method, message.params);
      }
    }
  }

  async dispose(): Promise<void> {
    this.disposed = true;
    const proc = this.proc;
    if (!proc) return;
    try {
      await Promise.race([
        this.request("shutdown"),
        new Promise((resolve) => setTimeout(resolve, 600)),
      ]);
      this.notify("exit");
    } catch {
      // Best-effort graceful shutdown.
    }
    proc.kill();
    this.proc = null;
  }
}
