/** Right-side agent panel bound to the DeepSeek Harness kernel (DDR-0033, ADR-0035). */
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Icon } from "../ui";
import {
  AGENT_CONTEXT_ADD,
  AGENT_CONTEXT_DRAG_TYPE,
  MAX_AGENT_CONTEXT,
  MAX_AGENT_SELECTION_BYTES,
  contextReferenceKey,
  mergeContextReferences,
  readAgentContextDrag,
  type AgentContextReference,
} from "../agent-context";
import { ContextChip, type OpenContextFile } from "./ContextChip";
import { t, localizeError, useLocale } from "../i18n";
import {
  applyAgentEvents,
  configChoices,
  contextWindowConfigOption,
  emptyTranscript,
  formatContextTokens,
  formatThinkingLabel,
  groupHistory,
  isModelOption,
  isReasoningOption,
  modelCatalog,
  reasoningConfigOption,
  relativeTime,
  sessionLabel,
  type AgentEventBatch,
  type AgentHistoryEntry,
  type AgentMode,
  type AgentServiceState,
  type AgentSessionSummary,
  type ConfigOption,
  type NormalizedModelChoice,
  type Transcript,
} from "../agent-model";
import {
  Chip,
  Flyout,
  IconButton,
  MenuItem,
  MenuLabel,
  PermissionPicker,
  PickerButton,
  Popover,
  SendButton,
  Switch,
  UsageRing,
} from "./primitives";
import { TranscriptView } from "./Transcript";
import { FullAccessWarning } from "./FullAccessWarning";
import "./agent-ds.css";

const token =
  document.querySelector<HTMLMetaElement>('meta[name="tex-studio-token"]')?.content ?? "";

async function request<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    signal,
    method: body === undefined ? "GET" : "POST",
    headers: {
      "X-Tex-Studio-Token": token,
      ...(body === undefined ? {} : { "Content-Type": "application/json" }),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await response.json();
  if (!response.ok)
    throw new Error(localizeError(data.error ?? `Request failed: ${response.status}`));
  return data as T;
}

const message = (cause: unknown) => String(cause instanceof Error ? cause.message : cause);
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
const TABS_KEY = "texsys.agent.tabs";
const PREFS_KEY = "texsys.agent.modelPrefs";
const MODEL_LABEL_KEY = "texsys.agent.modelName";
const MAX_TABS = 8;
const liveStates = new Set(["starting", "ready", "prompting"]);

const COMMANDS = [
  {
    key: "goal",
    label: "目标",
    detail: "设置要持续追求的目标",
    slashDetail: "持续运行，直到完成指定目标。",
    icon: "target",
  },
  {
    key: "plan",
    label: "计划模式",
    detail: "开启计划模式",
    slashDetail: "执行任务前先认真制定计划。",
    icon: "lightbulb",
  },
  {
    key: "compact",
    label: "压缩上下文",
    detail: "总结历史消息以释放上下文空间。",
    icon: "collapse",
  },
  { key: "btw", label: "顺便问", detail: "快速提问，不打断主对话。", icon: "ask" },
  { key: "grill-me", label: "澄清需求", detail: "通过提问与我达成一致。", icon: "ask" },
] as const;

function parseCommand(text: string) {
  const match = /^\/([\w-]+)(?:\s+([\s\S]*))?$/.exec(text.trim());
  return match && { name: match[1].toLowerCase(), args: match[2]?.trim() ?? "" };
}

const PERMISSION_MODES = [
  { value: "agent", label: "请求批准", icon: "hand", detail: "在工作区内编辑，需提权时请求批准" },
  { value: "auto", label: "帮我批准", icon: "shield-terminal", detail: "检测到风险操作时请求批准" },
  {
    value: "full",
    label: "完全访问权限",
    icon: "shield-alert",
    detail: "访问容器内的文件和网络时不请求批准",
  },
  {
    value: "custom",
    label: "自定义 (config.toml)",
    icon: "settings",
    detail: "使用 config.toml 中定义的权限",
  },
] as const;

const isValidMode = (value: unknown): value is AgentMode =>
  value === "ask" || value === "team" || PERMISSION_MODES.some((item) => item.value === value);

function readStorage(key: string, storage: Storage | undefined = globalThis.localStorage) {
  try {
    return storage?.getItem(key) ?? undefined;
  } catch {
    return undefined;
  }
}

function writeStorage(
  key: string,
  value: string | undefined,
  storage: Storage | undefined = globalThis.localStorage,
) {
  try {
    if (value === undefined) storage?.removeItem(key);
    else storage?.setItem(key, value);
  } catch {
    // Preferences still work for the current page without storage.
  }
}

type Tab = { key: string; sessionId?: string; mode?: AgentMode };
type TabsState = { tabs: Tab[]; active: string };
type ModelPrefs = {
  model?: string;
  reasoning?: string;
  reasoningByModel?: Record<string, string>;
};
type Attachment = { id: string; file: File };
type Pending = { text: string; context: AgentContextReference[]; attachments: Attachment[] };
const EMPTY_CONTEXT: AgentContextReference[] = [];
const MAX_ATTACHMENTS = 8;
const MAX_ATTACHMENT_BYTES = 4 * 1024 * 1024;

function encodeAttachment({ file }: Attachment) {
  return new Promise<{ name: string; mimeType: string; data: string }>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result);
      resolve({
        name: file.name,
        mimeType: file.type,
        data: dataUrl.slice(dataUrl.indexOf(",") + 1),
      });
    };
    reader.onerror = () => reject(new Error(t("无法读取附件：{name}", { name: file.name })));
    reader.readAsDataURL(file);
  });
}

const newTab = (mode?: AgentMode): Tab => ({
  key: `tab-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`,
  ...(mode ? { mode } : {}),
});

function readTabs(workspace: string): TabsState {
  try {
    const raw = readStorage(`${TABS_KEY}.${workspace}`, globalThis.sessionStorage);
    const parsed = raw ? (JSON.parse(raw) as TabsState) : undefined;
    const tabs = (parsed?.tabs ?? [])
      .filter((tab) => typeof tab?.key === "string")
      .map((tab) => ({
        key: tab.key,
        sessionId: typeof tab.sessionId === "string" ? tab.sessionId : undefined,
        ...(isValidMode(tab.mode) ? { mode: tab.mode } : {}),
      }))
      .slice(0, MAX_TABS);
    if (tabs.length > 0)
      return {
        tabs,
        active: tabs.some((tab) => tab.key === parsed?.active) ? parsed!.active : tabs[0].key,
      };
  } catch {
    // Fall through to a fresh draft tab.
  }
  const tab = newTab("agent");
  return { tabs: [tab], active: tab.key };
}

