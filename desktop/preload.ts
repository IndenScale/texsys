import { contextBridge, ipcRenderer } from "electron";
import { studioRoutes } from "../src/texsys/assets/studio/studio-routes";

if (process.isMainFrame) {
  const info = ipcRenderer.sendSync("studio:bootstrap");
  const invoke = async (method: string, params: unknown = {}, id?: string) => {
    const reply = await ipcRenderer.invoke("studio:request", info.binding, method, params, id);
    return reply;
  };
  const operations = Object.fromEntries(
    Object.keys(studioRoutes).map((method) => [
      method,
      (params: unknown, id?: string) => invoke(method, params, id),
    ]),
  );
  const actions = [
    "newWindow",
    "openFolder",
    "cloneRepository",
    "closeFolder",
    "selectProject",
    "openSubproject",
    "initProject",
    "closeWindow",
    "toggleFullscreen",
    "openProjectFile",
    "openRecent",
    "recents",
    "pickFile",
    "pickSave",
    "readText",
    "writeText",
    "remember",
    "forget",
    "sendEditor",
    "receiveEditor",
    "editorReceived",
    "menu",
    "dirty",
    "terminalOpen",
    "terminalWrite",
    "terminalResize",
    "terminalAck",
    "terminalClose",
  ];
  const workspace = Object.fromEntries(
    actions.map((key) => [key, (params?: unknown) => invoke("workspace." + key, params)]),
  );
  contextBridge.exposeInMainWorld("studioHost", {
    version: 1,
    info: { kind: info.kind, platform: process.platform, fullscreen: info.fullscreen },
    operations,
    workspace,
    abort: (id: string) => ipcRenderer.send("studio:abort", info.binding, id),
    subscribe: (fn: (event: unknown) => void) => {
      const listener = (_event: unknown, binding: string, data: unknown) => {
        if (binding === info.binding) fn(data);
      };
      ipcRenderer.on("studio:event", listener);
      return () => ipcRenderer.removeListener("studio:event", listener);
    },
  });
}
