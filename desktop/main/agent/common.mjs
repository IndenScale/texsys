import fs from "node:fs";
import os from "node:os";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { randomUUID } from "node:crypto";
import { parse as parseToml } from "smol-toml";

export const uuid = () => randomUUID().replaceAll("-", "");
export const now = () => Date.now() / 1000;
export const object = (value) =>
  value !== null && typeof value === "object" && !Array.isArray(value);
export const conflict = (message) =>
  Object.assign(new Error(message), { status: 409, code: "CONFLICT" });
export const within = (root, file) => {
  const rel = path.relative(root, file);
  return rel !== ".." && !rel.startsWith(".." + path.sep) && !path.isAbsolute(rel);
};
export function canonical(file) {
  try {
    return fs.realpathSync.native(file);
  } catch (error) {
    if (error.code !== "ENOENT") throw error;
    // A dangling symlink could later redirect a write. Reject it.
    if (fs.lstatSync(file, { throwIfNoEntry: false })?.isSymbolicLink())
      throw new Error("不允许通过符号链接访问项目文件。", { cause: error });
    return path.join(canonical(path.dirname(file)), path.basename(file));
  }
}
export function xdg(variable, fallback) {
  return path.join(
    path.isAbsolute(process.env[variable] || "")
      ? process.env[variable]
      : path.join(os.homedir(), fallback),
    "texsys",
  );
}
// Inspect Git membership without reading repository-controlled configuration or executing tools.
export function repoBoundary(root) {
  let dir = root;
  while (true) {
    if (fs.existsSync(path.join(dir, ".git"))) return dir;
    const parent = path.dirname(dir);
    if (dir === parent) return root;
    dir = parent;
  }
}
export const configDir = () => xdg("XDG_CONFIG_HOME", ".config");
export const cacheDir = () => xdg("XDG_CACHE_HOME", ".cache");
export const stateDir = () => xdg("XDG_STATE_HOME", ".local/state");
export const historyDir = () => path.join(stateDir(), "agent-sessions");
export const permissionFile = () => path.join(configDir(), "config.toml");

