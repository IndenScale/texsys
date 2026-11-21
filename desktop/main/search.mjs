import { spawn } from "node:child_process";
import fsSync from "node:fs";
import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { Worker } from "node:worker_threads";
import { changeFile, conflict, readFile, sha } from "./files.mjs";

const SCAN_CONCURRENCY = 32;
const BINARY_PROBE_BYTES = 8192;
const VCS_DIRS = new Set([".git", ".hg", ".svn"]);
const TIMEOUT = "正则搜索超过 15 秒，请简化表达式或缩小文件范围。";
const utf8Decoder = new TextDecoder("utf-8", { fatal: false });
const escape = (s) => s.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&");

let cachedRgPath;
function resolveRipgrep() {
  if (cachedRgPath !== undefined) return cachedRgPath;
  const candidates = [
    process.env.TEXSYS_RG,
    ...(process.env.PATH ?? "")
      .split(path.delimiter)
      .filter(Boolean)
      .map((dir) => path.join(dir, "rg")),
    "/opt/homebrew/bin/rg",
    "/usr/local/bin/rg",
    "/usr/bin/rg",
    path.join(os.homedir(), ".kimi-code", "bin", "rg"),
    path.join(os.homedir(), ".cargo", "bin", "rg"),
  ].filter(Boolean);
  for (const candidate of candidates) {
    try {
      fsSync.accessSync(candidate, fsSync.constants.X_OK);
      cachedRgPath = candidate;
      return cachedRgPath;
    } catch {
      // Try next candidate.
    }
  }
  cachedRgPath = null;
  return null;
}

function toRgGlobs(filter, negate) {
  const prefix = negate ? "!" : "";
  return filter
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean)
    .flatMap((pattern) => {
      if (pattern.endsWith("/")) return [`${prefix}${pattern}**`, `${prefix}**/${pattern}**`];
      if (!/[*?[\]/]/.test(pattern)) return [`${prefix}*${pattern}*`, `${prefix}**/*${pattern}*`];
      if (!pattern.includes("/")) return [`${prefix}${pattern}`, `${prefix}**/${pattern}`];
      return [`${prefix}${pattern}`];
    });
}

function filterPaths(filter) {
  const rules = filter
    .toLowerCase()
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean)
    .map((pattern) => {
      if (!/[*?[]/.test(pattern)) return (name) => name.includes(pattern);
      let source = "";
      for (let i = 0; i < pattern.length; i++) {
        const char = pattern[i];
        if (char === "*") source += ".*";
        else if (char === "?") source += ".";
        else if (char === "[" && pattern.indexOf("]", i + 1) > i + 1) {
          const end = pattern.indexOf("]", i + 1);
          const group = pattern.slice(i + 1, end).replace(/^!/, "^");
          source += "[" + group.replaceAll("\\", "\\\\") + "]";
          i = end;
        } else source += escape(char);
      }
      let regex;
      try {
        regex = new RegExp("^" + source + "$", "u");
      } catch {
        return () => false;
      }
      return (name) => regex.test(name);
    });
  return (name) => !rules.length || rules.some((rule) => rule(name.toLowerCase()));
}

function validate(query, options, replacement) {
  if (typeof query !== "string" || !query || /[\r\n]/.test(query))
    throw new Error("请输入单行搜索内容。");
  for (const key of ["include", "exclude"])
    if (typeof options[key] !== "string") throw new Error("路径筛选必须是文本。");
  for (const key of ["regex", "whole_word", "case_sensitive", "preserve_case"])
    if (typeof options[key] !== "boolean") throw new Error("搜索开关必须是布尔值。");
  if (
    options.paths !== undefined &&
    (!Array.isArray(options.paths) || options.paths.some((item) => typeof item !== "string"))
  )
    throw new Error("替换范围必须是文件路径列表。");
  if (replacement !== undefined && (typeof replacement !== "string" || replacement.includes("\0")))
    throw new Error("替换内容必须是文本。");
}

