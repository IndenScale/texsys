import fs from "node:fs/promises";
import { constants } from "node:fs";
import path from "node:path";
import { privatePaths } from "./private-paths.mjs";
import { createHash, randomUUID } from "node:crypto";
import { pathToFileURL } from "node:url";
import { assets } from "./paths.mjs";

const { compileExcludes } = await import(
  pathToFileURL(path.join(assets, "file-visibility.mjs")).href
);

export const MAX_TEXT = 50 * 1024 * 1024;
const LIST_CONCURRENCY = 24;
const STAT_BATCH = 32;
const BOM = Buffer.from([0xef, 0xbb, 0xbf]);
const vcs = new Set([".git", ".hg", ".svn"]);
const privateBuild = new Set(["runs", "studio", "dependencies"]);
const contentTypes = {
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".drawio": "application/xml",
  ".csv": "text/csv",
  ".mo": "text/plain",
  ".txt": "text/plain",
  ".log": "text/plain",
};

export const sha = (content) => createHash("sha256").update(content).digest("hex");
export const conflict = (message) =>
  Object.assign(new Error(message), { code: "CONFLICT", status: 409 });
export function inside(root, file) {
  const relative = path.relative(root, file);
  return relative !== ".." && !relative.startsWith(".." + path.sep) && !path.isAbsolute(relative);
}

function privateOutput(ctx, file) {
  if (!ctx.build) return false;
  const output = path.resolve(ctx.root, ctx.build);
  if (!inside(output, file) || output === file) return false;
  const parts = path.relative(output, file).split(path.sep);
  return privateBuild.has(parts[0].toLowerCase()) || parts.some((name) => name.startsWith("."));
}

async function personalFiles() {
  const { files, trees } = privatePaths();
  const inodes = new Set();
  for (const file of files) {
    const info = await fs.stat(file, { bigint: true }).catch(() => null);
    if (info && info.nlink > 1n) inodes.add(info.dev + ":" + info.ino);
  }
  const check = (file, stat) =>
    files.includes(file) ||
    trees.some((root) => inside(root, file)) ||
    (stat && inodes.has(stat.dev + ":" + stat.ino));
  check.hasInodes = inodes.size > 0;
  return check;
}

export async function workspacePath(
  ctx,
  relative,
  { missing = false, artifact = false, allowBuildRoot = false, privatePath } = {},
) {
  if (
    !ctx.root ||
    typeof relative !== "string" ||
    !relative ||
    relative.includes("\0") ||
    path.isAbsolute(relative)
  )
    throw new Error("请输入项目内的相对路径。");
  const parts = relative.split(path.sep).filter((part) => part && part !== ".");
  if (!parts.length || parts.some((part) => part === ".." || vcs.has(part.toLowerCase())))
    throw new Error("File must be inside the project source workspace.");
  const target = path.join(ctx.root, ...parts);
  if (
    !artifact &&
    ctx.build &&
    ((!allowBuildRoot && target === path.resolve(ctx.root, ctx.build)) ||
      privateOutput(ctx, target))
  )
    throw new Error("Project file not found.");
  let current = ctx.root;
  let stat;
  for (const part of parts) {
    current = path.join(current, part);
    stat = await fs.lstat(current, { bigint: true }).catch((error) => {
      if (missing && error.code === "ENOENT") return null;
      throw error;
    });
    if (stat?.isSymbolicLink()) throw new Error("不允许通过符号链接访问项目文件。");
  }
  if ((privatePath ?? (await personalFiles()))(target, stat))
    throw new Error("Project file not found.");
  return target;
}

function statVersion(stat) {
  // Scene reads in Python use this v1 representation for large binary files.
  return "stat:" + sha("(" + [stat.ino, stat.size, stat.mtimeNs, stat.ctimeNs].join(", ") + ")");
}

const decoder = new TextDecoder("utf-8", { fatal: true });
const version = (bytes) => "sha256:" + sha(bytes);

