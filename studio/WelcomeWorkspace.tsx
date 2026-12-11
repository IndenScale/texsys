import React, { useId, useEffect, useImperativeHandle, useMemo, useRef, useState } from "react";
import { ActivityBar, WorkbenchLayout } from "./atomstudio/Layout";
import { WorkspaceTabStrip } from "./atomstudio/WorkspaceTabs";
import { WorkbenchBottomPanel } from "./BottomPanel";
import { useCodeSearch } from "./CodeSearch";
import { coreItems, coreSidebarTitles, isCoreActivity } from "./CoreWorkspace";
import { EditorGroupSurface } from "./EditorGroupSurface";
import { EditorGroupLayout, useEditorGroupLayout } from "./EditorGroupLayout";
import {
  adjacentEditor,
  closeEditorView,
  editorViewCount,
  emptyEditorGroup,
  editorGroupForOpen,
  toggleEditorGroupLock,
  openEditorView,
  orderedEditorViews,
  primaryEditorGroup,
  replaceablePreview,
  updateEditorView,
  type EditorGroup,
  type EditorView,
} from "./editor-groups";
import {
  editorTabBarItems,
  editorTabItems,
  copyEditorPath,
  type SplitDirection,
} from "./editor-tab-menu";
import { openEditorWindow, useIncomingEditor } from "./editor-window";
import { fileOpeners } from "./FileEditorActions";
import { MarkdownEditor } from "./MarkdownEditor";
import { MarkdownPreview } from "./MarkdownPreview";
import type { EditorPickerItem } from "./search";
import { Settings, type TitlebarSettings } from "./Settings";
import { useUserPreferences } from "./user-preferences";
import { EmptyEditorArea } from "./EmptyEditorArea";
import { editorGroupLockItem, editorGroupMenuItems } from "./editor-group-menu";
import { OutlineView } from "./OutlineView";
import {
  SidePane,
  SidePaneContainer,
  SideWelcomeGuide,
  type SidePaneDescriptor,
} from "./SidePaneView";
import { useExtensionActivity, type ExtensionDocument } from "./ExtensionActivity";
import { readLibraryFolders, saveLibraryFolders } from "./LibraryFolders";
import { CloneRepositoryDialog, StudioDocs } from "./StudioDocs";
import type { DocsTopicId } from "./studio-docs-data";
import { NavigatorMenu, type NavigatorMenuItem } from "./NavigatorMenu";
import { NavigatorPage, NavigatorPanel } from "./NavigatorPanel";
import { AgentPanel } from "./AgentPanel";
import { SourceEditor, revealSourceOutline, type SourceModels } from "./SourceEditor";
import { t } from "./i18n";
import {
  availableEditorGroupCommands,
  closeDocumentCommand,
  focusEditorGroupIndex,
  isEditorGroupCommand,
  workbenchBindings,
} from "./menus";
import type { StudioLayout, WorkbenchProps } from "./sdk";
import { Icon } from "./ui";
import { getStudioHost } from "./studio-host";
import type { LocalEntry, LocalFile, RecentLocalEntry } from "./workspace-host";
import type { SearchMatch } from "./workspace-model";
import "./welcome-workspace.css";

export type WelcomeEditorState = {
  dirty: boolean;
  canSave: boolean;
  canSaveAs: boolean;
  canClose: boolean;
  canSaveAll: boolean;
  editorGroups: ReturnType<typeof availableEditorGroupCommands>;
  editorTitle?: string;
};
type LocalDocument = {
  id: string;
  name: string;
  value: string;
  saved: string;
  handle?: LocalFile;
  location?: SearchMatch;
};
const noAction = () => {};
const welcomeId = "welcome";
const settingsId = "settings";
const extensionDocId = "\0extension-details";
const docsId = "\0tex-studio-docs";
const macKeys = /Mac|iPhone|iPad/.test(navigator.platform);