async function scanWithRipgrep(rgBin, ctx, query, options) {
  if (!ctx.root) {
    return { matches: [], lines: [], versions: {}, scanned: 0, skipped: 0, truncated: false };
  }
  const args = [
    "--json",
    "--color=never",
    "--hidden",
    "--glob=!.git",
    "--glob=!.hg",
    "--glob=!.svn",
    options.case_sensitive ? "--case-sensitive" : "--ignore-case",
  ];
  if (options.regex) {
    args.push("--pcre2");
  } else {
    args.push("--fixed-strings");
  }
  if (options.whole_word) args.push("--word-regexp");
  if (options.include) {
    for (const glob of toRgGlobs(options.include, false)) args.push("--glob", glob);
  }
  if (options.exclude) {
    for (const glob of toRgGlobs(options.exclude, true)) args.push("--glob", glob);
  }
  args.push("--", query);
  if (options.paths?.length) {
    args.push(...options.paths);
  } else {
    args.push(".");
  }

  return await new Promise((resolve, reject) => {
    ctx.signal?.throwIfAborted();
    const child = spawn(rgBin, args, {
      cwd: ctx.root,
      stdio: ["ignore", "pipe", "pipe"],
    });
    const matches = [];
    const lines = [];
    let scanned = 0;
    let remainder = "";
    let stderr = "";
    let timer;

    const cleanup = () => {
      if (timer) clearTimeout(timer);
      ctx.signal?.removeEventListener("abort", onAbort);
    };
    const onAbort = () => {
      child.kill("SIGKILL");
      cleanup();
      reject(ctx.signal.reason);
    };
    ctx.signal?.addEventListener("abort", onAbort, { once: true });
    if (options.regex) {
      timer = setTimeout(() => {
        child.kill("SIGKILL");
        cleanup();
        reject(new Error(TIMEOUT));
      }, 15000);
    }

    const handleLine = (rawJson) => {
      if (!rawJson) return;
      let event;
      try {
        event = JSON.parse(rawJson);
      } catch {
        return;
      }
      if (event.type === "summary") {
        scanned = event.data?.stats?.searches ?? scanned;
        return;
      }
      if (event.type !== "match") return;
      const data = event.data;
      const rawPath = data.path?.text;
      const rawLineText = data.lines?.text;
      if (typeof rawPath !== "string" || typeof rawLineText !== "string") return;
      const relPath = rawPath.replace(/^\.\//, "").split(path.sep).join("/");
      const lineText = rawLineText.replace(/\r?\n$/, "");
      const lineBuf = Buffer.from(lineText, "utf8");
      const points = [...lineText];
      const spans = [];

      for (const sub of data.submatches ?? []) {
        const matchText = lineBuf.subarray(sub.start, sub.end).toString("utf8");
        if (!matchText) continue;
        const start = [...lineBuf.subarray(0, sub.start).toString("utf8")].length;
        const length = [...matchText].length;
        const end = start + length;
        const left = Math.max(0, start - 100);
        const right = Math.max(end + 100, left + 240);
        matches.push({
          path: relPath,
          line: data.line_number,
          column: start + 1,
          end_column: end + 1,
          text: points.slice(left, right).join(""),
          offset: start - left,
          length,
        });
        spans.push({ column: start + 1, end_column: end + 1, length });
      }

      if (spans.length) {
        const start = Math.max(0, spans[0].column - 101);
        const end = Math.min(points.length, Math.max(start + 480, spans[0].end_column - 1));
        const visible = spans
          .filter((span) => span.end_column - 1 <= end)
          .map((span) => ({ ...span, offset: span.column - 1 - start }));
        lines.push({
          path: relPath,
          line: data.line_number,
          text: points.slice(start, end).join(""),
          prefix: start > 0,
          suffix: end < points.length,
          matches: visible,
          count: spans.length,
        });
      }
    };

    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk) => {
      remainder += chunk;
      let idx;
      while ((idx = remainder.indexOf("\n")) !== -1) {
        handleLine(remainder.slice(0, idx));
        remainder = remainder.slice(idx + 1);
      }
    });
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (chunk) => {
      if (stderr.length < 4000) stderr += chunk;
    });
    child.on("error", (error) => {
      cleanup();
      reject(error);
    });
    child.on("close", (code) => {
      cleanup();
      if (remainder.trim()) handleLine(remainder.trim());
      if (code === 0 || code === 1) {
        resolve({ matches, lines, versions: {}, scanned, skipped: 0, truncated: false });
        return;
      }
      if (options.regex && /regex|pcre2|backtrack|error/i.test(stderr)) {
        if (/backtrack|limit/i.test(stderr)) {
          reject(new Error(TIMEOUT));
        } else {
          reject(new Error("正则表达式无效：" + stderr.trim()));
        }
        return;
      }
      // Partial I/O warnings (e.g. broken symlinks or unreadable files) still return matches.
      if (matches.length || code === 2) {
        resolve({ matches, lines, versions: {}, scanned, skipped: 0, truncated: false });
        return;
      }
      reject(new Error(stderr.trim() || `搜索失败 (${code})。`));
    });
  });
}

