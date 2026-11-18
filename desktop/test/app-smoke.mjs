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
        await render(local, 'localStorage.setItem("texsys.studio.locale","en")');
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
          local,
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
          "PASS: native menu and picker, plain folder, two languages, independent and shared workspaces, Python check and preview, recent folder switch, new empty window and last-lease cleanup.",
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
