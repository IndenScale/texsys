import "./monaco-locale";
import { getStudioHost, setStudioHost, studioApi as api, type StudioHost } from "./studio-host";
import { EditorTitlebarActions } from "./EditorTabRow";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { Icon, Empty } from "./ui";
import {
  labels,
  type StudioJob,
  type StudioState,
  type WorkbenchPlugin,
  type WorkbenchRunCommand,
  type StudioLayout,
  type ProjectFile,
  type StudioChrome,
} from "./sdk";
import { CoreWorkspaceProvider, WorkbenchSurface } from "./CoreWorkspace";
import { WorkbenchBoundary } from "./WorkbenchBoundary";
import { WelcomeWorkspace, type WelcomeEditorState } from "./WelcomeWorkspace";
import { DEFAULT_SIDEBAR_WIDTH } from "./atomstudio/layoutSizing";
import {
  readHiddenTitlebarGroups,
  readLayoutPreferences,
  titlebarGroups,
  writeHiddenTitlebarGroups,
  writeLayoutPreferences,
  type LayoutPreferences,
  type TitlebarGroup,
} from "./layout-preferences";
import { CommandCenter } from "./CommandCenter";
import { isGitPickerCommand, useGitPicker } from "./git-picker";
import { AnimatedPresence } from "./AnimatedPresence";
import { ToolbarButton } from "./ToolbarButton";
import { ApplicationMenuBar } from "./ApplicationMenuBar";
import {
  StatusBar,
  createSourceStatusStore,
  useStatusBarPreferences,
  type StudioNotice,
} from "./StatusBar";
import type { SourceStatusAction } from "./editor-groups";
import type { StudioAiSettings } from "./ai-settings";
import { NavigatorMenu } from "./NavigatorMenu";
import { WorkbenchBottomPanel } from "./BottomPanel";
import { outputStore } from "./output-model";
import {
  readRecentFiles,
  type FileLocation,
  type SearchScope,
  type EditorPickerItem,
} from "./search";
import { updateUserPreferences, useUserPreferences } from "./user-preferences";
import { addAgentSelectionAt } from "./agent-context";
import {
  closeDocumentCommand,
  closeDocumentKeys,
  isAgentSelectionFallbackShortcut,
  isCloseDocumentShortcut,
  isEditorMenuCommand,
  isEditorGroupCommand,
  localWorkbenchBindings,
  workbenchBindings,
  editorGroupCommands,
  isNewAgentSessionShortcut,
  isSourceEditCommand,
  newAgentSessionKeys,
  sourceEditKeys,
  studioMenus,
  type EditorMenuCommand,
} from "./menus";
import { runSourceChord, sourceChordBindings } from "./SourceEditor";
import { t, useLocale, getLocale, localizeError } from "./i18n";
import "./studio.css";

function TaskPanel({
  state,
  refresh,
  notify,
  initialJob,
  openResult,
}: {
  state: StudioState;
  refresh: () => Promise<void>;
  notify: (message: string, error?: boolean) => void;
  initialJob?: string;
  openResult: (job: StudioJob) => void;
}) {
  const [selected, setSelected] = useState<string | undefined>(initialJob);
  const [log, setLog] = useState("");
  const job = state.jobs.find((item) => item.id === selected) ?? state.jobs[0];
  useEffect(() => setLog(""), [job?.id]);
  useEffect(() => {
    if (initialJob) setSelected(initialJob);
  }, [initialJob]);
  useEffect(() => {
    if (!job) return;
    const controller = new AbortController();
    api<string>(
      `/api/artifact?path=${encodeURIComponent(job.log)}&format=text`,
      undefined,
      controller.signal,
    )
      .then((value) => {
        if (!controller.signal.aborted) setLog(value);
      })
      .catch(() => {
        if (!controller.signal.aborted) setLog(t("日志暂时不可读。"));
      });
    return () => controller.abort();
  }, [job?.id, job?.state, state.jobs]);
  return (
    <section className="task-panel" aria-label={t("后台任务")}>
      <div className="task-drawer-body">
        <div className="task-list">
          {state.jobs.length ? (
            state.jobs.map((item) => (
              <button
                key={item.id}
                className={item.id === job?.id ? "selected" : ""}
                onClick={() => setSelected(item.id)}
              >
                <span className={`status-dot ${item.state}`} />
                <span>
                  {t(labels[item.action]) ?? item.action}
                  <small>
                    {new Date(item.created_at).toLocaleTimeString(getLocale())} ·{" "}
                    {item.id.slice(0, 8)}
                  </small>
                </span>
                <em>{t(labels[item.state]) ?? item.state}</em>
              </button>
            ))
          ) : (
            <p className="muted">{t("尚未提交任务。已启用的扩展可在这里显示运行记录。")}</p>
          )}
        </div>
        {job && (
          <div className="task-detail">
            <div className="task-summary">
              <span className={`tag ${job.result?.status ?? job.state}`}>
                {t(labels[job.state]) ?? job.state}
              </span>
              {job.result && (
                <span>
                  {t("工程结论：")}
                  <strong>{t(labels[job.result.status]) ?? job.result.status}</strong>
                </span>
              )}
              <span className={job.current ? "muted" : "warning-text"}>
                {job.current ? t("输入与当前项目一致") : t("历史输入版本")}
              </span>
              {job.state === "completed" && (
                <button className="small-button" onClick={() => openResult(job)}>
                  {job.action === "simulate"
                    ? t("打开工况结果")
                    : job.action === "check"
                      ? t("打开检查问题")
                      : t("打开图纸成果")}
                  <Icon name="arrow" size={14} />
                </button>
              )}
              {job.state === "running" && (
                <button
                  className="small-button"
                  onClick={async () => {
                    try {
                      await api(`/api/jobs/${job.id}/cancel`, {});
                      await refresh();
                      notify(t("任务已取消"));
                    } catch (error) {
                      notify(String(error), true);
                    }
                  }}
                >
                  {t("取消任务")}
                </button>
              )}
            </div>
            {(job.message || job.result?.message) && (
              <p className="error-text">
                {localizeError(job.message ?? job.result?.message ?? "")}
              </p>
            )}
            <pre>{log || t("正在准备执行日志…")}</pre>
          </div>
        )}
      </div>
    </section>
  );
}

function initialLayout(): StudioLayout {
  return {
    sidebarOpen: window.innerWidth > 760,
    inspectorOpen: window.innerWidth > 1080,
    bottomOpen: false,
    bottomTab: "problems",
    sidebarWidth: DEFAULT_SIDEBAR_WIDTH,
    inspectorWidth: 320,
    bottomHeight: 260,
  };
}

const panelPositions = { bottom: "底部", left: "左侧", right: "右侧" } as const;
const macKeys = /Mac|iPhone|iPad/.test(navigator.platform);
const desktopKeys = workbenchBindings(macKeys, /^Win/.test(navigator.platform));
const localKeys = localWorkbenchBindings(macKeys);
const sourceChords = sourceChordBindings(macKeys);

const welcomeEditorCommands = new Set([
  ...editorGroupCommands.map((item) => item.id),
  "file.untitled",
  "file.open",
  "file.saveAll",
  "file.openFolder",
  "file.recent",
  "document.save",
  "file.saveAs",
  closeDocumentCommand.id,
  "help.welcome",
  "settings.open",
]);
const emptyWorkspaceCommands = new Set([
  ...welcomeEditorCommands,
  "commands.open",
  "files.search",
  "file.closeWindow",
  "file.newWindow",
  "view.open",
  "file.openProject",
  "view.sidebar",
  "view.fullscreen",
  "view.bottom",
  "view.agent",
  "agent.newSession",
  "view.statusbar",
  "view.toggleMaximize",
  "view.panelPosition",
  "panel.bottom",
  "panel.left",
  "panel.right",
  "view.problems",
  "view.terminal",
  "terminal.new",
  "terminal.split",
  "terminal.focus",
  "terminal.clear",
  "terminal.terminate",
  "tasks.show",
  "studio.reveal:problems",
  "studio.reveal:terminal",
  "workspace.explorer",
  "workspace.search",
  "workspace.scm",
  "workspace.run",
  "workspace.extensions",
]);

