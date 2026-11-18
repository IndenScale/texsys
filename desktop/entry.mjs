import { app, dialog } from "electron";
import { runDesktop } from "./main/index.mjs";
const renderer =
  !app.isPackaged && process.send && process.argv.find((arg) => arg.startsWith("--dev-renderer="));
const started = renderer
  ? import("./dev-entry.mjs").then(({ runDevelopment }) =>
      runDevelopment(renderer.slice("--dev-renderer=".length)),
    )
  : runDesktop();
started.catch((error) => {
  dialog.showErrorBox("Tex Studio", error.message);
  app.exit(1);
});
