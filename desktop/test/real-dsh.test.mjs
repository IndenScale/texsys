import test from "node:test";
import { managedRuntime } from "../main/agent/common.mjs";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { execFile } from "node:child_process";
import { promisify } from "node:util";
import { fileURLToPath } from "node:url";
const exec = promisify(execFile);
const runner = fileURLToPath(new URL("./fixtures/dsh-conversation.mjs", import.meta.url));
const installed =
  managedRuntime()?.dsh ??
  (process.env.PATH ?? "")
    .split(path.delimiter)
    .filter(path.isAbsolute)
    .map((dir) => path.join(dir, "dsh"))
    .find((file) => fs.existsSync(file));
test(
  "installed DeepSeek Harness streams a reply through the desktop host using an isolated loopback provider",
  { skip: installed ? false : "DeepSeek Harness executable is not installed" },
  async (t) => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "tex-dsh-integration-"));
    t.after(() => fs.rmSync(tmp, { force: true, recursive: true }));
    await exec(process.execPath, [runner, installed], {
      timeout: 75000,
      env: {
        HOME: tmp,
        DSH_HOME: path.join(tmp, ".dsh"),
        XDG_CONFIG_HOME: path.join(tmp, ".config"),
        XDG_CACHE_HOME: path.join(tmp, ".cache"),
        XDG_STATE_HOME: path.join(tmp, ".state"),
        PATH: [path.dirname(process.execPath), path.dirname(installed), "/usr/bin", "/bin"].join(
          path.delimiter,
        ),
        NO_PROXY: "127.0.0.1,localhost",
        CI: "1",
        LANG: "en_US.UTF-8",
      },
    });
  },
);
