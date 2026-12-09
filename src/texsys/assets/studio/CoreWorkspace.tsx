import { AGENT_CONTEXT_ADD, type AgentContextReference } from "./agent-context";
import { t } from "./i18n";
import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { ActivityBar, WorkbenchLayout } from "./atomstudio/Layout";
import { getStudioHost } from "./studio-host";
import { WorkbenchBoundary } from "./WorkbenchBoundary";
import { AgentPanel } from "./AgentPanel";
import { OutlineView } from "./OutlineView";
import {
  SidePane,
  SidePaneContainer,
  SideWelcomeGuide,
  type SidePaneDescriptor,
} from "./SidePaneView";
import { TimelineView } from "./TimelineView";
import { Empty, Icon } from "./ui";
import type {
  FilePreview,
  RegisteredActivity,
  StudioLayout,
  StudioState,
  TextFormat,
  TextFormatChange,
  WorkbenchProps,
} from "./sdk";
import {
  gitPathInProject,
  explorerCreationParent,
  visibleFileTree,
  filePreviewKind,
  fileDocumentSnapshot,
  fileDocumentTitle,
  refreshedFileDocument,
  savedFileDocument,
  isDocumentDirty,
  editorTextFormat,
  FileReadRequests,
  mergeDirectoryListing,
  type FileListing,
  type GitDiff,
  type GitEntry,
  type GitStatus,
  type SearchMatch,
} from "./workspace-model";
import { visitDocument, stepDocument, type DocumentHistory } from "./navigation";
import { rememberRecentFile, type FileLocation, type EditorPickerItem } from "./search";
import {
  useUserPreferences,
  updateUserPreferences,
  fileEditorDefault,
  setFileEditorDefault,
} from "./user-preferences";
import { useCodeSearch } from "./CodeSearch";
import { EditorGroupSurface } from "./EditorGroupSurface";
import { EditorGroupLayout, useEditorGroupLayout } from "./EditorGroupLayout";
import {
  copyEditorPath,
  editorTabBarItems,
  editorTabItems,
  type SplitDirection,
} from "./editor-tab-menu";
import { openEditorWindow, useIncomingEditor } from "./editor-window";
import { EmptyEditorArea } from "./EmptyEditorArea";
import { editorGroupLockItem, editorGroupMenuItems } from "./editor-group-menu";
import { ExplorerTree, type ExplorerCreation } from "./ExplorerTree";
import {
  DesignDocument,
  DesignExplorer,
  designDocumentKey,
  resolveDesign,
  type DesignEditRequest,
  type DesignIndex,
  type DesignSelection,
  type DesignView,
  type LibrarySource,
} from "./DesignNavigation";
import {
  LibraryFolders,
  readLibraryFolders,
  requestedLibrarySource,
  saveLibraryFolders,
} from "./LibraryFolders";
import { FileIcon } from "./FileIcon";
import { EditorActionButton } from "./EditorActionButton";
import { ToolbarButton } from "./ToolbarButton";
import { NavigatorMenu, type NavigatorMenuItem } from "./NavigatorMenu";
import {
  NavigatorButton as Tool,
  NavigatorPage,
  NavigatorPanel,
  NavigatorToolbar,
} from "./NavigatorPanel";
import "./workspace.css";
import {
  recommendationPath,
  useExtensionActivity,
  type ExtensionDocument,
} from "./ExtensionActivity";
import { SourceControl } from "./SourceControl";
import { RunAndVerify } from "./RunAndVerify";
import { getLspClient } from "./lsp-client";
import { registerLspMonacoProviders } from "./lsp-monaco";
import { outputStore } from "./output-model";
import {
  goToSourcePosition,
  supportsSourceLineComments,
  revealSourceOutline,
  runSourceEditCommand,
  runSourceStatusAction,
  watchSourceProblems,
  type SourceProblem,
  selectedSourceText,
  SourceEditor,
  type SourceModels,
} from "./SourceEditor";
import {
  availableEditorGroupCommands,
  focusEditorGroupIndex,
  isEditorGroupCommand,
  isSourceEditCommand,
  workbenchBindings,
  type EditorGroupCommand,
  type EditorMenuCommand,
  type CommandItem,
} from "./menus";
import { Settings, type TitlebarSettings } from "./Settings";
import { Keycaps } from "./Keycaps";
import { FilePreviewContent } from "./ProjectPreview";
import { LayoutEditor } from "./LayoutEditor";
import { MarkdownEditor } from "./MarkdownEditor";
import { FileEditorActions, FileOpenWith, fileOpeners } from "./FileEditorActions";
import {
  emptyEditorGroup,
  editorGroupForOpen,
  toggleEditorGroupLock,
  openEditorView,
  updateEditorView,
  closeEditorView,
  removeEditorDocument,
  renameEditorDocument,
  resolvedEditorPresentation,
  initializeEditorView,
  editorViewCount,
  adjacentEditor,
  closeEditorsInOrder,
  primaryEditorGroup,
  orderedEditorViews,
  moveEditorView,
  replaceablePreview,
  type EditorGroup,
  type EditorPresentation,
  type EditorGroupTab,
  type EditorView,
  type SourceEditorStatus,
  type SourceStatusAction,
} from "./editor-groups";
export type { EditorGroupTab } from "./editor-groups";

export type Activity =
  "explorer" | "search" | "scm" | "run" | "extensions" | "library" | "instances";
export function isCoreActivity(id: string): id is Activity {
  return coreItems.some((item) => item.id === id);
}
type Document = {
  path: string;
  saved: string;
  textFormat?: TextFormat;
  formatChange?: TextFormatChange;
  content: string;
  version: string;
  pollRevision?: string;
  reason?: string;
  loading?: boolean;
  error?: string;
  location?: SearchMatch;
  extension?: ExtensionDocument;
  activity?: RegisteredActivity;
  design?: { selection: DesignSelection; view: DesignView };
  untitled?: string;
  generated?: boolean;
  preview?: FilePreview["preview"];
};
function isObjectDocument(document: Document | undefined) {
  return !!(document?.design || document?.extension || document?.activity);
}
type FileRequest = {
  path: string;
  token: number;
  location?: FileLocation;
};
type SidebarHeading = "panel" | "workspace" | "editors" | "scm";
type SidebarHeadingMenu = {
  heading: SidebarHeading;
  x: number;
  y: number;
  anchor: HTMLElement;
};
type Core = {
  activity: string;
  activities: readonly RegisteredActivity[];
  select: (id: string) => void;
  sidebar: (domainTabs: EditorGroupTab[]) => ReactNode;
  groups: EditorGroup[];
  groupTree: ReturnType<typeof useEditorGroupLayout>["tree"];
  groupCommand?: { id: EditorGroupCommand | EditorMenuCommand };
  runGroupCommand: (id: EditorGroupCommand, domainTabs: EditorGroupTab[]) => void;
  renderTabs: (group: EditorGroup) => ReactNode;
  renderActions: (group: EditorGroup, domainTabs?: EditorGroupTab[]) => ReactNode;
  renderEditor: (group: EditorGroup) => ReactNode;
  tabMenuItems: (
    group: EditorGroup,
    domainTabs: EditorGroupTab[],
    tab?: string,
  ) => NavigatorMenuItem[];
  focusedGroup: string;
  maximizedEditor?: string;
  focusGroup: (id: string) => void;
  documentActive: boolean;
  closeFocusRequest: number;
  activateDomain: () => void;
  activateCore: () => void;
  hasCoreTabs: boolean;
  setDomainTabsOpen: (open: boolean) => void;
  hasDomain: boolean;
  changeCount: number;
  sourceProblems: SourceProblem[];
  openSourceProblem: (problem: SourceProblem) => void;
  /** Open a project file from panels outside the editor, such as the agent panel. */
  openProjectFile: (path: string, line?: number, column?: number) => void;
  openOutputInEditor: (title: string, content: string) => void;
  openOutputInNewWindow: (title: string, content: string) => void;
  contextRequests: EventTarget;
};
const CoreContext = createContext<Core | null>(null);
export const useCoreWorkspace = () => useContext(CoreContext);
const emptyListing: FileListing = { files: [], directories: [], truncated: false };
export const coreItems: { id: Activity; label: string; icon: string; shortcutKey?: string }[] = [
  { id: "explorer", label: "资源管理器", icon: "files", shortcutKey: "E" },
  { id: "search", label: "搜索", icon: "search", shortcutKey: "F" },
  { id: "scm", label: "源代码管理", icon: "branch", shortcutKey: "G" },
  { id: "run", label: "运行与验证", icon: "debug-run", shortcutKey: "D" },
  { id: "extensions", label: "扩展", icon: "extensions", shortcutKey: "X" },
  { id: "library", label: "母版库", icon: "library" },
  { id: "instances", label: "项目组成", icon: "system" },
];
export const coreSidebarTitles: Record<Activity, string> = {
  explorer: "资源管理器",
  search: "搜索",
  scm: "源代码管理",
  run: "运行与验证",
  extensions: "扩展",
  library: "母版库",
  instances: "项目组成",
};
const macKeys = /Mac|iPhone|iPad/.test(navigator.platform);
const tabCloseKeys = macKeys ? "Delete Backspace" : "Delete";

function editorDocumentTitle(
  document: Document,
  definitionName?: string,
  openPaths: string[] = [],
  openInstancePaths: string[] = [],
) {
  if (document.activity) return t(document.activity.label);
  if (document.extension) return t("扩展: {0}", { 0: document.extension.entry.name });
  const selection = document.design?.selection;
  if (selection) {
    if ("occurrence" in selection && selection.occurrence.length)
      return fileDocumentTitle(selection.occurrence.join("/"), openInstancePaths);
    return definitionName ?? t("模型");
  }
  return document.untitled ?? fileDocumentTitle(document.path, openPaths);
}

const EDITOR_TAB_DRAG_MIME = "application/x-texsys-editor-tab";

function readEditorTabDrag(dataTransfer: DataTransfer): { groupId: string; path: string } | null {
  const raw = dataTransfer.getData(EDITOR_TAB_DRAG_MIME);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw);
    if (parsed && typeof parsed.groupId === "string" && typeof parsed.path === "string") {
      return parsed;
    }
  } catch {
    return null;
  }
  return null;
}

function DocumentTab({
  selected,
  extension,
  tabStop = selected,
  title,
  children,
  closeLabel,
  closeDisabled,
  closeShortcut,
  onSelect,
  onClose,
  menuId,
  pinned,
  transient,
  onKeep,
  dragData,
  onDropTab,
}: {
  selected: boolean;
  extension?: boolean;
  tabStop?: boolean;
  title?: string;
  children: ReactNode;
  closeLabel: string;
  closeDisabled: boolean;
  closeShortcut?: string[];
  onSelect: () => void;
  onClose: () => void;
  menuId: string;
  pinned?: boolean;
  transient?: boolean;
  onKeep?: () => void;
  dragData?: { groupId: string; path: string };
  onDropTab?: (fromGroupId: string, path: string, targetPath?: string) => void;
}) {
  return (
    <div
      className={`core-file-tab${selected ? " active" : ""}`}
      data-extension={extension || undefined}
      data-editor-menu-tab={menuId}
      data-transient={transient || undefined}
      draggable={Boolean(dragData)}
      onDragStart={
        dragData
          ? (event) => {
              event.dataTransfer.setData(EDITOR_TAB_DRAG_MIME, JSON.stringify(dragData));
              event.dataTransfer.effectAllowed = "move";
            }
          : undefined
      }
      onDragOver={
        dragData && onDropTab
          ? (event) => {
              if (!event.dataTransfer.types.includes(EDITOR_TAB_DRAG_MIME)) return;
              event.preventDefault();
              event.dataTransfer.dropEffect = "move";
            }
          : undefined
      }
      onDrop={
        dragData && onDropTab
          ? (event) => {
              const payload = readEditorTabDrag(event.dataTransfer);
              if (!payload) return;
              event.preventDefault();
              event.stopPropagation();
              onDropTab(payload.groupId, payload.path, dragData.path);
            }
          : undefined
      }
      onMouseDown={(event) => {
        if (event.button === 1) event.preventDefault();
      }}
      onAuxClick={(event) => {
        if (event.button !== 1 || closeDisabled) return;
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }}
      onDoubleClick={onKeep}
      onKeyDown={(event) => {
        if (
          (event.key !== "Delete" && !(macKeys && event.key === "Backspace")) ||
          event.altKey ||
          event.ctrlKey ||
          event.metaKey ||
          event.shiftKey ||
          event.nativeEvent.isComposing ||
          event.keyCode === 229
        )
          return;
        event.preventDefault();
        if (!event.repeat && !closeDisabled) onClose();
      }}
    >
      <button
        role="tab"
        tabIndex={tabStop ? 0 : -1}
        aria-selected={selected}
        aria-haspopup="menu"
        aria-keyshortcuts={closeDisabled ? undefined : tabCloseKeys}
        title={title}
        onClick={onSelect}
      >
        {pinned && <Icon name="pin" size={12} />}
        {children}
      </button>
      <ToolbarButton
        type="button"
        className="navigator-button"
        aria-label={closeLabel}
        aria-disabled={closeDisabled || undefined}
        aria-keyshortcuts={closeDisabled ? undefined : tabCloseKeys}
        tooltip={closeLabel}
        shortcut={!closeDisabled && selected ? closeShortcut : undefined}
        onClick={() => {
          if (!closeDisabled) onClose();
        }}
      >
        <Icon name="close" size={16} />
      </ToolbarButton>
    </div>
  );
}

