// Run with Electron itself. Keep menus, recents and example changes in a temporary profile.
import { app, dialog, Menu } from "electron";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { repo, pythonExecutable } from "../main/paths.mjs";
import { managedRuntime } from "../main/agent/common.mjs";
import { runDesktop } from "../main/index.mjs";

const directory = fs.mkdtempSync(path.join(os.tmpdir(), "tex-studio-desktop-"));
app.setPath("userData", path.join(directory, "profile"));
process.env.XDG_CONFIG_HOME = path.join(directory, "config");
process.env.XDG_STATE_HOME = path.join(directory, "state");
process.env.XDG_CACHE_HOME = path.join(directory, "cache");
process.env.DSH_HOME = path.join(directory, "dsh");
const ordinary = fs.mkdirSync(path.join(directory, "ordinary"), { recursive: true });
const project = path.join(directory, "station");
fs.cpSync(path.join(repo, "examples/hvac-dynamic-station"), project, {
  recursive: true,
  filter: (file) => path.basename(file) !== "build",
});
const manifest = path.join(project, "texsys.toml");
fs.writeFileSync(
  manifest,
  fs
    .readFileSync(manifest, "utf8")
    .replaceAll("../../packages/", path.join(repo, "packages") + "/"),
);
execFileSync(pythonExecutable(), [
  "-I",
  "-c",
  "import sys; from pathlib import Path; from texsys.dependencies import lock_project; lock_project(Path(sys.argv[1]))",
  project,
]);
fs.writeFileSync(path.join(ordinary, "hello.txt"), "hello desktop\n");
app.on("web-contents-created", (_event, wc) => {
  wc.on("preload-error", (_e, _script, error) => console.error("Preload error", error));
  wc.on("console-message", (event) => {
    if (event.level === "error") console.error("Renderer:", event.message);
  });
  wc.on("render-process-gone", (_e, details) => console.error("Renderer exited", details));
});
const timeout = setTimeout(() => {
  console.error("Desktop acceptance timed out.");
  app.exit(1);
}, 120000);
let status = 0;
app.on("will-quit", () => {
  clearTimeout(timeout);
});
app.on("quit", () => {
  try {
    fs.rmSync(directory, { recursive: true, force: true });
  } catch {
    // Electron may still hold cached files until the process exits.
  }
  process.exitCode = status;
});
async function until(check, description) {
  for (let i = 0; i < 400; i++) {
    if (await check()) return;
    await delay(50);
  }
  throw new Error("Timed out waiting for " + description);
}
const render = (r, code) => r.window.webContents.executeJavaScript(code);
const call = (r, method, query = {}, body) =>
  render(
    r,
    `window.studioHost.operations[${JSON.stringify(method)}](${JSON.stringify({ query, body })}, crypto.randomUUID())`,
  );
function key(record, keyCode, modifiers = []) {
  record.window.webContents.sendInputEvent({ type: "keyDown", keyCode, modifiers });
  record.window.webContents.sendInputEvent({ type: "keyUp", keyCode, modifiers });
}
const primary = process.platform === "darwin" ? "meta" : "control";
const tabCount = (record) =>
  render(record, 'document.querySelectorAll(".core-editor-groups [role=tab]").length');
const hasBinding = (record, id) => record.menu?.bindings.some((binding) => binding.id === id);
const editorGroups = (record) =>
  render(record, 'document.querySelectorAll(".core-editor-groups [data-editor-group]").length');

