import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { pythonExecutable, repo } from "../paths.mjs";

function texsysLspCandidates() {
  const candidates = [{ command: "texsys", args: ["lsp"] }];
  try {
    const py = pythonExecutable();
    if (py) candidates.push({ command: py, args: ["-m", "texsys", "lsp"] });
  } catch {
    // Ignore invalid TEXSYS_PYTHON override during static catalog construction.
  }
  return candidates;
}

/**
 * Built-in LSP server catalog modeled after VS Code / Zed defaults.
 * Multiple servers can match the same language (e.g. basedpyright + ruff for Python).
 */
export const BUILTIN_SERVERS = [
  {
    id: "texsys",
    name: "Texsys Language Server",
    languages: ["json", "toml"],
    priority: 110,
    candidates: texsysLspCandidates(),
  },
  {
    id: "basedpyright",
    name: "BasedPyright",
    languages: ["python"],
    priority: 100,
    candidates: [
      { command: "basedpyright-langserver", args: ["--stdio"] },
      { command: "pyright-langserver", args: ["--stdio"] },
      { command: "pylsp", args: [] },
    ],
    settings: {
      basedpyright: {
        analysis: {
          autoSearchPaths: true,
          useLibraryCodeForTypes: true,
          diagnosticMode: "openFilesOnly",
        },
      },
      python: {
        analysis: {
          autoSearchPaths: true,
          useLibraryCodeForTypes: true,
          diagnosticMode: "openFilesOnly",
        },
      },
    },
  },
  {
    id: "ruff",
    name: "Ruff",
    languages: ["python"],
    priority: 80,
    candidates: [{ command: "ruff", args: ["server"] }],
    initializationOptions: {
      settings: {
        organizeImports: true,
        fixAll: true,
      },
    },
  },
  {
    id: "typescript",
    name: "TypeScript",
    languages: ["typescript", "javascript"],
    priority: 100,
    candidates: [
      { command: "typescript-language-server", args: ["--stdio"] },
      { command: "vtsls", args: ["--stdio"] },
    ],
  },
  {
    id: "taplo",
    name: "Taplo (TOML)",
    languages: ["toml"],
    priority: 100,
    candidates: [{ command: "taplo", args: ["lsp", "stdio"] }],
  },
  {
    id: "yaml",
    name: "YAML",
    languages: ["yaml"],
    priority: 100,
    candidates: [{ command: "yaml-language-server", args: ["--stdio"] }],
  },
  {
    id: "marksman",
    name: "Marksman (Markdown)",
    languages: ["markdown"],
    priority: 90,
    candidates: [{ command: "marksman", args: ["server"] }],
  },
  {
    id: "bash",
    name: "Bash",
    languages: ["shell"],
    priority: 90,
    candidates: [{ command: "bash-language-server", args: ["start"] }],
  },
  {
    id: "clangd",
    name: "clangd",
    languages: ["c", "cpp"],
    priority: 100,
    candidates: [{ command: "clangd", args: [] }],
  },
  {
    id: "rust-analyzer",
    name: "rust-analyzer",
    languages: ["rust"],
    priority: 100,
    candidates: [{ command: "rust-analyzer", args: [] }],
  },
  {
    id: "gopls",
    name: "gopls",
    languages: ["go"],
    priority: 100,
    candidates: [{ command: "gopls", args: [] }],
  },
];

function isExecutable(filePath) {
  try {
    const stat = fs.statSync(filePath);
    if (!stat.isFile()) return false;
    if (process.platform === "win32") return true;
    fs.accessSync(filePath, fs.constants.X_OK);
    return true;
  } catch {
    return false;
  }
}

function searchDirs(workspaceRoot) {
  const venvBin = process.platform === "win32" ? "Scripts" : "bin";
  const dirs = [];
  const push = (dir) => {
    if (dir && !dirs.includes(dir)) dirs.push(dir);
  };
  if (workspaceRoot) {
    push(path.join(workspaceRoot, ".venv", venvBin));
    push(path.join(workspaceRoot, "node_modules", ".bin"));
  }
  push(path.join(repo, ".venv", venvBin));
  push(path.join(repo, "node_modules", ".bin"));
  const envPath = process.env.PATH ?? "";
  for (const part of envPath.split(path.delimiter)) push(part);
  push(path.join(os.homedir(), ".local", "bin"));
  push(path.join(os.homedir(), ".cargo", "bin"));
  if (process.platform === "darwin") {
    push("/opt/homebrew/bin");
    push("/usr/local/bin");
  }
  return dirs;
}

