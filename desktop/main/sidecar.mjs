import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { realpathSync } from "node:fs";
import { withPythonPath } from "./paths.mjs";
import { privatePaths } from "./private-paths.mjs";

const MAX_FRAME = 12 * 1024 * 1024;
const MAX_RESULT = 256 * 1024 * 1024;

function failure(message, code = "SIDECAR_UNAVAILABLE", status = 503) {
  return Object.assign(new Error(message), { code, status });
}

class Connection {
  constructor({ python, env, cwd, requestTimeoutMs }) {
    this.child = spawn(python, ["-I", "-u", "-m", "texsys.studio.sidecar"], {
      cwd,
      env,
      stdio: ["pipe", "pipe", "pipe"],
      windowsHide: true,
    });
    this.pending = new Map();
    this.seq = 0;
    this.requestTimeoutMs = requestTimeoutMs;
    this.stderr = "";
    this.child.stderr.setEncoding("utf8").on("data", (text) => {
      this.stderr = (this.stderr + text).slice(-4096);
    });
    this.child.stdin.on("error", (error) => this.fail(error));
    this.child.once("error", (error) => this.fail(error));
    this.exited = new Promise((resolve) =>
      this.child.once("close", (code, signal) => {
        const detail = this.stderr.trim();
        this.fail(
          failure(`Studio domain service exited (${signal ?? code}).${detail ? " " + detail : ""}`),
        );
        resolve();
      }),
    );
    let fragments = [],
      frameLength = 0;
    this.child.stdout.on("data", (buffer) => {
      if (this.error) return;
      try {
        let start = 0;
        while (start < buffer.length) {
          const newline = buffer.indexOf(10, start);
          const end = newline === -1 ? buffer.length : newline;
          frameLength += end - start;
          if (frameLength > MAX_FRAME) throw new Error("Oversized domain response frame.");
          fragments.push(buffer.subarray(start, end));
          if (newline === -1) break;
          this.receive(JSON.parse(Buffer.concat(fragments, frameLength).toString("utf8")));
          fragments = [];
          frameLength = 0;
          start = newline + 1;
        }
      } catch (error) {
        this.fail(failure(error.message, "PROTOCOL_ERROR"));
        this.child.kill("SIGKILL");
      }
    });
  }

  receive(packet) {
    if (packet?.jsonrpc !== "2.0") throw new Error("Invalid JSON-RPC response.");
    if (packet.method === "rpc.chunk") {
      const pending = this.pending.get(packet.params?.id);
      if (!pending || typeof packet.params.data !== "string")
        throw new Error("Unexpected domain response chunk.");
      const bytes = Buffer.from(packet.params.data, "base64");
      pending.length += bytes.length;
      if (pending.length > MAX_RESULT)
        throw new Error("Domain result exceeds the negotiated limit.");
      pending.chunks.push(bytes);
      return;
    }
    const pending = this.pending.get(packet.id);
    if (!pending) throw new Error("Unexpected domain response ID.");
    let result = packet.result;
    if (pending.chunks.length) {
      if (result?.$chunkBytes !== pending.length) throw new Error("Incomplete domain response.");
      result = JSON.parse(Buffer.concat(pending.chunks, pending.length).toString("utf8"));
    }
    clearTimeout(pending.timer);
    this.pending.delete(packet.id);
    if (packet.error) {
      const { message, data } = packet.error;
      pending.reject(failure(message, data?.code ?? "DOMAIN_ERROR", data?.status ?? 500));
    } else pending.resolve(result);
  }

  fail(error) {
    this.error ??=
      error instanceof Error && error.status ? error : failure(String(error.message ?? error));
    for (const pending of this.pending.values()) {
      clearTimeout(pending.timer);
      pending.reject(this.error);
    }
    this.pending.clear();
  }

  call(method, params = {}, timeoutMs = this.requestTimeoutMs) {
    if (this.error) return Promise.reject(this.error);
    const id = ++this.seq;
    const frame = JSON.stringify({ jsonrpc: "2.0", id, method, params }) + "\n";
    if (Buffer.byteLength(frame) > MAX_FRAME)
      return Promise.reject(failure("Domain request exceeds size limit.", "INVALID_INPUT", 413));
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.fail(failure("Studio domain service timed out.", "SIDECAR_TIMEOUT", 504));
        this.child.kill("SIGKILL");
      }, timeoutMs);
      this.pending.set(id, { resolve, reject, timer, chunks: [], length: 0 });
      this.child.stdin.write(frame);
    });
  }

  async initialize() {
    const info = await this.call("initialize", { protocolVersion: 1 }, 15000);
    if (info.protocolVersion !== 1 || !info.capabilities?.includes("workspaceContexts"))
      throw failure("Incompatible Studio domain protocol.", "INCOMPATIBLE_PROTOCOL");
    const health = await this.call("health", {}, 5000);
    if (health.status !== "ready") throw failure("Studio domain service is unavailable.");
  }

  async close() {
    if (!this.error) {
      try {
        await this.call("shutdown", {}, 10000);
      } catch {
        // A crashed or stalled domain service cannot acknowledge shutdown.
      }
    }
    this.child.stdin.end();
    const timer = setTimeout(() => this.child.kill("SIGKILL"), 1000);
    try {
      await this.exited;
    } finally {
      clearTimeout(timer);
    }
  }
}

