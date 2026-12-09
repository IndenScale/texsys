import fs from "node:fs/promises";
import path from "node:path";
import os from "node:os";
import { spawn, execFile } from "node:child_process";
import { promisify } from "node:util";
import { inside } from "./files.mjs";

const runFile = promisify(execFile);
const WINDOW = 128 * 1024;
const CHUNK = 16 * 1024;
let active = 0;
function dimensions(cols, rows) {
  if (
    !Number.isInteger(cols) ||
    cols < 2 ||
    cols > 1000 ||
    !Number.isInteger(rows) ||
    rows < 1 ||
    rows > 1000
  )
    throw new Error("Invalid terminal dimensions.");
}
async function shellFor(profile) {
  if (!["default", "bash", "zsh"].includes(profile))
    throw new Error("The requested terminal shell is unavailable.");
  const configured = process.env.SHELL;
  const name =
    profile === "default" && ["bash", "zsh"].includes(path.basename(configured || ""))
      ? path.basename(configured)
      : profile;
  const names = name === "default" ? ["zsh", "bash"] : [name];
  const candidates = names.flatMap((item) =>
    (process.env.PATH || "/usr/bin:/bin")
      .split(path.delimiter)
      .filter(path.isAbsolute)
      .map((dir) => path.join(dir, item)),
  );
  if (
    profile === "default" &&
    path.isAbsolute(configured || "") &&
    names.includes(path.basename(configured))
  )
    candidates.unshift(configured);
  for (const candidate of candidates) {
    if (
      await fs.access(candidate, fs.constants.X_OK).then(
        () => true,
        () => false,
      )
    )
      return candidate;
  }
  throw new Error("The requested terminal shell is unavailable.");
}

async function findWorkspaceVenv(root) {
  if (!root) return null;
  const binName = process.platform === "win32" ? "Scripts" : "bin";
  for (const dirName of [".venv", "venv"]) {
    const venvDir = path.join(root, dirName);
    const binDir = path.join(venvDir, binName);
    const exists = await fs
      .stat(binDir)
      .then((stat) => stat.isDirectory())
      .catch(() => false);
    if (exists) return { venvDir, binDir };
  }
  return null;
}

function applyWorkspaceVenv(env, venv) {
  if (!venv) return;
  const previous = env.PATH ?? "/usr/bin:/bin";
  const parts = previous.split(path.delimiter).filter((entry) => entry && entry !== venv.binDir);
  env.PATH = [venv.binDir, ...parts].join(path.delimiter);
  env.VIRTUAL_ENV = venv.venvDir;
  delete env.PYTHONHOME;
}

async function shellStartup(shell, directory, env, projectVenv) {
  if (projectVenv) {
    env.TEXSYS_PROJECT_VENV_BIN = projectVenv.binDir;
    env.TEXSYS_PROJECT_VENV_DIR = projectVenv.venvDir;
  }
  const restoreVenv = projectVenv
    ? [
        'if [[ -n "$TEXSYS_PROJECT_VENV_BIN" ]]; then',
        '  export VIRTUAL_ENV="$TEXSYS_PROJECT_VENV_DIR"',
        '  export PATH="$TEXSYS_PROJECT_VENV_BIN${PATH:+:$PATH}"',
        "  unset PYTHONHOME TEXSYS_PROJECT_VENV_BIN TEXSYS_PROJECT_VENV_DIR",
        "fi",
      ]
    : [];
  if (path.basename(shell) === "bash") {
    const rc = path.join(directory, "bashrc");
    await fs.writeFile(
      rc,
      [
        "[[ ! -r ~/.bashrc ]] || source ~/.bashrc",
        ...restoreVenv,
        "_texsys_command_done() { printf '\\033]7777;texsys-command-done\\007'; }",
        "if [[ $(declare -p PROMPT_COMMAND 2>/dev/null) == 'declare -a '* ]]; then",
        "  PROMPT_COMMAND+=(_texsys_command_done)",
        "else",
        '  PROMPT_COMMAND="$PROMPT_COMMAND' + "${PROMPT_COMMAND:+$'\\n'}_texsys_command_done\"",
        "fi",
      ].join("\n"),
    );
    return ["--rcfile", rc, "-i"];
  }
  env.TEXSYS_ZSH_CONFIG = env.ZDOTDIR || env.HOME;
  env.TEXSYS_ZSH_WRAPPER = directory;
  env.ZDOTDIR = directory;
  await fs.writeFile(
    path.join(directory, ".zshenv"),
    [
      'ZDOTDIR="$TEXSYS_ZSH_CONFIG"',
      '[[ ! -r "$ZDOTDIR/.zshenv" ]] || source "$ZDOTDIR/.zshenv"',
      'TEXSYS_ZSH_CONFIG="$ZDOTDIR"',
      'ZDOTDIR="$TEXSYS_ZSH_WRAPPER"',
    ].join("\n"),
  );
  await fs.writeFile(
    path.join(directory, ".zshrc"),
    [
      'ZDOTDIR="$TEXSYS_ZSH_CONFIG"',
      "unset TEXSYS_ZSH_CONFIG TEXSYS_ZSH_WRAPPER",
      '[[ ! -r "$ZDOTDIR/.zshrc" ]] || source "$ZDOTDIR/.zshrc"',
      ...restoreVenv,
      "autoload -Uz add-zsh-hook",
      "_texsys_command_done() { printf '\\033]7777;texsys-command-done\\007'; }",
      "add-zsh-hook precmd _texsys_command_done",
    ].join("\n"),
  );
  return ["-i"];
}