async function matcher(query, options, onReady) {
  if (options.regex) {
    const { createPCRE2, FLAGS } = await import("pcre2-wasm");
    const engine = await createPCRE2();
    onReady?.();
    let expression = query;
    let flags = FLAGS.UTF | FLAGS.UCP | (options.case_sensitive ? 0 : FLAGS.CASELESS);
    expression = expression.replace(/^\(\?([aiumsx]+)\)/, (all, opts) => {
      if (opts.includes("a")) flags &= ~FLAGS.UCP;
      for (const [letter, flag] of [
        ["i", FLAGS.CASELESS],
        ["m", FLAGS.MULTILINE],
        ["s", FLAGS.DOTALL],
        ["x", FLAGS.EXTENDED],
      ])
        if (opts.includes(letter)) flags |= flag;
      return "";
    });
    if (options.whole_word) expression = "(?<!\\w)(?:" + expression + ")(?!\\w)";
    try {
      const compiled = engine.compile(expression, flags);
      return {
        prefilter: null,
        matches: (line) => compiled.matchAllIterator(line),
        close: () => compiled.destroy(),
      };
    } catch (error) {
      throw new Error("正则表达式无效：" + error.message, { cause: error });
    }
  }
  let expression = escape(query);
  if (options.whole_word) expression = "(?<![\\p{L}\\p{N}_])" + expression + "(?![\\p{L}\\p{N}_])";
  const pattern = new RegExp(expression, options.case_sensitive ? "gu" : "giu");
  const needle = options.case_sensitive ? query : query.toLowerCase();
  return {
    prefilter: options.case_sensitive
      ? (text) => text.includes(needle)
      : (text) => text.toLowerCase().includes(needle),
    *matches(line) {
      for (const entry of line.matchAll(pattern)) yield { match: entry[0], index: entry.index };
    },
    close() {},
  };
}

const titleCase = (text) =>
  text
    .toLowerCase()
    .replace(/(^|[^\p{L}])(\p{L})/gu, (_m, prefix, char) => prefix + char.toUpperCase());

function expand(template, match, options) {
  let result = template;
  if (options.regex) {
    result = template.replace(
      /\$\$|\$(\d+)|\$\{([a-zA-Z_]\w*)\}|\\g<([^>]+)>|\\(\d+)|\\(.)/gs,
      (token, dollar, named, python, short, escaped) => {
        if (token === "$$") return "$";
        if (escaped !== undefined) {
          const char = {
            n: "\n",
            r: "\r",
            t: "\t",
            f: "\f",
            v: "\v",
            a: "\x07",
            b: "\b",
            "\\": "\\",
          }[escaped];
          if (char !== undefined) return char;
          if (/[a-z]/i.test(escaped)) throw new Error("替换表达式无效：" + token);
          return token;
        }
        const key = dollar ?? named ?? python ?? short;
        const groups = /^\d+$/.test(key)
          ? [match.match, ...match.groups]
          : (match.namedGroups ?? {});
        if (!Object.hasOwn(groups, key)) throw new Error("替换表达式无效：" + token);
        return groups[key] ?? "";
      },
    );
  }
  if (options.preserve_case) {
    const original = match.match;
    if (original === original.toUpperCase() && original !== original.toLowerCase())
      result = result.toUpperCase();
    else if (original === original.toLowerCase() && original !== original.toUpperCase())
      result = result.toLowerCase();
    else if (original === titleCase(original)) result = titleCase(result);
  }
  return result;
}

