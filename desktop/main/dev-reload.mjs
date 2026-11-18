import { appUrl } from "./protocol.mjs";

// A running PTY belongs to the current renderer view. A clean view can reload
// on the next check after its terminal closes and its pending edits are saved.
export function developmentReloads(windows) {
  const pending = new Set();
  let timer,
    busy = false;
  async function apply() {
    if (busy) return;
    busy = true;
    try {
      for (const r of [...pending]) {
        const win = r.window;
        if (r.disposed || win.isDestroyed() || !windows.has(win.webContents.id)) {
          pending.delete(r);
          continue;
        }
        const wc = win.webContents;
        if (r.dirty || r.terminals.size || wc.isLoadingMainFrame() || wc.getURL() !== appUrl)
          continue;
        const ready = await wc
          .executeJavaScript(
            'window.dispatchEvent(new Event("texsys:development-reload", {cancelable: true}))',
          )
          .catch(() => false);
        if (!ready || r.dirty || r.disposed || r.terminals.size || win.isDestroyed()) continue;
        pending.delete(r);
        wc.reloadIgnoringCache();
      }
    } finally {
      busy = false;
      if (!pending.size) {
        clearInterval(timer);
        timer = undefined;
      }
    }
  }
  return {
    async changed(cssOnly) {
      for (const r of windows.values()) {
        if (r.disposed || r.window.isDestroyed()) continue;
        const wc = r.window.webContents;
        if (cssOnly && wc.getURL() === appUrl && !wc.isLoadingMainFrame()) {
          // Swapping the stylesheet preserves React state, Monaco and PTY views.
          await wc
            .executeJavaScript(
              '(() => { const old = document.querySelector("link[rel=stylesheet]"); if (!old) return; const fresh = old.cloneNode(); fresh.href = new URL("studio.css?dev=" + Date.now(), location.href).href; fresh.onload = () => old.remove(); fresh.onerror = () => fresh.remove(); old.after(fresh); })()',
            )
            .catch(() => {});
          continue;
        }
        pending.add(r);
      }
      if (pending.size && !timer)
        timer = setInterval(() => {
          void apply();
        }, 700);
      await apply();
    },
    close() {
      pending.clear();
      clearInterval(timer);
    },
  };
}