// Job control places background processes in separate groups. Capture the whole
// descendant tree before signalling the shell, while parent identities are intact.
async function descendants(pid) {
  const { stdout } = await runFile("/bin/ps", ["-axo", "pid=,ppid="], {
    timeout: 2000,
    maxBuffer: 32 * 1024 * 1024,
  });
  const children = new Map();
  for (const line of stdout.trim().split("\n")) {
    const [child, parent] = line.trim().split(/\s+/).map(Number);
    if (!children.has(parent)) children.set(parent, []);
    children.get(parent).push(child);
  }
  const tree = [pid];
  for (let i = 0; i < tree.length; i++) tree.push(...(children.get(tree[i]) ?? []));
  return tree.reverse();
}

const signalAll = (pids, signal) => {
  for (const pid of pids)
    try {
      process.kill(pid, signal);
    } catch (error) {
      if (error.code !== "ESRCH") throw error;
    }
};
async function defaultHomeCwd() {
  const home = os.homedir();
  if (
    home &&
    (await fs
      .stat(home)
      .then((stat) => stat.isDirectory())
      .catch(() => false))
  )
    return home;
  return os.tmpdir();
}
export async function openPty(ctx, start, emit) {
  if (!["darwin", "linux"].includes(process.platform))
    throw new Error("Interactive terminals require macOS or Linux.");
  if (!["project", "repository"].includes(start.cwd ?? "project"))
    throw new Error("Invalid terminal starting directory.");
  dimensions(start.cols, start.rows);
  if (
    start.command !== undefined &&
    (typeof start.command !== "string" ||
      start.command.includes("\0") ||
      Buffer.byteLength(start.command) > 32768)
  )
    throw new Error("Invalid terminal command.");
  if (active >= 8) throw new Error("Studio terminal session limit reached.");
  active++;
  let directory;
  let terminal;
  try {
    const api = await import("node-pty");
    const shell = await shellFor(start.shell ?? "default");
    const cwd = ctx.root
      ? start.cwd === "repository"
        ? ((await (await import("./git.mjs")).getRepoRoot(ctx.root)) ?? ctx.root)
        : ctx.root
      : await defaultHomeCwd();
    directory = await fs.mkdtemp(path.join(os.tmpdir(), "texsys-pty-"));
    const env = {
      ...process.env,
      TERM: "xterm-256color",
      COLORTERM: "truecolor",
      HOME: os.homedir(),
    };
    delete env.TEX_STUDIO_TOKEN;
    delete env.ELECTRON_RUN_AS_NODE;
    const projectVenv =
      (await findWorkspaceVenv(ctx.root)) ??
      (cwd !== ctx.root ? await findWorkspaceVenv(cwd) : null);
    applyWorkspaceVenv(env, projectVenv);
    const args = await shellStartup(shell, directory, env, projectVenv);
    if (start.command) args.push("-c", start.command);
    terminal = api.spawn(shell, args, {
      name: env.TERM,
      encoding: null,
      cols: start.cols,
      rows: start.rows,
      cwd,
      env,
    });
    let stopped = false;
    let closing;
    let unacknowledged = 0;
    let queued = Buffer.alloc(0);
    let exitCode;
    let ended = false;
    let resolveDone;
    const done = new Promise((resolve) => {
      resolveDone = resolve;
    });
    function flush() {
      while (!stopped && queued.length && unacknowledged < WINDOW) {
        const length = Math.min(CHUNK, WINDOW - unacknowledged, queued.length);
        const data = queued.subarray(0, length);
        queued = queued.subarray(length);
        unacknowledged += length;
        emit({ type: "data", bytes: new Uint8Array(data) });
      }
      if (!ended && !stopped) {
        if (unacknowledged >= WINDOW) terminal.pause();
        else terminal.resume();
      }
      if (ended && !stopped && !queued.length) {
        stopped = true;
        emit({ type: "exit", code: exitCode });
      }
    }
    terminal.onData((bytes) => {
      if (stopped) return;
      queued = Buffer.concat([queued, Buffer.from(bytes)]);
      flush();
    });
    terminal.onExit(({ exitCode: code, signal }) => {
      ended = true;
      exitCode = signal ? 128 + signal : code;
      active--;
      void fs
        .rm(directory, { recursive: true, force: true })
        .catch(() => {})
        .finally(resolveDone);
      flush();
    });
    emit({
      type: "ready",
      pid: terminal.pid,
      shell: path.basename(shell),
      commandLine: start.command ? `${shell} -i -c ${start.command}` : `${shell} -i`,
      cwd,
    });
    return {
      write(bytes) {
        if (!(bytes instanceof Uint8Array) || bytes.byteLength > WINDOW)
          throw new Error("Terminal input queue exceeded.");
        if (ended || stopped) return;
        terminal.write(Buffer.from(bytes));
      },
      resize(cols, rows) {
        dimensions(cols, rows);
        if (!ended && !stopped) terminal.resize(cols, rows);
      },
      ack(bytes) {
        if (stopped) return;
        if (!Number.isSafeInteger(bytes) || bytes <= 0 || bytes > unacknowledged)
          throw new Error("Invalid terminal output acknowledgement.");
        unacknowledged -= bytes;
        flush();
      },
      close() {
        if (closing) return closing;
        stopped = true;
        if (ended) return done;
        closing = (async () => {
          const pids = await descendants(terminal.pid).catch(() => [terminal.pid]);
          signalAll(pids, "SIGHUP");
          await new Promise((resolve) => setTimeout(resolve, 150));
          signalAll(pids, "SIGKILL");
          terminal.resume();
          await done;
        })();
        return closing;
      },
    };
  } catch (error) {
    active--;
    if (terminal) terminal.kill();
    if (directory) await fs.rm(directory, { recursive: true, force: true });
    throw error;
  }
}

