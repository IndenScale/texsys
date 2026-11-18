import { createHash } from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import jsonc from "jsonc-parser";
import yauzl from "yauzl";
import { conflict, handleFiles, workspacePath } from "./files.mjs";
import { atomicUserFile } from "./recents.mjs";

const ID = /^[a-zA-Z0-9_-]{1,100}\.[a-zA-Z0-9_-]{1,100}$/;
const VERSION = /^\d+\.\d+\.\d+(?:[-+][a-zA-Z0-9.+-]+)?$/;
const MIB = 1024 * 1024;
const REGISTRY = "https://open-vsx.org";
const DEFAULT_IDS = ["robole.markdown-snippets", "EricSia.pythonsnippets3"];
const CONFIG = ".vscode/extensions.json";
const MISSING = "Open VSX 中没有此扩展版本。";
const manifests = new Map();
const details = new Map();

function object(value) {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function link(value, registryOnly = false) {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    if (url.username || url.password || !["https:", "http:"].includes(url.protocol)) return null;
    if (
      registryOnly &&
      (url.protocol !== "https:" ||
        !["open-vsx.org", "openvsx.eclipsecontent.org"].includes(url.host))
    )
      return null;
    return url.href;
  } catch {
    return null;
  }
}

const asset = (url) => link(url, true);

async function boundedBytes(stream, maximum, message) {
  const buffers = [];
  let size = 0;
  for await (const part of stream) {
    size += part.byteLength;
    if (size > maximum) throw new Error(message);
    buffers.push(Buffer.from(part));
  }
  return Buffer.concat(buffers, size);
}

async function get(url, { maximum = MIB, optional = false, signal } = {}) {
  const timeout = AbortSignal.timeout(10000);
  const controller = signal ? AbortSignal.any([signal, timeout]) : timeout;
  for (let hops = 0; hops <= 5; hops++) {
    const safe = asset(url);
    if (!safe) throw new Error("Open VSX 返回了未知的下载地址。");
    let response;
    try {
      response = await fetch(safe, { redirect: "manual", signal: controller });
    } catch (error) {
      if (signal?.aborted) throw error;
      throw new Error("无法连接 Open VSX，请重试。", { cause: error });
    }
    if ([301, 302, 303, 307, 308].includes(response.status)) {
      await response.body?.cancel();
      const next = response.headers.get("location");
      if (!next) throw new Error("Open VSX 返回了未知的下载地址。");
      url = new URL(next, safe).href;
      continue;
    }
    if (!response.ok) {
      await response.body?.cancel();
      if (optional && response.status === 404) return null;
      throw new Error(`Open VSX 请求失败（HTTP ${response.status}）。`);
    }
    if (!response.body) return Buffer.alloc(0);
    return boundedBytes(response.body, maximum, "Open VSX 资源超过大小限制。");
  }
  throw new Error("Open VSX 返回了未知的下载地址。");
}

async function getJson(url, options) {
  const bytes = await get(url, options);
  if (bytes === null) return null;
  const data = JSON.parse(bytes.toString("utf8"));
  if (!object(data)) throw new Error("Open VSX 返回了无效的元数据。");
  return data;
}

function brief(data) {
  const id = data.namespace + "." + data.name;
  if (
    typeof data.namespace !== "string" ||
    typeof data.name !== "string" ||
    typeof data.version !== "string" ||
    !ID.test(id) ||
    !VERSION.test(data.version)
  )
    throw new Error("Open VSX 返回了无效的扩展 ID。");
  return {
    id,
    name: data.displayName || data.name,
    publisher: data.namespace,
    version: data.version,
    description: data.description || "",
    downloads: data.downloadCount ?? 0,
    rating: data.averageRating ?? null,
    reviews: data.reviewCount ?? null,
    icon: asset(data.files?.icon),
    vsix: asset(data.files?.download),
    verified: !!data.verified,
    preRelease: !!data.preRelease,
  };
}

