import { Worker } from "node:worker_threads";
import { changeFile, conflict, listFiles, MAX_TEXT, readFile, sha } from "./files.mjs";

const MAX_MATCHES = 1000;
const MAX_SCOPE_PATHS = 5000;
const MAX_SCAN = 32 * 1024 * 1024;
const TIMEOUT = "正则搜索超过 2 秒，请简化表达式或缩小文件范围。";
let workers = 0;
const escape = (s) => s.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&");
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
  if (typeof query !== "string" || !query || [...query].length > 500 || /[\r\n]/.test(query))
    throw new Error("请输入最多 500 字符的单行搜索内容。");
  for (const key of ["include", "exclude"])
    if (typeof options[key] !== "string" || options[key].length > 500)
      throw new Error("路径筛选最多 500 字符。");
  for (const key of ["regex", "whole_word", "case_sensitive", "preserve_case"])
    if (typeof options[key] !== "boolean") throw new Error("搜索开关必须是布尔值。");
  if (
    options.paths !== undefined &&
    (!Array.isArray(options.paths) ||
      options.paths.length > MAX_SCOPE_PATHS ||
      options.paths.some((item) => typeof item !== "string"))
  )
    throw new Error("替换范围必须是不超过 5000 项的文件路径列表。");
  if (
    replacement !== undefined &&
    (typeof replacement !== "string" || replacement.length > 4000 || replacement.includes("\0"))
  )
    throw new Error("替换内容必须是不超过 4000 字符的文本。");
}
async function matcher(query, options, onReady) {
  if (options.regex) {
    const { createPCRE2, FLAGS } = await import("pcre2-wasm");
    const engine = await createPCRE2();
    onReady?.();
    let expression = query;
    // Bare Python Unicode/ascii directives select the PCRE character-property mode.
    let flags = FLAGS.UTF | FLAGS.UCP | (options.case_sensitive ? 0 : FLAGS.CASELESS);
    expression = expression.replace(/^\(\?([aiumsx]+)\)/, (all, options) => {
      if (options.includes("a")) flags &= ~FLAGS.UCP;
      for (const [letter, flag] of [
        ["i", FLAGS.CASELESS],
        ["m", FLAGS.MULTILINE],
        ["s", FLAGS.DOTALL],
        ["x", FLAGS.EXTENDED],
      ])
        if (options.includes(letter)) flags |= flag;
      return "";
    });
    if (options.whole_word) expression = "(?<!\\w)(?:" + expression + ")(?!\\w)";
    try {
      const compiled = engine.compile(expression, flags);
      return {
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
  return {
    *matches(line) {
      for (const entry of line.matchAll(pattern)) yield { match: entry[0], index: entry.index };
    },
    close() {},
  };
}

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
const titleCase = (text) =>
  text
    .toLowerCase()
    .replace(/(^|[^\p{L}])(\p{L})/gu, (_m, prefix, char) => prefix + char.toUpperCase());

export async function scan(ctx, query, options, replacement, onMatcherReady) {
  validate(query, options, replacement);
  const compiled = await matcher(query, options, onMatcherReady);
  try {
    const listing = await listFiles(ctx, { metadata: false });
    const include = filterPaths(options.include),
      exclude = filterPaths(options.exclude);
    const scope = options.paths ? new Set(options.paths) : null;
    const matches = [],
      lines = [],
      changes = [];
    const versions = Object.create(null);
    let scanned = 0,
      skipped = 0,
      used = 0,
      truncated = listing.truncated;
    for (const item of listing.files) {
      ctx.signal?.throwIfAborted();
      if (
        (scope && !scope.has(item.path)) ||
        !include(item.path) ||
        (options.exclude && exclude(item.path))
      )
        continue;
      if (item.size > MAX_TEXT) {
        skipped++;
        continue;
      }
      used += item.size;
      if (used > MAX_SCAN) {
        truncated = true;
        break;
      }
      const doc = await readFile(ctx, item.path, { metadata: false }).catch(() => null);
      if (!doc?.previewable) {
        skipped++;
        continue;
      }
      scanned++;
      const sourceLines = doc.content.split("\n");
      const first = lines.length;
      let fileMatches = 0;
      const newLines = [];
      for (let number = 0; number < sourceLines.length; number++) {
        const line = sourceLines[number];
        let points,
          lastNative = 0,
          lastPoint = 0;
        const spans = [],
          segments = [];
        for (const m of compiled.matches(line)) {
          if (!m.match) continue;
          if (matches.length === MAX_MATCHES) {
            truncated = true;
            break;
          }
          points ??= [...line];
          const start = lastPoint + [...line.slice(lastNative, m.index)].length;
          const length = [...m.match].length;
          const end = start + length;
          const left = Math.max(0, start - 100),
            right = Math.max(end + 100, left + 240);
          matches.push({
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
          fileMatches += spans.length;
          versions[item.path] = doc.version;
          const start = Math.max(0, spans[0].column - 101);
          const end = Math.min(points.length, Math.max(start + 480, spans[0].end_column - 1));
          const visible = spans
            .filter((span) => span.end_column - 1 <= end)
            .map((span) => ({ ...span, offset: span.column - 1 - start }));
          lines.push({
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
        if (truncated && matches.length >= MAX_MATCHES) break;
      }
      if (replacement !== undefined && fileMatches) {
        const content = newLines.join("\n");
        if (content !== doc.content) {
          if (Buffer.byteLength(content) > MAX_TEXT)
            throw new Error("替换后文件超过 1 MiB：" + item.path);
          const sample = lines[first];
          changes.push({
            path: item.path,
            version: doc.version,
            content,
            count: fileMatches,
            before: sample.text,
            after: [...(content.split("\n")[sample.line - 1] ?? "")].slice(0, 480).join(""),
            line: sample.line,
          });
        }
      }
      if (truncated && matches.length >= MAX_MATCHES) break;
    }
    if (replacement === undefined) return { matches, lines, versions, scanned, skipped, truncated };
    if (truncated) throw new Error("搜索结果超过上限，请缩小范围后再替换。");
    const affected = Object.fromEntries(changes.map((item) => [item.path, item.version]));
    const snapshot = sha(JSON.stringify([ctx.root, query, options, replacement, affected]));
    return {
      changes,
      versions: affected,
      snapshot,
      count: changes.reduce((total, item) => total + item.count, 0),
      skipped,
    };
  } catch (error) {
    if (error.code === -47 || error.code === -53) throw new Error(TIMEOUT, { cause: error });
    throw error;
  } finally {
    compiled.close();
  }
}
async function boundedScan(ctx, query, options, replacement) {
  if (!options.regex) return scan(ctx, query, options, replacement);
  if (workers >= 2) throw new Error("搜索正忙，请稍后重试。");
  ctx.signal?.throwIfAborted();
  const worker = new Worker(new URL("./search-worker.mjs", import.meta.url), {
    workerData: { ctx: { root: ctx.root, build: ctx.build }, query, options, replacement },
    execArgv: [],
  });
  workers++;
  let timer, abort;
  try {
    return await new Promise((resolve, reject) => {
      // Worker startup and WASM initialization are bounded independently of user expressions.
      timer = setTimeout(() => reject(new Error("搜索引擎启动超时，请稍后重试。")), 15000);
      abort = () => reject(ctx.signal.reason);
      ctx.signal?.addEventListener("abort", abort, { once: true });
      worker.on("message", (message) => {
        if (message.ready) {
          clearTimeout(timer);
          timer = setTimeout(() => reject(new Error(TIMEOUT)), 2000);
        } else if (message.error) reject(new Error(message.error));
        else resolve(message.result);
      });
      worker.once("error", reject);
      worker.once("exit", (code) => reject(new Error("搜索进程已退出 (" + code + ")。")));
    });
  } finally {
    clearTimeout(timer);
    ctx.signal?.removeEventListener("abort", abort);
    try {
      await worker.terminate();
    } finally {
      workers--;
    }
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
  if (typeof body.replacement !== "string")
    throw new Error("替换内容必须是不超过 4000 字符的文本。");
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