async function fileMetadata(ctx, path) {
  if (!ctx.domain || !ctx.build) return {};
  try {
    const result = await ctx.domain("domain.fileMetadata", path ? { paths: [path] } : {});
    return result.entries ?? {};
  } catch (error) {
    // A malformed manifest or unavailable Python environment must not hide disk files.
    if (path) return { [path]: { preview_error: String(error.message ?? error) } };
    return {};
  }
}

async function prepareListing(ctx, { compact = false, metadata = true } = {}) {
  const privatePath = await personalFiles();
  let settings;
  try {
    const file = await workspacePath(ctx, ".vscode/settings.json", { privatePath });
    if ((await fs.stat(file)).size <= MAX_TEXT) settings = await fs.readFile(file, "utf8");
  } catch {
    /* workspace settings are optional */
  }
  const excluded = compileExcludes(settings);
  const info = metadata && !compact ? await fileMetadata(ctx) : {};
  const buildRoot = ctx.build ? path.resolve(ctx.root, ctx.build) : "";
  return { privatePath, excluded, info, buildRoot, compact };
}

async function readDirectoryEntries(ctx, parent, folder, state) {
  const { privatePath, excluded, info, buildRoot, compact } = state;
  const items = await fs.readdir(folder, { withFileTypes: true }).catch(() => []);
  items.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
  const directories = [];
  const fileCandidates = [];
  for (const item of items) {
    const relative = parent ? `${parent}/${item.name}` : item.name;
    const file = path.join(ctx.root, relative);
    if (
      vcs.has(item.name.toLowerCase()) ||
      excluded(relative) ||
      privateOutput(ctx, file) ||
      privatePath(file) ||
      item.isSymbolicLink()
    )
      continue;
    if (item.isDirectory()) {
      directories.push(relative);
    } else if (item.isFile()) {
      fileCandidates.push({ name: item.name, relative, file });
    }
  }
  const files = [];
  const needStat = !compact || privatePath.hasInodes;
  if (!needStat) {
    for (const candidate of fileCandidates) {
      const entry = {
        ...info[candidate.relative],
        path: candidate.relative,
        name: candidate.name,
        parent,
      };
      if (buildRoot && inside(buildRoot, candidate.file)) entry.generated = true;
      files.push(entry);
    }
  } else {
    for (let i = 0; i < fileCandidates.length; i += STAT_BATCH) {
      const batch = fileCandidates.slice(i, i + STAT_BATCH);
      const stats = await Promise.all(
        batch.map((candidate) => fs.lstat(candidate.file, { bigint: true }).catch(() => null)),
      );
      for (let j = 0; j < batch.length; j++) {
        const candidate = batch[j];
        const stat = stats[j];
        if (!stat?.isFile() || privatePath(candidate.file, stat)) continue;
        const entry = {
          ...info[candidate.relative],
          path: candidate.relative,
          name: candidate.name,
          parent,
        };
        if (!compact) entry.size = Number(stat.size);
        if (buildRoot && inside(buildRoot, candidate.file)) entry.generated = true;
        files.push(entry);
      }
    }
  }
  return { files, directories };
}

export async function listDirectories(ctx, dirs, { compact = false, metadata = true } = {}) {
  const state = await prepareListing(ctx, { compact, metadata });
  const normalized = Array.from(
    new Set(
      dirs.filter((dir) => typeof dir === "string").map((dir) => dir.replace(/^\/+|\/+$/g, "")),
    ),
  );
  const files = [];
  const directories = [];
  let cursor = 0;
  const worker = async () => {
    while (cursor < normalized.length) {
      ctx.signal?.throwIfAborted();
      const parent = normalized[cursor++];
      let folder;
      if (!parent) {
        folder = ctx.root;
        if (state.privatePath(folder)) continue;
      } else {
        try {
          folder = await workspacePath(ctx, parent, {
            allowBuildRoot: true,
            privatePath: state.privatePath,
          });
        } catch {
          continue;
        }
      }
      if (!(await fs.lstat(folder).catch(() => null))?.isDirectory()) continue;
      const entries = await readDirectoryEntries(ctx, parent, folder, state);
      files.push(...entries.files);
      directories.push(...entries.directories);
    }
  };
  await Promise.all(
    Array.from({ length: Math.min(LIST_CONCURRENCY, Math.max(1, normalized.length)) }, worker),
  );
  files.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  directories.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  return { files, directories, truncated: false };
}