function DialogLayer({ children, cancel }: { children: ReactNode; cancel: () => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const cancelRef = useRef(cancel);
  cancelRef.current = cancel;
  useLayoutEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    ref.current?.querySelector<HTMLElement>("input,textarea,button")?.focus();
    const handler = (event: KeyboardEvent) => {
      if (event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        cancelRef.current();
      }
      if (event.key === "Tab") {
        const nodes = Array.from(
          ref.current?.querySelectorAll<HTMLElement>("input,button:not(:disabled),textarea") ?? [],
        );
        if (!nodes.length) return;
        const first = nodes[0],
          last = nodes[nodes.length - 1];
        if (!nodes.some((node) => node === document.activeElement)) {
          event.preventDefault();
          (event.shiftKey ? last : first).focus();
        } else if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    document.addEventListener("keydown", handler);
    return () => {
      document.removeEventListener("keydown", handler);
      if (previous?.isConnected) previous.focus();
    };
  }, []);
  return <div ref={ref}>{children}</div>;
}

export function CoreWorkspaceProvider({
  activities = [],
  pluginActivityRequest,
  state,
  api,
  refresh,
  notify,
  changeLayout,
  layout,
  fileRequest,
  activityRequest,
  settingsRequest,
  titlebarSettings,
  closeRequest,
  saveRequest,
  editorMenuRequest,
  shortcutCommands,
  closeShortcut,
  navigationRequest,
  onNavigationState,
  onSourceStatus,
  sourceStatusRequest,
  onSourceProblems,
  openAiSettingsRequest,
  hasDomain,
  showEditorPicker,
  onOpenCommandPalette,
  emptyEditorItems,
  children,
}: {
  activities?: readonly RegisteredActivity[];
  pluginActivityRequest?: { id: string; token: number };
  state: StudioState;
  api: WorkbenchProps["api"];
  refresh: WorkbenchProps["refresh"];
  notify: WorkbenchProps["notify"];
  changeLayout: WorkbenchProps["changeLayout"];
  layout: StudioLayout;
  fileRequest?: FileRequest;
  activityRequest?: { id: Activity; token: number; replace?: boolean };
  settingsRequest?: number;
  titlebarSettings: TitlebarSettings;
  closeRequest?: number;
  saveRequest?: number;
  editorMenuRequest?: { id: EditorMenuCommand | EditorGroupCommand };
  shortcutCommands: CommandItem[];
  closeShortcut?: string[];
  navigationRequest?: WorkbenchProps["navigationRequest"];
  onNavigationState?: (next: {
    active: boolean;
    editorTitle: string | undefined;
    canBack: boolean;
    canForward: boolean;
    canClose: boolean;
    editorGroups: EditorGroupCommand[];
    canSave: boolean;
    canSaveAs: boolean;
    canCreateFile: boolean;
    canSaveAll: boolean;
    hasUnsavedFiles: boolean;
    canRevert: boolean;
    canEditSource: boolean;
    canReadSource: boolean;
    canBrowseScene: boolean;
    canCommentSource: boolean;
    canUndo: boolean;
    canRedo: boolean;
  }) => void;
  onSourceStatus?: (status?: SourceEditorStatus) => void;
  sourceStatusRequest?: { action: SourceStatusAction };
  onSourceProblems?: (counts: { errors: number; warnings: number }) => void;
  openAiSettingsRequest?: number;
  hasDomain: boolean;
  showEditorPicker: (items: EditorPickerItem[]) => void;
  onOpenCommandPalette?: () => void;
  emptyEditorItems: NavigatorMenuItem[];
  children: ReactNode;
}) {
  const {
    autoSave,
    confirmBeforeUnload,
    fileAssociations,
    editorTabs,
    editorActions,
    editorPreviewTabs,
  } = useUserPreferences();
  const sidebarActivity = layout.sidebarActivity ?? "explorer";
  const contributed = activities.find((entry) => entry.id === sidebarActivity);
  const coreActivity = isCoreActivity(sidebarActivity) ? sidebarActivity : "explorer";
  const activity = contributed?.id ?? coreActivity;
  const [contextRequests] = useState(() => new EventTarget());
  const addAgentContext = (reference: AgentContextReference) => {
    if (!layout.inspectorOpen) changeLayout({ inspectorOpen: true });
    contextRequests.dispatchEvent(new CustomEvent(AGENT_CONTEXT_ADD, { detail: reference }));
  };
  const [listing, setListing] = useState<FileListing>(emptyListing),
    [listingError, setListingError] = useState("");
  const [loadingFiles, setLoadingFiles] = useState(false);
  const [designIndex, setDesignIndex] = useState<DesignIndex>();
  const [designError, setDesignError] = useState("");
  const [projectBusy, setProjectBusy] = useState(false);
  const projectStatus = state.project.status ?? "ready";
  const projectReady = projectStatus === "ready";
  const projectRelativePath = state.project.relative_path ?? "";
  const discoveredProjects = useMemo(
    () => state.project.discovered ?? [],
    [state.project.discovered],
  );
  const toWorkspacePath = useCallback(
    (projectPath: string) => {
      if (!projectRelativePath) return projectPath;
      if (!projectPath) return projectRelativePath;
      return `${projectRelativePath}/${projectPath}`;
    },
    [projectRelativePath],
  );
  const autoSelectedWorkspaceRef = useRef<string | null>(null);
  const selectActiveProject = useCallback(
    async (relativePath: string, options?: { silent?: boolean }) => {
      const selectProject = getStudioHost().workspace.selectProject;
      if (!selectProject) return;
      setProjectBusy(true);
      try {
        await selectProject(relativePath);
        setDesignIndex(undefined);
        setDesignError("");
        await refresh();
        setLibraryRevision((previous) => previous + 1);
        if (!options?.silent) {
          notify(
            t("已切换当前项目：{0}", {
              0: relativePath || state.project.name || t("工作区根目录"),
            }),
          );
        }
      } catch (error) {
        notify(
          t("切换项目失败：{0}", {
            0: error instanceof Error ? error.message : String(error),
          }),
          true,
        );
      } finally {
        setProjectBusy(false);
      }
    },
    [notify, refresh, state.project.name],
  );
  useEffect(() => {
    if (projectStatus !== "uninitialized" || discoveredProjects.length === 0 || projectBusy) return;
    if (!getStudioHost().workspace.selectProject) return;
    const workspaceKey = state.project.path ?? "";
    if (autoSelectedWorkspaceRef.current === workspaceKey) return;
    autoSelectedWorkspaceRef.current = workspaceKey;
    void selectActiveProject(discoveredProjects[0].path, { silent: true });
  }, [discoveredProjects, projectBusy, projectStatus, selectActiveProject, state.project.path]);
  async function openSubprojectWindow(relativePath: string, newWindow = true) {
    const openSubproject = getStudioHost().workspace.openSubproject;
    if (!openSubproject) return;
    setProjectBusy(true);
    try {
      await openSubproject(relativePath, newWindow);
    } catch (error) {
      notify(
        t("打开项目失败：{0}", {
          0: error instanceof Error ? error.message : String(error),
        }),
        true,
      );
    } finally {
      setProjectBusy(false);
    }
  }
  async function initWorkspaceProject() {
    const initProject = getStudioHost().workspace.initProject;
    if (!initProject) return;
    setProjectBusy(true);
    try {
      await initProject("");
      setDesignIndex(undefined);
      setDesignError("");
      await Promise.all([refresh(), readFiles()]);
      setLibraryRevision((previous) => previous + 1);
      notify(t("已在当前目录初始化 Texsys 项目。"));
    } catch (error) {
      notify(
        t("初始化项目失败：{0}", {
          0: error instanceof Error ? error.message : String(error),
        }),
        true,
      );
    } finally {
      setProjectBusy(false);
    }
  }
  const [libraryFolders, setLibraryFolders] = useState(readLibraryFolders);
  const [libraryDialog, setLibraryDialog] = useState(false);
  const [libraryRevision, setLibraryRevision] = useState(0);
  function changeLibraryFolders(paths: string[]) {
    saveLibraryFolders(paths);
    setLibraryFolders(paths);
  }
  async function addLibraryFolder(path: string) {
    const index = await api<DesignIndex>("/api/library", { action: "index", folders: [path] });
    const source = requestedLibrarySource(index, path);
    if (!source) throw new Error(index.source_errors[0]?.message ?? t("无法读取库目录"));
    if (libraryFolders.includes(source.path)) throw new Error(t("此库目录已经添加。"));
    if (libraryFolders.length >= 16) throw new Error(t("最多可添加 16 个库目录。"));
    changeLibraryFolders([...libraryFolders, source.path]);
  }
  async function referenceLibrary(source: LibrarySource, entry: string, previousDigest?: string) {
    const manifestPath = toWorkspacePath("texsys.toml");
    if (documents.some((item) => item.path === manifestPath && isDocumentDirty(item))) {
      throw new Error(t("请先保存项目清单的修改。"));
    }
    await api("/api/library", {
      action: "reference",
      folder: source.path,
      digest: source.digest,
      entry,
      previous_digest: previousDigest,
    });
    setLibraryRevision((previous) => previous + 1);
    await refresh();
  }
  async function editDesign({ source, operations, importTarget }: DesignEditRequest) {
    const inspected = await api<{
      source: string;
      file: string;
      revision: string;
      document: { imports?: Record<string, string>; components?: Record<string, unknown> } | null;
    }>("/api/design", { action: "inspect", source });
    const inspectedWorkspaceFile = toWorkspacePath(inspected.file);
    if (
      documentsRef.current.some(
        (item) => item.path === inspectedWorkspaceFile && isDocumentDirty(item),
      )
    ) {
      throw new Error(t("请先保存 {0} 的修改。", { 0: inspectedWorkspaceFile }));
    }
    let nextOperations = operations;
    if (importTarget) {
      const imports = inspected.document?.imports ?? {};
      const existingAlias = Object.entries(imports).find(
        ([, importedPath]) => importedPath === importTarget.path,
      )?.[0];
      if (existingAlias) {
        nextOperations = [
          { op: "add-instance", id: importTarget.instanceId, component: existingAlias },
        ];
      } else {
        let alias = importTarget.alias;
        const aliases = new Set([
          ...Object.keys(imports),
          ...Object.keys(inspected.document?.components ?? {}),
        ]);
        if (aliases.has(alias)) {
          let suffix = 2;
          while (aliases.has(`${importTarget.alias}_${suffix}`)) suffix += 1;
          alias = `${importTarget.alias}_${suffix}`;
        }
        nextOperations = [
          { op: "import-component", id: alias, path: importTarget.path },
          { op: "add-instance", id: importTarget.instanceId, component: alias },
        ];
      }
    }
    const result = await api<{
      status: string;
      file: string;
      diagnostics?: { message: string }[];
    }>("/api/design", {
      action: "edit",
      request: { version: 1, source, revision: inspected.revision, operations: nextOperations },
    });
    if (result.status !== "pass") {
      throw new Error(result.diagnostics?.[0]?.message ?? t("设计编辑未通过校验。"));
    }
    setLibraryRevision((previous) => previous + 1);
    const refreshes = [readFiles(), readGit(), refresh()];
    const resultWorkspaceFile = toWorkspacePath(result.file);
    if (
      documentsRef.current.some(
        (item) => item.path === resultWorkspaceFile && !isDocumentDirty(item),
      )
    ) {
      refreshes.push(rereadFile(resultWorkspaceFile));
    }
    const failed = (await Promise.allSettled(refreshes)).find((task) => task.status === "rejected");
    if (failed) notify(t("设计已写入。刷新工作区失败：{0}", { 0: String(failed.reason) }), true);
  }
  useEffect(() => {
    if (!projectReady) {
      setDesignIndex(undefined);
      setDesignError("");
      return;
    }
    let current = true;
    const request = libraryFolders.length
      ? api<DesignIndex>("/api/library", { action: "index", folders: libraryFolders })
      : api<DesignIndex>("/api/design-index");
    void request.then(
      (index) => {
        if (current) {
          setDesignIndex({
            ...index,
            sources: index.sources ?? [],
            source_errors: index.source_errors ?? [],
            references: index.references ?? [],
          });
          setDesignError("");
        }
      },
      (error: unknown) => {
        if (current) {
          setDesignIndex(undefined);
          setDesignError(error instanceof Error ? error.message : String(error));
        }
      },
    );
    return () => {
      current = false;
    };
  }, [
    api,
    libraryFolders,
    libraryRevision,
    projectReady,
    projectRelativePath,
    state.project.revision,
    state.project.path,
  ]);
  const [expanded, setExpanded] = useState(new Set<string>(["src", "assets"]));
  const [explorerMenu, setExplorerMenu] = useState<{ x: number; y: number; path: string }>();
  const [headingMenu, setHeadingMenu] = useState<SidebarHeadingMenu>();
  const [workspaceOpen, setWorkspaceOpen] = useState(true);
  const [openEditorsExpanded, setOpenEditorsExpanded] = useState(true);
  const [outlineOpen, setOutlineOpen] = useState(false);
  const [timelineOpen, setTimelineOpen] = useState(false);
  const workspaceTreeId = React.useId();
  const openEditorsId = React.useId();
  const workspaceToggleRef = useRef<HTMLButtonElement>(null);
  const [rootOpen, setRootOpen] = useState(true),
    [selected, setSelected] = useState("");
  const projectRootRef = useRef<HTMLButtonElement>(null);
  const explorerRef = useRef<HTMLDivElement>(null);
  const [creation, setCreation] = useState<ExplorerCreation>();
  const [creating, setCreating] = useState(false);
  const [treeFocusRequest, setTreeFocusRequest] = useState<{ path: string; token: number }>();
  const explorerFocusSequence = useRef(0);
  const [documents, setDocuments] = useState<Document[]>([]);
  const [hostProjectPath, setHostProjectPath] = useState<string | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    void api<{ path: string | null }>("/api/file/host", undefined, controller.signal)
      .then(({ path }) => {
        if (!controller.signal.aborted) setHostProjectPath(path);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [api, state.project.path]);
  const [editorGroups, setEditorGroups] = useState<EditorGroup[]>([emptyEditorGroup()]);
  const groupLayout = useEditorGroupLayout(editorGroups.map(({ id }) => id));
  const [focusedGroup, setFocusedGroup] = useState(primaryEditorGroup);
  const [maximizedScene, setMaximizedScene] = useState<{ groupId: string; path: string }>();
  const [sceneFocusRequest, setSceneFocusRequest] = useState<{
    groupId: string;
    path: string;
    origin?: Element | null;
  }>();
  const requestSceneFocus = (groupId: string, path: string, force = false) =>
    setSceneFocusRequest({ groupId, path, origin: force ? undefined : document.activeElement });
  const groupsRef = useRef(editorGroups);
  groupsRef.current = editorGroups;
  const sourceStatuses = useRef(new Map<string, { path: string; status: SourceEditorStatus }>());
  const [outlineCursor, setOutlineCursor] = useState<{ line: number; column: number }>();
  const focusedGroupRef = useRef(focusedGroup);
  focusedGroupRef.current = focusedGroup;
  const focusGroup = useCallback((id: string) => {
    focusedGroupRef.current = id;
    setFocusedGroup(id);
  }, []);
  const addGroup = (owner: string, direction: SplitDirection, view?: EditorView) => {
    const id = groupLayout.add(owner, direction);
    const next = openEditorView(groupsRef.current, id, view?.path ?? null, view);
    groupsRef.current = next;
    setEditorGroups(next);
    return id;
  };
  const implicitGroup = (path?: string, preferred = focusedGroupRef.current) =>
    editorGroupForOpen(groupsRef.current, preferred, path) ?? addGroup(preferred, "right");
  const activeGroup = editorGroups.find((group) => group.id === focusedGroup) ?? editorGroups[0];
  const activePath = activeGroup.activePath;
  const activeView = activeGroup.views.find((view) => view.path === activePath);
  const setActivePath = (path: string | null, groupId = focusedGroupRef.current) => {
    const existing = documentsRef.current.find((item) => item.path === path);
    const kind = path
      ? filePreviewKind(
          existing ?? { path, preview: listing.files.find((item) => item.path === path)?.preview },
        )
      : undefined;
    const known = path && ((!existing?.loading && existing) || kind || path.startsWith("\0"));
    setEditorGroups((groups) => {
      const opened = openEditorView(groups, groupId, path);
      return known && path
        ? initializeEditorView(
            opened,
            groupId,
            path,
            fileEditorDefault(path, kind, fileAssociations),
          )
        : opened;
    });
  };
  const updateView = (
    groupId: string,
    path: string,
    patch: Parameters<typeof updateEditorView>[3],
  ) => {
    setEditorGroups((groups) => updateEditorView(groups, groupId, path, patch));
  };
  useEffect(() => {
    if (!editorGroups.some((group) => group.id === focusedGroup)) focusGroup(primaryEditorGroup);
  }, [editorGroups, focusedGroup, focusGroup]);
  const [documentActive, setDocumentActive] = useState(true);
  const [domainTabsOpen, setDomainTabsOpen] = useState(false);
  const domainTabsOpenRef = useRef(domainTabsOpen);
  domainTabsOpenRef.current = domainTabsOpen;
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsActive, setSettingsActive] = useState(false);
  const [settingsCategoryRequest, setSettingsCategoryRequest] = useState<{
    category: "ai" | "editor";
    token: number;
    query?: string;
  }>();
  const [searchEditorActive, setSearchEditorActive] = useState(false);
  const [searchDocumentOpen, setSearchDocumentOpen] = useState(false);
  const [history, setHistory] = useState<DocumentHistory>({ entries: [], index: -1 });
  const [busy, setBusy] = useState(false);
  const [searchGeneration, setSearchGeneration] = useState(0);
  const [gitScope, setGitScope] = useState<"project" | "repository">("project");
  const [gitRefreshGeneration, setGitRefreshGeneration] = useState(0);
  const [gitGraphExpanded, setGitGraphExpanded] = useState(true);
  const [gitRepositoryExpanded, setGitRepositoryExpanded] = useState(true);
  const gitRepositoryId = React.useId();
  const [gitStatus, setGitStatus] = useState<GitStatus>(),
    [gitError, setGitError] = useState("");
  const [message, setMessage] = useState(""),
    [diff, setDiff] = useState<GitDiff>(),
    [diffActive, setDiffActive] = useState(false);
  const [diffLoading, setDiffLoading] = useState(false),
    [diffError, setDiffError] = useState("");
  const diffSequence = useRef(0);
  const [form, setForm] = useState<{
    action: "rename" | "delete" | "saveAs";
    path: string;
    value: string;
    closeAfter?: boolean;
    remainingDrafts?: string[];
  }>();
  const [formError, setFormError] = useState("");
  useEffect(() => {
    if (form && !["rename", "delete", "saveAs"].includes(form.action)) setForm(undefined);
  }, [form]);
  const [closePath, setClosePath] = useState<string>();
  const pendingClose = useRef<
    { path: string; groupId: string; resolve: (closed: boolean) => void } | undefined
  >(undefined);
  const [closingGroup, setClosingGroup] = useState(false);
  const [revertPath, setRevertPath] = useState<string>();
  const [showShortcuts, setShowShortcuts] = useState(false);
  const [linePrompt, setLinePrompt] = useState<{
    path: string;
    input: string;
    invalid?: boolean;
  }>();
  const [closeFocusRequest, setCloseFocusRequest] = useState(0);
  const searchInput = useRef<HTMLInputElement>(null);
  const [sourceFocus, setSourceFocus] = useState<{
    path: string;
    groupId: string;
    origin: Element | null;
  }>();
  const fileReads = useRef(new FileReadRequests());
  const untitledSequence = useRef(0);
  const fileWriteInFlight = useRef(false);
  const failedAutoSaves = useRef(
    new Map<string, { content: string; version: string; formatChange?: TextFormatChange }>(),
  );
  const [sourceModels] = useState<SourceModels>(() => new Map());
  const [diagnostics, setDiagnostics] = useState<SourceProblem[]>([]);
  const openFileForLsp = useRef<
    | ((
        path: string,
        location?: { line: number; column: number; endLine?: number; endColumn?: number },
      ) => void)
    | undefined
  >(undefined);
  useEffect(() => {
    const lsp = getLspClient();
    void lsp.start();
    const providers = registerLspMonacoProviders(lsp, {
      openLocation: (path, range) => openFileForLsp.current?.(path, range),
    });
    const unsubLogs = lsp.subscribeLogs((entry) => {
      outputStore.append("lsp", `[${entry.serverId}] ${entry.message}`, {
        level: entry.level === "warn" ? "warning" : entry.level,
        timestamp: true,
      });
    });
    return () => {
      unsubLogs();
      providers.dispose();
    };
  }, []);
  useEffect(() => watchSourceProblems(sourceModels, setDiagnostics), [sourceModels]);
  const sourceProblems = diagnostics;
  const errors = sourceProblems.filter(({ severity }) => severity === "error").length;
  const warnings = sourceProblems.length - errors;
  useEffect(() => onSourceProblems?.({ errors, warnings }), [errors, warnings, onSourceProblems]);
  useEffect(() => {
    const paths = new Set(documents.map(({ path }) => path));
    for (const [path, { model }] of sourceModels) {
      if (!paths.has(path)) {
        model.dispose();
        sourceModels.delete(path);
      }
    }
  }, [documents, sourceModels]);
  useEffect(
    () => () => {
      for (const { model } of sourceModels.values()) model.dispose();
      sourceModels.clear();
    },
    [sourceModels],
  );
  const documentsRef = useRef(documents);
  documentsRef.current = documents;
  const activityApi = useCallback<WorkbenchProps["api"]>(
    async (route, body, signal) => {
      if (route === "/api/file" && body && typeof body === "object" && "path" in body) {
        const file = documentsRef.current.find((item) => item.path === body.path);
        if (file && isDocumentDirty(file))
          throw new Error(t("请先保存 {0} 的修改。", { 0: file.path }));
      }
      return api(route, body, signal);
    },
    [api],
  );
  const exportText = useCallback(async (name: string, content: string) => {
    const files = getStudioHost().workspace.files;
    const target = await files.pickSave(name);
    if (!target) return false;
    await files.writeText(target, content);
    return true;
  }, []);
  const activityContext = { projectPath: state.project.path, api: activityApi, exportText };
  const active = documents.find((item) => item.path === activePath);
  const previewKind = useMemo(
    () => filePreviewKind(active),
    [active?.path, active?.preview?.kind, active?.content],
  );
  const activePresentation = resolvedEditorPresentation(previewKind, activeView?.presentation);
  const activeTab =
    focusedGroup === primaryEditorGroup && settingsActive
      ? "settings"
      : focusedGroup === primaryEditorGroup && !documentActive
        ? null
        : focusedGroup === primaryEditorGroup && searchEditorActive
          ? "search"
          : focusedGroup === primaryEditorGroup && diffActive
            ? "diff"
            : active
              ? "source"
              : null;
  const diffFileName = diff?.path.split("/").pop() ?? t("读取中");
  const activeDefinition =
    activeTab === "source" && active?.design && designIndex
      ? resolveDesign(designIndex, active.design.selection)?.definition
      : undefined;
  const openFilePaths = documents
    .filter((item) => !isObjectDocument(item))
    .map((item) => item.path);
  const openInstancePaths = documents.flatMap((item) =>
    item.design && "occurrence" in item.design.selection && item.design.selection.occurrence.length
      ? [item.design.selection.occurrence.join("/")]
      : [],
  );
  const editorTitle =
    activeTab === "settings"
      ? t("设置")
      : activeTab === "search"
        ? t("搜索结果")
        : activeTab === "diff"
          ? `${t("差异 ·")} ${diffFileName}`
          : activeTab === "source" && active
            ? editorDocumentTitle(active, activeDefinition?.name, openFilePaths, openInstancePaths)
            : undefined;
  const canBrowseScene =
    activeTab === "source" &&
    previewKind === "scene" &&
    activePresentation === "preview" &&
    !active?.loading &&
    !active?.error;
  const maximizedEditor =
    canBrowseScene && maximizedScene?.groupId === focusedGroup && maximizedScene.path === activePath
      ? focusedGroup
      : undefined;
  useLayoutEffect(() => {
    if (maximizedScene && !maximizedEditor) setMaximizedScene(undefined);
  }, [maximizedEditor, maximizedScene]);
  const toggleSceneFullscreen = (groupId: string, path: string) => {
    setMaximizedScene((current) =>
      current?.groupId === groupId && current.path === path ? undefined : { groupId, path },
    );
    requestSceneFocus(groupId, path, true);
  };
  const terminalFile =
    activeTab === "source" &&
    !isObjectDocument(active) &&
    !active?.untitled &&
    !active?.loading &&
    !active?.error
      ? active?.path
      : undefined;
  useEffect(() => {
    const execute = (command: string) => {
      window.dispatchEvent(new CustomEvent("texsys:terminal:runCommand", { detail: { command } }));
    };
    const runFile = () => {
      const extension = terminalFile?.split(".").at(-1)?.toLowerCase();
      const runner =
        extension === "sh" || extension === "bash"
          ? "bash"
          : extension === "zsh"
            ? "zsh"
            : extension === "py"
              ? "python3"
              : null;
      if (!terminalFile || !runner) {
        notify(t("请打开已保存的 Shell 或 Python 脚本。"), true);
        return;
      }
      const path = "'" + `./${terminalFile}`.replaceAll("'", "'\"'\"'") + "'";
      execute(`${runner} ${path}`);
    };
    const runSelection = () => {
      const selection =
        window.getSelection()?.toString() ||
        (terminalFile ? selectedSourceText(terminalFile, sourceModels, focusedGroup) : "");
      if (selection.trim()) execute(selection);
      else notify(t("请先选择要在终端运行的文本。"), true);
    };
    window.addEventListener("texsys:terminal:runActiveFile", runFile);
    window.addEventListener("texsys:terminal:runSelectedText", runSelection);
    return () => {
      window.removeEventListener("texsys:terminal:runActiveFile", runFile);
      window.removeEventListener("texsys:terminal:runSelectedText", runSelection);
    };
  }, [notify, sourceModels, terminalFile, focusedGroup]);
  const closeDisabled = !!(
    busy ||
    closingGroup ||
    form ||
    closePath ||
    revertPath ||
    linePrompt ||
    showShortcuts
  );
  const canClose = !!activeTab && !closeDisabled;
  const [closedEditors, setClosedEditors] = useState<EditorView[]>([]);
  const tabCount =
    activeGroup.views.length +
    (focusedGroup === primaryEditorGroup
      ? Number(settingsOpen) +
        Number(searchDocumentOpen) +
        Number(diffActive) +
        (domainTabsOpen ? 2 : 0)
      : 0);
  const groupCommands = closeDisabled
    ? []
    : availableEditorGroupCommands({
        groupCount: editorGroups.length,
        tabCount,
        hasTabs: Boolean(
          tabCount ||
          settingsOpen ||
          searchDocumentOpen ||
          diffActive ||
          domainTabsOpen ||
          editorGroups.some((group) => group.views.length),
        ),
        canKeep: activeTab === "source" && !!activeView?.transient,
        canReopen: closedEditors.length > 0,
      });
  const groupCommandSignature = groupCommands.join();
  const canReadSource =
    activeTab === "source" &&
    !!active &&
    !isObjectDocument(active) &&
    !active.loading &&
    !active.error &&
    !active.reason &&
    !closeDisabled &&
    activePresentation === "source";
  const sourceStatusPath =
    activeTab === "source" &&
    !isObjectDocument(active) &&
    !active?.loading &&
    !active?.error &&
    !active?.reason &&
    activePresentation === "source"
      ? active?.path
      : undefined;
  const { encoding, lineEnding } = active
    ? editorTextFormat(active)
    : { encoding: "utf8" as const, lineEnding: "LF" as const };
  const formatEditable = !closeDisabled && !busy;
  const publishSourceStatus = useCallback(
    (status?: SourceEditorStatus) => {
      setOutlineCursor(status ? { line: status.line, column: status.column } : undefined);
      onSourceStatus?.(status && { ...status, format: { encoding, lineEnding }, formatEditable });
    },
    [onSourceStatus, encoding, lineEnding, formatEditable],
  );
  useLayoutEffect(() => {
    const snapshot = sourceStatuses.current.get(activeGroup.id);
    publishSourceStatus(snapshot?.path === sourceStatusPath ? snapshot?.status : undefined);
  }, [activeGroup.id, sourceStatusPath, publishSourceStatus]);
  useEffect(() => {
    if (!sourceStatusRequest || !sourceStatusPath || closeDisabled) return;
    const { action } = sourceStatusRequest;
    if (action.kind !== "format") {
      runSourceStatusAction(sourceStatusPath, sourceModels, activeGroup.id, action);
      return;
    }
    if (fileWriteInFlight.current) return;
    fileReads.current.invalidate(sourceStatusPath);
    setDocuments((previous) =>
      previous.map((item) => {
        if (item.path !== sourceStatusPath) return item;
        const original = editorTextFormat({ textFormat: item.textFormat });
        const change = { ...item.formatChange, ...action.change };
        if (change.encoding === original.encoding) delete change.encoding;
        if (change.lineEnding === original.lineEnding) delete change.lineEnding;
        return { ...item, formatChange: Object.keys(change).length ? change : undefined };
      }),
    );
  }, [sourceStatusRequest]);
  const canEditSource = canReadSource;
  const canSaveFile =
    activeTab === "source" &&
    !!active &&
    !isObjectDocument(active) &&
    !active.loading &&
    !active.error &&
    !active.reason &&
    !closeDisabled &&
    (!!active.untitled || isDocumentDirty(active));
  const canSave =
    canSaveFile || (!!active?.activity?.save && activeTab === "source" && !closeDisabled);
  const canSaveAs =
    activeTab === "source" &&
    !!active &&
    !isObjectDocument(active) &&
    !active.loading &&
    !active.error &&
    !active.reason &&
    !closeDisabled;
  const canCommentSource = canEditSource && supportsSourceLineComments(active.path);
  const canRevert = canSaveAs && !active.untitled;
  const dirty = documents.some((item) => isDocumentDirty(item));
  const canSaveAll = dirty && !closeDisabled;
  function openActivity(entry: RegisteredActivity) {
    const path = "\0activity:" + entry.id;
    const groupId = implicitGroup(path);
    setDocuments((previous) =>
      previous.some((doc) => doc.path === path)
        ? previous
        : [...previous, { path, activity: entry, content: "", saved: "", version: "" }],
    );
    focusGroup(groupId);
    if (groupId === primaryEditorGroup) {
      setSettingsActive(false);
      setSearchEditorActive(false);
      setDiffActive(false);
      setDocumentActive(true);
    }
    setActivePath(path, groupId);
    setHistory((previous) => visitDocument(previous, path));
  }
  // A persisted plugin Activity opens its document on project entry. Closing that tab
  // later is an explicit choice and leaves the sidebar available to reopen it.
  useEffect(() => {
    if (contributed && layout.sidebarOpen) openActivity(contributed);
  }, [state.project.path]);
  function select(id: string) {
    changeLayout({ sidebarOpen: true, sidebarActivity: id });
    const entry = activities.find((item) => item.id === id);
    if (entry) openActivity(entry);
  }
  useEffect(() => {
    if (pluginActivityRequest) select(pluginActivityRequest.id);
  }, [pluginActivityRequest?.token]);
  const hasCoreTabs =
    editorGroups[0].views.length > 0 || searchDocumentOpen || diffActive || settingsOpen;
  const activateCore = useCallback(() => {
    setDocumentActive(true);
  }, []);
  const activateDomain = useCallback(() => {
    focusGroup(primaryEditorGroup);
    setSettingsActive(false);
    setDocumentActive(false);
    setSearchEditorActive(false);
    setDiffActive(false);
  }, [focusGroup]);
  const expandedRef = useRef(expanded);
  expandedRef.current = expanded;
  const listingReadSequence = useRef(0);
  const listingRevision = useRef("");
  const listingDirsKey = useRef("");
  const readFiles = useCallback(
    async (overrideExpanded?: Iterable<string>) => {
      const sequence = ++listingReadSequence.current;
      const dirs = ["", ...Array.from(new Set(overrideExpanded ?? expandedRef.current)).sort()];
      const dirsKey = JSON.stringify(dirs);
      const revision = dirsKey === listingDirsKey.current ? listingRevision.current : "";
      setLoadingFiles(true);
      try {
        const next = await api<FileListing & { status?: "unchanged"; poll_revision: string }>(
          `/api/files?compact=1&dirs=${encodeURIComponent(dirsKey)}&revision=${encodeURIComponent(revision)}`,
        );
        if (sequence !== listingReadSequence.current) return;
        listingDirsKey.current = dirsKey;
        listingRevision.current = next.poll_revision;
        if (next.status !== "unchanged") setListing(next);
        setListingError("");
      } catch (error) {
        if (sequence === listingReadSequence.current) setListingError(String(error));
      } finally {
        if (sequence === listingReadSequence.current) setLoadingFiles(false);
      }
    },
    [api],
  );
  const loadDirectory = useCallback(
    async (dir: string) => {
      try {
        const next = await api<FileListing & { status?: "unchanged"; poll_revision?: string }>(
          `/api/files?compact=1&dir=${encodeURIComponent(dir)}`,
        );
        if (next.status === "unchanged") return;
        setListing((previous) => mergeDirectoryListing(previous, dir, next));
        listingRevision.current = "";
      } catch (error) {
        setListingError(String(error));
      }
    },
    [api],
  );
  const gitReadSequence = useRef(0);
  const readGit = useCallback(async () => {
    const sequence = ++gitReadSequence.current;
    try {
      const next = await api<GitStatus>(`/api/scm?scope=${gitScope}`);
      if (sequence !== gitReadSequence.current) return;
      setGitStatus(next);
      setGitError("");
    } catch (error) {
      if (sequence === gitReadSequence.current) setGitError(String(error));
    }
  }, [api, gitScope]);
  const reload = async () => {
    await Promise.all([readFiles(), readGit(), refresh()]);
    setSearchGeneration((value) => value + 1);
  };
  const checkout = state.project.branch?.name;
  useEffect(() => {
    void readGit();
  }, [checkout, readGit]);
  useEffect(() => {
    const focus = () => {
      void readFiles();
      void readGit();
    };
    window.addEventListener("focus", focus);
    const terminalCompleted = () => {
      void readGit();
      void readFiles();
    };
    window.addEventListener("texsys:terminal:completed", terminalCompleted);
    window.addEventListener("texsys:workspace:changed", terminalCompleted);
    const timer = setInterval(() => {
      if (document.visibilityState !== "hidden" && activity === "scm" && !busy) void readGit();
    }, 5000);
    return () => {
      window.removeEventListener("focus", focus);
      window.removeEventListener("texsys:terminal:completed", terminalCompleted);
      window.removeEventListener("texsys:workspace:changed", terminalCompleted);
      clearInterval(timer);
    };
  }, [readFiles, readGit, activity, busy]);
  useEffect(() => {
    void readFiles();
  }, [checkout, state.project.revision, state.project.build_revision, readFiles]);
  useEffect(() => {
    if (!dirty || !confirmBeforeUnload) return;
    const handler = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handler);
    return () => window.removeEventListener("beforeunload", handler);
  }, [dirty, confirmBeforeUnload]);
  const openDesign = (selection: DesignSelection, view?: DesignView, recordHistory = true) => {
    const path = designDocumentKey(selection);
    const groupId = implicitGroup(path, primaryEditorGroup);
    focusGroup(groupId);
    if (groupId === primaryEditorGroup) {
      setSettingsActive(false);
      setSearchEditorActive(false);
      setDiffActive(false);
      setDocumentActive(true);
    }
    setActivePath(path, groupId);
    if (recordHistory) setHistory((previous) => visitDocument(previous, path));
    setDocuments((previous) =>
      previous.some((item) => item.path === path)
        ? previous.map((item) =>
            item.path === path && view ? { ...item, design: { selection, view } } : item,
          )
        : [
            ...previous,
            {
              path,
              saved: "",
              content: "",
              version: "",
              design: { selection, view: view ?? "model" },
            },
          ],
    );
  };
  const openFile = async (
    path: string,
    {
      location,
      recordHistory = true,
      focus = false,
      fromDiskSearch = false,
      permanent = false,
      groupId: requestedGroup,
      presentation,
    }: {
      location?: FileLocation & { end_column?: number };
      recordHistory?: boolean;
      focus?: boolean;
      fromDiskSearch?: boolean;
      permanent?: boolean;
      groupId?: string;
      presentation?: EditorPresentation;
    } = {},
  ) => {
    if (path.startsWith("\0definition:")) {
      openDesign({ definition: path.slice("\0definition:".length) }, undefined, recordHistory);
      return;
    }
    if (path.startsWith("\0instance:")) {
      const occurrence = path.slice("\0instance:".length);
      openDesign({ occurrence: occurrence ? occurrence.split(".") : [] }, undefined, recordHistory);
      return;
    }
    const groupId = requestedGroup ?? implicitGroup(path);
    focusGroup(groupId);
    if (
      path.startsWith("\0untitled:") ||
      path === "\0extension-details" ||
      path.startsWith("\0activity:")
    ) {
      if (!documentsRef.current.some((item) => item.path === path)) return;
      if (groupId === primaryEditorGroup) {
        setSettingsActive(false);
        setSearchEditorActive(false);
        setDiffActive(false);
      }
      setActivePath(path, groupId);
      if (groupId === primaryEditorGroup) setDocumentActive(true);
      if (recordHistory) setHistory((previous) => visitDocument(previous, path));
      return;
    }
    setSourceFocus(focus ? { path, groupId, origin: document.activeElement } : undefined);
    requestSceneFocus(groupId, path);
    if (groupId === primaryEditorGroup) setSettingsActive(false);
    if (recordHistory) setHistory((previous) => visitDocument(previous, path));
    if (groupId === primaryEditorGroup) setSearchEditorActive(false);
    setWorkspaceOpen(true);
    setRootOpen(true);
    setSelected(path);
    const group = groupsRef.current.find(({ id }) => id === groupId);
    const openingPreview =
      !permanent && editorPreviewTabs && !group?.views.some((view) => view.path === path);
    const previousPreview =
      openingPreview &&
      replaceablePreview(group, path, (candidate) => {
        const existing = documentsRef.current.find((item) => item.path === candidate);
        return !!existing && !isDocumentDirty(existing);
      });
    if (previousPreview) {
      const next = closeEditorView(groupsRef.current, groupId, previousPreview.path, true);
      const noOtherView = editorViewCount(next, previousPreview.path) === 0;
      groupsRef.current = next;
      setEditorGroups(next);
      if (noOtherView) {
        fileReads.current.invalidate(previousPreview.path);
        setDocuments((previous) => previous.filter((item) => item.path !== previousPreview.path));
      }
    }
    setActivePath(path, groupId);
    if (openingPreview) updateView(groupId, path, { transient: true });
    if (groupId === primaryEditorGroup) setDocumentActive(true);
    if (groupId === primaryEditorGroup) setDiffActive(false);
    const parents = path.split("/");
    parents.pop();
    setExpanded((previous) => {
      const next = new Set(previous);
      while (parents.length) {
        next.add(parents.join("/"));
        parents.pop();
      }
      return next;
    });
    const target = location?.line
      ? {
          path,
          line: location.line,
          column: location.column ?? 1,
          end_column: location.end_column ?? location.column ?? 1,
          text: "",
          offset: 0,
          length: 0,
        }
      : undefined;
    updateView(groupId, path, {
      location: target,
      ...(presentation || target ? { presentation: presentation ?? "source" } : {}),
    });
    const existing = documentsRef.current.find((item) => item.path === path);
    const hasEdits = existing && isDocumentDirty(existing);
    if (hasEdits || (focus && existing && !existing.loading && !existing.error)) {
      rememberRecentFile(state.project.path, path);
      fileReads.current.invalidate(path);
      if (target && hasEdits && fromDiskSearch) {
        updateView(groupId, path, { location: undefined });
        notify(t("文件有未保存的编辑，已打开文件；请保存后再按磁盘搜索结果定位。"));
      } else if (focus) {
        setDocuments((previous) =>
          previous.map((item) => (item.path === path ? { ...item, location: target } : item)),
        );
      }
      return;
    }
    // A second view or click shares an opening document. Background refreshes
    // must not replace this request before its first response reaches the editor.
    if ((!existing || existing.loading) && fileReads.current.pending(path)) return;
    const read = fileReads.current.begin(path);
    setDocuments((previous) =>
      previous.some((item) => item.path === path)
        ? previous
        : [
            ...previous,
            { path, saved: "", content: "", version: "", loading: true, location: target },
          ],
    );
    try {
      const file = await api<FilePreview>(
        `/api/file?path=${encodeURIComponent(path)}`,
        undefined,
        read.signal,
      );
      if (!read.isCurrent()) return;
      const snapshot = fileDocumentSnapshot(path, file);
      setEditorGroups((groups) =>
        groups.reduce(
          (current, group) =>
            initializeEditorView(
              current,
              group.id,
              path,
              fileEditorDefault(path, filePreviewKind({ path, ...snapshot }), fileAssociations),
            ),
          groups,
        ),
      );
      rememberRecentFile(state.project.path, path);
      setDocuments((previous) =>
        read.update(previous, (items) =>
          items.map((item) =>
            item.path === path && !isDocumentDirty(item)
              ? { ...item, location: target, ...snapshot }
              : item,
          ),
        ),
      );
    } catch (error) {
      if (!read.isCurrent()) return;
      setDocuments((previous) =>
        read.update(previous, (items) =>
          items.map((item) =>
            item.path === path ? { ...item, loading: false, error: String(error) } : item,
          ),
        ),
      );
    } finally {
      read.finish();
    }
  };
  openFileForLsp.current = (path, range) => {
    void openFile(path, {
      location: range
        ? {
            line: range.line,
            column: range.column,
            end_column: range.endColumn ?? range.column,
          }
        : undefined,
      focus: true,
      presentation: "source",
    });
  };
  useEffect(() => {
    const model = canEditSource ? sourceModels.get(active.path)?.model : undefined;
    onNavigationState?.({
      active: focusedGroup !== primaryEditorGroup || documentActive || settingsActive,
      editorTitle,
      canBack: (focusedGroup !== primaryEditorGroup || !settingsActive) && history.index > 0,
      canForward:
        (focusedGroup !== primaryEditorGroup || !settingsActive) &&
        history.index < history.entries.length - 1,
      canClose,
      editorGroups: groupCommands,
      canSave,
      canSaveAs,
      canCreateFile: !closeDisabled,
      canSaveAll,
      hasUnsavedFiles: dirty,
      canRevert,
      canEditSource,
      canReadSource,
      canBrowseScene,
      canCommentSource,
      canUndo: model?.canUndo() ?? false,
      canRedo: model?.canRedo() ?? false,
    });
  }, [
    documentActive,
    settingsActive,
    editorTitle,
    history.index,
    history.entries.length,
    canClose,
    groupCommandSignature,
    canSave,
    canSaveAs,
    canSaveAll,
    dirty,
    canRevert,
    closeDisabled,
    canEditSource,
    canReadSource,
    canBrowseScene,
    canCommentSource,
    active,
    sourceModels,
    onNavigationState,
    focusedGroup,
  ]);
  useEffect(() => {
    if (
      (focusedGroup === primaryEditorGroup && (!documentActive || settingsActive)) ||
      !navigationRequest ||
      !["navigation.back", "navigation.forward"].includes(navigationRequest.command)
    )
      return;
    const next = stepDocument(history, navigationRequest.command === "navigation.back" ? -1 : 1);
    if (next === history) return;
    setHistory(next);
    void openFile(next.entries[next.index], { recordHistory: false });
  }, [navigationRequest?.token]);
  useEffect(() => {
    if (fileRequest)
      void openFile(fileRequest.path, { location: fileRequest.location, focus: true });
  }, [fileRequest?.token]);
  useLayoutEffect(() => {
    if (
      sourceFocus &&
      (sourceFocus.path !== activePath ||
        sourceFocus.groupId !== focusedGroup ||
        activeTab !== "source")
    )
      setSourceFocus(undefined);
  }, [sourceFocus, activePath, activeTab, focusedGroup]);
  useEffect(() => {
    if (!settingsRequest) return;
    focusGroup(primaryEditorGroup);
    setSettingsOpen(true);
    setSettingsActive(true);
  }, [settingsRequest]);
  useEffect(() => {
    if (!openAiSettingsRequest) return;
    focusGroup(primaryEditorGroup);
    setSettingsOpen(true);
    setSettingsActive(true);
    setSettingsCategoryRequest((previous) => ({
      category: "ai",
      token: (previous?.token ?? 0) + 1,
    }));
  }, [openAiSettingsRequest]);
  const saveFiles = async (paths: string[], automatic = false): Promise<boolean> => {
    if (fileWriteInFlight.current) return false;
    fileWriteInFlight.current = true;
    setBusy(true);
    const errors: string[] = [];
    let count = 0;
    try {
      for (const path of paths) {
        const document = documentsRef.current.find((item) => item.path === path);
        if (!document?.version || !isDocumentDirty(document)) continue;
        fileReads.current.invalidate(path);
        try {
          const saved = await api<FilePreview>("/api/file", {
            action: "save",
            path,
            content: document.content,
            version: document.version,
            ...document.formatChange,
          });
          const nextDocuments = documentsRef.current.map((item) =>
            item.path === path ? savedFileDocument(item, saved) : item,
          );
          documentsRef.current = nextDocuments;
          setDocuments(nextDocuments);
          getLspClient().didSave(path, document.content);
          failedAutoSaves.current.delete(path);
          count += 1;
        } catch (error) {
          failedAutoSaves.current.set(path, {
            content: document.content,
            version: document.version,
            formatChange: document.formatChange,
          });
          errors.push(`${path}: ${error instanceof Error ? error.message : String(error)}`);
        }
      }
      if (count) await reload();
      if (errors.length) notify(errors.join("\n"), true);
      else if (count && !automatic) notify(t(count === 1 ? "文件已保存" : "全部文件已保存"));
      return errors.length === 0;
    } finally {
      fileWriteInFlight.current = false;
      setBusy(false);
    }
  };
  const startSaveAs = (path: string, closeAfter = false, remainingDrafts: string[] = []) => {
    setFormError("");
    setForm({
      action: "saveAs",
      path,
      value: path.startsWith("\0untitled:") ? "" : path,
      closeAfter,
      remainingDrafts,
    });
  };
  const saveFile = (path = activePath) => {
    const document = documentsRef.current.find((item) => item.path === path);
    if (!document) return Promise.resolve(false);
    if (document.activity?.save) {
      return document.activity.save(activityContext).then(
        () => true,
        (error: unknown) => {
          notify(String(error), true);
          return false;
        },
      );
    }
    if (document.untitled) {
      startSaveAs(document.path);
      return Promise.resolve(false);
    }
    return saveFiles([document.path]);
  };
  const saveAll = async () => {
    const pending = documentsRef.current.filter((item) => isDocumentDirty(item));
    const named = pending.filter((item) => !item.untitled).map((item) => item.path);
    if (named.length) await saveFiles(named);
    const [first, ...remaining] = pending.filter((item) => item.untitled);
    if (first)
      startSaveAs(
        first.path,
        false,
        remaining.map((item) => item.path),
      );
  };
  useEffect(() => {
    if (!autoSave || !canSaveAll) return;
    const pending = documents.filter((item) => {
      const failed = failedAutoSaves.current.get(item.path);
      return (
        item.version &&
        isDocumentDirty(item) &&
        (failed?.version !== item.version ||
          failed.content !== item.content ||
          failed.formatChange !== item.formatChange)
      );
    });
    if (!pending.length) return;
    const timer = setTimeout(
      () =>
        void saveFiles(
          pending.map((item) => item.path),
          true,
        ),
      1000,
    );
    return () => clearTimeout(timer);
  }, [autoSave, canSaveAll, documents]);
  const rereadFile = async (path: string) => {
    const original = documentsRef.current.find((item) => item.path === path);
    if (!original || original.untitled || isObjectDocument(original)) return;
    const read = fileReads.current.begin(path);
    try {
      const file = await api<FilePreview>(
        `/api/file?path=${encodeURIComponent(path)}`,
        undefined,
        read.signal,
      );
      if (!read.isCurrent()) return;
      if (!file.previewable && isDocumentDirty(original))
        throw new Error(file.reason ?? t("磁盘版本无法作为文本读取。"));
      const snapshot = fileDocumentSnapshot(path, file);
      setDocuments((previous) =>
        read.update(previous, (items) =>
          items.map((item) =>
            item.path === path &&
            item.content === original.content &&
            item.formatChange === original.formatChange &&
            item.version === original.version
              ? { ...item, ...snapshot, location: undefined }
              : item,
          ),
        ),
      );
    } catch (error) {
      if (!read.isCurrent()) return;
      if (!isDocumentDirty(original))
        setDocuments((previous) =>
          read.update(previous, (items) =>
            items.map((item) =>
              item.path === path && !isDocumentDirty(item)
                ? { ...item, error: String(error) }
                : item,
            ),
          ),
        );
      notify(String(error), true);
    } finally {
      read.finish();
    }
  };
  const visibleFilePaths = JSON.stringify([
    ...new Set(
      editorGroups
        .filter(
          (group) =>
            group.id !== primaryEditorGroup ||
            (documentActive && !settingsActive && !searchEditorActive && !diffActive),
        )
        .map((group) => group.activePath)
        .filter((path): path is string => !!path && !path.startsWith("\0")),
    ),
  ]);
  useEffect(() => {
    const paths: string[] = JSON.parse(visibleFilePaths);
    let closed = false;
    let polling = false;
    const cancelReads = new Map<string, () => void>();
    let timer: ReturnType<typeof setTimeout>;
    const pollPath = async (path: string) => {
      const original = documentsRef.current.find((item) => item.path === path);
      if (fileWriteInFlight.current || !original || original.loading || isDocumentDirty(original))
        return;
      const read = fileReads.current.beginRefresh(path);
      if (!read) return;
      cancelReads.set(path, read.cancel);
      try {
        const file = await api<FilePreview & { status?: "unchanged" }>(
          `/api/file?${new URLSearchParams({ path, revision: original.error ? "" : (original.pollRevision ?? "") })}`,
          undefined,
          read.signal,
        );
        if (closed || !read.isCurrent() || file.status === "unchanged") return;
        fileDocumentSnapshot(path, file);
        setDocuments((previous) =>
          read.update(previous, (items) =>
            items.map((item) =>
              item.path === path ? refreshedFileDocument(item, file, original.version) : item,
            ),
          ),
        );
      } catch (error) {
        if (!closed && read.isCurrent())
          setDocuments((previous) =>
            read.update(previous, (items) =>
              items.map((item) =>
                item.path === path && !isDocumentDirty(item) && item.version === original.version
                  ? { ...item, error: String(error), loading: false }
                  : item,
              ),
            ),
          );
      } finally {
        read.finish();
      }
    };
    const pageVisible = () => document.visibilityState !== "hidden";
    const poll = async () => {
      if (closed || polling || !pageVisible()) return;
      clearTimeout(timer);
      polling = true;
      try {
        await Promise.all(paths.map(pollPath));
      } finally {
        polling = false;
        if (!closed && pageVisible()) timer = setTimeout(() => void poll(), 2000);
      }
    };
    const visibilityChanged = () => {
      clearTimeout(timer);
      void poll();
    };
    document.addEventListener("visibilitychange", visibilityChanged);
    void poll();
    return () => {
      closed = true;
      document.removeEventListener("visibilitychange", visibilityChanged);
      for (const cancel of cancelReads.values()) cancel();
      clearTimeout(timer);
    };
  }, [api, visibleFilePaths]);
  const focusSurvivingGroup = (groups: EditorGroup[]) => {
    if (!groups[0].views.length && focusedGroupRef.current === primaryEditorGroup) {
      if (settingsOpen) setSettingsActive(true);
      else if (searchDocumentOpen) {
        setSearchEditorActive(true);
        setDocumentActive(true);
      } else if (!diffActive && domainTabsOpenRef.current) activateDomain();
    }
    const primaryEmpty =
      !groups[0].views.length &&
      !settingsOpen &&
      !searchDocumentOpen &&
      !diffActive &&
      !domainTabsOpenRef.current;
    const survivor = groups.find((group) => group.id !== primaryEditorGroup && group.views.length);
    if (primaryEmpty && survivor) focusGroup(survivor.id);
    else if (!groups.some((group) => group.id === focusedGroupRef.current))
      focusGroup(primaryEditorGroup);
  };
  const removeDocument = (path: string) => {
    const nextGroups = removeEditorDocument(groupsRef.current, path);
    focusSurvivingGroup(nextGroups);
    groupsRef.current = nextGroups;
    setEditorGroups(nextGroups);
    fileReads.current.invalidate(path);
    failedAutoSaves.current.delete(path);
    if (
      path.startsWith("\0untitled:") ||
      path === "\0extension-details" ||
      path.startsWith("\0activity:")
    ) {
      setHistory(({ entries, index }) => ({
        entries: entries.filter((entry) => entry !== path),
        index: entries.slice(0, index + 1).filter((entry) => entry !== path).length - 1,
      }));
    }
    const nextDocuments = documentsRef.current.filter((item) => item.path !== path);
    documentsRef.current = nextDocuments;
    setDocuments(nextDocuments);
    if (activePath === path && nextDocuments.length === 0) {
      if (settingsOpen) setSettingsActive(true);
      else if (searchDocumentOpen) setSearchEditorActive(true);
      else if (domainTabsOpenRef.current) activateDomain();
    }
    setClosePath(undefined);
  };
  const finishClosingTab = (close: () => void) => {
    close();
    setCloseFocusRequest((request) => request + 1);
  };
  const closeFileView = (path: string, groupId: string, remember = true) => {
    const view = groupsRef.current
      .find((group) => group.id === groupId)
      ?.views.find((item) => item.path === path);
    // Reopening a file reads the saved contents. Closing a draft explicitly discards it.
    if (remember && view && !path.startsWith("\0"))
      setClosedEditors((previous) =>
        [view, ...previous.filter((item) => item.path !== path)].slice(0, 20),
      );
    const nextGroups = closeEditorView(groupsRef.current, groupId, path);
    finishClosingTab(() => {
      if (editorViewCount(nextGroups, path) === 0) removeDocument(path);
      else {
        focusSurvivingGroup(nextGroups);
        groupsRef.current = nextGroups;
        setEditorGroups(nextGroups);
      }
    });
  };
  const finishPendingClose = (accepted: boolean) => {
    const pending = pendingClose.current;
    pendingClose.current = undefined;
    setClosePath(undefined);
    if (!pending) return;
    if (accepted) closeFileView(pending.path, pending.groupId);
    pending.resolve(accepted);
  };
  const closeFileTab = (path: string, groupId = focusedGroupRef.current): Promise<boolean> => {
    if (
      !groupsRef.current
        .find((group) => group.id === groupId)
        ?.views.some((view) => view.path === path)
    )
      return Promise.resolve(true);
    if (pendingClose.current) return Promise.resolve(false);
    focusGroup(groupId);
    const document = documentsRef.current.find((item) => item.path === path);
    if (editorViewCount(groupsRef.current, path) === 1 && document && isDocumentDirty(document)) {
      setClosePath(path);
      return new Promise((resolve) => {
        pendingClose.current = { path, groupId, resolve };
      });
    }
    closeFileView(path, groupId);
    return Promise.resolve(true);
  };
  const closeSearchTab = (restore = true) =>
    finishClosingTab(() => {
      setSearchDocumentOpen(false);
      setSearchEditorActive(false);
      if (!restore) return;
      if (groupsRef.current[0].activePath) {
        focusGroup(primaryEditorGroup);
        setDocumentActive(true);
      } else if (settingsOpen) {
        setSettingsActive(true);
      } else if (diffActive) {
        setDocumentActive(true);
      } else if (domainTabsOpenRef.current) {
        activateDomain();
      } else if (groupsRef.current[1]) {
        focusGroup(groupsRef.current[1].id);
      }
    });
  const closeDiffTab = (restore = true) =>
    finishClosingTab(() => {
      setDiffActive(false);
      if (!restore) return;
      if (groupsRef.current[0].activePath) {
        focusGroup(primaryEditorGroup);
        setDocumentActive(true);
      } else if (settingsOpen) {
        setSettingsActive(true);
      } else if (searchDocumentOpen) {
        setSearchEditorActive(true);
        setDocumentActive(true);
      } else if (domainTabsOpenRef.current) {
        activateDomain();
      } else if (groupsRef.current[1]) {
        focusGroup(groupsRef.current[1].id);
      }
    });
  const closeSettingsTab = (restore = true) =>
    finishClosingTab(() => {
      setSettingsOpen(false);
      setSettingsActive(false);
      if (!restore) return;
      if (groupsRef.current[0].activePath) {
        focusGroup(primaryEditorGroup);
        setDocumentActive(true);
      } else if (searchDocumentOpen) {
        setSearchEditorActive(true);
        setDocumentActive(true);
      } else if (diffActive) {
        setDocumentActive(true);
      } else if (domainTabsOpenRef.current) {
        activateDomain();
      } else if (groupsRef.current[1]) {
        focusGroup(groupsRef.current[1].id);
      }
    });
  useEffect(() => {
    if (!closeRequest || !canClose) return;
    if (activeTab === "settings") closeSettingsTab();
    if (activeTab === "search") closeSearchTab();
    if (activeTab === "diff") closeDiffTab();
    if (activeTab === "source" && activePath) closeFileTab(activePath);
  }, [closeRequest]);
  useEffect(() => {
    if (saveRequest && canSave) void saveFile();
  }, [saveRequest]);
  useEffect(() => {
    const handler = (event: KeyboardEvent) => {
      if (
        getStudioHost().workspace.setMenu ||
        event.defaultPrevented ||
        event.isComposing ||
        event.keyCode === 229
      )
        return;
      if (!(event.metaKey || event.ctrlKey) || event.altKey) return;
      if (event.target instanceof Element && event.target.closest('[aria-modal="true"]')) return;
      if (!event.shiftKey && event.key.toLowerCase() === "s" && activeTab === "source") {
        event.preventDefault();
        if (canSave) void saveFile();
      }
      const item = event.shiftKey
        ? coreItems.find(({ shortcutKey }) => shortcutKey === event.key.toUpperCase())
        : undefined;
      if (item) {
        event.preventDefault();
        select(item.id);
        if (item.id === "search") requestAnimationFrame(() => searchInput.current?.focus());
      }
    };
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [activeTab, canSave, activePath, documents, select]);
  const moveDocument = (previousPath: string, nextPath: string, file?: FilePreview) => {
    fileReads.current.invalidate(previousPath);
    failedAutoSaves.current.delete(previousPath);
    const sourceModel = sourceModels.get(previousPath);
    if (sourceModel) {
      sourceModels.delete(previousPath);
      sourceModels.set(nextPath, sourceModel);
    }
    setDiagnostics((items) =>
      items.map((item) => (item.path === previousPath ? { ...item, path: nextPath } : item)),
    );
    setEditorGroups((groups) => renameEditorDocument(groups, previousPath, nextPath));
    setDocuments((previous) =>
      previous.map((item) =>
        item.path === previousPath
          ? {
              ...item,
              path: nextPath,
              untitled: undefined,
              ...(file ? fileDocumentSnapshot(nextPath, file) : {}),
            }
          : item,
      ),
    );
    setHistory((previous) => ({
      ...previous,
      entries: previous.entries.map((path) => (path === previousPath ? nextPath : path)),
    }));
  };
  const submitFileOperation = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!form || fileWriteInFlight.current) return;
    if (
      form.action !== "saveAs" &&
      documentsRef.current.some((item) => item.path === form.path && isDocumentDirty(item))
    ) {
      setFormError(t("请先保存或关闭该文件的未保存编辑。"));
      return;
    }
    fileWriteInFlight.current = true;
    setBusy(true);
    setFormError("");
    try {
      if (form.action === "saveAs") {
        const source = documentsRef.current.find((item) => item.path === form.path);
        if (!source) return;
        const saved = await api<FilePreview>("/api/file", {
          action: "create_text",
          path: form.value,
          content: source.content,
          ...(editorTextFormat(source).lineEnding === "CRLF" && { lineEnding: "CRLF" }),
          ...(editorTextFormat(source).encoding === "utf8bom" && { encoding: "utf8bom" }),
        });
        const current = documentsRef.current.find((item) => item.path === source.path);
        const canReplaceTab =
          current?.content === source.content && current?.formatChange === source.formatChange;
        if (canReplaceTab) {
          if (form.closeAfter) finishPendingClose(true);
          else moveDocument(source.path, saved.path, saved);
        } else if (form.closeAfter) finishPendingClose(false);
        setForm(undefined);
        await reload();
        if (!form.closeAfter || !canReplaceTab) await openFile(saved.path, { focus: true });
        const [next, ...remaining] = form.remainingDrafts ?? [];
        if (next) startSaveAs(next, false, remaining);
        notify(t("文件已保存"));
        return;
      }
      let version;
      if (
        ["rename", "delete"].includes(form.action) &&
        listing.files.some((file) => file.path === form.path)
      ) {
        const file = await api<FilePreview>(`/api/file?path=${encodeURIComponent(form.path)}`);
        if (!file.version) throw new Error(t("无法读取文件版本，请刷新后重试。"));
        version = file.version;
      }
      await api("/api/file", {
        action: form.action,
        path: form.path,
        target: form.value,
        version,
      });
      if (form.action === "delete") removeDocument(form.path);
      else if (form.action === "rename") {
        const originals = documentsRef.current.filter(
          (item) => item.path === form.path || item.path.startsWith(`${form.path}/`),
        );
        for (const item of originals)
          moveDocument(item.path, form.value + item.path.slice(form.path.length));
      }
      setForm(undefined);
      setSelected("");
      await reload();
      if (form.action === "rename" && !listing.directories.includes(form.path))
        await openFile(form.value);
    } catch (error) {
      setFormError(String(error));
    } finally {
      fileWriteInFlight.current = false;
      setBusy(false);
    }
  };
  const scmAction = async (action: string, entry?: GitEntry) => {
    setBusy(true);
    setGitError("");
    try {
      const next = await api<GitStatus>("/api/scm", {
        action,
        path: entry?.path,
        scope: gitScope,
        snapshot: gitStatus?.snapshot,
        message,
      });
      setGitStatus(next);
      if (action === "discard" && entry) {
        const path = gitPathInProject(entry.path, next.project_prefix);
        if (path !== undefined) {
          removeDocument(path);
        }
      }
      if (action === "commit") {
        setMessage("");
        notify(t("已创建本地提交"));
      }
      // An open diff describes the previous index/worktree; close it after a mutation.
      setDiffActive(false);
      setDiff(undefined);
      diffSequence.current += 1;
      await reload();
    } catch (error) {
      setGitError(String(error));
      await readGit();
    } finally {
      setBusy(false);
    }
  };
  const openScmDiff = async (url: string) => {
    setSettingsActive(false);
    setSearchEditorActive(false);
    const sequence = ++diffSequence.current;
    focusGroup(primaryEditorGroup);
    setDocumentActive(true);
    setDiffActive(true);
    setDiff(undefined);
    setDiffError("");
    setDiffLoading(true);
    try {
      const result = await api<GitDiff>(url);
      if (sequence === diffSequence.current) setDiff(result);
    } catch (error) {
      if (sequence === diffSequence.current) setDiffError(String(error));
    } finally {
      if (sequence === diffSequence.current) setDiffLoading(false);
    }
  };
  const openSearchDocuments = useMemo(
    () =>
      documents
        .filter((doc) => !isObjectDocument(doc) && !doc.loading && !doc.error && !doc.reason)
        .map((doc) => ({
          path: doc.path,
          name: doc.untitled,
          content: doc.content,
          dirty: isDocumentDirty(doc) || !!doc.untitled,
        })),
    [documents],
  );
  const codeSearch = useCodeSearch({
    hasWorkspace: true,
    api,
    revision: state.project.revision,
    generation: searchGeneration,
    inputRef: searchInput,
    openDocuments: openSearchDocuments,
    onOpenFile: (path, match) => void openFile(path, { location: match, fromDiskSearch: true }),
    onReplaceOpenDocument: (path, content) => {
      setDocuments((previous) =>
        previous.map((item) => (item.path === path ? { ...item, content } : item)),
      );
    },
    onOpenEditor: () => {
      setSettingsActive(false);
      setSearchDocumentOpen(true);
      focusGroup(primaryEditorGroup);
      setSearchEditorActive(true);
      setDocumentActive(true);
      setDiffActive(false);
    },
    onChanged: async (paths) => {
      await reload();
      for (const path of paths)
        if (documentsRef.current.some((item) => item.path === path && !isDocumentDirty(item)))
          await rereadFile(path);
    },
    hasDirtyFile: (path) =>
      documentsRef.current.some((item) => item.path === path && isDocumentDirty(item)),
    dirty,
    gitEntries:
      gitStatus?.entries.flatMap((entry) => {
        const path = gitPathInProject(entry.path, gitStatus.project_prefix);
        return path === undefined ? [] : [{ ...entry, path }];
      }) ?? [],
    notify,
  });
  const moduleDirectories = useMemo(() => {
    const map = new Map<string, string>();
    for (const entry of designIndex?.library ?? []) {
      if (entry.folder) map.set(toWorkspacePath(entry.folder), entry.definition);
    }
    return map;
  }, [designIndex?.library, toWorkspacePath]);
  const tree = useMemo(
    () =>
      visibleFileTree(listing, expanded).map((entry) =>
        entry.directory && moduleDirectories.has(entry.path)
          ? { ...entry, icon: "module", opensDocument: true }
          : entry,
      ),
    [listing, expanded, moduleDirectories],
  );
  useEffect(() => {
    if (!activityRequest) return;
    select(activityRequest.id);
    if (activityRequest.id === "search") codeSearch.focus(activityRequest.replace);
  }, [activityRequest?.token]);
  const focusTreePath = (path: string) => {
    setSelected(path);
    if (!path) (workspaceOpen ? projectRootRef : workspaceToggleRef).current?.focus();
    else setTreeFocusRequest({ path, token: ++explorerFocusSequence.current });
  };
  const revealDirectory = (path: string) => {
    setWorkspaceOpen(true);
    setRootOpen(true);
    const toOpen: string[] = [];
    const parts = path.split("/").filter(Boolean);
    while (parts.length) {
      toOpen.push(parts.join("/"));
      parts.pop();
    }
    setExpanded((previous) => {
      const next = new Set(previous);
      for (const dir of toOpen) next.add(dir);
      return next;
    });
    if (toOpen.length) {
      void readFiles(new Set([...expandedRef.current, ...toOpen]));
    }
  };
  const startCreation = (action: "create" | "mkdir", path = selected) => {
    if (busy) return;
    const parent = explorerCreationParent(listing, path);
    select("explorer");
    revealDirectory(parent);
    setTreeFocusRequest(undefined);
    setCreation((previous) => ({
      action,
      parent,
      value: previous?.value ?? "",
      focus: ++explorerFocusSequence.current,
    }));
  };
  const submitCreation = async () => {
    if (!creation || fileWriteInFlight.current) return;
    const name = creation.value;
    let error = "";
    if (!name.trim()) error = t("请输入名称。");
    else if (
      name !== name.trim() ||
      name === "." ||
      name === ".." ||
      /[/\\]/.test(name) ||
      Array.from(name).some(
        (character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127,
      )
    )
      error = t("请输入有效名称，不能包含路径分隔符、控制字符或首尾空格。");
    const path = creation.parent ? `${creation.parent}/${name}` : name;
    if (
      !error &&
      (listing.directories.includes(path) || listing.files.some((file) => file.path === path))
    )
      error = t("同名文件或文件夹已存在，请使用其他名称。");
    if (error) {
      setCreation({ ...creation, error, focus: ++explorerFocusSequence.current });
      return;
    }
    fileWriteInFlight.current = true;
    setBusy(true);
    setCreating(true);
    try {
      await api("/api/file", { action: creation.action, path });
      setCreation(undefined);
      await reload();
      if (creation.action === "create") await openFile(path, { focus: true });
      else {
        revealDirectory(path);
        focusTreePath(path);
      }
    } catch (error) {
      setCreation({ ...creation, error: String(error), focus: ++explorerFocusSequence.current });
    } finally {
      fileWriteInFlight.current = false;
      setBusy(false);
      setCreating(false);
    }
  };
  const cancelCreation = () => {
    if (creating) return;
    const parent = creation?.parent ?? "";
    setCreation(undefined);
    focusTreePath(parent);
  };
  const collapseExplorer = () => {
    if (busy) return;
    setExpanded(new Set());
    setRootOpen(false);
    setTreeFocusRequest(undefined);
    // A nonempty draft survives hiding the tree and can be resumed by reopening its parent.
    focusTreePath("");
  };
  const startForm = (action: "rename" | "delete", path = selected) => {
    setFormError("");
    setForm({
      action,
      path,
      value: path,
    });
  };
  const openOutputInEditor = (title: string, content: string) => {
    const number = ++untitledSequence.current;
    const path = `\0untitled:${number}`;
    setDocuments((previous) => [
      ...previous,
      { path, untitled: title, saved: content, content, version: "" },
    ]);
    const groupId = implicitGroup();
    focusGroup(groupId);
    setSourceFocus({ path, groupId, origin: document.activeElement });
    if (groupId === primaryEditorGroup) {
      setSettingsActive(false);
      setSearchEditorActive(false);
      setDiffActive(false);
      setDocumentActive(true);
    }
    setActivePath(path, groupId);
    setHistory((previous) => visitDocument(previous, path));
  };
  const openOutputInNewWindow = (title: string, content: string) => {
    const number = ++untitledSequence.current;
    const path = `\0untitled:${number}`;
    const file: Document = { path, untitled: title, saved: content, content, version: "" };
    const view: EditorView = { path, presentation: "source", transient: false };
    openEditorWindow(
      "project",
      { document: file, view, project: state.project.path },
      undefined,
      notify,
    );
  };
  const newUntitled = () => {
    const number = ++untitledSequence.current;
    const path = `\0untitled:${number}`;
    setDocuments((previous) => [
      ...previous,
      { path, untitled: t("未命名-{0}", { 0: number }), saved: "", content: "", version: "" },
    ]);
    const groupId = implicitGroup();
    focusGroup(groupId);
    setSourceFocus({ path, groupId, origin: document.activeElement });
    if (groupId === primaryEditorGroup) {
      setSettingsActive(false);
      setSearchEditorActive(false);
      setDiffActive(false);
      setDocumentActive(true);
    }
    setActivePath(path, groupId);
    setHistory((previous) => visitDocument(previous, path));
  };
  useEffect(() => {
    if (!editorMenuRequest || isEditorGroupCommand(editorMenuRequest.id)) return;
    const { id } = editorMenuRequest;
    if (closeDisabled) return;
    if (id === "help.shortcuts") setShowShortcuts(true);
    else if (id === "scene.fullscreen" && canBrowseScene && activePath)
      toggleSceneFullscreen(focusedGroup, activePath);
    else if (id === "scene.focus" && canBrowseScene && activePath)
      requestSceneFocus(focusedGroup, activePath, true);
    else if (id === "file.new") startCreation("create");
    else if (id === "file.untitled") newUntitled();
    else if (id === "file.saveAll" && canSaveAll) void saveAll();
    else if (id === "editor.gotoLine" && canReadSource)
      setLinePrompt({ path: active.path, input: "" });
    else if (id === "file.saveAs" && canSaveAs) startSaveAs(active.path);
    else if (id === "file.revert" && canRevert) {
      if (!isDocumentDirty(active)) void rereadFile(active.path);
      else setRevertPath(active.path);
    } else if (
      canReadSource &&
      isSourceEditCommand(id) &&
      (canEditSource ||
        ["editor.find", "editor.selectAll", "editor.nextMatch", "editor.allMatches"].includes(id))
    ) {
      runSourceEditCommand(active.path, sourceModels, id, focusedGroup);
    }
  }, [editorMenuRequest]);
  const explorerActions = (path: string): NavigatorMenuItem[] => {
    const entry = tree.find((item) => item.path === path);
    const reference: AgentContextReference =
      !path || entry?.directory
        ? { kind: "directory", path: path || ".", label: entry?.name ?? state.project.name }
        : { kind: "file", path };
    const discoveredTarget =
      entry?.directory && path
        ? discoveredProjects.find((project) => project.path === path)
        : undefined;
    const projectItems: NavigatorMenuItem[] = discoveredTarget
      ? [
          ...(projectRelativePath !== discoveredTarget.path &&
          getStudioHost().workspace.selectProject
            ? [
                {
                  label: t("设为当前 Texsys 项目"),
                  icon: "system",
                  separator: true,
                  run: projectBusy
                    ? undefined
                    : () => void selectActiveProject(discoveredTarget.path),
                },
              ]
            : []),
          ...(getStudioHost().workspace.openSubproject
            ? [
                {
                  label: t("在新窗口打开此项目"),
                  icon: "window",
                  separator: projectRelativePath === discoveredTarget.path,
                  run: projectBusy
                    ? undefined
                    : () => void openSubprojectWindow(discoveredTarget.path, true),
                },
              ]
            : []),
        ]
      : [];
    return [
      {
        label: t("添加到对话"),
        icon: "plus",
        run: () => addAgentContext(reference),
      },
      ...projectItems,
      {
        label: t("新建文件…"),
        icon: "new-file",
        run: busy ? undefined : () => startCreation("create", path),
      },
      {
        label: t("新建文件夹…"),
        icon: "new-folder",
        run: busy ? undefined : () => startCreation("mkdir", path),
      },
      { label: t("刷新"), icon: "refresh", run: busy ? undefined : () => void reload() },
      {
        label: t("折叠所有文件夹"),
        icon: "collapse",
        run: busy ? undefined : collapseExplorer,
      },
      {
        label: t("重命名…"),
        icon: "edit",
        shortcut: ["F2"],
        separator: true,
        run: busy || !path ? undefined : () => startForm("rename", path),
      },
      {
        label: t("删除…"),
        icon: "trash",
        run: busy || !path ? undefined : () => startForm("delete", path),
      },
    ];
  };
  useEffect(() => {
    setExplorerMenu(undefined);
    setHeadingMenu(undefined);
  }, [activity, layout.sidebarOpen]);
  const openSidebarHeadingMenu = (
    heading: SidebarHeading,
    event: React.MouseEvent<HTMLElement> | React.KeyboardEvent<HTMLElement>,
  ) => {
    const keyboard = "key" in event;
    if (keyboard && event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
    event.preventDefault();
    event.stopPropagation();
    const button =
      event.target instanceof Element ? event.target.closest<HTMLButtonElement>("button") : null;
    const anchor =
      button && !button.disabled
        ? button
        : heading === "panel" || heading === "scm"
          ? event.currentTarget
          : (event.currentTarget.querySelector("button") ?? event.currentTarget);
    anchor.focus({ preventScroll: true });
    const { left, bottom } = anchor.getBoundingClientRect();
    setHeadingMenu({
      heading,
      x: keyboard ? left : event.clientX,
      y: keyboard ? bottom : event.clientY,
      anchor,
    });
  };
  const sidebarHeadingEvents = (heading: SidebarHeading): React.HTMLAttributes<HTMLElement> => ({
    onContextMenu: (event) => openSidebarHeadingMenu(heading, event),
    onKeyDown: (event) => openSidebarHeadingMenu(heading, event),
  });
  const requiredFolders = t("文件夹是必需的视图。");
  const toggleOpenEditors = () =>
    changeLayout({ explorerOpenEditors: !layout.explorerOpenEditors });
  const explorerViewActions: NavigatorMenuItem[] = [
    {
      label: t("打开的编辑器"),
      checkbox: true,
      checked: !!layout.explorerOpenEditors,
      run: toggleOpenEditors,
    },
    { label: t("文件夹"), checkbox: true, checked: true, reason: requiredFolders },
    {
      label: t("大纲"),
      checkbox: true,
      checked: layout.explorerOutline !== false,
      run: () => changeLayout({ explorerOutline: layout.explorerOutline === false }),
    },
    {
      label: t("时间线"),
      checkbox: true,
      checked: layout.explorerTimeline !== false,
      run: () => changeLayout({ explorerTimeline: layout.explorerTimeline === false }),
    },
  ];
  const explorerTitleActions: NavigatorMenuItem[] = explorerViewActions;
  const showOutline = layout.explorerOutline !== false;
  const showTimeline = layout.explorerTimeline !== false;
  const outlineDocument =
    active && !isObjectDocument(active) && !active.loading && !active.error && !active.reason
      ? { name: active.path.split("/").pop() ?? active.path, value: active.content }
      : undefined;
  const timelinePath =
    active &&
    !active.untitled &&
    !isObjectDocument(active) &&
    !active.loading &&
    !active.error &&
    !active.reason
      ? active.path
      : undefined;
  const timelineRepoPath = timelinePath
    ? gitStatus?.project_prefix
      ? gitStatus.project_prefix + "/" + timelinePath
      : timelinePath
    : undefined;
  const explorerSectionActions = (heading: "workspace" | "editors"): NavigatorMenuItem[] => [
    heading === "workspace"
      ? { label: t("隐藏“文件夹”"), reason: requiredFolders }
      : { label: t("隐藏“打开的编辑器”"), run: toggleOpenEditors },
    ...explorerViewActions.map((item, index) =>
      index === 0 ? { ...item, separator: true } : item,
    ),
  ];
  const showScmRepositories = layout.scmRepositories === true;
  const showScmChanges = layout.scmChanges !== false;
  const showScmGraph = layout.scmGraph !== false;
  const scmViewActions: NavigatorMenuItem[] = [
    {
      label: t("存储库"),
      checkbox: true,
      checked: showScmRepositories,
      run: () => changeLayout({ scmRepositories: !showScmRepositories }),
    },
    {
      label: t("更改"),
      checkbox: true,
      checked: showScmChanges,
      run: () => changeLayout({ scmChanges: !showScmChanges }),
    },
    {
      label: t("图谱"),
      checkbox: true,
      checked: showScmGraph,
      run: () => changeLayout({ scmGraph: !showScmGraph }),
    },
  ];
  const refreshScm = () => {
    void readGit();
    setGitRefreshGeneration((value) => value + 1);
  };
  const changeScmScope = (scope: "project" | "repository") => {
    if (scope === gitScope) return;
    gitReadSequence.current += 1;
    diffSequence.current += 1;
    setGitStatus(undefined);
    setGitScope(scope);
    setDiffActive(false);
  };
  const extensions = useExtensionActivity({
    active: activity === "extensions" && layout.sidebarOpen,
    api,
    layout,
    changeLayout,
    notify,
    plugins: state.plugins,
    activeDocument: activeTab === "source" ? active?.extension : undefined,
    openDocument: (extension) => {
      const path = "\0extension-details";
      setDocuments((previous) =>
        previous.some((item) => item.path === path)
          ? previous.map((item) => (item.path === path ? { ...item, extension } : item))
          : [...previous, { path, extension, saved: "", content: "", version: "" }],
      );
      focusGroup(primaryEditorGroup);
      setSettingsActive(false);
      setSearchEditorActive(false);
      setDiffActive(false);
      setActivePath(path, primaryEditorGroup);
      setDocumentActive(true);
      setHistory((previous) => visitDocument(previous, path));
    },
    recommendInWorkspace: async (id) => {
      if (
        documentsRef.current.some(
          (item) => item.path === recommendationPath && (item.loading || isDocumentDirty(item)),
        )
      ) {
        throw new Error(t("请先保存工作区推荐文件的修改。"));
      }
      const result = await api<{ ids: string[]; workspace: string[] }>(
        "/api/extensions/recommendations",
        { id },
      );
      const recommendation = documentsRef.current.find((item) => item.path === recommendationPath);
      if (recommendation && !isDocumentDirty(recommendation)) void rereadFile(recommendationPath);
      void readFiles();
      void readGit();
      return result;
    },
  });
  const sidebarActions =
    activity === "search" ? (
      codeSearch.actions
    ) : activity === "explorer" ? (
      <NavigatorMenu key="explorer" label={t("资源管理器更多操作")} items={explorerTitleActions} />
    ) : activity === "scm" ? (
      <NavigatorMenu key="scm" label={t("源代码管理视图")} items={scmViewActions} />
    ) : activity === "extensions" ? (
      extensions.actions
    ) : activity === "library" && projectReady ? (
      <>
        <Tool label={t("添加库目录…")} icon="new-folder" onClick={() => setLibraryDialog(true)} />
        <Tool
          label={t("刷新母版库")}
          icon="refresh"
          onClick={() => setLibraryRevision((value) => value + 1)}
        />
      </>
    ) : contributed ? (
      <Tool
        label={t("打开 {0}", { 0: t(contributed.label) })}
        icon="preview"
        onClick={() => openActivity(contributed)}
      />
    ) : null;
  const sidebar = (domainTabs: EditorGroupTab[]) => (
    <NavigatorPanel
      className="core-sidebar"
      data-activity={activity}
      title={t(contributed?.label ?? coreSidebarTitles[coreActivity])}
      actions={sidebarActions}
      headingProps={
        activity === "explorer"
          ? { ...sidebarHeadingEvents("panel"), tabIndex: -1 }
          : activity === "scm"
            ? { ...sidebarHeadingEvents("scm"), tabIndex: -1 }
            : activity === "extensions"
              ? extensions.headingProps
              : undefined
      }
    >
      <NavigatorPage
        hidden={activity !== "explorer"}
        aria-label={t("资源管理器内容")}
        onPointerDown={(event) => {
          if (!creation || creating || event.button !== 0) return;
          const target = event.target;
          if (
            target === event.currentTarget ||
            target === explorerRef.current ||
            (target instanceof HTMLElement && target.classList.contains("core-file-tree"))
          ) {
            event.preventDefault();
            cancelCreation();
          }
        }}
      >
        <div className="core-explorer">
          <SidePaneContainer
            panes={[
              ...(layout.explorerOpenEditors
                ? [
                    {
                      id: "editors",
                      title: t("打开的编辑器"),
                      open: openEditorsExpanded,
                      onOpenChange: setOpenEditorsExpanded,
                      preferredHeight: 150,
                      minBodyHeight: 48,
                      bodyId: openEditorsId,
                      bodyClassName: "core-open-editors",
                      headerProps: sidebarHeadingEvents("editors"),
                      body: renderOpenedEditors(domainTabs),
                    } satisfies SidePaneDescriptor,
                  ]
                : []),
              {
                id: "workspace",
                title: t("工作区"),
                open: workspaceOpen,
                onOpenChange: setWorkspaceOpen,
                defaultWeight: 3,
                minBodyHeight: 72,
                alwaysShowActions: true,
                toggleRef: workspaceToggleRef,
                bodyId: workspaceTreeId,
                bodyRef: explorerRef,
                bodyClassName: "core-explorer-tree",
                headerProps: sidebarHeadingEvents("workspace"),
                actions: (
                  <NavigatorToolbar
                    className="core-workspace-tools"
                    role="toolbar"
                    aria-label={t("项目文件操作")}
                  >
                    <Tool
                      label={t("新建文件")}
                      icon="new-file"
                      onClick={() => startCreation("create")}
                      disabled={busy}
                    />
                    <Tool
                      label={t("新建文件夹")}
                      icon="new-folder"
                      onClick={() => startCreation("mkdir")}
                      disabled={busy}
                    />
                    <Tool
                      label={t("刷新资源")}
                      icon="refresh"
                      onClick={() => void reload()}
                      disabled={busy}
                    />
                    <Tool
                      label={t("全部折叠")}
                      icon="collapse"
                      onClick={collapseExplorer}
                      disabled={busy}
                    />
                  </NavigatorToolbar>
                ),
                body: (
                  <>
                    {listingError && (
                      <p className="core-error" role="alert">
                        {listingError}
                      </p>
                    )}
                    {loadingFiles && !listing.files.length && (
                      <p className="core-hint">{t("正在读取文件…")}</p>
                    )}
                    <ExplorerTree
                      entries={tree}
                      root={{
                        name: state.project.name,
                        expanded: rootOpen,
                        toggle: () => setRootOpen(!rootOpen),
                        ref: projectRootRef,
                      }}
                      expanded={expanded}
                      selected={selected}
                      dirtyPaths={
                        new Set(
                          documents
                            .filter((document) => isDocumentDirty(document))
                            .map((document) => document.path),
                        )
                      }
                      select={setSelected}
                      toggle={(path) => {
                        const opening = !expanded.has(path);
                        setExpanded((previous) => {
                          const next = new Set(previous);
                          if (next.has(path)) next.delete(path);
                          else next.add(path);
                          return next;
                        });
                        if (opening) void loadDirectory(path);
                      }}
                      open={(path, keyboard) => {
                        const definition = moduleDirectories.get(path);
                        if (definition) openDesign({ definition }, "model");
                        else void openFile(path, { focus: keyboard });
                      }}
                      contextMenu={(path, x, y) => setExplorerMenu({ path, x, y })}
                      dragAgentContext
                      rename={() => startForm("rename")}
                      remove={() => startForm("delete")}
                      creation={creation}
                      creating={creating}
                      changeCreation={(value) =>
                        setCreation(
                          (previous) => previous && { ...previous, value, error: undefined },
                        )
                      }
                      submitCreation={() => void submitCreation()}
                      cancelCreation={cancelCreation}
                      focusRequest={treeFocusRequest}
                      focusHandled={() => setTreeFocusRequest(undefined)}
                    />
                    {!loadingFiles && !listing.files.length && !listing.directories.length && (
                      <p className="core-hint">{t("项目中尚无文件，可在上方新建。")}</p>
                    )}
                  </>
                ),
              },
              ...(showOutline
                ? [
                    {
                      id: "outline",
                      title: t("大纲"),
                      open: outlineOpen,
                      onOpenChange: setOutlineOpen,
                      preferredHeight: layout.outlineHeight ?? 260,
                      minBodyHeight: 48,
                      renderPane: (controls) => (
                        <OutlineView
                          document={outlineDocument}
                          cursor={outlineCursor}
                          onNavigate={(range) => {
                            if (active) revealSourceOutline(active.path, sourceModels, range);
                          }}
                          {...controls}
                        />
                      ),
                    } satisfies SidePaneDescriptor,
                  ]
                : []),
              ...(showTimeline
                ? [
                    {
                      id: "timeline",
                      title: t("时间线"),
                      open: timelineOpen,
                      onOpenChange: setTimelineOpen,
                      preferredHeight: layout.timelineHeight ?? 160,
                      minBodyHeight: 48,
                      renderPane: (controls) => (
                        <TimelineView
                          path={timelineRepoPath}
                          api={api}
                          token={gitStatus?.head}
                          onOpen={(id) =>
                            void openScmDiff(
                              `/api/scm/commit?${new URLSearchParams({
                                id,
                                scope: gitScope,
                                ...(timelineRepoPath ? { path: timelineRepoPath } : {}),
                              })}`,
                            )
                          }
                          {...controls}
                        />
                      ),
                    } satisfies SidePaneDescriptor,
                  ]
                : []),
            ]}
            onCommitHeights={(committed) => {
              if (committed.outline !== undefined || committed.timeline !== undefined) {
                changeLayout({
                  ...(committed.outline !== undefined ? { outlineHeight: committed.outline } : {}),
                  ...(committed.timeline !== undefined
                    ? { timelineHeight: committed.timeline }
                    : {}),
                });
              }
            }}
          />
        </div>
      </NavigatorPage>
      <NavigatorPage
        className="core-search"
        hidden={activity !== "search"}
        aria-label={t("全文搜索内容")}
      >
        {codeSearch.sidebar}
      </NavigatorPage>
      <NavigatorPage
        className="core-scm"
        hidden={activity !== "scm"}
        aria-label={t("源代码管理内容")}
      >
        {showScmRepositories && (
          <SidePane
            id="scm-repositories"
            className="scm-repository"
            title={t("存储库")}
            open={gitRepositoryExpanded}
            onOpenChange={setGitRepositoryExpanded}
            bodyId={gitRepositoryId}
            bodyHeight={34}
            fixedHeightPane
            toggleClassName="scm-section-toggle"
          >
            <div className="scm-repository-row">
              <Icon name="repository" size={16} />
              <span title={gitStatus?.repository}>
                {gitStatus?.repository?.split("/").at(-1) ?? state.project.name}
              </span>
              <NavigatorMenu
                label={t("源码管理范围")}
                title={gitScope === "project" ? state.project.path : gitStatus?.repository}
                triggerClassName="scm-scope-trigger"
                triggerDisabled={busy || !gitStatus?.available}
                triggerIcon={
                  <>
                    <span>{t(gitScope === "project" ? "当前项目" : "整个仓库")}</span>
                    <Icon name="scm-chevron" size={13} />
                  </>
                }
                items={[
                  {
                    label: t("当前项目"),
                    checked: gitScope === "project",
                    reason: state.project.path,
                    run: () => changeScmScope("project"),
                  },
                  {
                    label: t("整个仓库"),
                    checked: gitScope === "repository",
                    reason: gitStatus?.repository,
                    run: () => changeScmScope("repository"),
                  },
                ]}
              />
            </div>
          </SidePane>
        )}
        {gitError && (
          <div className="scm-status-error">
            <p className="core-error" role="alert">
              {gitError}
            </p>
            <Tool label={t("刷新源代码管理")} icon="refresh" onClick={refreshScm} disabled={busy} />
          </div>
        )}
        {!gitStatus ? (
          <p className="core-hint">{t("正在读取 Git 状态…")}</p>
        ) : !gitStatus.available ? (
          <SideWelcomeGuide
            summary={t(gitStatus.reason)}
            actions={[
              {
                label: t("初始化 Git 仓库"),
                disabled: busy,
                primary: true,
                onClick: () => void scmAction("init"),
              },
            ]}
          />
        ) : (
          <>
            <SourceControl
              scope={gitScope}
              status={gitStatus}
              active={activity === "scm"}
              activeDiff={diffActive && !settingsActive ? diff : undefined}
              busy={busy}
              dirty={dirty}
              message={message}
              setMessage={setMessage}
              action={scmAction}
              openDiff={(entry, staged) =>
                openScmDiff(
                  `/api/scm/diff?${new URLSearchParams({ path: entry.path, staged: String(staged), scope: gitScope })}`,
                )
              }
              openFile={openFile}
              api={api}
              refreshGeneration={gitRefreshGeneration}
              refresh={refreshScm}
              showChanges={showScmChanges}
              showGraph={showScmGraph}
              graphExpanded={gitGraphExpanded}
              setGraphExpanded={setGitGraphExpanded}
              graphHeight={layout.scmGraphHeight}
              saveGraphHeight={(scmGraphHeight) => changeLayout({ scmGraphHeight })}
              openCommit={(id) =>
                openScmDiff(`/api/scm/commit?${new URLSearchParams({ id, scope: gitScope })}`)
              }
            />
          </>
        )}
      </NavigatorPage>
      <NavigatorPage hidden={activity !== "run"} aria-label={t("运行与验证")}>
        <RunAndVerify
          active={activity === "run" && layout.sidebarOpen}
          projectName={state.project.name}
          projectRevision={state.project.revision}
          files={listing.files.map((item) => item.path)}
          activeFile={activePath ?? undefined}
          api={api}
          openFile={(filePath) => void openFile(filePath)}
          refreshFiles={() => void readFiles()}
          notify={notify}
          runTerminalCommand={(command) => {
            changeLayout({ bottomOpen: true, bottomTab: "terminal" });
            window.dispatchEvent(
              new CustomEvent("texsys:terminal:runCommand", { detail: { command } }),
            );
          }}
        />
      </NavigatorPage>
      {contributed && (
        <NavigatorPage key={contributed.id}>
          <WorkbenchBoundary>
            <contributed.Sidebar {...activityContext} />
          </WorkbenchBoundary>
        </NavigatorPage>
      )}
      {extensions.page}
      {(["library", "instances"] as const).map((mode) => {
        const activeProject = discoveredProjects.find((item) => item.path === projectRelativePath);
        const activeProjectLabel =
          activeProject?.name ??
          (projectRelativePath || state.project.name || discoveredProjects[0]?.name || "");
        const canSelectProject = Boolean(getStudioHost().workspace.selectProject);
        const canOpenWindow = Boolean(
          getStudioHost().workspace.openSubproject && projectRelativePath,
        );
        const projectMenuItems = [
          ...(canSelectProject
            ? discoveredProjects.map((project) => ({
                label:
                  project.path && project.path !== project.name
                    ? `${project.name} (${project.path})`
                    : project.name,
                checked: projectStatus !== "uninitialized" && project.path === projectRelativePath,
                disabled: projectBusy,
                run: () => void selectActiveProject(project.path),
              }))
            : []),
          ...(projectReady || projectStatus === "invalid"
            ? [
                {
                  label: t("打开 texsys.toml"),
                  icon: "file-config",
                  separator: canSelectProject && discoveredProjects.length > 0,
                  run: () => void openFile(toWorkspacePath("texsys.toml")),
                },
              ]
            : []),
          ...(canOpenWindow
            ? [
                {
                  label: t("在新窗口打开"),
                  icon: "external-link",
                  disabled: projectBusy,
                  run: () => void openSubprojectWindow(projectRelativePath, true),
                },
              ]
            : []),
        ];
        const showProjectSelector =
          Boolean(activeProjectLabel) &&
          (discoveredProjects.length > 0 || projectReady || projectStatus === "invalid");
        return (
          <NavigatorPage key={mode} hidden={activity !== mode}>
            <div className="core-design-page">
              {showProjectSelector && (
                <div className="core-project-selector">
                  {projectMenuItems.length > 0 ? (
                    <NavigatorMenu
                      label={t("切换当前项目")}
                      title={projectRelativePath || activeProjectLabel}
                      placement="start"
                      triggerClassName="core-project-selector-trigger"
                      triggerIcon={
                        <>
                          <Icon name="system" size={14} />
                          <span className="core-project-selector-name">{activeProjectLabel}</span>
                          <Icon name="chevron" size={13} />
                        </>
                      }
                      items={projectMenuItems}
                    />
                  ) : (
                    <div
                      className="core-project-selector-static"
                      title={projectRelativePath || activeProjectLabel}
                    >
                      <Icon name="system" size={14} />
                      <span className="core-project-selector-name">{activeProjectLabel}</span>
                    </div>
                  )}
                </div>
              )}
              {projectStatus === "uninitialized" ? (
                discoveredProjects.length > 0 ? (
                  <p className="core-hint">{t("读取中")}</p>
                ) : (
                  <SideWelcomeGuide
                    summary={t("当前工作区中未找到 Texsys 项目。")}
                    actions={[
                      ...(getStudioHost().workspace.initProject
                        ? [
                            {
                              label: t("初始化 Texsys 项目"),
                              disabled: projectBusy,
                              primary: true,
                              onClick: () => void initWorkspaceProject(),
                            },
                          ]
                        : []),
                      {
                        label: t("打开文件夹"),
                        disabled: projectBusy,
                        primary: !getStudioHost().workspace.initProject,
                        onClick: () => void getStudioHost().workspace.openProject(),
                      },
                    ]}
                  />
                )
              ) : projectStatus === "invalid" ? (
                <div className="core-project-empty">
                  <p>{t("项目清单 texsys.toml 无法解析。")}</p>
                  {state.project.error && (
                    <p className="core-error" role="alert">
                      {state.project.error}
                    </p>
                  )}
                  <div className="core-project-inline-actions">
                    <button
                      type="button"
                      className="core-design-link"
                      onClick={() => void openFile(toWorkspacePath("texsys.toml"))}
                    >
                      {t("打开 texsys.toml")}
                    </button>
                    <button
                      type="button"
                      className="core-design-link"
                      disabled={projectBusy}
                      onClick={() => void refresh()}
                    >
                      {t("重试")}
                    </button>
                  </div>
                </div>
              ) : designError ? (
                <div className="core-project-empty">
                  <p className="core-error" role="alert">
                    {designError}
                  </p>
                  <button
                    type="button"
                    className="core-design-link"
                    onClick={() => setLibraryRevision((value) => value + 1)}
                  >
                    {t("重试")}
                  </button>
                </div>
              ) : designIndex ? (
                <DesignExplorer
                  mode={mode}
                  index={designIndex}
                  open={openDesign}
                  editTags={() => void openFile(toWorkspacePath("texsys.toml"))}
                />
              ) : (
                <p className="core-hint">{t("读取中")}</p>
              )}
            </div>
          </NavigatorPage>
        );
      })}
      {headingMenu &&
        (headingMenu.heading === "scm" ? activity === "scm" : activity === "explorer") &&
        layout.sidebarOpen && (
          <NavigatorMenu
            label={t(
              headingMenu.heading === "scm"
                ? "源代码管理视图"
                : headingMenu.heading === "panel"
                  ? "资源管理器更多操作"
                  : headingMenu.heading === "workspace"
                    ? "工作区视图操作"
                    : "打开的编辑器视图操作",
            )}
            point={headingMenu}
            items={
              headingMenu.heading === "scm"
                ? scmViewActions
                : headingMenu.heading === "panel"
                  ? explorerTitleActions
                  : explorerSectionActions(headingMenu.heading)
            }
            onDismiss={() => {
              setHeadingMenu(undefined);
              if (document.activeElement !== document.body) return;
              const anchor = headingMenu.anchor.isConnected
                ? headingMenu.anchor
                : workspaceToggleRef.current;
              if (!anchor?.closest("[hidden], [inert]")) anchor?.focus({ preventScroll: true });
            }}
          />
        )}
    </NavigatorPanel>
  );
  const fileDialogTitle =
    form &&
    t(
      {
        rename: "重命名",
        delete: "删除文件",
        saveAs: "另存为",
      }[form.action],
    );
  const closingDocument = documents.find((item) => item.path === closePath);
  const dialogs = (
    <>
      {libraryDialog && (
        <LibraryFolders
          folders={libraryFolders}
          sources={designIndex?.sources ?? []}
          add={addLibraryFolder}
          remove={(path) => changeLibraryFolders(libraryFolders.filter((item) => item !== path))}
          close={() => setLibraryDialog(false)}
        />
      )}
      {showShortcuts && (
        <div className="core-dialog-backdrop">
          <section
            className="core-dialog core-shortcut-dialog"
            role="dialog"
            aria-modal="true"
            aria-label={t("键盘快捷键参考")}
          >
            <div className="core-shortcut-heading">
              <strong>{t("键盘快捷键参考")}</strong>
              <button onClick={() => setShowShortcuts(false)}>{t("关闭")}</button>
            </div>
            <table>
              <thead>
                <tr>
                  <th scope="col">{t("命令")}</th>
                  <th scope="col">{t("快捷键")}</th>
                </tr>
              </thead>
              <tbody>
                {shortcutCommands.map((item) => (
                  <tr key={item.id}>
                    <td>
                      {item.group} · {item.label}
                    </td>
                    <td>
                      <Keycaps keys={item.keys ?? []} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        </div>
      )}
      {linePrompt && (
        <div className="core-dialog-backdrop">
          <form
            className="core-dialog"
            role="dialog"
            aria-modal="true"
            aria-label={t("转到行／列")}
            onSubmit={(event) => {
              event.preventDefault();
              if (goToSourcePosition(linePrompt.path, sourceModels, linePrompt.input, focusedGroup))
                setLinePrompt(undefined);
              else setLinePrompt({ ...linePrompt, invalid: true });
            }}
          >
            <strong>{t("转到行／列")}</strong>
            <label>
              {t("行号或行号:列号")}
              <input
                value={linePrompt.input}
                aria-invalid={linePrompt.invalid}
                onChange={(event) =>
                  setLinePrompt({ path: linePrompt.path, input: event.target.value })
                }
              />
            </label>
            {linePrompt.invalid && (
              <p className="core-error" role="alert">
                {t("请输入文件范围内的行号和列号。")}
              </p>
            )}
            <div className="core-dialog-actions">
              <button type="button" onClick={() => setLinePrompt(undefined)}>
                {t("取消")}
              </button>
              <button className="core-primary" disabled={!linePrompt.input.trim()}>
                {t("转到")}
              </button>
            </div>
          </form>
        </div>
      )}
      {form && ["rename", "delete", "saveAs"].includes(form.action) && (
        <div className="core-dialog-backdrop">
          <form
            className="core-dialog"
            role="dialog"
            aria-modal="true"
            aria-label={fileDialogTitle}
            onSubmit={(event) => void submitFileOperation(event)}
          >
            <strong>{fileDialogTitle}</strong>
            {form.action === "delete" ? (
              <p>
                {t("删除“")}
                {form.path}
                {t("”？此操作会移除磁盘上的文件或空文件夹。")}
              </p>
            ) : (
              <label>
                {t("项目相对路径")}
                <input
                  autoFocus
                  aria-label={t("文件路径")}
                  value={form.value}
                  onChange={(event) => setForm({ ...form, value: event.target.value })}
                />
              </label>
            )}
            <p className="core-error" role="alert">
              {formError}
            </p>
            <div className="core-dialog-actions">
              <button
                type="button"
                onClick={() => {
                  setForm(undefined);
                  if (form.closeAfter) finishPendingClose(false);
                }}
                disabled={busy}
              >
                {t("取消")}
              </button>
              <button
                className="core-primary"
                disabled={busy || (form.action !== "delete" && !form.value.trim())}
              >
                {form.action === "delete"
                  ? t("删除")
                  : form.action === "saveAs"
                    ? t("保存")
                    : t("确定")}
              </button>
            </div>
          </form>
        </div>
      )}
      {closePath && (
        <div className="core-dialog-backdrop">
          <div
            className="core-dialog"
            role="dialog"
            aria-modal="true"
            aria-label={t("保存文件更改")}
          >
            <strong>{t("保存文件更改？")}</strong>
            <p>
              {closingDocument?.untitled ?? closePath}
              {t("有未保存的编辑。")}
            </p>
            <div className="core-dialog-actions">
              <button disabled={busy} onClick={() => finishPendingClose(false)}>
                {t("取消")}
              </button>
              <button disabled={busy} onClick={() => finishPendingClose(true)}>
                {t("放弃更改")}
              </button>
              <button
                className="core-primary"
                disabled={busy}
                onClick={async () => {
                  if (closingDocument?.untitled) {
                    setClosePath(undefined);
                    startSaveAs(closePath, true);
                  } else if (await saveFile(closePath)) {
                    const current = documentsRef.current.find((item) => item.path === closePath);
                    if (!current || !isDocumentDirty(current)) finishPendingClose(true);
                  }
                }}
              >
                {t("保存并关闭")}
              </button>
            </div>
          </div>
        </div>
      )}
      {revertPath && (
        <div className="core-dialog-backdrop">
          <div className="core-dialog" role="dialog" aria-modal="true" aria-label={t("还原文件")}>
            <strong>{t("还原文件")}</strong>
            <p>{t("放弃“{0}”未保存的更改，并重新读取磁盘上的内容？", { 0: revertPath })}</p>
            <div className="core-dialog-actions">
              <button disabled={busy} onClick={() => setRevertPath(undefined)}>
                {t("取消")}
              </button>
              <button
                className="core-primary"
                disabled={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    await rereadFile(revertPath);
                  } finally {
                    setRevertPath(undefined);
                    setBusy(false);
                  }
                }}
              >
                {t("还原")}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
  const renderTabs = (group: EditorGroup) => {
    const activePath = group.activePath;
    const activeTab =
      group.id === primaryEditorGroup
        ? settingsActive
          ? "settings"
          : !documentActive
            ? null
            : searchEditorActive
              ? "search"
              : diffActive
                ? "diff"
                : "source"
        : "source";
    const tabStop = activeTab;
    const dropTab = (fromGroupId: string, path: string, targetPath?: string) => {
      const next = moveEditorView(groupsRef.current, fromGroupId, path, group.id, targetPath);
      if (next === groupsRef.current) return;
      groupsRef.current = next;
      setEditorGroups(next);
      focusGroup(group.id);
      setDocumentActive(true);
      if (group.id === primaryEditorGroup) {
        setSettingsActive(false);
        setSearchEditorActive(false);
        setDiffActive(false);
      }
    };
    return (
      <div
        className="core-file-tabs"
        role="tablist"
        aria-label={t("工作区文档")}
        onDragOver={(event) => {
          if (!event.dataTransfer.types.includes(EDITOR_TAB_DRAG_MIME)) return;
          event.preventDefault();
          event.dataTransfer.dropEffect = "move";
        }}
        onDrop={(event) => {
          const payload = readEditorTabDrag(event.dataTransfer);
          if (!payload) return;
          event.preventDefault();
          dropTab(payload.groupId, payload.path);
        }}
        onKeyDown={(event) => {
          if (event.defaultPrevented || event.nativeEvent.isComposing || event.keyCode === 229)
            return;
          if (event.altKey || event.metaKey || event.ctrlKey || event.shiftKey) return;
          if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
          const nodes = Array.from(
            event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]'),
          );
          const index = nodes.indexOf(event.target as HTMLButtonElement);
          if (index < 0) return;
          event.preventDefault();
          const next =
            event.key === "Home"
              ? 0
              : event.key === "End"
                ? nodes.length - 1
                : (index + (event.key === "ArrowRight" ? 1 : nodes.length - 1)) % nodes.length;
          nodes[next]?.focus();
          nodes[next]?.click();
        }}
      >
        {orderedEditorViews(group.views).map((view) => {
          const document = documents.find((item) => item.path === view.path);
          if (!document) return null;
          const selection = document.design?.selection;
          const scope = selection && designIndex && resolveDesign(designIndex, selection);
          const module = designIndex?.library.some(
            (item) => item.kind === "modules" && item.definition === scope?.key,
          );
          const title = editorDocumentTitle(
            document,
            scope?.definition?.name,
            openFilePaths,
            openInstancePaths,
          );
          const instanceTitle =
            selection && "occurrence" in selection && selection.occurrence.length
              ? selection.occurrence.join(" / ")
              : undefined;
          const kind = filePreviewKind(document);
          const preview = resolvedEditorPresentation(kind, view.presentation) === "preview";
          const visualLayout = preview && kind === "layout";
          return (
            <DocumentTab
              key={document.path}
              menuId={`file:${document.path}`}
              pinned={view.pinned}
              transient={view.transient}
              onKeep={() => updateView(group.id, document.path, { transient: false })}
              dragData={{ groupId: group.id, path: document.path }}
              onDropTab={dropTab}
              extension={!!document.extension}
              selected={activeTab === "source" && activePath === document.path}
              tabStop={tabStop === "source" && activePath === document.path}
              title={
                instanceTitle ??
                (isObjectDocument(document) || document.untitled ? title : document.path)
              }
              closeLabel={t("关闭 {0}", {
                "0": isObjectDocument(document)
                  ? (title ?? "")
                  : (document.untitled ?? document.path),
              })}
              closeDisabled={closeDisabled}
              closeShortcut={closeShortcut}
              onClose={() => closeFileTab(document.path, group.id)}
              onSelect={() => {
                focusGroup(group.id);
                if (preview && filePreviewKind(document) === "scene")
                  requestSceneFocus(group.id, document.path);
                if (
                  !document.untitled &&
                  !isObjectDocument(document) &&
                  !document.loading &&
                  !document.error
                )
                  rememberRecentFile(state.project.path, document.path);
                if (group.id === primaryEditorGroup) {
                  setSettingsActive(false);
                  setSearchEditorActive(false);
                  setDocumentActive(true);
                  setDiffActive(false);
                }
                setHistory((previous) => visitDocument(previous, document.path));
                setActivePath(document.path, group.id);
              }}
            >
              {document.activity ? (
                <Icon name={document.activity.icon} size={14} />
              ) : document.extension ? (
                <Icon name="extensions" size={14} />
              ) : selection ? (
                <Icon name={module ? "module" : "system"} size={14} />
              ) : preview ? (
                <Icon name={visualLayout ? "layers" : "preview"} size={14} />
              ) : (
                <FileIcon path={document.path} />
              )}
              <span>{preview && !visualLayout ? t("预览 {0}", { 0: title }) : title}</span>
              {isDocumentDirty(document) && <span className="core-dirty" title={t("未保存")} />}
            </DocumentTab>
          );
        })}
        {group.id === primaryEditorGroup && searchDocumentOpen && (
          <DocumentTab
            menuId="search"
            selected={activeTab === "search"}
            tabStop={tabStop === "search"}
            closeLabel={t("关闭搜索结果")}
            closeDisabled={closeDisabled}
            closeShortcut={closeShortcut}
            onClose={closeSearchTab}
            onSelect={() => {
              setSettingsActive(false);
              setSearchEditorActive(true);
              setDocumentActive(true);
              setDiffActive(false);
            }}
          >
            <Icon name="search" size={14} />
            <span>{t("搜索结果")}</span>
          </DocumentTab>
        )}
        {group.id === primaryEditorGroup && diffActive && (
          <DocumentTab
            menuId="diff"
            selected={activeTab === "diff"}
            closeLabel={t("关闭差异")}
            closeDisabled={closeDisabled}
            closeShortcut={closeShortcut}
            onClose={closeDiffTab}
            onSelect={() => {
              setSettingsActive(false);
              setDocumentActive(true);
              setSearchEditorActive(false);
            }}
          >
            <span>
              {t("差异 ·")}
              {diffFileName}
            </span>
          </DocumentTab>
        )}
        {group.id === primaryEditorGroup && settingsOpen && (
          <DocumentTab
            menuId="settings"
            selected={activeTab === "settings"}
            tabStop={tabStop === "settings"}
            closeLabel={t("关闭设置")}
            closeDisabled={closeDisabled}
            closeShortcut={closeShortcut}
            onClose={closeSettingsTab}
            onSelect={() => setSettingsActive(true)}
          >
            <Icon name="settings" size={14} />
            <span>{t("设置")}</span>
          </DocumentTab>
        )}
      </div>
    );
  };
  const diffTitle = diff?.historical
    ? t("提交 {0} · 所选范围差异", { 0: diff.path })
    : (diff?.title ?? (diff?.staged ? t("已暂存 ↔ HEAD") : t("工作区 ↔ 暂存区")));
  const diffProjectPath =
    diff && !diff.historical ? gitPathInProject(diff.path, gitStatus?.project_prefix) : undefined;
  const changeDocumentContent = (path: string, content: string) => {
    setEditorGroups((groups) =>
      groups.map((group) => ({
        ...group,
        views: group.views.map((view) =>
          view.path === path && (view.location || view.transient)
            ? { ...view, location: undefined, transient: false }
            : view,
        ),
      })),
    );
    setDocuments((previous) =>
      previous.map((item) =>
        item.path === path && item.content !== content
          ? { ...item, content, location: undefined }
          : item,
      ),
    );
  };
  const splitFile = (group: EditorGroup, direction: SplitDirection, view?: EditorView) => {
    const first = view && { ...view, pinned: false, transient: false };
    const target = addGroup(group.id, direction, first);
    focusGroup(target);
    setCloseFocusRequest((request) => request + 1);
  };
  type ProjectTransfer = { document: Document; view: EditorView; project: string };
  useIncomingEditor<ProjectTransfer>((transfer) => {
    if (transfer.project !== state.project.path)
      throw new Error("Editor belongs to another project.");
    const { document, view } = transfer;
    if (document.untitled) {
      const number = ++untitledSequence.current;
      document.path = view.path = `\0untitled:${number}`;
      if (!document.untitled.trim()) document.untitled = t("未命名-{0}", { 0: number });
    }
    setDocuments((previous) => [
      ...previous.filter((item) => item.path !== document.path),
      document,
    ]);
    setEditorGroups((groups) => openEditorView(groups, primaryEditorGroup, view.path, view));
    setDocumentActive(true);
  });
  const transferFile = (groupId: string, view: EditorView, file: Document, move: boolean) =>
    openEditorWindow(
      "project",
      { document: file, view, project: state.project.path },
      move
        ? () => {
            const current = documentsRef.current.find((item) => item.path === file.path);
            if (
              current?.content === file.content &&
              current?.saved === file.saved &&
              current?.formatChange === file.formatChange &&
              !pendingClose.current
            ) {
              closeFileView(file.path, groupId, false);
            } else notify(t("原编辑器在传输期间发生变化，已保留。"));
          }
        : undefined,
      notify,
    );
  const groupTabs = (group: EditorGroup, domainTabs: EditorGroupTab[] = []): EditorGroupTab[] => {
    const primary = group.id === primaryEditorGroup;
    const tabs: EditorGroupTab[] = orderedEditorViews(group.views).flatMap((view) => {
      const document = documents.find((item) => item.path === view.path);
      if (!document) return [];
      const selection = document.design?.selection;
      const scope = selection && designIndex && resolveDesign(designIndex, selection);
      const label = editorDocumentTitle(
        document,
        scope?.definition?.name,
        openFilePaths,
        openInstancePaths,
      );
      const kind = filePreviewKind(document);
      const preview = resolvedEditorPresentation(kind, view.presentation) === "preview";
      const visualLayout = preview && kind === "layout";
      return [
        {
          id: `file:${document.path}`,
          label: preview && !visualLayout ? t("预览 {0}", { 0: label }) : label,
          description:
            document.activity?.id ??
            document.extension?.entry.id ??
            document.untitled ??
            (selection ? "" : document.path),
          icon: document.activity
            ? document.activity.icon
            : document.extension
              ? "extensions"
              : selection
                ? "system"
                : preview
                  ? "preview"
                  : "file",
          dirty: !!document.untitled || isDocumentDirty(document),
          selected:
            group.activePath === document.path &&
            (!primary || (documentActive && !settingsActive && !searchEditorActive && !diffActive)),
          select: () => {
            focusGroup(group.id);
            if (primary) {
              setSettingsActive(false);
              setSearchEditorActive(false);
              setDiffActive(false);
              setDocumentActive(true);
            }
            setActivePath(document.path, group.id);
            setHistory((previous) => visitDocument(previous, document.path));
            setCloseFocusRequest((request) => request + 1);
          },
          close: () => closeFileTab(document.path, group.id),
        },
      ];
    });
    if (!primary) return tabs;
    if (searchDocumentOpen)
      tabs.push({
        id: "search",
        label: t("搜索结果"),
        icon: "search",
        selected: searchEditorActive && !settingsActive,
        select: () => {
          focusGroup(primaryEditorGroup);
          setDocumentActive(true);
          setSettingsActive(false);
          setDiffActive(false);
          setSearchEditorActive(true);
        },
        close: () => {
          closeSearchTab(false);
          return true;
        },
      });
    if (diffActive)
      tabs.push({
        id: "diff",
        label: `${t("差异 ·")}${diff?.path.split("/").pop() ?? t("读取中")}`,
        icon: "branch",
        selected: !settingsActive && !searchEditorActive,
        select: () => {
          focusGroup(primaryEditorGroup);
          setDocumentActive(true);
          setSettingsActive(false);
          setSearchEditorActive(false);
        },
        close: () => {
          closeDiffTab(false);
          return true;
        },
      });
    if (settingsOpen)
      tabs.push({
        id: "settings",
        label: t("设置"),
        icon: "settings",
        selected: settingsActive,
        select: () => {
          focusGroup(primaryEditorGroup);
          setSettingsActive(true);
        },
        close: () => {
          closeSettingsTab(false);
          return true;
        },
      });
    return [
      ...tabs,
      ...domainTabs.map((tab) => ({
        ...tab,
        id: `domain:${tab.id}`,
        selected: !documentActive && !settingsActive && tab.selected,
        select: () => {
          activateDomain();
          tab.select();
        },
      })),
    ];
  };
  const renderOpenedEditors = (domainTabs: EditorGroupTab[]) => {
    const groups = editorGroups.map((group) => ({
      id: group.id,
      tabs: groupTabs(group, domainTabs),
    }));
    if (groups.every(({ tabs }) => !tabs.length)) {
      return <p className="core-hint">{t("没有打开的编辑器。")}</p>;
    }
    return groups.map(({ id, tabs }, index) =>
      tabs.length ? (
        <ul
          className="core-open-editor-list"
          key={id}
          aria-label={groups.length > 1 ? t("组 {0}", { 0: index + 1 }) : t("打开的编辑器")}
        >
          {tabs.map((tab) => (
            <li key={tab.id}>
              <button
                type="button"
                className="core-open-editor-row"
                title={tab.description || tab.label}
                aria-current={tab.selected ? "true" : undefined}
                disabled={closeDisabled}
                onClick={tab.select}
              >
                <Icon name={tab.icon ?? "file"} size={14} />
                <span className="core-open-editor-label">{tab.label}</span>
                {tab.dirty && <span className="core-dirty" role="img" aria-label={t("未保存")} />}
              </button>
            </li>
          ))}
        </ul>
      ) : null,
    );
  };
  const closeGroupTabs = async (group: EditorGroup, tabs: EditorGroupTab[], savedOnly: boolean) => {
    if (closeDisabled) return false;
    focusGroup(group.id);
    setClosingGroup(true);
    const remaining = new Map(tabs.map((tab) => [tab.id, tab]));
    try {
      return await closeEditorsInOrder(
        (savedOnly ? tabs.filter((tab) => !tab.dirty) : tabs).map((tab) => ({
          ...tab,
          close: async () => {
            const closed = await tab.close();
            if (closed) remaining.delete(tab.id);
            return closed;
          },
        })),
      );
    } finally {
      setClosingGroup(false);
      if (group.id === primaryEditorGroup && !groupsRef.current[0].views.length) {
        const survivors = [...remaining.values()];
        if (survivors.length && survivors.every((tab) => tab.id.startsWith("domain:"))) {
          (survivors.find((tab) => tab.selected) ?? survivors[0]).select();
          setCloseFocusRequest((request) => request + 1);
        } else if (!survivors.length) {
          setDocumentActive(true);
          if (groupsRef.current[1]) {
            focusGroup(groupsRef.current[1].id);
            setCloseFocusRequest((request) => request + 1);
          }
        }
      }
    }
  };
  const runGroupCommand = (id: EditorGroupCommand, domainTabs: EditorGroupTab[]) => {
    if (!groupCommands.includes(id)) return;
    const tabs = groupTabs(activeGroup, domainTabs);
    const requestFocus = () => setCloseFocusRequest((request) => request + 1);
    switch (id) {
      case "editors.split":
        setMaximizedScene(undefined);
        splitFile(activeGroup, "right", activeTab === "source" ? activeView : undefined);
        break;
      case "editors.focus1":
      case "editors.focus2":
      case "editors.focus3":
        setMaximizedScene(undefined);
        focusGroup(groupLayout.order[focusEditorGroupIndex[id]]);
        requestFocus();
        break;
      case "editors.previous":
      case "editors.next": {
        const tab = adjacentEditor(
          tabs,
          tabs.findIndex((item) => item.selected),
          id === "editors.next",
        );
        if (tab) {
          tab.select();
          requestFocus();
        }
        break;
      }
      case "editors.keep":
        if (activeView) updateView(activeGroup.id, activeView.path, { transient: false });
        break;
      case "editors.reopen": {
        const [view, ...remaining] = closedEditors;
        setClosedEditors(remaining);
        void openFile(view.path, { presentation: view.presentation, focus: true, permanent: true });
        break;
      }
      case "editors.closeGroup":
        void closeGroupTabs(activeGroup, tabs, false);
        break;
      case "editors.closeAll":
        void (async () => {
          for (const group of editorGroups) {
            if (!(await closeGroupTabs(group, groupTabs(group, domainTabs), false))) break;
          }
        })();
        break;
    }
  };
  const toggleGroupLock = (id: string) => {
    const next = toggleEditorGroupLock(groupsRef.current, id);
    groupsRef.current = next;
    setEditorGroups(next);
  };
  const tabMenuItems = (group: EditorGroup, domainTabs: EditorGroupTab[], id?: string) => {
    const tabs = groupTabs(group, domainTabs);
    const selected = id ? tabs.find((tab) => tab.id === id) : tabs.find((tab) => tab.selected);
    const view = selected?.id.startsWith("file:")
      ? group.views.find((candidate) => `file:${candidate.path}` === selected.id)
      : undefined;
    const file = view && documents.find((item) => item.path === view.path);
    const onDisk = file && !file.untitled && !isObjectDocument(file);
    const transferable = file && !isObjectDocument(file) && !file.loading && !file.error;
    const kind = filePreviewKind(file);
    const groupActions = {
      split:
        !closeDisabled && (!id || view)
          ? (direction: SplitDirection) => splitFile(group, direction, view)
          : undefined,
      move:
        !closeDisabled && view && transferable
          ? () => transferFile(group.id, view, file, true)
          : undefined,
      copy:
        !closeDisabled && view && transferable
          ? () => transferFile(group.id, view, file, false)
          : undefined,
    };
    if (!id) {
      const items = editorTabBarItems({
        ...groupActions,
        create: emptyEditorItems.find((item) => item.id === "file.untitled"),
        open: emptyEditorItems.find((item) => item.id === "file.open"),
        configure: () => {
          focusGroup(primaryEditorGroup);
          setSettingsOpen(true);
          setSettingsActive(true);
          setSettingsCategoryRequest((previous) => ({
            category: "editor",
            query: t("标签页"),
            token: (previous?.token ?? 0) + 1,
          }));
        },
        editorTabs,
        editorActions,
      });
      return [
        ...items,
        { ...editorGroupLockItem(group.locked, () => toggleGroupLock(group.id)), separator: true },
      ];
    }
    const close = (targets: EditorGroupTab[], savedOnly = false) =>
      !closeDisabled && targets.some((tab) => !savedOnly || !tab.dirty)
        ? () => void closeGroupTabs(group, targets, savedOnly)
        : undefined;
    const mod = macKeys ? "⌘" : "Ctrl";
    return editorTabItems({
      ...groupActions,
      close: selected && close([selected]),
      closeShortcut,
      closeOthers: close(tabs.filter((tab) => tab.id !== id)),
      closeRight: selected && close(tabs.slice(tabs.indexOf(selected) + 1)),
      closeSaved: close(tabs, true),
      closeAll: close(tabs),
      closeAllShortcut: [mod, "K", "then", "W"],
      copyPath: onDisk
        ? () => copyEditorPath(`${hostProjectPath ?? state.project.path}/${file.path}`, notify)
        : undefined,
      copyRelativePath: onDisk ? () => copyEditorPath(file.path, notify) : undefined,
      reopen:
        kind && view
          ? () =>
              showEditorPicker(
                fileOpeners(kind).map(({ label, mode }) => ({
                  id: `studio.editor:reopen:${mode}`,
                  group: t("打开方式"),
                  label,
                  checked: mode === resolvedEditorPresentation(kind, view.presentation),
                  run: () => {
                    updateView(group.id, view.path, { presentation: mode, transient: false });
                    selected?.select();
                  },
                })),
              )
          : undefined,
      revealNative:
        onDisk && hostProjectPath
          ? () => {
              void api("/api/file/reveal", { path: file.path }).catch((error) =>
                notify(String(error), true),
              );
            }
          : undefined,
      revealExplorer: onDisk
        ? () => {
            select("explorer");
            changeLayout({ explorerFolders: true });
            revealDirectory(file.path.slice(0, Math.max(0, file.path.lastIndexOf("/"))));
            focusTreePath(file.path);
          }
        : undefined,
      keep: view?.transient
        ? () => updateView(group.id, view.path, { transient: false })
        : undefined,
      keepShortcut: [mod, "K", "then", "Enter"],
      pin: view
        ? () => updateView(group.id, view.path, { pinned: !view.pinned, transient: false })
        : undefined,
      pinned: view?.pinned,
    });
  };
  const renderActions = (group: EditorGroup, domainTabs: EditorGroupTab[] = []) => {
    const tabs = groupTabs(group, domainTabs);
    const mod = macKeys ? "⌘" : "Ctrl";
    const items: NavigatorMenuItem[] = [
      {
        label: t("显示打开的编辑器"),
        run:
          tabs.length && !closeDisabled
            ? () =>
                showEditorPicker(
                  tabs.map((tab, index) => ({
                    id: `studio.editor:${group.id}:${index}`,
                    label: tab.label,
                    group: [tab.description, tab.dirty ? t("未保存") : ""]
                      .filter(Boolean)
                      .join(" · "),
                    icon: tab.icon,
                    checked: !!tab.selected,
                    keywords: tab.description,
                    run: tab.select,
                  })),
                )
            : undefined,
      },
      {
        label: t("全部关闭"),
        separator: true,
        shortcut: [mod, "K", "then", "W"],
        run:
          tabs.length && !closeDisabled ? () => void closeGroupTabs(group, tabs, false) : undefined,
      },
      {
        label: t("关闭已保存"),
        run:
          tabs.some((tab) => !tab.dirty) && !closeDisabled
            ? () => void closeGroupTabs(group, tabs, true)
            : undefined,
      },
      {
        label: t("启用预览编辑器"),
        separator: true,
        checkbox: true,
        checked: editorPreviewTabs,
        run: () => updateUserPreferences({ editorPreviewTabs: !editorPreviewTabs }),
      },
      {
        ...editorGroupLockItem(group.locked, () => toggleGroupLock(group.id)),
        separator: true,
      },
      {
        label: t("配置编辑器"),
        separator: true,
        run: () => {
          focusGroup(primaryEditorGroup);
          setSettingsOpen(true);
          setSettingsActive(true);
          setSettingsCategoryRequest((previous) => ({
            category: "editor",
            token: (previous?.token ?? 0) + 1,
          }));
        },
      },
    ];
    const more = (
      <NavigatorMenu
        label={t("更多操作")}
        items={items}
        triggerClassName="file-editor-more-action"
      />
    );
    if (group.id === primaryEditorGroup) {
      if (settingsActive || !documentActive) return more;
      if (searchEditorActive)
        return (
          <>
            {codeSearch.editorActions}
            {more}
          </>
        );
      if (diffActive)
        return (
          <>
            {diffProjectPath !== undefined && (
              <EditorActionButton
                label={t("打开文件")}
                icon="scm-open-file"
                onClick={() => void openFile(diffProjectPath, { groupId: group.id })}
              />
            )}
            {more}
          </>
        );
    }
    const active = documents.find((item) => item.path === group.activePath);
    if (!active || isObjectDocument(active) || active.loading || active.error) return more;
    const kind = filePreviewKind(active);
    const view = group.views.find((item) => item.path === active.path);
    const presentation = resolvedEditorPresentation(kind, view?.presentation);
    return (
      <FileEditorActions
        kind={kind}
        presentation={presentation}
        onPreviewBeside={() =>
          splitFile(group, "right", { ...view, path: active.path, presentation: "preview" })
        }
        onSplit={() => splitFile(group, "right", { ...view, path: active.path, presentation })}
        items={items}
        disabled={closeDisabled}
      />
    );
  };
  const emptyGroupMenu = (group: EditorGroup) =>
    editorGroupMenuItems(emptyEditorItems, {
      split: closeDisabled ? undefined : (direction) => splitFile(group, direction),
      locked: group.locked,
      toggleLock: () => toggleGroupLock(group.id),
      closeGroup:
        group.id === primaryEditorGroup || group.views.length
          ? undefined
          : () => {
              const next = groupsRef.current.filter((item) => item.id !== group.id);
              groupsRef.current = next;
              setEditorGroups(next);
              focusSurvivingGroup(next);
              setCloseFocusRequest((request) => request + 1);
            },
    });
  const renderEditorContent = (group: EditorGroup) => {
    const active = documents.find((item) => item.path === group.activePath);
    const view = group.views.find((item) => item.path === group.activePath);
    const previewKind = filePreviewKind(active);
    const presentation = resolvedEditorPresentation(previewKind, view?.presentation);
    const showingPreview = presentation === "preview";
    const activeDirty = !!active && isDocumentDirty(active);
    const primary = group.id === primaryEditorGroup;
    return primary && searchEditorActive ? (
      codeSearch.editor
    ) : primary && diffActive ? (
      <section className="core-diff-document" aria-label={t("Git 差异")}>
        <div className="core-document-header">
          <span>
            {diff?.path} {diff ? `· ${diffTitle}` : ""}
          </span>
        </div>
        {diffLoading ? (
          <p className="core-hint">{t("正在读取差异…")}</p>
        ) : diffError ? (
          <p className="core-error">{diffError}</p>
        ) : (
          <>
            <pre>
              {diff?.content
                ? diff.content.split("\n").map((line, index) => (
                    <div
                      key={index}
                      className={
                        line.startsWith("+") && !line.startsWith("+++")
                          ? "added"
                          : line.startsWith("-") && !line.startsWith("---")
                            ? "removed"
                            : line.startsWith("@@")
                              ? "hunk"
                              : ""
                      }
                    >
                      {line || " "}
                    </div>
                  ))
                : t("没有文本差异。文件可能仅有权限变更。")}
            </pre>
            {diff?.truncated && <p className="core-hint">{t("差异超过 16 MiB，显示已截断。")}</p>}
          </>
        )}
      </section>
    ) : !active ? (
      <EmptyEditorArea items={emptyGroupMenu(group)} />
    ) : active.activity ? (
      <WorkbenchBoundary key={active.path}>
        <active.activity.Editor {...activityContext} />
      </WorkbenchBoundary>
    ) : active.extension ? (
      extensions.renderDocument(active.extension, (version) =>
        setDocuments((previous) =>
          previous.map((item) =>
            item.path === active.path && item.extension
              ? { ...item, extension: { ...item.extension, version, intent: undefined } }
              : item,
          ),
        ),
      )
    ) : active.design ? (
      designIndex ? (
        <DesignDocument
          index={designIndex}
          selection={active.design.selection}
          view={active.design.view}
          openFile={(path) =>
            void openFile(toWorkspacePath(path), { focus: true, groupId: group.id })
          }
          referenceEntry={referenceLibrary}
          openDesign={(selection, view) => openDesign(selection, view)}
          editDesign={editDesign}
          addAgentContext={addAgentContext}
        />
      ) : (
        <Empty title={t("无法解析设计对象")}>{designError}</Empty>
      )
    ) : active.loading ? (
      <Empty title={t("正在打开文件")}>{active.path}</Empty>
    ) : active.error ? (
      <Empty
        title={t("文件读取失败")}
        action={
          <EditorActionButton
            label={t("重新读取")}
            icon="refresh"
            onClick={() => void rereadFile(active.path)}
          />
        }
      >
        {t(active.error ?? active.reason)}
      </Empty>
    ) : (
      <section
        className="core-text-document"
        aria-label={t("编辑 {0}", {
          "0": active.untitled ?? active.path,
        })}
      >
        <div className="core-document-header">
          <nav
            className="core-breadcrumb"
            aria-label={t("文件路径")}
            title={active.untitled ?? active.path}
          >
            {(active.untitled ?? active.path).split("/").map((part, index, parts) => (
              <React.Fragment key={index}>
                {index > 0 && (
                  <span className="core-breadcrumb-separator">
                    <Icon name="chevron" size={13} />
                  </span>
                )}
                {index < parts.length - 1 ? (
                  <button
                    onClick={() => {
                      const path = parts.slice(0, index + 1).join("/");
                      revealDirectory(path);
                      focusTreePath(path);
                      select("explorer");
                    }}
                  >
                    {part}
                  </button>
                ) : (
                  <span className="core-breadcrumb-file">
                    <FileIcon path={active.path} />
                    {part}
                  </span>
                )}
              </React.Fragment>
            ))}
          </nav>
          <FileOpenWith
            path={active.path}
            kind={previewKind}
            presentation={presentation}
            defaultPresentation={fileEditorDefault(active.path, previewKind, fileAssociations)}
            onSetDefault={(mode) => {
              setFileEditorDefault(active.path, previewKind, mode);
            }}
            onChange={(presentation) => {
              updateView(group.id, active.path, { presentation });
              if (presentation === "preview" && previewKind === "scene")
                requestSceneFocus(group.id, active.path);
            }}
          />
        </div>
        {showingPreview && previewKind === "layout" ? (
          <LayoutEditor
            key={JSON.stringify([state.project.path, active.path])}
            editDesign={editDesign}
            readBuffer={() =>
              documentsRef.current.find((item) => item.path === active.path)?.content
            }
            notify={notify}
            path={active.path}
            value={active.content}
            onChange={(content) => changeDocumentContent(active.path, content)}
            onFocus={() => focusGroup(group.id)}
            index={designIndex}
            openDesign={(selection) => openDesign(selection, "model")}
            openSource={() => updateView(group.id, active.path, { presentation: "source" })}
          />
        ) : showingPreview && previewKind ? (
          <FilePreviewContent
            key={JSON.stringify([state.project.path, active.path])}
            api={api}
            active={!primary || (documentActive && !settingsActive)}
            projectPath={state.project.path}
            path={active.path}
            kind={previewKind}
            content={active.content}
            version={active.version}
            preview={active.preview}
            dirty={activeDirty}
            viewport={view?.viewport}
            sceneControls={
              previewKind === "scene"
                ? {
                    focused: group.id === focusedGroup,
                    focusRequest:
                      sceneFocusRequest?.groupId === group.id &&
                      sceneFocusRequest.path === active.path
                        ? sceneFocusRequest
                        : undefined,
                    maximized: group.id === maximizedEditor,
                    toggleMaximized: () => toggleSceneFullscreen(group.id, active.path),
                    controlsPosition: view?.sceneControlsPosition,
                    changeControlsPosition: (sceneControlsPosition) =>
                      updateView(group.id, active.path, { sceneControlsPosition }),
                    inspection: view?.sceneInspection,
                    changeInspection: (sceneInspection) =>
                      updateView(group.id, active.path, { sceneInspection }),
                  }
                : undefined
            }
            onViewportChange={(viewport) => updateView(group.id, active.path, { viewport })}
            openFile={(path) => void openFile(path, { groupId: group.id })}
            openSource={(source) =>
              void openFile(source.file, {
                focus: true,
                groupId: group.id,
                presentation: "source",
                location: source.line
                  ? { line: source.line, column: source.column ?? 1 }
                  : undefined,
              })
            }
          />
        ) : active.reason ? (
          <Empty title={t("暂不支持显示源代码")}>{t(active.reason)}</Empty>
        ) : presentation === "markdown-editor" && previewKind === "markdown" ? (
          <MarkdownEditor
            path={active.path}
            value={active.content}
            onChange={(content) => changeDocumentContent(active.path, content)}
            onFocus={() => focusGroup(group.id)}
            addAgentContext={active.untitled ? undefined : addAgentContext}
          />
        ) : (
          <>
            <SourceEditor
              path={active.path}
              addAgentContext={active.untitled ? undefined : addAgentContext}
              onOpenCommandPalette={onOpenCommandPalette}
              viewId={group.id}
              onFocus={() => focusGroup(group.id)}
              value={active.content}
              models={sourceModels}
              visible={!primary || (documentActive && !settingsActive)}
              location={view?.location}
              focusRequest={
                sourceFocus?.path === active.path && sourceFocus.groupId === group.id
                  ? sourceFocus
                  : undefined
              }
              onFocusHandled={() => setSourceFocus(undefined)}
              onChange={(content) => changeDocumentContent(active.path, content)}
              onStatus={(status) => {
                sourceStatuses.current.set(group.id, { path: active.path, status });
                if (group.id === activeGroup.id && active.path === sourceStatusPath)
                  publishSourceStatus(status);
              }}
            />
          </>
        )}
      </section>
    );
  };
  const value: Core = {
    activity,
    activities,
    select,
    sidebar,
    groups: editorGroups,
    groupTree: groupLayout.tree,
    groupCommand: editorMenuRequest,
    runGroupCommand,
    renderTabs,
    renderActions,
    tabMenuItems,
    renderEditor: (group) =>
      group.id !== primaryEditorGroup ? (
        renderEditorContent(group)
      ) : (
        <>
          <div className="core-editor-page" hidden={settingsActive}>
            {renderEditorContent(group)}
          </div>
          {settingsOpen && (
            <Settings
              api={api}
              titlebar={titlebarSettings}
              hidden={!settingsActive}
              categoryRequest={settingsCategoryRequest}
            />
          )}
        </>
      ),
    focusedGroup,
    maximizedEditor,
    focusGroup,
    documentActive: documentActive || settingsActive,
    closeFocusRequest,
    activateDomain,
    activateCore,
    hasCoreTabs,
    setDomainTabsOpen,
    hasDomain,
    changeCount: gitStatus?.entries.length ?? 0,
    sourceProblems,
    openSourceProblem: ({ path, line, column }) =>
      void openFile(path, { location: { line, column }, focus: true, presentation: "source" }),
    openProjectFile: (path, line, column) =>
      void openFile(
        path,
        line
          ? {
              location: { line, column: column ?? 1 },
              focus: true,
              presentation: column === undefined ? undefined : "source",
            }
          : {},
      ),
    openOutputInEditor,
    openOutputInNewWindow,
    contextRequests,
  };
  return (
    <CoreContext.Provider value={value}>
      {children}
      {codeSearch.dialog}
      {explorerMenu && activity === "explorer" && layout.sidebarOpen && (
        <NavigatorMenu
          label={t("资源管理器操作")}
          point={explorerMenu}
          items={explorerActions(explorerMenu.path)}
          onDismiss={() => setExplorerMenu(undefined)}
        />
      )}
      {(form || closePath || revertPath || linePrompt || showShortcuts || libraryDialog) && (
        <DialogLayer
          cancel={() => {
            if (!busy) {
              setForm(undefined);
              finishPendingClose(false);
              setRevertPath(undefined);
              setLinePrompt(undefined);
              setShowShortcuts(false);
              setLibraryDialog(false);
            }
          }}
        >
          {dialogs}
        </DialogLayer>
      )}
    </CoreContext.Provider>
  );
}

/** Host-owned composition; professional plugins contribute preview surfaces. */
export function WorkbenchSurface({
  layout,
  change,
  bottom,
  tabs,
  tabActions,
  editorTabs = [],
  children,
}: {
  layout: StudioLayout;
  change: WorkbenchProps["changeLayout"];
  bottom?: ReactNode;
  tabs?: ReactNode;
  tabActions?: ReactNode;
  editorTabs?: EditorGroupTab[];
  children?: ReactNode;
}) {
  const core = useCoreWorkspace();
  if (!core) throw new Error("WorkbenchSurface requires the Studio host.");
  const surface = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const id = core.groupCommand?.id;
    if (id && isEditorGroupCommand(id) && surface.current && !surface.current.closest("[hidden]"))
      core.runGroupCommand(id, editorTabs);
  }, [core.groupCommand]);
  const items = [
    ...coreItems,
    ...core.activities.map(({ id, label, icon }) => ({ id, label, icon, shortcutKey: undefined })),
  ].map(({ id, label, icon, shortcutKey }) => ({
    id,
    label,
    icon: <Icon name={icon} size={19} />,
    count: id === "scm" ? core.changeCount : undefined,
    shortcut: shortcutKey ? workbenchBindings(macKeys, false)[`workspace.${id}`]?.[0] : undefined,
  }));
  const hasTabs = core.hasCoreTabs || Boolean(tabs);
  const groups = core.groups.filter((group) =>
    core.maximizedEditor
      ? group.id === core.maximizedEditor
      : group.id !== primaryEditorGroup ||
        hasTabs ||
        core.groups.length === 1 ||
        core.focusedGroup === primaryEditorGroup,
  );
  return (
    <WorkbenchLayout
      layout={layout}
      change={change}
      editorMaximized={!!core.maximizedEditor}
      activity={
        <ActivityBar
          active={core.activity}
          items={items}
          select={core.select}
          layout={layout}
          change={change}
        />
      }
      sidebar={core.sidebar(editorTabs)}
      inspector={
        <AgentPanel
          workspace="project"
          visible={layout.inspectorOpen}
          maximized={Boolean(layout.inspectorMaximized)}
          contextRequests={core.contextRequests}
          openFile={core.openProjectFile}
          reviewChanges={() => core.select("scm")}
          onToggleMaximize={() =>
            change({ inspectorMaximized: !layout.inspectorMaximized, inspectorOpen: true })
          }
        />
      }
      bottom={bottom}
    >
      <EditorGroupLayout
        layoutRef={surface}
        tree={core.groupTree}
        ids={groups.map(({ id }) => id)}
        maximized={core.maximizedEditor}
        render={(id) => {
          const group = groups.find((candidate) => candidate.id === id)!;
          const primary = id === primaryEditorGroup;
          const domainTabs = primary ? editorTabs : [];
          const groupHasTabs = primary ? hasTabs || groups.length > 1 : true;
          return (
            <EditorGroupSurface
              key={id}
              id={id}
              focused={core.focusedGroup === id}
              focus={() => core.focusGroup(id)}
              closeFocusRequest={core.closeFocusRequest}
              hasTabs={groupHasTabs}
              menuItems={(tab) => core.tabMenuItems(group, domainTabs, tab)}
              actions={
                groupHasTabs ? (
                  <>
                    {primary && !core.documentActive && tabActions}
                    {core.renderActions(group, domainTabs)}
                  </>
                ) : undefined
              }
              tabs={
                <>
                  {core.renderTabs(group)}
                  {primary && tabs && (
                    <div
                      className={`core-domain-tabs ${core.documentActive ? "inactive" : ""}`}
                      onClick={(event) => {
                        if ((event.target as HTMLElement).closest('[role="tab"]'))
                          core.activateDomain();
                      }}
                    >
                      {tabs}
                    </div>
                  )}
                </>
              }
            >
              <div
                className="core-document-content"
                hidden={primary && !core.documentActive && !!tabs}
              >
                {core.renderEditor(group)}
              </div>
              {primary && (
                <div className="core-domain-content" hidden={core.documentActive || !tabs}>
                  {children}
                </div>
              )}
            </EditorGroupSurface>
          );
        }}
      />
    </WorkbenchLayout>
  );
}
