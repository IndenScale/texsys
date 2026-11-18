import { readWorkspaceExcludes } from "./file-excludes";
import type { WelcomeFiles } from "./workspace-host";

// Browser-granted handles belong to the welcome workspace, outside the Studio project's API.
export type LocalFolder = FileSystemDirectoryHandle & {
  values(): AsyncIterable<LocalEntry>;
};
export type LocalEntry = LocalFolder | FileSystemFileHandle;
type Access = {
  requestPermission(options: { mode: "read" | "readwrite" }): Promise<PermissionState>;
};

type BrowserPickers = Window & {
  showDirectoryPicker?(options: { mode: "read" }): Promise<LocalFolder>;
  showOpenFilePicker?(): Promise<FileSystemFileHandle[]>;
  showSaveFilePicker?(options: { suggestedName: string }): Promise<FileSystemFileHandle>;
};

export async function requestFileAccess(entry: LocalEntry, mode: "read" | "readwrite") {
  return (await (entry as LocalEntry & Access).requestPermission({ mode })) === "granted";
}

export async function readLocalText(handle: FileSystemFileHandle) {
  const file = await handle.getFile();
  if (file.size > 1024 * 1024) throw new Error("文件超过 1 MiB，暂不提供文本编辑。");
  const bytes = await file.arrayBuffer();
  try {
    const value = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes);
    if (value.includes("\0")) throw new Error();
    return value;
  } catch {
    throw new Error("该文件不能以 UTF-8 文本编辑。");
  }
}

export async function listLocalFolder(
  folder: LocalFolder,
  parent: string,
  excluded: (relative: string) => boolean,
) {
  const entries: LocalEntry[] = [];
  for await (const entry of folder.values()) {
    if (excluded(parent ? parent + "/" + entry.name : entry.name)) continue;
    entries.push(entry);
  }
  return entries.sort((a, b) =>
    a.kind === b.kind
      ? a.name.localeCompare(b.name, undefined, { numeric: true })
      : a.kind === "directory"
        ? -1
        : 1,
  );
}

export type RecentLocalEntry = { id: string; handle: LocalEntry };
const recentKey = "recent";

async function recentStorage<T>(
  mode: IDBTransactionMode,
  run: (store: IDBObjectStore) => IDBRequest<T>,
) {
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open("tex-studio-welcome", 1);
    request.onupgradeneeded = () => request.result.createObjectStore("handles");
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction("handles", mode);
      const request = run(tx.objectStore("handles"));
      tx.oncomplete = () => resolve(request.result);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

export async function readLocalRecents(): Promise<RecentLocalEntry[]> {
  return (await recentStorage("readonly", (store) => store.get(recentKey))) ?? [];
}

export async function rememberLocalEntry(handle: LocalEntry): Promise<RecentLocalEntry[]> {
  const previous = await readLocalRecents();
  const same = await Promise.all(
    previous.map((item) => item.handle.isSameEntry(handle).catch(() => false)),
  );
  const existing = previous.find((_, index) => same[index]);
  const next = [
    { id: existing?.id ?? crypto.randomUUID(), handle },
    ...previous.filter((_, index) => !same[index]),
  ].slice(0, 8);
  await recentStorage("readwrite", (store) => store.put(next, recentKey));
  return next;
}

export async function forgetLocalEntry(id: string): Promise<RecentLocalEntry[]> {
  const next = (await readLocalRecents()).filter((item) => item.id !== id);
  await recentStorage("readwrite", (store) => store.put(next, recentKey));
  return next;
}

export const webWelcomeFiles: WelcomeFiles = {
  async pickFolder() {
    const pickers = window as BrowserPickers;
    if (!pickers.showDirectoryPicker) throw new Error("此浏览器不支持打开本地文件夹。");
    return pickers.showDirectoryPicker({ mode: "read" });
  },
  async pickFile() {
    const pickers = window as BrowserPickers;
    if (!pickers.showOpenFilePicker) throw new Error("此浏览器不支持打开本地文件。");
    const [file] = await pickers.showOpenFilePicker();
    return file;
  },
  async pickSave(suggestedName) {
    const pickers = window as BrowserPickers;
    if (!pickers.showSaveFilePicker) throw new Error("此浏览器不支持保存本地文件。");
    return pickers.showSaveFilePicker({ suggestedName });
  },
  requestAccess(entry, mode) {
    return requestFileAccess(entry as LocalEntry, mode);
  },
  sameEntry(first, second) {
    return (first as LocalEntry).isSameEntry(second as LocalEntry);
  },
  readText(file) {
    return readLocalText(file as FileSystemFileHandle);
  },
  async writeText(file, value) {
    const writer = await (file as FileSystemFileHandle).createWritable();
    try {
      await writer.write(value);
      await writer.close();
    } catch (error) {
      await writer.abort().catch(() => {});
      throw error;
    }
  },
  readExcludes(folder) {
    return readWorkspaceExcludes(folder as LocalFolder);
  },
  listFolder(folder, parent, excluded) {
    return listLocalFolder(folder as LocalFolder, parent, excluded);
  },
  resolve(folder, entry) {
    return (folder as LocalFolder).resolve(entry as LocalEntry);
  },
  childFolder(folder, name) {
    return (folder as LocalFolder).getDirectoryHandle(name);
  },
  recents: readLocalRecents,
  remember(entry) {
    return rememberLocalEntry(entry as LocalEntry);
  },
  forget: forgetLocalEntry,
};