function enqueue(entry, work) {
  const pending = entry.tail.then(work);
  entry.tail = pending.catch(() => {});
  return pending;
}

/** Workspace leases and requests are serialized per physical directory, independently across projects. */
export class SidecarPool {
  constructor({
    python,
    env = process.env,
    cwd,
    requestTimeoutMs = 120000,
    idlePollMs = 500,
  } = {}) {
    if (!python) throw new TypeError("A trusted texsys Python interpreter is required.");
    this.options = { python, env: withPythonPath(python, env), cwd, requestTimeoutMs };
    this.idlePollMs = idlePollMs;
    this.entries = new Map();
    this.closed = false;
    this.descriptions = new Set();
    this.privatePaths = privatePaths(env);
  }

  async discoverPlugins() {
    if (this.closed) throw failure("Studio domain pool is closed.");
    const connection = new Connection(this.options);
    const operation = (async () => {
      try {
        await connection.initialize();
        return await connection.call("plugins.describe");
      } finally {
        await connection.close();
      }
    })();
    this.descriptions.add(operation);
    try {
      return await operation;
    } finally {
      this.descriptions.delete(operation);
    }
  }

  acquire(root) {
    if (this.closed) throw failure("Studio domain pool is closed.");
    const key = realpathSync(root);
    let entry = this.entries.get(key);
    if (!entry) {
      entry = { root: key, refs: 0, tail: Promise.resolve() };
      this.entries.set(key, entry);
    }
    clearTimeout(entry.timer);
    ++entry.refs;
    let released = false;
    return {
      request: (method, params = {}, signal) => {
        const check = () => {
          if (released || this.closed)
            throw failure("Workspace was released.", "STALE_CONTEXT", 409);
          if (signal?.aborted) throw failure("Operation cancelled.", "CANCELLED", 499);
        };
        return enqueue(entry, async () => {
          check();
          const connection = await this.connect(entry);
          check();
          // An issued mutation must settle before releasing this project's queue.
          return connection.call(method, { ...params, contextId: entry.id });
        });
      },
      release: () => {
        if (released) return Promise.resolve();
        released = true;
        --entry.refs;
        return enqueue(entry, () => this.sweep(entry));
      },
    };
  }

  async connect(entry) {
    if (entry.connection && !entry.connection.error) return entry.connection;
    if (entry.connection) await entry.connection.close();
    const connection = (entry.connection = new Connection(this.options));
    entry.id = randomUUID();
    try {
      await connection.initialize();
      await connection.call("workspace.attach", {
        contextId: entry.id,
        root: entry.root,
        protectedFiles: this.privatePaths.files,
        protectedDirectories: this.privatePaths.trees,
      });
      return connection;
    } catch (error) {
      await connection.close();
      entry.connection = undefined;
      throw error;
    }
  }

  async sweep(entry) {
    if (entry.refs || this.closed || this.entries.get(entry.root) !== entry) return;
    const connection = entry.connection;
    if (connection && !connection.error) {
      try {
        const { busy } = await connection.call("workspace.busy", { contextId: entry.id });
        if (entry.refs) return;
        if (busy) {
          entry.timer = setTimeout(
            () => enqueue(entry, () => this.sweep(entry)).catch(() => {}),
            this.idlePollMs,
          );
          return;
        }
        await connection.call("workspace.release", { contextId: entry.id });
      } catch {
        // A failed peer has no reusable context. The next request will attach again.
      }
    }
    if (connection) await connection.close();
    entry.connection = undefined;
    if (!entry.refs) this.entries.delete(entry.root);
  }

  close() {
    if (this.closing) return this.closing;
    this.closed = true;
    const shutdown = Array.from(this.entries.values(), (entry) => {
      clearTimeout(entry.timer);
      return enqueue(entry, () => entry.connection?.close());
    });
    this.closing = Promise.allSettled([...shutdown, ...this.descriptions]).then(() =>
      this.entries.clear(),
    );
    return this.closing;
  }
}
