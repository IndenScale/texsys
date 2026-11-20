import { createHash } from "node:crypto";
import fs from "node:fs";
import { EventEmitter } from "node:events";
import { Connection } from "./acp.mjs";
import { checkMode, conflict, customPreset, now, uuid } from "./common.mjs";
import { persisted } from "./history.mjs";
import { AgentTerminal, attachments, promptContext, readText, writeText } from "./workspace.mjs";

const presets = {
  agent: "workspace-write",
  team: "workspace-write",
  ask: "read-only",
  auto: "auto",
  full: "danger-full-access",
};

export function launchSpec(kernel, profile, mode, cwd) {
  const baseArgs = kernel.command.slice(1);
  const args = [...baseArgs];
  const env = { ...kernel.env };
  let patchHash = "";
  if (kernel.isDsh) {
    const { sandbox, preset } =
      mode === "custom"
        ? customPreset()
        : {
            sandbox: mode === "auto" ? "workspace-write" : presets[mode],
            preset: presets[mode],
          };
    env.DSH_PERMISSION_MODE = sandbox;
    env.TEXSYS_SESSION_PERMISSION = preset;
    const patchFile = profile.patches[mode];
    args.push("--patch", patchFile);
    try {
      patchHash = createHash("sha256").update(fs.readFileSync(patchFile)).digest("hex");
    } catch {
      patchHash = patchFile ?? "";
    }
  }
  const key = JSON.stringify([
    kernel.executable,
    kernel.node ?? "",
    baseArgs,
    patchHash,
    env.DSH_PERMISSION_MODE ?? "",
    env.TEXSYS_SESSION_PERMISSION ?? "",
    cwd,
  ]);
  return { args, env, key };
}

export async function initializeConnection(conn) {
  const init = await conn.request(
    "initialize",
    {
      protocolVersion: 1,
      clientCapabilities: { fs: { readTextFile: true, writeTextFile: true }, terminal: true },
      clientInfo: { name: "tex-studio", title: "Tex Studio", version: "0.1" },
    },
    90000,
  );
  if (init?.protocolVersion !== 1)
    throw new Error(`DeepSeek Harness 使用不兼容的 ACP 协议版本 ${init?.protocolVersion}。`);
  return init;
}

