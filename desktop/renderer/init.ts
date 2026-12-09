import { startStudio as startWorkbench } from "../../src/texsys/assets/studio/host";
import { StudioRequestError, type StudioHost } from "../../src/texsys/assets/studio/studio-host";
import { localizeError } from "../../src/texsys/assets/studio/i18n";
import type { WorkbenchPlugin } from "../../src/texsys/assets/studio/sdk";
import type {
  LocalEntry,
  RecentLocalEntry,
  WorkspaceKind,
} from "../../src/texsys/assets/studio/workspace-host";
import type {
  LspStreamEvent,
  TerminalEvents,
  TerminalStart,
} from "../../src/texsys/assets/studio/studio-streams";
import type { StudioMethod } from "../../src/texsys/assets/studio/studio-routes";

type Ref = LocalEntry & { id?: string };
type Reply = { ok: true; value: unknown } | { ok: false; status: number; error: string };
type Event =
  | { type: "windowFrame"; fullscreen: boolean }
  | { type: "command"; id: string; shortcut?: boolean }
  | { type: "transfer"; value: unknown; key: string }
  | { type: "lsp"; event: LspStreamEvent }
  | {
      type: "terminal";
      id: string;
      event:
        | { type: "data"; bytes: Uint8Array }
        | { type: "ready"; pid: number; shell: string; commandLine: string }
        | { type: "exit"; code: number }
        | { type: "error"; message: string };
    };
type NativeBridge = {
  info: { kind: WorkspaceKind; platform: string; fullscreen: boolean };
  version: number;
  operations: Record<StudioMethod, (params: unknown, id: string) => Promise<Reply>>;
  workspace: Record<string, (params?: unknown) => Promise<Reply>>;
  subscribe(fn: (event: Event) => void): () => void;
  abort(id: string): void;
};
function value<T>(reply: Reply): T {
  if (!reply.ok) throw new StudioRequestError(localizeError(reply.error), reply.status);
  return reply.value as T;
}
export function startStudio(plugins: WorkbenchPlugin[]) {
  const native = (window as Window & { studioHost?: NativeBridge }).studioHost;
  if (native?.version !== 1) throw new Error("Incompatible Tex Studio desktop preload.");
  const action = async <T = void>(name: string, params?: unknown) =>
    value<T>(await native.workspace[name](params));
  const terminalEvents = new Map<string, TerminalEvents>();
  const lspListeners = new Set<(event: LspStreamEvent) => void>();
  let receive: ((value: unknown) => void) | undefined;
  const setFrame = (fullscreen: boolean) => {
    document.documentElement.classList.toggle("native-fullscreen", fullscreen);
    window.dispatchEvent(new Event("texsys:window-frame"));
  };
  setFrame(native.info.fullscreen);
  native.subscribe((message) => {
    if (message.type === "windowFrame") {
      setFrame(message.fullscreen);
      return;
    }
    if (message.type === "command")
      window.dispatchEvent(new CustomEvent("texsys:desktop-command", { detail: message }));
    if (message.type === "transfer" && receive) {
      let accepted = false;
      try {
        receive(message.value);
        accepted = true;
      } finally {
        void action("editorReceived", { key: message.key, accepted });
      }
    }
    if (message.type === "lsp") {
      for (const listener of lspListeners) listener(message.event);
      return;
    }
    if (message.type !== "terminal") return;
    const events = terminalEvents.get(message.id);
    if (!events) return;
    const event = message.event;
    if (event.type === "ready") events.ready(event);
    if (event.type === "data")
      events.data(new Uint8Array(event.bytes), () => {
        void action("terminalAck", { id: message.id, bytes: event.bytes.length }).catch(() => {});
      });
    if (event.type === "exit") {
      events.exit(event.code);
      terminalEvents.delete(message.id);
    }
    if (event.type === "error") events.error(event.message);
  });
  const workspace: StudioHost["workspace"] = {
    initialKind: () => native.info.kind,
    newWindow: () => action("newWindow"),
    openProject: () => action("openFolder"),
    cloneRepository: (url) =>
      action<{ canceled: boolean; path?: string }>("cloneRepository", { url }),
    closeProject: () => action("closeFolder"),
    selectProject: (relativePath) =>
      action<{ path: string }>("selectProject", { path: relativePath }),
    openSubproject: (relativePath, newWindow) =>
      action("openSubproject", { path: relativePath, newWindow }),
    initProject: (relativePath) =>
      action<{ path: string; created: string[] }>("initProject", { path: relativePath }),
    closeWindow: () => action("closeWindow"),
    toggleFullscreen: () => action("toggleFullscreen"),
    openProjectFile: () => action<string | undefined>("openProjectFile"),
    setMenu: (menu) => action("menu", menu),
    setDirty: (dirty) => action("dirty", { dirty }),
    sendEditor: (_workspace, draft) => action("sendEditor", { draft }),
    receiveEditor(fn) {
      receive = fn;
      void action("receiveEditor");
      return () => {
        if (receive === fn) receive = undefined;
      };
    },
    files: {
      pickFile: () => action("pickFile"),
      pickSave: (name) => action("pickSave", { name }),
      openRecentFolder: (entry) => action("openRecent", { id: (entry as Ref).id }),
      async sameEntry(a, b) {
        return (a as Ref).id === (b as Ref).id;
      },
      readText: (file) => action("readText", { id: (file as Ref).id }),
      writeText: (file, content) => action("writeText", { id: (file as Ref).id, content }),
      recents: () => action<RecentLocalEntry[]>("recents"),
      remember: (entry) => action("remember", { id: (entry as Ref).id }),
      forget: (id) => action("forget", { id }),
    },
  };
  const host: StudioHost = {
    workspace,
    streams: {
      htmlPreviewUrl: "studio://preview/html",
      openTerminal(options: TerminalStart, events: TerminalEvents) {
        const id = crypto.randomUUID();
        terminalEvents.set(id, events);
        void action("terminalOpen", { id, options }).catch((e) => {
          terminalEvents.delete(id);
          events.error(e.message);
          events.disconnected();
        });
        let pending = 0;
        return {
          write(bytes) {
            if (!terminalEvents.has(id) || pending + bytes.length > 128 * 1024) return false;
            pending += bytes.length;
            void action("terminalWrite", { id, bytes })
              .catch((e) => events.error(e.message))
              .finally(() => {
                pending -= bytes.length;
              });
            return true;
          },
          resize(cols, rows) {
            void action("terminalResize", { id, cols, rows }).catch(() => {});
          },
          close() {
            terminalEvents.delete(id);
            void action("terminalClose", { id }).catch(() => {});
          },
        };
      },
      subscribeLsp(listener: (event: LspStreamEvent) => void) {
        lspListeners.add(listener);
        return () => {
          lspListeners.delete(listener);
        };
      },
    },
    async request({ method, ...params }, signal) {
      signal?.throwIfAborted();
      const id = crypto.randomUUID(),
        abort = () => native.abort(id);
      signal?.addEventListener("abort", abort, { once: true });
      try {
        const reply = await native.operations[method](params, id);
        signal?.throwIfAborted();
        return value(reply);
      } finally {
        signal?.removeEventListener("abort", abort);
      }
    },
  };
  startWorkbench(
    plugins,
    {
      nativeMenu: native.info.platform === "darwin",
      windowControls: native.info.platform === "darwin" ? "left" : "right",
    },
    host,
  );
}