function readPrefs(): ModelPrefs {
  try {
    const raw = readStorage(PREFS_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as ModelPrefs;
    return {
      ...(typeof parsed.model === "string" ? { model: parsed.model } : {}),
      ...(typeof parsed.reasoning === "string" ? { reasoning: parsed.reasoning } : {}),
      ...(parsed.reasoningByModel && typeof parsed.reasoningByModel === "object"
        ? { reasoningByModel: parsed.reasoningByModel }
        : {}),
    };
  } catch {
    return {};
  }
}

export type AgentPanelProps = {
  /** Workspace scope: bound project or standalone empty workspace. */
  workspace?: "project" | "empty";
  /** The right panel is open; refreshes the kernel state when shown. */
  visible: boolean;
  /** Whether the right panel is maximized across the editor stage. */
  maximized?: boolean;
  contextRequests?: EventTarget;
  openFile?: OpenContextFile;
  reviewChanges?: () => void;
  onToggleMaximize?: () => void;
};

type MenuState = {
  kind: "command" | "mention";
  query: string;
  source: "input" | "button";
  start?: number;
};

function Hero({
  workspace,
  unavailable,
  diagnostics,
}: {
  workspace: "project" | "empty";
  unavailable?: string;
  diagnostics: string[];
}) {
  return (
    <div className="ag-hero">
      <h2 className="ag-hero-title">
        <span>{t("看清系统")}</span>
        <span>
          <span className="ag-hero-accent">{t("验证")}</span>
          {t("每一次修改")}
        </span>
      </h2>
      <p className="ag-hero-text">
        {workspace === "project" ? (
          <>
            <span>{t("与你一起阅读工程、修改源文件")}</span>
            <span>{t("用构建与检查验证每一次结果")}</span>
          </>
        ) : (
          <>
            <span>{t("当前未打开项目，可直接提问讨论")}</span>
            <span>{t("智能体只在独立缓存目录中工作")}</span>
          </>
        )}
      </p>
      {unavailable && (
        <div className="ag-hero-notice" role="alert">
          <strong>{t("DeepSeek Harness 不可用")}</strong>
          {unavailable}
          <br />
          {t("安装后重新打开面板：")}
          <code>npm install -g @deepseek-ai/dsh</code>
        </div>
      )}
      {diagnostics.length > 0 && (
        <div className="ag-hero-notice" role="status">
          {diagnostics.map((line) => (
            <div key={line}>{line}</div>
          ))}
        </div>
      )}
    </div>
  );
}

export function AgentPanel({
  workspace = "project",
  visible,
  maximized = false,
  contextRequests,
  openFile,
  reviewChanges,
  onToggleMaximize,
}: AgentPanelProps) {
  const locale = useLocale();
  const [service, setService] = useState<AgentServiceState>();
  const [tabsState, setTabsState] = useState<TabsState>(() => readTabs(workspace));
  const [transcript, setTranscript] = useState<Transcript>(emptyTranscript);
  const [summary, setSummary] = useState<AgentSessionSummary>();
  const [attachmentsByTab, setAttachmentsByTab] = useState<Record<string, Attachment[]>>({});
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [pending, setPending] = useState<Record<string, Pending>>({});
  const [prefsApplied, setPrefsApplied] = useState<Set<string>>(() => new Set());
  const [prefsState, setPrefsState] = useState<ModelPrefs>(readPrefs);
  const [contextByTab, setContextByTab] = useState<Record<string, AgentContextReference[]>>({});
  const [draggingContext, setDraggingContext] = useState(false);
  const [projectFiles, setProjectFiles] = useState<string[]>();
  const [error, setError] = useState("");
  const [atBottom, setAtBottom] = useState(true);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyQuery, setHistoryQuery] = useState("");
  const [historyFocus, setHistoryFocus] = useState(0);
  const [confirmDelete, setConfirmDelete] = useState<string>();
  const [permissionOpen, setPermissionOpen] = useState(false);
  const [permissionHelp, setPermissionHelp] = useState(false);
  const [fullAccessTab, setFullAccessTab] = useState<string>();
  const [usageOpen, setUsageOpen] = useState(false);
  const [modelOpen, setModelOpen] = useState(false);
  const [modelSearch, setModelSearch] = useState("");
  const [modelFocus, setModelFocus] = useState(0);
  const [modelHover, setModelHover] = useState<string>();
  const [editingModel, setEditingModel] = useState<string>();
  const [menu, setMenu] = useState<MenuState>();
  const [menuIndex, setMenuIndex] = useState(0);
  const [modelName, setModelName] = useState(() => readStorage(MODEL_LABEL_KEY) ?? "");

  const scroller = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const input = useRef<HTMLTextAreaElement>(null);
  const historyBtn = useRef<HTMLButtonElement>(null);
  const composer = useRef<HTMLDivElement>(null);
  const commandList = useRef<HTMLDivElement>(null);
  const permissionBtn = useRef<HTMLButtonElement>(null);
  const usageBtn = useRef<HTMLButtonElement>(null);
  const commandBtn = useRef<HTMLButtonElement>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const sending = useRef(false);
  const dispatching = useRef(new Map<string, { cancelled: boolean; sent: boolean }>());
  const modelBtn = useRef<HTMLButtonElement>(null);
  const modelSearchInput = useRef<HTMLInputElement>(null);
  const modelPopover = useRef<HTMLDivElement | null>(null);
  const modelRows = useRef(new Map<string, HTMLButtonElement>());
  const hoverRowRef = useRef<HTMLElement | null>(null);
  const editRowRef = useRef<HTMLElement | null>(null);
  const cache = useRef(
    new Map<string, { transcript: Transcript; summary?: AgentSessionSummary; after: number }>(),
  );
  const lastThinking = useRef<string | undefined>(undefined);
  const validated = useRef(false);

  const { tabs, active } = tabsState;
  const activeTab = tabs.find((tab) => tab.key === active) ?? tabs[0];
  const sessionId = activeTab?.sessionId;
  const activeMode: AgentMode =
    (summary?.id === sessionId ? summary?.mode : undefined) ?? activeTab?.mode ?? "agent";
  const configuredMode =
    activeMode === "ask"
      ? ((summary?.id === sessionId ? summary?.permissionMode : undefined) ?? "agent")
      : activeMode;
  const root = service?.root ?? "";
  const kernel = service?.kernel;
  const draft = drafts[active] ?? "";
  const attachments = attachmentsByTab[active];
  const references =
    workspace === "project" ? (contextByTab[active] ?? EMPTY_CONTEXT) : EMPTY_CONTEXT;
  const attachedFiles = useMemo(
    () => new Set(references.flatMap((item) => (item.kind === "file" ? [item.path] : []))),
    [references],
  );

  const state =
    (summary?.id === sessionId ? summary?.state : undefined) ??
    (sessionId ? "starting" : undefined);
  const prompting = state === "prompting";
  const queued = sessionId ? pending[sessionId] : undefined;
  const busy =
    prompting || Boolean(queued) || (summary?.id === sessionId && summary?.goalActive === true);

  const updatePrefs = useCallback((update: (current: ModelPrefs) => ModelPrefs) => {
    setPrefsState((current) => {
      const next = update(current);
      writeStorage(PREFS_KEY, JSON.stringify(next));
      return next;
    });
  }, []);

  const updateTabs = useCallback(
    (update: (current: TabsState) => TabsState) => {
      setTabsState((current) => {
        const next = update(current);
        writeStorage(`${TABS_KEY}.${workspace}`, JSON.stringify(next), globalThis.sessionStorage);
        return next;
      });
    },
    [workspace],
  );

  const setDraft = useCallback(
    (value: string | ((current: string) => string)) =>
      setDrafts((current) => ({
        ...current,
        [active]: typeof value === "function" ? value(current[active] ?? "") : value,
      })),
    [active],
  );

  const restoreAttachments = useCallback(
    (files: Attachment[]) => {
      if (files.length)
        setAttachmentsByTab((current) => ({
          ...current,
          [active]: current[active]?.length ? current[active] : files,
        }));
    },
    [active],
  );

  const restoreContext = useCallback(
    (items: AgentContextReference[]) => {
      if (items.length)
        setContextByTab((current) => ({
          ...current,
          [active]: mergeContextReferences(current[active] ?? EMPTY_CONTEXT, items),
        }));
    },
    [active],
  );

  const addContext = useCallback(
    (reference: AgentContextReference) => {
      if (workspace !== "project") return;
      const key = contextReferenceKey(reference);
      if (references.some((item) => contextReferenceKey(item) === key)) return;
      if (references.length >= MAX_AGENT_CONTEXT) {
        setError(t("每条消息最多添加 {count} 个上下文引用。", { count: MAX_AGENT_CONTEXT }));
        return;
      }
      if (
        reference.kind === "selection" &&
        new TextEncoder().encode(reference.text).byteLength > MAX_AGENT_SELECTION_BYTES
      ) {
        setError(t("所选内容超过 16 KiB，请缩小选区。"));
        return;
      }
      setError("");
      restoreContext([reference]);
    },
    [references, restoreContext, workspace],
  );

  useLayoutEffect(() => {
    if (!contextRequests) return;
    const onAdd = (event: Event) => {
      addContext((event as CustomEvent<AgentContextReference>).detail);
    };
    contextRequests.addEventListener(AGENT_CONTEXT_ADD, onAdd);
    return () => contextRequests.removeEventListener(AGENT_CONTEXT_ADD, onAdd);
  }, [contextRequests, addContext]);

  const loadService = useCallback(async () => {
    try {
      const next = await request<AgentServiceState>(
        `/api/agent?workspace=${encodeURIComponent(workspace)}`,
      );
      setService(next);
      return next;
    } catch (cause) {
      setError(message(cause));
      return undefined;
    }
  }, [workspace]);

  useEffect(() => {
    if (visible) void loadService();
  }, [visible, loadService]);

  // Tabs restored from the browser session only keep sessions the backend still runs.
  useEffect(() => {
    if (!service || validated.current) return;
    validated.current = true;
    const live = new Set(service.sessions.map((item) => item.id));
    updateTabs((current) => ({
      ...current,
      tabs: current.tabs.map((tab) =>
        tab.sessionId && !live.has(tab.sessionId)
          ? { key: tab.key, ...(tab.mode ? { mode: tab.mode } : {}) }
          : tab,
      ),
    }));
  }, [service, updateTabs]);

  const detachSession = useCallback(
    (id: string) => {
      cache.current.delete(id);
      updateTabs((current) => ({
        ...current,
        tabs: current.tabs.map((tab) =>
          tab.sessionId === id ? { key: tab.key, ...(tab.mode ? { mode: tab.mode } : {}) } : tab,
        ),
      }));
    },
    [updateTabs],
  );

  // Long-poll the active session's ordered event log, resuming from the per-session cache.
  useEffect(() => {
    if (!sessionId || !root) {
      setTranscript(emptyTranscript());
      setSummary(undefined);
      return;
    }
    let stopped = false;
    const controller = new AbortController();
    const cached = cache.current.get(sessionId);
    let current = cached?.transcript ?? emptyTranscript();
    let after = cached?.after ?? 0;
    let lastState = cached?.summary?.state;
    setTranscript(current);
    setSummary(cached?.summary);
    void (async () => {
      let failures = 0;
      while (!stopped) {
        try {
          const batch = await request<AgentEventBatch>(
            `/api/agent/events?session=${encodeURIComponent(sessionId)}&after=${after}&wait=20`,
            undefined,
            controller.signal,
          );
          if (stopped) return;
          failures = 0;
          current = applyAgentEvents(current, batch.events, root, batch.reset);
          after = batch.seq;
          cache.current.set(sessionId, { transcript: current, summary: batch.session, after });
          setTranscript(current);
          setSummary(batch.session);
          if (batch.session.state !== lastState) {
            lastState = batch.session.state;
            void loadService();
          }
          if (batch.session.state === "closed") return;
        } catch {
          if (stopped) return;
          failures += 1;
          const latest = await loadService();
          if (latest && !latest.sessions.some((item) => item.id === sessionId)) {
            detachSession(sessionId);
            return;
          }
          await sleep(Math.min(5000, 800 * failures));
        }
      }
    })();
    return () => {
      stopped = true;
      controller.abort();
    };
  }, [sessionId, root, loadService, detachSession]);

  useLayoutEffect(() => {
    const element = input.current;
    const container = composer.current;
    if (!element) return;
    const resize = () => {
      element.style.height = "";
      if (draft) element.style.height = `${element.scrollHeight}px`;
    };
    resize();
    if (!visible || !draft || !container || typeof ResizeObserver === "undefined") return;
    let width = container.clientWidth;
    const observer = new ResizeObserver(() => {
      if (container.clientWidth === width) return;
      width = container.clientWidth;
      resize();
    });
    observer.observe(container);
    return () => observer.disconnect();
  }, [draft, visible, active]);

  useLayoutEffect(() => {
    const element = scroller.current;
    if (element && stick.current) {
      element.scrollTop = element.scrollHeight;
      setAtBottom(true);
    }
  }, [transcript, queued]);

  // Workbench re-reads files and Git after the agent touched the project.
  const announced = useRef(0);
  useEffect(() => {
    if (workspace !== "project") return;
    const changed = transcript.fileChanges > announced.current;
    announced.current = transcript.fileChanges;
    if (!changed) return;
    const timer = setTimeout(
      () => window.dispatchEvent(new Event("texsys:workspace:changed")),
      400,
    );
    return () => clearTimeout(timer);
  }, [workspace, transcript.fileChanges]);

  // Merge live session options with preloaded catalog so all local models appear immediately.
  const hasLiveModels = transcript.configOptions.some(isModelOption);
  const catalogSnapshot = service?.catalog;
  const effectiveCatalogTranscript = useMemo(() => {
    if (hasLiveModels) return transcript;
    const rawOptions = catalogSnapshot?.configOptions ?? [];
    if (rawOptions.length === 0) return transcript;
    const baseModelOpt = rawOptions.find(isModelOption);
    const chosenModel =
      prefsState.model &&
      baseModelOpt &&
      configChoices(baseModelOpt).some((choice) => choice.value === prefsState.model)
        ? prefsState.model
        : baseModelOpt?.currentValue;
    const options = rawOptions.map((option) => {
      if (isModelOption(option) && chosenModel) return { ...option, currentValue: chosenModel };
      if (isReasoningOption(option)) {
        const wanted =
          (chosenModel ? prefsState.reasoningByModel?.[chosenModel] : undefined) ??
          prefsState.reasoning;
        if (wanted && configChoices(option).some((choice) => choice.value === wanted)) {
          return { ...option, currentValue: wanted };
        }
      }
      return option;
    });
    return { ...transcript, configOptions: options };
  }, [hasLiveModels, transcript, catalogSnapshot?.configOptions, prefsState]);

  const models = useMemo(
    () =>
      modelCatalog(effectiveCatalogTranscript, undefined, undefined, catalogSnapshot?.modelMeta),
    [effectiveCatalogTranscript, catalogSnapshot?.modelMeta],
  );
  const reasoning = useMemo(
    () => reasoningConfigOption(effectiveCatalogTranscript),
    [effectiveCatalogTranscript],
  );
  const contextOption = useMemo(
    () => contextWindowConfigOption(effectiveCatalogTranscript),
    [effectiveCatalogTranscript],
  );

  useEffect(() => {
    if (!models?.currentLabel || models.currentLabel === modelName) return;
    setModelName(models.currentLabel);
    writeStorage(MODEL_LABEL_KEY, models.currentLabel);
  }, [models?.currentLabel, modelName]);

  useEffect(() => {
    if (reasoning && reasoning.currentValue !== "off")
      lastThinking.current = reasoning.currentValue;
  }, [reasoning]);

  const liveModelOption = transcript.configOptions.find(isModelOption);
  const liveReasoningOption = reasoningConfigOption(transcript);

  const setConfig = useCallback(
    async (option: ConfigOption, value: string, targetModelValue?: string) => {
      if (isModelOption(option)) {
        updatePrefs((current) => ({ ...current, model: value }));
      } else if (isReasoningOption(option)) {
        const key = targetModelValue ?? models?.currentValue;
        updatePrefs((current) => ({
          ...current,
          reasoning: value,
          ...(key ? { reasoningByModel: { ...current.reasoningByModel, [key]: value } } : {}),
        }));
      }
      if (!sessionId) return;
      try {
        await request("/api/agent/config", { session: sessionId, config: option.id, value });
        setError("");
      } catch (cause) {
        setError(message(cause));
      }
    },
    [sessionId, models?.currentValue, updatePrefs],
  );

  // Fresh sessions adopt the user's last model and thinking level once the kernel is ready.
  useEffect(() => {
    if (!sessionId || state !== "ready" || prefsApplied.has(sessionId)) return;
    const fresh = !transcript.items.some((item) => item.kind === "user");
    const prefs = readPrefs();
    const modelOpt = transcript.configOptions.find(isModelOption);
    const reasoningOpt = reasoningConfigOption(transcript);
    const targetModel =
      fresh &&
      modelOpt &&
      prefs.model &&
      configChoices(modelOpt).some((choice) => choice.value === prefs.model)
        ? prefs.model
        : modelOpt?.currentValue;
    const wantedReasoning =
      (targetModel ? prefs.reasoningByModel?.[targetModel] : undefined) ?? prefs.reasoning;
    void (async () => {
      if (fresh && modelOpt && targetModel && targetModel !== modelOpt.currentValue) {
        try {
          await request("/api/agent/config", {
            session: sessionId,
            config: modelOpt.id,
            value: targetModel,
          });
        } catch {
          // Keep kernel default model.
        }
      }
      const allowedEfforts = targetModel
        ? catalogSnapshot?.modelMeta?.[targetModel]?.efforts
        : undefined;
      const validForTarget = allowedEfforts
        ? Boolean(wantedReasoning && allowedEfforts.includes(wantedReasoning))
        : Boolean(
            wantedReasoning &&
            reasoningOpt &&
            configChoices(reasoningOpt).some((choice) => choice.value === wantedReasoning),
          );
      if (
        fresh &&
        wantedReasoning &&
        validForTarget &&
        wantedReasoning !== reasoningOpt?.currentValue
      ) {
        try {
          await request("/api/agent/config", {
            session: sessionId,
            config: reasoningOpt?.id ?? "reasoning_effort",
            value: wantedReasoning,
          });
        } catch {
          // Keep kernel default effort.
        }
      }
      setPrefsApplied((current) => new Set(current).add(sessionId));
    })();
  }, [
    sessionId,
    state,
    transcript.items,
    transcript.configOptions,
    prefsApplied,
    catalogSnapshot?.modelMeta,
  ]);

  // A queued message waits for the kernel, remembered model choice and local file reads.
  useEffect(() => {
    if (!sessionId || !queued || dispatching.current.has(sessionId)) return;
    const restore = () => {
      setDraft((value) => value || queued.text);
      restoreAttachments(queued.attachments);
      restoreContext(queued.context);
    };
    const remove = () => setPending(({ [sessionId]: _removed, ...rest }) => rest);
    if (state === "ready" && prefsApplied.has(sessionId)) {
      const attempt = { cancelled: false, sent: false };
      dispatching.current.set(sessionId, attempt);
      void (async () => {
        try {
          const files = await Promise.all(queued.attachments.map(encodeAttachment));
          if (attempt.cancelled) return;
          attempt.sent = true;
          await request("/api/agent/prompt", {
            session: sessionId,
            text: queued.text,
            context: queued.context.map((item) => (item.kind === "file" ? item.path : item)),
            ...(files.length ? { attachments: files } : {}),
          });
          if (attempt.cancelled) await request("/api/agent/cancel", { session: sessionId });
          setError("");
          void loadService();
        } catch (cause) {
          setError(message(cause));
          if (!attempt.cancelled) restore();
        } finally {
          dispatching.current.delete(sessionId);
          remove();
        }
      })();
    } else if (state && ["error", "exited", "closed"].includes(state)) {
      remove();
      restore();
    }
  }, [
    sessionId,
    queued,
    state,
    prefsApplied,
    loadService,
    setDraft,
    restoreContext,
    restoreAttachments,
  ]);

  const titleOf = useCallback(
    (tab: Tab) => {
      if (!tab.sessionId) return "";
      if (tab.key === active) return sessionLabel(summary) || (queued ? queued.text : "");
      return sessionLabel(service?.sessions.find((item) => item.id === tab.sessionId));
    },
    [active, summary, queued, service?.sessions],
  );

  const startSession = useCallback(
    async (modeOverride?: AgentMode) => {
      const created = await request<AgentSessionSummary>("/api/agent/sessions", {
        workspace,
        mode: modeOverride ?? activeMode,
        ...(modeOverride === "ask" && configuredMode !== "agent"
          ? { permissionMode: configuredMode }
          : {}),
      });
      const tabKey = active;
      updateTabs((current) => ({
        ...current,
        tabs: current.tabs.map((tab) =>
          tab.key === tabKey
            ? { ...tab, sessionId: created.id, mode: created.mode ?? modeOverride ?? activeMode }
            : tab,
        ),
      }));
      void loadService();
      return created.id;
    },
    [workspace, activeMode, configuredMode, active, updateTabs, loadService],
  );

  const focusInput = () => requestAnimationFrame(() => input.current?.focus());

  const activate = useCallback(
    (key: string) => {
      updateTabs((current) => ({ ...current, active: key }));
      setError("");
      setMenu(undefined);
      setPermissionOpen(false);
      setUsageOpen(false);
      stick.current = true;
      focusInput();
    },
    [updateTabs],
  );

  const newSession = useCallback(() => {
    const blank = tabs.find((tab) => !titleOf(tab) && !(tab.sessionId && pending[tab.sessionId]));
    if (blank) {
      activate(blank.key);
      return;
    }
    if (tabs.length >= MAX_TABS) {
      setError(t("最多同时打开 {count} 个会话，请先关闭不用的会话。", { count: MAX_TABS }));
      return;
    }
    const tab = newTab("agent");
    updateTabs((current) => ({ tabs: [...current.tabs, tab], active: tab.key }));
    setError("");
    focusInput();
  }, [tabs, titleOf, pending, activate, updateTabs]);

  useEffect(() => {
    const onNewSession = () => {
      if (input.current?.closest("[hidden]")) return;
      newSession();
    };
    window.addEventListener("texsys:agent-new-session", onNewSession);
    return () => window.removeEventListener("texsys:agent-new-session", onNewSession);
  }, [newSession]);

  const closeTab = useCallback(
    (key: string) => {
      const tab = tabs.find((item) => item.key === key);
      setAttachmentsByTab(({ [key]: _removed, ...rest }) => rest);
      setContextByTab(({ [key]: _removed, ...rest }) => rest);
      if (tab?.sessionId) {
        const id = tab.sessionId;
        cache.current.delete(id);
        void request("/api/agent/close", { session: id })
          .catch(() => undefined)
          .finally(() => void loadService());
      }
      updateTabs((current) => {
        const index = current.tabs.findIndex((item) => item.key === key);
        const rest = current.tabs.filter((item) => item.key !== key);
        if (rest.length === 0) {
          const fresh = newTab("agent");
          return { tabs: [fresh], active: fresh.key };
        }
        const nextActive =
          current.active === key ? rest[Math.min(index, rest.length - 1)].key : current.active;
        return { tabs: rest, active: nextActive };
      });
    },
    [tabs, updateTabs, loadService],
  );

  const openHistory = useCallback(
    async (entry: AgentHistoryEntry) => {
      setHistoryOpen(false);
      const existing = tabs.find((tab) => tab.sessionId === entry.id);
      if (existing) {
        activate(existing.key);
        return;
      }
      const reuse = activeTab && !activeTab.sessionId && !draft.trim() ? activeTab.key : undefined;
      if (!reuse && tabs.length >= MAX_TABS) {
        setError(t("最多同时打开 {count} 个会话，请先关闭不用的会话。", { count: MAX_TABS }));
        return;
      }
      try {
        const resumed = await request<AgentSessionSummary>("/api/agent/resume", {
          session: entry.id,
          workspace,
        });
        cache.current.delete(entry.id);
        setPrefsApplied((current) => new Set(current).add(entry.id));
        stick.current = true;
        const mode = resumed.mode ?? entry.mode ?? "agent";
        const created = { ...newTab(mode), sessionId: entry.id };
        updateTabs((current) =>
          reuse
            ? {
                ...current,
                tabs: current.tabs.map((tab) =>
                  tab.key === reuse ? { ...tab, sessionId: entry.id, mode } : tab,
                ),
                active: reuse,
              }
            : { tabs: [...current.tabs, created], active: created.key },
        );
        setError("");
        void loadService();
      } catch (cause) {
        setError(message(cause));
      }
    },
    [tabs, activeTab, draft, activate, workspace, updateTabs, loadService],
  );

  const deleteHistory = useCallback(
    async (id: string) => {
      setConfirmDelete(undefined);
      try {
        await request("/api/agent/history/delete", { session: id });
        cache.current.delete(id);
        updateTabs((current) => {
          const rest = current.tabs.filter((tab) => tab.sessionId !== id);
          if (rest.length === 0) {
            const fresh = newTab("agent");
            return { tabs: [fresh], active: fresh.key };
          }
          return {
            tabs: rest,
            active: rest.some((tab) => tab.key === current.active) ? current.active : rest[0].key,
          };
        });
        void loadService();
      } catch (cause) {
        setError(message(cause));
      }
    },
    [updateTabs, loadService],
  );

  const selectMode = useCallback(
    async (nextMode: AgentMode) => {
      if (sessionId && state && liveStates.has(state)) {
        const updated = await request<AgentSessionSummary>("/api/agent/mode", {
          session: sessionId,
          mode: nextMode,
        });
        if (input.current?.dataset.session === sessionId) setSummary(updated);
      }
      updateTabs((current) => ({
        ...current,
        tabs: current.tabs.map((tab) => (tab.key === active ? { ...tab, mode: nextMode } : tab)),
      }));
    },
    [active, sessionId, state, updateTabs],
  );

  const send = useCallback(async () => {
    const text = draft.trim();
    if (!text || busy || sending.current || kernel?.available === false) return;
    const parsed = parseCommand(text);
    const localPlan = parsed?.name === "plan" || parsed?.name === "grill-me";
    const goal = parsed?.name === "goal";
    if ((localPlan || goal) && !parsed.args) {
      setError(t("请在命令后写明要讨论的任务。"));
      return;
    }
    if (goal && !kernel?.goalTool) {
      setError(t("当前权限或智能体不支持持续目标。"));
      return;
    }
    if (
      parsed &&
      !localPlan &&
      !goal &&
      COMMANDS.some(({ key }) => key === parsed.name) &&
      !transcript.commands.some(({ name }) => name === parsed.name)
    ) {
      setError(t("当前智能体未提供此命令。"));
      return;
    }
    const context = references;
    setPermissionOpen(false);
    setUsageOpen(false);
    setModelOpen(false);
    sending.current = true;
    setMenu(undefined);
    stick.current = true;
    setAtBottom(true);
    try {
      let id = sessionId;
      if (!id || !state || !liveStates.has(state)) {
        if (id) void request("/api/agent/close", { session: id }).catch(() => undefined);
        id = await startSession(localPlan ? "ask" : configuredMode);
      } else if (localPlan && activeMode !== "ask") {
        await selectMode("ask");
      } else if (!localPlan && activeMode === "ask") {
        await selectMode(configuredMode);
      }
      setDraft((current) => (current === draft ? "" : current));
      const sent = new Set(context);
      setContextByTab((current) => ({
        ...current,
        [active]: current[active]?.filter((item) => !sent.has(item)) ?? [],
      }));
      const files = attachments ?? [];
      setAttachmentsByTab(({ [active]: _sent, ...rest }) => rest);
      setPending((current) => ({ ...current, [id!]: { text, context, attachments: files } }));
      setError("");
    } catch (cause) {
      setError(message(cause));
    } finally {
      sending.current = false;
    }
  }, [
    draft,
    busy,
    kernel?.available,
    kernel?.goalTool,
    references,
    attachments,
    active,
    setDraft,
    sessionId,
    state,
    startSession,
    activeMode,
    configuredMode,
    selectMode,
    transcript.commands,
  ]);

  const stop = useCallback(() => {
    if (!sessionId) return;
    if (queued) {
      const attempt = dispatching.current.get(sessionId);
      if (attempt) {
        attempt.cancelled = true;
        if (attempt.sent) return; // Cancel after the server acknowledges the prompt.
      }
      setPending(({ [sessionId]: _dropped, ...rest }) => rest);
      setDraft((value) => value || queued.text);
      restoreAttachments(queued.attachments);
      restoreContext(queued.context);
      return;
    }
    void request("/api/agent/cancel", { session: sessionId }).catch((cause) =>
      setError(message(cause)),
    );
  }, [sessionId, queued, setDraft, restoreContext, restoreAttachments]);

  const respond = (key: string, option: string | null) =>
    sessionId &&
    void request("/api/agent/permission", { session: sessionId, key, option }).catch((cause) =>
      setError(message(cause)),
    );

  // @ file mentions and / commands --------------------------------------------------------------

  const loadProjectFiles = useCallback(() => {
    if (workspace !== "project" || projectFiles) return;
    void request<{ files?: (string | { path: string })[] }>("/api/files?compact=1")
      .then((response) =>
        setProjectFiles(
          (response.files ?? [])
            .map((entry) => (typeof entry === "string" ? entry : entry.path))
            .filter(Boolean),
        ),
      )
      .catch(() => setProjectFiles([]));
  }, [workspace, projectFiles]);

  const openCommands = () => {
    if (menu?.kind === "command" && menu.source === "button") {
      setMenu(undefined);
      return;
    }
    setPermissionOpen(false);
    setUsageOpen(false);
    setModelOpen(false);
    setMenu({ kind: "command", query: "", source: "button" });
    setMenuIndex(0);
    requestAnimationFrame(() =>
      commandList.current?.querySelector<HTMLButtonElement>("button:not(:disabled)")?.focus(),
    );
  };

  const addAttachments = (event: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(event.currentTarget.files ?? []);
    event.currentTarget.value = "";
    if (!files.length) return;
    const added = (attachments ?? []).slice();
    for (const file of files) {
      if (
        added.some(
          (item) =>
            item.file.name === file.name &&
            item.file.size === file.size &&
            item.file.lastModified === file.lastModified,
        )
      )
        continue;
      added.push({ id: crypto.randomUUID(), file });
    }
    if (
      added.length > MAX_ATTACHMENTS ||
      added.reduce((sum, item) => sum + item.file.size, 0) > MAX_ATTACHMENT_BYTES
    ) {
      setError(t("每条消息最多添加 8 个附件，总大小不超过 4 MiB。"));
      return;
    }
    setAttachmentsByTab((current) => ({ ...current, [active]: added }));
    setError("");
    focusInput();
  };

  const updateMenu = (value: string, caret: number) => {
    const before = value.slice(0, caret);
    const mention = workspace === "project" ? /(?:^|\s)@([^\s@]*)$/.exec(before) : null;
    if (mention) {
      loadProjectFiles();
      setMenu({
        kind: "mention",
        query: mention[1],
        source: "input",
        start: caret - mention[1].length - 1,
      });
      setMenuIndex(0);
    } else if (
      /^\/[^\s]*$/.test(before) &&
      (caret === value.length || /^\s/.test(value.slice(caret)))
    ) {
      setMenu({ kind: "command", query: before.slice(1), source: "input" });
      setMenuIndex(0);
    } else setMenu(undefined);
  };

  const menuItems = useMemo(() => {
    if (!menu) return [];
    const query = menu.query.toLowerCase().replace(/^\//, "");
    if (menu.kind === "command") {
      const native = new Map(transcript.commands.map((command) => [command.name, command]));
      const builtins = COMMANDS.filter(
        ({ key }) =>
          key === "plan" ||
          key === "grill-me" ||
          (key === "goal" && kernel?.goalTool) ||
          native.has(key),
      ).map((command) => ({
        key: command.key,
        label: menu.source === "button" ? t(command.label) : command.key,
        detail: t(
          menu.source === "input" && "slashDetail" in command
            ? command.slashDetail
            : command.detail,
        ),
        icon: command.icon,
        disabled: false,
      }));
      return [
        ...builtins,
        ...[...native.values()]
          .filter(({ name }) => !COMMANDS.some(({ key }) => name === key))
          .map(({ name, description }) => ({
            key: name,
            label: name,
            detail: description ?? "",
            icon: "code",
            disabled: false,
          })),
      ].filter(
        (item) =>
          item.label.toLowerCase().includes(query) || item.detail.toLowerCase().includes(query),
      );
    }
    return (projectFiles ?? [])
      .filter((path) => !attachedFiles.has(path) && path.toLowerCase().includes(query))
      .sort((a, b) => {
        const an = (a.split("/").at(-1) ?? a).toLowerCase().startsWith(query) ? 0 : 1;
        const bn = (b.split("/").at(-1) ?? b).toLowerCase().startsWith(query) ? 0 : 1;
        return an - bn || a.length - b.length;
      })
      .slice(0, 30)
      .map((path) => ({
        key: path,
        label: path.split("/").at(-1) ?? path,
        detail: path,
        icon: "file",
        disabled: references.length >= MAX_AGENT_CONTEXT,
      }));
  }, [
    menu,
    transcript.commands,
    projectFiles,
    attachedFiles,
    references.length,
    locale,
    kernel?.goalTool,
    activeMode,
  ]);

  const chooseMenuItem = (key: string) => {
    if (!menu || menuItems.find((item) => item.key === key)?.disabled) return;
    let caret: number | undefined;
    if (menu.kind === "command") {
      const source =
        menu.source === "input"
          ? draft.slice(input.current?.selectionStart ?? draft.length)
          : draft.replace(/^\/[\w-]+(?:\s+|$)/, "");
      const prefix = `/${key} `;
      setDraft(prefix + source.trimStart());
      caret = prefix.length + source.trimStart().length;
    } else {
      if (menu.source === "input" && menu.start !== undefined) {
        const end = input.current?.selectionStart ?? draft.length;
        setDraft(draft.slice(0, menu.start) + draft.slice(end));
        caret = menu.start;
      }
      addContext({ kind: "file", path: key });
    }
    setMenu(undefined);
    requestAnimationFrame(() => {
      input.current?.focus();
      if (caret !== undefined) input.current?.setSelectionRange(caret, caret);
    });
  };

  const handlePickerKey = (event: React.KeyboardEvent) => {
    if (!menu || event.nativeEvent.isComposing) return false;
    const enabled = menuItems.flatMap((item, index) => (item.disabled ? [] : [index]));
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const step = event.key === "ArrowDown" ? 1 : -1;
      const at = enabled.indexOf(menuIndex);
      if (enabled.length) {
        const from =
          at < 0
            ? step > 0
              ? 0
              : enabled.length - 1
            : (at + step + enabled.length) % enabled.length;
        const next = enabled[from];
        setMenuIndex(next);
        if (menu.source === "button" && menu.kind === "command")
          commandList.current?.querySelectorAll<HTMLButtonElement>("button")[next]?.focus();
      }
      return true;
    }
    if (
      (event.key === "Enter" && !event.shiftKey) ||
      (event.key === "Tab" && enabled.length && menu.source === "input")
    ) {
      event.preventDefault();
      const index = enabled.includes(menuIndex) ? menuIndex : enabled[0];
      if (index !== undefined) chooseMenuItem(menuItems[index].key);
      return true;
    }
    return false;
  };

  const onKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing || handlePickerKey(event)) return;
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      void send();
    } else if (event.key === "Escape" && busy) {
      event.preventDefault();
      stop();
    }
  };

  // Model menu ------------------------------------------------------------------------------------

  const toggleModel = () => {
    if (modelOpen) {
      setModelOpen(false);
      return;
    }
    setModelSearch("");
    setModelFocus(0);
    setModelHover(undefined);
    setEditingModel(undefined);
    setModelOpen(true);
    if (!sessionId && kernel?.available && !catalogSnapshot?.configOptions?.length)
      void startSession(activeMode).catch((cause) => setError(message(cause)));
  };

  const groups = models?.groups ?? [];
  const filteredGroups = useMemo(() => {
    const query = modelSearch.trim().toLowerCase();
    if (!query) return groups;
    return groups
      .map((group) => ({
        ...group,
        options: group.options.filter(
          (choice) =>
            choice.name.toLowerCase().includes(query) ||
            choice.group.toLowerCase().includes(query) ||
            choice.value.toLowerCase().includes(query),
        ),
      }))
      .filter((group) => group.options.length > 0);
  }, [groups, modelSearch]);

  const flatModelChoices = useMemo(
    () => filteredGroups.flatMap((group) => group.options),
    [filteredGroups],
  );

  const chooseModel = useCallback(
    async (choice: NormalizedModelChoice) => {
      setModelOpen(false);
      setEditingModel(undefined);
      updatePrefs((current) => ({ ...current, model: choice.value }));
      if (!sessionId || !liveModelOption) return;
      try {
        if (choice.value !== liveModelOption.currentValue) {
          await request("/api/agent/config", {
            session: sessionId,
            config: liveModelOption.id,
            value: choice.value,
          });
        }
        const rememberedEffort = prefsState.reasoningByModel?.[choice.value];
        const allowed = choice.meta?.efforts;
        if (rememberedEffort && (!allowed || allowed.includes(rememberedEffort))) {
          await request("/api/agent/config", {
            session: sessionId,
            config: liveReasoningOption?.id ?? "reasoning_effort",
            value: rememberedEffort,
          });
        }
        setError("");
      } catch (cause) {
        setError(message(cause));
      }
    },
    [sessionId, liveModelOption, liveReasoningOption, prefsState.reasoningByModel, updatePrefs],
  );

  const applyModelEffort = useCallback(
    async (choice: NormalizedModelChoice, effort: string) => {
      updatePrefs((current) => ({
        ...current,
        model: choice.value,
        reasoning: effort,
        reasoningByModel: { ...current.reasoningByModel, [choice.value]: effort },
      }));
      if (!sessionId || state !== "ready") return;
      try {
        if (liveModelOption && choice.value !== liveModelOption.currentValue) {
          await request("/api/agent/config", {
            session: sessionId,
            config: liveModelOption.id,
            value: choice.value,
          });
        }
        await request("/api/agent/config", {
          session: sessionId,
          config: liveReasoningOption?.id ?? "reasoning_effort",
          value: effort,
        });
        setError("");
      } catch (cause) {
        setError(message(cause));
      }
    },
    [sessionId, state, liveModelOption, liveReasoningOption, updatePrefs],
  );

  const hovered = modelHover
    ? models?.choices.find((choice) => choice.value === modelHover)
    : undefined;
  const editingChoice = editingModel
    ? models?.choices.find((choice) => choice.value === editingModel)
    : undefined;

  const effortsForChoice = (choice: NormalizedModelChoice): string[] => {
    if (choice.value === models?.currentValue && reasoning) {
      return configChoices(reasoning).map((item) => item.value);
    }
    return choice.meta?.efforts ?? [];
  };

  const isChoiceConfigurable = (choice: NormalizedModelChoice): boolean =>
    effortsForChoice(choice).length > 0 ||
    (choice.value === models?.currentValue && Boolean(contextOption));

  const contextLabel = transcript.usage?.size
    ? formatContextTokens(transcript.usage.size)
    : undefined;

  const modelDetail = (choice: NormalizedModelChoice) => {
    const current = choice.value === models?.currentValue;
    const rows: [string, string][] = [];
    const providerLabel = choice.meta?.providerName || choice.group;
    if (providerLabel) rows.push([t("提供方"), providerLabel]);
    const windowLabel =
      (current && contextLabel) ||
      (choice.meta?.contextWindow ? formatContextTokens(choice.meta.contextWindow) : "");
    if (windowLabel) rows.push([t("上下文窗口"), windowLabel]);
    const efforts = effortsForChoice(choice);
    const effortValue =
      current && reasoning
        ? reasoning.currentValue
        : (prefsState.reasoningByModel?.[choice.value] ?? choice.meta?.defaultEffort);
    if (efforts.length > 0 && effortValue) {
      rows.push([t("思考模式"), formatThinkingLabel(effortValue, locale)]);
    }
    return (
      <>
        <strong className="ag-flyout-title">{choice.name}</strong>
        {choice.description && <p className="ag-flyout-text">{choice.description}</p>}
        {rows.length > 0 && (
          <dl className="ag-flyout-props">
            {rows.map(([label, value]) => (
              <React.Fragment key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </React.Fragment>
            ))}
          </dl>
        )}
      </>
    );
  };

  const renderSettingsFlyout = (choice: NormalizedModelChoice) => {
    const isCurrent = choice.value === models?.currentValue;
    const efforts = effortsForChoice(choice);
    const hasOff = efforts.includes("off");
    const nonOff = efforts.filter((item) => item !== "off");
    const defaultEffort = choice.meta?.defaultEffort;
    const activeEffort =
      (isCurrent && reasoning ? reasoning.currentValue : undefined) ??
      prefsState.reasoningByModel?.[choice.value] ??
      defaultEffort ??
      nonOff[0];
    const thinkingOn = Boolean(activeEffort && activeEffort !== "off");
    const showLiveContext = isCurrent && Boolean(contextOption);
    const staticWindow = choice.meta?.contextWindow
      ? formatContextTokens(choice.meta.contextWindow)
      : "";
    const showContext = showLiveContext || Boolean(staticWindow);
    return (
      <Flyout popoverRef={modelPopover} rowRef={editRowRef} label={t("模型设置")} settings>
        <strong className="ag-flyout-title">{choice.name}</strong>
        {showLiveContext && contextOption && (
          <>
            <div className="ag-flyout-section">{t("上下文窗口")}</div>
            <div className="ag-flyout-items">
              {configChoices(contextOption).map((item) => (
                <MenuItem
                  key={item.value}
                  label={formatContextTokens(item.name) || item.name}
                  checked={item.value === contextOption.currentValue}
                  onClick={() => void setConfig(contextOption, item.value)}
                />
              ))}
            </div>
          </>
        )}
        {!showLiveContext && staticWindow && (
          <>
            <div className="ag-flyout-section">{t("上下文窗口")}</div>
            <div className="ag-flyout-items">
              <MenuItem
                label={
                  <>
                    {staticWindow}
                    <span className="ag-default-tag">{t("默认")}</span>
                  </>
                }
                checked
              />
            </div>
          </>
        )}
        {nonOff.length > 0 && (
          <>
            {showContext && <div className="ag-flyout-divider" />}
            <div className="ag-flyout-section">
              <span>{t("思考模式")}</span>
              {hasOff && (
                <Switch
                  label={t("思考模式")}
                  checked={thinkingOn}
                  onChange={(on) => {
                    const fallback =
                      (lastThinking.current && nonOff.includes(lastThinking.current)
                        ? lastThinking.current
                        : undefined) ??
                      (defaultEffort && nonOff.includes(defaultEffort)
                        ? defaultEffort
                        : undefined) ??
                      nonOff[0];
                    const nextValue = on ? fallback : "off";
                    if (nextValue) void applyModelEffort(choice, nextValue);
                  }}
                />
              )}
            </div>
            <div className="ag-flyout-items">
              {nonOff.map((effort) => (
                <MenuItem
                  key={effort}
                  label={
                    <>
                      {formatThinkingLabel(effort, locale)}
                      {effort === defaultEffort && (
                        <span className="ag-default-tag">{t("默认")}</span>
                      )}
                    </>
                  }
                  checked={effort === activeEffort}
                  disabled={hasOff && !thinkingOn}
                  onClick={() => void applyModelEffort(choice, effort)}
                />
              ))}
            </div>
          </>
        )}
      </Flyout>
    );
  };

  // History ---------------------------------------------------------------------------------------

  const history = service?.history ?? [];
  const historyMatches = useMemo(() => {
    const query = historyQuery.trim().toLowerCase();
    return query ? history.filter((entry) => entry.title.toLowerCase().includes(query)) : history;
  }, [history, historyQuery]);
  const historyGroups = useMemo(() => groupHistory(historyMatches), [historyMatches]);
  const historyFlat = historyGroups.flatMap((group) => group.entries);
  const openIds = new Set(tabs.flatMap((tab) => (tab.sessionId ? [tab.sessionId] : [])));

  const timeLabel = (seconds: number) => {
    const value = relativeTime(seconds);
    return t(value.key, value.values);
  };

  const hasConversation = transcript.items.length > 0 || Boolean(queued);
  const working = busy && (Boolean(queued) || transcript.items.at(-1)?.kind === "user");
  const canSend = Boolean(draft.trim()) && kernel?.available !== false;
  const unavailable =
    kernel && !kernel.available ? kernel.reason || t("未找到 dsh 命令。") : undefined;
  const placeholder = busy
    ? t("智能体正在处理…")
    : workspace === "project"
      ? t("有什么想问的？@ 提及，/ 使用命令")
      : t("有什么想问的？/ 使用命令");
  const permissionMode =
    PERMISSION_MODES.find((item) => item.value === configuredMode) ?? PERMISSION_MODES[0];
  const occupancy = transcript.usage;
  const capacity =
    occupancy?.size ??
    models?.choices.find((choice) => choice.value === models?.currentValue)?.meta?.contextWindow;
  // Before the first completed turn there is no conversation usage to report.
  const hasCompletedTurn = transcript.items.some((item) => item.kind === "agent");
  const usedTokens = occupancy?.used ?? (hasCompletedTurn ? undefined : 0);
  const percent =
    usedTokens !== undefined && capacity && capacity > 0
      ? Math.min(100, Math.round((100 * usedTokens) / capacity))
      : undefined;
  const usageLabel = t("上下文窗口");
  const countLabel = (value: number) => {
    const [divisor, suffix] =
      value >= 1_000_000 ? [1_000_000, "m"] : value >= 1000 ? [1000, "k"] : [1, ""];
    return (value / divisor).toLocaleString(locale, { maximumFractionDigits: 1 }) + suffix;
  };

  return (
    <div className="agent-panel" data-workspace={workspace} data-mode={activeMode}>
      <div className="ag-tabbar" translate="no">
        <div
          className="ag-tabs"
          role="tablist"
          aria-label={t("会话")}
          onKeyDown={(event) => {
            if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
            const index = tabs.findIndex((tab) => tab.key === active);
            const next =
              tabs[(index + (event.key === "ArrowRight" ? 1 : -1) + tabs.length) % tabs.length];
            activate(next.key);
          }}
        >
          {tabs.map((tab) => {
            const title = titleOf(tab) || t("新会话");
            const selected = tab.key === active;
            const tabBusy = selected
              ? busy
              : Boolean(
                  (tab.sessionId && pending[tab.sessionId]) ||
                  service?.sessions.find((item) => item.id === tab.sessionId)?.state ===
                    "prompting",
                );
            return (
              <div
                key={tab.key}
                role="tab"
                tabIndex={selected ? 0 : -1}
                aria-selected={selected}
                className="ag-tab"
                title={title}
                onClick={() => activate(tab.key)}
                onAuxClick={(event) => event.button === 1 && closeTab(tab.key)}
              >
                <span className="ag-tab-icon">
                  <Icon name="chat" size={14} />
                  {tabBusy && <span className="ag-tab-busy" aria-label={t("处理中")} />}
                </span>
                <span className="ag-tab-title">{title}</span>
                <span
                  role="button"
                  tabIndex={-1}
                  className="ag-tab-close"
                  aria-label={t("关闭会话 {name}", { name: title })}
                  title={t("关闭会话")}
                  onClick={(event) => {
                    event.stopPropagation();
                    closeTab(tab.key);
                  }}
                >
                  <Icon name="close" size={12} />
                </span>
              </div>
            );
          })}
        </div>
        <div className="ag-tabbar-actions">
          <IconButton label={t("新建会话")} icon="plus" onClick={newSession} />
          <IconButton
            label={t("对话历史")}
            icon="history"
            buttonRef={historyBtn}
            aria-expanded={historyOpen}
            onClick={() => {
              setHistoryOpen((value) => !value);
              setHistoryQuery("");
              setHistoryFocus(0);
              setConfirmDelete(undefined);
              void loadService();
            }}
          />
          {onToggleMaximize && (
            <IconButton
              label={t(maximized ? "还原面板大小" : "最大化面板大小")}
              icon={maximized ? "panel-restore" : "panel-maximize"}
              onClick={onToggleMaximize}
            />
          )}
        </div>
      </div>

      <div className="ag-body">
        <div
          ref={scroller}
          className="ag-scroll"
          onScroll={(event) => {
            const element = event.currentTarget;
            const bottom = element.scrollHeight - element.scrollTop - element.clientHeight < 24;
            stick.current = bottom;
            setAtBottom(bottom);
          }}
        >
          {hasConversation ? (
            <div className="ag-transcript" aria-live="polite">
              <TranscriptView
                transcript={transcript}
                root={root}
                prompting={prompting}
                openFile={workspace === "project" ? openFile : undefined}
                respond={respond}
              />
              {queued && (
                <div className="ag-user" style={{ opacity: 0.7 }}>
                  <p>{queued.text}</p>
                </div>
              )}
              {working && (
                <div className="ag-pending" role="status">
                  <span className="ag-spinner" aria-hidden="true" />
                  {queued && state !== "ready" ? t("正在启动 DeepSeek Harness…") : t("正在处理…")}
                </div>
              )}
            </div>
          ) : (
            <Hero
              workspace={workspace}
              unavailable={unavailable}
              diagnostics={service?.diagnostics ?? []}
            />
          )}
        </div>
        {!atBottom && hasConversation && (
          <IconButton
            className="ag-to-bottom"
            label={t("滚动到底部")}
            icon="arrow-down"
            size={14}
            onClick={() => {
              const element = scroller.current;
              if (!element) return;
              stick.current = true;
              element.scrollTop = element.scrollHeight;
              setAtBottom(true);
            }}
          />
        )}
      </div>

      <div className="ag-composer">
        {workspace === "project" && transcript.changed.length > 0 && (
          <details className="ag-working-set">
            <summary>
              <Icon name="files" size={14} />
              <span>{t("智能体修改了 {count} 个文件", { count: transcript.changed.length })}</span>
              {reviewChanges && (
                <button
                  type="button"
                  className="ag-link"
                  onClick={(event) => {
                    event.preventDefault();
                    reviewChanges();
                  }}
                >
                  {t("审查修改")}
                </button>
              )}
            </summary>
            <ul>
              {transcript.changed.map((path) => (
                <li key={path}>
                  <button type="button" title={path} onClick={() => openFile?.(path)}>
                    {path}
                  </button>
                </li>
              ))}
            </ul>
          </details>
        )}
        <div
          className={`ag-composer-main${draggingContext ? " is-context-drop" : ""}`}
          ref={composer}
          onDragOver={(event) => {
            if (
              workspace !== "project" ||
              !event.dataTransfer.types.includes(AGENT_CONTEXT_DRAG_TYPE)
            )
              return;
            event.preventDefault();
            event.dataTransfer.dropEffect = "copy";
            setDraggingContext(true);
          }}
          onDragLeave={(event) => {
            if (
              event.relatedTarget instanceof Node &&
              event.currentTarget.contains(event.relatedTarget)
            )
              return;
            setDraggingContext(false);
          }}
          onDrop={(event) => {
            if (
              workspace !== "project" ||
              !event.dataTransfer.types.includes(AGENT_CONTEXT_DRAG_TYPE)
            )
              return;
            event.preventDefault();
            setDraggingContext(false);
            const reference = readAgentContextDrag(event.dataTransfer);
            if (reference) addContext(reference);
          }}
        >
          {(references.length > 0 || !!attachments?.length) && (
            <div className="ag-chips" translate="no">
              {references.map((reference) => (
                <ContextChip
                  key={contextReferenceKey(reference)}
                  reference={reference}
                  openFile={openFile}
                  onRemove={() => {
                    setContextByTab((current) => ({
                      ...current,
                      [active]: current[active]?.filter((item) => item !== reference) ?? [],
                    }));
                    focusInput();
                  }}
                />
              ))}
              {attachments?.map(({ id, file }) => (
                <Chip
                  key={id}
                  icon="paperclip"
                  label={file.name}
                  title={file.name}
                  onRemove={() =>
                    setAttachmentsByTab((current) => ({
                      ...current,
                      [active]: current[active]?.filter((item) => item.id !== id) ?? [],
                    }))
                  }
                />
              ))}
            </div>
          )}
          <textarea
            ref={input}
            data-session={sessionId}
            className="ag-input"
            rows={3}
            value={draft}
            placeholder={placeholder}
            aria-label={t("向智能体发送消息")}
            disabled={kernel?.available === false}
            onFocus={() => {
              if (menu?.source === "button") setMenu(undefined);
            }}
            onChange={(event) => {
              setDraft(event.target.value);
              updateMenu(
                event.target.value,
                event.target.selectionStart ?? event.target.value.length,
              );
            }}
            onKeyDown={onKeyDown}
          />
          <div className="ag-composer-toolbar" translate="no">
            <div className="ag-composer-toolbar-start">
              <IconButton
                buttonRef={commandBtn}
                icon="plus"
                label={t("添加")}
                title={t("添加")}
                className="ag-add"
                aria-haspopup="dialog"
                aria-expanded={menu?.kind === "command" && menu.source === "button"}
                onClick={openCommands}
              />
              <PermissionPicker
                buttonRef={permissionBtn}
                icon={permissionMode.icon}
                label={t(
                  permissionMode.value === "full"
                    ? "完全访问"
                    : permissionMode.value === "custom"
                      ? "自定义"
                      : permissionMode.label,
                )}
                title={t("会话权限")}
                data-permission={permissionMode.value}
                expanded={permissionOpen}
                disabled={busy || state === "starting" || kernel?.available === false}
                onClick={() => {
                  setMenu(undefined);
                  setUsageOpen(false);
                  setModelOpen(false);
                  if (!permissionOpen) {
                    setPermissionHelp(false);
                    void loadService();
                  }
                  setPermissionOpen((value) => !value);
                }}
              />
            </div>
            <div className="ag-composer-toolbar-end">
              <UsageRing
                buttonRef={usageBtn}
                used={usedTokens}
                size={capacity}
                label={usageLabel}
                expanded={usageOpen}
                onClick={() => {
                  setMenu(undefined);
                  setPermissionOpen(false);
                  setModelOpen(false);
                  setUsageOpen((value) => !value);
                }}
              />
              <PickerButton
                buttonRef={modelBtn}
                label={models?.currentLabel || modelName || "DeepSeek"}
                title={t("选择模型")}
                expanded={modelOpen}
                disabled={kernel?.available === false}
                onClick={() => {
                  setMenu(undefined);
                  setPermissionOpen(false);
                  setUsageOpen(false);
                  toggleModel();
                }}
              />
              <input
                ref={fileInput}
                type="file"
                className="ag-attachment-input"
                hidden
                multiple
                onChange={addAttachments}
              />
              <IconButton
                icon="paperclip"
                label={t("添加附件")}
                onClick={() => {
                  setMenu(undefined);
                  setPermissionOpen(false);
                  setUsageOpen(false);
                  setModelOpen(false);
                  fileInput.current?.click();
                }}
              />
              <SendButton
                busy={busy}
                disabled={!canSend}
                onSend={() => void send()}
                onStop={stop}
              />
            </div>
          </div>
        </div>
        {error && (
          <p className="ag-composer-error" role="alert">
            {error}
          </p>
        )}
      </div>

      <Popover
        anchorRef={historyBtn}
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        placement="viewport-top"
        label={t("对话历史")}
        className="ag-history"
      >
        <div className="ag-history-head">{t("对话历史")}</div>
        <input
          className="ag-search"
          autoFocus
          value={historyQuery}
          placeholder={history.length ? t("搜索对话历史") : t("暂无对话历史")}
          aria-label={t("搜索对话历史")}
          disabled={!history.length}
          onChange={(event) => {
            setHistoryQuery(event.target.value);
            setHistoryFocus(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              event.preventDefault();
              const step = event.key === "ArrowDown" ? 1 : -1;
              setHistoryFocus(
                (index) => (index + step + historyFlat.length) % Math.max(1, historyFlat.length),
              );
            } else if (event.key === "Enter" && historyFlat[historyFocus]) {
              event.preventDefault();
              void openHistory(historyFlat[historyFocus]);
            }
          }}
        />
        {history.length > 0 && (
          <div className="ag-popover-scroll" role="listbox" aria-label={t("对话历史")}>
            {historyFlat.length === 0 && <div className="ag-menu-empty">{t("没有匹配的对话")}</div>}
            {historyGroups.map((group) => (
              <div key={group.key} role="group" aria-label={t(group.label)}>
                <MenuLabel>{t(group.label)}</MenuLabel>
                {group.entries.map((entry) =>
                  confirmDelete === entry.id ? (
                    <div key={entry.id} className="ag-history-confirm">
                      <span>{t("删除此记录？")}</span>
                      <button
                        type="button"
                        className="ag-button is-danger"
                        onClick={() => void deleteHistory(entry.id)}
                      >
                        {t("删除")}
                      </button>
                      <button
                        type="button"
                        className="ag-button"
                        onClick={() => setConfirmDelete(undefined)}
                      >
                        {t("取消")}
                      </button>
                    </div>
                  ) : (
                    <div
                      key={entry.id}
                      className={`ag-history-row${openIds.has(entry.id) ? " is-open" : ""}`}
                    >
                      <MenuItem
                        label={entry.title || t("未命名会话")}
                        title={entry.title}
                        detail={timeLabel(entry.updated_at || entry.created_at)}
                        focused={historyFlat[historyFocus]?.id === entry.id}
                        onMouseEnter={() => setHistoryFocus(historyFlat.indexOf(entry))}
                        onClick={() => void openHistory(entry)}
                      />
                      <IconButton
                        className="ag-history-delete"
                        label={t("删除对话记录")}
                        icon="trash"
                        size={13}
                        onClick={() => setConfirmDelete(entry.id)}
                      />
                    </div>
                  ),
                )}
              </div>
            ))}
          </div>
        )}
      </Popover>

      <Popover
        anchorRef={permissionBtn}
        open={permissionOpen}
        onClose={() => setPermissionOpen(false)}
        label={t("应如何批准智能体操作？")}
        className="ag-permission-menu"
      >
        <div className="ag-permission-head">
          <MenuLabel>{t("应如何批准智能体操作？")}</MenuLabel>
          <button
            type="button"
            aria-expanded={permissionHelp}
            className="ag-permission-help-link"
            onClick={() => setPermissionHelp((open) => !open)}
          >
            {t("了解更多")}
          </button>
        </div>
        <div role="listbox" aria-label={t("会话权限")}>
          {PERMISSION_MODES.map((item) => (
            <MenuItem
              key={item.value}
              icon={item.icon}
              label={t(item.label)}
              detail={t(item.detail)}
              data-permission={item.value}
              checked={item.value === permissionMode.value}
              disabled={item.value !== "agent" && !kernel?.permissionModes?.includes(item.value)}
              onClick={() => {
                if (item.value === "custom" && service?.permissionConfigError) {
                  setPermissionHelp(true);
                  return;
                }
                setPermissionOpen(false);
                if (item.value === "full" && permissionMode.value !== "full") {
                  setFullAccessTab(active);
                  return;
                }
                if (item.value !== permissionMode.value || activeMode === "ask") {
                  void selectMode(item.value)
                    .then(() => setError(""))
                    .catch((cause) => setError(message(cause)));
                }
                focusInput();
              }}
            />
          ))}
        </div>
        {permissionHelp && (
          <div className="ag-permission-help">
            <p>{t("「帮我批准」使用内核的实验性自动审查。权限只作用于当前会话。")}</p>
            <p>{t("在 Studio 运行环境中编辑 config.toml：")}</p>
            <code className="ag-permission-config-path">
              {service?.permissionConfigPath ?? "~/.config/texsys/config.toml"}
            </code>
            <pre>
              {'[agent.permissions]\nsandbox_mode = "workspace-write"\napproval_policy = "ask"'}
            </pre>
            {service?.permissionConfigError && (
              <p>{localizeError(service.permissionConfigError)}</p>
            )}
          </div>
        )}
      </Popover>

      {visible && fullAccessTab === active && (
        <FullAccessWarning
          onCancel={() => {
            setFullAccessTab(undefined);
            requestAnimationFrame(() => permissionBtn.current?.focus());
          }}
          onConfirm={() => {
            setFullAccessTab(undefined);
            void selectMode("full")
              .then(() => setError(""))
              .catch((cause) => setError(message(cause)));
            focusInput();
          }}
          onLearnMore={() => {
            setFullAccessTab(undefined);
            setPermissionOpen(true);
            setPermissionHelp(true);
            requestAnimationFrame(() => permissionBtn.current?.focus());
          }}
        />
      )}

      <Popover
        anchorRef={usageBtn}
        open={usageOpen}
        onClose={() => setUsageOpen(false)}
        align="end"
        label={usageLabel}
        className="ag-usage-menu"
      >
        <MenuLabel>{usageLabel}</MenuLabel>
        <p className="ag-usage-percent">
          {percent !== undefined
            ? t("{percent}% 已用", { percent })
            : usedTokens === undefined
              ? t("正在读取用量")
              : t("模型未报告容量")}
        </p>
        <p
          className="ag-usage-tokens"
          title={
            capacity && usedTokens !== undefined
              ? t("已用 {used} Token，共 {size} Token", {
                  used: usedTokens.toLocaleString(locale),
                  size: capacity.toLocaleString(locale),
                })
              : undefined
          }
        >
          {usedTokens !== undefined
            ? capacity
              ? t("已用 {used} Token，共 {size} Token", {
                  used: countLabel(usedTokens),
                  size: countLabel(capacity),
                })
              : t("已用 {used} Token", { used: countLabel(usedTokens) })
            : capacity
              ? t("共 {size} Token", { size: countLabel(capacity) })
              : t("等待模型报告 Token")}
        </p>
      </Popover>

      <Popover
        anchorRef={modelBtn}
        open={modelOpen}
        onClose={() => setModelOpen(false)}
        onEscape={() => {
          if (!editingModel) return false;
          setEditingModel(undefined);
          modelSearchInput.current?.focus();
          return true;
        }}
        side="above"
        label={t("选择模型")}
        className="ag-model-menu"
        popoverRef={modelPopover}
      >
        <input
          ref={modelSearchInput}
          className="ag-model-search"
          autoFocus
          value={modelSearch}
          placeholder={t("搜索模型…")}
          aria-label={t("搜索模型")}
          onChange={(event) => {
            setModelSearch(event.target.value);
            setModelFocus(0);
          }}
          onKeyDown={(event) => {
            if (event.key === "ArrowDown" || event.key === "ArrowUp") {
              if (flatModelChoices.length === 0) return;
              event.preventDefault();
              const step = event.key === "ArrowDown" ? 1 : -1;
              const nextIndex =
                (modelFocus + step + flatModelChoices.length) % flatModelChoices.length;
              setModelFocus(nextIndex);
              const nextChoice = flatModelChoices[nextIndex];
              if (nextChoice) {
                const row = modelRows.current.get(nextChoice.value);
                row?.scrollIntoView?.({ block: "nearest" });
              }
            } else if (event.key === "Enter" && flatModelChoices[modelFocus]) {
              event.preventDefault();
              void chooseModel(flatModelChoices[modelFocus]);
            }
          }}
        />
        <div
          className="ag-popover-scroll"
          role="listbox"
          aria-label={t("模型")}
          onMouseLeave={() => setModelHover(undefined)}
        >
          {!models && (
            <div className="ag-menu-empty">
              {state === "error" || unavailable
                ? t("暂时无法读取模型列表。")
                : t("正在读取模型列表…")}
            </div>
          )}
          {models && filteredGroups.length === 0 && (
            <div className="ag-menu-empty">{t("没有匹配的模型")}</div>
          )}
          {filteredGroups.map((group) => (
            <div key={group.key} role="group" aria-label={group.label}>
              {(groups.length > 1 || modelSearch.trim().length > 0) && (
                <MenuLabel>{group.label}</MenuLabel>
              )}
              {group.options.map((choice) => {
                const current = choice.value === models?.currentValue;
                const focused =
                  Boolean(modelSearch.trim() || modelFocus > 0) &&
                  flatModelChoices[modelFocus]?.value === choice.value;
                const configurable = isChoiceConfigurable(choice);
                return (
                  <MenuItem
                    key={choice.value}
                    rowRef={(node) => {
                      if (node) modelRows.current.set(choice.value, node);
                      else modelRows.current.delete(choice.value);
                    }}
                    label={choice.name}
                    current={current}
                    focused={focused}
                    onMouseEnter={(event) => {
                      if (editingModel) return;
                      hoverRowRef.current = event.currentTarget;
                      setModelHover(choice.value);
                    }}
                    onClick={() => void chooseModel(choice)}
                    trailing={
                      configurable ? (
                        <IconButton
                          label={t("模型设置")}
                          icon="edit"
                          size={13}
                          noTooltip
                          active={editingModel === choice.value}
                          onClick={(event) => {
                            event.stopPropagation();
                            editRowRef.current = modelRows.current.get(choice.value) ?? null;
                            setModelHover(undefined);
                            setEditingModel((value) =>
                              value === choice.value ? undefined : choice.value,
                            );
                          }}
                        />
                      ) : undefined
                    }
                  />
                );
              })}
            </div>
          ))}
        </div>
      </Popover>
      {modelOpen && hovered && !editingChoice && (
        <Flyout popoverRef={modelPopover} rowRef={hoverRowRef} label={t("模型说明")}>
          {modelDetail(hovered)}
        </Flyout>
      )}
      {modelOpen && editingChoice && renderSettingsFlyout(editingChoice)}

      <Popover
        anchorRef={menu?.kind === "command" ? composer : input}
        open={Boolean(menu)}
        onClose={() => setMenu(undefined)}
        onEscape={() => {
          setMenu(undefined);
          (menu?.source === "button" ? commandBtn : input).current?.focus();
          return true;
        }}
        side="above"
        matchAnchorWidth={menu?.kind === "command"}
        label={
          menu?.kind === "command" ? t(menu.source === "button" ? "添加" : "命令") : t("添加上下文")
        }
        className={menu?.kind === "command" ? "ag-command-menu" : "ag-mention-menu"}
      >
        {menu?.kind === "command" && menu.source === "button" && <MenuLabel>{t("添加")}</MenuLabel>}
        <div
          className="ag-popover-scroll"
          ref={menu?.kind === "command" ? commandList : undefined}
          role="listbox"
          onKeyDown={menu?.kind === "command" ? handlePickerKey : undefined}
          aria-label={t(menu?.kind === "command" ? "命令" : "工程文件")}
        >
          {menuItems.length === 0 && (
            <MenuLabel>
              {t(menu?.kind === "mention" && !projectFiles ? "正在加载…" : "没有匹配项")}
            </MenuLabel>
          )}
          {menuItems.map((item, index) => (
            <MenuItem
              key={item.key}
              icon={item.icon}
              label={item.label}
              detail={item.detail}
              title={item.disabled ? t("切换到有写入权限的会话后可使用") : item.detail}
              disabled={item.disabled}
              focused={index === menuIndex && !item.disabled}
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => setMenuIndex(index)}
              onFocus={() => setMenuIndex(index)}
              onClick={() => chooseMenuItem(item.key)}
            />
          ))}
        </div>
      </Popover>
    </div>
  );
}