export async function listFiles(ctx, { compact = false, metadata = true } = {}) {
  const state = await prepareListing(ctx, { compact, metadata });
  const result = { files: [], directories: [], truncated: false };
  if (state.privatePath(ctx.root) || !(await fs.lstat(ctx.root).catch(() => null))?.isDirectory())
    return result;
  const queue = [""];
  let active = 0;
  await new Promise((resolve, reject) => {
    let failed = false;
    const pump = () => {
      if (failed) return;
      while (active < LIST_CONCURRENCY && queue.length) {
        try {
          ctx.signal?.throwIfAborted();
        } catch (error) {
          failed = true;
          reject(error);
          return;
        }
        const parent = queue.shift();
        const folder = parent ? path.join(ctx.root, parent) : ctx.root;
        active++;
        readDirectoryEntries(ctx, parent, folder, state).then(
          ({ files, directories }) => {
            if (failed) return;
            result.files.push(...files);
            result.directories.push(...directories);
            for (const dir of directories) queue.push(dir);
            active--;
            if (active === 0 && queue.length === 0) resolve();
            else pump();
          },
          (error) => {
            if (failed) return;
            failed = true;
            reject(error);
          },
        );
      }
      if (active === 0 && queue.length === 0) resolve();
    };
    pump();
  });
  result.files.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  result.directories.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
  return result;
}

function textFormat(bytes, content) {
  const withoutPairs = content.replaceAll("\r\n", "");
  const kinds = [
    content.includes("\r\n") && "CRLF",
    withoutPairs.includes("\r") && "CR",
    withoutPairs.includes("\n") && "LF",
  ].filter(Boolean);
  return {
    encoding: bytes.subarray(0, 3).equals(BOM) ? "utf8bom" : "utf8",
    lineEnding: kinds.length > 1 ? "mixed" : kinds[0] || "LF",
  };
}

export async function readFile(ctx, relative, { known, metadata = true, privatePath } = {}) {
  const file = await workspacePath(ctx, relative, { privatePath });
  const generated = ctx.build && inside(path.resolve(ctx.root, ctx.build), file);
  const associated =
    generated && metadata ? ((await fileMetadata(ctx, relative))[relative] ?? {}) : {};
  const declaration = generated ? { generated: true } : {};
  for (const key of ["preview", "artifact", "preview_error"])
    if (Object.hasOwn(associated, key)) declaration[key] = associated[key];
  const handle = await fs.open(
    file,
    constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
  );
  try {
    const stat = await handle.stat({ bigint: true });
    if (!stat.isFile()) throw new Error("Project file not found.");
    const stamp = statVersion(stat);
    const tag = version(JSON.stringify([relative, stamp, declaration]));
    if (known === tag) return { status: "unchanged", path: relative, poll_revision: tag };
    const result = {
      path: relative,
      size: Number(stat.size),
      previewable: false,
      version: stamp,
      poll_revision: tag,
      ...declaration,
    };
    if (result.size > MAX_TEXT) return { ...result, reason: "文件超过 50 MiB，暂不提供文本编辑。" };
    // The size check above remains bounded if another writer grows this descriptor.
    const chunks = [];
    let total = 0;
    while (total <= MAX_TEXT) {
      const chunk = Buffer.alloc(Math.min(64 * 1024, MAX_TEXT + 1 - total));
      const { bytesRead } = await handle.read(chunk, 0, chunk.length, null);
      if (!bytesRead) break;
      chunks.push(chunk.subarray(0, bytesRead));
      total += bytesRead;
    }
    if (total > MAX_TEXT) return { ...result, reason: "文件超过 50 MiB，暂不提供文本编辑。" };
    const bytes = Buffer.concat(chunks, total);
    result.version = version(bytes);
    if (result.artifact && result.artifact.digest !== result.version) {
      delete result.artifact;
      result.preview_error = "文件在读取期间发生变化，无法关联构建预览；请刷新。";
    }
    let content;
    try {
      content = decoder.decode(bytes);
    } catch {
      /* report binary content below */
    }
    if (content === undefined || content.includes("\0"))
      return { ...result, reason: "该文件不能以 UTF-8 文本编辑。" };
    return {
      ...result,
      previewable: true,
      content: content.replace(/\r\n|\r/g, "\n"),
      textFormat: textFormat(bytes, content),
    };
  } finally {
    await handle.close();
  }
}

