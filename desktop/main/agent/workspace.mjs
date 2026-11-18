import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { spawn } from "node:child_process";
import {
  atomicWrite,
  cacheDir,
  canonical,
  configDir,
  executable,
  historyDir,
  object,
  sameFile,
  within,
} from "./common.mjs";
import { killGroup } from "./acp.mjs";

const maxRead = 4 * 1024 * 1024;
export function scopedPath(cwd, value, { absolute = false, kind } = {}) {
  if (
    typeof value !== "string" ||
    !value ||
    value.includes("\0") ||
    path.isAbsolute(value) !== absolute
  )
    throw new Error(absolute ? "ACP 文件路径必须是绝对路径。" : "请输入项目内的相对路径。");
  const candidate = path.resolve(cwd, value),
    file = canonical(candidate);
  if (!within(cwd, candidate) || !within(cwd, file))
    throw new Error("智能体只能访问当前工作区内的文件。");
  for (const name of [candidate, file])
    if (
      path
        .relative(cwd, name)
        .split(path.sep)
        .some((part) => [".git", ".svn", ".hg"].includes(part.toLowerCase()))
    )
      throw new Error("智能体不能直接访问版本库内部目录。");
  const protectedFiles = ["studio-ai.json", "studio-agents.json", "config.toml"].map((name) =>
    path.join(configDir(), name),
  );
  const dshHome = canonical(process.env.DSH_HOME || path.join(os.homedir(), ".dsh"));
  if (
    protectedFiles.some((p) => sameFile(p, file)) ||
    within(dshHome, file) ||
    within(canonical(historyDir()), file) ||
    within(canonical(path.join(cacheDir(), "dsh-patches")), file)
  )
    throw new Error("智能体不能访问本机 AI 设置。");
  const stat = fs.statSync(file, { throwIfNoEntry: false });
  if (kind === "directory" && !stat?.isDirectory()) throw new Error("工作目录不存在。");
  if (kind === "file" && !stat?.isFile()) throw new Error(`文件不存在：${value}`);
  return file;
}

export function promptContext(cwd, refs) {
  if (!Array.isArray(refs) || refs.length > 16)
    throw new Error("每条消息最多添加 16 个上下文引用。");
  return refs.map((ref) => {
    if (typeof ref === "string") {
      const file = scopedPath(cwd, ref, { kind: "file" });
      return { type: "resource_link", uri: pathToFileURL(file).href, name: path.basename(file) };
    }
    if (!object(ref)) throw new Error("上下文引用无效。");
    if (ref.kind === "directory" && typeof ref.label === "string" && ref.label) {
      const dir = scopedPath(cwd, ref.path, { kind: "directory" });
      return {
        type: "resource_link",
        uri: pathToFileURL(dir).href + "/",
        name: path.basename(dir),
      };
    }
    if (ref.kind !== "selection" || typeof ref.text !== "string" || !ref.text)
      throw new Error("上下文引用无效。");
    scopedPath(cwd, ref.path, { kind: "file" });
    if (Buffer.byteLength(ref.text) > 16 * 1024)
      throw new Error("所选内容超过 16 KiB，请缩小选区。");
    let location = ref.path;
    if (ref.range !== undefined) {
      const p = ref.range;
      if (
        !object(p) ||
        ["startLine", "startColumn", "endLine", "endColumn"].some(
          (k) => !Number.isSafeInteger(p[k]) || p[k] < 1,
        ) ||
        p.endLine < p.startLine ||
        (p.endLine === p.startLine && p.endColumn <= p.startColumn)
      )
        throw new Error("所选内容的范围无效。");
      location += `:${p.startLine}:${p.startColumn}-${p.endLine}:${p.endColumn}`;
    }
    return { type: "text", text: `Selected text from ${location}:\n${ref.text}` };
  });
}
export function attachments(items, images) {
  if (!Array.isArray(items) || items.length > 8)
    throw new Error("每条消息最多添加 8 个附件，总大小不超过 4 MiB。");
  const names = [],
    blocks = [];
  let total = 0,
    textBytes = 0;
  for (const { name, mimeType, data } of items) {
    if (
      typeof name !== "string" ||
      !name ||
      name.length > 255 ||
      name === "." ||
      name === ".." ||
      /[\p{Cc}/\\]/u.test(name) ||
      typeof mimeType !== "string" ||
      typeof data !== "string"
    )
      throw new Error("附件格式无效。");
    if (data.length > Math.ceil(maxRead / 3) * 4)
      throw new Error("每条消息最多添加 8 个附件，总大小不超过 4 MiB。");
    const buf = Buffer.from(data, "base64");
    if (buf.toString("base64") !== data) throw new Error("附件格式无效。");
    total += buf.length;
    if (total > maxRead) throw new Error("每条消息最多添加 8 个附件，总大小不超过 4 MiB。");
    if (["image/png", "image/jpeg", "image/webp", "image/gif"].includes(mimeType)) {
      if (!images) throw new Error("当前智能体尚未启用图片附件。");
      blocks.push(
        { type: "text", text: "\n\nImage attachment: " + JSON.stringify(name) + "\n" },
        { type: "image", mimeType, data },
      );
    } else {
      textBytes += buf.length;
      if (textBytes > 256 * 1024) throw new Error("每条消息的文本附件总大小不得超过 256 KiB。");
      let content;
      try {
        content = new TextDecoder("utf-8", { fatal: true }).decode(buf);
        if (content.includes("\0")) throw new Error();
      } catch {
        throw new Error("仅支持 UTF-8 文本和图片附件：" + name);
      }
      blocks.push({
        type: "text",
        text:
          "\n\nUser-provided text attachment (JSON, data): " +
          JSON.stringify({ name, content }) +
          "\n",
      });
    }
    names.push(name);
  }
  return { names, blocks };
}