export function resolveExecutable(command, workspaceRoot) {
  if (!command || typeof command !== "string") return null;
  if (path.isAbsolute(command)) return isExecutable(command) ? command : null;
  const exts =
    process.platform === "win32"
      ? (process.env.PATHEXT ?? ".EXE;.CMD;.BAT").split(";").filter(Boolean)
      : [""];
  for (const dir of searchDirs(workspaceRoot)) {
    for (const ext of exts) {
      const candidate = path.join(dir, command + ext);
      if (isExecutable(candidate)) return candidate;
    }
  }
  return null;
}

function readJsonFile(filePath) {
  try {
    const raw = fs.readFileSync(filePath, "utf8");
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : null;
  } catch {
    return null;
  }
}

function userConfigPath() {
  const configHome = process.env.XDG_CONFIG_HOME;
  return path.join(
    configHome && path.isAbsolute(configHome) ? configHome : path.join(os.homedir(), ".config"),
    "texsys",
    "lsp.json",
  );
}

/**
 * Load effective LSP server specifications by combining built-in defaults,
 * user config (~/.config/texsys/lsp.json), workspace config (<root>/.texstudio/lsp.json),
 * and optional programmatic overrides (used in tests).
 */
export function resolveServerSpecs(workspaceRoot, overrideConfig = null) {
  const byId = new Map();
  for (const spec of BUILTIN_SERVERS) {
    byId.set(spec.id, { ...spec, enabled: true, source: "builtin" });
  }

  const layers = [
    { data: readJsonFile(userConfigPath()), source: "user" },
    workspaceRoot
      ? {
          data: readJsonFile(path.join(workspaceRoot, ".texstudio", "lsp.json")),
          source: "workspace",
        }
      : null,
    overrideConfig ? { data: overrideConfig, source: "override" } : null,
  ].filter((layer) => layer?.data);

  for (const { data, source } of layers) {
    const servers = data.servers;
    if (!servers || typeof servers !== "object" || Array.isArray(servers)) continue;
    for (const [id, raw] of Object.entries(servers)) {
      if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
      const existing = byId.get(id);
      const languages = Array.isArray(raw.languages)
        ? raw.languages.filter((lang) => typeof lang === "string" && lang.trim())
        : (existing?.languages ?? []);
      const candidates =
        typeof raw.command === "string"
          ? [{ command: raw.command, args: Array.isArray(raw.args) ? raw.args.map(String) : [] }]
          : (existing?.candidates ?? []);
      byId.set(id, {
        id,
        name: typeof raw.name === "string" ? raw.name : (existing?.name ?? id),
        languages,
        priority: typeof raw.priority === "number" ? raw.priority : (existing?.priority ?? 90),
        candidates,
        env:
          raw.env && typeof raw.env === "object" ? { ...existing?.env, ...raw.env } : existing?.env,
        initializationOptions:
          raw.initializationOptions !== undefined
            ? raw.initializationOptions
            : existing?.initializationOptions,
        settings:
          raw.settings && typeof raw.settings === "object"
            ? { ...existing?.settings, ...raw.settings }
            : existing?.settings,
        enabled: typeof raw.enabled === "boolean" ? raw.enabled : (existing?.enabled ?? true),
        source,
      });
    }
  }

  const resolved = [];
  for (const spec of byId.values()) {
    if (!spec.enabled || !spec.languages.length) continue;
    let found = null;
    for (const candidate of spec.candidates) {
      const executable = resolveExecutable(candidate.command, workspaceRoot);
      if (executable) {
        found = { command: executable, args: candidate.args ?? [] };
        break;
      }
    }
    resolved.push({
      ...spec,
      available: Boolean(found),
      command: found?.command ?? null,
      args: found?.args ?? [],
    });
  }
  resolved.sort((a, b) => b.priority - a.priority || a.id.localeCompare(b.id));
  return resolved;
}
