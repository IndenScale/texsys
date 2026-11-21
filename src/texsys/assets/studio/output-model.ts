import { useSyncExternalStore } from "react";
import type { PluginManifest } from "./sdk";

export type OutputChannelGroup = "extension" | "builtin" | "compound" | "imported";
export type OutputLogLevel = "trace" | "debug" | "info" | "warning" | "error";

export type OutputLogLine = {
  id: number;
  timestamp?: string;
  level?: OutputLogLevel;
  text: string;
  sourceChannel?: string;
};

export type OutputChannel = {
  id: string;
  label: string;
  translateLabel?: boolean;
  group: OutputChannelGroup;
  lines: OutputLogLine[];
  sourceIds?: string[];
};

const MAX_LINES_PER_CHANNEL = 50000;

const TIMESTAMP_PREFIX_RE =
  /^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?|\[\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?\]|\d{2}:\d{2}:\d{2}(?:\.\d{1,3})?)\s+/;

const LEVEL_PATTERNS: readonly { level: OutputLogLevel; pattern: RegExp }[] = [
  { level: "error", pattern: /(?:\[(?:error|err|fatal)\]|\b(?:ERROR|FATAL)\b)/i },
  { level: "warning", pattern: /(?:\[(?:warn|warning)\]|\b(?:WARN|WARNING)\b)/i },
  { level: "info", pattern: /(?:\[info\]|\bINFO\b)/i },
  { level: "debug", pattern: /(?:\[debug\]|\bDEBUG\b)/i },
  { level: "trace", pattern: /(?:\[trace\]|\bTRACE\b)/i },
];

