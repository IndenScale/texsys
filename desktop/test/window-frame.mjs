// Native frame geometry and hit targets cannot be checked in a simulated DOM.
import { app } from "electron";
import assert from "node:assert/strict";
import { once } from "node:events";
import { execFile, execFileSync } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { runDesktop } from "../main/index.mjs";

const profile = fs.mkdtempSync(path.join(os.tmpdir(), "tex-studio-frame-"));
app.setPath("userData", profile);
process.env.XDG_CONFIG_HOME = path.join(profile, "config");
process.env.XDG_STATE_HOME = path.join(profile, "state");
process.env.XDG_CACHE_HOME = path.join(profile, "cache");
process.env.DSH_HOME = path.join(profile, "dsh");
app.once("quit", () => fs.rmSync(profile, { recursive: true, force: true }));
const timer = setTimeout(() => {
  console.error("Native title bar test timed out");
  app.exit(1);
}, 40000);
async function verify({ record }) {
  const win = record.window;
  const evaluate = (code) => win.webContents.executeJavaScript(code);
  for (let i = 0; i < 200 && !record.menu; i++) await delay(50);
  assert.ok(record.menu);
  win.show();
  win.focus();
  const geometry = () =>
    evaluate(`(() => {
    const rect=selector=>{const e=document.querySelector(selector);if(!e)return null;const r=e.getBoundingClientRect();return {left:r.left,top:r.top,right:r.right,bottom:r.bottom,width:r.width,height:r.height,region:getComputedStyle(e).webkitAppRegion};};
    return {title:rect(".studio-titlebar"),reserve:rect(".window-controls-reserve,.window-caption-reserve"),center:rect(".command-center-button"),layout:rect(".titlebar-layout"),settings:rect(".settings-trigger")};
  })()`);
  for (const width of [1000, 650]) {
    win.setSize(width, 650);
    await delay(120);
    const g = await geometry();
    const nativeFrame = win.getBounds().height - win.getContentBounds().height;
    assert.ok(nativeFrame <= 2, "second native title row: " + nativeFrame);
    assert.equal(g.title.top, 0);
    assert.equal(g.title.height, 32);
    assert.equal(g.title.region, "drag");
    assert.equal(g.settings.region, "no-drag");
    assert.ok(g.center.width > 50 && g.center.right <= g.layout.left + 1);
    assert.ok(g.layout.right <= g.settings.left + 1);
    if (process.platform === "darwin") {
      const origin = win.getWindowButtonPosition();
      assert.deepEqual(origin, { x: 12, y: 10 });
      assert.ok(g.reserve.left <= origin.x && g.reserve.right > origin.x + 50);
    }
    console.log(
      "Single title row",
      width,
      "pt wide, title",
      g.title.height,
      "pt, OS frame overhead",
      nativeFrame,
      "pt.",
    );
  }
  win.setSize(1150, 750);
  await delay(200);
  if (process.platform === "darwin" && process.env.TEXSYS_FRAME_NATIVE_DRAG === "1") {
    app.focus({ steal: true });
    win.setAlwaysOnTop(true);
    try {
      win.setBounds({ x: 130, y: 105, width: 1000, height: 650 }, false);
      await delay(600);
      const before = win.getBounds();
      const source = win.getMediaSourceId().split(":")[1];
      const point = await evaluate(`(() => {
        const y = 15;
        for (let x=145;x<innerWidth-180;x+=3) {
          const hit=document.elementFromPoint(x,y);
          if (hit?.matches(".titlebar-leading,.studio-titlebar")) return {x,y};
        }
        throw new Error("No draggable part of the titlebar.");
      })()`);
      const dx = 64,
        dy = 42;
      // Run asynchronously to leave the AppKit mouse event loop available.
      const native = fileURLToPath(new URL("./drag-titlebar.swift", import.meta.url));
      await promisify(execFile)(
        "/usr/bin/swift",
        [
          native,
          String(process.pid),
          source,
          String(before.x + point.x),
          String(before.y + point.y),
          String(dx),
          String(dy),
        ],
        { timeout: 12000 },
      );
      await delay(320);
      const after = win.getBounds();
      assert.ok(
        Math.abs(after.x - before.x - dx) <= 2 && Math.abs(after.y - before.y - dy) <= 2,
        `Native window did not follow the drag: ${JSON.stringify({ before, after, point })}`,
      );
      console.log("Native drag verified", JSON.stringify({ before, after }));
    } finally {
      win.setAlwaysOnTop(false);
    }
  }
  if (process.env.TEXSYS_FRAME_SCREENSHOT && process.platform === "darwin") {
    const source = win.getMediaSourceId().split(":")[1];
    execFileSync("/usr/sbin/screencapture", [
      "-x",
      "-o",
      "-l",
      source,
      process.env.TEXSYS_FRAME_SCREENSHOT,
    ]);
  }
  const press = async (selector) => {
    const { x, y } = await evaluate(
      `(()=>{const r=document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect();return {x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)}})()`,
    );
    for (const type of ["mouseDown", "mouseUp"])
      win.webContents.sendInputEvent({ type, x, y, button: "left", clickCount: 1 });
    await delay(150);
  };
  await press(".command-center-button");
  assert.ok(await evaluate('!!document.querySelector(".command-center.is-open")'));
  win.webContents.sendInputEvent({ type: "keyDown", keyCode: "Escape" });
  win.webContents.sendInputEvent({ type: "keyUp", keyCode: "Escape" });
  const toggle = ".titlebar-layout button";
  const before = await evaluate(`document.querySelector('${toggle}').getAttribute('aria-pressed')`);
  await press(toggle);
  assert.notEqual(
    await evaluate(`document.querySelector('${toggle}').getAttribute('aria-pressed')`),
    before,
  );
  const entered = once(win, "enter-full-screen");
  win.setFullScreen(true);
  await entered;
  await delay(200);
  assert.equal((await geometry()).reserve.width, 0);
  const left = once(win, "leave-full-screen");
  win.setFullScreen(false);
  await left;
  await delay(200);
  assert.ok((await geometry()).reserve.width > 0);
  console.log(
    "Native controls, dragging region, command center, layout control and fullscreen geometry verified.",
  );
}
void runDesktop({ onReady: verify }).then(
  () => {
    clearTimeout(timer);
    app.quit();
  },
  (error) => {
    console.error(error);
    app.exit(1);
  },
);