function encode(request, original, oldBytes) {
  const text = request.content;
  if (typeof text !== "string" || text.includes("\0") || !text.isWellFormed())
    throw new Error("文件内容必须是 UTF-8 文本。");
  if ("encoding" in request && !["utf8", "utf8bom"].includes(request.encoding))
    throw new Error("编码只能设置为 UTF-8 或带 BOM 的 UTF-8。");
  if ("lineEnding" in request && !["LF", "CRLF"].includes(request.lineEnding))
    throw new Error("行尾只能设置为 LF 或 CRLF。");
  const encoding = request.encoding ?? original?.textFormat.encoding ?? "utf8";
  let ending = request.lineEnding ?? original?.textFormat.lineEnding ?? "LF";
  if (ending === "mixed") ending = oldBytes.includes("\r\n") ? "CRLF" : "CR";
  const bytes =
    oldBytes && !request.lineEnding && text === original.content
      ? oldBytes.subarray(original.textFormat.encoding === "utf8bom" ? 3 : 0)
      : Buffer.from(text.replace(/\r\n|\r|\n/g, { LF: "\n", CRLF: "\r\n", CR: "\r" }[ending]));
  const output = encoding === "utf8bom" ? Buffer.concat([BOM, bytes]) : bytes;
  if (output.length > MAX_TEXT) throw new Error("文件超过 50 MiB。");
  return output;
}