export function formatTimestamp(date: Date = new Date()): string {
  const pad = (value: number, width = 2) => String(value).padStart(width, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}.${pad(date.getMilliseconds(), 3)}`;
}

export function detectLogLevel(text: string): OutputLogLevel | undefined {
  for (const entry of LEVEL_PATTERNS) {
    if (entry.pattern.test(text)) return entry.level;
  }
  return undefined;
}

export function parseLogLine(
  raw: string,
  id: number,
  fallbackLevel?: OutputLogLevel,
): OutputLogLine {
  let text = raw;
  let timestamp: string | undefined;
  const match = TIMESTAMP_PREFIX_RE.exec(raw);
  if (match) {
    timestamp = match[1].replace(/^\[|\]$/g, "");
    text = raw.slice(match[0].length);
  }
  const level = detectLogLevel(text) ?? fallbackLevel;
  return { id, timestamp, level, text };
}

export function splitFilterTerms(query: string): { include: string[]; exclude: string[] } {
  const include: string[] = [];
  const exclude: string[] = [];
  for (const token of query.split(",")) {
    const trimmed = token.trim().toLowerCase();
    if (!trimmed) continue;
    if (trimmed.startsWith("!") && trimmed.length > 1) {
      exclude.push(trimmed.slice(1));
    } else if (!trimmed.startsWith("!")) {
      include.push(trimmed);
    }
  }
  return { include, exclude };
}

export function filterOutputLines(lines: readonly OutputLogLine[], query: string): OutputLogLine[] {
  const trimmed = query.trim();
  if (!trimmed) return [...lines];
  const { include, exclude } = splitFilterTerms(trimmed);
  if (include.length === 0 && exclude.length === 0) return [...lines];
  return lines.filter((line) => {
    const haystack = [line.timestamp ?? "", line.sourceChannel ?? "", line.text]
      .join(" ")
      .toLowerCase();
    if (exclude.some((term) => haystack.includes(term))) return false;
    if (include.length === 0) return true;
    return include.some((term) => haystack.includes(term));
  });
}

export function formatLineText(line: OutputLogLine): string {
  const parts: string[] = [];
  if (line.timestamp) parts.push(line.timestamp);
  if (line.sourceChannel) parts.push(`[${line.sourceChannel}]`);
  parts.push(line.text);
  return parts.join(" ");
}

export function formatChannelText(lines: readonly OutputLogLine[]): string {
  return lines.map(formatLineText).join("\n");
}

export function buildCompoundLines(
  channels: readonly OutputChannel[],
  sourceIds: readonly string[],
  resolveLabel: (channel: OutputChannel) => string,
): OutputLogLine[] {
  const channelMap = new Map(channels.map((channel) => [channel.id, channel]));
  const combined: OutputLogLine[] = [];
  for (const sourceId of sourceIds) {
    const channel = channelMap.get(sourceId);
    if (!channel) continue;
    const label = resolveLabel(channel);
    for (const line of channel.lines) {
      combined.push({
        ...line,
        sourceChannel: label,
      });
    }
  }
  combined.sort((a, b) => {
    if (a.timestamp && b.timestamp && a.timestamp !== b.timestamp) {
      return a.timestamp.localeCompare(b.timestamp);
    }
    return a.id - b.id;
  });
  return combined;
}

export function formatExportBundle(
  channels: readonly OutputChannel[],
  resolveLabel: (channel: OutputChannel) => string,
): string {
  const sections: string[] = [];
  for (const channel of channels) {
    if (channel.group === "compound") continue;
    const content = formatChannelText(channel.lines);
    if (!content.trim()) continue;
    sections.push(`===== ${resolveLabel(channel)} =====\n${content}`);
  }
  return sections.join("\n\n");
}

function createInitialChannels(): OutputChannel[] {
  return [
    // Extension & tool channels (top group, matching VS Code Output channel picker)
    { id: "git", label: "Git", group: "extension", lines: [] },
    {
      id: "json-language-server",
      label: "JSON 语言服务器",
      translateLabel: true,
      group: "extension",
      lines: [],
    },
    {
      id: "lsp",
      label: "语言服务器 (LSP)",
      translateLabel: true,
      group: "extension",
      lines: [],
    },
    { id: "texsys-cli", label: "Texsys CLI", group: "extension", lines: [] },
    // Built-in / system channels (bottom group, separated by divider)
    { id: "window", label: "窗口", translateLabel: true, group: "builtin", lines: [] },
    { id: "extension-host", label: "扩展宿主", translateLabel: true, group: "builtin", lines: [] },
    { id: "tasks", label: "任务", translateLabel: true, group: "builtin", lines: [] },
    {
      id: "file-watcher",
      label: "文件观察程序",
      translateLabel: true,
      group: "builtin",
      lines: [],
    },
    { id: "terminal", label: "终端", translateLabel: true, group: "builtin", lines: [] },
    { id: "main", label: "主进程", translateLabel: true, group: "builtin", lines: [] },
    { id: "agent", label: "Agent", group: "builtin", lines: [] },
  ];
}

export type OutputStoreSnapshot = {
  channels: readonly OutputChannel[];
  activeChannelId: string;
};

class OutputChannelStore {
  private channels: OutputChannel[] = createInitialChannels();
  private activeChannelId = "tasks";
  private nextLineId = 1;
  private nextCustomId = 1;
  private listeners = new Set<() => void>();
  private snapshot: OutputStoreSnapshot = {
    channels: this.channels,
    activeChannelId: this.activeChannelId,
  };

  private emit() {
    this.snapshot = {
      channels: this.channels,
      activeChannelId: this.activeChannelId,
    };
    for (const listener of this.listeners) {
      listener();
    }
  }

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): OutputStoreSnapshot => this.snapshot;

  setActiveChannel(channelId: string) {
    if (this.activeChannelId === channelId) return;
    if (!this.channels.some((channel) => channel.id === channelId)) return;
    this.activeChannelId = channelId;
    this.emit();
  }

  ensureChannel(
    id: string,
    label: string,
    group: OutputChannelGroup = "extension",
    translateLabel = false,
  ) {
    if (this.channels.some((channel) => channel.id === id)) return;
    const nextChannel: OutputChannel = { id, label, translateLabel, group, lines: [] };
    if (group === "builtin") {
      this.channels = [...this.channels, nextChannel];
    } else {
      const firstBuiltin = this.channels.findIndex((channel) => channel.group === "builtin");
      if (firstBuiltin === -1) {
        this.channels = [...this.channels, nextChannel];
      } else {
        this.channels = [
          ...this.channels.slice(0, firstBuiltin),
          nextChannel,
          ...this.channels.slice(firstBuiltin),
        ];
      }
    }
    this.emit();
  }

  syncPlugins(plugins: readonly PluginManifest[]) {
    let changed = false;
    const next = [...this.channels];
    for (const plugin of plugins) {
      const id = `plugin:${plugin.id}`;
      const existing = next.find((channel) => channel.id === id);
      if (existing) {
        if (existing.label !== plugin.name) {
          existing.label = plugin.name;
          changed = true;
        }
      } else {
        const firstBuiltin = next.findIndex((channel) => channel.group === "builtin");
        const entry: OutputChannel = {
          id,
          label: plugin.name,
          group: "extension",
          lines: [],
        };
        if (firstBuiltin === -1) next.push(entry);
        else next.splice(firstBuiltin, 0, entry);
        changed = true;
      }
    }
    if (changed) {
      this.channels = next;
      this.emit();
    }
  }

  append(
    channelId: string,
    text: string,
    options?: { level?: OutputLogLevel; timestamp?: boolean },
  ) {
    const index = this.channels.findIndex((channel) => channel.id === channelId);
    if (index === -1) return;
    const rawLines = text.replace(/\r\n/g, "\n").split("\n");
    const stamp = options?.timestamp ? formatTimestamp() : undefined;
    const parsed: OutputLogLine[] = [];
    for (const raw of rawLines) {
      if (rawLines.length > 1 && raw === "" && parsed.length === rawLines.length - 1) continue;
      const line = parseLogLine(raw, this.nextLineId++, options?.level);
      if (!line.timestamp && stamp) {
        line.timestamp = stamp;
      }
      parsed.push(line);
    }
    if (parsed.length === 0) return;
    const current = this.channels[index];
    const merged = [...current.lines, ...parsed];
    const trimmed =
      merged.length > MAX_LINES_PER_CHANNEL
        ? merged.slice(merged.length - MAX_LINES_PER_CHANNEL)
        : merged;
    this.channels = [
      ...this.channels.slice(0, index),
      { ...current, lines: trimmed },
      ...this.channels.slice(index + 1),
    ];
    this.emit();
  }

  replace(channelId: string, text: string) {
    const index = this.channels.findIndex((channel) => channel.id === channelId);
    if (index === -1) return;
    const lines = text
      ? text
          .replace(/\r\n/g, "\n")
          .split("\n")
          .map((raw) => parseLogLine(raw, this.nextLineId++))
      : [];
    const trimmed =
      lines.length > MAX_LINES_PER_CHANNEL
        ? lines.slice(lines.length - MAX_LINES_PER_CHANNEL)
        : lines;
    const current = this.channels[index];
    this.channels = [
      ...this.channels.slice(0, index),
      { ...current, lines: trimmed },
      ...this.channels.slice(index + 1),
    ];
    this.emit();
  }

  clear(channelId: string) {
    const index = this.channels.findIndex((channel) => channel.id === channelId);
    if (index === -1) return;
    const current = this.channels[index];
    if (current.group === "compound" && current.sourceIds?.length) {
      const sourceSet = new Set(current.sourceIds);
      this.channels = this.channels.map((channel) =>
        sourceSet.has(channel.id) ? { ...channel, lines: [] } : channel,
      );
      this.emit();
      return;
    }
    if (current.lines.length === 0) return;
    this.channels = [
      ...this.channels.slice(0, index),
      { ...current, lines: [] },
      ...this.channels.slice(index + 1),
    ];
    this.emit();
  }

  addCompoundChannel(name: string, sourceIds: string[]): OutputChannel {
    const id = `compound:${this.nextCustomId++}`;
    const channel: OutputChannel = {
      id,
      label: name.trim(),
      group: "compound",
      lines: [],
      sourceIds: [...sourceIds],
    };
    const firstBuiltin = this.channels.findIndex((item) => item.group === "builtin");
    this.channels =
      firstBuiltin === -1
        ? [...this.channels, channel]
        : [...this.channels.slice(0, firstBuiltin), channel, ...this.channels.slice(firstBuiltin)];
    this.activeChannelId = id;
    this.emit();
    return channel;
  }

  importLogChannel(fileName: string, content: string): OutputChannel {
    const id = `imported:${this.nextCustomId++}`;
    const lines = content
      ? content
          .replace(/\r\n/g, "\n")
          .split("\n")
          .map((raw) => parseLogLine(raw, this.nextLineId++))
      : [];
    const channel: OutputChannel = {
      id,
      label: fileName,
      group: "imported",
      lines: lines.slice(-MAX_LINES_PER_CHANNEL),
    };
    const firstBuiltin = this.channels.findIndex((item) => item.group === "builtin");
    this.channels =
      firstBuiltin === -1
        ? [...this.channels, channel]
        : [...this.channels.slice(0, firstBuiltin), channel, ...this.channels.slice(firstBuiltin)];
    this.activeChannelId = id;
    this.emit();
    return channel;
  }

  resetForTest() {
    this.channels = createInitialChannels();
    this.activeChannelId = "tasks";
    this.nextLineId = 1;
    this.nextCustomId = 1;
    this.emit();
  }
}

export const outputStore = new OutputChannelStore();

export function useOutputStore(): OutputStoreSnapshot {
  return useSyncExternalStore(outputStore.subscribe, outputStore.getSnapshot);
}