async function metadata(id, version, signal) {
  if (
    typeof id !== "string" ||
    !ID.test(id) ||
    typeof version !== "string" ||
    (!["latest", "pre-release"].includes(version) && !VERSION.test(version))
  )
    throw new Error("扩展 ID 或版本无效。");
  const [publisher, name] = id.split(".");
  const data = await getJson(`${REGISTRY}/api/${publisher}/${name}/${version}`, {
    optional: true,
    signal,
  });
  if (!data) throw new Error(MISSING);
  const entry = brief(data);
  if (
    entry.id.toLowerCase() !== id.toLowerCase() ||
    (VERSION.test(version) && entry.version !== version)
  )
    throw new Error("Open VSX 返回的扩展身份与请求不符。");
  return { data, entry };
}

function cache(map, key, value, limit) {
  if (!map.has(key) && map.size >= limit) map.delete(map.keys().next().value);
  map.set(key, value);
  return value;
}

async function detailMetadata(id, version, signal) {
  const key = JSON.stringify([id, version, Math.floor(Date.now() / 60000)]);
  return details.get(key) ?? cache(details, key, await metadata(id, version, signal), 128);
}

async function manifestFor(data, signal) {
  const url = data.files?.manifest;
  if (!url) return null;
  const key = JSON.stringify([url, data.version]);
  if (manifests.has(key)) return manifests.get(key);
  return cache(manifests, key, await getJson(url, { signal, optional: true }), 64);
}

function compatibility(manifest) {
  if (manifest.main || manifest.browser) return "runtime";
  if (manifest.extensionDependencies?.length || manifest.extensionPack?.length)
    return "dependencies";
  if (
    !object(manifest.contributes) ||
    Object.keys(manifest.contributes).length !== 1 ||
    !Array.isArray(manifest.contributes.snippets) ||
    !manifest.contributes.snippets.length
  )
    return "contributions";
  return "snippets";
}

async function search({ q = "", offset = "0", sort = "relevance" }, signal) {
  if (
    typeof q !== "string" ||
    q.length > 250 ||
    !/^\d+$/.test(String(offset)) ||
    Number(offset) > 5000 ||
    !["relevance", "downloadCount", "averageRating", "timestamp"].includes(sort)
  )
    throw new Error("扩展搜索参数无效。");
  if (/^@id:/i.test(q)) {
    try {
      return { items: [(await metadata(q.slice(4).trim(), "latest", signal)).entry], total: 1 };
    } catch (error) {
      if (error.message === MISSING) return { items: [], total: 0 };
      throw error;
    }
  }
  const params = new URLSearchParams({ offset: String(Number(offset)), size: "24" });
  if (/^@category:/i.test(q)) {
    const after = q.slice(10).trimStart();
    const match = after.startsWith('"')
      ? /^("(?:[^"\\]|\\.)*")(?=\s|$)/.exec(after)
      : /^(\S+)/.exec(after);
    if (!match)
      throw new Error(after.startsWith('"') ? "扩展类别筛选格式无效。" : "请输入扩展类别。");
    let category = match[1];
    if (category.startsWith('"')) {
      try {
        category = JSON.parse(category);
      } catch {
        throw new Error("扩展类别筛选格式无效。");
      }
    }
    if (!category.trim()) throw new Error("请输入扩展类别。");
    params.set("category", category);
    q = after.slice(match[0].length).trim();
  }
  params.set("query", q);
  if (sort !== "relevance") {
    params.set("sortBy", sort);
    params.set("sortOrder", "desc");
  }
  const data = await getJson(`${REGISTRY}/api/-/search?${params}`, { signal });
  return { items: data.extensions.map(brief), total: data.totalSize };
}