export function WelcomeWorkspace({
  ref,
  layout,
  changeLayout,
  openProject,
  api,
  titlebarSettings,
  showEditorPicker,
  onOpenCommandPalette,
  emptyEditorItems,
  activityRequest,
  notify,
  onEditorState,
}: {
  ref: React.Ref<{ run: (id: string) => void }>;
  layout: StudioLayout;
  changeLayout: (patch: Partial<StudioLayout>) => void;
  openProject: () => void;
  api: WorkbenchProps["api"];
  titlebarSettings: TitlebarSettings;
  showEditorPicker: (items: EditorPickerItem[]) => void;
  onOpenCommandPalette?: () => void;
  emptyEditorItems: NavigatorMenuItem[];
  activityRequest?: {
    id: "explorer" | "search" | "scm" | "run" | "extensions";
    token: number;
    replace?: boolean;
  };
  notify: (message: string, error?: boolean) => void;
  onEditorState: (state: WelcomeEditorState) => void;
}) {
  const { files } = getStudioHost().workspace;
  const { editorTabs, editorActions, editorPreviewTabs } = useUserPreferences();
  const [groups, setGroups] = useState(() =>
    openEditorView([emptyEditorGroup()], primaryEditorGroup, welcomeId),
  );
  const groupLayout = useEditorGroupLayout(groups.map(({ id }) => id));
  const [focused, focusGroup] = useState(primaryEditorGroup);
  const [closeFocusRequest, setCloseFocusRequest] = useState(0);
  const [settingsRequest, setSettingsRequest] = useState<{
    category: "editor";
    token: number;
    query: string;
  }>();
  const group = groups.find(({ id }) => id === focused) ?? groups[0];
  const active = group.activePath;
  const setActive = (path: string, groupId = group.id) =>
    setGroups((previous) => openEditorView(previous, groupId, path));
  const [documents, setDocuments] = useState<LocalDocument[]>([]);
  const documentsRef = useRef(documents);
  documentsRef.current = documents;
  const groupsRef = useRef(groups);
  groupsRef.current = groups;
  const addGroup = (owner: string, direction: SplitDirection, path: string | null = null) => {
    const id = groupLayout.add(owner, direction);
    const next = openEditorView(groupsRef.current, id, path);
    groupsRef.current = next;
    setGroups(next);
    return id;
  };
  const openGroup = (path?: string) =>
    editorGroupForOpen(groupsRef.current, group.id, path) ?? addGroup(group.id, "right");
  const sectionId = useId();
  const [cursor, setCursor] = useState<{ line: number; column: number }>();
  const [recents, setRecents] = useState<RecentLocalEntry[]>([]);
  const [focusRecent, setFocusRecent] = useState(0);
  const [workspaceOpen, setWorkspaceOpen] = useState(true);
  const [outlineOpen, setOutlineOpen] = useState(false);
  const [timelineOpen, setTimelineOpen] = useState(false);
  const [extensionDoc, setExtensionDoc] = useState<ExtensionDocument>();
  const [libraryFolders, setLibraryFolders] = useState(readLibraryFolders);
  const [libraryFolderDraft, setLibraryFolderDraft] = useState("");
  const [libraryGuideOpen, setLibraryGuideOpen] = useState(true);
  const [libraryLocalOpen, setLibraryLocalOpen] = useState(true);
  const [instancesGuideOpen, setInstancesGuideOpen] = useState(true);
  const [welcomeTierOpen, setWelcomeTierOpen] = useState<
    Record<"macro" | "cell" | "device", boolean>
  >({
    macro: false,
    cell: false,
    device: false,
  });
  const [docsTopic, setDocsTopic] = useState<DocsTopicId>("getting-started");
  const [cloneDialogOpen, setCloneDialogOpen] = useState(false);
  const recentSection = useRef<HTMLElement>(null);
  const models = useRef<SourceModels>(new Map());
  const sequence = useRef(0);
  const busyRef = useRef(false);
  const [busy, setBusy] = useState(false);
  const current = documents.find((doc) => doc.id === active);
  const dirty = documents.some((doc) => doc.value !== doc.saved);
  const canSave = !!current && (!current.handle || current.value !== current.saved) && !busy;
  const canSaveAs = !!current && !busy;
  const canClose = !!active && !busy;
  const canSaveAll = dirty && !busy;
  const [closedEditors, setClosedEditors] = useState<{ view: EditorView; handle?: LocalFile }[]>(
    [],
  );
  const editorGroups = busy
    ? []
    : availableEditorGroupCommands({
        groupCount: groups.length,
        tabCount: group.views.length,
        hasTabs: groups.some((item) => item.views.length),
        canKeep: !!group.views.find((view) => view.path === active)?.transient,
        canReopen: closedEditors.length > 0,
      });
  const editorGroupSignature = editorGroups.join();

  const editorTitle =
    active === welcomeId
      ? t("欢迎")
      : active === settingsId
        ? t("设置")
        : active === docsId
          ? t("Tex Studio 文档")
          : current?.name;
  const sidebarActivity = layout.sidebarActivity ?? "explorer";
  const activity = isCoreActivity(sidebarActivity) ? sidebarActivity : "explorer";
  const searchInput = useRef<HTMLInputElement>(null);
  const openSearchDocuments = useMemo(
    () =>
      documents.map((doc) => ({
        path: doc.id,
        name: doc.name,
        content: doc.value,
        dirty: doc.value !== doc.saved,
      })),
    [documents],
  );
  const codeSearch = useCodeSearch({
    hasWorkspace: false,
    inputRef: searchInput,
    openDocuments: openSearchDocuments,
    onOpenFile: (path, match) => {
      if (match) {
        setDocuments((previous) =>
          previous.map((item) => (item.id === path ? { ...item, location: { ...match } } : item)),
        );
      }
      const target = openGroup(path);
      setActive(path, target);
      focusGroup(target);
    },
    onOpenFolder: openProject,
    onReplaceOpenDocument: (path, content) => {
      setGroups((previous) =>
        previous.map((item) => ({
          ...item,
          views: item.views.map((view) =>
            view.path === path && view.transient ? { ...view, transient: false } : view,
          ),
        })),
      );
      setDocuments((previous) =>
        previous.map((item) => (item.id === path ? { ...item, value: content } : item)),
      );
    },
    notify,
  });
  const extensions = useExtensionActivity({
    active: activity === "extensions" && layout.sidebarOpen,
    api,
    layout,
    changeLayout,
    notify,
    plugins: [],
    activeDocument: group.activePath === extensionDocId ? extensionDoc : undefined,
    openDocument: (extension) => {
      setExtensionDoc(extension);
      setActive(extensionDocId, primaryEditorGroup);
      focusGroup(primaryEditorGroup);
    },
    recommendInWorkspace: async () => {
      throw new Error(t("打开文件夹后可添加工作区扩展建议。"));
    },
  });
  const addLocalLibraryFolder = () => {
    const trimmed = libraryFolderDraft.trim();
    if (!trimmed) return;
    if (libraryFolders.includes(trimmed)) {
      setLibraryFolderDraft("");
      return;
    }
    const next = [...libraryFolders, trimmed].slice(0, 16);
    saveLibraryFolders(next);
    setLibraryFolders(next);
    setLibraryFolderDraft("");
    notify(t("已添加外部库目录：{0}", { 0: trimmed }));
  };
  const removeLocalLibraryFolder = (target: string) => {
    const next = libraryFolders.filter((item) => item !== target);
    saveLibraryFolders(next);
    setLibraryFolders(next);
  };
  const openDocs = (topic: DocsTopicId = "getting-started") => {
    setDocsTopic(topic);
    setActive(docsId, primaryEditorGroup);
    focusGroup(primaryEditorGroup);
  };
  const requestCloneRepository = () => {
    if (!getStudioHost().workspace.cloneRepository) {
      notify(t("当前运行环境不支持直接克隆仓库，请在终端运行 git clone 后打开文件夹。"), true);
      return;
    }
    setCloneDialogOpen(true);
  };
  const lastActivityRequest = useRef(0);
  useEffect(() => {
    if (!activityRequest || activityRequest.token === lastActivityRequest.current) return;
    lastActivityRequest.current = activityRequest.token;
    changeLayout({ sidebarOpen: true, sidebarActivity: activityRequest.id });
    if (activityRequest.id === "search") codeSearch.focus(activityRequest.replace);
  }, [activityRequest, changeLayout]);

  useEffect(() => {
    const ownedModels = models.current;
    void files.recents().then(setRecents, noAction);
    return () => ownedModels.forEach(({ model }) => model.dispose());
  }, []);
  useEffect(() => {
    if (!dirty) return;
    const preventUnload = (event: BeforeUnloadEvent) => event.preventDefault();
    window.addEventListener("beforeunload", preventUnload);
    return () => window.removeEventListener("beforeunload", preventUnload);
  }, [dirty]);
  useEffect(() => {
    onEditorState({ dirty, canSave, canSaveAs, canClose, canSaveAll, editorGroups, editorTitle });
  }, [
    dirty,
    canSave,
    canSaveAs,
    canClose,
    canSaveAll,
    editorGroupSignature,
    editorTitle,
    onEditorState,
  ]);
  useEffect(() => {
    if (!focusRecent) return;
    recentSection.current?.scrollIntoView({ block: "nearest" });
    recentSection.current?.focus({ preventScroll: true });
  }, [focusRecent]);

  async function perform(action: () => Promise<void>) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    try {
      await action();
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError"))
        notify(t(error instanceof Error ? error.message : String(error)), true);
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  }
  async function remember(handle: LocalEntry) {
    try {
      setRecents(await files.remember(handle));
    } catch {
      // An unavailable history store should not prevent opening a file.
    }
  }
  async function openLocalFile(handle: LocalFile, reopen?: EditorView) {
    const existing = await Promise.all(
      documents.map((doc) => doc.handle && files.sameEntry(doc.handle, handle).catch(() => false)),
    );
    const index = existing.indexOf(true);
    if (index !== -1) {
      const id = documents[index].id;
      const target = openGroup(id);
      setActive(id, target);
      focusGroup(target);
    } else {
      const value = await files.readText(handle);
      const id = crypto.randomUUID();
      setDocuments((previous) => [
        ...previous,
        { id, name: handle.name, value, saved: value, handle },
      ]);
      const target = openGroup(id);
      const preview =
        !reopen &&
        editorPreviewTabs &&
        replaceablePreview(
          groupsRef.current.find(({ id }) => id === target),
          id,
          (path) => {
            const previous = documents.find((doc) => doc.id === path);
            return !!previous?.handle && previous.value === previous.saved;
          },
        );
      if (preview) closeTabs([preview.path], target, true);
      setGroups((previous) =>
        openEditorView(previous, target, id, {
          presentation: reopen?.presentation,
          transient: !reopen && editorPreviewTabs,
        }),
      );
      focusGroup(target);
    }
    await remember(handle);
  }
  const openFolder = openProject;
  function openFile() {
    void perform(async () => {
      const handle = await files.pickFile();
      if (handle) await openLocalFile(handle);
    });
  }
  function openRecent(handle: LocalEntry) {
    void perform(async () => {
      if (handle.kind === "directory") await files.openRecentFolder(handle);
      else await openLocalFile(handle);
    });
  }
  function newFile() {
    if (busyRef.current) return;
    const id = crypto.randomUUID();
    const name = t("未命名-{0}", { 0: ++sequence.current }) + ".txt";
    setDocuments((previous) => [...previous, { id, name, value: "", saved: "" }]);
    const target = openGroup();
    setActive(id, target);
    focusGroup(target);
  }
  function showWelcome() {
    setActive(welcomeId);
  }
  function showRecents() {
    showWelcome();
    setFocusRecent((previous) => previous + 1);
  }
  function closeTabs(ids: string[], groupId: string, keepGroup = false, received?: LocalDocument) {
    let next = groupsRef.current;
    const closing = new Set<string>();
    const closed: typeof closedEditors = [];
    let completed = true;
    for (const id of ids) {
      const view = next.find((item) => item.id === groupId)?.views.find((item) => item.path === id);
      if (!view) continue;
      const doc = documentsRef.current.find((item) => item.id === id);
      if (
        doc &&
        doc !== received &&
        editorViewCount(next, id) === 1 &&
        doc.value !== doc.saved &&
        !window.confirm(t("放弃此文件的未保存修改？"))
      ) {
        completed = false;
        break;
      }
      if (!keepGroup && !received && (doc?.handle || id === welcomeId || id === settingsId))
        closed.unshift({ view, handle: doc?.handle });
      next = closeEditorView(next, groupId, id, keepGroup);
      if (!editorViewCount(next, id)) closing.add(id);
    }
    if (next === groupsRef.current) return completed;
    if (closed.length) setClosedEditors((previous) => [...closed, ...previous].slice(0, 20));
    groupsRef.current = next;
    setGroups(next);
    if (!next.some(({ id }) => id === focused)) focusGroup(next[0].id);
    setCloseFocusRequest((previous) => previous + 1);
    setDocuments((previous) => previous.filter((item) => !closing.has(item.id)));
    for (const [path, { model }] of models.current) {
      if (!closing.has(path.split("/")[0])) continue;
      models.current.delete(path);
      requestAnimationFrame(() => model.dispose());
    }
    return completed;
  }
  function close(id: string) {
    if (!busyRef.current) closeTabs([id], group.id);
  }
  async function saveDocument(doc: LocalDocument, as: boolean) {
    const { id, value, saved, name } = doc;
    let handle = doc.handle;
    if (!handle || as) {
      handle = await files.pickSave(name);
      if (!handle) return false;
    }
    if (
      doc.handle &&
      (await files.sameEntry(doc.handle, handle)) &&
      (await files.readText(handle)) !== saved
    ) {
      throw new Error("文件已在外部修改。请另存为其他文件。");
    }
    const destination = handle;
    if (
      (
        await Promise.all(
          documentsRef.current
            .filter((doc) => doc.id !== id)
            .map(
              (doc) => doc.handle && files.sameEntry(doc.handle, destination).catch(() => false),
            ),
        )
      ).includes(true)
    ) {
      throw new Error("另一个编辑器已打开此文件。请选择其他位置。");
    }
    await files.writeText(handle, value);
    const savedName = handle.name;
    const markSaved = (item: LocalDocument) =>
      item.id === id ? { ...item, handle, name: savedName, saved: value } : item;
    documentsRef.current = documentsRef.current.map(markSaved);
    setDocuments((previous) => previous.map(markSaved));
    await remember(handle);
    return true;
  }
  function save(as: boolean) {
    if (!current || (!as && !canSave)) return;
    void perform(async () => {
      await saveDocument(current, as);
    });
  }

  function split(group: EditorGroup, direction: SplitDirection, view?: EditorView) {
    const target = addGroup(group.id, direction, view?.path);
    if (view?.presentation)
      setGroups((previous) =>
        updateEditorView(previous, target, view.path, { presentation: view.presentation }),
      );
    focusGroup(target);
    setCloseFocusRequest((previous) => previous + 1);
  }

  function runGroupCommand(id: string) {
    if (!isEditorGroupCommand(id) || !editorGroups.includes(id) || busyRef.current) return;
    switch (id) {
      case "editors.split":
        split(
          group,
          "right",
          group.views.find((view) => view.path === active),
        );
        break;
      case "editors.focus1":
      case "editors.focus2":
      case "editors.focus3":
        focusGroup(groupLayout.order[focusEditorGroupIndex[id]]);
        setCloseFocusRequest((previous) => previous + 1);
        break;
      case "editors.previous":
      case "editors.next": {
        const tabs = orderedEditorViews(group.views);
        const tab = adjacentEditor(
          tabs,
          tabs.findIndex((view) => view.path === active),
          id === "editors.next",
        );
        if (!tab) break;
        setActive(tab.path);
        setCloseFocusRequest((previous) => previous + 1);
        break;
      }
      case "editors.keep":
        if (active)
          setGroups((previous) =>
            updateEditorView(previous, group.id, active, { transient: false }),
          );
        break;
      case "editors.closeGroup":
        closeTabs(
          orderedEditorViews(group.views).map((view) => view.path),
          group.id,
        );
        break;
      case "editors.closeAll":
        for (const item of groups) {
          if (
            !closeTabs(
              orderedEditorViews(item.views).map((view) => view.path),
              item.id,
            )
          )
            break;
        }
        break;
      case "editors.reopen": {
        const [closed, ...remaining] = closedEditors;
        setClosedEditors(remaining);
        if (closed.handle) void perform(() => openLocalFile(closed.handle!, closed.view));
        else setActive(closed.view.path);
        break;
      }
    }
  }

  useImperativeHandle(ref, () => ({
    run(id) {
      if (isEditorGroupCommand(id)) {
        runGroupCommand(id);
        return;
      }
      switch (id) {
        case "file.untitled":
          newFile();
          break;
        case "file.open":
          openFile();
          break;
        case "file.openFolder":
          openFolder();
          break;
        case "file.recent":
          showRecents();
          break;
        case "document.save":
          save(false);
          break;
        case "file.saveAs":
          save(true);
          break;
        case "file.saveAll":
          void perform(async () => {
            for (const { id } of documentsRef.current) {
              const doc = documentsRef.current.find((item) => item.id === id);
              if (doc && doc.value !== doc.saved && !(await saveDocument(doc, false))) break;
            }
          });
          break;
        case closeDocumentCommand.id:
          if (active) close(active);
          break;
        case "help.welcome":
          showWelcome();
          break;
        case "settings.open":
          setActive(settingsId);
          break;
      }
    },
  }));
  useEffect(() => {
    const onSaveKey = (event: KeyboardEvent) => {
      if (
        getStudioHost().workspace.setMenu ||
        !(event.metaKey || event.ctrlKey) ||
        event.altKey ||
        event.key.toLowerCase() !== "s"
      )
        return;
      event.preventDefault();
      if (current) save(event.shiftKey);
    };
    window.addEventListener("keydown", onSaveKey, true);
    return () => window.removeEventListener("keydown", onSaveKey, true);
  });

  const action = (icon: string, label: string, run: () => void, localize = true) => (
    <button className="welcome-link" type="button" disabled={busy} onClick={run}>
      <Icon name={icon} size={17} />
      {localize ? t(label) : label}
    </button>
  );
  const guide = (icon: string, title: string, description: string, link: React.ReactNode) => (
    <details className="welcome-guide">
      <summary>
        <Icon name={icon} size={18} />
        <span>{t(title)}</span>
        <Icon name="chevron" size={14} />
      </summary>
      <div>
        <p>{t(description)}</p>
        {link}
      </div>
    </details>
  );
  type LocalTransfer = { document?: LocalDocument; view: EditorView };
  useIncomingEditor<LocalTransfer>(({ document, view }) => {
    if (document) {
      setDocuments([document]);
      if (!document.handle) sequence.current += 1;
    }
    setGroups(openEditorView([emptyEditorGroup()], primaryEditorGroup, view.path, view));
  });
  function tabsFor(group: EditorGroup) {
    return orderedEditorViews(group.views).flatMap((view) => {
      const doc = documents.find((item) => item.id === view.path);
      const isExtension = view.path === extensionDocId && Boolean(extensionDoc);
      const isDocs = view.path === docsId;
      const special = view.path === welcomeId || view.path === settingsId || isExtension || isDocs;
      if (!doc && !special) return [];
      const label =
        doc?.name ??
        (isExtension
          ? (extensionDoc?.entry.name ?? t("扩展"))
          : isDocs
            ? t("Tex Studio 文档")
            : t(view.path === welcomeId ? "欢迎" : "设置"));
      return [
        {
          id: view.path,
          label,
          view,
          doc,
          icon: doc
            ? "file"
            : isExtension
              ? "extensions"
              : isDocs
                ? "library"
                : view.path === welcomeId
                  ? "sparkles"
                  : "settings",
          focused: group.activePath === view.path,
          dirty: !!doc && doc.value !== doc.saved,
          pinned: view.pinned,
          transient: view.transient,
          action: { label: t("关闭 {0}", { 0: label }), icon: "close" },
        },
      ];
    });
  }
  function toggleGroupLock(id: string) {
    const next = toggleEditorGroupLock(groupsRef.current, id);
    groupsRef.current = next;
    setGroups(next);
  }
  function tabMenuItems(group: EditorGroup, id?: string) {
    const tabs = tabsFor(group);
    const index = tabs.findIndex((tab) => tab.id === (id ?? group.activePath));
    const tab = tabs[index];
    const doc = tab?.doc;
    const close = (targets: typeof tabs) =>
      !busy && targets.length
        ? () =>
            closeTabs(
              targets.map((entry) => entry.id),
              group.id,
            )
        : undefined;
    const transfer = (move: boolean) => {
      if (!tab) return;
      openEditorWindow<LocalTransfer>(
        "empty",
        { document: doc, view: tab.view },
        move
          ? () => {
              const current = documentsRef.current.find((item) => item.id === tab.id);
              if (current === doc && !busyRef.current) closeTabs([tab.id], group.id, false, doc);
              else notify(t("原编辑器在传输期间发生变化，已保留。"));
            }
          : undefined,
        notify,
      );
    };
    const groupActions = {
      split: !busy ? (direction: SplitDirection) => split(group, direction, tab?.view) : undefined,
      move: !busy && tab ? () => transfer(true) : undefined,
      copy: !busy && tab ? () => transfer(false) : undefined,
    };
    if (!id) {
      const items = editorTabBarItems({
        ...groupActions,
        create: {
          label: "",
          run: !busy ? newFile : undefined,
          shortcut: emptyEditorItems.find((item) => item.id === "file.untitled")?.shortcut,
        },
        open: {
          ...emptyEditorItems.find((item) => item.id === "file.open"),
          label: "",
          run: !busy ? openFile : undefined,
        },
        configure: () => {
          setActive(settingsId, group.id);
          setSettingsRequest((previous) => ({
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
    return editorTabItems({
      ...groupActions,
      close: tab && close([tab]),
      closeOthers: close(tabs.filter((entry) => entry.id !== id)),
      closeRight: tab && close(tabs.slice(index + 1)),
      closeSaved: close(tabs.filter((entry) => !entry.dirty && (!entry.doc || entry.doc.handle))),
      closeAll: close(tabs),
      copyRelativePath: doc?.handle ? () => copyEditorPath(doc.name, notify) : undefined,
      reopen:
        tab && doc && /\.(md|markdown)$/i.test(doc.name)
          ? () => {
              showEditorPicker(
                fileOpeners("markdown").map(({ label, mode }) => ({
                  id: `studio.editor:reopen:${mode}`,
                  group: t("打开方式"),
                  label,
                  checked: mode === (tab.view.presentation ?? "source"),
                  run: () => {
                    setGroups((previous) =>
                      openEditorView(previous, group.id, tab.id, {
                        presentation: mode,
                        transient: false,
                      }),
                    );
                    focusGroup(group.id);
                  },
                })),
              );
            }
          : undefined,
      keep: tab?.view.transient
        ? () =>
            setGroups((previous) => updateEditorView(previous, group.id, id, { transient: false }))
        : undefined,
      pin: tab
        ? () =>
            setGroups((previous) =>
              updateEditorView(previous, group.id, id, {
                pinned: !tab.view.pinned,
                transient: false,
              }),
            )
        : undefined,
      pinned: tab?.view.pinned,
    });
  }
  function moreItems(group: EditorGroup): NavigatorMenuItem[] {
    const menu = tabMenuItems(group, group.activePath ?? "none");
    return [menu[0], menu[1], menu[4], menu[3]];
  }
  const showFolders = layout.explorerFolders !== false;
  const showOutline = layout.explorerOutline !== false;
  const showTimeline = layout.explorerTimeline !== false;
  const explorerViewItems: NavigatorMenuItem[] = [
    {
      label: t("文件夹"),
      checkbox: true,
      checked: showFolders,
      run: () => changeLayout({ explorerFolders: !showFolders }),
    },
    {
      label: t("大纲"),
      checkbox: true,
      checked: showOutline,
      run: () => changeLayout({ explorerOutline: !showOutline }),
    },
    {
      label: t("时间线"),
      checkbox: true,
      checked: showTimeline,
      run: () => changeLayout({ explorerTimeline: !showTimeline }),
    },
  ];
  const activityItems = coreItems.map(({ id, label, icon, shortcutKey }) => ({
    id,
    label,
    icon: <Icon name={icon} size={19} />,
    shortcut: shortcutKey ? workbenchBindings(macKeys, false)[`workspace.${id}`]?.[0] : undefined,
  }));
  function emptyGroupMenu(group: EditorGroup) {
    return editorGroupMenuItems(emptyEditorItems, {
      split: busy
        ? undefined
        : (direction) => {
            focusGroup(addGroup(group.id, direction));
            setCloseFocusRequest((request) => request + 1);
          },
      locked: group.locked,
      toggleLock: () => toggleGroupLock(group.id),
      closeGroup:
        group.id === primaryEditorGroup || group.views.length
          ? undefined
          : () => {
              const next = groupsRef.current.filter((item) => item.id !== group.id);
              groupsRef.current = next;
              setGroups(next);
              focusGroup(next[0].id);
              setCloseFocusRequest((request) => request + 1);
            },
    });
  }

  function renderWelcome(group: EditorGroup) {
    return (
      <EmptyEditorArea
        className="welcome-scroll"
        label={t("欢迎")}
        role="tabpanel"
        items={emptyGroupMenu(group)}
      >
        <div className="welcome-page">
          <header>
            <h1>Tex Studio</h1>
            <p>{t("从文件、文件夹或已有工程开始。")}</p>
          </header>
          <div className="welcome-columns">
            <div>
              <section aria-labelledby={sectionId + group.id + "-start"}>
                <h2 id={sectionId + group.id + "-start"}>{t("启动")}</h2>
                {action("new-file", "新建文本文件", newFile)}
                {action("file", "打开文件…", openFile)}
                {action("folder", "打开文件夹…", openFolder)}
              </section>
              <section
                className="welcome-recents"
                aria-labelledby={sectionId + group.id + "-recent"}
                ref={group.id === focused ? recentSection : undefined}
                tabIndex={-1}
              >
                <h2 id={sectionId + group.id + "-recent"}>{t("最近")}</h2>
                {recents.length ? (
                  recents.map(({ id, handle }) => (
                    <div className="welcome-recent-row" key={id}>
                      {action(
                        handle.kind === "directory" ? "folder" : "file",
                        handle.name,
                        () => openRecent(handle),
                        false,
                      )}
                      <button
                        className="icon-button welcome-forget"
                        type="button"
                        disabled={busy}
                        aria-label={t("从最近列表移除 {0}", { 0: handle.name })}
                        title={t("从最近列表移除 {0}", { 0: handle.name })}
                        onClick={() => void perform(async () => setRecents(await files.forget(id)))}
                      >
                        <Icon name="close" size={14} />
                      </button>
                    </div>
                  ))
                ) : (
                  <p>{t("最近打开的本地文件和文件夹会显示在这里。")}</p>
                )}
              </section>
            </div>
            <section aria-labelledby={sectionId + group.id + "-guides"}>
              <h2 id={sectionId + group.id + "-guides"}>{t("演练")}</h2>
              {guide(
                "sparkles",
                "开始使用 Tex Studio",
                "打开工程目录后可使用工程检查、模型和专业图纸。",
                action("folder", "打开文件夹…", openProject),
              )}
              {guide(
                "folder",
                "浏览本地文件夹",
                "选择一个文件夹，在资源管理器中浏览，并打开其中的文本文件。",
                action("folder", "打开文件夹…", openFolder),
              )}
              {guide(
                "edit",
                "编辑和保存文本",
                "新建文本或打开现有文件，在文件菜单中选择保存。",
                action("new-file", "新建文本文件", newFile),
              )}
            </section>
          </div>
        </div>
      </EmptyEditorArea>
    );
  }

  function renderContent(group: EditorGroup) {
    if (group.activePath === welcomeId) return renderWelcome(group);
    if (group.activePath === settingsId)
      return <Settings api={api} titlebar={titlebarSettings} categoryRequest={settingsRequest} />;
    if (group.activePath === docsId)
      return <StudioDocs topicId={docsTopic} onSelectTopic={setDocsTopic} />;
    if (group.activePath === extensionDocId && extensionDoc) {
      return extensions.renderDocument(extensionDoc, (version) =>
        setExtensionDoc((previous) =>
          previous ? { ...previous, version, intent: undefined } : previous,
        ),
      );
    }
    const doc = documents.find((item) => item.id === group.activePath);
    if (!doc)
      return <EmptyEditorArea className="welcome-no-editor" items={emptyGroupMenu(group)} />;
    const path = doc.id + "/" + doc.name;
    const changeContent = (value: string) => {
      setGroups((previous) =>
        previous.map((item) => ({
          ...item,
          views: item.views.map((view) =>
            view.path === doc.id && view.transient ? { ...view, transient: false } : view,
          ),
        })),
      );
      setDocuments((previous) =>
        previous.map((item) =>
          item.id === doc.id && item.value !== value ? { ...item, value } : item,
        ),
      );
    };
    const presentation = group.views.find((view) => view.path === doc.id)?.presentation;
    return (
      <div className="welcome-document" role="tabpanel" aria-label={doc.name}>
        {presentation === "preview" ? (
          <MarkdownPreview content={doc.value} />
        ) : presentation === "markdown-editor" ? (
          <MarkdownEditor path={path} value={doc.value} onChange={changeContent} />
        ) : (
          <SourceEditor
            path={path}
            viewId={group.id}
            value={doc.value}
            location={doc.location}
            models={models.current}
            visible
            onChange={changeContent}
            onFocusHandled={noAction}
            onOpenCommandPalette={onOpenCommandPalette}
            onStatus={(status) => {
              if (group.id === focused) setCursor({ line: status.line, column: status.column });
            }}
          />
        )}
      </div>
    );
  }

  return (
    <>
      <WorkbenchLayout
        layout={layout}
        change={changeLayout}
        activity={
          <ActivityBar
            active={activity}
            items={activityItems}
            select={(id) => changeLayout({ sidebarOpen: true, sidebarActivity: id })}
            layout={layout}
            change={changeLayout}
          />
        }
        sidebar={
          <NavigatorPanel
            className="core-sidebar"
            data-activity={activity}
            title={t(coreSidebarTitles[activity])}
            actions={
              activity === "explorer" ? (
                <NavigatorMenu label={t("资源管理器更多操作")} items={explorerViewItems} />
              ) : activity === "search" ? (
                codeSearch.actions
              ) : activity === "extensions" ? (
                extensions.actions
              ) : undefined
            }
            headingProps={activity === "extensions" ? extensions.headingProps : undefined}
          >
            <NavigatorPage hidden={activity !== "explorer"} aria-label={t("资源管理器内容")}>
              <div className="welcome-explorer">
                <SidePaneContainer
                  panes={[
                    ...(showFolders
                      ? [
                          {
                            id: "workspace",
                            title: t("无打开的文件夹"),
                            open: workspaceOpen,
                            onOpenChange: setWorkspaceOpen,
                            defaultWeight: 3,
                            minBodyHeight: 72,
                            body: (
                              <SideWelcomeGuide
                                blocks={[
                                  { kind: "text", content: t("尚未打开文件夹。") },
                                  {
                                    kind: "button",
                                    label: t("打开文件夹"),
                                    onClick: openFolder,
                                    disabled: busy,
                                    primary: true,
                                  },
                                  { kind: "text", content: t("可以在本地克隆仓库。") },
                                  {
                                    kind: "button",
                                    label: t("克隆仓库"),
                                    onClick: requestCloneRepository,
                                    disabled: busy,
                                    primary: true,
                                  },
                                  {
                                    kind: "text",
                                    muted: true,
                                    content: (
                                      <>
                                        {t(
                                          "若要详细了解如何在 Tex Studio 中使用 Git 和源代码管理，请",
                                        )}
                                        <button
                                          type="button"
                                          className="side-welcome-doc-link"
                                          onClick={() => openDocs("git")}
                                        >
                                          {t("参阅我们的文档")}
                                        </button>
                                        {t("。")}
                                      </>
                                    ),
                                  },
                                ]}
                              />
                            ),
                          } satisfies SidePaneDescriptor,
                        ]
                      : []),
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
                                document={
                                  current && active !== welcomeId
                                    ? { name: current.name, value: current.value }
                                    : undefined
                                }
                                cursor={cursor}
                                onNavigate={(range) => {
                                  if (current)
                                    revealSourceOutline(
                                      current.id + "/" + current.name,
                                      models.current,
                                      range,
                                      group.id,
                                    );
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
                              <SidePane
                                id="timeline"
                                className="welcome-side-section welcome-timeline-section"
                                bodyClassName="timeline-body"
                                title={t("时间线")}
                                open={controls.open}
                                onOpenChange={controls.onOpenChange}
                                bodyHeight={controls.bodyHeight}
                              >
                                <p className="core-hint">{t("打开文件后可查看时间线。")}</p>
                              </SidePane>
                            ),
                          } satisfies SidePaneDescriptor,
                        ]
                      : []),
                  ]}
                  onCommitHeights={(committed) => {
                    if (committed.outline !== undefined || committed.timeline !== undefined) {
                      changeLayout({
                        ...(committed.outline !== undefined
                          ? { outlineHeight: committed.outline }
                          : {}),
                        ...(committed.timeline !== undefined
                          ? { timelineHeight: committed.timeline }
                          : {}),
                      });
                    }
                  }}
                />
              </div>
            </NavigatorPage>
            <NavigatorPage hidden={activity !== "search"} aria-label={t("搜索内容")}>
              {codeSearch.sidebar}
            </NavigatorPage>
            <NavigatorPage hidden={activity !== "scm"} aria-label={t("源代码管理")}>
              <SideWelcomeGuide
                blocks={[
                  {
                    kind: "text",
                    content: t("为了使用 Git 功能，可打开包含 Git 仓库的文件夹或从 URL 克隆。"),
                  },
                  {
                    kind: "button",
                    label: t("打开文件夹"),
                    onClick: openFolder,
                    disabled: busy,
                    primary: true,
                  },
                  {
                    kind: "button",
                    label: t("克隆仓库"),
                    onClick: requestCloneRepository,
                    disabled: busy,
                    primary: true,
                  },
                  {
                    kind: "text",
                    muted: true,
                    content: (
                      <>
                        {t("若要详细了解如何在 Tex Studio 中使用 Git 和源代码管理，请")}
                        <button
                          type="button"
                          className="side-welcome-doc-link"
                          onClick={() => openDocs("git")}
                        >
                          {t("参阅我们的文档")}
                        </button>
                        {t("。")}
                      </>
                    ),
                  },
                ]}
              />
            </NavigatorPage>
            <NavigatorPage hidden={activity !== "run"} aria-label={t("运行与验证")}>
              <SideWelcomeGuide
                blocks={[
                  {
                    kind: "text",
                    content: t(
                      "打开包含 Texsys 工程或 launch.json 的文件夹，即可运行物理验证（DRC / LVS / RC）、寄生提取（PEX）及高精度仿真。",
                    ),
                  },
                  {
                    kind: "button",
                    label: t("打开文件夹"),
                    onClick: openFolder,
                    disabled: busy,
                    primary: true,
                  },
                  {
                    kind: "text",
                    muted: true,
                    content: t(
                      "打开工程后将自动发现物理验证、PEX 与仿真配置，并兼容标准 .vscode/launch.json。",
                    ),
                  },
                ]}
              />
            </NavigatorPage>
            {extensions.page}
            <NavigatorPage hidden={activity !== "library"} aria-label={t("母版库")}>
              <div className="welcome-explorer">
                <SidePaneContainer
                  panes={[
                    {
                      id: "library-guide",
                      title: t("无打开的项目"),
                      open: libraryGuideOpen,
                      onOpenChange: setLibraryGuideOpen,
                      defaultWeight: 2,
                      minBodyHeight: 140,
                      body: (
                        <SideWelcomeGuide
                          blocks={[
                            {
                              kind: "text",
                              content: t(
                                "打开工程目录以按 Macro / Cell / Device 浏览项目母版与依赖包。",
                              ),
                            },
                            {
                              kind: "button",
                              label: t("打开文件夹"),
                              onClick: openFolder,
                              disabled: busy,
                              primary: true,
                            },
                            {
                              kind: "text",
                              content: t("也可以在本地克隆包含部件库的工程仓库。"),
                            },
                            {
                              kind: "button",
                              label: t("克隆仓库"),
                              onClick: requestCloneRepository,
                              disabled: busy,
                              primary: true,
                            },
                            {
                              kind: "text",
                              muted: true,
                              content: (
                                <>
                                  {t("若要了解母版库与工程能力包管理，请")}
                                  <button
                                    type="button"
                                    className="side-welcome-doc-link"
                                    onClick={() => openDocs("library")}
                                  >
                                    {t("参阅我们的文档")}
                                  </button>
                                  {t("。")}
                                </>
                              ),
                            },
                          ]}
                        />
                      ),
                    },
                    {
                      id: "library-local-folders",
                      title: t("本机外部库目录"),
                      badge: libraryFolders.length,
                      open: libraryLocalOpen,
                      onOpenChange: setLibraryLocalOpen,
                      preferredHeight: 190,
                      minBodyHeight: 72,
                      body: (
                        <div className="side-welcome-guide">
                          <form
                            className="side-welcome-library-form"
                            onSubmit={(event) => {
                              event.preventDefault();
                              addLocalLibraryFolder();
                            }}
                          >
                            <input
                              aria-label={t("库目录路径")}
                              placeholder={t("输入本机部件库目录路径")}
                              value={libraryFolderDraft}
                              onChange={(event) => setLibraryFolderDraft(event.target.value)}
                            />
                            <button type="submit" disabled={!libraryFolderDraft.trim()}>
                              {t("添加")}
                            </button>
                          </form>
                          {libraryFolders.length > 0 ? (
                            <ul className="side-welcome-library-list">
                              {libraryFolders.map((folder) => (
                                <li className="side-welcome-library-item" key={folder}>
                                  <Icon name="folder" size={14} />
                                  <span title={folder}>{folder}</span>
                                  <button
                                    type="button"
                                    className="side-welcome-library-remove"
                                    aria-label={t("移除外部库目录 {0}", { 0: folder })}
                                    title={t("移除")}
                                    onClick={() => removeLocalLibraryFolder(folder)}
                                  >
                                    <Icon name="close" size={13} />
                                  </button>
                                </li>
                              ))}
                            </ul>
                          ) : (
                            <p className="side-welcome-footer">{t("尚未登记本机外部库目录。")}</p>
                          )}
                        </div>
                      ),
                    },
                  ]}
                />
              </div>
            </NavigatorPage>
            <NavigatorPage hidden={activity !== "instances"} aria-label={t("项目组成")}>
              <div className="welcome-explorer">
                <SidePaneContainer
                  panes={[
                    {
                      id: "instances-guide",
                      title: t("无打开的项目"),
                      open: instancesGuideOpen,
                      onOpenChange: setInstancesGuideOpen,
                      defaultWeight: 3,
                      minBodyHeight: 140,
                      body: (
                        <SideWelcomeGuide
                          blocks={[
                            {
                              kind: "text",
                              content: t(
                                "打开 Texsys 工程目录以浏览系统组成、端口连接与参数覆盖。",
                              ),
                            },
                            {
                              kind: "button",
                              label: t("打开文件夹"),
                              onClick: openFolder,
                              disabled: busy,
                              primary: true,
                            },
                            {
                              kind: "text",
                              content: t("也可以在本地克隆已有工程仓库。"),
                            },
                            {
                              kind: "button",
                              label: t("克隆仓库"),
                              onClick: requestCloneRepository,
                              disabled: busy,
                              primary: true,
                            },
                            {
                              kind: "text",
                              muted: true,
                              content: (
                                <>
                                  {t("若要了解 Macro / Cell / Device 建模与项目组成，请")}
                                  <button
                                    type="button"
                                    className="side-welcome-doc-link"
                                    onClick={() => openDocs("composition")}
                                  >
                                    {t("参阅我们的文档")}
                                  </button>
                                  {t("。")}
                                </>
                              ),
                            },
                          ]}
                        />
                      ),
                    },
                    ...(
                      [
                        ["macro", "Macro", "system"],
                        ["cell", "Cell", "module"],
                        ["device", "Device", "cube"],
                      ] as const
                    ).map(([tierId, tierLabel, tierIcon]) => ({
                      id: `welcome-tier-${tierId}`,
                      title: tierLabel,
                      icon: tierIcon,
                      badge: 0,
                      dataTier: tierId,
                      open: welcomeTierOpen[tierId],
                      onOpenChange: (nextOpen: boolean) =>
                        setWelcomeTierOpen((previous) => ({ ...previous, [tierId]: nextOpen })),
                      preferredHeight: 88,
                      minBodyHeight: 48,
                      body: (
                        <p className="core-tier-section-empty">
                          {t("打开 Texsys 工程目录后，此层级将显示对应的工程实例。")}
                        </p>
                      ),
                    })),
                  ]}
                />
              </div>
            </NavigatorPage>
          </NavigatorPanel>
        }
        inspector={
          <AgentPanel
            workspace="empty"
            visible={layout.inspectorOpen}
            maximized={Boolean(layout.inspectorMaximized)}
            onToggleMaximize={() =>
              changeLayout({ inspectorMaximized: !layout.inspectorMaximized, inspectorOpen: true })
            }
          />
        }
        bottom={
          <WorkbenchBottomPanel
            layout={layout}
            changeLayout={changeLayout}
            taskPanel={<p className="core-hint">{t("打开项目后可查看任务与日志。")}</p>}
            dirty={false}
            notify={notify}
          />
        }
      >
        <EditorGroupLayout
          tree={groupLayout.tree}
          ids={groups.map(({ id }) => id)}
          render={(id) => {
            const group = groups.find((candidate) => candidate.id === id)!;
            return (
              <EditorGroupSurface
                key={id}
                id={id}
                focused={focused === id}
                focus={() => focusGroup(id)}
                closeFocusRequest={closeFocusRequest}
                hasTabs={group.views.length > 0 || groups.length > 1}
                menuItems={(tab) => tabMenuItems(group, tab)}
                tabs={
                  <WorkspaceTabStrip
                    className="welcome-tabs"
                    label={t("编辑器标签页")}
                    tabs={tabsFor(group)}
                    editorMenuId={(tab) => tab}
                    onKeep={(path) =>
                      setGroups((previous) =>
                        updateEditorView(previous, id, path, { transient: false }),
                      )
                    }
                    onSelect={(path) => setActive(path, id)}
                    onAction={(path) => {
                      if (!busyRef.current) closeTabs([path], id);
                    }}
                  />
                }
                actions={
                  <NavigatorMenu
                    label={t("更多操作")}
                    items={moreItems(group)}
                    triggerClassName="file-editor-more-action"
                  />
                }
              >
                {renderContent(group)}
              </EditorGroupSurface>
            );
          }}
        />
      </WorkbenchLayout>
      {cloneDialogOpen && (
        <CloneRepositoryDialog
          onClone={async (url) => {
            const clone = getStudioHost().workspace.cloneRepository;
            if (!clone) throw new Error(t("当前运行环境不支持直接克隆仓库。"));
            return clone(url);
          }}
          onClose={() => setCloneDialogOpen(false)}
        />
      )}
    </>
  );
}
