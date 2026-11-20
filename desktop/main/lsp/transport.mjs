import { spawn } from "node:child_process";

const HEADER_DELIMITER = Buffer.from("\r\n\r\n", "ascii");
const MAX_BUFFER_BYTES = 32 * 1024 * 1024;
const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;

/**
 * Standard LSP 3.17 JSON-RPC 2.0 transport over stdio using Content-Length framing.
 */
export class LspTransport {
  constructor(command, args = [], options = {}) {
    this.command = command;
    this.args = args;
    this.options = options;
    this.proc = null;
    this.nextId = 1;
    this.pending = new Map();
    this.buffer = Buffer.alloc(0);
    this.notificationHandlers = new Set();
    this.requestHandlers = new Set();
    this.exitHandlers = new Set();
    this.stderrHandlers = new Set();
    this.disposed = false;
  }

  start() {
    if (this.proc) return;
    const proc = spawn(this.command, this.args, {
      cwd: this.options.cwd,
      env: this.options.env ?? process.env,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
    });
    this.proc = proc;

    proc.stdout.on("data", (chunk) => {
      this.#onStdout(chunk);
    });

    proc.stderr.on("data", (chunk) => {
      const text = chunk.toString("utf8");
      for (const handler of this.stderrHandlers) {
        try {
          handler(text);
        } catch {
          // Ignore listener failures.
        }
      }
    });

    proc.on("error", (error) => {
      this.#rejectAll(error);
      this.#emitExit(null, error.message);
    });

    proc.on("exit", (code, signal) => {
      this.#rejectAll(
        new Error(`LSP server exited (code=${code ?? "null"}, signal=${signal ?? "null"}).`),
      );
      this.#emitExit(code, signal ? `signal ${signal}` : undefined);
    });
  }

  get pid() {
    return this.proc?.pid ?? null;
  }

  get alive() {
    return Boolean(this.proc && !this.disposed && this.proc.exitCode === null && !this.proc.killed);
  }

  onNotification(handler) {
    this.notificationHandlers.add(handler);
    return () => this.notificationHandlers.delete(handler);
  }

  onRequest(handler) {
    this.requestHandlers.add(handler);
    return () => this.requestHandlers.delete(handler);
  }

  onExit(handler) {
    this.exitHandlers.add(handler);
    return () => this.exitHandlers.delete(handler);
  }

  onStderr(handler) {
    this.stderrHandlers.add(handler);
    return () => this.stderrHandlers.delete(handler);
  }

  sendNotification(method, params) {
    if (!this.alive || !this.proc?.stdin?.writable) return false;
    const payload =
      params === undefined ? { jsonrpc: "2.0", method } : { jsonrpc: "2.0", method, params };
    return this.#writeMessage(payload);
  }

  sendRequest(method, params, { signal, timeoutMs = DEFAULT_REQUEST_TIMEOUT_MS } = {}) {
    if (!this.alive || !this.proc?.stdin?.writable) {
      return Promise.reject(new Error("LSP transport is not running."));
    }
    if (signal?.aborted) {
      return Promise.reject(new Error("LSP request aborted."));
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      const cleanup = () => {
        if (timer) clearTimeout(timer);
        if (signal && onAbort) signal.removeEventListener("abort", onAbort);
        this.pending.delete(id);
      };
      const timer =
        timeoutMs > 0
          ? setTimeout(() => {
              cleanup();
              this.sendNotification("$/cancelRequest", { id });
              reject(new Error(`LSP request "${method}" timed out after ${timeoutMs}ms.`));
            }, timeoutMs)
          : null;
      const onAbort = signal
        ? () => {
            cleanup();
            this.sendNotification("$/cancelRequest", { id });
            reject(new Error("LSP request aborted."));
          }
        : null;
      if (signal && onAbort) signal.addEventListener("abort", onAbort, { once: true });

      this.pending.set(id, {
        resolve: (result) => {
          cleanup();
          resolve(result);
        },
        reject: (error) => {
          cleanup();
          reject(error);
        },
      });

      const payload =
        params === undefined
          ? { jsonrpc: "2.0", id, method }
          : { jsonrpc: "2.0", id, method, params };
      if (!this.#writeMessage(payload)) {
        cleanup();
        reject(new Error("Failed to write LSP request to stdin."));
      }
    });
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.#rejectAll(new Error("LSP transport disposed."));
    const proc = this.proc;
    this.proc = null;
    if (!proc) return;
    try {
      proc.stdin?.end();
    } catch {
      // Ignore stdin close errors.
    }
    if (proc.exitCode === null && !proc.killed) {
      try {
        proc.kill("SIGTERM");
      } catch {
        // Ignore kill errors.
      }
      setTimeout(() => {
        if (proc.exitCode === null && !proc.killed) {
          try {
            proc.kill("SIGKILL");
          } catch {
            // Ignore kill errors.
          }
        }
      }, 1500).unref?.();
    }
  }

  #writeMessage(message) {
    try {
      const json = JSON.stringify(message);
      const length = Buffer.byteLength(json, "utf8");
      const frame = `Content-Length: ${length}\r\n\r\n${json}`;
      this.proc.stdin.write(frame, "utf8");
      return true;
    } catch {
      return false;
    }
  }

  #onStdout(chunk) {
    const incoming = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk);
    if (this.buffer.length + incoming.length > MAX_BUFFER_BYTES) {
      this.buffer = Buffer.alloc(0);
      this.#rejectAll(new Error("LSP message exceeded buffer limit."));
      return;
    }
    this.buffer = this.buffer.length ? Buffer.concat([this.buffer, incoming]) : incoming;

    while (true) {
      const headerEnd = this.buffer.indexOf(HEADER_DELIMITER);
      if (headerEnd === -1) return;
      const headerText = this.buffer.subarray(0, headerEnd).toString("ascii");
      let contentLength = -1;
      for (const line of headerText.split("\r\n")) {
        const match = /^content-length\s*:\s*(\d+)$/i.exec(line.trim());
        if (match) {
          contentLength = Number(match[1]);
          break;
        }
      }
      const bodyStart = headerEnd + HEADER_DELIMITER.length;
      if (!Number.isFinite(contentLength) || contentLength < 0) {
        // Malformed frame; drop up to delimiter and resync.
        this.buffer = this.buffer.subarray(bodyStart);
        continue;
      }
      if (this.buffer.length < bodyStart + contentLength) return;
      const bodyBytes = this.buffer.subarray(bodyStart, bodyStart + contentLength);
      this.buffer = this.buffer.subarray(bodyStart + contentLength);
      let message;
      try {
        message = JSON.parse(bodyBytes.toString("utf8"));
      } catch {
        continue;
      }
      this.#handleMessage(message);
    }
  }

  #handleMessage(message) {
    if (!message || typeof message !== "object") return;
    const hasId = Object.hasOwn(message, "id") && message.id !== null && message.id !== undefined;
    const hasMethod = typeof message.method === "string";

    if (hasId && !hasMethod) {
      const entry = this.pending.get(message.id);
      if (!entry) return;
      if (message.error) {
        const err = new Error(message.error.message || "LSP request failed.");
        err.code = message.error.code;
        err.data = message.error.data;
        entry.reject(err);
      } else {
        entry.resolve(message.result);
      }
      return;
    }

    if (hasId && hasMethod) {
      void this.#handleServerRequest(message);
      return;
    }

    if (hasMethod) {
      for (const handler of this.notificationHandlers) {
        try {
          handler(message.method, message.params);
        } catch {
          // Ignore handler errors.
        }
      }
    }
  }

  async #handleServerRequest(message) {
    let handled = false;
    let result = null;
    let error = null;
    for (const handler of this.requestHandlers) {
      try {
        const reply = await handler(message.method, message.params);
        if (reply !== undefined) {
          handled = true;
          result = reply;
          break;
        }
      } catch (err) {
        handled = true;
        error = { code: -32603, message: err instanceof Error ? err.message : String(err) };
        break;
      }
    }
    if (!this.alive || !this.proc?.stdin?.writable) return;
    if (error) {
      this.#writeMessage({ jsonrpc: "2.0", id: message.id, error });
    } else if (handled) {
      this.#writeMessage({ jsonrpc: "2.0", id: message.id, result });
    } else {
      this.#writeMessage({ jsonrpc: "2.0", id: message.id, result: null });
    }
  }

  #rejectAll(error) {
    for (const entry of this.pending.values()) entry.reject(error);
    this.pending.clear();
  }

  #emitExit(code, detail) {
    for (const handler of this.exitHandlers) {
      try {
        handler(code, detail);
      } catch {
        // Ignore handler errors.
      }
    }
  }
}