async function detail(query, signal) {
  const { data, entry } = await detailMetadata(query.id, query.version ?? "latest", signal);
  const versions = data.allVersions ?? {};
  return {
    ...entry,
    versions: Object.keys(versions).filter((key) => VERSION.test(key)),
    readme: asset(data.files?.readme),
    changelog: asset(data.files?.changelog),
    hasPreRelease: Object.hasOwn(versions, "pre-release"),
    publisherName: data.namespaceDisplayName ?? null,
    publishedAt: data.timestamp ?? null,
    bundled: (data.bundledExtensions ?? [])
      .filter(object)
      .map((e) => `${e.namespace}.${e.extension}`)
      .filter((id) => ID.test(id)),
    categories: (data.categories ?? []).filter((s) => typeof s === "string"),
    resources: {
      repository: link(data.repository),
      issues: link(data.bugs),
      homepage: link(data.homepage),
      license: asset(data.files?.license),
    },
  };
}

function parseJsonc(text) {
  const errors = [];
  const value = jsonc.parse(text, errors, { allowTrailingComma: true });
  if (errors.length || !object(value)) throw new Error("无效的 JSONC 对象。");
  return value;
}

async function zipDirectory(bytes) {
  const zip = await new Promise((resolve, reject) =>
    yauzl.fromBuffer(
      bytes,
      { lazyEntries: true, strictFileNames: true, autoClose: false },
      (error, file) => (error ? reject(error) : resolve(file)),
    ),
  );
  const entries = new Map();
  try {
    await new Promise((resolve, reject) => {
      zip
        .on("error", reject)
        .on("end", resolve)
        .on("entry", (entry) => {
          if (entries.has(entry.fileName) || entries.size >= 10000)
            return reject(new Error("无法读取此 VSIX 的代码片段。"));
          entries.set(entry.fileName, entry);
          zip.readEntry();
        });
      zip.readEntry();
    });
    return { zip, entries };
  } catch (error) {
    zip.close();
    throw error;
  }
}

async function member(zip, entries, name) {
  const entry = entries.get(name);
  if (!entry || entry.isEncrypted()) throw new Error("无法读取此 VSIX 的代码片段。");
  if (entry.uncompressedSize > MIB) throw new Error("VSIX 中的声明文件超过大小限制。");
  const stream = await new Promise((resolve, reject) =>
    zip.openReadStream(entry, (error, reader) => (error ? reject(error) : resolve(reader))),
  );
  const bytes = await boundedBytes(stream, MIB, "VSIX 中的声明文件超过大小限制。");
  return new TextDecoder("utf8", { fatal: true }).decode(bytes);
}

function strings(value) {
  if (typeof value === "string") return [value];
  return Array.isArray(value) && value.every((s) => typeof s === "string") ? value : [];
}

async function install(id, version, signal) {
  const { data, entry } = await metadata(id, version ?? "latest", signal);
  const manifest = await manifestFor(data, signal);
  if (!manifest || compatibility(manifest) !== "snippets")
    throw new Error("此扩展需要 Tex Studio 尚未提供的扩展能力。");
  const raw = await get(entry.vsix, { maximum: 32 * MIB, signal });
  const digest = data.files?.sha256
    ? await get(data.files.sha256, { maximum: 256, optional: true, signal })
    : null;
  if (
    digest?.length &&
    createHash("sha256").update(raw).digest("hex") !== digest.toString("ascii").trim().toLowerCase()
  )
    throw new Error("VSIX 的 SHA-256 与 Open VSX 公布的摘要不一致。");
  const { zip, entries } = await zipDirectory(raw);
  try {
    const declared = JSON.parse(await member(zip, entries, "extension/package.json"));
    if (
      `${declared.publisher}.${declared.name}`.toLowerCase() !== entry.id.toLowerCase() ||
      declared.version !== entry.version ||
      compatibility(declared) !== "snippets"
    )
      throw new Error("VSIX 清单与请求的扩展身份、版本或能力不符。");
    const contributions = declared.contributes.snippets;
    if (contributions.length > 64) throw new Error("VSIX 的代码片段清单无效。");
    let total = 0;
    const snippets = [];
    for (const contribution of contributions) {
      const relative = contribution?.path;
      if (
        typeof relative !== "string" ||
        path.posix.isAbsolute(relative) ||
        relative.includes("\\") ||
        relative.split("/").includes("..")
      )
        throw new Error("VSIX 的代码片段路径无效。");
      const name = "extension/" + path.posix.normalize(relative);
      total += entries.get(name)?.uncompressedSize ?? 0;
      if (total > 8 * MIB) throw new Error("VSIX 的代码片段总大小超过限制。");
      const definitions = parseJsonc(await member(zip, entries, name));
      for (const [name, value] of Object.entries(definitions)) {
        if (!object(value)) throw new Error("无法读取此 VSIX 的代码片段。");
        const prefixes = strings(value.prefix ?? name),
          body = strings(value.body);
        if (!prefixes.length || !body.length) continue;
        snippets.push({
          name,
          prefixes,
          body: body.join("\n"),
          description: strings(value.description).join("\n"),
          languages: contribution.language
            ? [contribution.language]
            : String(value.scope ?? "")
                .split(",")
                .map((s) => s.trim())
                .filter(Boolean),
        });
        if (snippets.length > 5000) throw new Error("VSIX 包含过多代码片段。");
      }
    }
    if (!snippets.length) throw new Error("VSIX 不含可用的代码片段。");
    return { entry, snippets };
  } finally {
    zip.close();
  }
}