function isBinaryBuffer(buffer, length = buffer.length) {
  const limit = Math.min(length, BINARY_PROBE_BYTES);
  for (let i = 0; i < limit; i++) {
    if (buffer[i] === 0) return true;
  }
  return false;
}

async function walkSearchFiles(ctx) {
  if (!ctx.root) return [];
  const rootStat = await fs.stat(ctx.root, { bigint: true }).catch(() => null);
  if (!rootStat?.isDirectory()) return [];

  const visitedDirs = new Set([`${rootStat.dev}:${rootStat.ino}`]);
  const files = [];
  const queue = [{ parent: "", folder: ctx.root }];
  let active = 0;

  await new Promise((resolve, reject) => {
    let failed = false;
    const pump = () => {
      if (failed) return;
      while (active < SCAN_CONCURRENCY && queue.length) {
        try {
          ctx.signal?.throwIfAborted();
        } catch (error) {
          failed = true;
          reject(error);
          return;
        }
        const { parent, folder } = queue.shift();
        active++;
        fs.readdir(folder, { withFileTypes: true })
          .catch(() => [])
          .then(async (items) => {
            items.sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0));
            for (const item of items) {
              if (VCS_DIRS.has(item.name.toLowerCase())) continue;
              const relative = parent ? `${parent}/${item.name}` : item.name;
              const full = path.join(folder, item.name);
              if (item.isDirectory()) {
                const st = await fs.stat(full, { bigint: true }).catch(() => null);
                if (!st?.isDirectory()) continue;
                const key = `${st.dev}:${st.ino}`;
                if (visitedDirs.has(key)) continue;
                visitedDirs.add(key);
                queue.push({ parent: relative, folder: full });
              } else if (item.isFile()) {
                files.push({ path: relative, full });
              } else if (item.isSymbolicLink()) {
                const st = await fs.stat(full, { bigint: true }).catch(() => null);
                if (!st) continue;
                if (st.isDirectory()) {
                  const key = `${st.dev}:${st.ino}`;
                  if (visitedDirs.has(key)) continue;
                  visitedDirs.add(key);
                  queue.push({ parent: relative, folder: full });
                } else if (st.isFile()) {
                  files.push({ path: relative, full });
                }
              }
            }
          })
          .then(
            () => {
              active--;
              if (failed) return;
              if (!active && !queue.length) resolve();
              else pump();
            },
            (error) => {
              failed = true;
              reject(error);
            },
          );
      }
      if (!active && !queue.length) resolve();
    };
    pump();
  });

  files.sort((a, b) => (a.path < b.path ? -1 : a.path > b.path ? 1 : 0));
  return files;
}

async function readSearchText(fullPath, needVersion) {
  let fh;
  try {
    fh = await fs.open(fullPath, "r");
    const probe = Buffer.allocUnsafe(BINARY_PROBE_BYTES);
    const { bytesRead } = await fh.read(probe, 0, BINARY_PROBE_BYTES, 0);
    if (isBinaryBuffer(probe, bytesRead)) return null;
    let bytes;
    if (bytesRead < BINARY_PROBE_BYTES) {
      bytes = probe.subarray(0, bytesRead);
    } else {
      const rest = await fh.readFile();
      bytes = Buffer.concat([probe.subarray(0, bytesRead), rest]);
    }
    const hasBom = bytes.length >= 3 && bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf;
    const textBytes = hasBom ? bytes.subarray(3) : bytes;
    const raw = utf8Decoder.decode(textBytes);
    const content = raw.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
    return {
      content,
      version: needVersion ? "sha256:" + sha(bytes) : "",
    };
  } catch {
    return null;
  } finally {
    await fh?.close().catch(() => {});
  }
}

