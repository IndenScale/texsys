import { webWelcomeFiles } from "./welcome-files";

export type WorkspaceKind = "project" | "empty";

// Renderer components can display or pass back a reference. Only its issuing host opens it.
export type LocalFile = { readonly kind: "file"; readonly name: string };
export type LocalFolder = { readonly kind: "directory"; readonly name: string };
export type LocalEntry = LocalFolder | LocalFile;
export type RecentLocalEntry = { id: string; handle: LocalEntry };

export interface WelcomeFiles {
  pickFolder(): Promise<LocalFolder | undefined>;
  pickFile(): Promise<LocalFile | undefined>;
  pickSave(suggestedName: string): Promise<LocalFile | undefined>;
  requestAccess(entry: LocalEntry, mode: "read" | "readwrite"): Promise<boolean>;
  sameEntry(first: LocalEntry, second: LocalEntry): Promise<boolean>;
  readText(file: LocalFile): Promise<string>;
  writeText(file: LocalFile, value: string): Promise<void>;
  readExcludes(folder: LocalFolder): Promise<(relative: string) => boolean>;
  listFolder(
    folder: LocalFolder,
    parent: string,
    excluded: (relative: string) => boolean,
  ): Promise<LocalEntry[]>;
  resolve(folder: LocalFolder, entry: LocalEntry): Promise<string[] | null>;
  childFolder(folder: LocalFolder, name: string): Promise<LocalFolder>;
  recents(): Promise<RecentLocalEntry[]>;
  remember(entry: LocalEntry): Promise<RecentLocalEntry[]>;
  forget(id: string): Promise<RecentLocalEntry[]>;
}

export type NativeMenuGroup = {
  label: string;
  items: {
    id: string;
    label: string;
    enabled: boolean;
    checked?: boolean;
    separator?: boolean;
    keys?: string[];
  }[];
};
export interface WorkspaceHost {
  readonly native?: boolean;
  setMenu?(menu: { groups: NativeMenuGroup[]; locale: string }): Promise<void>;
  setDirty?(dirty: boolean): Promise<void>;
  initialKind(): WorkspaceKind;
  newWindow(): Promise<void>;
  openProject(): Promise<void>;
  files: WelcomeFiles;
  /** Resolves only once the receiving renderer has accepted the draft. */
  sendEditor(workspace: WorkspaceKind, value: unknown): Promise<void>;
  receiveEditor(receive: (value: unknown) => void): (() => void) | undefined;
}

const prefix = "texsys:editor:";

export const webWorkspaceHost: WorkspaceHost = {
  initialKind() {
    const requested = new URLSearchParams(window.location.search).get("workspace");
    const fallback = document.querySelector<HTMLMetaElement>(
      'meta[name="tex-studio-workspace"]',
    )?.content;
    return (requested ?? fallback) === "empty" ? "empty" : "project";
  },
  async newWindow() {
    window.open("/?workspace=empty", "_blank", "noopener");
  },
  async openProject() {
    window.location.assign("/?workspace=project");
  },
  files: webWelcomeFiles,
  sendEditor(workspace, value) {
    const token = crypto.randomUUID();
    const url = new URL(window.location.href);
    url.searchParams.set("workspace", workspace);
    url.hash = new URLSearchParams({ editor: token }).toString();
    const child = window.open(url, "_blank", "popup");
    if (!child) return Promise.reject(new Error("浏览器阻止了新窗口。"));
    return new Promise<void>((resolve, reject) => {
      let delivered = false;
      const stop = () => {
        window.clearTimeout(timer);
        window.removeEventListener("message", message);
      };
      const message = (event: MessageEvent) => {
        if (
          event.origin !== window.location.origin ||
          event.source !== child ||
          event.data?.token !== token
        )
          return;
        switch (event.data.type) {
          case prefix + "ready":
            try {
              child.postMessage({ type: prefix + "data", token, value }, window.location.origin);
              delivered = true;
            } catch {
              stop();
              reject(new Error("新窗口无法读取此编辑器。"));
            }
            break;
          case prefix + "received":
            if (!delivered) return;
            stop();
            resolve();
            break;
          case prefix + "rejected":
            stop();
            reject(new Error("新窗口无法读取此编辑器。"));
            break;
        }
      };
      const timer = window.setTimeout(() => {
        stop();
        reject(new Error("新窗口未确认接收，原编辑器已保留。"));
      }, 30000);
      window.addEventListener("message", message);
    });
  },
  receiveEditor(receive) {
    const transfer = new URLSearchParams(window.location.hash.slice(1)).get("editor");
    const opener = window.opener;
    if (!transfer || !opener) return;
    const origin = window.location.origin;
    const stop = () => window.removeEventListener("message", message);
    const message = (event: MessageEvent) => {
      if (
        event.origin !== origin ||
        event.source !== opener ||
        event.data?.token !== transfer ||
        event.data.type !== prefix + "data"
      )
        return;
      let result = "received";
      try {
        receive(event.data.value);
      } catch {
        result = "rejected";
      }
      const url = new URL(window.location.href);
      url.hash = "";
      window.history.replaceState(window.history.state, "", url);
      opener.postMessage({ type: prefix + result, token: transfer }, origin);
      window.opener = null;
      stop();
    };
    window.addEventListener("message", message);
    opener.postMessage({ type: prefix + "ready", token: transfer }, origin);
    return stop;
  },
};