function inventoryPath() {
  const home = process.env.XDG_DATA_HOME;
  return path.join(
    home && path.isAbsolute(home) ? home : path.join(os.homedir(), ".local/share"),
    "texsys/studio-extensions.json",
  );
}

function inventory() {
  try {
    return JSON.parse(fs.readFileSync(inventoryPath(), "utf8"));
  } catch (error) {
    if (error.code === "ENOENT") return { installed: {}, autoUpdate: false, ignored: [] };
    throw error;
  }
}

function visible(data, root) {
  return {
    autoUpdate: data.autoUpdate,
    ignored: data.ignored,
    installed: Object.values(data.installed).map((item) => {
      const local = root ? item.workspaces[root] : undefined;
      const enabled = local ?? item.enabled;
      return {
        ...item.entry,
        enabled,
        globalEnabled: item.enabled,
        workspaceEnabled: local ?? null,
        autoUpdate: item.autoUpdate,
        snippets: enabled ? item.snippets : [],
      };
    }),
  };
}

function validId(id) {
  return typeof id === "string" && ID.test(id);
}
async function change(ctx, body) {
  const { action, id, enabled } = body;
  if (!["auto-update-all", "enable-all", "disable-all"].includes(action) && !validId(id))
    throw new Error("扩展 ID 无效。");
  if (
    (["enable", "auto-update", "auto-update-all", "ignore"].includes(action) &&
      typeof enabled !== "boolean") ||
    (action === "install" && "autoUpdate" in body && typeof body.autoUpdate !== "boolean")
  )
    throw new Error("扩展开关值无效。");
  const downloaded = action === "install" ? await install(id, body.version, ctx.signal) : null;
  ctx.signal?.throwIfAborted();
  // Reload after the download. Version comparison, update and atomic rename form one main-process turn.
  const data = inventory(),
    key = id?.toLowerCase(),
    item = data.installed[key];
  switch (action) {
    case "install":
      if ((body.previousVersion ?? null) !== (item?.entry.version ?? null))
        throw conflict("扩展已发生变化，请刷新后重试。");
      data.installed[key] = {
        ...(item ?? { enabled: true, autoUpdate: body.autoUpdate ?? true, workspaces: {} }),
        ...downloaded,
      };
      break;
    case "ignore": {
      const set = new Set(data.ignored);
      if (enabled) set.add(key);
      else set.delete(key);
      data.ignored = Array.from(set).sort();
      break;
    }
    case "auto-update-all":
      data.autoUpdate = enabled;
      break;
    case "enable-all":
    case "disable-all":
      for (const extension of Object.values(data.installed)) {
        extension.enabled = action === "enable-all";
        delete extension.workspaces[ctx.root];
      }
      break;
    default:
      if (!item) throw new Error("扩展尚未安装。");
      if (action === "uninstall") delete data.installed[key];
      else if (action === "auto-update") item.autoUpdate = enabled;
      else if (action === "enable") {
        if (body.scope === "workspace") {
          if (!ctx.root) throw new Error("打开文件夹后可设置工作区扩展。");
          item.workspaces[ctx.root] = enabled;
        } else {
          item.enabled = enabled;
          delete item.workspaces[ctx.root];
        }
      } else throw new Error("未知的扩展操作。");
  }
  atomicUserFile(inventoryPath(), JSON.stringify(data));
  return visible(data, ctx.root);
}

