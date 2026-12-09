import fs from "node:fs";
import path from "node:path";
import { createHash } from "node:crypto";
import {
  cacheDir,
  canonical,
  checkMode,
  configDir,
  conflict,
  customPreset,
  historyDir,
  loadKernel,
  permissionFile,
  repoBoundary,
  within,
} from "./common.mjs";
import { Connection } from "./acp.mjs";
import { History, validId } from "./history.mjs";
import { loadDshProfile, resolveDshHome } from "./profile.mjs";
import { Session, initializeConnection, launchSpec } from "./session.mjs";

const liveOwners = new Map();
const elevated = new Set(["full", "custom", "auto"]);
function fingerprint(kernel) {
  const home = resolveDshHome(kernel.env);
  const files = [
    "settings.yaml",
    ".credentials.yaml",
    ".env",
    "profiles/acp/cordis.patch.yml",
    "profiles/desktop/cordis.patch.yml",
  ].map((name) => {
    try {
      return createHash("sha256")
        .update(fs.readFileSync(path.join(home, name)))
        .digest("hex");
    } catch {
      return "";
    }
  });
  return createHash("sha256")
    .update(JSON.stringify([kernel.executable, files, kernel.env]))
    .digest("hex");
}

export function createAgentService({ root, windowId, build, config, history, scratch }) {
  const workspace = root ? "project" : "empty";
  const cwd = canonical(root ?? scratch ?? path.join(cacheDir(), "agent-scratch"));
  const directory = canonical(history ?? historyDir()),
    configFile = canonical(config ?? path.join(configDir(), "studio-agents.json"));
  const sessions = new Map();
  let profileCache,
    standby = null,
    replenishTimer = null,
    warmMode = "agent",
    closed = false;
  const diagnostic = [];
  const historyStore = within(cwd, directory) ? null : new History(directory);
  if (!historyStore) diagnostic.push("会话历史目录不得位于项目目录内，本次不保存会话历史。");
  function warmSpec(kernel, profile, mode) {
    if (!kernel?.executable || !kernel.isDsh || !profile?.patches?.[mode]) return null;
    try {
      return launchSpec(kernel, profile, mode, cwd);
    } catch {
      return null;
    }
  }
  async function disposeStandby(target = standby) {
    if (!target) return;
    if (standby === target) standby = null;
    target.disposed = true;
    await target.conn.close();
  }
  function ensureWarm(kernel, profile, mode = warmMode) {
    if (closed || liveOwners.size >= 8) return;
    const spec = warmSpec(kernel, profile, mode);
    if (!spec) {
      void disposeStandby();
      return;
    }
    if (standby && !standby.disposed && !standby.conn.closed && standby.key === spec.key) return;
    void disposeStandby();
    if (workspace === "empty") fs.mkdirSync(cwd, { recursive: true, mode: 0o700 });
    const entry = { key: spec.key, mode, conn: null, ready: null, disposed: false };
    const conn = new Connection({
      kernel,
      args: spec.args,
      env: spec.env,
      cwd,
      onRequest: () => {
        throw new Error("智能体会话尚未建立。");
      },
      onNotification: () => {},
      onExit: (_code, source) => {
        if (standby === entry && source === conn) {
          standby = null;
          entry.disposed = true;
        }
      },
    });
    entry.conn = conn;
    standby = entry;
    conn.start();
    const ready = initializeConnection(conn);
    entry.ready = ready;
    void ready.catch(() => {
      if (standby === entry) {
        standby = null;
        entry.disposed = true;
        void conn.close();
      }
    });
  }
  function claimWarm(kernel, profile, mode) {
    const spec = warmSpec(kernel, profile, mode);
    if (!spec || !standby || standby.disposed || standby.conn.closed || standby.key !== spec.key)
      return null;
    const entry = standby;
    standby = null;
    return entry;
  }
  function scheduleWarm(mode) {
    clearTimeout(replenishTimer);
    if (closed || liveOwners.size >= 8) return;
    replenishTimer = setTimeout(() => {
      replenishTimer = null;
      void kernelInfo()
        .then(({ kernel, profile }) => ensureWarm(kernel, profile, mode))
        .catch(() => {});
    }, 1500);
    replenishTimer.unref?.();
  }
  const service = { cwd, workspace, history: historyStore, windowId, build, claimWarm };
  const owns = (entry) => entry?.cwd === cwd && entry?.workspace === workspace;
  function get(id) {
    const session = sessions.get(id);
    if (!session || !validId(id)) throw new Error("智能体会话不存在或已关闭。");
    return session;
  }
  async function kernelInfo() {
    const boundary = repoBoundary(cwd);
    if (within(boundary, configFile)) throw new Error("智能体配置必须保存在当前项目及其仓库之外。");
    const kernel = loadKernel(configFile);
    if (!kernel.executable || !kernel.isDsh) return { kernel, profile: {} };
    const signature = fingerprint(kernel);
    // Regenerate on configuration changes; never place patches (which may carry provider settings) in a project.
    const patchDir = canonical(path.join(cacheDir(), "dsh-patches", signature));
    if (within(boundary, patchDir) || within(boundary, canonical(resolveDshHome(kernel.env))))
      throw new Error("智能体配置必须保存在当前项目及其仓库之外。");
    if (profileCache?.signature !== signature) {
      profileCache = {
        signature,
        promise: loadDshProfile(kernel.executable, patchDir, kernel.env)
          .then((profile) => ({ profile }))
          .catch(() => ({ profile: {}, error: "读取 DeepSeek Harness 模型目录失败。" })),
      };
    }
    const { profile, error } = await profileCache.promise;
    if (error) kernel.diagnostics.push(error);
    return { kernel, profile };
  }
  function historyEntries() {
    return Object.values(historyStore?.entries() ?? {})
      .filter(owns)
      .sort((a, b) => b.updated_at - a.updated_at)
      .slice(0, 200)
      .map(({ id, title, mode, created_at, updated_at }) => ({
        id,
        title,
        mode,
        created_at,
        updated_at,
        live: sessions.has(id),
      }));
  }
  async function start(body, resume) {
    let record;
    if (resume) {
      if (!validId(body.session)) throw new Error("会话标识无效。");
      if (sessions.has(body.session))
        return body.mode ? get(body.session).setMode(body.mode) : get(body.session).summary();
      record = historyStore?.entries()[body.session];
      if (!owns(record)) throw new Error("历史会话不存在或不属于当前工作区。");
    }
    const { kernel, profile } = await kernelInfo();
    if (closed) throw new Error("智能体会话已关闭。");
    if (!resume && !kernel.executable) throw new Error(`未找到命令 ${kernel.command[0]}。`);
    if (resume && sessions.has(body.session)) return get(body.session).summary();
    if (resume && liveOwners.has(body.session)) throw conflict("该会话已在另一个窗口打开。");
    if (liveOwners.size >= 8) throw conflict("智能体会话数量已达上限，请先关闭不用的会话。");
    // A grant made to a container does not authorize host-wide file/terminal access.
    const legacy = record && record.permissionHost !== "desktop";
    const mode = checkMode(
      body.mode ?? (legacy && elevated.has(record.mode) ? "agent" : record?.mode),
    );
    const permissionMode =
      body.permissionMode ??
      (legacy && elevated.has(record.permissionMode) ? "agent" : record?.permissionMode);
    if (workspace === "empty") fs.mkdirSync(cwd, { recursive: true, mode: 0o700 });
    const session = new Session(service, kernel, profile, { record, mode, permissionMode });
    if (!resume) session.checkMode(mode);
    if (resume) session.preload(historyStore.events(session.id));
    liveOwners.set(session.id, service);
    sessions.set(session.id, session);
    const warm = claimWarm(kernel, profile, mode);
    warmMode = mode;
    session.starting = session.connect(resume, warm);
    scheduleWarm(mode);
    return session.summary();
  }
  async function closeSession(id) {
    const session = get(id);
    await session.close();
    sessions.delete(id);
    liveOwners.delete(id);
  }
  return {
    async request(method, query = {}, body = {}, signal) {
      if (closed) throw new Error("智能体会话已关闭。");
      switch (method) {
        case "agent.state": {
          const { kernel, profile } = await kernelInfo();
          let permissionConfigError = null;
          try {
            customPreset();
          } catch (error) {
            permissionConfigError = error.message;
          }
          try {
            ensureWarm(kernel, profile, query.mode ? checkMode(query.mode) : warmMode);
          } catch {
            ensureWarm(kernel, profile, warmMode);
          }
          const entries = historyEntries();
          return {
            workspace,
            root: cwd,
            kernel: {
              id: "deepseek-harness",
              name: "DeepSeek Harness",
              command: kernel.command.join(" "),
              source: kernel.source,
              available: Boolean(kernel.executable),
              reason: kernel.executable ? "" : `未找到命令 ${kernel.command[0]}。`,
              goalTool: profile.goalTool === true,
              permissionModes: ["auto", "full", "custom"].filter((m) => profile.patches?.[m]),
            },
            catalog: {
              configOptions: profile.configOptions ?? [],
              modelMeta: profile.modelMeta ?? {},
            },
            permissionConfigPath: permissionFile(),
            permissionConfigError,
            sessions: [...sessions.values()]
              .map((s) => s.summary())
              .sort((a, b) => b.created_at - a.created_at),
            history: entries,
            diagnostics: [
              ...kernel.diagnostics,
              ...diagnostic,
              ...(historyStore?.diagnostics ?? []),
            ],
          };
        }
        case "agent.create":
          return start(body, false);
        case "agent.resume":
          return start(body, true);
        case "agent.events":
          return get(query.session).events(
            Number(query.after ?? 0),
            Number(query.wait ?? 0),
            signal,
          );
        case "agent.mode":
          return get(body.session).setMode(body.mode);
        case "agent.prompt":
          return get(body.session).prompt(body);
        case "agent.cancel":
          get(body.session).cancel();
          return { ok: true };
        case "agent.permission":
          get(body.session).permission(body.key, body.option);
          return { ok: true };
        case "agent.config":
          await get(body.session).configure(body.config, body.value);
          return { ok: true };
        case "agent.close":
          await closeSession(body.session);
          return { closed: body.session };
        case "agent.deleteHistory": {
          const id = body.session;
          if (!validId(id)) throw new Error("会话标识无效。");
          if (sessions.has(id)) await closeSession(id);
          else if (!owns(historyStore?.entries()[id]))
            throw new Error("历史会话不存在或不属于当前工作区。");
          if (liveOwners.has(id)) throw conflict("该会话已在另一个窗口打开。");
          if (historyStore?.entries()[id]) historyStore.remove(id);
          return { deleted: id };
        }
        default:
          throw new Error("Unknown API route.");
      }
    },
    async close() {
      closed = true;
      clearTimeout(replenishTimer);
      replenishTimer = null;
      await Promise.all([disposeStandby(), ...[...sessions.keys()].map(closeSession)]);
    },
  };
}
