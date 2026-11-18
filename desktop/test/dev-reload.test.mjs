import test from "node:test";
import assert from "node:assert/strict";
import { setTimeout as delay } from "node:timers/promises";
import { developmentReloads } from "../main/dev-reload.mjs";
import { appUrl } from "../main/protocol.mjs";

function windowRecord(id) {
  const scripts = [];
  const wc = {
    id,
    scripts,
    ready: true,
    reloads: 0,
    getURL: () => appUrl,
    isLoadingMainFrame: () => false,
    executeJavaScript(script) {
      scripts.push(script);
      return Promise.resolve(this.ready);
    },
    reloadIgnoringCache() {
      ++this.reloads;
    },
  };
  return {
    window: { webContents: wc, isDestroyed: () => false },
    dirty: false,
    terminals: new Map(),
  };
}

test("CSS swaps preserve a dirty editor, while JS waits for a clean editor, idle agent and closed PTY", async (t) => {
  const active = windowRecord(1),
    clean = windowRecord(2);
  const a = active.window.webContents,
    b = clean.window.webContents;
  const reload = developmentReloads(
    new Map([
      [a.id, active],
      [b.id, clean],
    ]),
  );
  t.after(() => reload.close());
  active.dirty = true;
  active.terminals.set("pty", {});
  await reload.changed(true);
  assert.match(a.scripts[0], /link\[rel=stylesheet\]/);
  assert.equal(a.reloads, 0);
  await reload.changed(false);
  assert.equal(a.reloads, 0);
  assert.equal(b.reloads, 1);
  active.dirty = false;
  a.ready = false;
  await delay(800);
  assert.equal(a.scripts.length, 1);
  active.terminals.clear();
  await delay(800);
  assert.match(a.scripts.at(-1), /texsys:development-reload/);
  assert.equal(a.reloads, 0);
  a.ready = true;
  await delay(800);
  assert.equal(a.reloads, 1);
  assert.equal(b.reloads, 1);
});

test("reload drops a disposed window and rechecks dirty state after asking the renderer", async (t) => {
  const record = windowRecord(1),
    wc = record.window.webContents;
  const windows = new Map([[wc.id, record]]);
  const reload = developmentReloads(windows);
  t.after(() => reload.close());
  wc.executeJavaScript = async () => {
    record.dirty = true;
    return true;
  };
  await reload.changed(false);
  assert.equal(wc.reloads, 0);
  record.disposed = true;
  await delay(800);
  assert.equal(wc.reloads, 0);
});
