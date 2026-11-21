import type { SearchLine, SearchMatch, SearchResults } from "./workspace-model";

export type SearchFileGroup = { path: string; count: number; lines: SearchLine[] };
export type OpenSearchDocument = {
  path: string;
  name?: string;
  content: string;
  dirty?: boolean;
};
export type CodeSearchOptions = {
  caseSensitive: boolean;
  wholeWord: boolean;
  regex: boolean;
  include: string;
  exclude: string;
  preserveCase?: boolean;
};

const escapeRegex = (s: string) => s.replace(/[.*+?^$(){}|[\]\\]/g, "\\$&");

const titleCase = (text: string) =>
  text
    .toLowerCase()
    .replace(
      /(^|[^\p{L}])(\p{L})/gu,
      (_m, prefix: string, char: string) => prefix + char.toUpperCase(),
    );

export function compilePathFilter(filter: string): (name: string) => boolean {
  const rules = filter
    .toLowerCase()
    .split(",")
    .map((value) => value.trim())
    .filter(Boolean)
    .map((pattern) => {
      if (!/[*?[]/.test(pattern)) return (name: string) => name.includes(pattern);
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
        } else source += escapeRegex(char);
      }
      try {
        const regex = new RegExp("^" + source + "$", "u");
        return (name: string) => regex.test(name);
      } catch {
        return () => false;
      }
    });
  return (name: string) => !rules.length || rules.some((rule) => rule(name.toLowerCase()));
}

export function compileSearchPattern(
  query: string,
  options: Pick<CodeSearchOptions, "caseSensitive" | "wholeWord" | "regex">,
): RegExp {
  let expression = options.regex ? query : escapeRegex(query);
  if (options.wholeWord) {
    expression = "(?<![\\p{L}\\p{N}_])(?:" + expression + ")(?![\\p{L}\\p{N}_])";
  }
  try {
    return new RegExp(expression, options.caseSensitive ? "gu" : "giu");
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error);
    throw new Error(`正则表达式无效：${message}`, { cause: error });
  }
}

export function expandSearchReplacement(
  template: string,
  match: RegExpExecArray,
  options: { regex: boolean; preserveCase: boolean },
): string {
  let result = template;
  if (options.regex) {
    result = template.replace(
      /\$\$|\$(\d+)|\$\{([a-zA-Z_]\w*)\}|\\g<([^>]+)>|\\(\d+)|\\(.)/gs,
      (token, dollar, named, python, short, escaped) => {
        if (token === "$$") return "$";
        if (escaped !== undefined) {
          const map: Record<string, string> = {
            n: "\n",
            r: "\r",
            t: "\t",
            f: "\f",
            v: "\v",
            a: "\x07",
            b: "\b",
            "\\": "\\",
          };
          if (map[escaped] !== undefined) return map[escaped];
          return token;
        }
        const key = (dollar ?? named ?? python ?? short) as string;
        if (/^\d+$/.test(key)) {
          const idx = Number(key);
          return match[idx] ?? "";
        }
        return match.groups?.[key] ?? "";
      },
    );
  }
  if (options.preserveCase) {
    const original = match[0];
    if (original === original.toUpperCase() && original !== original.toLowerCase())
      result = result.toUpperCase();
    else if (original === original.toLowerCase() && original !== original.toUpperCase())
      result = result.toLowerCase();
    else if (original === titleCase(original)) result = titleCase(result);
  }
  return result;
}

export function previewSearchReplacement(
  matchedText: string,
  query: string,
  replacement: string,
  options: Pick<CodeSearchOptions, "caseSensitive" | "wholeWord" | "regex" | "preserveCase">,
): string {
  try {
    const pattern = compileSearchPattern(query, options);
    const exec = pattern.exec(matchedText);
    if (!exec) return replacement;
    return expandSearchReplacement(replacement, exec, {
      regex: options.regex,
      preserveCase: !!options.preserveCase,
    });
  } catch {
    return replacement;
  }
}

export function searchOpenDocuments(
  documents: OpenSearchDocument[],
  query: string,
  options: CodeSearchOptions,
): SearchResults {
  if (!query || !documents.length) {
    return { matches: [], lines: [], scanned: 0, skipped: 0, truncated: false };
  }
  const pattern = compileSearchPattern(query, options);
  const include = compilePathFilter(options.include);
  const exclude = compilePathFilter(options.exclude);
  const matches: SearchMatch[] = [];
  const lines: SearchLine[] = [];
  let scanned = 0;

  for (const doc of documents) {
    const included = include(doc.path) || (doc.name ? include(doc.name) : false);
    const excluded =
      !!options.exclude && (exclude(doc.path) || (doc.name ? exclude(doc.name) : false));
    if (!included || excluded) continue;

    scanned++;
    const sourceLines = doc.content.split(/\r?\n/);
    for (let number = 0; number < sourceLines.length; number++) {
      const line = sourceLines[number];
      pattern.lastIndex = 0;
      let points: string[] | undefined;
      let lastNative = 0;
      let lastPoint = 0;
      const spans: { column: number; end_column: number; length: number }[] = [];

      let exec: RegExpExecArray | null;
      while ((exec = pattern.exec(line)) !== null) {
        if (!exec[0]) {
          pattern.lastIndex += 1;
          continue;
        }
        points ??= Array.from(line);
        const start = lastPoint + Array.from(line.slice(lastNative, exec.index)).length;
        const length = Array.from(exec[0]).length;
        const end = start + length;
        const left = Math.max(0, start - 100);
        const right = Math.max(end + 100, left + 240);
        matches.push({
          path: doc.path,
          line: number + 1,
          column: start + 1,
          end_column: end + 1,
          text: points.slice(left, right).join(""),
          offset: start - left,
          length,
        });
        spans.push({ column: start + 1, end_column: end + 1, length });
        lastNative = exec.index + exec[0].length;
        lastPoint = end;
      }

      if (spans.length && points) {
        const start = Math.max(0, spans[0].column - 101);
        const end = Math.min(points.length, Math.max(start + 480, spans[0].end_column - 1));
        const visible = spans
          .filter((span) => span.end_column - 1 <= end)
          .map((span) => ({ ...span, offset: span.column - 1 - start }));
        lines.push({
          path: doc.path,
          line: number + 1,
          text: points.slice(start, end).join(""),
          prefix: start > 0,
          suffix: end < points.length,
          matches: visible,
          count: spans.length,
        });
      }
    }
  }

  return {
    matches,
    lines,
    scanned,
    skipped: 0,
    truncated: false,
  };
}