export async function handleTerminal(ctx, method, _query, body = {}) {
  if (method !== "terminal.run" || !ctx.root) throw new Error("Unknown terminal method.");
  const root = ctx.root;
  const boundary = (await (await import("./git.mjs")).getRepoRoot(root).catch(() => null)) ?? root;
  const cwd = await fs.realpath(path.resolve(root, body.cwd ?? ""));
  if (!inside(boundary, cwd) || !(await fs.stat(cwd)).isDirectory())
    throw new Error("终端工作目录不可用，请新建终端。");
  if (typeof (body.command ?? "") !== "string") throw new Error("Invalid terminal command.");
  const command = (body.command ?? "").trim();
  const result = { stdout: "", stderr: "", code: 0, cwd };
  if (!command) return result;
  const temporary = await fs.mkdtemp(path.join(os.tmpdir(), "texsys-command-"));
  try {
    const env = {
      ...process.env,
      GIT_TERMINAL_PROMPT: "0",
      LC_ALL: "en_US.UTF-8",
      TEXSYS_TERMINAL_CWD_FILE: path.join(temporary, "cwd"),
    };
    applyWorkspaceVenv(env, await findWorkspaceVenv(root));
    delete env.TEXSYS_TERMINAL_PREVIOUS_CWD;
    if (body.previousCwd) {
      const previous = await fs.realpath(path.resolve(root, body.previousCwd)).catch(() => null);
      if (previous && inside(boundary, previous) && (await fs.stat(previous)).isDirectory())
        env.TEXSYS_TERMINAL_PREVIOUS_CWD = previous;
    }
    const script =
      'if [ -n "$TEXSYS_TERMINAL_PREVIOUS_CWD" ]; then OLDPWD="$TEXSYS_TERMINAL_PREVIOUS_CWD"; else unset OLDPWD; fi\ntrap \'command pwd -P > "$TEXSYS_TERMINAL_CWD_FILE"\' EXIT\n' +
      command;
    const child = spawn("/bin/sh", ["-c", script], {
      cwd,
      env,
      detached: true,
      stdio: ["ignore", "pipe", "pipe"],
    });
    child.stdout.setEncoding("utf8");
    child.stderr.setEncoding("utf8");
    child.stdout.on("data", (text) => {
      result.stdout = (result.stdout + text).slice(-16384);
    });
    child.stderr.on("data", (text) => {
      result.stderr = (result.stderr + text).slice(-16384);
    });
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      try {
        process.kill(-child.pid, "SIGKILL");
      } catch {
        /* The process may have exited as the timeout fired. */
      }
    }, 30_000);
    try {
      const code = await new Promise((resolve, reject) => {
        child.once("error", reject);
        child.once("close", resolve);
      });
      result.code = timedOut ? 124 : (code ?? 1);
      if (timedOut) result.stderr = "Command timed out after 30 seconds.";
      const finalDir = (
        await fs.readFile(env.TEXSYS_TERMINAL_CWD_FILE, "utf8").catch(() => "")
      ).replace(/\n$/, "");
      if (finalDir) {
        if (
          inside(boundary, finalDir) &&
          (await fs.stat(finalDir).then(
            (s) => s.isDirectory(),
            () => false,
          ))
        )
          result.cwd = finalDir;
        else {
          result.code = 1;
          result.directoryBlocked = true;
        }
      }
      return result;
    } finally {
      clearTimeout(timer);
    }
  } finally {
    await fs.rm(temporary, { recursive: true, force: true });
  }
}