const writes = new Map();
export async function changeFile(ctx, request) {
  const previous = writes.get(ctx.root) ?? Promise.resolve();
  const pending = previous
    .catch(() => {})
    .then(() => {
      ctx.signal?.throwIfAborted();
      return applyFileChange(ctx, request);
    });
  writes.set(ctx.root, pending);
  try {
    return await pending;
  } finally {
    if (writes.get(ctx.root) === pending) writes.delete(ctx.root);
  }
}
async function applyFileChange(ctx, request) {
  const { action, path: relative } = request;
  const file = await workspacePath(ctx, relative, {
    missing: ["create", "create_text", "mkdir"].includes(action),
  });
  try {
    if (action === "create") await (await fs.open(file, "wx")).close();
    else if (action === "mkdir") await fs.mkdir(file);
    else if (action === "save" || action === "create_text") {
      const original =
        action === "save" ? await readFile(ctx, relative, { metadata: false }) : undefined;
      if (original && !original.previewable) throw new Error(original.reason);
      if (original && original.version !== request.version)
        throw conflict(
          "文件已被外部修改，未覆盖文件；编辑内容已保留。请另存为，或还原文件后重新编辑。",
        );
      const originalBytes = original ? await fs.readFile(file) : undefined;
      const bytes = encode(request, original, originalBytes);
      const temporary = path.join(path.dirname(file), ".studio-" + randomUUID());
      try {
        await fs.writeFile(temporary, bytes, { flag: "wx", mode: 0o600 });
        await workspacePath(ctx, relative, { missing: !original });
        if (original) {
          await fs.chmod(temporary, (await fs.stat(file)).mode & 0o777);
          if ((await readFile(ctx, relative, { metadata: false })).version !== request.version)
            throw conflict("文件在保存期间发生变化，编辑内容已保留。");
          await fs.rename(temporary, file);
        } else await fs.link(temporary, file);
      } finally {
        await fs.rm(temporary, { force: true });
      }
      return readFile(ctx, relative);
    } else if (action === "rename" || action === "delete") {
      const stat = await fs.lstat(file);
      if (!stat.isFile() && !stat.isDirectory()) throw new Error("Project file not found.");
      if (
        stat.isFile() &&
        request.version !== (await readFile(ctx, relative, { metadata: false })).version
      )
        throw conflict("文件已发生变化，请刷新后重试。");
      if (stat.isDirectory() && (await fs.readdir(file)).length)
        throw new Error("本轮仅支持重命名或删除空文件夹。");
      if (action === "rename") {
        const dest = await workspacePath(ctx, request.target, { missing: true });
        if (stat.isFile()) {
          await fs.link(file, dest);
          try {
            await fs.unlink(file);
          } catch (error) {
            await fs.unlink(dest);
            throw error;
          }
        } else {
          await fs.mkdir(dest, { mode: stat.mode });
          try {
            await fs.rmdir(file);
          } catch (error) {
            await fs.rmdir(dest);
            throw error;
          }
        }
      } else if (stat.isDirectory()) await fs.rmdir(file);
      else await fs.unlink(file);
    } else throw new Error("未知文件操作。");
  } catch (error) {
    if (error.code === "EEXIST") throw conflict("目标路径已经存在。");
    throw error;
  }
  return { path: relative, action };
}

export async function handleFiles(ctx, method, query = {}, body = {}) {
  switch (method) {
    case "files.list": {
      const compact = query.compact === "1";
      let listing;
      if (typeof query.dir === "string") {
        listing = await listDirectories(ctx, [query.dir], { compact });
      } else if (typeof query.dirs === "string") {
        let dirs;
        try {
          const parsed = JSON.parse(query.dirs);
          dirs = Array.isArray(parsed) ? parsed : [""];
        } catch {
          dirs = [""];
        }
        listing = await listDirectories(ctx, dirs, { compact });
      } else {
        listing = await listFiles(ctx, { compact });
      }
      const tag = version(JSON.stringify(listing));
      return query.revision === tag
        ? { status: "unchanged", poll_revision: tag }
        : { ...listing, poll_revision: tag };
    }
    case "files.read":
      return readFile(ctx, query.path, { known: query.revision });
    case "files.change":
      return changeFile(ctx, body);
    case "files.hostPath":
      return { path: ctx.root };
    case "files.reveal": {
      const filename = await workspacePath(ctx, body.path);
      if (!(await fs.stat(filename)).isFile()) throw new Error("Project file not found.");
      if (ctx.reveal) await ctx.reveal(filename);
      else (await import("electron")).shell.showItemInFolder(filename);
      return { ok: true };
    }
    case "artifacts.read": {
      const filename = await workspacePath(ctx, query.path, { artifact: true });
      const mediaType = contentTypes[path.extname(filename).toLowerCase()];
      if (!ctx.build || !inside(path.resolve(ctx.root, ctx.build), filename) || !mediaType)
        throw new Error("Artifact not found.");
      const handle = await fs.open(
        filename,
        constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK,
      );
      try {
        if (!(await handle.stat()).isFile()) throw new Error("Artifact not found.");
        return {
          bytes: new Uint8Array(await handle.readFile()),
          mediaType: mediaType + "; charset=utf-8",
        };
      } finally {
        await handle.close();
      }
    }
    default:
      throw new Error("Unknown files method.");
  }
}
