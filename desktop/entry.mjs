import { app, dialog } from "electron";
import { runDesktop } from "./main/index.mjs";
runDesktop().catch((error) => {
  dialog.showErrorBox("Tex Studio", error.message);
  app.exit(1);
});
