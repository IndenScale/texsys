import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { NavigatorMenu, type NavigatorMenuItem } from "./NavigatorMenu";
import { Icon } from "./ui";
import { t } from "./i18n";
import { getStudioHost } from "./studio-host";
import {
  buildCompoundLines,
  filterOutputLines,
  formatChannelText,
  formatExportBundle,
  outputStore,
  splitFilterTerms,
  useOutputStore,
  type OutputChannel,
  type OutputLogLine,
} from "./output-model";

export { outputStore };

function resolveChannelLabel(channel: OutputChannel): string {
  return channel.translateLabel ? t(channel.label) : channel.label;
}

function sanitizeFilename(name: string): string {
  const cleaned = name
    .trim()
    .replace(/[\\/:*?"<>|]+/g, "-")
    .replace(/\s+/g, "-");
  return cleaned || "output";
}

async function saveTextFile(suggestedName: string, content: string): Promise<boolean> {
  try {
    const files = getStudioHost().workspace.files;
    if (files?.pickSave && files?.writeText) {
      const target = await files.pickSave(suggestedName);
      if (!target) return false;
      await files.writeText(target, content);
      return true;
    }
  } catch {
    // Fall back to browser download when host file picker is unavailable.
  }
  const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = suggestedName;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
  return true;
}

async function pickTextFile(): Promise<{ name: string; content: string } | undefined> {
  try {
    const files = getStudioHost().workspace.files;
    if (files?.pickFile && files?.readText) {
      const picked = await files.pickFile();
      if (!picked) return undefined;
      const content = await files.readText(picked);
      return { name: picked.name, content };
    }
  } catch {
    // Fall back to hidden <input type="file"> when host picker is unavailable.
  }
  return new Promise((resolve) => {
    const input = document.createElement("input");
    input.type = "file";
    input.accept = ".log,.txt,text/plain";
    input.onchange = async () => {
      const file = input.files?.[0];
      if (!file) {
        resolve(undefined);
        return;
      }
      const content = await file.text();
      resolve({ name: file.name, content });
    };
    input.click();
  });
}

function highlightText(text: string, includeTerms: readonly string[]): React.ReactNode {
  if (!includeTerms.length || !text) return text;
  const escaped = includeTerms.map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const regex = new RegExp(`(${escaped.join("|")})`, "gi");
  const parts = text.split(regex);
  if (parts.length <= 1) return text;
  return parts.map((part, index) =>
    index % 2 === 1 ? (
      <mark key={index} className="output-match">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

export type OutputPanelState = {
  channels: readonly OutputChannel[];
  activeChannel: OutputChannel;
  activeLabel: string;
  filter: string;
  setFilter: (value: string) => void;
  scrollLocked: boolean;
  toggleScrollLocked: () => void;
  wordWrap: boolean;
  toggleWordWrap: () => void;
  lines: OutputLogLine[];
  filteredLines: OutputLogLine[];
  includeTerms: string[];
  clearActiveChannel: () => void;
  selectChannel: (id: string) => void;
  channelMenuItems: NavigatorMenuItem[];
  moreMenuItems: NavigatorMenuItem[];
  openInEditor: () => void;
  compoundDialogOpen: boolean;
  setCompoundDialogOpen: (open: boolean) => void;
  createCompoundChannel: (name: string, sourceIds: string[]) => void;
};

export function useOutputPanelState({
  notify,
  openOutputInEditor,
  openOutputInNewWindow,
}: {
  notify?: (message: string, isError?: boolean) => void;
  openOutputInEditor?: (title: string, content: string) => void;
  openOutputInNewWindow?: (title: string, content: string) => void;
}): OutputPanelState {
  const { channels, activeChannelId } = useOutputStore();
  const [filter, setFilter] = useState("");
  const [scrollLocked, setScrollLocked] = useState(false);
  const [wordWrap, setWordWrap] = useState(false);
  const [compoundDialogOpen, setCompoundDialogOpen] = useState(false);

  const activeChannel = useMemo(
    () => channels.find((channel) => channel.id === activeChannelId) ?? channels[0],
    [channels, activeChannelId],
  );
  const activeLabel = resolveChannelLabel(activeChannel);

  const lines = useMemo(() => {
    if (activeChannel.group === "compound" && activeChannel.sourceIds?.length) {
      return buildCompoundLines(channels, activeChannel.sourceIds, resolveChannelLabel);
    }
    return activeChannel.lines;
  }, [activeChannel, channels]);

  const filteredLines = useMemo(() => filterOutputLines(lines, filter), [lines, filter]);
  const includeTerms = useMemo(() => splitFilterTerms(filter).include, [filter]);

  const selectChannel = useCallback((id: string) => {
    outputStore.setActiveChannel(id);
  }, []);

  const clearActiveChannel = useCallback(() => {
    outputStore.clear(activeChannel.id);
  }, [activeChannel.id]);

  const toggleScrollLocked = useCallback(() => {
    setScrollLocked((current) => !current);
  }, []);

  const toggleWordWrap = useCallback(() => {
    setWordWrap((current) => !current);
  }, []);

  const openInEditor = useCallback(() => {
    const content = formatChannelText(filteredLines);
    const title = t("输出 - {name}", { name: activeLabel });
    if (openOutputInEditor) {
      openOutputInEditor(title, content);
    } else {
      notify?.(t("当前没有打开的工作区编辑器。"), true);
    }
  }, [activeLabel, filteredLines, notify, openOutputInEditor]);

  const openInNewWindow = useCallback(() => {
    const content = formatChannelText(filteredLines);
    const title = t("输出 - {name}", { name: activeLabel });
    if (openOutputInNewWindow) {
      openOutputInNewWindow(title, content);
    } else {
      notify?.(t("当前无法在新窗口中打开输出。"), true);
    }
  }, [activeLabel, filteredLines, notify, openOutputInNewWindow]);

  const saveOutputAs = useCallback(async () => {
    const content = formatChannelText(filteredLines);
    const suggestedName = `${sanitizeFilename(activeLabel)}.log`;
    const saved = await saveTextFile(suggestedName, content);
    if (saved) notify?.(t("已保存输出日志：{name}", { name: suggestedName }));
  }, [activeLabel, filteredLines, notify]);

  const exportLogs = useCallback(async () => {
    const bundle = formatExportBundle(channels, resolveChannelLabel);
    const content = bundle || formatChannelText(lines);
    const suggestedName = "texsys-logs.log";
    const saved = await saveTextFile(suggestedName, content);
    if (saved) notify?.(t("已导出日志：{name}", { name: suggestedName }));
  }, [channels, lines, notify]);

  const importLogs = useCallback(async () => {
    const picked = await pickTextFile();
    if (!picked) return;
    outputStore.importLogChannel(picked.name, picked.content);
    notify?.(t("已导入日志：{name}", { name: picked.name }));
  }, [notify]);

  const createCompoundChannel = useCallback((name: string, sourceIds: string[]) => {
    const trimmed = name.trim();
    if (!trimmed || sourceIds.length < 2) return;
    outputStore.addCompoundChannel(trimmed, sourceIds);
    setCompoundDialogOpen(false);
  }, []);

  const channelMenuItems: NavigatorMenuItem[] = useMemo(() => {
    const topGroup = channels.filter((channel) => channel.group !== "builtin");
    const builtinGroup = channels.filter((channel) => channel.group === "builtin");
    const items: NavigatorMenuItem[] = [];
    for (const channel of topGroup) {
      items.push({
        id: channel.id,
        label: resolveChannelLabel(channel),
        checked: channel.id === activeChannel.id,
        run: () => selectChannel(channel.id),
      });
    }
    builtinGroup.forEach((channel, index) => {
      items.push({
        id: channel.id,
        label: resolveChannelLabel(channel),
        checked: channel.id === activeChannel.id,
        separator: index === 0 && topGroup.length > 0,
        run: () => selectChannel(channel.id),
      });
    });
    return items;
  }, [activeChannel.id, channels, selectChannel]);

  const moreMenuItems: NavigatorMenuItem[] = useMemo(
    () => [
      {
        label: t("在编辑器中打开输出"),
        run: openInEditor,
      },
      {
        label: t("在新窗口中打开输出"),
        run: openInNewWindow,
      },
      {
        label: t("将输出另存为…"),
        separator: true,
        run: () => void saveOutputAs(),
      },
      {
        label: t("导出日志…"),
        run: () => void exportLogs(),
      },
      {
        label: t("添加复合日志…"),
        separator: true,
        run: () => setCompoundDialogOpen(true),
      },
      {
        label: t("导入日志…"),
        run: () => void importLogs(),
      },
    ],
    [exportLogs, importLogs, openInEditor, openInNewWindow, saveOutputAs],
  );

  return {
    channels,
    activeChannel,
    activeLabel,
    filter,
    setFilter,
    scrollLocked,
    toggleScrollLocked,
    wordWrap,
    toggleWordWrap,
    lines,
    filteredLines,
    includeTerms,
    clearActiveChannel,
    selectChannel,
    channelMenuItems,
    moreMenuItems,
    openInEditor,
    compoundDialogOpen,
    setCompoundDialogOpen,
    createCompoundChannel,
  };
}

export function OutputToolbar({
  state,
  hiddenActions,
}: {
  state: OutputPanelState;
  hiddenActions?: ReadonlySet<string>;
}) {
  const hideFilter = Boolean(hiddenActions?.has("filter"));
  const hideChannel = Boolean(hiddenActions?.has("channel"));
  const hideClear = Boolean(hiddenActions?.has("clear"));
  const hideLock = Boolean(hiddenActions?.has("lock"));

  const overflowPrefix: NavigatorMenuItem[] = [];
  if (hideChannel) {
    overflowPrefix.push({
      label: t("选择输出通道"),
      submenu: state.channelMenuItems,
    });
  }
  if (hideClear) {
    overflowPrefix.push({
      label: t("清空输出"),
      run: state.clearActiveChannel,
    });
  }
  if (hideLock) {
    overflowPrefix.push({
      label: state.scrollLocked ? t("解锁输出滚动") : t("锁定输出滚动"),
      checked: state.scrollLocked,
      checkbox: true,
      run: state.toggleScrollLocked,
    });
  }

  const combinedMoreItems: NavigatorMenuItem[] =
    overflowPrefix.length > 0
      ? [
          ...overflowPrefix,
          ...state.moreMenuItems.map((item, index) =>
            index === 0 ? { ...item, separator: true } : item,
          ),
        ]
      : state.moreMenuItems;

  return (
    <>
      {!hideFilter && (
        <div className="output-filter-box" data-action-id="output:filter">
          <input
            type="text"
            className="output-filter-input"
            value={state.filter}
            onChange={(event) => state.setFilter(event.target.value)}
            placeholder={t("筛选器")}
            aria-label={t("筛选输出")}
          />
          {state.filter && (
            <button
              type="button"
              className="output-filter-clear"
              title={t("清除筛选")}
              aria-label={t("清除筛选")}
              onClick={() => state.setFilter("")}
            >
              <Icon name="close" size={12} strokeWidth={1.7} />
            </button>
          )}
        </div>
      )}

      {!hideChannel && (
        <span className="bottom-panel-action-slot" data-action-id="output:channel">
          <NavigatorMenu
            label={t("选择输出通道")}
            title={state.activeLabel}
            items={state.channelMenuItems}
            placement="start"
            direction="auto"
            triggerClassName="output-channel-select"
            menuClassName="output-channel-menu"
            triggerIcon={
              <>
                <span className="output-channel-select-label">{state.activeLabel}</span>
                <Icon name="chevron-down" size={13} strokeWidth={1.6} />
              </>
            }
          />
        </span>
      )}

      {!hideClear && (
        <button
          type="button"
          className="panel-header-action"
          data-action-id="output:clear"
          title={t("清空输出")}
          aria-label={t("清空输出")}
          onClick={state.clearActiveChannel}
        >
          <Icon name="clear-search" size={15} strokeWidth={1.6} />
        </button>
      )}

      {!hideLock && (
        <button
          type="button"
          className={`panel-header-action${state.scrollLocked ? " is-active" : ""}`}
          data-action-id="output:lock"
          title={state.scrollLocked ? t("解锁输出滚动") : t("锁定输出滚动")}
          aria-label={state.scrollLocked ? t("解锁输出滚动") : t("锁定输出滚动")}
          aria-pressed={state.scrollLocked}
          onClick={state.toggleScrollLocked}
        >
          <Icon name="lock" size={14} strokeWidth={1.6} />
        </button>
      )}

      <span className="bottom-panel-action-slot" data-action-id="output:more">
        <NavigatorMenu
          label={t("更多操作…")}
          title={t("更多操作…")}
          items={combinedMoreItems}
          placement="end"
          direction="auto"
          triggerClassName="panel-header-action"
          triggerIcon={<Icon name="more" size={16} strokeWidth={1.5} />}
        />
      </span>

      <div className="panel-actions-separator" data-action-id="output:sep" aria-hidden="true" />
    </>
  );
}

export function OutputViewport({ state, fontSize }: { state: OutputPanelState; fontSize: number }) {
  const scrollRef = useRef<HTMLDivElement>(null);
  const [contextPoint, setContextPoint] = useState<{ x: number; y: number } | null>(null);

  useEffect(() => {
    if (state.scrollLocked) return;
    const node = scrollRef.current;
    if (!node) return;
    node.scrollTop = node.scrollHeight;
  }, [state.filteredLines, state.activeChannel.id, state.scrollLocked]);

  const viewportMenuItems: NavigatorMenuItem[] = useMemo(
    () => [
      {
        label: t("复制"),
        run: () => {
          const selection = window.getSelection()?.toString();
          const text = selection || formatChannelText(state.filteredLines);
          if (text) void navigator.clipboard?.writeText(text);
        },
      },
      {
        label: t("全选"),
        run: () => {
          const node = scrollRef.current;
          if (!node) return;
          const range = document.createRange();
          range.selectNodeContents(node);
          const selection = window.getSelection();
          selection?.removeAllRanges();
          selection?.addRange(range);
        },
      },
      {
        label: t("清空输出"),
        separator: true,
        run: state.clearActiveChannel,
      },
      {
        label: t("自动换行"),
        checkbox: true,
        checked: state.wordWrap,
        run: state.toggleWordWrap,
      },
      {
        label: t("在编辑器中打开输出"),
        separator: true,
        run: state.openInEditor,
      },
    ],
    [
      state.clearActiveChannel,
      state.filteredLines,
      state.openInEditor,
      state.toggleWordWrap,
      state.wordWrap,
    ],
  );

  const hasLines = state.lines.length > 0;
  const hasFilteredLines = state.filteredLines.length > 0;

  return (
    <>
      <div
        ref={scrollRef}
        className={`output-viewport${state.wordWrap ? " is-wrapped" : ""}`}
        role="log"
        aria-label={t("输出：{name}", { name: state.activeLabel })}
        aria-live="off"
        tabIndex={0}
        style={{ fontSize }}
        onContextMenu={(event) => {
          event.preventDefault();
          event.stopPropagation();
          setContextPoint({ x: event.clientX, y: event.clientY });
        }}
      >
        {hasFilteredLines ? (
          <div className="output-lines">
            {state.filteredLines.map((line, index) => (
              <div key={line.id} className={`output-line${line.level ? ` is-${line.level}` : ""}`}>
                <span className="output-line-number" aria-hidden="true">
                  {index + 1}
                </span>
                <span className="output-line-body">
                  {line.timestamp && (
                    <span className="output-timestamp">
                      {highlightText(line.timestamp, state.includeTerms)}{" "}
                    </span>
                  )}
                  {line.sourceChannel && (
                    <span className="output-source-tag">
                      [{highlightText(line.sourceChannel, state.includeTerms)}]{" "}
                    </span>
                  )}
                  <span className="output-line-text">
                    {highlightText(line.text, state.includeTerms)}
                  </span>
                </span>
              </div>
            ))}
          </div>
        ) : hasLines ? (
          <div className="problems-empty-state">
            <span>{t("没有与当前筛选条件匹配的输出。")}</span>
            <button
              type="button"
              className="problems-clear-link"
              onClick={() => state.setFilter("")}
            >
              {t("清除筛选")}
            </button>
          </div>
        ) : (
          <div className="output-empty-canvas" aria-label={t("暂无输出内容。")}>
            <span className="output-empty-cursor" aria-hidden="true" />
          </div>
        )}
      </div>

      {contextPoint && (
        <NavigatorMenu
          label={t("输出操作")}
          point={contextPoint}
          onDismiss={() => setContextPoint(null)}
          items={viewportMenuItems}
        />
      )}

      {state.compoundDialogOpen && (
        <CompoundLogDialog
          channels={state.channels}
          onClose={() => state.setCompoundDialogOpen(false)}
          onCreate={state.createCompoundChannel}
        />
      )}
    </>
  );
}

function CompoundLogDialog({
  channels,
  onClose,
  onCreate,
}: {
  channels: readonly OutputChannel[];
  onClose: () => void;
  onCreate: (name: string, sourceIds: string[]) => void;
}) {
  const selectable = useMemo(
    () => channels.filter((channel) => channel.group !== "compound"),
    [channels],
  );
  const existingCompoundCount = useMemo(
    () => channels.filter((channel) => channel.group === "compound").length,
    [channels],
  );
  const [name, setName] = useState(t("复合日志 {index}", { index: existingCompoundCount + 1 }));
  const [selectedIds, setSelectedIds] = useState<string[]>(() =>
    selectable.slice(0, 2).map((channel) => channel.id),
  );

  const toggleSource = (id: string) => {
    setSelectedIds((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  };

  const canSubmit = name.trim().length > 0 && selectedIds.length >= 2;

  return (
    <div
      className="output-modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label={t("添加复合日志")}
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="output-modal-card">
        <div className="output-modal-header">
          <strong>{t("添加复合日志")}</strong>
          <button
            type="button"
            className="panel-header-action"
            aria-label={t("关闭")}
            onClick={onClose}
          >
            <Icon name="close" size={14} strokeWidth={1.6} />
          </button>
        </div>
        <div className="output-modal-body">
          <label className="output-modal-field">
            <span>{t("复合日志名称")}</span>
            <input
              type="text"
              value={name}
              onChange={(event) => setName(event.target.value)}
              autoFocus
            />
          </label>
          <div className="output-modal-field">
            <span>{t("选择要合并的日志通道（至少选择 2 项）")}</span>
            <div className="output-modal-checklist">
              {selectable.map((channel) => {
                const checked = selectedIds.includes(channel.id);
                return (
                  <label key={channel.id} className="output-modal-check">
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleSource(channel.id)}
                    />
                    <span>{resolveChannelLabel(channel)}</span>
                  </label>
                );
              })}
            </div>
          </div>
        </div>
        <div className="output-modal-footer">
          <button type="button" className="output-modal-btn" onClick={onClose}>
            {t("取消")}
          </button>
          <button
            type="button"
            className="output-modal-btn is-primary"
            disabled={!canSubmit}
            onClick={() => onCreate(name, selectedIds)}
          >
            {t("创建")}
          </button>
        </div>
      </div>
    </div>
  );
}
