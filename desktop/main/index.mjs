import { app, BrowserWindow, dialog, ipcMain, protocol, session, shell } from "electron";
import { execFile } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { SidecarPool } from "./sidecar.mjs";
import { handleFiles, MAX_TEXT, workspacePath } from "./files.mjs";
import { handleSearch } from "./search.mjs";
import { cloneRepository, handleGit } from "./git.mjs";
import { handleTerminal, openPty } from "./terminal.mjs";
import { createAgentService } from "./agent/index.mjs";
import { handleAi } from "./ai.mjs";
import { handleExtensions } from "./extensions.mjs";
import { LspManager } from "./lsp/manager.mjs";
import { appUrl, previewUrl, serveAsset } from "./protocol.mjs";
import { desktop, pythonExecutable, renderer, withPythonPath } from "./paths.mjs";
import { Recents, fileId } from "./recents.mjs";
import { createWorkbenchKeyboard, installMenu } from "./menus.mjs";
import {
  attachProcessDebug,
  attachWindowDebug,
  createDebugLogger,
  setupDebugSwitches,
} from "./debug.mjs";
import {
  discoverProjects,
  hasManifest,
  initializeTexsysProject,
  resolveWorkspaceProjectDir,
} from "./projects.mjs";
import { serialize } from "node:v8";

protocol.registerSchemesAsPrivileged([
  {
    scheme: "studio",
    privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true },
  },
]);
const windows = new Map(),
  transfers = new Map(),
  queues = new Map();
let pool,
  recents,
  allowedMethods,
  debugEnabled = false,
  debugLog = createDebugLogger(null),
  quitting = false;