export async function scan(ctx, query, options, replacement, onMatcherReady) {
  validate(query, options, replacement);
  const compiled = await matcher(query, options, onMatcherReady);
  try {
    const allFiles = await walkSearchFiles(ctx);
    const include = filterPaths(options.include);
    const exclude = filterPaths(options.exclude);
    const scope = options.paths ? new Set(options.paths) : null;

    const candidates = allFiles.filter(
      (item) =>
        (!scope || scope.has(item.path)) &&
        include(item.path) &&
        (!options.exclude || !exclude(item.path)),
    );

    const perFile = new Array(candidates.length);
    const needVersion = replacement !== undefined;
    let cursor = 0;

    const worker = async () => {
      while (cursor < candidates.length) {
        ctx.signal?.throwIfAborted();
        const index = cursor++;
        const item = candidates[index];
        const doc = await readSearchText(item.full, needVersion);
        if (!doc) continue;

        if (compiled.prefilter && !compiled.prefilter(doc.content)) {
          perFile[index] = { scanned: true };
          continue;
        }

        const sourceLines = doc.content.split("\n");
        const fileMatches = [];
        const fileLines = [];
        const newLines = [];
        let fileMatchCount = 0;

        for (let number = 0; number < sourceLines.length; number++) {
          const line = sourceLines[number];
          let points,
            lastNative = 0,
            lastPoint = 0;
          const spans = [],
            segments = [];
          for (const m of compiled.matches(line)) {
            if (!m.match) continue;
            points ??= [...line];
            const start = lastPoint + [...line.slice(lastNative, m.index)].length;
            const length = [...m.match].length;
            const end = start + length;
            const left = Math.max(0, start - 100),
              right = Math.max(end + 100, left + 240);
            fileMatches.push({
              path: item.path,
              line: number + 1,
              column: start + 1,
              end_column: end + 1,
              text: points.slice(left, right).join(""),
              offset: start - left,
              length,
            });
            spans.push({ column: start + 1, end_column: end + 1, length });
            if (replacement !== undefined)
              segments.push(line.slice(lastNative, m.index), expand(replacement, m, options));
            lastNative = m.index + m.match.length;
            lastPoint = end;
          }
          if (spans.length) {
            fileMatchCount += spans.length;
            const start = Math.max(0, spans[0].column - 101);
            const end = Math.min(points.length, Math.max(start + 480, spans[0].end_column - 1));
            const visible = spans
              .filter((span) => span.end_column - 1 <= end)
              .map((span) => ({ ...span, offset: span.column - 1 - start }));
            fileLines.push({
              path: item.path,
              line: number + 1,
              text: points.slice(start, end).join(""),
              prefix: start > 0,
              suffix: end < points.length,
              matches: visible,
              count: spans.length,
            });
          }
          if (replacement !== undefined) newLines.push(segments.join("") + line.slice(lastNative));
        }

        let change = null;
        if (replacement !== undefined && fileMatchCount) {
          const content = newLines.join("\n");
          if (content !== doc.content) {
            const sample = fileLines[0];
            change = {
              path: item.path,
              version: doc.version,
              content,
              count: fileMatchCount,
              before: sample.text,
              after: [...(content.split("\n")[sample.line - 1] ?? "")].slice(0, 480).join(""),
              line: sample.line,
            };
          }
        }

        perFile[index] = {
          scanned: true,
          path: item.path,
          version: doc.version,
          matches: fileMatches,
          lines: fileLines,
          change,
        };
      }
    };

    await Promise.all(
      Array.from({ length: Math.min(SCAN_CONCURRENCY, Math.max(1, candidates.length)) }, worker),
    );

    const matches = [];
    const lines = [];
    const changes = [];
    const versions = Object.create(null);
    let scanned = 0;

    for (const entry of perFile) {
      if (!entry) continue;
      if (entry.scanned) scanned++;
      if (entry.matches?.length) {
        for (const m of entry.matches) matches.push(m);
        for (const l of entry.lines) lines.push(l);
        if (entry.version) versions[entry.path] = entry.version;
      }
      if (entry.change) changes.push(entry.change);
    }

    if (replacement === undefined)
      return { matches, lines, versions, scanned, skipped: 0, truncated: false };
    const affected = Object.fromEntries(changes.map((item) => [item.path, item.version]));
    const snapshot = sha(JSON.stringify([ctx.root, query, options, replacement, affected]));
    return {
      changes,
      versions: affected,
      snapshot,
      count: changes.reduce((total, item) => total + item.count, 0),
      skipped: 0,
    };
  } catch (error) {
    if (error.code === -47 || error.code === -53) throw new Error(TIMEOUT, { cause: error });
    throw error;
  } finally {
    compiled.close();
  }
}

