import { t } from "./i18n";
import React, {
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type Ref,
} from "react";
import { writeAgentContextDrag } from "./agent-context";
import { FileIcon } from "./FileIcon";
import { Icon } from "./ui";
import { explorerCreationIndex, type TreeEntry } from "./workspace-model";

const ROW_HEIGHT = 22;
const VIRTUALIZE_THRESHOLD = 200;
const OVERSCAN = 20;

function findScrollContainer(element: HTMLElement | null): HTMLElement | null {
  let node = element?.parentElement ?? null;
  while (node) {
    const overflowY = getComputedStyle(node).overflowY;
    if (overflowY === "auto" || overflowY === "scroll" || overflowY === "overlay") return node;
    node = node.parentElement;
  }
  return element?.parentElement ?? null;
}

export type ExplorerCreation = {
  action: "create" | "mkdir";
  parent: string;
  value: string;
  error?: string;
  focus: number;
};

/** Flat visible rows share fixed twistie/icon slots; depth only changes the indent. */
export function ExplorerTree({
  entries,
  root,
  expanded,
  selected,
  dirtyPaths,
  label = t("项目文件"),
  select,
  toggle,
  open,
  contextMenu,
  dragAgentContext,
  isDraggable,
  onDragEntry,
  rename,
  remove,
  creation,
  creating,
  changeCreation,
  submitCreation,
  cancelCreation,
  focusRequest,
  focusHandled,
  focusParent,
}: {
  entries: TreeEntry[];
  root?: { name: string; expanded: boolean; toggle: () => void; ref?: Ref<HTMLButtonElement> };
  expanded: Set<string>;
  selected: string;
  dirtyPaths?: Set<string>;
  label?: string;
  select: (path: string) => void;
  toggle: (path: string) => void;
  open: (path: string, keyboard: boolean) => void;
  dragAgentContext?: boolean;
  isDraggable?: (path: string) => boolean;
  onDragEntry?: (path: string, transfer: DataTransfer) => void;
  contextMenu?: (path: string, x: number, y: number) => void;
  rename?: () => void;
  remove?: () => void;
  creation?: ExplorerCreation;
  creating?: boolean;
  changeCreation?: (value: string) => void;
  submitCreation?: () => void;
  cancelCreation?: () => void;
  focusRequest?: { path: string; token: number };
  focusHandled?: () => void;
  focusParent?: () => void;
}) {
  const treeRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const focusedRequest = useRef<number | undefined>(undefined);
  const pendingFocusPath = useRef<string | undefined>(undefined);
  const [viewport, setViewport] = useState({ scrollTop: 0, height: 0 });

  const visibleEntries: TreeEntry[] = useMemo(
    () =>
      root
        ? [
            { path: "", name: root.name, directory: true, depth: 0 },
            ...(root.expanded
              ? entries.map((entry) => ({ ...entry, depth: entry.depth + 1 }))
              : []),
          ]
        : entries,
    [entries, root?.name, root?.expanded],
  );

  const creationRowIndex = useMemo(() => {
    if (!creation || (root && !root.expanded)) return -1;
    const index = explorerCreationIndex(entries, creation.parent, creation.action === "mkdir");
    if (index < 0 || (creation.parent && !expanded.has(creation.parent))) return -1;
    return index + (root ? 1 : 0);
  }, [creation, entries, expanded, root?.expanded]);

  const totalRows = visibleEntries.length + (creationRowIndex >= 0 ? 1 : 0);
  const shouldVirtualize = totalRows > VIRTUALIZE_THRESHOLD;

  useEffect(() => {
    const tree = treeRef.current;
    if (!tree || !shouldVirtualize) return;
    const container = findScrollContainer(tree);
    if (!container) return;
    const sync = () => {
      const treeRect = tree.getBoundingClientRect();
      const containerRect = container.getBoundingClientRect();
      const offset = Math.max(0, containerRect.top - treeRect.top);
      const height = container.clientHeight;
      setViewport((previous) =>
        previous.scrollTop === offset && previous.height === height
          ? previous
          : { scrollTop: offset, height },
      );
    };
    sync();
    container.addEventListener("scroll", sync, { passive: true });
    const observer = typeof ResizeObserver !== "undefined" ? new ResizeObserver(sync) : undefined;
    observer?.observe(container);
    return () => {
      container.removeEventListener("scroll", sync);
      observer?.disconnect();
    };
  }, [shouldVirtualize]);

  const virtualize = shouldVirtualize && viewport.height > 0;
  const startIndex = virtualize
    ? Math.max(0, Math.floor(viewport.scrollTop / ROW_HEIGHT) - OVERSCAN)
    : 0;
  const endIndex = virtualize
    ? Math.min(totalRows, Math.ceil((viewport.scrollTop + viewport.height) / ROW_HEIGHT) + OVERSCAN)
    : totalRows;

  const scrollRowIntoView = (rowIndex: number) => {
    const tree = treeRef.current;
    if (!tree) return;
    const container = findScrollContainer(tree);
    if (!container || !container.clientHeight) return;
    const treeRect = tree.getBoundingClientRect();
    const containerRect = container.getBoundingClientRect();
    const rowTop = rowIndex * ROW_HEIGHT;
    const rowBottom = rowTop + ROW_HEIGHT;
    const visibleTop = Math.max(0, containerRect.top - treeRect.top);
    const visibleBottom = visibleTop + container.clientHeight;
    if (rowTop < visibleTop) {
      container.scrollTop += rowTop - visibleTop;
    } else if (rowBottom > visibleBottom) {
      container.scrollTop += rowBottom - visibleBottom;
    }
  };

  useLayoutEffect(() => {
    if (creation) {
      if (virtualize && creationRowIndex >= 0) scrollRowIntoView(creationRowIndex);
      inputRef.current?.focus();
      inputRef.current?.scrollIntoView({ block: "nearest" });
    }
  }, [creation?.focus, root?.expanded, creationRowIndex, virtualize]);

  useLayoutEffect(() => {
    const focusPath = pendingFocusPath.current;
    if (focusPath !== undefined) {
      const row = Array.from(
        treeRef.current?.querySelectorAll<HTMLButtonElement>("[data-tree-path]") ?? [],
      ).find((item) => item.dataset.treePath === focusPath);
      if (row) {
        pendingFocusPath.current = undefined;
        row.focus();
        row.scrollIntoView({ block: "nearest" });
      }
    }
  }, [startIndex, endIndex, visibleEntries]);

  useLayoutEffect(() => {
    if (!focusRequest || focusedRequest.current === focusRequest.token) return;
    const row = Array.from(
      treeRef.current?.querySelectorAll<HTMLButtonElement>("[data-tree-path]") ?? [],
    ).find((item) => item.dataset.treePath === focusRequest.path);
    if (row) {
      row.focus();
      row.scrollIntoView({ block: "nearest" });
      focusedRequest.current = focusRequest.token;
      focusHandled?.();
    } else if (virtualize) {
      const targetIndex = visibleEntries.findIndex((item) => item.path === focusRequest.path);
      if (targetIndex >= 0) {
        const rowIndex =
          creationRowIndex >= 0 && targetIndex >= creationRowIndex ? targetIndex + 1 : targetIndex;
        scrollRowIntoView(rowIndex);
      }
    }
  }, [entries, focusRequest, root?.expanded, startIndex, endIndex, virtualize, creationRowIndex]);
  const isExpanded = (entry: TreeEntry) =>
    root && entry.path === "" ? root.expanded : expanded.has(entry.path);
  const toggleEntry = (entry: TreeEntry) =>
    root && entry.path === "" ? root.toggle() : toggle(entry.path);
  const selectedEntry = visibleEntries.find((entry) => entry.path === selected);
  const activeBranch = selectedEntry
    ? selectedEntry.directory && isExpanded(selectedEntry)
      ? selected
      : selected.split("/").slice(0, -1).join("/")
    : undefined;
  const tabStop = selectedEntry?.path ?? visibleEntries[0]?.path;
  const renderEntry = (entry: TreeEntry, entryIndex: number) => {
    const isRoot = Boolean(root && entry.path === "");
    const parts = entry.path.split("/");
    const ancestors = [
      "",
      ...parts.slice(0, -1).map((_, index) => parts.slice(0, index + 1).join("/")),
    ];
    const split = entry.directory && entry.opensDocument;
    const entryExpanded = isExpanded(entry);
    const indent = { "--tree-depth": entry.depth + 1 } as CSSProperties;
    const customDrag = Boolean(isDraggable?.(entry.path) && onDragEntry);
    const draggable = (dragAgentContext && !entry.virtual) || customDrag;
    const row = (
      <button
        key={entry.path}
        ref={isRoot ? root?.ref : undefined}
        data-tree-path={entry.path}
        tabIndex={entry.path === tabStop ? 0 : -1}
        role="treeitem"
        aria-level={entry.depth + 1}
        aria-setsize={visibleEntries.length}
        aria-posinset={entryIndex + 1}
        aria-description={entry.detail}
        aria-selected={selected === entry.path}
        aria-expanded={entry.directory ? entryExpanded : undefined}
        className={`core-tree-row${isRoot ? " core-project-root" : ""}${selected === entry.path ? " selected" : ""}`}
        style={indent}
        title={
          entry.detail
            ? `${entry.name} · ${entry.detail}`
            : entry.virtual || isRoot
              ? entry.name
              : entry.path
        }
        draggable={draggable || undefined}
        onDragStart={
          draggable
            ? (event) => {
                select(entry.path);
                if (customDrag) {
                  onDragEntry!(entry.path, event.dataTransfer);
                } else {
                  writeAgentContextDrag(
                    event.dataTransfer,
                    entry.directory
                      ? { kind: "directory", path: entry.path || ".", label: entry.name }
                      : { kind: "file", path: entry.path },
                  );
                }
              }
            : undefined
        }
        onFocus={() => select(entry.path)}
        onContextMenu={(event) => {
          if (entry.virtual || !contextMenu) return;
          event.preventDefault();
          select(entry.path);
          contextMenu(entry.path, event.clientX, event.clientY);
        }}
        onClick={(event) => {
          select(entry.path);
          if (entry.directory && !split) toggleEntry(entry);
          else open(entry.path, event.detail === 0);
        }}
      >
        <span className="core-tree-guides" aria-hidden="true">
          {!isRoot &&
            ancestors.map((path, depth) => (
              <span
                key={path}
                className={`core-tree-guide ${path === activeBranch ? "active" : ""}`}
                style={{ "--guide-depth": depth + (root ? 1 : 0) } as CSSProperties}
              />
            ))}
        </span>
        <span className="core-tree-twistie" aria-hidden="true">
          {entry.directory && !split && <Icon name="chevron" size={12} expanded={entryExpanded} />}
        </span>
        {!isRoot && (entry.icon || split || !entry.directory) && (
          <span className="core-tree-icon" aria-hidden="true">
            {entry.icon || entry.directory ? (
              <Icon name={entry.icon ?? "folder"} size={16} />
            ) : (
              <FileIcon path={entry.path} />
            )}
          </span>
        )}
        <span className="core-entry-name">{entry.name}</span>
        {entry.detail && (
          <small className="core-tree-detail" aria-hidden="true">
            {entry.detail}
          </small>
        )}
        {dirtyPaths?.has(entry.path) && <span className="core-dirty" title={t("未保存")} />}
      </button>
    );
    if (!split) return row;
    return (
      <div
        className="core-tree-document-folder"
        role="presentation"
        style={indent}
        key={entry.path}
      >
        {row}
        <button
          type="button"
          className="core-tree-document-toggle"
          tabIndex={-1}
          aria-label={t(entryExpanded ? "折叠 {0}" : "展开 {0}", { 0: entry.name })}
          aria-expanded={entryExpanded}
          onClick={(event) => {
            (event.currentTarget.previousElementSibling as HTMLButtonElement).focus();
            toggle(entry.path);
          }}
        >
          <Icon name="chevron" size={12} expanded={entryExpanded} />
        </button>
      </div>
    );
  };
  const renderCreationRow = () =>
    creation ? (
      <div
        key="creation"
        className="core-tree-creation"
        style={
          {
            "--tree-depth":
              (creation.parent ? creation.parent.split("/").length + 1 : 1) + (root ? 1 : 0),
          } as CSSProperties
        }
      >
        <div className="core-tree-row">
          <span className="core-tree-twistie" aria-hidden="true">
            {creation.action === "mkdir" && <Icon name="chevron" size={12} expanded={false} />}
          </span>
          <span className="core-tree-icon" aria-hidden="true">
            {creation.action === "mkdir" ? (
              <Icon name="folder" size={16} />
            ) : (
              <FileIcon path={creation.value} />
            )}
          </span>
          <input
            ref={inputRef}
            aria-label={t(creation.action === "mkdir" ? "新文件夹名称" : "新文件名称")}
            value={creation.value}
            readOnly={creating}
            aria-busy={creating}
            aria-invalid={Boolean(creation.error)}
            aria-describedby={creation.error ? "core-tree-create-error" : undefined}
            autoComplete="off"
            spellCheck={false}
            onChange={(event) => changeCreation?.(event.target.value)}
            onKeyDown={(event) => {
              event.stopPropagation();
              if (event.nativeEvent.isComposing || event.keyCode === 229 || creating) return;
              if (event.key === "Enter") {
                event.preventDefault();
                submitCreation?.();
              } else if (event.key === "Escape") {
                event.preventDefault();
                cancelCreation?.();
              }
            }}
          />
        </div>
        {creation.error && (
          <div id="core-tree-create-error" className="core-tree-create-error" role="alert">
            {creation.error}
          </div>
        )}
      </div>
    ) : null;

  const rows: React.ReactNode[] = [];
  for (let rowIndex = startIndex; rowIndex < endIndex; rowIndex++) {
    if (creationRowIndex >= 0 && rowIndex === creationRowIndex) {
      rows.push(renderCreationRow());
    } else {
      const entryIndex =
        creationRowIndex >= 0 && rowIndex > creationRowIndex ? rowIndex - 1 : rowIndex;
      const entry = visibleEntries[entryIndex];
      if (entry) rows.push(renderEntry(entry, entryIndex));
    }
  }

  const focusEntryAt = (targetIndex: number) => {
    const targetEntry = visibleEntries[targetIndex];
    if (!targetEntry) return;
    const mounted = Array.from(
      treeRef.current?.querySelectorAll<HTMLButtonElement>('[role="treeitem"]') ?? [],
    ).find((item) => item.dataset.treePath === targetEntry.path);
    if (mounted) {
      mounted.focus();
      mounted.scrollIntoView({ block: "nearest" });
      return;
    }
    select(targetEntry.path);
    pendingFocusPath.current = targetEntry.path;
    const rowIndex =
      creationRowIndex >= 0 && targetIndex >= creationRowIndex ? targetIndex + 1 : targetIndex;
    scrollRowIntoView(rowIndex);
  };

  return (
    <div
      ref={treeRef}
      className="core-file-tree"
      role="tree"
      aria-label={label}
      onKeyDown={(event) => {
        if (
          (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) &&
          contextMenu
        ) {
          const row = (event.target as HTMLElement).closest<HTMLElement>("[data-tree-path]");
          const entry = visibleEntries.find((item) => item.path === row?.dataset.treePath);
          if (row && entry && !entry.virtual) {
            event.preventDefault();
            const { left, bottom } = row.getBoundingClientRect();
            contextMenu(entry.path, left, bottom);
            return;
          }
        }
        if (
          event.key === "F2" &&
          selectedEntry &&
          !(root && selectedEntry.path === "") &&
          !selectedEntry.virtual &&
          rename
        ) {
          event.preventDefault();
          rename();
          return;
        }
        if (
          event.key === "Delete" &&
          selectedEntry &&
          !(root && selectedEntry.path === "") &&
          !selectedEntry.virtual &&
          remove
        ) {
          event.preventDefault();
          remove();
          return;
        }
        if (!["ArrowDown", "ArrowUp", "Home", "End", "ArrowRight", "ArrowLeft"].includes(event.key))
          return;
        const currentRow = (event.target as HTMLElement).closest<HTMLElement>('[role="treeitem"]');
        const currentPath = currentRow?.dataset.treePath;
        const index =
          currentPath === undefined
            ? -1
            : visibleEntries.findIndex((item) => item.path === currentPath);
        const entry = visibleEntries[index];
        if (!entry) return;
        event.preventDefault();
        if (
          !root &&
          focusParent &&
          (event.key === "Home" || (event.key === "ArrowUp" && index === 0))
        ) {
          focusParent();
          return;
        }
        if (event.key === "ArrowRight") {
          if (!entry.directory) return;
          if (!isExpanded(entry)) toggleEntry(entry);
          else if (visibleEntries[index + 1]?.depth === entry.depth + 1) focusEntryAt(index + 1);
          return;
        }
        if (event.key === "ArrowLeft") {
          if (entry.directory && isExpanded(entry)) toggleEntry(entry);
          else {
            const parent = entry.path.split("/").slice(0, -1).join("/");
            if (!parent && !root) focusParent?.();
            else {
              const parentIndex = visibleEntries.findIndex((item) => item.path === parent);
              if (parentIndex >= 0) focusEntryAt(parentIndex);
            }
          }
          return;
        }
        const target =
          event.key === "Home"
            ? 0
            : event.key === "End"
              ? visibleEntries.length - 1
              : event.key === "ArrowUp"
                ? Math.max(0, index - 1)
                : Math.min(visibleEntries.length - 1, index + 1);
        focusEntryAt(target);
      }}
    >
      {virtualize && startIndex > 0 && (
        <div style={{ height: startIndex * ROW_HEIGHT }} aria-hidden="true" />
      )}
      {rows}
      {virtualize && endIndex < totalRows && (
        <div style={{ height: (totalRows - endIndex) * ROW_HEIGHT }} aria-hidden="true" />
      )}
    </div>
  );
}
