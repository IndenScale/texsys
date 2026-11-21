import fs from "node:fs";
import path from "node:path";
import { desktop } from "./paths.mjs";

const DEFAULT_PORT = "9229";
const DEFAULT_MAX_BYTES = 5 * 1024 * 1024;
const MAX_LINE_CHARS = 4000;

const ENABLED_VALUES = new Set(["1", "true", "on", "yes"]);
const DISABLED_VALUES = new Set(["0", "false", "off", "no", "none"]);

function parseBoolFlag(raw) {
  if (raw === undefined || raw === null || raw === "") return null;
  const trimmed = String(raw).trim().toLowerCase();
  if (ENABLED_VALUES.has(trimmed)) return true;
  if (DISABLED_VALUES.has(trimmed)) return false;
  return null;
}

function parsePortValue(raw) {
  if (raw === undefined || raw === null || raw === "") return undefined;
  const trimmed = String(raw).trim().toLowerCase();
  if (DISABLED_VALUES.has(trimmed)) return null;
  const num = Number(trimmed);
  if (Number.isInteger(num) && num >= 1 && num <= 65535) return String(num);
  return undefined;
}

function readArgValue(argv, prefix) {
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg.startsWith(prefix + "=")) return arg.slice(prefix.length + 1);
    if (arg === prefix && i + 1 < argv.length) return argv[i + 1];
  }
  return undefined;
}

export function readBuildDebugConfig(configPath = path.join(desktop, "debug-config.json")) {
  if (!configPath || !fs.existsSync(configPath)) return null;
  try {
    const parsed = JSON.parse(fs.readFileSync(configPath, "utf8"));
    if (parsed && typeof parsed === "object") {
      return {
        enabled: typeof parsed.enabled === "boolean" ? parsed.enabled : true,
        port: parsed.port === null ? null : (parsePortValue(parsed.port) ?? DEFAULT_PORT),
      };
    }
  } catch {
    // Ignore malformed build debug metadata and fall back to defaults.
  }
  return null;
}

export function resolveDebugOptions({
  argv = process.argv,
  env = process.env,
  buildConfig = readBuildDebugConfig(),
} = {}) {
  const cliDisabled = argv.includes("--no-debug");
  const cliEnabled = argv.includes("--debug");
  const envEnabled = parseBoolFlag(env?.TEX_STUDIO_DEBUG);

  let enabled;
  if (cliDisabled) enabled = false;
  else if (cliEnabled) enabled = true;
  else if (envEnabled !== null) enabled = envEnabled;
  else if (buildConfig && typeof buildConfig.enabled === "boolean") enabled = buildConfig.enabled;
  else enabled = true;

  if (!enabled) return { enabled: false, port: null };

  const cliPortRaw =
    readArgValue(argv, "--remote-debugging-port") ?? readArgValue(argv, "--debug-port");
  const cliPort = parsePortValue(cliPortRaw);
  const envPort = parsePortValue(env?.TEX_STUDIO_DEBUG_PORT);

  let port;
  if (cliPort !== undefined) port = cliPort;
  else if (envPort !== undefined) port = envPort;
  else if (buildConfig && "port" in buildConfig) port = buildConfig.port;
  else port = DEFAULT_PORT;

  return { enabled: true, port };
}

function rotateIfNeeded(filePath, maxBytes = DEFAULT_MAX_BYTES) {
  try {
    const stat = fs.statSync(filePath, { throwIfNoEntry: false });
    if (!stat || stat.size <= maxBytes) return;
    const ext = path.extname(filePath);
    const prev = ext ? filePath.slice(0, -ext.length) + ".prev" + ext : filePath + ".prev";
    fs.rmSync(prev, { force: true });
    fs.renameSync(filePath, prev);
  } catch {
    // Best-effort log rotation must never block startup.
  }
}

function formatDetail(detail) {
  if (detail === undefined) return "";
  if (detail instanceof Error) return detail.stack || detail.message;
  if (typeof detail === "string") return detail;
  try {
    return JSON.stringify(detail);
  } catch {
    return String(detail);
  }
}

function sanitizeLine(text) {
  const collapsed = String(text).replace(/\r?\n/g, "\\n");
  return collapsed.length > MAX_LINE_CHARS
    ? collapsed.slice(0, MAX_LINE_CHARS) + "...(truncated)"
    : collapsed;
}

export function createDebugLogger(filePath, { maxBytes = DEFAULT_MAX_BYTES } = {}) {
  if (!filePath) {
    return {
      filePath: null,
      logsDir: null,
      log() {},
      info() {},
      warn() {},
      error() {},
      close() {},
    };
  }
  const logsDir = path.dirname(filePath);
  let fd = null;
  try {
    fs.mkdirSync(logsDir, { recursive: true, mode: 0o700 });
    rotateIfNeeded(filePath, maxBytes);
    fd = fs.openSync(filePath, "a", 0o600);
  } catch {
    fd = null;
  }

  const write = (level, scope, message, detail) => {
    if (fd === null) return;
    const suffix = detail !== undefined ? " " + formatDetail(detail) : "";
    const line = `${new Date().toISOString()} [${level}] [${scope}] ${sanitizeLine(message + suffix)}\n`;
    try {
      fs.writeSync(fd, line, undefined, "utf8");
    } catch {
      // Never throw from logging.
    }
  };

  return {
    filePath,
    logsDir,
    log: write,
    info: (scope, message, detail) => write("INFO", scope, message, detail),
    warn: (scope, message, detail) => write("WARN", scope, message, detail),
    error: (scope, message, detail) => write("ERROR", scope, message, detail),
    close() {
      if (fd === null) return;
      const current = fd;
      fd = null;
      try {
        fs.closeSync(current);
      } catch {
        // Ignore close errors during shutdown.
      }
    },
  };
}

