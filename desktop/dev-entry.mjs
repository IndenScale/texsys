import { app } from "electron";
import { useDevelopmentRenderer } from "./main/paths.mjs";
import { runDesktop } from "./main/index.mjs";
import { developmentReloads } from "./main/dev-reload.mjs";

export async function runDevelopment(directory) {
  useDevelopmentRenderer(directory);
  let reloads,
    queued = false;
  process.on("message", (message) => {
    if (message?.type === "quit") app.quit();
    if (message?.type !== "rebuild") return;
    if (reloads) void reloads.changed(message.cssOnly === true);
    else queued = true;
  });
  process.on("disconnect", () => app.quit());
  await runDesktop({
    onReady: async ({ windows }) => {
      reloads = developmentReloads(windows);
      app.once("will-quit", () => reloads.close());
      if (queued) await reloads.changed(false);
    },
  });
}