function ids(config, name) {
  const value = Object.hasOwn(config, name) ? config[name] : [];
  if (!Array.isArray(value) || !value.every(validId))
    throw new Error(`${CONFIG} 的 ${name} 必须是扩展 ID 列表。`);
  return value;
}

async function recommendations(ctx, add) {
  if (add !== undefined && !validId(add)) throw new Error("扩展 ID 无效。");
  let file;
  if (ctx.root) {
    try {
      file = await handleFiles(ctx, "files.read", { path: CONFIG });
    } catch (error) {
      if (error.code !== "ENOENT") throw error;
    }
  }
  if (file && !file.previewable) throw new Error(file.reason);
  const config = file ? parseJsonc(file.content) : {};
  const workspace = ids(config, "recommendations");
  const unwanted = new Set(ids(config, "unwantedRecommendations").map((id) => id.toLowerCase()));
  if (add !== undefined && !workspace.some((id) => id.toLowerCase() === add.toLowerCase())) {
    if (!ctx.root) throw new Error("打开文件夹后可添加工作区扩展建议。");
    const key = add.toLowerCase();
    if (!file) {
      const directory = await workspacePath(ctx, ".vscode", { missing: true });
      await fs.promises.mkdir(directory).catch((error) => {
        if (error.code !== "EEXIST") throw error;
      });
      await handleFiles(
        ctx,
        "files.change",
        {},
        {
          action: "create_text",
          path: CONFIG,
          content: JSON.stringify({ recommendations: [key] }, null, 2) + "\n",
        },
      );
    } else {
      const root = jsonc.parseTree(file.content, [], { allowTrailingComma: true });
      const array = jsonc.findNodeAtLocation(root, ["recommendations"]);
      const offset = (array ?? root).offset + 1;
      const entry = "\n    " + JSON.stringify(key);
      const insert = array
        ? entry + (workspace.length ? "," : "\n  ")
        : '\n  "recommendations": [' + entry + "\n  ]" + (Object.keys(config).length ? "," : "\n");
      await handleFiles(
        ctx,
        "files.change",
        {},
        {
          action: "save",
          path: CONFIG,
          version: file.version,
          content: file.content.slice(0, offset) + insert + file.content.slice(offset),
        },
      );
    }
    workspace.unshift(key);
  }
  const all = new Map(
    [...workspace, ...DEFAULT_IDS]
      .filter((id) => !unwanted.has(id.toLowerCase()))
      .map((id) => [id.toLowerCase(), id]),
  );
  return { ids: [...all.values()].slice(0, 64), workspace };
}

export async function handleExtensions(ctx, method, query = {}, body = {}) {
  switch (method) {
    case "extensions.state":
      return visible(inventory(), ctx.root);
    case "extensions.change":
      return change(ctx, body);
    case "extensions.recommendations":
      return recommendations(ctx);
    case "extensions.recommend":
      if (!validId(body.id)) throw new Error("扩展 ID 无效。");
      return recommendations(ctx, body.id);
    case "extensions.search":
      return search(query, ctx.signal);
    case "extensions.detail":
      return detail(query, ctx.signal);
    case "extensions.compatibility": {
      const { data, entry } = await detailMetadata(query.id, query.version, ctx.signal);
      if (!entry.vsix) return { version: entry.version, compatibility: "unavailable" };
      const manifest = await manifestFor(data, ctx.signal);
      return {
        version: entry.version,
        compatibility: manifest ? compatibility(manifest) : "manifest",
        contributions: Object.keys(manifest?.contributes ?? {}),
      };
    }
    default:
      throw new Error("Unknown extensions method.");
  }
}