export function mergeSearchResults(
  disk: SearchResults | undefined,
  memory: SearchResults,
  memoryPaths: Set<string>,
): SearchResults {
  if (!disk) return memory;
  const diskMatches = disk.matches.filter((item) => !memoryPaths.has(item.path));
  const diskLines = (disk.lines ?? []).filter((item) => !memoryPaths.has(item.path));
  return {
    matches: [...memory.matches, ...diskMatches],
    lines: [...(memory.lines ?? []), ...diskLines],
    scanned: disk.scanned + memory.scanned,
    skipped: 0,
    truncated: false,
  };
}

export function replaceInOpenDocument(
  content: string,
  query: string,
  replacement: string,
  options: CodeSearchOptions,
  target?: { line: number; column?: number; end_column?: number },
): { content: string; count: number } {
  if (!query) return { content, count: 0 };
  const pattern = compileSearchPattern(query, options);
  const newline = content.includes("\r\n") ? "\r\n" : "\n";
  const sourceLines = content.split(/\r?\n/);
  let count = 0;

  const updated = sourceLines.map((line, index) => {
    if (target && target.line !== index + 1) return line;
    pattern.lastIndex = 0;
    let lastNative = 0;
    let lastPoint = 0;
    const segments: string[] = [];
    let exec: RegExpExecArray | null;
    while ((exec = pattern.exec(line)) !== null) {
      if (!exec[0]) {
        pattern.lastIndex += 1;
        continue;
      }
      const start = lastPoint + Array.from(line.slice(lastNative, exec.index)).length;
      const length = Array.from(exec[0]).length;
      const end = start + length;
      const matchColumn = start + 1;
      const matchEndColumn = end + 1;
      const shouldReplace =
        !target ||
        target.column === undefined ||
        (matchColumn === target.column &&
          (target.end_column === undefined || matchEndColumn === target.end_column));
      segments.push(line.slice(lastNative, exec.index));
      if (shouldReplace) {
        segments.push(
          expandSearchReplacement(replacement, exec, {
            regex: options.regex,
            preserveCase: !!options.preserveCase,
          }),
        );
        count++;
      } else {
        segments.push(exec[0]);
      }
      lastNative = exec.index + exec[0].length;
      lastPoint = end;
    }
    if (!segments.length) return line;
    segments.push(line.slice(lastNative));
    return segments.join("");
  });

  return { content: count ? updated.join(newline) : content, count };
}

/** A line is one result row, while counts retain every individual occurrence. */
export function groupCodeSearchResults(results?: SearchResults): SearchFileGroup[] {
  if (!results) return [];
  const lines = results.lines ?? [];
  if (!results.lines) {
    const fallback = new Map<string, SearchLine>();
    for (const match of results.matches) {
      const key = `${match.path}\0${match.line}`;
      let line = fallback.get(key);
      if (!line) {
        line = { path: match.path, line: match.line, text: match.text, count: 0, matches: [] };
        fallback.set(key, line);
      }
      line.count += 1;
      const start = results.matches.find(
        (item) => item.path === match.path && item.line === match.line,
      )!;
      const offset = match.column - start.column + start.offset;
      if (offset >= 0 && offset + match.length <= Array.from(line.text).length)
        line.matches.push({
          column: match.column,
          end_column: match.end_column,
          offset,
          length: match.length,
        });
    }
    lines.push(...fallback.values());
  }
  const groups = new Map<string, SearchFileGroup>();
  for (const line of lines) {
    let group = groups.get(line.path);
    if (!group) {
      group = { path: line.path, count: 0, lines: [] };
      groups.set(line.path, group);
    }
    group.lines.push(line);
    group.count += line.count;
  }
  return Array.from(groups.values());
}

export function searchLineSegments(line: SearchLine, { trimIndent = false } = {}) {
  const characters = Array.from(line.text),
    segments: { text: string; match?: SearchLine["matches"][number] }[] = [];
  let end = 0;
  for (const match of line.matches) {
    if (match.offset > end) segments.push({ text: characters.slice(end, match.offset).join("") });
    segments.push({
      text: characters.slice(match.offset, match.offset + match.length).join(""),
      match,
    });
    end = match.offset + match.length;
  }
  if (end < characters.length) segments.push({ text: characters.slice(end).join("") });
  // Only remove indentation outside a match. Match objects retain the original
  // Unicode columns for navigation, including searches that match whitespace.
  if (trimIndent && segments[0] && !segments[0].match)
    segments[0] = { ...segments[0], text: segments[0].text.replace(/^[\t ]+/, "") };
  return segments;
}