export function setupDebugSwitches(
  app,
  { userData, argv = process.argv, env = process.env, buildConfig = readBuildDebugConfig() } = {},
) {
  const options = resolveDebugOptions({ argv, env, buildConfig });
  if (!options.enabled) {
    return {
      enabled: false,
      logsDir: null,
      studioLog: null,
      chromiumLog: null,
      port: null,
    };
  }
  const base = userData || app.getPath("userData");
  const logsDir = path.join(base, "logs");
  const studioLog = path.join(logsDir, "studio.log");
  const chromiumLog = path.join(logsDir, "chromium.log");
  try {
    fs.mkdirSync(logsDir, { recursive: true, mode: 0o700 });
    rotateIfNeeded(chromiumLog);
  } catch {
    // Continue even if log directory creation fails.
  }

  if (!app.commandLine.hasSwitch("enable-logging")) {
    app.commandLine.appendSwitch("enable-logging", "file");
    app.commandLine.appendSwitch("log-file", chromiumLog);
  }

  let port = null;
  if (app.commandLine.hasSwitch("remote-debugging-port")) {
    port = app.commandLine.getSwitchValue("remote-debugging-port") || null;
  } else if (options.port) {
    app.commandLine.appendSwitch("remote-debugging-port", options.port);
    if (!app.commandLine.hasSwitch("remote-debugging-address")) {
      app.commandLine.appendSwitch("remote-debugging-address", "127.0.0.1");
    }
    port = options.port;
  }

  return { enabled: true, logsDir, studioLog, chromiumLog, port };
}

export function attachProcessDebug(logger) {
  if (!logger?.filePath) return () => {};
  const onUncaught = (error, origin) => {
    logger.error("process", `uncaughtException (${origin})`, error);
  };
  const onRejection = (reason) => {
    logger.error("process", "unhandledRejection", reason);
  };
  process.on("uncaughtExceptionMonitor", onUncaught);
  process.on("unhandledRejection", onRejection);
  return () => {
    process.off("uncaughtExceptionMonitor", onUncaught);
    process.off("unhandledRejection", onRejection);
  };
}

function normalizeConsoleArgs(args) {
  const first = args[0];
  if (first && typeof first === "object" && "message" in first) {
    const levelMap = { debug: "DEBUG", info: "INFO", warning: "WARN", error: "ERROR" };
    return {
      level: levelMap[first.level] || String(first.level || "INFO").toUpperCase(),
      message: first.message,
      sourceId: first.sourceId || "",
      lineNumber: first.lineNumber ?? 0,
    };
  }
  const [, rawLevel, message, lineNumber, sourceId] = args;
  const legacyMap = ["DEBUG", "INFO", "WARN", "ERROR"];
  return {
    level: legacyMap[rawLevel] || "INFO",
    message: String(message ?? ""),
    sourceId: sourceId || "",
    lineNumber: lineNumber ?? 0,
  };
}

export function attachWindowDebug(win, logger, { root = null } = {}) {
  if (!logger?.filePath) return;
  const winId = win.id;
  const wcId = win.webContents.id;
  const tag = `win:${winId}/wc:${wcId}`;
  logger.info(tag, "created", { root });

  win.on("ready-to-show", () => logger.info(tag, "ready-to-show"));
  win.on("show", () => logger.info(tag, "show", { bounds: win.getBounds() }));
  win.on("focus", () => logger.info(tag, "focus"));
  win.on("blur", () => logger.info(tag, "blur"));
  win.on("unresponsive", () => logger.warn(tag, "window unresponsive"));
  win.on("responsive", () => logger.info(tag, "window responsive"));
  win.on("closed", () => logger.info(tag, "closed"));

  const wc = win.webContents;
  wc.on("preload-error", (_event, script, error) => {
    logger.error(tag, `preload-error (${script})`, error);
  });
  wc.on("console-message", (...args) => {
    const { level, message, sourceId, lineNumber } = normalizeConsoleArgs(args);
    const loc = sourceId ? ` (${sourceId}:${lineNumber})` : "";
    logger.log(level, `${tag}:console`, `${message}${loc}`);
  });
  wc.on("render-process-gone", (_event, details) => {
    logger.error(tag, "render-process-gone", details);
  });
  wc.on("did-fail-load", (_event, code, desc, url, isMainFrame) => {
    logger.error(tag, "did-fail-load", { code, desc, url, isMainFrame });
  });
  wc.on("did-finish-load", () => {
    logger.info(tag, "did-finish-load", { url: wc.getURL() });
  });
}
