import { t } from "./i18n";
import React, { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { FileIcon } from "./FileIcon";
import { EditorActionButton } from "./EditorActionButton";
import { NavigatorButton } from "./NavigatorPanel";
import { Icon } from "./ui";
import type { WorkbenchProps } from "./sdk";
import type { GitEntry, SearchLine, SearchMatch, SearchResults } from "./workspace-model";
import {
  groupCodeSearchResults,
  mergeSearchResults,
  previewSearchReplacement,
  replaceInOpenDocument,
  searchLineSegments,
  searchOpenDocuments,
  type OpenSearchDocument,
} from "./code-search-model";
import "./code-search.css";

type ReplacementRequest = {
  query: string;
  replacement: string;
  case_sensitive: boolean;
  whole_word: boolean;
  regex: boolean;
  include: string;
  exclude: string;
  preserve_case: boolean;
  paths?: string[];
};
type ReplacementPreview = {
  snapshot: string;
  count: number;
  skipped: number;
  changes: { path: string; count: number; before: string; after: string; line: number }[];
};

const searchActionPaths: Record<string, ReactNode> = {
  refresh: <path d="M12.5 6a5 5 0 1 0 .2 4.5M12.5 2.5V6H9" />,
  "clear-search": <path d="M2 3.5h12M2 7.5h8M2 11.5h5m3-1 4 4m0-4-4 4" />,
  "new-file": <path d="M9.5 2.5h4v4m0-4-6 6M6 3.5H2.5v10h10V10" />,
  list: <path d="M2 4h12M2 8h9M2 12h6" />,
  collapse: (
    <>
      <path d="M10.5 2.5h-8v8" />
      <rect x="5.5" y="5.5" width="8" height="8" />
      <path d="M7.5 9.5h4" />
    </>
  ),
  expand: (
    <>
      <path d="M10.5 2.5h-8v8" />
      <rect x="5.5" y="5.5" width="8" height="8" />
      <path d="M7.5 9.5h4M9.5 7.5v4" />
    </>
  ),
  replace: <path d="M2.5 4.5h10m-3-3 3 3-3 3M2.5 11.5h7" />,
  "replace-all": <path d="M2.5 4.5h10m-3-3 3 3-3 3M2.5 10.5h10M2.5 13.5h10" />,
  dismiss: <path d="M4 4l8 8m0-8-8 8" />,
  "open-editors": (
    <>
      <path d="M2.5 3.5h4.5a1.5 1.5 0 0 1 1 1.4V13a1 1 0 0 0-1-1H2.5V3.5z" />
      <path d="M13.5 3.5H9a1.5 1.5 0 0 0-1 1.4V13a1 1 0 0 1 1-1h4.5V3.5z" />
    </>
  ),
};

function SearchTool({
  label,
  icon,
  onClick,
  disabled,
  pressed,
}: {
  label: string;
  icon: string;
  onClick: (event: React.MouseEvent) => void;
  disabled?: boolean;
  pressed?: boolean;
}) {
  return (
    <NavigatorButton
      label={label}
      disabled={disabled}
      aria-pressed={pressed}
      onClick={onClick}
      icon={
        <svg
          className="code-search-action-icon"
          width="16"
          height="16"
          viewBox="0 0 16 16"
          fill="none"
          stroke="currentColor"
          strokeWidth="1"
          strokeLinecap="square"
          strokeLinejoin="miter"
          aria-hidden="true"
        >
          {searchActionPaths[icon]}
        </svg>
      }
    />
  );
}

function SearchToggle({
  label,
  pressed,
  disabled,
  onClick,
  children,
}: {
  label: string;
  pressed: boolean;
  disabled?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      className="code-search-toggle"
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      disabled={disabled}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

function ReplacementDialog({
  preview,
  request,
  busy,
  error,
  onClose,
  onApply,
}: {
  preview: ReplacementPreview;
  request: ReplacementRequest;
  busy: boolean;
  error: string;
  onClose: () => void;
  onApply: () => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const busyRef = useRef(busy);
  busyRef.current = busy;
  useEffect(() => {
    const origin = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLButtonElement>("button")?.focus();
    const handler = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !busyRef.current) {
        event.preventDefault();
        onClose();
      }
      if (event.key === "Tab") {
        const nodes = Array.from(
          ref.current?.querySelectorAll<HTMLElement>("button:not(:disabled),[tabindex='0']") ?? [],
        );
        if (!nodes.length) return;
        if (event.shiftKey && document.activeElement === nodes[0]) {
          event.preventDefault();
          nodes.at(-1)?.focus();
        } else if (!event.shiftKey && document.activeElement === nodes.at(-1)) {
          event.preventDefault();
          nodes[0].focus();
        }
      }
    };
    document.addEventListener("keydown", handler);
    return () => {
      document.removeEventListener("keydown", handler);
      origin?.focus();
    };
  }, []);
  return (
    <div className="core-dialog-backdrop">
      <div
        ref={ref}
        className="core-dialog code-replace-preview"
        role="dialog"
        aria-modal="true"
        aria-label={t("预览替换")}
      >
        <strong>{t("预览替换")}</strong>
        <p>
          {t("将“")}
          {request.query}
          {t("”替换为“")}
          {request.replacement || t("（空文本）")}” · {preview.count}
          {t("处 ·")} {preview.changes.length}
          {t("个文件")}
        </p>
        <div className="code-replace-files" tabIndex={0}>
          {preview.changes.map((change) => (
            <section key={change.path}>
              <div>
                <FileIcon path={change.path} />
                <strong>{change.path}</strong>
                <span>
                  {change.count}
                  {t("处")}
                </span>
              </div>
              <pre className="before">− {change.before || " "}</pre>
              <pre className="after">+ {change.after || " "}</pre>
            </section>
          ))}
        </div>
        <p className="core-hint">
          {t("每个文件展示首处修改附近的内容。确认后写入磁盘；文件有外部修改时会要求重新预览。")}
        </p>
        {error && (
          <p className="code-search-error" role="alert">
            {error}
          </p>
        )}
        <div className="core-dialog-actions">
          <button disabled={busy} onClick={onClose}>
            {t("取消")}
          </button>
          <button
            className="core-primary"
            disabled={busy || !preview.changes.length || !!error}
            onClick={onApply}
          >
            {busy ? t("正在替换…") : t("替换 {0} 处", { "0": preview.count })}
          </button>
        </div>
      </div>
    </div>
  );
}

export function useCodeSearch({
  hasWorkspace = true,
  api,
  revision = "",
  generation = 0,
  inputRef,
  openDocuments = [],
  onOpenFile,
  onOpenEditor,
  onOpenFolder,
  onReplaceOpenDocument,
  onChanged,
  hasDirtyFile = () => false,
  gitEntries = [],
  notify,
}: {
  hasWorkspace?: boolean;
  api?: WorkbenchProps["api"];
  revision?: string;
  generation?: number;
  inputRef: RefObject<HTMLInputElement | null>;
  openDocuments?: OpenSearchDocument[];
  onOpenFile: (path: string, match?: SearchMatch) => void;
  onOpenEditor?: () => void;
  onOpenFolder?: () => void;
  onReplaceOpenDocument?: (path: string, content: string) => void;
  onChanged?: (paths: string[]) => Promise<void>;
  hasDirtyFile?: (path: string) => boolean;
  dirty?: boolean;
  gitEntries?: GitEntry[];
  notify: WorkbenchProps["notify"];
}) {
  const replaceInput = useRef<HTMLInputElement>(null);
  const queryHistory = useRef<string[]>([]);
  const queryHistoryIndex = useRef(-1);
  const replaceHistory = useRef<string[]>([]);
  const replaceHistoryIndex = useRef(-1);

  const [query, setQuery] = useState(""),
    [replaceText, setReplaceText] = useState("");
  const [caseSensitive, setCaseSensitive] = useState(false),
    [wholeWord, setWholeWord] = useState(false),
    [regex, setRegex] = useState(false),
    [preserveCase, setPreserveCase] = useState(false);
  const [replaceOpen, setReplaceOpen] = useState(false),
    [detailsOpen, setDetailsOpen] = useState(false),
    [onlyOpenEditors, setOnlyOpenEditors] = useState(false);
  const [include, setInclude] = useState(""),
    [exclude, setExclude] = useState("");
  const [results, setResults] = useState<SearchResults>(),
    [error, setError] = useState(""),
    [searching, setSearching] = useState(false),
    [run, setRun] = useState(0);
  const [collapsed, setCollapsed] = useState(new Set<string>()),
    [dismissedFiles, setDismissedFiles] = useState(new Set<string>()),
    [dismissedLines, setDismissedLines] = useState(new Set<string>()),
    [grouped, setGrouped] = useState(true),
    [selected, setSelected] = useState("");
  const [replaceError, setReplaceError] = useState("");
  const [replacementBusy, setReplacementBusy] = useState(false),
    [replacementPreview, setReplacementPreview] = useState<{
      request: ReplacementRequest;
      result: ReplacementPreview;
    }>();

  const effectiveOnlyOpen = !hasWorkspace || onlyOpenEditors;
  const openDocMap = useMemo(
    () => new Map(openDocuments.map((doc) => [doc.path, doc])),
    [openDocuments],
  );
  const openDocsSignature = useMemo(
    () =>
      openDocuments
        .map((doc) => `${doc.path}:${doc.content.length}:${doc.dirty ? 1 : 0}`)
        .join("\0"),
    [openDocuments],
  );
  const openDocumentsRef = useRef(openDocuments);
  openDocumentsRef.current = openDocuments;

  const rawGroups = useMemo(() => groupCodeSearchResults(results), [results]);
  const groups = useMemo(
    () =>
      rawGroups
        .filter((group) => !dismissedFiles.has(group.path))
        .map((group) => {
          const lines = group.lines.filter(
            (line) => !dismissedLines.has(`${line.path}:${line.line}`),
          );
          return {
            ...group,
            lines,
            count: lines.reduce((sum, line) => sum + line.count, 0),
          };
        })
        .filter((group) => group.lines.length > 0),
    [rawGroups, dismissedFiles, dismissedLines],
  );
  const occurrenceCount = useMemo(
    () => groups.reduce((sum, group) => sum + group.count, 0),
    [groups],
  );
  const allCollapsed = groups.length > 0 && groups.every((group) => collapsed.has(group.path));

  const searchOptions = {
    query,
    replacement: replaceText,
    case_sensitive: caseSensitive,
    whole_word: wholeWord,
    regex,
    include,
    exclude,
    preserve_case: preserveCase,
  };
  const modelOptions = {
    caseSensitive,
    wholeWord,
    regex,
    include,
    exclude,
    preserveCase,
  };

  const gitStatuses = new Map(
    gitEntries.map((entry) => [entry.path, entry.index === " " ? entry.worktree : entry.index]),
  );

  const recordHistory = (ref: RefObject<string[]>, indexRef: RefObject<number>, value: string) => {
    const trimmed = value;
    if (!trimmed) return;
    ref.current = [trimmed, ...ref.current.filter((item) => item !== trimmed)].slice(0, 50);
    indexRef.current = -1;
  };

  const stepHistory = (
    ref: RefObject<string[]>,
    indexRef: RefObject<number>,
    direction: -1 | 1,
    setter: (value: string) => void,
  ) => {
    const items = ref.current;
    if (!items.length) return;
    const next = Math.max(-1, Math.min(items.length - 1, indexRef.current + direction));
    indexRef.current = next;
    setter(next === -1 ? "" : items[next]);
  };

  useEffect(() => {
    if (!query) {
      setResults(undefined);
      setError("");
      setSearching(false);
      return;
    }
    let valid = true;
    setSearching(true);
    setError("");
    const timer = setTimeout(
      () => {
        const currentDocs = openDocumentsRef.current;
        if (effectiveOnlyOpen || !api) {
          try {
            const memory = searchOpenDocuments(currentDocs, query, {
              caseSensitive,
              wholeWord,
              regex,
              include,
              exclude,
            });
            if (valid) {
              setResults(memory);
              setError("");
            }
          } catch (err) {
            if (valid) {
              setResults(undefined);
              setError(err instanceof Error ? err.message : String(err));
            }
          } finally {
            if (valid) setSearching(false);
          }
          return;
        }

        const params = new URLSearchParams({
          q: query,
          case: String(caseSensitive),
          word: String(wholeWord),
          regex: String(regex),
          include,
          exclude,
        });
        void api<SearchResults>(`/api/search?${params}`)
          .then((disk) => {
            if (!valid) return;
            const dirtyDocs = currentDocs.filter((doc) => doc.dirty);
            if (dirtyDocs.length) {
              try {
                const memory = searchOpenDocuments(dirtyDocs, query, {
                  caseSensitive,
                  wholeWord,
                  regex,
                  include,
                  exclude,
                });
                const merged = mergeSearchResults(
                  disk,
                  memory,
                  new Set(dirtyDocs.map((doc) => doc.path)),
                );
                setResults(merged);
                return;
              } catch {
                // Fall back to disk results if local regex engine differs from backend PCRE2.
              }
            }
            setResults(disk);
          })
          .catch((err) => {
            if (valid) {
              setResults(undefined);
              setError(err instanceof Error ? err.message : String(err));
            }
          })
          .finally(() => {
            if (valid) setSearching(false);
          });
      },
      effectiveOnlyOpen ? 120 : 250,
    );
    return () => {
      valid = false;
      clearTimeout(timer);
    };
  }, [
    query,
    caseSensitive,
    wholeWord,
    regex,
    include,
    exclude,
    effectiveOnlyOpen,
    openDocsSignature,
    run,
    generation,
    revision,
    api,
  ]);

  useEffect(() => {
    setCollapsed(new Set());
    setDismissedFiles(new Set());
    setDismissedLines(new Set());
    setSelected("");
    setReplaceError("");
  }, [query, caseSensitive, wholeWord, regex, include, exclude, effectiveOnlyOpen]);

  const navigate = (line: SearchLine, match = line.matches[0]) => {
    if (!match) return;
    setSelected(`${line.path}:${line.line}:${match.column}`);
    onOpenFile(line.path, {
      path: line.path,
      line: line.line,
      column: match.column,
      end_column: match.end_column,
      text: line.text,
      offset: match.offset,
      length: match.length,
    });
  };

  const replaceInMemoryPaths = (paths: string[]) => {
    if (!query || !onReplaceOpenDocument) return;
    recordHistory(replaceHistory, replaceHistoryIndex, replaceText);
    let totalCount = 0;
    let totalFiles = 0;
    try {
      for (const path of paths) {
        const doc = openDocMap.get(path);
        if (!doc) continue;
        const { content, count } = replaceInOpenDocument(
          doc.content,
          query,
          replaceText,
          modelOptions,
        );
        if (count > 0) {
          onReplaceOpenDocument(path, content);
          totalCount += count;
          totalFiles += 1;
        }
      }
      if (!totalCount) {
        notify(t("没有需要替换的内容。"));
      } else {
        notify(t("已替换 {0} 处，涉及 {1} 个文件。", { "0": totalCount, "1": totalFiles }));
      }
      setRun((value) => value + 1);
    } catch (err) {
      setReplaceError(err instanceof Error ? err.message : String(err));
    }
  };

  const replaceSingleLine = (line: SearchLine) => {
    if (!query || !onReplaceOpenDocument) return;
    const doc = openDocMap.get(line.path);
    if (!doc) return;
    recordHistory(replaceHistory, replaceHistoryIndex, replaceText);
    try {
      const { content, count } = replaceInOpenDocument(
        doc.content,
        query,
        replaceText,
        modelOptions,
        {
          line: line.line,
        },
      );
      if (count > 0) {
        onReplaceOpenDocument(line.path, content);
        setRun((value) => value + 1);
      }
    } catch (err) {
      setReplaceError(err instanceof Error ? err.message : String(err));
    }
  };

  const previewReplacement = async (paths?: string[]) => {
    if (!query || replacementBusy || !occurrenceCount) return;
    recordHistory(replaceHistory, replaceHistoryIndex, replaceText);

    const targetPaths = paths ?? groups.map((group) => group.path);
    if (!targetPaths.length) return;

    // Pure in-memory replacement when no workspace or only open editors are targeted and all are open.
    if (
      effectiveOnlyOpen ||
      !api ||
      (onReplaceOpenDocument && targetPaths.every((path) => openDocMap.get(path)?.dirty))
    ) {
      replaceInMemoryPaths(targetPaths);
      return;
    }

    const request = { ...searchOptions, paths: targetPaths };
    setReplacementBusy(true);
    setReplaceError("");
    try {
      const result = await api<ReplacementPreview>("/api/search/replace", request);
      const dirtyPath = result.changes.find((change) => hasDirtyFile(change.path))?.path;
      if (dirtyPath)
        throw new Error(t("{0} 有未保存编辑，请先保存或关闭该文件。", { "0": dirtyPath }));
      if (!result.changes.length) {
        notify(t("没有需要替换的内容。"));
        return;
      }
      setReplacementPreview({ request, result });
    } catch (err) {
      setReplaceError(err instanceof Error ? err.message : String(err));
    } finally {
      setReplacementBusy(false);
    }
  };

  const applyReplacement = async () => {
    if (!replacementPreview || replacementBusy || !api) return;
    setReplacementBusy(true);
    try {
      const dirtyPath = replacementPreview.result.changes.find((change) =>
        hasDirtyFile(change.path),
      )?.path;
      if (dirtyPath) throw new Error(t("{0} 有未保存编辑，请先保存。", { "0": dirtyPath }));
      const result = await api<{
        complete: boolean;
        applied: string[];
        error?: string;
        count: number;
      }>("/api/search/replace", {
        ...replacementPreview.request,
        snapshot: replacementPreview.result.snapshot,
        apply: true,
      });
      if (onChanged) await onChanged(result.applied);
      setReplacementPreview(undefined);
      setRun((value) => value + 1);
      if (!result.complete)
        throw new Error(
          t("已修改 {0} 个文件，其余未完成：{1}", {
            "0": result.applied.length,
            "1": result.error,
          }),
        );
      notify(
        t("已替换 {0} 处，涉及 {1} 个文件。", { "0": result.count, "1": result.applied.length }),
      );
    } catch (err) {
      setReplaceError(err instanceof Error ? err.message : String(err));
      notify(err instanceof Error ? err.message : String(err), true);
    } finally {
      setReplacementBusy(false);
    }
  };

  const reset = () => {
    setQuery("");
    setReplaceText("");
    setInclude("");
    setExclude("");
    setCaseSensitive(false);
    setWholeWord(false);
    setRegex(false);
    setPreserveCase(false);
    setOnlyOpenEditors(false);
    setResults(undefined);
    setDismissedFiles(new Set());
    setDismissedLines(new Set());
    inputRef.current?.focus();
  };

  const toggleFile = (path: string) =>
    setCollapsed((previous) => {
      const next = new Set(previous);
      if (next.has(path)) next.delete(path);
      else next.add(path);
      return next;
    });

  const dismissFile = (path: string) =>
    setDismissedFiles((previous) => new Set(previous).add(path));

  const dismissLine = (line: SearchLine) =>
    setDismissedLines((previous) => new Set(previous).add(`${line.path}:${line.line}`));

  const displayInfo = (path: string) => {
    const doc = openDocMap.get(path);
    if (doc?.name) {
      return { fileName: doc.name, parent: "" };
    }
    const parts = path.split("/");
    return {
      fileName: parts.pop() ?? path,
      parent: parts.join("/"),
    };
  };

  const showInlineReplace = replaceOpen && replaceText.length > 0;

  const resultRow = (line: SearchLine, flat = false) => {
    const info = displayInfo(line.path);
    const canInlineReplaceLine =
      replaceOpen && !!onReplaceOpenDocument && openDocMap.has(line.path);
    return (
      <div key={`${line.path}:${line.line}`} className="code-search-result-row">
        <button
          role="treeitem"
          aria-level={grouped ? 2 : 1}
          aria-selected={selected.startsWith(`${line.path}:${line.line}:`)}
          className="code-search-result"
          title={t("{0}:{1} · {2} 处匹配", {
            "0": info.parent ? `${info.parent}/${info.fileName}` : info.fileName,
            "1": line.line,
            "2": line.count,
          })}
          onClick={() => navigate(line)}
        >
          <span className="code-search-line" aria-hidden="true">
            {line.line}
          </span>
          <span className="code-search-snippet">
            {flat && <span className="code-result-path">{info.fileName} </span>}
            {line.prefix && "…"}
            {searchLineSegments(line, { trimIndent: true }).map((segment, index) =>
              segment.match ? (
                showInlineReplace ? (
                  <span
                    key={index}
                    className="code-search-replace-inline"
                    onClick={(event) => {
                      event.stopPropagation();
                      navigate(line, segment.match);
                    }}
                  >
                    <del>{segment.text}</del>
                    <ins>
                      {previewSearchReplacement(segment.text, query, replaceText, modelOptions)}
                    </ins>
                  </span>
                ) : (
                  <mark
                    key={index}
                    onClick={(event) => {
                      event.stopPropagation();
                      navigate(line, segment.match);
                    }}
                  >
                    {segment.text}
                  </mark>
                )
              ) : (
                <React.Fragment key={index}>{segment.text}</React.Fragment>
              ),
            )}
            {line.suffix && "…"}
          </span>
        </button>
        <div className="code-search-row-actions">
          {canInlineReplaceLine && (
            <SearchTool
              label={t("替换")}
              icon="replace"
              disabled={replacementBusy || searching}
              onClick={(event) => {
                event.stopPropagation();
                replaceSingleLine(line);
              }}
            />
          )}
          <SearchTool
            label={t("消除")}
            icon="dismiss"
            onClick={(event) => {
              event.stopPropagation();
              dismissLine(line);
            }}
          />
        </div>
      </div>
    );
  };

  const resultTree = (
    <div
      className="code-search-result-tree"
      role="tree"
      aria-label={t("代码搜索结果")}
      onKeyDown={(event) => {
        const row = (event.target as Element).closest<HTMLButtonElement>('[role="treeitem"]');
        if (!row) return;
        const rows = Array.from(
          event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="treeitem"]'),
        ).filter((item) => !item.closest("[hidden]"));
        const index = rows.indexOf(row),
          path = row.dataset.file;
        if (event.key === "ArrowLeft" && path && !collapsed.has(path)) {
          event.preventDefault();
          toggleFile(path);
          return;
        }
        if (event.key === "ArrowRight" && path && collapsed.has(path)) {
          event.preventDefault();
          toggleFile(path);
          return;
        }
        if (!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
        event.preventDefault();
        const next =
          event.key === "Home"
            ? 0
            : event.key === "End"
              ? rows.length - 1
              : Math.max(
                  0,
                  Math.min(rows.length - 1, index + (event.key === "ArrowDown" ? 1 : -1)),
                );
        rows[next]?.focus();
      }}
    >
      {grouped
        ? groups.map((group) => {
            const info = displayInfo(group.path);
            return (
              <div key={group.path} role="group" className="code-search-file">
                <div className="code-search-file-heading">
                  <button
                    role="treeitem"
                    aria-level={1}
                    aria-expanded={!collapsed.has(group.path)}
                    data-file={group.path}
                    title={info.parent ? `${info.parent}/${info.fileName}` : info.fileName}
                    onClick={() => toggleFile(group.path)}
                  >
                    <span className="code-search-twistie" aria-hidden="true">
                      <Icon name="chevron" size={12} expanded={!collapsed.has(group.path)} />
                    </span>
                    <span className="code-search-file-icon" aria-hidden="true">
                      <FileIcon path={info.fileName} />
                    </span>
                    <span className="code-search-file-name">{info.fileName}</span>
                    {info.parent && <span className="code-search-parent">{info.parent}</span>}
                    {gitStatuses.get(group.path) && (
                      <span className="code-search-git">
                        {gitStatuses.get(group.path) === "?" ? "U" : gitStatuses.get(group.path)}
                      </span>
                    )}
                    <span className="code-search-count">{group.count}</span>
                  </button>
                  <div className="code-search-file-actions">
                    {replaceOpen && (
                      <SearchTool
                        label={t("替换文件 {0}", { "0": info.fileName })}
                        icon="replace"
                        disabled={replacementBusy || searching}
                        onClick={(event) => {
                          event.stopPropagation();
                          void previewReplacement([group.path]);
                        }}
                      />
                    )}
                    <SearchTool
                      label={t("消除")}
                      icon="dismiss"
                      onClick={(event) => {
                        event.stopPropagation();
                        dismissFile(group.path);
                      }}
                    />
                  </div>
                </div>
                <div role="group" hidden={collapsed.has(group.path)}>
                  {group.lines.map((line) => resultRow(line))}
                </div>
              </div>
            );
          })
        : groups.flatMap((group) => group.lines.map((line) => resultRow(line, true)))}
    </div>
  );

  const status = searching
    ? t("正在搜索…")
    : query && results
      ? t("{0} 个结果，{1} 个文件", { "0": occurrenceCount, "1": groups.length })
      : "";

  const actions = (
    <>
      <SearchTool
        label={t("刷新搜索")}
        icon="refresh"
        onClick={() => setRun((value) => value + 1)}
        disabled={!query || searching}
      />
      <SearchTool
        label={t("清空搜索")}
        icon="clear-search"
        onClick={() => {
          setQuery("");
          setResults(undefined);
          setError("");
          inputRef.current?.focus();
        }}
        disabled={!query && !results}
      />
      {onOpenEditor && (
        <SearchTool
          label={t("在编辑器中打开搜索")}
          icon="new-file"
          onClick={onOpenEditor}
          disabled={!occurrenceCount || searching}
        />
      )}
      <SearchTool
        label={t("切换平铺结果")}
        icon="list"
        pressed={!grouped}
        onClick={() => setGrouped(!grouped)}
        disabled={!groups.length}
      />
      <SearchTool
        label={allCollapsed ? t("展开所有搜索结果") : t("折叠所有搜索结果")}
        icon={allCollapsed ? "expand" : "collapse"}
        onClick={() =>
          setCollapsed(allCollapsed ? new Set() : new Set(groups.map((group) => group.path)))
        }
        disabled={!groups.length || !grouped}
      />
    </>
  );

  const controls = (
    <div className="code-search-controls">
      <div className="code-query-row">
        <button
          type="button"
          className="code-replace-toggle"
          aria-label={replaceOpen ? t("隐藏替换") : t("显示替换")}
          aria-expanded={replaceOpen}
          onClick={() => setReplaceOpen(!replaceOpen)}
        >
          <Icon name="chevron" size={14} expanded={replaceOpen} />
        </button>
        <div className={`code-search-box ${error ? "has-error" : ""}`}>
          <input
            ref={inputRef}
            aria-label={t("搜索")}
            aria-invalid={!!error}
            aria-describedby={error ? "code-search-error" : undefined}
            placeholder={t("搜索")}
            value={query}
            onChange={(event) => {
              queryHistoryIndex.current = -1;
              setQuery(event.target.value);
            }}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                recordHistory(queryHistory, queryHistoryIndex, query);
                setRun((value) => value + 1);
              } else if (event.key === "Escape") {
                setQuery("");
              } else if (event.key === "ArrowUp") {
                event.preventDefault();
                stepHistory(queryHistory, queryHistoryIndex, 1, setQuery);
              } else if (event.key === "ArrowDown") {
                event.preventDefault();
                stepHistory(queryHistory, queryHistoryIndex, -1, setQuery);
              }
            }}
          />
          <div className="code-search-switches">
            <SearchToggle
              label={t("区分大小写")}
              pressed={caseSensitive}
              onClick={() => setCaseSensitive(!caseSensitive)}
            >
              Aa
            </SearchToggle>
            <SearchToggle
              label={t("全字匹配")}
              pressed={wholeWord}
              onClick={() => setWholeWord(!wholeWord)}
            >
              <span className="code-whole-word">ab</span>
            </SearchToggle>
            <SearchToggle
              label={t("使用正则表达式")}
              pressed={regex}
              onClick={() => setRegex(!regex)}
            >
              <span className="code-regex">.*</span>
            </SearchToggle>
          </div>
        </div>
      </div>
      <div className="code-replace-row" hidden={!replaceOpen}>
        <div className="code-search-box">
          <input
            ref={replaceInput}
            aria-label={t("替换内容")}
            placeholder={t("替换")}
            value={replaceText}
            onChange={(event) => {
              replaceHistoryIndex.current = -1;
              setReplaceText(event.target.value);
            }}
            onKeyDown={(event) => {
              if (event.key === "ArrowUp") {
                event.preventDefault();
                stepHistory(replaceHistory, replaceHistoryIndex, 1, setReplaceText);
              } else if (event.key === "ArrowDown") {
                event.preventDefault();
                stepHistory(replaceHistory, replaceHistoryIndex, -1, setReplaceText);
              }
            }}
          />
          <SearchToggle
            label={t("保留大小写")}
            pressed={preserveCase}
            onClick={() => setPreserveCase(!preserveCase)}
          >
            AB
          </SearchToggle>
        </div>
        <SearchTool
          label={t("全部替换")}
          icon="replace-all"
          disabled={!occurrenceCount || searching || replacementBusy}
          onClick={() => void previewReplacement()}
        />
      </div>
      <div className={`code-search-details-area ${detailsOpen ? "is-expanded" : ""}`}>
        <div className="code-search-details-toggle">
          <button
            type="button"
            aria-label={t("搜索详细条件")}
            title={t("包含与排除文件")}
            aria-expanded={detailsOpen}
            onClick={() => setDetailsOpen(!detailsOpen)}
          >
            <Icon name="more" size={17} />
          </button>
        </div>
        <div className="code-search-details" hidden={!detailsOpen}>
          <label>
            {t("包含文件")}
            <div className="code-search-detail-box">
              <input
                aria-label={t("搜索路径包含")}
                placeholder={t("例如 src/ 或 *.json")}
                value={include}
                onChange={(event) => setInclude(event.target.value)}
              />
              <SearchToggle
                label={t("仅在打开的编辑器中搜索")}
                pressed={effectiveOnlyOpen}
                disabled={!hasWorkspace}
                onClick={() => setOnlyOpenEditors(!onlyOpenEditors)}
              >
                <svg
                  className="code-search-action-icon"
                  width="14"
                  height="14"
                  viewBox="0 0 16 16"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.1"
                  aria-hidden="true"
                >
                  {searchActionPaths["open-editors"]}
                </svg>
              </SearchToggle>
            </div>
          </label>
          <label>
            {t("排除文件")}
            <input
              aria-label={t("搜索路径排除")}
              placeholder={t("例如 expected/, *.lock")}
              value={exclude}
              onChange={(event) => setExclude(event.target.value)}
            />
          </label>
          {regex && <p>{t("正则替换支持 $1、${name} 和 \\n。")}</p>}
        </div>
      </div>
    </div>
  );

  const notices = (
    <>
      {!hasWorkspace && !query && (
        <p className="code-search-workspace-note">
          {t("尚未打开或指定文件夹。当前仅搜索已打开的文件。")}
          {onOpenFolder && (
            <>
              {" "}
              <button type="button" className="code-search-inline-link" onClick={onOpenFolder}>
                {t("打开文件夹")}
              </button>
            </>
          )}
        </p>
      )}
      {query && results && occurrenceCount === 0 && !searching && (
        <p className="core-hint">{t("没有匹配结果。")}</p>
      )}
    </>
  );

  return {
    actions,
    sidebar: (
      <div className="code-search-panel">
        {controls}
        {status && (
          <div className="code-search-summary" aria-live="polite">
            <span>{status}</span>
            {!!occurrenceCount && !searching && onOpenEditor && (
              <>
                <span aria-hidden="true">·</span>
                <button type="button" onClick={onOpenEditor}>
                  {t("在编辑器中打开")}
                </button>
              </>
            )}
          </div>
        )}
        {error && (
          <p id="code-search-error" className="code-search-error" role="alert">
            {error}
          </p>
        )}
        {replaceError && !replacementPreview && (
          <p className="code-search-error" role="alert">
            {replaceError}
          </p>
        )}
        {resultTree}
        {!error && notices}
      </div>
    ),
    editorActions: (
      <>
        <EditorActionButton
          label={t("刷新")}
          icon="refresh"
          onClick={() => setRun((value) => value + 1)}
        />
        <EditorActionButton label={t("新建搜索")} icon="search-plus" onClick={reset} />
      </>
    ),
    editor: (
      <section className="code-search-editor" aria-label={t("搜索结果编辑器")}>
        <div className="core-document-header">
          <span>
            {t("搜索：")}
            {query || t("（空）")}
            {status ? ` · ${status}` : ""}
          </span>
        </div>
        <div className="code-search-editor-results">
          {error && (
            <p className="code-search-error" role="alert">
              {error}
            </p>
          )}
          {replaceError && !replacementPreview && (
            <p className="code-search-error" role="alert">
              {replaceError}
            </p>
          )}
          {resultTree}
          {notices}
        </div>
      </section>
    ),
    focus: (replace?: boolean) => {
      if (replace !== undefined) setReplaceOpen(replace);
      requestAnimationFrame(() => {
        (replace && query ? replaceInput.current : inputRef.current)?.focus();
      });
    },
    dialog: replacementPreview ? (
      <ReplacementDialog
        preview={replacementPreview.result}
        request={replacementPreview.request}
        busy={replacementBusy}
        error={replaceError}
        onClose={() => setReplacementPreview(undefined)}
        onApply={() => void applyReplacement()}
      />
    ) : null,
  };
}