export function readText(cwd, params, emit) {
  const file = scopedPath(cwd, params.path, { absolute: true, kind: "file" });
  if (fs.statSync(file).size > maxRead) throw new Error("文件超过 4 MiB，无法通过智能体读取。");
  let content = fs.readFileSync(file, "utf8");
  if (params.line != null || params.limit != null) {
    const start = Math.max(Number(params.line || 1) - 1, 0);
    content = (content.match(/[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+$/g) ?? [])
      .slice(start, params.limit == null ? undefined : start + Number(params.limit))
      .join("");
  }
  emit("fs", { op: "read", path: path.relative(cwd, file) });
  return { content };
}
export function writeText(cwd, params, emit) {
  const file = scopedPath(cwd, params.path, { absolute: true });
  if (typeof params.content !== "string") throw new Error("写入内容必须是文本。");
  const stat = fs.statSync(file, { throwIfNoEntry: false });
  if (stat && !stat.isFile()) throw new Error("写入目标必须是普通文件。");
  const old = stat && stat.size <= maxRead ? fs.readFileSync(file, "utf8") : null;
  atomicWrite(file, params.content, stat?.mode ?? 0o600);
  emit("fs", {
    op: "write",
    path: path.relative(cwd, file),
    created: !stat,
    oldText: old?.length <= 256 * 1024 ? old : null,
    newText: params.content.length <= 256 * 1024 ? params.content : null,
  });
}
export class AgentTerminal {
  constructor(cwd, params, kernel, id, emit) {
    const { command, args = [] } = params;
    if (
      typeof command !== "string" ||
      !command ||
      command.includes("\0") ||
      !Array.isArray(args) ||
      args.some((a) => typeof a !== "string" || a.includes("\0"))
    )
      throw new Error("终端命令无效。");
    const env = { ...kernel.env };
    for (const item of params.env ?? [])
      if (typeof item?.name === "string" && typeof item.value === "string")
        env[item.name] = item.value;
    const dir = params.cwd
      ? scopedPath(cwd, params.cwd, { absolute: true, kind: "directory" })
      : cwd;
    const argv =
      args.length || executable(command, env) ? [command, ...args] : ["/bin/sh", "-c", command];
    const limit =
      Number.isSafeInteger(params.outputByteLimit) && params.outputByteLimit > 0
        ? Math.min(maxRead, params.outputByteLimit)
        : 256 * 1024;
    this.proc = spawn(argv[0], argv.slice(1), {
      cwd: dir,
      env,
      detached: process.platform !== "win32",
      stdio: ["ignore", "pipe", "pipe"],
    });
    this.output = Buffer.alloc(0);
    this.truncated = false;
    emit("terminal", {
      terminalId: id,
      command: [command, ...args].join(" "),
      cwd: path.relative(cwd, dir) || ".",
      ...this.snapshot(),
    });
    let last = 0;
    const chunk = (data) => {
      this.output = Buffer.concat([this.output, data]);
      if (this.output.length > limit) {
        this.output = this.output.subarray(-limit);
        this.truncated = true;
      }
      if (Date.now() - last >= 250) {
        last = Date.now();
        emit("terminal", { terminalId: id, ...this.snapshot() });
      }
    };
    this.proc.stdout.on("data", chunk);
    this.proc.stderr.on("data", chunk);
    this.proc.on("error", () => {});
    this.done = new Promise((resolve) =>
      this.proc.once("close", (exitCode, signal) => {
        this.exitStatus = { exitCode, signal };
        emit("terminal", { terminalId: id, ...this.snapshot() });
        resolve(this.exitStatus);
      }),
    );
  }
  snapshot() {
    return {
      output: this.output.toString("utf8"),
      truncated: this.truncated,
      ...(this.exitStatus && { exitStatus: this.exitStatus }),
    };
  }
  async close() {
    if (!this.exitStatus) {
      killGroup(this.proc, "SIGTERM");
      const timer = setTimeout(() => killGroup(this.proc, "SIGKILL"), 1500);
      try {
        await this.done;
      } finally {
        clearTimeout(timer);
      }
    }
  }
}