export function sameFile(first, second) {
  if (canonical(first) === canonical(second)) return true;
  const a = fs.statSync(first, { throwIfNoEntry: false });
  const b = fs.statSync(second, { throwIfNoEntry: false });
  return Boolean(a && b && a.dev === b.dev && a.ino === b.ino);
}
export function atomicWrite(file, content, mode = 0o600) {
  fs.mkdirSync(path.dirname(file), { recursive: true, mode: 0o700 });
  const temporary = path.join(path.dirname(file), "." + uuid() + ".tmp");
  try {
    fs.writeFileSync(temporary, content, { flag: "wx", mode });
    fs.renameSync(temporary, file);
  } finally {
    fs.rmSync(temporary, { force: true });
  }
}
export function customPreset() {
  let doc;
  try {
    doc = parseToml(fs.readFileSync(permissionFile(), "utf8"));
  } catch (e) {
    throw new Error(
      e.code === "ENOENT"
        ? "请先在 config.toml 中配置自定义权限。"
        : "无法读取 config.toml 的自定义权限。",
      { cause: e },
    );
  }
  const { sandbox_mode: sandbox, approval_policy: approval } = doc.agent?.permissions ?? {};
  if (
    !["read-only", "workspace-write", "danger-full-access"].includes(sandbox) ||
    !["ask", "never"].includes(approval)
  )
    throw new Error("config.toml 的 [agent.permissions] 配置无效。");
  return { sandbox, preset: `texsys-custom-${sandbox}-${approval}` };
}
export function executable(program, env) {
  const paths = program.includes(path.sep)
    ? [program.replace(/^~\//, os.homedir() + "/")]
    : env.PATH.split(path.delimiter)
        .filter(path.isAbsolute)
        .map((dir) => path.join(dir, program));
  return paths.find((candidate) => {
    try {
      fs.accessSync(candidate, fs.constants.X_OK);
      return fs.statSync(candidate).isFile();
    } catch {
      return false;
    }
  });
}
function parseCommand(value) {
  if (typeof value !== "string") return value;
  const fields = [];
  let word = "",
    quote = "",
    started = false;
  for (let i = 0; i < value.length; i++) {
    const c = value[i];
    if (c === "\\" && quote !== "'") {
      const next = value[++i];
      if (next === undefined) throw new Error("命令转义无效。");
      word += quote === '"' && !['"', "\\", "$", "`", "\n"].includes(next) ? "\\" + next : next;
      started = true;
    } else if (quote) {
      if (quote === c) quote = "";
      else word += c;
    } else if (c === "'" || c === '"') {
      quote = c;
      started = true;
    } else if (/\s/.test(c)) {
      if (started) {
        fields.push(word);
        word = "";
        started = false;
      }
    } else {
      word += c;
      started = true;
    }
  }
  if (quote) throw new Error("命令引号不匹配。");
  if (started) fields.push(word);
  return fields;
}
export function managedRuntime() {
  const directory = fileURLToPath(new URL("../../agent-runtime/node_modules/", import.meta.url));
  try {
    const dsh = path.join(directory, "@deepseek-ai/dsh/lib/bin.js");
    const bundled = path.resolve(
      directory,
      "../bin",
      process.platform === "win32" ? "node.exe" : "node",
    );
    const node = fs.existsSync(bundled)
      ? bundled
      : fs.readFileSync(path.join(directory, ".studio-node"), "utf8").trim();
    if (!path.isAbsolute(node)) return;
    fs.accessSync(node, fs.constants.X_OK);
    fs.accessSync(dsh, fs.constants.R_OK);
    return { dsh, node };
  } catch {
    return;
  }
}
export function loadKernel(config = path.join(configDir(), "studio-agents.json")) {
  let configured = false;
  let command = ["dsh", "--profile", "acp"],
    extra = {},
    diagnostics = [];
  try {
    const data = JSON.parse(fs.readFileSync(config, "utf8"));
    if (!object(data) || !object(data.agents ?? {}))
      throw new Error("智能体配置需要 agents 对象。");
    const entry = data.agents?.["deepseek-harness"] ?? {};
    if (!object(entry)) throw new Error("deepseek-harness 的配置必须是对象。");
    const argv = parseCommand(entry.command ?? command);
    if (
      !Array.isArray(argv) ||
      !argv.length ||
      argv.length > 64 ||
      argv.some((item) => typeof item !== "string" || !item || item.includes("\0"))
    )
      throw new Error("deepseek-harness 的 command 必须是非空字符串数组。");
    if (
      !object(entry.env ?? {}) ||
      Object.entries(entry.env ?? {}).some(
        ([k, v]) => !k || /[=\0]/.test(k) || typeof v !== "string" || v.includes("\0"),
      )
    )
      throw new Error("deepseek-harness 的 env 必须是字符串映射。");
    configured = Object.hasOwn(entry, "command");
    command = argv;
    extra = entry.env ?? {};
  } catch (error) {
    if (error.code !== "ENOENT")
      diagnostics.push(
        "智能体配置无效：" + (error instanceof SyntaxError ? "JSON" : error.message),
      );
  }
  const env = {
    ...Object.fromEntries(
      Object.entries(process.env).filter(
        ([k]) => !k.startsWith("TEX_STUDIO_") && k !== "ELECTRON_RUN_AS_NODE",
      ),
    ),
    ...extra,
  };
  env.PATH = [
    ...new Set([
      ...(env.PATH || "/usr/bin:/bin").split(path.delimiter),
      path.join(os.homedir(), ".local/bin"),
      path.join(os.homedir(), ".bun/bin"),
    ]),
  ].join(path.delimiter);
  const managed = configured ? undefined : managedRuntime();
  if (managed) env.PATH = path.dirname(managed.node) + path.delimiter + env.PATH;
  return {
    command,
    env,
    config,
    executable: managed?.dsh ?? executable(command[0], env),
    node: managed?.node,
    source: configured ? "configured" : managed ? "managed" : "path",
    isDsh: path.basename(command[0]) === "dsh" && command.includes("--profile"),
    diagnostics,
  };
}
export function checkMode(value = "agent") {
  if (!["agent", "ask", "team", "auto", "full", "custom"].includes(value))
    throw new Error("未知的智能体模式。");
  return value;
}