async function boundedScan(ctx, query, options, replacement) {
  validate(query, options, replacement);
  if (replacement === undefined) {
    const rgBin = resolveRipgrep();
    if (rgBin) return scanWithRipgrep(rgBin, ctx, query, options);
  }
  if (!options.regex) return scan(ctx, query, options, replacement);
  ctx.signal?.throwIfAborted();
  const worker = new Worker(new URL("./search-worker.mjs", import.meta.url), {
    workerData: { ctx: { root: ctx.root, build: ctx.build }, query, options, replacement },
    execArgv: [],
  });
  let timer, abort;
  try {
    return await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error("搜索引擎启动超时，请稍后重试。")), 15000);
      abort = () => reject(ctx.signal.reason);
      ctx.signal?.addEventListener("abort", abort, { once: true });
      worker.on("message", (message) => {
        if (message.ready) {
          clearTimeout(timer);
          timer = setTimeout(() => reject(new Error(TIMEOUT)), 15000);
        } else if (message.error) reject(new Error(message.error));
        else resolve(message.result);
      });
      worker.once("error", reject);
      worker.once("exit", (code) => reject(new Error("搜索进程已退出 (" + code + ")。")));
    });
  } finally {
    clearTimeout(timer);
    ctx.signal?.removeEventListener("abort", abort);
    await worker.terminate();
  }
}

export async function handleSearch(ctx, method, query = {}, body = {}) {
  if (method === "search.query")
    return boundedScan(ctx, query.q, {
      case_sensitive: query.case === "true",
      whole_word: query.word === "true",
      regex: query.regex === "true",
      include: query.include ?? "",
      exclude: query.exclude ?? "",
      preserve_case: false,
    });
  if (method !== "search.replace") throw new Error("Unknown search method.");
  const options = {
    case_sensitive: body.case_sensitive ?? false,
    whole_word: body.whole_word ?? false,
    regex: body.regex ?? false,
    include: body.include ?? "",
    exclude: body.exclude ?? "",
    preserve_case: body.preserve_case ?? false,
    ...(body.paths != null ? { paths: body.paths } : {}),
  };
  if (typeof body.replacement !== "string") throw new Error("替换内容必须是文本。");
  const plan = await boundedScan(ctx, body.query, options, body.replacement);
  if (!body.apply)
    return { ...plan, changes: plan.changes.map(({ content: _content, ...rest }) => rest) };
  if (body.snapshot !== plan.snapshot)
    throw conflict("替换预览已过期，文件或搜索条件发生变化；请重新预览。");
  for (const change of plan.changes) {
    if ((await readFile(ctx, change.path, { metadata: false })).version !== change.version)
      throw conflict("文件已被外部修改，请重新预览替换。");
  }
  const applied = [];
  for (const change of plan.changes) {
    try {
      ctx.signal?.throwIfAborted();
      await changeFile(ctx, {
        action: "save",
        path: change.path,
        version: change.version,
        content: change.content,
      });
      applied.push(change.path);
    } catch (error) {
      return { complete: false, applied, error: error.message };
    }
  }
  return { complete: true, applied, count: plan.count };
}