async function main() {
  let provider;
  try {
    if (managedRuntime()) {
      const { startLoopbackProvider } = await import("./fixtures/loopback-conversation.mjs");
      provider = await startLoopbackProvider({
        home: directory,
        dshHome: process.env.DSH_HOME,
        config: path.join(process.env.XDG_CONFIG_HOME, "texsys/studio-agents.json"),
      });
    }
    await runDesktop({
      initialFolder: null,
      onReady: async ({ record, openWindow, windows, pool }) => {
        const win = record.window;
        await until(() => record.menu, "empty workbench and native menu");
        assert.equal(await render(record, "window.studioHost.info.kind"), "empty");
        assert.equal(win.webContents.getURL(), "studio://app/");
        assert.equal(await render(record, "typeof window.require"), "undefined");
        assert.equal(pool.entries.size, 0);
        assert.match(await render(record, "document.body.innerText"), /欢迎/);
        assert.ok(
          hasBinding(record, "document.close"),
          "close editor bound in the windowed welcome workbench",
        );
        const closeItem = Menu.getApplicationMenu()
          .items.flatMap((group) => group.submenu?.items ?? [])
          .find((item) => item.label === "关闭当前文档");
        assert.equal(
          closeItem?.accelerator,
          process.platform === "darwin"
            ? "Command+W"
            : process.platform === "win32"
              ? "Ctrl+F4"
              : "Ctrl+W",
        );
        await until(() => win.isFocused(), "focused test window");
        const togglePanel = async (id, label, keyCode, modifiers, accelerator) => {
          const nativeItem = Menu.getApplicationMenu()
            .items.flatMap((group) => group.submenu?.items ?? [])
            .find((item) => item.label === label.replace("切换", ""));
          const binding = record.menu.bindings.find((binding) => binding.id === id);
          assert.ok(binding);
          assert.equal(nativeItem?.accelerator, accelerator);
          const button = `document.querySelector(${JSON.stringify(`.titlebar-layout [aria-label="${label}"]`)})`;
          const pressed = () => render(record, `${button}.getAttribute("aria-pressed")`);
          const original = await pressed();
          const point = await render(
            record,
            `(() => {
            const rect = ${button}.getBoundingClientRect();
            return { x: Math.floor(rect.x + rect.width / 2), y: Math.floor(rect.y + rect.height / 2) };
          })()`,
          );
          win.webContents.sendInputEvent({ type: "mouseMove", ...point });
          await until(async () => {
            const keys = await render(
              record,
              `Array.from(
              document.getElementById(${button}.getAttribute("aria-describedby"))?.querySelectorAll("kbd") ?? [],
              (key) => key.textContent
            )`,
            );
            return keys.join() === binding.keys.join();
          }, `tooltip for ${label}`);
          key(record, keyCode, modifiers);
          await until(async () => (await pressed()) !== original, `show or hide ${label}`);
          key(record, keyCode, modifiers);
          await until(async () => (await pressed()) === original, `restore ${label}`);
        };
        await togglePanel(
          "view.agent",
          "切换智能体面板",
          "B",
          process.platform === "darwin" ? ["alt", "meta"] : ["control", "alt"],
          process.platform === "darwin" ? "Alt+Command+B" : "Ctrl+Alt+B",
        );
        await togglePanel(
          "view.bottom",
          "切换底部面板",
          "J",
          [primary],
          process.platform === "darwin" ? "Command+J" : "Ctrl+J",
        );
        await render(record, 'document.querySelector(".core-editor-groups [role=tab]").focus()');
        key(record, "W", [primary]);
        await until(
          async () => (await tabCount(record)) === 0,
          "closing Welcome with the keyboard",
        );
        assert.equal(win.isDestroyed(), false, "closing an editor keeps the window");
        key(record, "T", [primary, "shift"]);
        await until(
          async () => (await tabCount(record)) === 1,
          "reopening Welcome with the keyboard",
        );
        key(record, "N", [primary]);
        await until(async () => (await tabCount(record)) === 2, "creating an untitled editor");
        await until(() => hasBinding(record, "editors.split"), "split binding");
        key(record, String.fromCharCode(92), [primary]);
        await until(async () => (await editorGroups(record)) === 2, "splitting the active editor");
        await until(() => hasBinding(record, "editors.focus1"), "editor group bindings");
        key(record, "1", [primary]);
        await until(
          () =>
            render(
              record,
              `document.querySelector('[data-editor-group="primary"]').classList.contains("is-focused")`,
            ),
          "focus first editor group",
        );
        key(record, "K", [primary]);
        key(record, "W");
        await until(
          async () => (await tabCount(record)) === 1,
          "closing the active editor group with a chord",
        );
        key(record, "K", [primary]);
        key(record, "W", [primary]);
        await until(
          async () => (await tabCount(record)) === 0,
          "closing all editor groups with a chord",
        );
        key(record, "T", [primary, "shift"]);
        await until(
          async () => (await tabCount(record)) === 1,
          "restoring Welcome before the transfer test",
        );
        assert.equal(
          await render(record, 'typeof window.studioHost.operations["domain.fileMetadata"]'),
          "undefined",
        );
        // The preview must keep its opaque origin even after replacing contents with the editor buffer.
        const previewFrame = await render(
          record,
          `new Promise((resolve,reject)=>{
          const frame=document.createElement("iframe");
          frame.sandbox="allow-scripts";
          frame.src="studio://preview/html";
          const timer=setTimeout(()=>reject(new Error("HTML preview handshake failed")),8000);
          const onMessage=event=>{
            if(event.source!==frame.contentWindow)return;
            if(event.data?.type==="texsys:html-preview-ready"){
              frame.contentWindow.postMessage({type:"texsys:html-preview",content:"<script>parent.postMessage({type:'probe',host:typeof window.studioHost},'*')<"+"/script>"},"*");
            } else if(event.data?.type==="probe"){
              clearTimeout(timer);removeEventListener("message",onMessage);frame.remove();resolve([event.origin,event.data.host]);
            }
          };
          addEventListener("message",onMessage);document.body.append(frame);
        })`,
        );
        assert.deepEqual(previewFrame, ["null", "undefined"]);
        const draft = {
          document: { id: "transfer-test", name: "draft.md", value: "unsaved edit", saved: "" },
          view: { path: "transfer-test" },
        };
        const accepted = await render(
          record,
          `window.studioHost.workspace.sendEditor({draft:${JSON.stringify(draft)}})`,
        );
        assert.equal(accepted.ok, true, JSON.stringify(accepted));
        const moved = [...windows.values()].find((other) => other !== record);
        assert.ok(moved);
        await until(() => moved.dirty, "unsaved editor received in a second window");
        moved.window.destroy();
        win.focus();
        await until(() => win.isFocused(), "returning to the source window");
        // Exercise the native menu action with only the OS picker result substituted.
        const realPicker = dialog.showOpenDialog;
        dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [ordinary] });
        const item = Menu.getApplicationMenu()
          .items.flatMap((m) => m.submenu?.items ?? [])
          .find((m) => m.label.includes("打开文件夹"));
        assert.ok(item, "open folder menu");
        item.click();
        await until(
          () =>
            windows.get(win.webContents.id)?.root === fs.realpathSync(ordinary) &&
            windows.get(win.webContents.id).menu,
          "native open folder",
        );
        dialog.showOpenDialog = realPicker;
        const local = windows.get(win.webContents.id);
        assert.equal(
          (await call(local, "files.read", { path: "hello.txt" })).value.content,
          "hello desktop\n",
        );
        assert.equal(pool.entries.size, 0);
        await until(
          () => local.window.isFocused() && hasBinding(local, "file.open"),
          "focused folder workbench",
        );
        const openFile = path.join(ordinary, "hello.txt");
        dialog.showOpenDialog = async () => ({ canceled: false, filePaths: [openFile] });
        key(local, "O", [primary]);
        const sourceTab = '[data-editor-menu-tab="file:hello.txt"]';
        const openSource = () =>
          render(local, `!!document.querySelector(${JSON.stringify(sourceTab)})`);
        await until(openSource, "native file picker opening a project document");
        dialog.showOpenDialog = realPicker;
        const sourceInput = ".monaco-editor .inputarea, .monaco-editor .native-edit-context";
        await until(
          () => render(local, `!!document.querySelector(${JSON.stringify(sourceInput)})`),
          "source editor",
        );
        await render(local, `document.querySelector(${JSON.stringify(sourceInput)}).focus()`);
        await local.window.webContents.insertText("changed ");
        await until(
          () => local.dirty && hasBinding(local, "document.close"),
          "dirty source document",
        );
        key(local, "W", [primary]);
        const closeDialog = () =>
          render(local, `!!document.querySelector('[aria-label="保存文件更改"]')`);
        await until(closeDialog, "unsaved close confirmation from Monaco");
        await render(
          local,
          `Array.from(document.querySelectorAll('[aria-label="保存文件更改"] button')).find((button) => button.textContent === "取消").click()`,
        );
        await until(
          async () => !(await closeDialog()) && hasBinding(local, "document.close"),
          "cancelled close",
        );
        assert.ok(await openSource(), "cancel keeps the tab");
        key(local, "W", [primary]);
        await until(closeDialog, "second close confirmation");
        await render(
          local,
          `Array.from(document.querySelectorAll('[aria-label="保存文件更改"] button')).find((button) => button.textContent === "放弃更改").click()`,
        );
        await until(async () => !(await openSource()), "discarding the draft closes its tab");
        assert.equal(fs.readFileSync(openFile, "utf8"), "hello desktop\n");

        await until(() => hasBinding(local, "editors.reopen"), "reopen closed source document");
        key(local, "T", [primary, "shift"]);
        await until(openSource, "reopening a project document from disk");
        await until(() => hasBinding(local, "document.close"), "close reopened source document");
        if (process.platform === "darwin") {
          key(local, "F", ["control", "meta"]);
          await until(() => local.window.isFullScreen(), "native fullscreen shortcut");
          await until(
            () => render(local, 'document.documentElement.classList.contains("native-fullscreen")'),
            "fullscreen renderer",
          );
          key(local, "W", [primary]);
          await until(async () => !(await openSource()), "closing the editor in native fullscreen");
          key(local, "F", ["control", "meta"]);
          await until(() => !local.window.isFullScreen(), "leaving native fullscreen");
          await until(
            () =>
              render(local, '!document.documentElement.classList.contains("native-fullscreen")'),
            "windowed renderer",
          );
        }
        key(local, "K", [primary]);
        key(local, "F");
        await until(
          () =>
            windows.get(win.webContents.id)?.root === null && windows.get(win.webContents.id)?.menu,
          "closing the folder without closing the window",
        );
        const emptyAfterClose = windows.get(win.webContents.id);
        assert.equal(await render(emptyAfterClose, "window.studioHost.info.kind"), "empty");
        await render(emptyAfterClose, 'localStorage.setItem("texsys.studio.locale","en")');
        const other = openWindow(project);
        await until(() => other.menu?.locale === "en", "English project workbench");
        const state = await call(other, "domain.state");
        assert.equal(state.value?.project?.name, "hvac-dynamic-station", JSON.stringify(state));
        const unavailable = await call(local, "domain.preview");
        assert.equal(unavailable.ok, false);
        const preview = await call(other, "domain.preview");
        assert.equal(preview.ok, true, JSON.stringify(preview));
        const submitted = await call(
          other,
          "domain.submitJob",
          {},
          {
            plugin: "texsys:hvac",
            action: "check",
            revision: state.value.project.revision,
            options: {},
          },
        );
        assert.equal(submitted.ok, true, JSON.stringify(submitted));
        const id = submitted.value.id ?? submitted.value.job?.id;
        assert.ok(id, JSON.stringify(submitted));
        await until(async () => {
          const reply = await call(other, "domain.state");
          const job = reply.value?.jobs?.find((j) => j.id === id);
          if (!job || ["running", "queued"].includes(job.state)) return false;
          assert.equal(job.state, "completed", JSON.stringify(job));
          assert.equal(job.result.status, "pass");
          return true;
        }, "Python project check");
        if (provider) {
          await provider.verify(async (method, query, body) => {
            const response = await call(other, method, query, body);
            assert.equal(response.ok, true, JSON.stringify(response.error));
            return response.value;
          });
          console.log(
            "PASS: project renderer received the managed DSH reply through Preload IPC and the isolated loopback provider.",
          );
        } else {
          console.log(
            "SKIP: managed DSH unavailable. Install with npm run setup:agent to exercise desktop Agent IPC.",
          );
        }
        const empty = await render(other, "window.studioHost.workspace.newWindow()");
        assert.equal(empty.ok, true);
        await until(
          () => [...windows.values()].some((r) => r.root === null && r.menu?.locale === "en"),
          "new empty English window",
        );
        const recent = await render(other, "window.studioHost.workspace.recents()");
        const folder = recent.value.find((e) => e.handle.name === "station");
        assert.ok(folder);
        void render(
          emptyAfterClose,
          `window.studioHost.workspace.openRecent({id:${JSON.stringify(folder.id)}})`,
        ).catch(() => {});
        await until(
          () =>
            windows.get(win.webContents.id)?.root === fs.realpathSync(project) &&
            windows.get(win.webContents.id).menu,
          "switch via recent project",
        );
        const switched = windows.get(win.webContents.id);
        assert.equal(
          (await call(switched, "domain.state")).value.project.name,
          "hvac-dynamic-station",
        );
        assert.equal(pool.entries.size, 1);
        win.destroy();
        assert.equal(
          (await call(other, "domain.state")).value.project.name,
          "hvac-dynamic-station",
        );
        other.window.destroy();
        await until(() => pool.entries.size === 0, "last project release");
        console.log(
          "PASS: native shortcuts, menu and picker, dirty-editor protection, two languages, project check and preview, workspace switching and last-lease cleanup.",
        );
      },
    });
  } catch (error) {
    status = 1;
    console.error(error);
  } finally {
    await provider?.close();
  }
  if (status) app.exit(status);
  else app.quit();
}
void main();