function Studio({
  plugins,
  chrome,
  emptyWorkspace,
}: {
  plugins: WorkbenchPlugin[];
  chrome: StudioChrome;
  emptyWorkspace: boolean;
}) {
  const locale = useLocale();
  const workspaceHost = getStudioHost().workspace;
  const welcome = useRef<{ run: (id: string) => void }>(null);
  const [welcomeEditor, setWelcomeEditor] = useState<WelcomeEditorState>();
  const { autoSave, confirmBeforeUnload, editorWordWrap, editorScreenReader } =
    useUserPreferences();
  useEffect(() => {
    document.documentElement.lang = locale;
  }, [locale]);
  const [fileRequest, setFileRequest] = useState<{
    path: string;
    token: number;
    location?: FileLocation;
  }>();
  const [settingsRequest, setSettingsRequest] = useState(0);
  const [closeRequest, setCloseRequest] = useState(0);
  const [saveRequest, setSaveRequest] = useState(0);
  const [editorMenuRequest, setEditorMenuRequest] = useState<{
    id: EditorMenuCommand | import("./menus").EditorGroupCommand;
  }>();
  const readFullscreen = () =>
    document.documentElement.classList.contains("native-fullscreen") ||
    document.fullscreenElement === document.documentElement;
  const [fullscreen, setFullscreen] = useState(readFullscreen);
  useEffect(() => {
    const syncFullscreen = () => setFullscreen(readFullscreen());
    document.addEventListener("fullscreenchange", syncFullscreen);
    window.addEventListener("texsys:window-frame", syncFullscreen);
    return () => {
      document.removeEventListener("fullscreenchange", syncFullscreen);
      window.removeEventListener("texsys:window-frame", syncFullscreen);
    };
  }, []);
  const closeShortcut = workspaceHost.setMenu
    ? desktopKeys[closeDocumentCommand.id][0]
    : fullscreen
      ? closeDocumentKeys(macKeys)
      : undefined;
  const [pluginActivityRequest, setPluginActivityRequest] = useState<{
    id: string;
    token: number;
  }>();
  const [activityRequest, setActivityRequest] = useState<{
    id: "explorer" | "search" | "scm" | "run" | "extensions";
    token: number;
    replace?: boolean;
  }>();
  const [state, setState] = useState<StudioState>();
  const titlebar = useRef<HTMLElement>(null);
  const [editorTitlebar, setEditorTitlebar] = useState<HTMLDivElement | null>(null);
  const statusBar = useStatusBarPreferences();
  const [sourceStatus] = useState(createSourceStatusStore);
  const [sourceStatusRequest, setSourceStatusRequest] = useState<{ action: SourceStatusAction }>();
  const [editorProblems, setEditorProblems] = useState({ errors: 0, warnings: 0 });
  const [openAiSettingsRequest, setOpenAiSettingsRequest] = useState(0);
  const [aiMode, setAiMode] = useState<StudioAiSettings["mode"]>();
  const projectReady = !!state;
  useEffect(() => {
    if (!projectReady) return;
    let current = true;
    const load = () =>
      void api<StudioAiSettings>("/api/ai/settings")
        .then((settings) => {
          if (current) setAiMode(settings.mode);
        })
        .catch(() => {
          if (current) setAiMode(undefined);
        });
    load();
    window.addEventListener("texsys:ai-settings-changed", load);
    return () => {
      current = false;
      window.removeEventListener("texsys:ai-settings-changed", load);
    };
  }, [projectReady]);
  const [titlebarMenuPoint, setTitlebarMenuPoint] = useState<{ x: number; y: number }>();
  const [hiddenTitlebarGroups, setHiddenTitlebarGroups] = useState(readHiddenTitlebarGroups);
  useEffect(() => {
    writeHiddenTitlebarGroups(hiddenTitlebarGroups);
  }, [hiddenTitlebarGroups]);
  const toggleTitlebarGroup = (id: TitlebarGroup) =>
    setHiddenTitlebarGroups((hidden) =>
      hidden.includes(id) ? hidden.filter((group) => group !== id) : [...hidden, id],
    );
  const showNavigation = !hiddenTitlebarGroups.includes("navigationControls");
  const showLayout = !hiddenTitlebarGroups.includes("layoutControls");
  const [commandOpen, setCommandOpen] = useState(false);
  const [commandScope, setCommandScope] = useState<SearchScope>("all");
  const [editorPickerItems, setEditorPickerItems] = useState<EditorPickerItem[]>([]);
  const [files, setFiles] = useState<ProjectFile[]>([]);
  const [recentPaths, setRecentPaths] = useState<string[]>([]);
  const [filesLoading, setFilesLoading] = useState(false),
    [filesError, setFilesError] = useState("");
  const [commandFocusRequest, setCommandFocusRequest] = useState(0);
  const commandOrigin = useRef<HTMLElement | null>(null);
  const closeCommands = useCallback(() => setCommandOpen(false), []);
  const openTitlebarMenu = (point: { x: number; y: number }) => {
    closeCommands();
    setTitlebarMenuPoint(point);
  };
  const openCommands = (scope: SearchScope = "all") => {
    setRecentPaths(state ? readRecentFiles(state.project.path) : []);
    if (!commandOpen) commandOrigin.current = document.activeElement as HTMLElement | null;
    setTitlebarMenuPoint(undefined);
    setCommandScope(scope);
    setCommandOpen(true);
    setCommandFocusRequest((previous) => previous + 1);
  };
  const [coreHistory, setCoreHistory] = useState({
    active: true,
    editorTitle: undefined as string | undefined,
    canBack: false,
    canForward: false,
    canClose: false,
    editorGroups: [] as import("./menus").EditorGroupCommand[],
    canSave: false,
    canSaveAs: false,
    canCreateFile: false,
    canSaveAll: false,
    hasUnsavedFiles: false,
    canRevert: false,
    canEditSource: false,
    canReadSource: false,
    canBrowseScene: false,
    canCommentSource: false,
    canUndo: false,
    canRedo: false,
  });
  const reportCoreHistory = useCallback(
    (next: typeof coreHistory) =>
      setCoreHistory((previous) =>
        previous.active === next.active &&
        previous.editorTitle === next.editorTitle &&
        previous.canBack === next.canBack &&
        previous.canForward === next.canForward &&
        previous.canClose === next.canClose &&
        previous.editorGroups.join() === next.editorGroups.join() &&
        previous.canSave === next.canSave &&
        previous.canSaveAs === next.canSaveAs &&
        previous.canCreateFile === next.canCreateFile &&
        previous.canSaveAll === next.canSaveAll &&
        previous.hasUnsavedFiles === next.hasUnsavedFiles &&
        previous.canRevert === next.canRevert &&
        previous.canEditSource === next.canEditSource &&
        previous.canReadSource === next.canReadSource &&
        previous.canBrowseScene === next.canBrowseScene &&
        previous.canCommentSource === next.canCommentSource &&
        previous.canUndo === next.canUndo &&
        previous.canRedo === next.canRedo
          ? previous
          : next,
      ),
    [],
  );
  const [historyStates, setHistoryStates] = useState<
    Record<
      string,
      {
        canBack: boolean;
        canForward: boolean;
        canClose?: boolean;
        canNavigateProblems?: boolean;
        problemsCount?: number;
        objectDefinition?: string;
        editorTitle?: string;
      }
    >
  >({});
  const [runCommands, setRunCommands] = useState<Record<string, readonly WorkbenchRunCommand[]>>(
    {},
  );
  const registerRunCommands = useCallback(
    (plugin: string, commands: readonly WorkbenchRunCommand[]) => {
      setRunCommands((previous) => ({ ...previous, [plugin]: commands }));
      return () =>
        setRunCommands((previous) => {
          if (previous[plugin] !== commands) return previous;
          const next = { ...previous };
          delete next[plugin];
          return next;
        });
    },
    [],
  );
  const [defaultLayout] = useState(initialLayout);
  const [workbench, setWorkbench] = useState<LayoutPreferences & { project: string }>(() =>
    emptyWorkspace
      ? { project: "", ...readLayoutPreferences("welcome", initialLayout()) }
      : { project: "", discipline: "", layouts: {} },
  );
  const { discipline: active, layouts, project } = workbench;
  const setActive = (discipline: string) =>
    setWorkbench((previous) => ({ ...previous, discipline }));
  const [taskId, setTaskId] = useState<string>();
  const [taskResult, setTaskResult] = useState<{ job: StudioJob; token: number }>();
  const [navigation, setNavigation] = useState<
    Record<string, { command: string; token: number; path?: string }>
  >({});
  const [error, setError] = useState("");
  const [toast, setToast] = useState<{ message: string; error?: boolean }>();
  const mounted = useRef(true),
    refreshing = useRef(false);
  const pollRevision = useRef("");
  const [professionalRefresh, requestProfessionalRefresh] = useState(0);
  const [notices, setNotices] = useState<StudioNotice[]>([]);
  const noticeSequence = useRef(0);
  const notify = useCallback((message: string, isError = false) => {
    setToast({ message, error: isError });
    const notice = { id: ++noticeSequence.current, message, error: isError, time: Date.now() };
    setNotices((previous) => [notice, ...previous].slice(0, 25));
  }, []);
  const disciplines = useMemo(() => plugins.filter((plugin) => plugin.Workbench), [plugins]);
  const pollState = useCallback(async () => {
    if (emptyWorkspace || refreshing.current) return;
    refreshing.current = true;
    try {
      const next = await api<StudioState & { status?: "unchanged"; poll_revision: string }>(
        `/api/state?summary=1&revision=${encodeURIComponent(pollRevision.current)}`,
      );
      if (mounted.current) {
        pollRevision.current = next.poll_revision;
        setError("");
        if (next.status === "unchanged") return;
        setState((previous) => ({ ...next, data: previous?.data ?? {} }));
        setWorkbench((previous) => {
          const project = next.project.path;
          const preferences =
            previous.project === project
              ? previous
              : { project, ...readLayoutPreferences(project, defaultLayout) };
          const enabled = disciplines.filter((plugin) =>
            next.plugins.some(({ id }) => id === plugin.manifest.id),
          );
          const discipline = enabled.some(({ manifest }) => manifest.id === preferences.discipline)
            ? preferences.discipline
            : (enabled[0]?.manifest.id ?? "");
          return discipline === preferences.discipline
            ? preferences
            : { ...preferences, discipline };
        });
      }
    } catch (error) {
      if (mounted.current) setError(error instanceof Error ? error.message : String(error));
    } finally {
      refreshing.current = false;
    }
  }, [defaultLayout, emptyWorkspace, disciplines]);
  const refresh = useCallback(async () => {
    await pollState();
    requestProfessionalRefresh((value) => value + 1);
  }, [pollState]);
  useEffect(() => {
    if (project) writeLayoutPreferences(project, { discipline: active, layouts });
    else if (emptyWorkspace) writeLayoutPreferences("welcome", { discipline: active, layouts });
  }, [project, emptyWorkspace, active, layouts]);
  useEffect(() => {
    let iconLink = document.querySelector<HTMLLinkElement>('link[rel~="icon"]');
    if (!iconLink) {
      iconLink = document.createElement("link");
      iconLink.rel = "icon";
      iconLink.type = "image/svg+xml";
      document.head.appendChild(iconLink);
    }
    iconLink.href = "/favicon.svg";
  }, []);
  useEffect(() => {
    if (emptyWorkspace) return;
    mounted.current = true;
    void pollState();
    const refreshVisible = () => {
      if (document.visibilityState !== "hidden") void pollState();
    };
    const timer = setInterval(refreshVisible, 2500);
    document.addEventListener("visibilitychange", refreshVisible);
    return () => {
      mounted.current = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", refreshVisible);
    };
  }, [emptyWorkspace, pollState]);
  useEffect(() => {
    if (!toast) return;
    const timer = setTimeout(() => setToast(undefined), 6500);
    return () => clearTimeout(timer);
  }, [toast]);
  const updateLayout = (id: string, patch: Partial<StudioLayout>) =>
    setWorkbench((previous) => ({
      ...previous,
      layouts: {
        ...previous.layouts,
        [id]: {
          ...(Object.hasOwn(previous.layouts, id) ? previous.layouts[id] : defaultLayout),
          ...patch,
        },
      },
    }));
  const layout = layouts[active] ?? defaultLayout;
  const editorTitle = emptyWorkspace
    ? welcomeEditor?.editorTitle
    : coreHistory.active
      ? coreHistory.editorTitle
      : historyStates[active]?.editorTitle;
  const workspaceName = state?.project.name ?? (emptyWorkspace ? t("欢迎") : t("打开项目中"));
  const windowTitle =
    editorTitle && editorTitle !== workspaceName
      ? `${workspaceName} — ${editorTitle}`
      : workspaceName;
  useEffect(() => {
    document.title = `${windowTitle} — Tex Studio`;
  }, [windowTitle]);
  const professionalVisible = !coreHistory.active || layout.sidebarActivity === "instances";
  const activePlugin = state?.plugins.find((plugin) => plugin.id === active)?.id;
  const professionalRevision = state?.project.revision;
  const professionalBuild = state?.project.build_revision;
  const professionalLoaded = active && state && Object.hasOwn(state.data, active);
  useEffect(() => {
    if (!activePlugin) return;
    if (!professionalVisible && professionalLoaded) return;
    const controller = new AbortController();
    let busy = false;
    const read = async () => {
      if (controller.signal.aborted || busy || document.visibilityState === "hidden") return;
      busy = true;
      try {
        const next = await api<StudioState>(
          `/api/state?plugin=${encodeURIComponent(activePlugin)}`,
          undefined,
          controller.signal,
        );
        if (controller.signal.aborted) return;
        setState((previous) =>
          previous?.project.revision === next.project.revision &&
          previous.project.build_revision === next.project.build_revision
            ? { ...previous, data: { ...previous.data, [activePlugin]: next.data[activePlugin] } }
            : previous,
        );
      } catch (error) {
        if (!controller.signal.aborted) notify(String(error), true);
      } finally {
        busy = false;
      }
    };
    void read();
    const timer = professionalVisible ? setInterval(() => void read(), 30000) : undefined;
    const visible = () => void read();
    document.addEventListener("visibilitychange", visible);
    return () => {
      controller.abort();
      clearInterval(timer);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [
    activePlugin,
    professionalRevision,
    professionalBuild,
    professionalVisible,
    professionalLoaded,
    professionalRefresh,
    notify,
  ]);
  const available = disciplines.filter((plugin) =>
    state?.plugins.some((item) => item.id === plugin.manifest.id),
  );
  const activities = useMemo(
    () =>
      plugins.flatMap(({ activity, manifest }) =>
        activity && state?.plugins.some(({ id }) => id === manifest.id)
          ? [{ ...activity, id: manifest.id }]
          : [],
      ),
    [plugins, state?.plugins],
  );
  const current = available.find((plugin) => plugin.manifest.id === active);
  const disciplineData = state?.data[active];
  const objectIndex = useMemo(
    () => current?.objectIndex?.(disciplineData),
    [current, disciplineData],
  );
  const objectDefinition = coreHistory.active ? undefined : historyStates[active]?.objectDefinition;
  const usageObjects = objectDefinition
    ? (objectIndex?.objects ?? []).filter(
        (item) => item.kind === "instance" && item.definition === objectDefinition,
      )
    : [];
  const activeRunCommands = current ? runCommands[active] : undefined;
  const running = state?.jobs.filter((job) => job.state === "running").length ?? 0;
  const revealPanel = (tab: "problems" | "output" | "tasks") =>
    updateLayout(active, {
      bottomOpen: true,
      bottomTab: tab,
      ...(layout.hiddenBottomTabs?.includes(tab) && {
        hiddenBottomTabs: layout.hiddenBottomTabs.filter((id) => id !== tab),
      }),
    });
  const loggedProjectRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (!state?.project.path) return;
    outputStore.syncPlugins(state.plugins);
    if (loggedProjectRef.current !== state.project.path) {
      loggedProjectRef.current = state.project.path;
      outputStore.append("window", `[info] ${state.project.name} (${state.project.path})`, {
        timestamp: true,
      });
      if (state.plugins.length > 0) {
        outputStore.append(
          "extension-host",
          `[info] Loaded ${state.plugins.length} extension(s): ${state.plugins.map((p) => p.name).join(", ")}`,
          { timestamp: true },
        );
      }
    }
  }, [state?.project.path, state?.project.name, state?.plugins]);
  const latestJob = state?.jobs[0];
  useEffect(() => {
    if (!latestJob?.log) return;
    const controller = new AbortController();
    api<string>(
      `/api/artifact?path=${encodeURIComponent(latestJob.log)}&format=text`,
      undefined,
      controller.signal,
    )
      .then((value) => {
        if (!controller.signal.aborted && value) {
          outputStore.replace("tasks", value);
        }
      })
      .catch(() => {});
    return () => controller.abort();
  }, [latestJob?.id, latestJob?.state, latestJob?.log]);
  const showTasks = (id?: string) => {
    setTaskId(id);
    revealPanel("tasks");
  };
  const requestNavigation = (command: string, path?: string) => {
    setNavigation((previous) => ({
      ...previous,
      [active]: { command, path, token: (previous[active]?.token ?? 0) + 1 },
    }));
  };
  const canNavigateProblems = !!historyStates[active]?.canNavigateProblems;
  const historyState = coreHistory.active
    ? coreHistory
    : (historyStates[active] ?? { canBack: false, canForward: false, canClose: false });
  const editorMenuEnabled: Record<EditorMenuCommand, boolean> = {
    "file.new": coreHistory.canCreateFile,
    "file.untitled": coreHistory.canCreateFile,
    "file.saveAs": coreHistory.canSaveAs,
    "file.saveAll": coreHistory.canSaveAll,
    "file.revert": coreHistory.canRevert,
    "editor.undo": coreHistory.canUndo,
    "editor.redo": coreHistory.canRedo,
    "editor.find": coreHistory.canReadSource,
    "editor.replace": coreHistory.canEditSource,
    "editor.gotoLine": coreHistory.canReadSource,
    "scene.fullscreen": coreHistory.canBrowseScene,
    "scene.focus": coreHistory.canBrowseScene,
    "editor.comment": coreHistory.canCommentSource,
    "editor.selectAll": coreHistory.canReadSource,
    "editor.nextMatch": coreHistory.canReadSource,
    "editor.allMatches": coreHistory.canReadSource,
    "help.shortcuts": coreHistory.canCreateFile,
  };
  const gitPicker = useGitPicker({
    api,
    open: commandOpen && commandScope === "branches",
    focus: () => openCommands("branches"),
    dirty: coreHistory.hasUnsavedFiles,
    notify,
    refresh,
  });
  const invokeCommand = (id: string) => {
    if (isGitPickerCommand(id)) {
      gitPicker.invoke(id);
      return;
    }
    if (id.startsWith("studio.editor:")) {
      editorPickerItems.find((item) => item.id === id)?.run();
      return;
    }
    if (emptyWorkspace) {
      if (!emptyWorkspaceCommands.has(id)) return;
      if (welcomeEditorCommands.has(id)) {
        welcome.current?.run(id);
        return;
      }
    }
    if (isEditorGroupCommand(id)) {
      if (coreHistory.canCreateFile) setEditorMenuRequest({ id });
      return;
    }
    if (isEditorMenuCommand(id)) {
      if (editorMenuEnabled[id]) setEditorMenuRequest({ id });
      return;
    }
    if (id.startsWith("studio.object:")) {
      requestNavigation("objects.open", id.slice("studio.object:".length));
      return;
    }
    const contribution = activities.find((item) => "studio.activity:" + item.id === id);
    if (contribution) {
      setPluginActivityRequest((previous) => ({
        id: contribution.id,
        token: (previous?.token ?? 0) + 1,
      }));
      return;
    }
    const view = current?.views?.find((item) => "studio.view:" + item.id === id);
    if (view) {
      requestNavigation(view.id);
      return;
    }
    const runCommand = activeRunCommands?.find((command) => command.id === id);
    if (runCommand) {
      if (!runCommand.disabled) runCommand.run();
      return;
    }
    switch (id) {
      case "commands.open":
        openCommands("commands");
        break;
      case "view.open":
        openCommands("views");
        break;
      case "workspace.find":
      case "workspace.replace":
        setActivityRequest((previous) => ({
          id: "search",
          token: (previous?.token ?? 0) + 1,
          replace: id === "workspace.replace",
        }));
        break;
      case "workspace.explorer":
      case "workspace.search":
      case "workspace.scm":
      case "workspace.run":
      case "workspace.extensions":
        setActivityRequest((previous) => ({
          id: id.split(".")[1] as "explorer" | "search" | "scm" | "run" | "extensions",
          token: (previous?.token ?? 0) + 1,
        }));
        break;
      case "files.search":
        if (emptyWorkspace) welcome.current?.run("file.open");
        else openCommands("files");
        break;
      case "file.open":
        if (!workspaceHost.openProjectFile) openCommands("files");
        else
          void workspaceHost
            .openProjectFile()
            .then((path) => {
              if (path) setFileRequest((previous) => ({ path, token: (previous?.token ?? 0) + 1 }));
            })
            .catch((error) => notify(localizeError(String(error)), true));
        break;
      case "file.recent":
        openCommands("recent");
        break;
      case "file.newWindow":
        void getStudioHost()
          .workspace.newWindow()
          .catch((error) => notify(localizeError(String(error)), true));
        break;
      case "file.closeWindow":
      case "file.closeProject": {
        const close =
          id === "file.closeWindow" ? workspaceHost.closeWindow : workspaceHost.closeProject;
        void close?.().catch((error) => notify(localizeError(String(error)), true));
        break;
      }
      case "file.openProject":
        void getStudioHost()
          .workspace.openProject()
          .catch((error) => notify(localizeError(String(error)), true));
        break;
      case "file.autoSave":
        updateUserPreferences({ autoSave: !autoSave });
        break;
      case "file.confirmUnload":
        updateUserPreferences({ confirmBeforeUnload: !confirmBeforeUnload });
        break;
      case "project.overview":
        if (!current)
          setActivityRequest((previous) => ({ id: "explorer", token: (previous?.token ?? 0) + 1 }));
        else requestNavigation("overview");
        break;
      case "document.save":
        if (coreHistory.canSave) setSaveRequest((request) => request + 1);
        break;
      case closeDocumentCommand.id:
        if (coreHistory.active && coreHistory.canClose) {
          setCloseRequest((request) => request + 1);
        } else if (!coreHistory.active && historyState.canClose) {
          requestNavigation("document.close");
        }
        break;
      case "view.sidebar":
        updateLayout(active, { sidebarOpen: !layout.sidebarOpen });
        break;
      case "view.bottom":
        updateLayout(active, { bottomOpen: !layout.bottomOpen });
        break;
      case "view.statusbar":
        statusBar.setVisible(!statusBar.visible);
        break;
      case "view.agent": {
        const nextOpen = !layout.inspectorOpen;
        updateLayout(active, { inspectorOpen: nextOpen });
        if (nextOpen)
          requestAnimationFrame(() =>
            document.querySelector<HTMLTextAreaElement>(":not([hidden]) .ag-input")?.focus(),
          );
        break;
      }
      case "agent.newSession": {
        updateLayout(active, { inspectorOpen: true });
        requestAnimationFrame(() =>
          window.dispatchEvent(new CustomEvent("texsys:agent-new-session")),
        );
        break;
      }
      case "view.panelPosition":
        openCommands("panel");
        break;
      case "panel.bottom":
      case "panel.left":
      case "panel.right":
        updateLayout(active, {
          panelPosition: id === "panel.bottom" ? "bottom" : id === "panel.left" ? "left" : "right",
          bottomOpen: true,
        });
        break;
      case "studio.reveal:problems":
        revealPanel("problems");
        break;
      case "studio.reveal:terminal":
        updateLayout(active, {
          bottomOpen: true,
          bottomTab: "terminal",
        });
        break;
      case "view.screenReader":
        updateUserPreferences({ editorScreenReader: !editorScreenReader });
        break;
      case "view.wordWrap":
        if (coreHistory.canReadSource)
          updateUserPreferences({ editorWordWrap: editorWordWrap === "off" ? "on" : "off" });
        break;
      case "view.fullscreen":
        void (
          workspaceHost.toggleFullscreen?.() ??
          (document.fullscreenElement
            ? document.exitFullscreen()
            : document.documentElement.requestFullscreen())
        ).catch((error) => notify(String(error), true));
        break;
      case "view.toggleMaximize":
        updateLayout(active, {
          bottomOpen: true,
          bottomMaximized: !layout.bottomMaximized,
        });
        break;
      case "view.terminal":
        if (layout.bottomOpen && layout.bottomTab === "terminal") {
          updateLayout(active, { bottomOpen: false });
        } else {
          updateLayout(active, { bottomOpen: true, bottomTab: "terminal" });
        }
        break;
      case "view.problems":
        if (layout.bottomOpen && layout.bottomTab === "problems") {
          updateLayout(active, { bottomOpen: false });
        } else {
          revealPanel("problems");
        }
        break;
      case "view.output":
        if (layout.bottomOpen && layout.bottomTab === "output") {
          updateLayout(active, { bottomOpen: false });
        } else {
          revealPanel("output");
        }
        break;
      case "objects.search":
        if (objectIndex?.objects.length) openCommands("objects");
        break;
      case "objects.definition":
        if (objectDefinition) requestNavigation(id, objectDefinition);
        break;
      case "objects.references":
        if (usageObjects.length) openCommands("references");
        break;
      case "navigation.nextIssue":
      case "navigation.previousIssue":
        if (canNavigateProblems) requestNavigation(id);
        break;
      case "navigation.back":
        if (historyState.canBack) requestNavigation(id);
        break;
      case "navigation.forward":
        if (historyState.canForward) requestNavigation(id);
        break;
      case "terminal.new":
        updateLayout(active, { bottomOpen: true, bottomTab: "terminal" });
        window.dispatchEvent(new CustomEvent("texsys:terminal:new"));
        break;
      case "terminal.split":
        updateLayout(active, { bottomOpen: true, bottomTab: "terminal" });
        window.dispatchEvent(new CustomEvent("texsys:terminal:split"));
        break;
      case "terminal.focus":
      case "terminal.clear":
        updateLayout(active, { bottomOpen: true, bottomTab: "terminal" });
        window.dispatchEvent(new Event("texsys:" + id.replace(".", ":")));
        break;
      case "terminal.terminate":
        window.dispatchEvent(new Event("texsys:terminal:terminate"));
        break;
      case "terminal.runActiveFile":
      case "terminal.runSelectedText":
        updateLayout(active, { bottomOpen: true, bottomTab: "terminal" });
        window.dispatchEvent(new Event(`texsys:${id.replace(".", ":")}`));
        break;
      case "tasks.show":
        showTasks();
        break;
      case "tasks.build":
      case "tasks.watchBuild":
        updateLayout(active, { bottomOpen: true, bottomTab: "terminal" });
        window.dispatchEvent(
          new CustomEvent("texsys:terminal:runCommand", {
            detail: {
              command: id === "tasks.watchBuild" ? "texsys build --watch" : "texsys build",
            },
          }),
        );
        break;
      case "tasks.terminate":
        if (state) {
          const runningJob = state.jobs.find((j) => j.state === "running");
          if (runningJob) {
            void api(`/api/jobs/${runningJob.id}/cancel`, {})
              .then(() => refresh())
              .then(() => notify(t("任务已取消")))
              .catch((err) => notify(String(err), true));
          }
        }
        break;
      case "settings.open":
        setSettingsRequest((req) => req + 1);
        break;
      case "help.capabilities":
        requestNavigation("capabilities");
        break;
    }
  };
  const localizedMenus = useMemo(() => {
    const editKeys = sourceEditKeys(macKeys);
    return studioMenus.map((group) => ({
      ...group,
      label: t(group.label),
      items: (group.id === "run"
        ? [...(activeRunCommands ?? []), ...group.items]
        : group.id === "file"
          ? group.items.flatMap((item) =>
              item.id === "file.open"
                ? [item, { id: "file.openProject", label: "打开文件夹…", icon: "folder" }]
                : [item],
            )
          : emptyWorkspace && group.id === "help"
            ? [{ id: "help.welcome", label: "显示欢迎页", icon: "sparkles" }, ...group.items]
            : group.items
      ).map((item) => ({
        ...item,
        label: t(item.label),
        keys: isSourceEditCommand(item.id) ? editKeys[item.id] : item.keys,
      })),
    }));
  }, [locale, activeRunCommands, emptyWorkspace]);
  const menuItems = localizedMenus.flatMap((group) =>
    group.items.map((item) => ({
      ...item,
      group: group.label,
      keys:
        item.id === closeDocumentCommand.id
          ? closeShortcut
          : (desktopKeys[item.id]?.[0] ??
            localKeys[item.id] ??
            (item.id === "agent.newSession" ? newAgentSessionKeys(macKeys) : item.keys)),
      disabled:
        (emptyWorkspace
          ? !emptyWorkspaceCommands.has(item.id)
          : !state && !["file.newWindow", "file.openProject"].includes(item.id)) ||
        (!emptyWorkspace && isEditorMenuCommand(item.id) && !editorMenuEnabled[item.id]) ||
        (isEditorGroupCommand(item.id) &&
          !(emptyWorkspace ? welcomeEditor?.editorGroups : coreHistory.editorGroups)?.includes(
            item.id,
          )) ||
        (item.id === "file.closeProject" && (!workspaceHost.closeProject || emptyWorkspace)) ||
        (item.id === "file.closeWindow" && !workspaceHost.closeWindow) ||
        (emptyWorkspace && item.id === "file.saveAll" && !welcomeEditor?.canSaveAll) ||
        !!activeRunCommands?.find((command) => command.id === item.id)?.disabled ||
        (item.id === "view.fullscreen" &&
          !workspaceHost.toggleFullscreen &&
          !document.fullscreenEnabled) ||
        (item.id === "view.wordWrap" && !coreHistory.canReadSource) ||
        (item.id === "objects.search" && !objectIndex?.objects.length) ||
        (item.id === "objects.definition" && !objectDefinition) ||
        (item.id === "objects.references" && !usageObjects.length) ||
        ((item.id === "navigation.nextIssue" || item.id === "navigation.previousIssue") &&
          !canNavigateProblems) ||
        (item.id === "document.save" &&
          !(emptyWorkspace ? welcomeEditor?.canSave : coreHistory.canSave)) ||
        (item.id === "file.saveAs" && emptyWorkspace && !welcomeEditor?.canSaveAs) ||
        (item.id === closeDocumentCommand.id &&
          !(emptyWorkspace ? welcomeEditor?.canClose : historyState.canClose)) ||
        (item.id === "navigation.back" && !historyState.canBack) ||
        (item.id === "navigation.forward" && !historyState.canForward) ||
        (item.id === "help.capabilities" && !current) ||
        (item.id === "tasks.terminate" && running === 0),
      checked:
        item.id === "file.autoSave"
          ? autoSave
          : item.id === "file.confirmUnload"
            ? confirmBeforeUnload
            : item.id === "view.sidebar"
              ? layout.sidebarOpen
              : item.id === "view.statusbar"
                ? statusBar.visible
                : item.id === "view.bottom"
                  ? layout.bottomOpen
                  : item.id === "view.toggleMaximize"
                    ? layout.bottomMaximized
                    : item.id === "view.terminal"
                      ? layout.bottomOpen && layout.bottomTab === "terminal"
                      : item.id === "view.problems"
                        ? layout.bottomOpen && layout.bottomTab === "problems"
                        : item.id === "view.output"
                          ? layout.bottomOpen && layout.bottomTab === "output"
                          : item.id === "view.agent"
                            ? layout.inspectorOpen
                            : item.id === "view.screenReader"
                              ? editorScreenReader
                              : item.id === "view.wordWrap"
                                ? editorWordWrap !== "off"
                                : item.id === "view.fullscreen"
                                  ? fullscreen
                                  : undefined,
    })),
  );
  const nativeMenu = workspaceHost.setMenu
    ? JSON.stringify({
        locale,
        bindings: [
          ...menuItems
            .filter((item) => !item.disabled)
            .flatMap((item) => (desktopKeys[item.id] ?? []).map((keys) => ({ id: item.id, keys }))),
          ...sourceChords,
        ],
        groups: localizedMenus.map((group) => ({
          label: group.label,
          items: menuItems
            .filter((item) => item.group === group.label && !item.searchOnly)
            .map((item) => ({
              id: item.id,
              label: item.label,
              enabled: !item.disabled,
              checked: item.checked,
              separator: item.separator,
              keys:
                desktopKeys[item.id]?.[0] ?? (isSourceEditCommand(item.id) ? item.keys : undefined),
            })),
        })),
      })
    : "";
  useEffect(() => {
    if (nativeMenu)
      void workspaceHost
        .setMenu?.(JSON.parse(nativeMenu))
        .catch((error) => notify(String(error), true));
  }, [nativeMenu, workspaceHost, notify]);
  const workspaceDirty = !!(emptyWorkspace ? welcomeEditor?.dirty : coreHistory.hasUnsavedFiles);
  useEffect(() => {
    void workspaceHost.setDirty?.(workspaceDirty);
  }, [workspaceHost, workspaceDirty]);
  useEffect(() => {
    const run = (event: Event) => {
      const { id, shortcut } = (event as CustomEvent<{ id: string; shortcut?: boolean }>).detail;
      if (shortcut) {
        if (document.activeElement?.closest('[aria-modal="true"]')) return;
        if (id === "editors.split" && macKeys && document.activeElement?.closest(".xterm")) {
          invokeCommand("terminal.split");
          return;
        }
        if (commandOpen && !["commands.open", "files.search", "view.open"].includes(id)) return;
        if (sourceChords.some((binding) => binding.id === id)) {
          runSourceChord(id);
          return;
        }
      }
      if (menuItems.some((item) => item.id === id && !item.disabled)) invokeCommand(id);
    };
    window.addEventListener("texsys:desktop-command", run);
    return () => window.removeEventListener("texsys:desktop-command", run);
  });
  const showEditorPicker = (items: EditorPickerItem[]) => {
    setEditorPickerItems(items);
    openCommands("editors");
  };
  const emptyEditorItems = ["file.untitled", "file.open", "file.newWindow"].flatMap((id) => {
    const command = menuItems.find((item) => item.id === id);
    if (!command) return [];
    return [
      {
        id,
        label: command.label,
        icon: command.icon,
        separator: id === "file.newWindow",
        shortcut: command.keys,
        run: command.disabled ? undefined : () => invokeCommand(id),
      },
    ];
  });
  useEffect(() => {
    const closeHandler = (event: KeyboardEvent) => {
      if (
        workspaceHost.setMenu ||
        document.fullscreenElement !== document.documentElement ||
        !isCloseDocumentShortcut(event, macKeys)
      )
        return;
      event.preventDefault();
      event.stopPropagation();
      if (event.repeat || event.isComposing || event.keyCode === 229 || commandOpen) return;
      if (event.target instanceof Element && event.target.closest('[aria-modal="true"]')) return;
      invokeCommand(closeDocumentCommand.id);
    };
    // Monaco handles key events in the editor before they bubble to the workbench.
    window.addEventListener("keydown", closeHandler, true);
    return () => window.removeEventListener("keydown", closeHandler, true);
  }, [workspaceHost, emptyWorkspace, historyState.canClose, commandOpen]);
  useEffect(() => {
    const newAgentHandler = (event: KeyboardEvent) => {
      const primaryShortcut = isNewAgentSessionShortcut(event, macKeys);
      if (!primaryShortcut && !isAgentSelectionFallbackShortcut(event, macKeys)) return;
      if (event.repeat || event.isComposing || event.keyCode === 229) return;
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('[aria-modal="true"]') || (!macKeys && target?.closest(".xterm"))) return;
      if (addAgentSelectionAt(target)) {
        event.preventDefault();
        event.stopPropagation();
        return;
      }
      if (!primaryShortcut) return;
      event.preventDefault();
      event.stopPropagation();
      setCommandOpen(false);
      invokeCommand("agent.newSession");
    };
    window.addEventListener("keydown", newAgentHandler, true);
    return () => window.removeEventListener("keydown", newAgentHandler, true);
  }, [emptyWorkspace, active, layout.inspectorOpen]);
  useEffect(() => {
    const handleLocalShortcut = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229 || commandOpen)
        return;
      if (!event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
      if (event.target instanceof Element && event.target.closest('.xterm,[aria-modal="true"]'))
        return;
      const id =
        event.code === "KeyG" ? "editor.gotoLine" : event.code === "KeyQ" ? "view.open" : null;
      if (!id || !menuItems.some((item) => item.id === id && !item.disabled)) return;
      event.preventDefault();
      event.stopPropagation();
      if (!event.repeat) invokeCommand(id);
    };
    window.addEventListener("keydown", handleLocalShortcut, true);
    return () => window.removeEventListener("keydown", handleLocalShortcut, true);
  });
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest('[aria-modal="true"]')) return;
      if (workspaceHost.setMenu) return;
      if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === "p") {
        event.preventDefault();
        openCommands("commands");
        return;
      }
      if ((event.metaKey || event.ctrlKey) && !event.shiftKey && event.key.toLowerCase() === "p") {
        event.preventDefault();
        if (emptyWorkspace) invokeCommand("file.open");
        else openCommands("files");
        return;
      }
      if (
        emptyWorkspace &&
        (event.metaKey || event.ctrlKey) &&
        event.shiftKey &&
        event.key.toLowerCase() === "f"
      ) {
        event.preventDefault();
        invokeCommand("workspace.search");
        return;
      }
      if (emptyWorkspace) {
        const shellShortcut =
          ((event.metaKey || event.ctrlKey) && event.key === "\\") ||
          (event.ctrlKey && event.key === "`") ||
          ((macKeys ? event.metaKey : event.ctrlKey) &&
            event.shiftKey &&
            event.key.toLowerCase() === "m") ||
          ((macKeys ? event.metaKey && event.altKey : event.ctrlKey && event.altKey) &&
            event.key.toLowerCase() === "j");
        if (!shellShortcut) return;
      }
      if (
        (macKeys
          ? event.metaKey && event.altKey && !event.ctrlKey
          : event.ctrlKey && event.altKey && !event.metaKey) &&
        !event.shiftKey &&
        event.code === "KeyB"
      ) {
        event.preventDefault();
        invokeCommand("view.agent");
        return;
      }
      if (
        !commandOpen &&
        canNavigateProblems &&
        event.key === "F8" &&
        !event.metaKey &&
        !event.ctrlKey &&
        !event.altKey
      ) {
        event.preventDefault();
        invokeCommand(event.shiftKey ? "navigation.previousIssue" : "navigation.nextIssue");
        return;
      }
      if (
        commandOpen ||
        (event.target as HTMLElement).matches("input,textarea,select,[contenteditable=true]")
      )
        return;
      if ((event.metaKey || event.ctrlKey) && event.key === "\\") {
        event.preventDefault();
        invokeCommand("view.sidebar");
        return;
      }
      if (event.ctrlKey && event.shiftKey && event.key === "`") {
        event.preventDefault();
        invokeCommand("terminal.new");
        return;
      }
      if (event.ctrlKey && !event.shiftKey && event.key === "`") {
        event.preventDefault();
        invokeCommand("view.terminal");
        return;
      }
      if (
        (macKeys ? event.metaKey : event.ctrlKey) &&
        event.shiftKey &&
        event.key.toLowerCase() === "m"
      ) {
        event.preventDefault();
        invokeCommand("view.problems");
        return;
      }
      if ((event.metaKey || event.ctrlKey) && event.shiftKey && event.key.toLowerCase() === "b") {
        event.preventDefault();
        invokeCommand("tasks.build");
        return;
      }
      if (
        (macKeys ? event.metaKey && event.altKey : event.ctrlKey && event.altKey) &&
        event.key.toLowerCase() === "j"
      ) {
        event.preventDefault();
        invokeCommand("view.toggleMaximize");
        return;
      }
      if (
        (event.altKey && event.key === "ArrowLeft") ||
        ((event.metaKey || event.ctrlKey) && event.key === "[")
      ) {
        event.preventDefault();
        invokeCommand("navigation.back");
      }
      if (
        (event.altKey && event.key === "ArrowRight") ||
        ((event.metaKey || event.ctrlKey) && event.key === "]")
      ) {
        event.preventDefault();
        invokeCommand("navigation.forward");
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [
    emptyWorkspace,
    active,
    layout.sidebarOpen,
    layout.bottomOpen,
    layout.bottomTab,
    layout.bottomMaximized,
    historyState.canBack,
    historyState.canForward,
    canNavigateProblems,
    commandOpen,
  ]);
  useEffect(() => {
    if (emptyWorkspace || !commandOpen || !["all", "files", "recent"].includes(commandScope))
      return;
    let current = true;
    setFilesLoading(true);
    setFilesError("");
    void api<{ files: ProjectFile[] }>("/api/files?compact=1")
      .then((data) => {
        if (current) {
          setFiles(data.files);
        }
      })
      .catch((error) => {
        if (current) setFilesError(String(error));
      })
      .finally(() => {
        if (current) setFilesLoading(false);
      });
    return () => {
      current = false;
    };
  }, [emptyWorkspace, commandOpen, commandFocusRequest, commandScope]);
  const openFile = (file: ProjectFile, location?: FileLocation) => {
    setFileRequest((previous) => ({
      path: file.path,
      location,
      token: (previous?.token ?? 0) + 1,
    }));
  };
  const branch = state?.project.branch;
  const branchLabel =
    branch?.kind === "branch" && branch.name
      ? branch.name
      : branch?.kind === "detached"
        ? t("游离 {0}", { "0": branch.name })
        : branch?.kind === "unversioned"
          ? t("无版本库")
          : t("分支不可用");
  const dedicatedPickerItems = commandScope === "branches" ? gitPicker.items : editorPickerItems;
  const showStatusBar = statusBar.visible;
  return (
    <div className={`studio-app${showStatusBar ? " has-statusbar" : ""}`}>
      <header
        ref={titlebar}
        className={`studio-titlebar ${chrome.nativeMenu ? "has-native-menu" : "has-app-menu"} window-controls-${chrome.windowControls}`}
        aria-label={t("窗口标题栏")}
        tabIndex={-1}
        onContextMenu={(event) => {
          if (event.target instanceof HTMLInputElement) return;
          event.preventDefault();
          openTitlebarMenu({ x: event.clientX, y: event.clientY });
        }}
        onKeyDown={(event) => {
          if (event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
          if (event.target instanceof HTMLInputElement) return;
          event.preventDefault();
          const { left, bottom } = (event.target as HTMLElement).getBoundingClientRect();
          openTitlebarMenu({ x: left, y: bottom });
        }}
      >
        <div className="titlebar-leading">
          {chrome.windowControls === "left" && (
            <div className="window-controls-reserve" aria-hidden="true" />
          )}
          {!chrome.nativeMenu && (
            <ApplicationMenuBar
              groups={localizedMenus}
              commands={menuItems}
              invoke={invokeCommand}
              onOpen={() => {
                closeCommands();
              }}
              dismiss={commandOpen || !!titlebarMenuPoint}
            />
          )}
          {showNavigation && (
            <div className="titlebar-controls">
              {showNavigation && (
                <div className="titlebar-navigation" role="group" aria-label={t("导航控件")}>
                  <ToolbarButton
                    aria-label={t("后退")}
                    tooltip={t("后退")}
                    shortcut={desktopKeys["navigation.back"][0]}
                    disabled={!historyState.canBack}
                    onClick={() => requestNavigation("navigation.back")}
                  >
                    <Icon name="back" size={18} />
                  </ToolbarButton>
                  <ToolbarButton
                    aria-label={t("前进")}
                    tooltip={t("前进")}
                    shortcut={desktopKeys["navigation.forward"][0]}
                    disabled={!historyState.canForward}
                    onClick={() => requestNavigation("navigation.forward")}
                  >
                    <Icon name="forward" size={18} />
                  </ToolbarButton>
                </div>
              )}
            </div>
          )}
        </div>
        <CommandCenter
          project={windowTitle}
          showTrigger={!hiddenTitlebarGroups.includes("commandCenter")}
          disabled={!state && !emptyWorkspace}
          open={commandOpen}
          focusRequest={commandFocusRequest}
          returnFocus={commandOrigin}
          commands={menuItems.filter((item) => item.id !== "commands.open")}
          pickerTruncated={
            (commandScope === "objects" || commandScope === "references") &&
            !!objectIndex?.truncated
          }
          pickerCommands={
            commandScope === "branches" || commandScope === "editors"
              ? dedicatedPickerItems
              : commandScope === "panel"
                ? Object.entries(panelPositions).map(([position, label]) => ({
                    id: "panel." + position,
                    label: t(label),
                    group: t("面板位置"),
                    checked: (layout.panelPosition ?? "bottom") === position,
                  }))
                : commandScope === "objects" || commandScope === "references"
                  ? (commandScope === "references"
                      ? usageObjects
                      : (objectIndex?.objects ?? [])
                    ).map((item) => ({
                      ...item,
                      id: "studio.object:" + item.id,
                      group: t(item.kind === "instance" ? "实例" : "定义"),
                    }))
                  : [
                      ...menuItems
                        .filter((item) =>
                          [
                            "workspace.explorer",
                            "workspace.search",
                            "workspace.scm",
                            "view.agent",
                            "view.problems",
                            "view.terminal",
                            "tasks.show",
                          ].includes(item.id),
                        )
                        .map((item) => ({
                          ...item,
                          id:
                            item.id === "view.problems"
                              ? "studio.reveal:problems"
                              : item.id === "view.terminal"
                                ? "studio.reveal:terminal"
                                : item.id,
                          searchOnly: false,
                          checked: undefined,
                        })),
                      ...activities.map((item) => ({
                        id: "studio.activity:" + item.id,
                        label: t(item.label),
                        group: t("视图"),
                      })),
                      ...(current?.views ?? []).map((item) => ({
                        ...item,
                        id: "studio.view:" + item.id,
                        label: t(item.label),
                        group: t(current?.manifest.discipline) ?? t("视图"),
                      })),
                    ]
          }
          pickerStatus={commandScope === "branches" ? gitPicker.status : undefined}
          pickerInput={commandScope === "branches" ? gitPicker.input : undefined}
          onOpen={() => openCommands("all")}
          onClose={closeCommands}
          invoke={invokeCommand}
          shortcut={[macKeys ? "⌘" : "Ctrl", "P"]}
          scope={commandScope}
          onScopeChange={setCommandScope}
          files={files}
          recentPaths={recentPaths}
          filesLoading={filesLoading}
          filesError={filesError}
          onFile={openFile}
        />
        <div className="titlebar-trailing">
          {showLayout && (
            <div className="titlebar-layout" role="group" aria-label={t("布局控件")}>
              <ToolbarButton
                aria-label={t("切换资源面板")}
                tooltip={t("显示/隐藏资源面板")}
                shortcut={desktopKeys["view.sidebar"][0]}
                aria-pressed={layout.sidebarOpen}
                onClick={() => invokeCommand("view.sidebar")}
              >
                <Icon
                  name={layout.sidebarPosition === "right" ? "inspector" : "sidebar"}
                  size={18}
                  expanded={layout.sidebarOpen}
                />
              </ToolbarButton>
              <ToolbarButton
                aria-label={t("切换底部面板")}
                tooltip={t("显示/隐藏底部面板")}
                shortcut={desktopKeys["view.bottom"][0]}
                aria-pressed={layout.bottomOpen}
                onClick={() => invokeCommand("view.bottom")}
              >
                <Icon name="bottom-panel" size={18} expanded={layout.bottomOpen} />
              </ToolbarButton>
              <ToolbarButton
                aria-label={t("切换智能体面板")}
                tooltip={t("显示/隐藏智能体面板")}
                shortcut={desktopKeys["view.agent"][0]}
                aria-pressed={layout.inspectorOpen}
                onClick={() => invokeCommand("view.agent")}
              >
                <Icon
                  name={layout.sidebarPosition === "right" ? "sidebar" : "inspector"}
                  size={18}
                  expanded={layout.inspectorOpen}
                />
              </ToolbarButton>
            </div>
          )}
          <div ref={setEditorTitlebar} className="titlebar-editor-actions" />
          <ToolbarButton
            className="settings-trigger"
            aria-label={t("设置")}
            tooltip={t("设置")}
            disabled={!state && !emptyWorkspace}
            onClick={() => {
              closeCommands();
              invokeCommand("settings.open");
            }}
          >
            <Icon name="settings" size={18} />
          </ToolbarButton>
          {chrome.windowControls === "right" && (
            <div className="window-caption-reserve" aria-hidden="true" />
          )}
        </div>
      </header>
      {titlebarMenuPoint && (
        <NavigatorMenu
          label={t("配置标题栏")}
          point={titlebarMenuPoint}
          onDismiss={() => {
            setTitlebarMenuPoint(undefined);
            if (document.activeElement === document.body) titlebar.current?.focus();
          }}
          items={titlebarGroups.map(({ id, label }) => ({
            label: t(label),
            checked: !hiddenTitlebarGroups.includes(id),
            checkbox: true,
            run: () => toggleTitlebarGroup(id),
          }))}
        />
      )}
      <main className="studio-workspace">
        <EditorTitlebarActions.Provider value={editorTitlebar}>
          {error && (
            <div className="connection-error" role="alert">
              {t("项目连接异常：")}
              {error}
              <button onClick={() => void refresh()}>{t("重试")}</button>
            </div>
          )}
          {emptyWorkspace ? (
            <WelcomeWorkspace
              ref={welcome}
              layout={layout}
              changeLayout={(patch) => updateLayout(active, patch)}
              openProject={() => invokeCommand("file.openProject")}
              api={api}
              titlebarSettings={{
                hidden: hiddenTitlebarGroups,
                toggle: toggleTitlebarGroup,
                reset: () => setHiddenTitlebarGroups([]),
              }}
              emptyEditorItems={emptyEditorItems}
              activityRequest={activityRequest}
              notify={notify}
              onEditorState={setWelcomeEditor}
              showEditorPicker={showEditorPicker}
              onOpenCommandPalette={() => openCommands("commands")}
            />
          ) : !state ? (
            <Empty title={t("正在打开工作空间")}>{t("读取项目、专业和运行记录。")}</Empty>
          ) : (
            <CoreWorkspaceProvider
              activities={activities}
              pluginActivityRequest={pluginActivityRequest}
              state={state}
              api={api}
              refresh={refresh}
              notify={notify}
              changeLayout={(patch) => updateLayout(active, patch)}
              layout={layout}
              fileRequest={fileRequest}
              activityRequest={activityRequest}
              settingsRequest={settingsRequest}
              titlebarSettings={{
                hidden: hiddenTitlebarGroups,
                toggle: toggleTitlebarGroup,
                reset: () => setHiddenTitlebarGroups([]),
              }}
              closeRequest={closeRequest}
              saveRequest={saveRequest}
              editorMenuRequest={editorMenuRequest}
              shortcutCommands={menuItems.filter((item) => item.keys?.length)}
              closeShortcut={closeShortcut}
              navigationRequest={navigation[active]}
              onNavigationState={reportCoreHistory}
              onSourceStatus={sourceStatus.set}
              sourceStatusRequest={sourceStatusRequest}
              onSourceProblems={setEditorProblems}
              openAiSettingsRequest={openAiSettingsRequest}
              hasDomain={available.length > 0}
              emptyEditorItems={emptyEditorItems}
              showEditorPicker={showEditorPicker}
              onOpenCommandPalette={() => openCommands("commands")}
            >
              {available.length === 0 ? (
                <WorkbenchSurface
                  layout={layout}
                  change={(patch) => updateLayout(active, patch)}
                  bottom={
                    <WorkbenchBottomPanel
                      layout={layout}
                      changeLayout={(patch) => updateLayout(active, patch)}
                      taskPanel={
                        <TaskPanel
                          state={state}
                          refresh={refresh}
                          notify={notify}
                          openResult={() => {}}
                        />
                      }
                      key={state.project.path}
                      dirty={state.project.branch?.kind === "branch"}
                      notify={notify}
                    />
                  }
                />
              ) : (
                available.map((plugin) => {
                  const Workbench = plugin.Workbench,
                    id = plugin.manifest.id;
                  if (!Workbench) return null;
                  return (
                    <div key={id} hidden={id !== active} className="professional-workbench">
                      <EditorTitlebarActions.Provider value={id === active ? editorTitlebar : null}>
                        <WorkbenchBoundary
                          fallback={
                            <WorkbenchSurface
                              layout={layouts[id] ?? defaultLayout}
                              change={(patch) => updateLayout(id, patch)}
                            >
                              <Empty title={t("专业预览暂时无法显示")}>
                                {t("请检查项目输入和插件诊断。")}
                              </Empty>
                            </WorkbenchSurface>
                          }
                        >
                          <Workbench
                            state={state}
                            data={state.data[id]}
                            refresh={refresh}
                            api={api}
                            notify={notify}
                            layout={layouts[id] ?? defaultLayout}
                            changeLayout={(patch) => updateLayout(id, patch)}
                            showTasks={(jobId) => {
                              setTaskId(jobId);
                              updateLayout(id, { bottomOpen: true, bottomTab: "tasks" });
                            }}
                            taskResult={taskResult}
                            registerRunCommands={registerRunCommands}
                            navigationRequest={navigation[id]}
                            onNavigationState={(next) =>
                              setHistoryStates((previous) =>
                                previous[id]?.canBack === next.canBack &&
                                previous[id]?.canForward === next.canForward &&
                                previous[id]?.canClose === next.canClose &&
                                previous[id]?.canNavigateProblems === next.canNavigateProblems &&
                                previous[id]?.problemsCount === next.problemsCount &&
                                previous[id]?.objectDefinition === next.objectDefinition &&
                                previous[id]?.editorTitle === next.editorTitle
                                  ? previous
                                  : { ...previous, [id]: next },
                              )
                            }
                            taskPanel={
                              <TaskPanel
                                state={state}
                                refresh={refresh}
                                notify={notify}
                                initialJob={taskId}
                                openResult={(job) => {
                                  setActive(job.plugin);
                                  setTaskResult((previous) => ({
                                    job,
                                    token: (previous?.token ?? 0) + 1,
                                  }));
                                  updateLayout(job.plugin, { bottomOpen: false });
                                }}
                              />
                            }
                          />
                        </WorkbenchBoundary>
                      </EditorTitlebarActions.Provider>
                    </div>
                  );
                })
              )}
            </CoreWorkspaceProvider>
          )}
        </EditorTitlebarActions.Provider>
      </main>
      {showStatusBar && (
        <StatusBar
          preferences={statusBar}
          hasWorkspace={!!state?.project}
          branch={
            state && {
              label: branchLabel,
              description:
                branch?.kind === "branch"
                  ? t("项目 Git 分支：{0}", { "0": branch.name })
                  : branchLabel,
              canOpen: branch?.kind === "branch" || branch?.kind === "detached",
            }
          }
          disconnected={!!error}
          editorProblems={editorProblems}
          screenReader={editorScreenReader}
          onToggleScreenReader={() => invokeCommand("view.screenReader")}
          terminalVisible={layout.bottomOpen && layout.bottomTab === "terminal"}
          engineeringProblems={current ? historyStates[active]?.problemsCount : undefined}
          notices={notices}
          onClearNotices={() => {
            setNotices([]);
            setToast(undefined);
          }}
          aiMode={aiMode}
          onOpenAi={() => setOpenAiSettingsRequest((request) => request + 1)}
          onReconnect={() => void refresh()}
          onSourceAction={(action) => setSourceStatusRequest({ action })}
          jobs={state?.jobs.length ?? 0}
          running={running}
          sourceStore={sourceStatus}
          onBranch={gitPicker.start}
          onProblems={() => revealPanel("problems")}
          onTasks={() => showTasks()}
          onGoToLine={() => invokeCommand("editor.gotoLine")}
          onHide={() => {
            statusBar.setVisible(false);
            titlebar.current?.focus();
          }}
        />
      )}
      <AnimatedPresence show={!!toast}>
        <div className={`studio-toast ${toast?.error ? "error" : ""}`} role="status">
          <Icon name={toast?.error ? "info" : "check"} />
          {toast?.message}
          <button
            className="icon-button"
            aria-label={t("关闭提示")}
            onClick={() => setToast(undefined)}
          >
            <Icon name="close" size={14} />
          </button>
        </div>
      </AnimatedPresence>
    </div>
  );
}

export function startStudio(plugins: WorkbenchPlugin[], chrome: StudioChrome, host: StudioHost) {
  const seen = new Set<string>();
  for (const plugin of plugins) {
    if (plugin.manifest.api_version !== 1 || seen.has(plugin.manifest.id))
      throw new Error("Incompatible or duplicate Studio frontend contribution.");
    seen.add(plugin.manifest.id);
  }
  setStudioHost(host);
  const emptyWorkspace = getStudioHost().workspace.initialKind() === "empty";
  createRoot(document.getElementById("root")!).render(
    <Studio plugins={plugins} chrome={chrome} emptyWorkspace={emptyWorkspace} />,
  );
}
