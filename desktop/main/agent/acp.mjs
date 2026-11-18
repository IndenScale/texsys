import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { EventEmitter } from "node:events";
import { setTimeout as delay } from "node:timers/promises";

export function killGroup(processHandle, signal) {
  if (!processHandle?.pid) return;
  try {
    if (process.platform === "win32") processHandle.kill(signal);
    else process.kill(-processHandle.pid, signal);
  } catch (error) {
    if (error.code !== "ESRCH") throw error;
  }
}

export class Connection {
  constructor({ kernel, cwd, args, env, onRequest, onNotification, onExit }) {
    Object.assign(this, { kernel, cwd, args, env, onRequest, onNotification, onExit });
    this.pending = new Map();
    this.facts = new Map();
    this.events = new EventEmitter();
    this.seq = 0;
    this.stderr = [];
    this.closed = false;
  }
  start() {
    const args = this.kernel.node ? [this.kernel.executable, ...this.args] : this.args;
    this.proc = spawn(this.kernel.node ?? this.kernel.executable, args, {
      cwd: this.cwd,
      env: this.env,
      stdio: ["pipe", "pipe", "pipe"],
      detached: process.platform !== "win32",
    });
    this.done = new Promise((resolve) => {
      const close = (code) => {
        if (this.closed) return;
        this.closed = true;
        for (const waiter of this.pending.values()) waiter.reject(new Error("智能体进程已退出。"));
        this.pending.clear();
        this.events.emit("exit");
        this.onExit(code, this);
        resolve();
      };
      this.proc.once("error", () => close(-1));
      this.proc.once("close", close);
    });
    this.proc.stdin.on("error", () => {});
    const output = createInterface({ input: this.proc.stdout, crlfDelay: Infinity });
    output.on("line", (line) => {
      let msg;
      try {
        msg = JSON.parse(line);
      } catch {
        return;
      }
      if (!msg || typeof msg !== "object") return;
      if (typeof msg.method === "string") {
        if (msg.id === undefined) this.onNotification(msg.method, msg.params ?? {});
        else
          Promise.resolve()
            .then(() => this.onRequest(msg.method, msg.params ?? {}))
            .then(
              (result) => this.write({ id: msg.id, result: result ?? null }),
              (error) =>
                this.write({
                  id: msg.id,
                  error: {
                    code: Number.isInteger(error.code) ? error.code : -32602,
                    message: error.message,
                  },
                }),
            );
      } else {
        const waiter = this.pending.get(msg.id);
        if (!waiter) return;
        this.pending.delete(msg.id);
        if (msg.error)
          waiter.reject(
            Object.assign(new Error(msg.error.message || "智能体请求失败。"), {
              code: msg.error.code,
            }),
          );
        else waiter.resolve(msg.result);
      }
    });
    const errors = createInterface({ input: this.proc.stderr, crlfDelay: Infinity });
    errors.on("line", (line) => {
      const match = /^texsys-permission-ready (\S+) (\S+)(?: (\d+) (\d+))?$/.exec(line);
      if (match) {
        this.facts.set(match[1] + " " + match[2], match.slice(3));
        this.events.emit("permission");
      } else if (line && !/^\s+at\s/.test(line)) {
        let diagnostic = line;
        for (const [name, value] of Object.entries(this.env)) {
          if (/(?:KEY|TOKEN|PASSWORD|SECRET)/i.test(name) && value && value.length >= 6)
            diagnostic = diagnostic.replaceAll(value, "[redacted]");
        }
        this.stderr.push(diagnostic.slice(0, 2000));
        if (this.stderr.length > 80) this.stderr.shift();
      }
    });
  }
  write(msg) {
    if (!this.closed && this.proc?.stdin.writable)
      this.proc.stdin.write(JSON.stringify({ jsonrpc: "2.0", ...msg }) + "\n");
  }
  request(method, params, timeout = 0) {
    if (this.closed || !this.proc) return Promise.reject(new Error("智能体进程已退出。"));
    const id = ++this.seq;
    let timer;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      if (timeout)
        timer = setTimeout(
          () => reject(new Error(`智能体在 ${timeout / 1000} 秒内没有响应 ${method}。`)),
          timeout,
        );
      this.write({ id, method, params });
    }).finally(() => {
      clearTimeout(timer);
      this.pending.delete(id);
    });
  }
  async confirm(id, preset) {
    const key = id + " " + preset;
    if (!this.facts.has(key))
      await new Promise((resolve) => {
        const finish = () => {
          clearTimeout(timer);
          this.events.off("permission", check);
          this.events.off("exit", finish);
          resolve();
        };
        const check = () => {
          if (this.facts.has(key)) finish();
        };
        const timer = setTimeout(finish, 3000);
        this.events.on("permission", check);
        this.events.once("exit", finish);
      });
    if (!this.facts.has(key)) throw new Error("DeepSeek Harness 未确认会话权限。");
    return this.facts.get(key);
  }
  async close() {
    if (!this.proc || this.closed) return;
    this.proc.stdin.end();
    await Promise.race([this.done, delay(1500, undefined, { ref: false })]);
    if (this.closed) return;
    killGroup(this.proc, "SIGTERM");
    await Promise.race([this.done, delay(2000, undefined, { ref: false })]);
    if (!this.closed) {
      killGroup(this.proc, "SIGKILL");
      await this.done;
    }
  }
}