const fail = (message, status = 400) => Object.assign(new Error(message), { status });
function byFrame(event) {
  const r = windows.get(event.sender.id);
  if (!r || event.senderFrame !== event.sender.mainFrame || event.senderFrame.url !== appUrl)
    throw fail("Unauthorized Studio frame.", 403);
  return r;
}
function send(r, event) {
  if (r && !r.disposed && !r.window.isDestroyed())
    r.window.webContents.send("studio:event", r.binding, event);
}
function inOrder(key, fn) {
  const previous = queues.get(key) || Promise.resolve();
  const run = previous.catch(() => {}).then(fn);
  queues.set(key, run);
  run
    .finally(() => {
      if (queues.get(key) === run) queues.delete(key);
    })
    .catch(() => {});
  return run;
}
function external(url) {
  let target;
  try {
    target = new URL(url);
  } catch {
    return;
  }
  if (!["https:", "http:"].includes(target.protocol) || target.username || target.password) return;
  if (process.platform === "darwin")
    execFile("/usr/bin/open", ["-a", "Google Chrome", target.href], () => {});
  else
    execFile(
      process.platform === "win32" ? "chrome.exe" : "google-chrome",
      [target.href],
      () => {},
    );
}
function lookupRoot(folder) {
  if (typeof folder !== "string" || !path.isAbsolute(folder)) throw fail("Choose a local folder.");
  const root = fs.realpathSync(folder);
  if (!fs.statSync(root).isDirectory()) throw fail("Choose a directory.");
  return root;
}
function newBinding(win, root) {
  return {
    window: win,
    root,
    projectRoot: null,
    refRoot: null,
    manifestStamp: null,
    lastDomainRevision: "",
    lastStateMetaTag: "",
    binding: randomUUID(),
    dirty: false,
    menu: null,
    ref: null,
    info: null,
    agents: null,
    lsp: null,
    rights: new Map(),
    terminals: new Map(),
    requests: new Map(),
    disposed: false,
  };
}
async function releaseDomainRef(r) {
  const ref = r.ref;
  r.ref = null;
  r.refRoot = null;
  r.info = null;
  r.manifestStamp = null;
  r.lastDomainRevision = "";
  r.lastStateMetaTag = "";
  if (ref) await ref.release().catch(() => {});
}
async function dispose(r) {
  if (r.disposed) return;
  r.disposed = true;
  for (const c of r.requests.values()) c.abort();
  for (const transfer of transfers.values())
    if (transfer.source === r || transfer.target === r) transfer.cancel("Editor window closed.");
  const cleanup = [...r.terminals.values()].map((pty) =>
    Promise.resolve(pty).then((p) => p.close()),
  );
  r.terminals.clear();
  if (r.agents) cleanup.push(Promise.resolve(r.agents.close()));
  if (r.lsp) cleanup.push(Promise.resolve(r.lsp.dispose()));
  if (r.ref) cleanup.push(r.ref.release());
  await Promise.allSettled(cleanup);
}
function installActiveMenu(r) {
  installMenu(
    r,
    recents,
    (file) =>
      void switchFolder(r, file).catch((error) => {
        debugLog.error("menu", "switchFolder failed", error);
        dialog.showErrorBox("Tex Studio", error.message);
      }),
    send,
    () => openWindow(),
    debugEnabled
      ? {
          enabled: true,
          openLogs: debugLog.logsDir ? () => void shell.openPath(debugLog.logsDir) : undefined,
        }
      : undefined,
  );
}
function canLeave(r) {
  if (!r.dirty) return true;
  const en = r.menu?.locale === "en";
  debugLog.info("dialog", "showMessageBoxSync:open", { winId: r.window.id });
  const response = dialog.showMessageBoxSync(r.window, {
    type: "warning",
    message: en ? "The workspace has unsaved changes." : "工作区有未保存修改。",
    buttons: en
      ? ["Continue Editing", "Save", "Discard Changes"]
      : ["继续编辑", "保存", "放弃修改"],
    defaultId: 0,
    cancelId: 0,
  });
  debugLog.info("dialog", "showMessageBoxSync:close", { winId: r.window.id, response });
  if (response === 1) send(r, { type: "command", id: r.root ? "file.saveAll" : "document.save" });
  return response === 2;
}
async function switchFolder(r, folder) {
  const root = folder ? lookupRoot(folder) : null;
  if (!r) return openWindow(root);
  if (r.disposed || r.root === root || !canLeave(r)) return;
  const win = r.window;
  // Revoking the old binding precedes navigation; outstanding messages cannot acquire the new directory.
  const next = newBinding(win, root);
  windows.set(win.webContents.id, next);
  await dispose(r);
  if (win.isDestroyed()) return;
  if (root) recents.remember(root, "directory");
  await win.loadURL(appUrl);
}
function openWindow(folder = null) {
  const root = folder ? lookupRoot(folder) : null;
  const win = new BrowserWindow({
    title: "Tex Studio",
    width: 1360,
    height: 860,
    minWidth: 650,
    minHeight: 420,
    show: false,
    titleBarStyle: "hidden",
    ...(process.platform === "darwin"
      ? { trafficLightPosition: { x: 12, y: 10 } }
      : {
          titleBarOverlay: { color: "#f2f4f5", symbolColor: "#58616a", height: 32 },
          autoHideMenuBar: true,
        }),
    webPreferences: {
      preload: path.join(renderer, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
      webviewTag: false,
    },
  });
  const id = win.webContents.id;
  attachWindowDebug(win, debugLog, { root });
  const r = newBinding(win, root);
  windows.set(id, r);
  if (root) recents.remember(root, "directory");
  const keyboard = createWorkbenchKeyboard((command) =>
    send(windows.get(id), { type: "command", id: command, shortcut: true }),
  );
  win.webContents.on("before-input-event", (event, input) =>
    keyboard.handle(event, input, windows.get(id)?.menu?.bindings ?? []),
  );
  win.on("blur", keyboard.reset);
  win.webContents.on("did-start-navigation", (_event, details) => {
    if (details.isMainFrame && !details.isSameDocument) keyboard.reset();
  });
  win.webContents.setWindowOpenHandler(({ url }) => {
    external(url);
    return { action: "deny" };
  });
  win.webContents.on("will-navigate", (event) => {
    if (event.url !== appUrl) {
      event.preventDefault();
      external(event.url);
    }
  });
  win.webContents.on("will-attach-webview", (e) => e.preventDefault());
  win.webContents.on("will-frame-navigate", (event) => {
    const url = event.url;
    if (url !== appUrl && url !== previewUrl && url !== "about:blank") event.preventDefault();
  });
  win.webContents.on("will-prevent-unload", (event) => {
    const current = windows.get(id);
    if (quitting || !current?.dirty || canLeave(current)) event.preventDefault();
  });
  win.on("close", (event) => {
    const current = windows.get(id);
    if (!quitting && current?.dirty) {
      if (!canLeave(current)) event.preventDefault();
      else current.dirty = false;
    }
  });
  win.on("closed", () => {
    const current = windows.get(id);
    windows.delete(id);
    if (current) void dispose(current);
    if (!quitting) {
      const focused = BrowserWindow.getFocusedWindow();
      installActiveMenu(windows.get(focused?.webContents.id) ?? [...windows.values()].at(-1));
    }
  });
  win.on("focus", () => installActiveMenu(windows.get(id)));
  for (const event of ["enter-full-screen", "leave-full-screen"]) {
    win.on(event, () =>
      send(windows.get(id), { type: "windowFrame", fullscreen: win.isFullScreen() }),
    );
  }
  win.once("ready-to-show", () => win.show());
  void win.loadURL(appUrl).catch((error) => {
    debugLog.error("main", "loadURL failed", error);
    if (!win.isDestroyed()) dialog.showErrorBox("Tex Studio", error.message);
  });
  return r;
}
async function context(r, signal) {
  let projectRoot = null;
  if (r.root) {
    if (r.projectRoot && hasManifest(r.projectRoot)) {
      projectRoot = r.projectRoot;
    } else {
      if (r.projectRoot) r.projectRoot = null;
      if (hasManifest(r.root)) {
        projectRoot = r.root;
      } else {
        const discovered = discoverProjects(r.root);
        if (discovered.projects.length > 0) {
          try {
            const first = resolveWorkspaceProjectDir(r.root, discovered.projects[0].path);
            if (hasManifest(first.absolutePath)) {
              r.projectRoot = first.absolutePath;
              projectRoot = first.absolutePath;
            }
          } catch {
            // Fall back to uninitialized when candidate project cannot be resolved.
          }
        }
      }
    }
  }
  if (r.ref && r.refRoot !== projectRoot) {
    await releaseDomainRef(r);
  }
  const domain = (method, params = {}) => {
    if (!projectRoot || r.disposed || signal.aborted)
      throw fail("Workspace is not available.", 409);
    if (!r.ref) {
      r.ref = pool.acquire(projectRoot);
      r.refRoot = projectRoot;
    }
    return r.ref.request(method, params, method === "workspace.info" ? undefined : signal);
  };
  let info = null,
    problem = null;
  const manifest =
    projectRoot &&
    fs.statSync(path.join(projectRoot, "texsys.toml"), { bigint: true, throwIfNoEntry: false });
  const stamp =
    manifest &&
    [
      projectRoot,
      manifest.dev,
      manifest.ino,
      manifest.size,
      manifest.mtimeNs,
      manifest.ctimeNs,
    ].join("/");
  if (r.manifestStamp !== stamp) {
    r.info = null;
    r.manifestStamp = stamp;
  }
  if (stamp) {
    try {
      r.info ??= domain("workspace.info");
      info = await r.info;
      if (info.pendingLayout) r.info = null;
    } catch (error) {
      r.info = null;
      problem = error.message;
    }
  }
  const projectRelativePath =
    r.root && projectRoot ? path.relative(r.root, projectRoot).split(path.sep).join("/") : "";
  return {
    root: r.root,
    projectRoot,
    projectRelativePath,
    build: info?.build ?? null,
    info,
    problem,
    domain,
    signal,
    windowId: r.window.id,
  };
}
async function dispatch(r, method, params, signal) {
  if (r.disposed || signal.aborted) throw fail("Workspace changed.", 409);
  if (method.startsWith("workspace.")) return windowAction(r, method.slice(10), params);
  if (!allowedMethods.has(method)) throw fail("Unknown Studio operation.", 404);
  const ctx = await context(r, signal);
  const { query = {}, body, jobId } = params;
  if (
    !query ||
    typeof query !== "object" ||
    Array.isArray(query) ||
    Object.values(query).some((v) => typeof v !== "string")
  )
    throw fail("Invalid query.");
  if (body !== undefined && (!body || typeof body !== "object" || Array.isArray(body)))
    throw fail("Invalid request body.");
  if (r.disposed || signal.aborted) throw fail("Workspace changed.", 409);
  if (method.startsWith("agent.")) {
    r.agents ??= createAgentService({ root: r.root, build: ctx.build, windowId: r.window.id });
    return r.agents.request(method, query, body, signal);
  }
  if (method.startsWith("ai.")) return handleAi(ctx, method, query, body);
  if (method.startsWith("extensions.")) return handleExtensions(ctx, method, query, body);
  if (!r.root) throw fail("Open a workspace folder first.");
  if (method === "domain.state") {
    const branch = await handleGit(ctx, "git.branchIdentity", {}, undefined);
    const discovered = discoverProjects(r.root);
    const meta = {
      status: ctx.info ? "ready" : ctx.problem ? "invalid" : "uninitialized",
      relative_path: ctx.projectRelativePath,
      ...(ctx.problem ? { error: ctx.problem } : {}),
      discovered: discovered.projects,
    };
    if (ctx.info) {
      const metaTag = createHash("sha256").update(JSON.stringify(meta)).digest("hex");
      const forwardedQuery =
        query.summary === "1" && query.revision && r.lastStateMetaTag === metaTag
          ? { ...query, revision: r.lastDomainRevision || "" }
          : query.summary === "1"
            ? { ...query, revision: "" }
            : query;
      const domainState = await ctx.domain(method, { query: forwardedQuery, branch });
      if (query.summary === "1") {
        const domainRev = domainState.poll_revision || "";
        const compositeRev = createHash("sha256")
          .update(domainRev + ":" + metaTag)
          .digest("hex");
        r.lastDomainRevision = domainRev;
        r.lastStateMetaTag = metaTag;
        if (domainState.status === "unchanged" && compositeRev === query.revision) {
          return { status: "unchanged", poll_revision: compositeRev };
        }
        if (domainState.status === "unchanged") {
          const fresh = await ctx.domain(method, { query: { ...query, revision: "" }, branch });
          return {
            ...fresh,
            project: { ...fresh.project, ...meta },
            poll_revision: compositeRev,
          };
        }
        return {
          ...domainState,
          project: { ...domainState.project, ...meta },
          poll_revision: compositeRev,
        };
      }
      return {
        ...domainState,
        project: { ...domainState.project, ...meta },
      };
    }
    const state = {
      api_version: 1,
      project: {
        name: path.basename(r.root) || r.root,
        path: r.root,
        revision: "",
        branch,
        ...meta,
      },
      plugins: [],
      data: {},
      jobs: [],
      diagnostics: ctx.problem ? [{ message: ctx.problem }] : [],
    };
    if (query.summary !== "1") return state;
    const tag = createHash("sha256").update(JSON.stringify(state)).digest("hex");
    return tag === query.revision
      ? { status: "unchanged", poll_revision: tag }
      : { ...state, poll_revision: tag };
  }
  if (method.startsWith("domain.")) {
    if (!ctx.info) throw fail(ctx.problem || "Open a texsys project for this operation.");
    return ctx.domain(method, { query, body, jobId });
  }
  if (method.startsWith("files.") || method === "artifacts.read")
    return handleFiles(ctx, method, query, body);
  if (method.startsWith("search.")) return handleSearch(ctx, method, query, body);
  if (method.startsWith("git.")) return handleGit(ctx, method, query, body);
  if (method === "terminal.run") return handleTerminal(ctx, method, query, body);
  if (method.startsWith("lsp.")) {
    r.lsp ??= new LspManager({
      root: r.root,
      emit: (event) => send(r, { type: "lsp", event }),
    });
    return r.lsp.handle(method, query, body, signal);
  }
  throw fail("Unknown Studio operation.", 404);
}
function grant(r, file) {
  const absolute = path.resolve(file);
  const parent = fs.realpathSync(path.dirname(absolute));
  const canonical = path.join(parent, path.basename(absolute));
  if (
    fs.existsSync(canonical) &&
    (fs.lstatSync(canonical).isSymbolicLink() || !fs.statSync(canonical).isFile())
  )
    throw fail("Choose a regular text file.");
  const id = fileId(canonical);
  r.rights.set(id, { file: canonical, version: null });
  return { id, kind: "file", name: path.basename(canonical) };
}
async function fileGrant(r, id) {
  let right = r.rights.get(id);
  if (!right) {
    const saved = recents.entries().find((entry) => entry.id === id && entry.kind === "file");
    if (saved) {
      grant(r, saved.path);
      right = r.rights.get(id);
    }
  }
  if (!right) throw fail("File access is no longer available.", 403);
  const parent = fs.realpathSync(path.dirname(right.file));
  if (
    path.join(parent, path.basename(right.file)) !== right.file ||
    fs.lstatSync(right.file, { throwIfNoEntry: false })?.isSymbolicLink()
  )
    throw fail("File path changed.", 409);
  await workspacePath({ root: parent }, path.basename(right.file), { missing: true });
  if (r.disposed) throw fail("Workspace changed.", 409);
  return right;
}
function readGranted(right) {
  const fd = fs.openSync(right.file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
  try {
    const stat = fs.fstatSync(fd);
    if (!stat.isFile() || stat.size > MAX_TEXT) throw fail("文件超过 50 MiB，暂不提供文本编辑。");
    const buf = fs.readFileSync(fd);
    if (buf.length > MAX_TEXT || buf.includes(0)) throw fail("该文件不能以 UTF-8 文本编辑。");
    const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(buf);
    return { text, version: createHash("sha256").update(buf).digest("hex") };
  } finally {
    fs.closeSync(fd);
  }
}
function transferEditor(source, target, draft) {
  const key = randomUUID();
  return new Promise((resolve, reject) => {
    const finish = (accepted, message) => {
      clearTimeout(timer);
      transfers.delete(key);
      if (accepted) resolve();
      else reject(fail(message || "新窗口无法读取此编辑器。"));
    };
    const timer = setTimeout(() => finish(false, "新窗口未确认接收，原编辑器已保留。"), 30000);
    transfers.set(key, {
      source,
      target,
      key,
      draft,
      finish,
      cancel: (message) => finish(false, message),
    });
  });
}
async function trackedDialog(r, name, run) {
  const started = Date.now();
  debugLog.info("dialog", `${name}:open`, { winId: r.window.id });
  try {
    const result = await run();
    debugLog.info("dialog", `${name}:close`, {
      winId: r.window.id,
      canceled: Boolean(result?.canceled),
      ms: Date.now() - started,
    });
    return result;
  } catch (error) {
    debugLog.error("dialog", `${name}:error`, {
      winId: r.window.id,
      ms: Date.now() - started,
      error: String(error?.message ?? error),
    });
    throw error;
  }
}
async function windowAction(r, key, p) {
  switch (key) {
    case "newWindow":
      openWindow();
      return;
    case "closeWindow":
      r.window.close();
      return;
    case "closeFolder":
      return switchFolder(r, null);
    case "toggleFullscreen":
      r.window.setFullScreen(!r.window.isFullScreen());
      return;
    case "openProjectFile": {
      if (!r.root) return;
      const picked = await trackedDialog(r, "openProjectFile", () =>
        dialog.showOpenDialog(r.window, {
          defaultPath: r.root,
          properties: ["openFile"],
        }),
      );
      if (picked.canceled || !picked.filePaths[0] || r.disposed) return;
      const absolute = fs.realpathSync(picked.filePaths[0]);
      const relative = path.relative(r.root, absolute);
      if (
        relative &&
        relative !== ".." &&
        !relative.startsWith(".." + path.sep) &&
        !path.isAbsolute(relative)
      ) {
        await workspacePath(r, relative);
        return relative.split(path.sep).join("/");
      }
      // An explicitly selected external file opens with a single-file grant in a fresh workspace.
      const handle = grant(r, absolute);
      const right = await fileGrant(r, handle.id);
      const read = readGranted(right);
      right.version = read.version;
      const target = openWindow();
      target.rights.set(handle.id, { ...right });
      const id = randomUUID();
      await transferEditor(r, target, {
        document: { id, name: handle.name, handle, value: read.text, saved: read.text },
        view: { path: id },
      });
      recents.remember(absolute, "file");
      return;
    }
    case "openFolder": {
      const selected = await trackedDialog(r, "openFolder", () =>
        dialog.showOpenDialog(r.window, { properties: ["openDirectory"] }),
      );
      if (!selected.canceled && selected.filePaths[0]) await switchFolder(r, selected.filePaths[0]);
      return;
    }
    case "cloneRepository": {
      const url = typeof p?.url === "string" ? p.url.trim() : "";
      if (!url) throw fail("请输入有效的 Git 仓库 URL。");
      const selected = await trackedDialog(r, "cloneRepository", () =>
        dialog.showOpenDialog(r.window, {
          title: "选择克隆目标位置",
          properties: ["openDirectory", "createDirectory"],
        }),
      );
      if (selected.canceled || !selected.filePaths[0]) return { canceled: true };
      const cloned = await cloneRepository(url, selected.filePaths[0]);
      await switchFolder(r, cloned.path);
      return { canceled: false, path: cloned.path };
    }
    case "selectProject": {
      if (!r.root) throw fail("Open a workspace folder first.");
      const rel = typeof p?.path === "string" ? p.path : "";
      if (!rel && !hasManifest(r.root)) {
        r.projectRoot = null;
        await releaseDomainRef(r);
        return { path: "" };
      }
      const target = resolveWorkspaceProjectDir(r.root, rel);
      if (!hasManifest(target.absolutePath)) throw fail("Selected folder is not a texsys project.");
      if (r.projectRoot !== target.absolutePath) {
        r.projectRoot = target.absolutePath;
        await releaseDomainRef(r);
      }
      return { path: target.relativePath };
    }
    case "openSubproject": {
      if (!r.root) throw fail("Open a workspace folder first.");
      const target = resolveWorkspaceProjectDir(r.root, typeof p?.path === "string" ? p.path : "");
      if (p?.newWindow) {
        openWindow(target.absolutePath);
        return;
      }
      return switchFolder(r, target.absolutePath);
    }
    case "initProject": {
      if (!r.root) throw fail("Open a workspace folder first.");
      const rel = typeof p?.path === "string" ? p.path : "";
      const result = initializeTexsysProject(r.root, rel);
      r.projectRoot = result.absolutePath;
      await releaseDomainRef(r);
      return { path: result.relativePath, created: result.created };
    }
    case "recents":
      return recents.view();
    case "openRecent": {
      const item = recents.entries().find((e) => e.kind === "directory" && e.id === p.id);
      if (!item) throw fail("Recent project no longer exists.", 404);
      return switchFolder(r, item.path);
    }
    case "forget":
      return recents.forget(p.id);
    case "remember":
      return recents.remember((await fileGrant(r, p.id)).file, "file");
    case "pickFile":
    case "pickSave": {
      const save = key === "pickSave";
      const picked = await trackedDialog(r, key, () =>
        save
          ? dialog.showSaveDialog(r.window, {
              defaultPath: path.basename(String(p.name || "untitled.txt")),
            })
          : dialog.showOpenDialog(r.window, { properties: ["openFile"] }),
      );
      const file = save ? picked.filePath : picked.filePaths?.[0];
      if (picked.canceled || !file || r.disposed) return;
      const entry = grant(r, file);
      await fileGrant(r, entry.id);
      if (save && fs.existsSync(file))
        r.rights.get(entry.id).version = readGranted(r.rights.get(entry.id)).version;
      return entry;
    }
    case "readText": {
      const right = await fileGrant(r, p.id),
        read = readGranted(right);
      right.version = read.version;
      return read.text;
    }
    case "writeText": {
      if (
        typeof p.content !== "string" ||
        Buffer.byteLength(p.content) > MAX_TEXT ||
        p.content.includes("\0")
      )
        throw fail("Invalid text content.");
      const right = await fileGrant(r, p.id);
      return inOrder(right.file, async () => {
        if (r.disposed) throw fail("Workspace changed.", 409);
        if (right.version !== null) {
          if (!fs.existsSync(right.file) || readGranted(right).version !== right.version)
            throw fail("File changed on disk.", 409);
          const tmp = path.join(path.dirname(right.file), ".tex-studio-" + randomUUID());
          try {
            fs.writeFileSync(tmp, p.content, { flag: "wx", mode: fs.statSync(right.file).mode });
            fs.renameSync(tmp, right.file);
          } finally {
            fs.rmSync(tmp, { force: true });
          }
        } else fs.writeFileSync(right.file, p.content, { flag: "wx" });
        right.version = createHash("sha256").update(p.content).digest("hex");
      });
    }
    case "menu": {
      if (
        !Array.isArray(p.bindings) ||
        p.bindings.length > 128 ||
        p.bindings.some(
          (binding) =>
            typeof binding?.id !== "string" ||
            !Array.isArray(binding.keys) ||
            !binding.keys.length ||
            binding.keys.length > 9 ||
            binding.keys.some((key) => typeof key !== "string" || key.length > 12),
        ) ||
        !Array.isArray(p.groups) ||
        p.groups.length > 16 ||
        p.groups.some(
          (g) =>
            typeof g.label !== "string" ||
            !Array.isArray(g.items) ||
            g.items.length > 512 ||
            g.items.some(
              (i) =>
                typeof i.id !== "string" ||
                typeof i.label !== "string" ||
                typeof i.enabled !== "boolean",
            ),
        )
      )
        throw fail("Invalid menu.");
      r.menu = p;
      if (windows.size === 1 || r.window.isFocused()) installActiveMenu(r);
      return;
    }
    case "dirty":
      r.dirty = p.dirty === true;
      return;
    case "sendEditor": {
      const target = openWindow(r.root);
      const handleId = p.draft?.document?.handle?.id;
      if (r.rights.has(handleId)) target.rights.set(handleId, { ...r.rights.get(handleId) });
      return transferEditor(r, target, p.draft);
    }
    case "receiveEditor": {
      const t = [...transfers.values()].find((item) => item.target === r);
      if (t) send(r, { type: "transfer", key: t.key, value: t.draft });
      return;
    }
    case "editorReceived": {
      const t = transfers.get(p.key);
      if (t?.target !== r) throw fail("Unknown editor transfer.", 403);
      t.finish(p.accepted === true);
      return;
    }
    case "terminalOpen": {
      if (!validId(p.id) || r.terminals.has(p.id) || r.terminals.size >= 32)
        throw fail("Terminal is unavailable.");
      const handle = Promise.resolve().then(() =>
        openPty({ root: r.root }, p.options, (event) => {
          send(r, { type: "terminal", id: p.id, event });
          if (event.type === "exit") r.terminals.delete(p.id);
        }),
      );
      r.terminals.set(p.id, handle);
      try {
        await handle;
      } catch (error) {
        r.terminals.delete(p.id);
        throw error;
      }
      return;
    }
    case "terminalWrite":
    case "terminalAck":
    case "terminalResize":
    case "terminalClose": {
      const op = r.terminals.get(p.id);
      if (!op) {
        if (key === "terminalClose" || key === "terminalAck") return;
        throw fail("Unknown terminal.");
      }
      const pty = await op;
      if (key === "terminalWrite") {
        if (!(p.bytes instanceof Uint8Array) || p.bytes.length > 128 * 1024)
          throw fail("Invalid terminal input.");
        return pty.write(p.bytes);
      }
      if (key === "terminalAck") return pty.ack(p.bytes);
      if (key === "terminalResize") return pty.resize(p.cols, p.rows);
      r.terminals.delete(p.id);
      return pty.close();
    }
    default:
      throw fail("Unknown Studio operation.", 404);
  }
}
function validId(id) {
  return typeof id === "string" && /^[a-zA-Z0-9-]{1,80}$/.test(id);
}
const mutating = new Set([
  "files.change",
  "git.change",
  "git.checkout",
  "search.replace",
  "domain.edit",
  "domain.design",
  "domain.library",
  "domain.submitJob",
  "extensions.recommend",
]);
function registerIpc() {
  ipcMain.on("studio:bootstrap", (event) => {
    try {
      const r = byFrame(event);
      event.returnValue = {
        binding: r.binding,
        kind: r.root ? "project" : "empty",
        fullscreen: r.window.isFullScreen(),
      };
    } catch {
      event.returnValue = null;
    }
  });
  ipcMain.on("studio:abort", (event, binding, id) => {
    try {
      const r = byFrame(event);
      if (r.binding === binding) r.requests.get(id)?.abort();
    } catch {
      // The old renderer may have already lost its binding.
    }
  });
  ipcMain.handle("studio:request", async (event, binding, method, params = {}, id) => {
    let r, controller, onAbort;
    try {
      r = byFrame(event);
      if (r.binding !== binding || r.disposed) throw fail("Workspace changed.", 409);
      if (
        typeof method !== "string" ||
        method.length > 64 ||
        (id && (!validId(id) || r.requests.has(id))) ||
        !params ||
        typeof params !== "object" ||
        Array.isArray(params) ||
        serialize(params).length > 64 * 1024 * 1024
      )
        throw fail("Invalid Studio request.");
      controller = new AbortController();
      if (id) r.requests.set(id, controller);
      const call = () => dispatch(r, method, params, controller.signal);
      const work = mutating.has(method) ? inOrder(r.root, call) : call();
      const aborted = new Promise((_, reject) => {
        onAbort = () => reject(fail("Operation cancelled.", 499));
        controller.signal.addEventListener("abort", onAbort, { once: true });
      });
      const result = await Promise.race([work, aborted]);
      return { ok: true, value: result };
    } catch (error) {
      const status =
        error.status ??
        (error.code === "CONFLICT"
          ? 409
          : method === "files.read" && error.code === "ENOENT"
            ? 404
            : 400);
      if (status !== 499) {
        debugLog.warn("ipc", `${method} failed`, {
          status,
          error: String(error.message),
        });
      }
      return {
        ok: false,
        status,
        error: String(error.message),
      };
    } finally {
      if (onAbort) controller.signal.removeEventListener("abort", onAbort);
      if (id && controller && r?.requests.get(id) === controller) r.requests.delete(id);
    }
  });
}
function cliFolder(argv, workingDirectory = process.cwd()) {
  const i = argv.indexOf("--workspace");
  return i >= 0 && argv[i + 1] ? lookupRoot(path.resolve(workingDirectory, argv[i + 1])) : null;
}
function acquireStudioLock(folder) {
  const profile = app.getPath("userData");
  const lockDirectory = path.join(app.getPath("appData"), "Tex Studio");
  fs.mkdirSync(lockDirectory, { recursive: true, mode: 0o700 });
  // Electron binds the lock to userData at acquisition. All Studio profiles share this lock.
  app.setPath("userData", lockDirectory);
  try {
    return app.requestSingleInstanceLock({ folder });
  } finally {
    app.setPath("userData", profile);
  }
}
export async function runDesktop({ initialFolder = cliFolder(process.argv), onReady } = {}) {
  const startup = initialFolder;
  if (!acquireStudioLock(startup)) {
    app.quit();
    return;
  }
  app.setName("Tex Studio");
  const debugConfig = setupDebugSwitches(app);
  debugEnabled = debugConfig.enabled;
  debugLog = createDebugLogger(debugConfig.studioLog);
  attachProcessDebug(debugLog);
  debugLog.info("main", "startup", {
    pid: process.pid,
    initialFolder: startup,
    userData: app.getPath("userData"),
    logsDir: debugConfig.logsDir,
    chromiumLog: debugConfig.chromiumLog,
    cdpPort: debugConfig.port,
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    node: process.versions.node,
    platform: process.platform,
    arch: process.arch,
  });
  const pending = [];
  const open = (file) => {
    if (app.isReady() && recents) openWindow(file);
    else pending.push(file);
  };
  app.on("second-instance", (_event, argv, cwd, data) => {
    debugLog.info("main", "second-instance", { folder: data?.folder ?? null, cwd });
    try {
      open(data?.folder || cliFolder(argv, cwd));
    } catch (error) {
      debugLog.error("main", "second-instance failed", error);
      dialog.showErrorBox("Tex Studio", error.message);
    }
  });
  app.on("open-file", (event, file) => {
    event.preventDefault();
    debugLog.info("main", "open-file", { file });
    try {
      open(lookupRoot(file));
    } catch (error) {
      debugLog.error("main", "open-file failed", error);
      dialog.showErrorBox("Tex Studio", error.message);
    }
  });
  await app.whenReady();
  debugLog.info("main", "app ready");
  if (app.dock && process.defaultApp)
    app.dock.setIcon(path.join(desktop, "assets", "TexStudio.png"));
  recents = new Recents(app.getPath("userData"));
  const python = pythonExecutable();
  process.env.PATH = withPythonPath(python, process.env).PATH;
  pool = new SidecarPool({ python, cwd: app.getPath("home") });
  protocol.handle("studio", serveAsset);
  const workbenchPermission = (wc, permission) =>
    wc &&
    windows.has(wc.id) &&
    wc.getURL() === appUrl &&
    ["clipboard-sanitized-write", "fullscreen", "pointerLock"].includes(permission);
  session.defaultSession.setPermissionCheckHandler(
    (wc, permission, origin, details) =>
      !!workbenchPermission(wc, permission) &&
      !details.embeddingOrigin &&
      [appUrl, "studio://app"].includes(origin),
  );
  session.defaultSession.setPermissionRequestHandler((wc, permission, cb, details) =>
    cb(
      !!workbenchPermission(wc, permission) &&
        details.isMainFrame &&
        details.requestingUrl === appUrl,
    ),
  );
  allowedMethods = new Set(JSON.parse(fs.readFileSync(path.join(renderer, "routes.json"), "utf8")));
  registerIpc();
  const record = openWindow(startup);
  for (const file of pending) openWindow(file);
  app.on("activate", () => {
    debugLog.info("main", "activate", { windowCount: windows.size });
    if (!windows.size) openWindow();
  });
  app.on("window-all-closed", () => {
    debugLog.info("main", "window-all-closed");
    if (process.platform !== "darwin") app.quit();
  });
  let cleaned = false;
  app.on("before-quit", (event) => {
    if (cleaned) return;
    event.preventDefault();
    if (quitting) return;
    for (const current of windows.values()) if (!canLeave(current)) return;
    quitting = true;
    debugLog.info("main", "before-quit");
    void Promise.allSettled([...windows.values()].map(dispose))
      .then(() => pool.close())
      .finally(() => {
        debugLog.info("main", "shutdown complete");
        debugLog.close();
        cleaned = true;
        app.quit();
      });
  });
  await onReady?.({ record, openWindow, switchFolder, windows, pool, send, debugLog });
}