export class Session {
  constructor(service, kernel, profile, { record, mode, permissionMode }) {
    this.service = service;
    this.kernel = kernel;
    this.profile = profile;
    this.cwd = service.cwd;
    this.workspace = service.workspace;
    this.id = record?.id ?? uuid();
    this.created_at = record?.created_at ?? now();
    this.updated_at = record?.updated_at ?? this.created_at;
    this.title = record?.title ?? "";
    this.mode = checkMode(mode ?? record?.mode);
    this.resumed = Boolean(record);
    this.permissionMode =
      this.mode === "ask" ? checkMode(permissionMode ?? record?.permissionMode) : this.mode;
    if (this.permissionMode === "ask") this.permissionMode = "agent";
    this.acp = record?.acp_session;
    this.recorded = Boolean(record);
    this.state = "starting";
    this.error = "";
    this.capabilities = {};
    this.info = {};
    this.log = [];
    this.seq = 0;
    this.changed = new EventEmitter();
    this.pendingHistory = [];
    this.goalActive = false;
    this.goalCalls = new Set();
    this.permissions = new Map();
    this.terminals = new Map();
    this.nextTerminal = 0;
    this.closed = false;
  }
  checkMode(mode) {
    checkMode(mode);
    if (
      this.kernel.isDsh ? !this.profile.patches?.[mode] : ["auto", "full", "custom"].includes(mode)
    )
      throw new Error("当前智能体不支持此权限。");
  }
  record() {
    this.service.history?.set({
      id: this.id,
      title: this.title,
      mode: this.mode,
      permissionMode: this.permissionMode,
      workspace: this.workspace,
      cwd: this.cwd,
      created_at: this.created_at,
      updated_at: this.updated_at,
      acp_session: this.acp,
      permissionHost: "desktop",
    });
    this.recorded = true;
    for (const event of this.pendingHistory) this.service.history?.append(this.id, event);
    this.pendingHistory = [];
  }
  push(event) {
    this.log.push({ ...event, seq: ++this.seq });
    if (this.log.length > 20000) this.log.splice(0, this.log.length - 20000);
    this.changed.emit("event");
  }
  emit = (type, fields = {}) => {
    const event = { type, ...fields };
    this.push(event);
    if (
      !persisted.has(type) ||
      (type === "terminal" && !("command" in fields) && !("exitStatus" in fields))
    )
      return;
    if (this.recorded) this.service.history?.append(this.id, event);
    else this.pendingHistory.push(event);
  };
  preload(events) {
    const resolved = new Set(
      events.filter((e) => e.type === "permission_resolved").map((e) => e.key),
    );
    const replay = events.filter((e) => e.type !== "permission" || resolved.has(e.key));
    for (const event of replay) this.push(event);
    this.emit("history", { count: replay.length });
  }
  status(state, error = "") {
    this.state = state;
    this.error = error;
    this.emit("state", { state, error });
  }
  summary() {
    return {
      id: this.id,
      title: this.title,
      workspace: this.workspace,
      mode: this.mode,
      state: this.state,
      error: this.error,
      created_at: this.created_at,
      updated_at: this.updated_at,
      seq: this.seq,
      cwd: this.cwd,
      stderr: this.conn?.stderr.slice(-12).join("\n") ?? "",
      kernel: { name: this.info.title || "DeepSeek Harness", version: this.info.version ?? "" },
      resumed: this.resumed,
      goalActive: this.goalActive,
      ...(this.mode === "ask" && { permissionMode: this.permissionMode }),
    };
  }
  async events(after, wait, signal) {
    if (!Number.isSafeInteger(after) || after < 0 || !Number.isFinite(wait))
      throw new Error("事件序号无效。");
    if (wait > 0 && this.seq <= after && !this.closed && !signal?.aborted)
      await new Promise((resolve) => {
        const done = () => {
          clearTimeout(timer);
          this.changed.off("event", done);
          signal?.removeEventListener("abort", done);
          resolve();
        };
        const timer = setTimeout(done, Math.min(wait, 25) * 1000);
        this.changed.once("event", done);
        signal?.addEventListener("abort", done, { once: true });
      });
    signal?.throwIfAborted();
    const reset = after + 1 < (this.log[0]?.seq ?? 1);
    return {
      session: this.summary(),
      events: reset ? [...this.log] : this.log.filter((e) => e.seq > after),
      seq: this.seq,
      reset,
    };
  }
  async connect(resume, warm = null) {
    if (this.closed) return;
    let conn;
    try {
      this.checkMode(this.mode);
      if (!this.kernel.executable) throw new Error(`未找到智能体命令 ${this.kernel.command[0]}。`);
      const { args, env } = launchSpec(this.kernel, this.profile, this.mode, this.cwd);
      const attachHandlers = (target) => {
        target.onRequest = (method, params) => {
          if (this.closed || this.conn !== target || params.sessionId !== this.acp)
            throw new Error("智能体会话不存在或已关闭。");
          return this.clientRequest(method, params);
        };
        target.onNotification = (method, params) => {
          if (
            !this.closed &&
            this.conn === target &&
            method === "session/update" &&
            params.sessionId === this.acp &&
            params.update
          ) {
            this.observeGoal(params.update);
            this.emit("update", { update: params.update });
          }
        };
        target.onExit = (code, source) => {
          if (this.closed || source !== this.conn) return;
          this.cancelPermissions();
          this.goalActive = false;
          this.goalCalls.clear();
          void this.closeTerminals();
          if (this.state !== "error")
            this.status("exited", `DeepSeek Harness 进程已退出（退出码 ${code}）。`);
        };
      };

      let init = null;
      if (warm && !warm.conn.closed) {
        conn = this.conn = warm.conn;
        attachHandlers(conn);
        try {
          init = await warm.ready;
        } catch {
          init = null;
        }
        if (this.closed || this.conn !== conn) return;
        if (!init || conn.closed) {
          await conn.close();
          conn = this.conn = null;
          init = null;
        }
      }

      if (!conn) {
        conn = this.conn = new Connection({
          kernel: this.kernel,
          args,
          env,
          cwd: this.cwd,
          onRequest: () => {
            throw new Error("智能体会话不存在或已关闭。");
          },
          onNotification: () => {},
          onExit: () => {},
        });
        attachHandlers(conn);
        conn.start();
        init = await initializeConnection(conn);
      }
      this.info = init.agentInfo ?? {};
      this.capabilities = init.agentCapabilities ?? {};
      this.emit("initialized", { agent: this.info, capabilities: this.capabilities });
      if (resume && !this.capabilities.sessionCapabilities?.resume)
        throw new Error("当前版本不支持 session/resume。");
      if (resume && !this.acp) throw new Error("历史记录缺少 DeepSeek Harness 会话标识。");
      const result = await conn.request(
        resume ? "session/resume" : "session/new",
        { cwd: this.cwd, mcpServers: [], ...(resume && { sessionId: this.acp }) },
        120000,
      );
      if (!resume) this.acp = result?.sessionId;
      if (typeof this.acp !== "string" || !this.acp)
        throw new Error("DeepSeek Harness 没有返回会话标识。");
      if (this.kernel.isDsh) {
        const [used, size] = await conn.confirm(this.acp, env.TEXSYS_SESSION_PERMISSION);
        if (Number(size) > 0)
          this.emit("update", {
            update: { sessionUpdate: "usage_update", used: Number(used), size: Number(size) },
          });
      }
      if (this.closed || this.conn !== conn) return;
      if (!resume || result?.configOptions?.length)
        this.emit("configured", { configOptions: result?.configOptions ?? [] });
      this.status("ready");
    } catch (error) {
      if (!this.closed && (!conn || this.conn === conn))
        this.status(
          "error",
          (resume ? "无法在 DeepSeek Harness 中恢复该会话：" : "") + error.message,
        );
      await conn?.close();
    }
  }
  observeGoal(update) {
    const id = update.toolCallId;
    if (typeof id !== "string") return;
    if (
      update.sessionUpdate === "tool_call" &&
      ["create_goal", "get_goal", "update_goal"].includes(update.title)
    ) {
      this.goalCalls.add(id);
      return;
    }
    if (
      update.sessionUpdate !== "tool_call_update" ||
      !this.goalCalls.has(id) ||
      !["completed", "failed"].includes(update.status)
    )
      return;
    this.goalCalls.delete(id);
    if (update.status === "failed") return;
    for (const item of update.content ?? [])
      if (item.type === "content" && item.content?.type === "text") {
        try {
          const v = JSON.parse(item.content.text);
          if ("goal" in v) {
            this.goalActive = v.goal?.phase === "active" && v.activation === "armed";
            break;
          }
        } catch {
          continue;
        }
      }
  }
  async clientRequest(method, p) {
    if (this.mode === "ask" && ["fs/write_text_file", "terminal/create"].includes(method))
      throw Object.assign(new Error("只读会话不能修改文件或运行命令。"), { code: -32601 });
    switch (method) {
      case "fs/read_text_file":
        return readText(this.cwd, p, this.emit);
      case "fs/write_text_file":
        return writeText(this.cwd, p, this.emit);
      case "session/request_permission": {
        const options = (p.options ?? []).filter((v) => typeof v?.optionId === "string"),
          key = uuid();
        return new Promise((resolve) => {
          this.permissions.set(key, { options, resolve });
          this.emit("permission", { key, toolCall: p.toolCall ?? {}, options });
        });
      }
      case "terminal/create": {
        const id = "term-" + ++this.nextTerminal;
        this.terminals.set(id, new AgentTerminal(this.cwd, p, this.kernel, id, this.emit));
        return { terminalId: id };
      }
      case "terminal/output":
      case "terminal/wait_for_exit":
      case "terminal/kill":
      case "terminal/release": {
        const term = this.terminals.get(p.terminalId);
        if (!term) throw new Error("终端不存在或已释放。");
        if (method === "terminal/output") return term.snapshot();
        if (method === "terminal/wait_for_exit") return term.done;
        await term.close();
        if (method === "terminal/release") this.terminals.delete(p.terminalId);
        return null;
      }
      default:
        throw Object.assign(new Error(`Tex Studio 不支持 ${method}。`), { code: -32601 });
    }
  }
  permission(key, option) {
    const p = this.permissions.get(key);
    if (!p) throw conflict("该授权请求已处理或已失效。");
    if (option != null && !p.options.some((o) => o.optionId === option))
      throw new Error("授权选项无效。");
    this.permissions.delete(key);
    p.resolve({
      outcome:
        option == null ? { outcome: "cancelled" } : { outcome: "selected", optionId: option },
    });
    this.emit("permission_resolved", { key, optionId: option ?? null });
  }
  cancelPermissions() {
    for (const key of this.permissions.keys()) this.permission(key, null);
  }
  cancel() {
    if (this.state !== "prompting" && !this.goalActive) return;
    this.conn.write({ method: "session/cancel", params: { sessionId: this.acp } });
    if (this.goalActive) {
      this.goalActive = false;
      this.goalCalls.clear();
      this.emit("goal_stopped");
    }
    this.cancelPermissions();
  }
  prompt({ text, context = [], attachments: files = [] }) {
    if (typeof text !== "string" || !text.trim() || text.length > 64 * 1024)
      throw new Error("消息不能为空且不超过 64 KiB。");
    if (this.closed || this.state !== "ready" || this.goalActive)
      throw conflict("智能体尚未就绪或正在处理上一条消息。");
    const match = /^\/(plan|grill-me|goal)(?:\s+([\s\S]*))?$/i.exec(text.trim());
    let instruction = text,
      planning = false;
    if (match) {
      const name = match[1].toLowerCase(),
        args = match[2]?.trim();
      if (!args) throw new Error("请在命令后写明要讨论的任务。");
      planning = name !== "goal";
      if (planning && this.mode !== "ask") throw conflict("请先切换到只读权限。");
      if (!planning && (this.mode === "ask" || !this.profile.goalTool))
        throw conflict("当前权限或智能体不支持持续目标。");
      const prompts = {
        plan: "请仅为以下任务制定方案。先检查相关工程资料，说明影响范围、实施步骤和验收条件。不要实施。",
        "grill-me":
          "请通过追问与我澄清以下任务。先检查能从工程中确认的事实，再问最重要的未决问题。不要实施。",
        goal: "The user explicitly requests a persistent DSH goal. Use the native create_goal tool before doing the work. If a goal already exists, read it with get_goal and follow the user's intent; do not silently replace an unrelated goal. Verify the objective before marking it complete. If no goal tool is available or setting it fails, report that and stop.",
      };
      instruction = prompts[name] + "\n\n" + args;
    }
    const { names, blocks } = attachments(
      files,
      this.capabilities.promptCapabilities?.image === true,
    );
    const content = [
      { type: "text", text: instruction },
      ...promptContext(this.cwd, context),
      ...blocks,
    ];
    this.title ||= text.trim().replace(/\s+/g, " ").slice(0, 80);
    this.updated_at = now();
    this.record();
    this.emit("user", { text, context, ...(names.length > 0 && { attachments: names }) });
    this.status("prompting");
    const conn = this.conn;
    void conn
      .request("session/prompt", { sessionId: this.acp, prompt: content })
      .then(
        (res) => this.emit("turn_end", { stopReason: res?.stopReason ?? "end_turn" }),
        (err) => this.emit("turn_end", { stopReason: "error", error: err.message }),
      )
      .finally(async () => {
        if (this.closed || this.conn !== conn) return;
        this.updated_at = now();
        this.record();
        if (conn.closed) return;
        if (!planning) {
          this.status("ready");
          return;
        }
        try {
          await this.setMode(this.permissionMode, true);
        } catch (error) {
          this.status("error", error.message);
          await conn.close();
        }
      });
    return this.summary();
  }
  async configure(id, value) {
    if (!this.acp || !["ready", "prompting"].includes(this.state))
      throw conflict("智能体会话尚未建立。");
    const result = await this.conn.request(
      "session/set_config_option",
      { sessionId: this.acp, configId: id, value },
      60000,
    );
    if (Array.isArray(result?.configOptions))
      this.emit("configured", { configOptions: result.configOptions });
  }
  async setMode(mode, afterPlan = false) {
    this.checkMode(mode);
    if (this.state === "starting" && this.starting)
      await Promise.race([
        this.starting,
        new Promise((resolve) => {
          const t = setTimeout(resolve, 10000);
          t.unref();
        }),
      ]);
    if (this.closed || this.state === "starting")
      throw conflict("智能体正在启动，请稍后切换模式。");
    if ((this.state === "prompting" && !afterPlan) || this.goalActive)
      throw conflict("智能体正在处理消息，请先等待完成或停止。");
    if (mode === this.mode) {
      if (afterPlan) this.status("ready");
      return this.summary();
    }
    const restart = this.kernel.isDsh && ["ready", "prompting"].includes(this.state);
    if (restart && !this.capabilities.sessionCapabilities?.resume)
      throw conflict("当前 DeepSeek Harness 不支持保留会话并切换权限，请新建会话。");
    if (mode === "custom") customPreset();
    this.mode = mode;
    if (mode !== "ask") this.permissionMode = mode;
    if (this.recorded) this.record();
    this.emit("mode", { mode });
    if (restart) {
      const old = this.conn;
      this.conn = null;
      this.status("starting");
      this.starting = (async () => {
        await this.stopConnection(old);
        if (!this.closed) {
          const warm = this.service.claimWarm?.(this.kernel, this.profile, this.mode) ?? null;
          await this.connect(true, warm);
        }
      })();
    } else if (afterPlan) this.status("ready");
    return this.summary();
  }
  async stopConnection(conn) {
    if (!conn) return;
    if (this.acp && this.capabilities.sessionCapabilities?.close && !conn.closed)
      await conn.request("session/close", { sessionId: this.acp }, 3000).catch(() => {});
    await conn.close();
  }
  async closeTerminals() {
    const terms = [...this.terminals.values()];
    this.terminals.clear();
    await Promise.all(terms.map((term) => term.close()));
  }
  async close() {
    if (this.closed) return;
    this.closed = true;
    this.cancelPermissions();
    this.status("closed");
    await Promise.all([this.closeTerminals(), this.stopConnection(this.conn), this.starting]);
  }
}
