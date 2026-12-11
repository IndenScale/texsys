import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Icon } from "./ui";
import { useCoreWorkspace } from "./CoreWorkspace";
import { NavigatorMenu, type NavigatorMenuItem } from "./NavigatorMenu";
import { formatBadgeCount, InlineTabStrip } from "./atomstudio/WorkspaceTabs";
import {
  computeBottomPanelHeaderLayout,
  computeTerminalHoverCardPosition,
  type BottomPanelHeaderLayout,
  type TerminalHoverCardPosition,
} from "./bottomPanelLayout";
import { t } from "./i18n";
import type { StudioLayout } from "./sdk";
import {
  TerminalPane,
  type TerminalControls,
  type TerminalInfo,
  type TerminalProfile,
  type TerminalSession,
} from "./TerminalPane";
import { useUserPreferences } from "./user-preferences";
import { OutputToolbar, OutputViewport, useOutputPanelState } from "./OutputPanel";
import "./terminal.css";

function createSession(profile: TerminalProfile = "default", command?: string): TerminalSession {
  return { id: crypto.randomUUID(), profile, command };
}

function sessionName(session: TerminalSession) {
  return (
    session.name ??
    session.info?.shell ??
    (session.profile === "default" ? "Shell" : session.profile)
  );
}

function splitProblemPath(filePath: string): { fileName: string; dirPath: string } {
  const normalized = filePath.replace(/\\/g, "/");
  const lastSlash = normalized.lastIndexOf("/");
  if (lastSlash === -1) return { fileName: normalized, dirPath: "" };
  return {
    fileName: normalized.slice(lastSlash + 1),
    dirPath: normalized.slice(0, lastSlash),
  };
}

function panelMaximizeIcon(
  position: "bottom" | "left" | "right",
  maximized: boolean,
): "chevron-up" | "chevron-down" | "chevron-left" | "chevron-right" {
  if (position === "left") return maximized ? "chevron-left" : "chevron-right";
  if (position === "right") return maximized ? "chevron-right" : "chevron-left";
  return maximized ? "chevron-down" : "chevron-up";
}

export type PanelTabDefinition = {
  id: string;
  label: string;
  icon: string;
};

export const PANEL_TABS: PanelTabDefinition[] = [
  { id: "problems", label: "问题", icon: "warning" },
  { id: "output", label: "输出", icon: "file" },
  { id: "tasks", label: "任务与日志", icon: "system" },
  { id: "debug", label: "调试控制台", icon: "code" },
  { id: "terminal", label: "终端", icon: "terminal" },
  { id: "ports", label: "端口", icon: "cube" },
  { id: "comments", label: "注释", icon: "info" },
];

const DEFAULT_HIDDEN_TABS = ["tasks", "debug", "ports", "comments"];

export type BottomPanelContextMenu =
  | { type: "header"; point: { x: number; y: number } }
  | { type: "tab"; tabId: string; point: { x: number; y: number } }
  | { type: "session"; sessionId: string; point: { x: number; y: number } }
  | { type: "terminal-viewport"; sessionId: string; point: { x: number; y: number } }
  | { type: "actions-toolbar"; actionId?: string; point: { x: number; y: number } };

type HoveredTerminalSession = {
  id: string;
  anchor: HTMLElement;
  variant: "header" | "sidebar";
};

function TerminalHoverCard({
  session,
  anchor,
  variant,
  onMouseEnter,
  onMouseLeave,
  onDismiss,
}: {
  session: TerminalSession;
  anchor: HTMLElement;
  variant: "header" | "sidebar";
  onMouseEnter: () => void;
  onMouseLeave: () => void;
  onDismiss: () => void;
}) {
  const cardRef = useRef<HTMLDivElement>(null);
  const [position, setPosition] = useState<TerminalHoverCardPosition | null>(null);

  useLayoutEffect(() => {
    const place = () => {
      const cardEl = cardRef.current;
      if (!cardEl || !anchor.isConnected) {
        onDismiss();
        return;
      }
      const anchorRect = anchor.getBoundingClientRect();
      if (anchorRect.width <= 0 && anchorRect.height <= 0) {
        onDismiss();
        return;
      }
      const cardRect = cardEl.getBoundingClientRect();
      setPosition(
        computeTerminalHoverCardPosition({
          anchor: anchorRect,
          card: { width: cardRect.width, height: cardRect.height },
          viewport: { width: window.innerWidth, height: window.innerHeight },
          variant,
        }),
      );
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [anchor, onDismiss, session.id, session.info?.commandLine, session.info?.pid, variant]);

  if (typeof document === "undefined") return null;

  return createPortal(
    <div
      ref={cardRef}
      className={`terminal-hover-card${position?.placement === "above" ? " is-above" : ""}`}
      role="tooltip"
      style={
        {
          left: position ? `${position.left}px` : "0px",
          top: position ? `${position.top}px` : "0px",
          visibility: position ? "visible" : "hidden",
          "--terminal-hover-arrow-left": position ? `${position.arrowLeft}px` : "20px",
        } as React.CSSProperties
      }
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
    >
      <div className="terminal-hover-title">{sessionName(session)}</div>
      <div className="terminal-hover-divider" />
      {session.info && (
        <div className="terminal-hover-meta">
          <div className="terminal-hover-row">
            <span>{t("进程 ID (PID)：{pid}", { pid: session.info.pid })}</span>
          </div>
          <div className="terminal-hover-row">
            <span>{t("命令行：{command}", { command: session.info.commandLine })}</span>
          </div>
        </div>
      )}
    </div>,
    document.body,
  );
}

export function WorkbenchBottomPanel({
  layout,
  changeLayout,
  problemsContent,
  problemsCount = 0,
  openChecks,
  taskPanel,
  dirty = true,
  notify,
}: {
  layout: StudioLayout;
  changeLayout: (patch: Partial<StudioLayout>) => void;
  problemsContent?: ReactNode;
  problemsCount?: number;
  openChecks?: () => void;
  taskPanel: ReactNode;
  dirty?: boolean;
  notify?: (message: string, isError?: boolean) => void;
}) {
  const { terminalFontSize } = useUserPreferences();
  const core = useCoreWorkspace();
  const outputState = useOutputPanelState({
    notify,
    openOutputInEditor: core?.openOutputInEditor,
    openOutputInNewWindow: core?.openOutputInNewWindow,
  });
  const sourceProblems = core?.sourceProblems ?? [];
  const totalProblems = problemsCount + sourceProblems.length;
  const [problemFilter, setProblemFilter] = useState("");
  const [severityFilter, setSeverityFilter] = useState<"all" | "error" | "warning">("all");
  const [collapsedFiles, setCollapsedFiles] = useState<Set<string>>(() => new Set());
  const filteredSourceProblems = useMemo(() => {
    const query = problemFilter.trim().toLowerCase();
    return sourceProblems.filter((problem) => {
      if (severityFilter !== "all" && problem.severity !== severityFilter) return false;
      if (!query) return true;
      return (
        problem.message.toLowerCase().includes(query) || problem.path.toLowerCase().includes(query)
      );
    });
  }, [problemFilter, severityFilter, sourceProblems]);
  const groupedProblems = useMemo(() => {
    const map = new Map<string, typeof filteredSourceProblems>();
    for (const problem of filteredSourceProblems) {
      const list = map.get(problem.path);
      if (list) list.push(problem);
      else map.set(problem.path, [problem]);
    }
    return [...map.entries()].map(([filePath, items]) => ({
      filePath,
      ...splitProblemPath(filePath),
      items: [...items].sort((a, b) => a.line - b.line || a.column - b.column),
    }));
  }, [filteredSourceProblems]);
  const allProblemsCollapsed =
    groupedProblems.length > 0 &&
    groupedProblems.every((group) => collapsedFiles.has(group.filePath));
  const toggleFileCollapsed = useCallback((filePath: string) => {
    setCollapsedFiles((previous) => {
      const next = new Set(previous);
      if (next.has(filePath)) next.delete(filePath);
      else next.add(filePath);
      return next;
    });
  }, []);
  const toggleCollapseAllProblems = useCallback(() => {
    setCollapsedFiles((previous) => {
      if (groupedProblems.every((group) => previous.has(group.filePath))) return new Set();
      return new Set(groupedProblems.map((group) => group.filePath));
    });
  }, [groupedProblems]);
  const errorProblemsCount = sourceProblems.filter((p) => p.severity === "error").length;
  const warningProblemsCount = sourceProblems.length - errorProblemsCount;
  const problemFilterMenuItems: NavigatorMenuItem[] = [
    {
      label: t("显示错误 ({count})", { count: errorProblemsCount }),
      checked: severityFilter === "all" || severityFilter === "error",
      checkbox: true,
      run: () => setSeverityFilter((current) => (current === "error" ? "all" : "error")),
    },
    {
      label: t("显示警告 ({count})", { count: warningProblemsCount }),
      checked: severityFilter === "all" || severityFilter === "warning",
      checkbox: true,
      run: () => setSeverityFilter((current) => (current === "warning" ? "all" : "warning")),
    },
    {
      label: t("显示全部"),
      separator: true,
      checked: severityFilter === "all",
      run: () => setSeverityFilter("all"),
    },
  ];
  const [sessions, setSessions] = useState<TerminalSession[]>(() => [createSession()]);
  const [primaryId, setPrimaryId] = useState(() => sessions[0].id);
  const [splitSessionId, setSplitSessionId] = useState<string | null>(null);
  const [focusedPane, setFocusedPane] = useState<"primary" | "secondary">("primary");
  const controls = useRef(new Map<string, TerminalControls>()).current;
  const panel = useRef<HTMLDivElement>(null);
  const [focusRequest, setFocusRequest] = useState(0);
  const focusedRequest = useRef(0);
  const primary = sessions.find((session) => session.id === primaryId) ?? sessions[0];
  const splitSession = sessions.find((session) => session.id === splitSessionId);
  const activeSession = (focusedPane === "secondary" ? splitSession : primary) ?? primary;
  const activeSessionId = activeSession?.id ?? "";
  const showSessionsSidebar = sessions.length > 1 || Boolean(splitSession);

  const mac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

  const [hoveredSession, setHoveredSession] = useState<HoveredTerminalSession | null>(null);
  const hoverTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const clearHoverImmediately = useCallback(() => {
    if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
    hoverTimeoutRef.current = null;
    setHoveredSession(null);
  }, []);

  const handleSessionMouseEnter = (
    id: string,
    anchor: HTMLElement,
    variant: "header" | "sidebar",
  ) => {
    if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
    hoverTimeoutRef.current = setTimeout(() => {
      if (!anchor.isConnected) return;
      setHoveredSession({ id, anchor, variant });
    }, 200);
  };

  const handleSessionMouseLeave = () => {
    if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
    hoverTimeoutRef.current = setTimeout(() => {
      setHoveredSession(null);
    }, 150);
  };

  useEffect(() => {
    return () => {
      if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
    };
  }, []);

  useEffect(() => {
    if (!layout.bottomOpen || layout.bottomTab !== "terminal") {
      clearHoverImmediately();
    }
  }, [clearHoverImmediately, layout.bottomOpen, layout.bottomTab]);

  const hoveredSessionData = hoveredSession
    ? (sessions.find((sess) => sess.id === hoveredSession.id) ?? null)
    : null;

  const addSession = useCallback((profile: TerminalProfile = "default", command?: string) => {
    const next = createSession(profile, command);
    setSessions((current) => [...current, next]);
    setPrimaryId(next.id);
    setFocusedPane("primary");
  }, []);

  const selectSession = (id: string) => {
    if (id === splitSessionId) {
      setFocusedPane("secondary");
    } else {
      setPrimaryId(id);
      setFocusedPane("primary");
    }
    controls.get(id)?.focus();
  };

  const closeSession = useCallback(
    (id: string) => {
      const next = sessions.filter((session) => session.id !== id);
      setSessions(next);
      if (id === splitSessionId) {
        setSplitSessionId(null);
        setFocusedPane("primary");
      } else if (id === primary?.id) {
        const replacement = next.find((session) => session.id !== splitSessionId) ?? next[0];
        setPrimaryId(replacement?.id ?? "");
        if (replacement?.id === splitSessionId) setSplitSessionId(null);
        setFocusedPane("primary");
      }
    },
    [sessions, primary?.id, splitSessionId],
  );

  const toggleSplit = useCallback(() => {
    if (splitSessionId) {
      setSplitSessionId(null);
      setFocusedPane("primary");
    } else if (primary) {
      const next = createSession(primary.profile);
      setSessions((current) => [...current, next]);
      setSplitSessionId(next.id);
      setFocusedPane("secondary");
    } else {
      addSession();
    }
  }, [addSession, primary, splitSessionId]);

  const clearSession = useCallback((id: string) => controls.get(id)?.clear(), [controls]);
  const terminalReady = useCallback((id: string, info: TerminalInfo) => {
    setSessions((current) =>
      current.map((session) => (session.id === id ? { ...session, info } : session)),
    );
  }, []);

  useEffect(() => {
    const inActiveWorkbench = () =>
      !!panel.current && !panel.current.closest(".professional-workbench[hidden]");
    const handleNew = () => {
      if (inActiveWorkbench()) addSession();
    };
    const handleSplit = () => {
      if (inActiveWorkbench()) toggleSplit();
    };
    const handleClear = () => {
      if (!inActiveWorkbench()) return;
      if (activeSessionId) clearSession(activeSessionId);
      else notify?.(t("没有可用的终端会话"));
    };
    const handleFocus = () => {
      if (!inActiveWorkbench()) return;
      if (!activeSessionId) addSession();
      setFocusRequest((value) => value + 1);
    };
    const handleTerminate = () => {
      if (!inActiveWorkbench()) return;
      if (activeSessionId) closeSession(activeSessionId);
      else notify?.(t("没有可用的终端会话"));
    };
    const handleRunCommand = (event: Event) => {
      const { command } = (event as CustomEvent<{ command: string }>).detail;
      if (inActiveWorkbench() && command?.trim()) addSession("default", command);
    };
    window.addEventListener("texsys:terminal:new", handleNew);
    window.addEventListener("texsys:terminal:split", handleSplit);
    window.addEventListener("texsys:terminal:clear", handleClear);
    window.addEventListener("texsys:terminal:focus", handleFocus);
    window.addEventListener("texsys:terminal:terminate", handleTerminate);
    window.addEventListener("texsys:terminal:runCommand", handleRunCommand);
    return () => {
      window.removeEventListener("texsys:terminal:new", handleNew);
      window.removeEventListener("texsys:terminal:split", handleSplit);
      window.removeEventListener("texsys:terminal:clear", handleClear);
      window.removeEventListener("texsys:terminal:focus", handleFocus);
      window.removeEventListener("texsys:terminal:terminate", handleTerminate);
      window.removeEventListener("texsys:terminal:runCommand", handleRunCommand);
    };
  }, [activeSessionId, addSession, clearSession, closeSession, notify, toggleSplit]);
  useEffect(() => {
    if (
      focusedRequest.current === focusRequest ||
      !layout.bottomOpen ||
      layout.bottomTab !== "terminal"
    )
      return;
    const frame = requestAnimationFrame(() => {
      const terminal = controls.get(activeSessionId);
      if (terminal) {
        terminal.focus();
        focusedRequest.current = focusRequest;
      }
    });
    return () => cancelAnimationFrame(frame);
  }, [activeSessionId, controls, focusRequest, layout.bottomOpen, layout.bottomTab, sessions]);

  const runActiveFile = () => window.dispatchEvent(new Event("texsys:terminal:runActiveFile"));
  const runSelectedText = () => {
    const selection = controls.get(activeSessionId)?.getSelection();
    if (selection?.trim()) addSession("default", selection);
    else window.dispatchEvent(new Event("texsys:terminal:runSelectedText"));
  };

  // Header profile and action menus
  const profileMenuItems: NavigatorMenuItem[] = [
    {
      label: t("新建终端"),
      icon: "terminal",
      shortcut: mac ? ["⌃", "⇧", "`"] : ["Ctrl", "Shift", "`"],
      run: () => addSession(),
    },
    {
      label: t("新建终端窗口"),
      shortcut: mac ? ["⌃", "⌥", "⇧", "`"] : ["Ctrl", "Alt", "Shift", "`"],
      run: () => addSession(),
    },
    {
      label: t("拆分终端"),
      icon: "split-horizontal",
      shortcut: [mac ? "⌘" : "Ctrl", "\\"],
      run: () => toggleSplit(),
    },
    {
      label: "bash",
      separator: true,
      icon: "terminal",
      run: () => addSession("bash"),
    },
    {
      label: "zsh",
      icon: "terminal",
      run: () => addSession("zsh"),
    },
    {
      label: t("清空终端"),
      separator: true,
      shortcut: [mac ? "⌘" : "Ctrl", "K"],
      run: () => clearSession(activeSessionId),
    },
  ];

  const sessionsMenuItems: NavigatorMenuItem[] = [
    ...sessions.map((sess) => ({
      label: sessionName(sess),
      icon: "terminal",
      checked: sess.id === activeSessionId,
      run: () => selectSession(sess.id),
    })),
    {
      label: t("新建终端"),
      separator: true,
      icon: "plus",
      run: () => addSession(),
    },
    {
      label: t("清空终端"),
      icon: "trash",
      shortcut: [mac ? "⌘" : "Ctrl", "K"],
      run: () => clearSession(activeSessionId),
    },
  ];

  const moreMenuItems: NavigatorMenuItem[] = [
    {
      label: t("滚动到上一命令"),
      shortcut: mac ? ["⇧", "⌘", "↑"] : ["Shift", "Ctrl", "↑"],
      run: () => controls.get(activeSessionId)?.scrollLines(-5),
    },
    {
      label: t("滚动到下一命令"),
      shortcut: mac ? ["⇧", "⌘", "↓"] : ["Shift", "Ctrl", "↓"],
      run: () => controls.get(activeSessionId)?.scrollLines(5),
    },
    {
      label: t("清空终端"),
      shortcut: [mac ? "⌘" : "Ctrl", "K"],
      run: () => clearSession(activeSessionId),
    },
    {
      label: t("运行活动文件"),
      run: runActiveFile,
    },
    {
      label: t("运行选定文本"),
      run: runSelectedText,
    },
    {
      label: t("转到最近目录…"),
      separator: true,
      shortcut: [mac ? "⌘" : "Ctrl", "G"],
      run: () => {},
    },
    {
      label: t("运行最近命令…"),
      shortcut: mac ? ["⌃", "⌥", "R"] : ["Ctrl", "Alt", "R"],
      run: () => {},
    },
  ];

  const [contextMenu, setContextMenu] = useState<BottomPanelContextMenu | null>(null);

  const hiddenTabs = layout.hiddenBottomTabs ?? DEFAULT_HIDDEN_TABS;
  const hideBadges = layout.hideBadges ?? {};
  const showPanelIcons = layout.showPanelIcons ?? false;
  const panelPosition = layout.panelPosition ?? "bottom";
  const panelAlign = layout.panelAlign ?? "left";

  const visibleTabs = useMemo(
    () => PANEL_TABS.filter((tab) => !hiddenTabs.includes(tab.id)),
    [hiddenTabs],
  );
  const visibleTabKey = visibleTabs.map((tab) => tab.id).join(",");
  const headerRef = useRef<HTMLDivElement>(null);
  const actionsRef = useRef<HTMLDivElement>(null);
  const measureRef = useRef<HTMLDivElement>(null);
  const actionWidthsRef = useRef<Map<string, number>>(new Map());
  const [headerLayout, setHeaderLayout] = useState<BottomPanelHeaderLayout | null>(null);

  const tabBadge = (tabId: string): number | undefined => {
    if (tabId === "problems" && !hideBadges[tabId] && totalProblems > 0) {
      return totalProblems;
    }
    return undefined;
  };

  const hasGroupedProblems = groupedProblems.length > 0;
  const hasOpenChecks = Boolean(openChecks);
  const hasActiveSession = Boolean(activeSession);

  const actionPlan = useMemo(() => {
    type Spec = { id: string; key: string; fallbackWidth: number };
    const specs: Spec[] = [];
    let collapseOrder: string[] = [];

    if (layout.bottomTab === "terminal") {
      if (!showSessionsSidebar && hasActiveSession) {
        specs.push({ id: "session", key: "terminal:session", fallbackWidth: 76 });
      }
      specs.push({ id: "newTerminal", key: "terminal:newTerminal", fallbackWidth: 40 });
      if (!showSessionsSidebar) {
        specs.push({ id: "split", key: "terminal:split", fallbackWidth: 24 });
        specs.push({ id: "kill", key: "terminal:kill", fallbackWidth: 24 });
      }
      specs.push({ id: "more", key: "terminal:more", fallbackWidth: 24 });
      specs.push({ id: "sep", key: "terminal:sep", fallbackWidth: 9 });
      collapseOrder = ["session", "split", "kill", "newTerminal"];
    } else if (layout.bottomTab === "output") {
      specs.push({ id: "filter", key: "output:filter", fallbackWidth: 194 });
      specs.push({ id: "channel", key: "output:channel", fallbackWidth: 152 });
      specs.push({ id: "clear", key: "output:clear", fallbackWidth: 24 });
      specs.push({ id: "lock", key: "output:lock", fallbackWidth: 24 });
      specs.push({ id: "more", key: "output:more", fallbackWidth: 24 });
      specs.push({ id: "sep", key: "output:sep", fallbackWidth: 9 });
      collapseOrder = ["filter", "channel", "clear", "lock"];
    } else if (layout.bottomTab === "problems") {
      specs.push({ id: "filter", key: "problems:filter", fallbackWidth: 204 });
      specs.push({ id: "severityFilter", key: "problems:severityFilter", fallbackWidth: 24 });
      if (hasGroupedProblems) {
        specs.push({ id: "collapse", key: "problems:collapse", fallbackWidth: 24 });
      }
      if (hasOpenChecks) {
        specs.push({ id: "openChecks", key: "problems:openChecks", fallbackWidth: 84 });
      }
      specs.push({ id: "sep", key: "problems:sep", fallbackWidth: 9 });
      collapseOrder = ["filter", "openChecks", "collapse", "severityFilter"];
    }

    specs.push({ id: "maximize", key: "panel:maximize", fallbackWidth: 24 });
    specs.push({ id: "close", key: "panel:close", fallbackWidth: 24 });
    return { specs, collapseOrder };
  }, [layout.bottomTab, showSessionsSidebar, hasActiveSession, hasGroupedProblems, hasOpenChecks]);

  useLayoutEffect(() => {
    const headerEl = headerRef.current;
    const measureEl = measureRef.current;
    if (!headerEl || !measureEl) return;

    const measureOuterWidth = (el: Element): number => {
      const rect = el.getBoundingClientRect();
      if (rect.width <= 0) return 0;
      const style = window.getComputedStyle(el);
      return (
        rect.width +
        (Number.parseFloat(style.marginLeft) || 0) +
        (Number.parseFloat(style.marginRight) || 0)
      );
    };

    const recalculate = () => {
      const headerWidth = headerEl.clientWidth;
      if (headerWidth <= 0) return;

      const probeChildren = Array.from(measureEl.children);
      const tabNodes = probeChildren.slice(0, visibleTabs.length);
      const triggerNode = probeChildren[visibleTabs.length];
      const measuredTabs = visibleTabs.map((tab, index) => ({
        id: tab.id,
        width: tabNodes[index]?.getBoundingClientRect().width ?? 0,
      }));
      if (measuredTabs.some((tab) => tab.width <= 0)) return;

      const actionsEl = actionsRef.current;
      if (actionsEl) {
        for (const child of Array.from(actionsEl.children)) {
          const actionKey = child.getAttribute("data-action-id");
          if (!actionKey) continue;
          const width = measureOuterWidth(child);
          if (width > 0) actionWidthsRef.current.set(actionKey, width);
        }
      }

      const headerStyle = window.getComputedStyle(headerEl);
      const paddingX =
        (Number.parseFloat(headerStyle.paddingLeft) || 0) +
        (Number.parseFloat(headerStyle.paddingRight) || 0);
      const headerGap = Number.parseFloat(headerStyle.columnGap) || 8;
      const actionGap = actionsEl
        ? Number.parseFloat(window.getComputedStyle(actionsEl).columnGap) || 2
        : 2;
      const overflowTriggerWidth = triggerNode?.getBoundingClientRect().width || 24;

      const measuredActions = actionPlan.specs.map((spec) => ({
        id: spec.id,
        width: actionWidthsRef.current.get(spec.key) ?? spec.fallbackWidth,
      }));

      const nextLayout = computeBottomPanelHeaderLayout({
        availableWidth: headerWidth - paddingX,
        tabs: measuredTabs,
        activeTabId: layout.bottomTab,
        tabOverflowWidth: overflowTriggerWidth,
        actions: measuredActions,
        collapseOrder: actionPlan.collapseOrder,
        headerGap,
        tabGap: 4,
        actionGap,
      });

      setHeaderLayout((prev) =>
        prev &&
        prev.visibleTabIds.length === nextLayout.visibleTabIds.length &&
        prev.overflowTabIds.length === nextLayout.overflowTabIds.length &&
        prev.hiddenActionIds.length === nextLayout.hiddenActionIds.length &&
        prev.visibleTabIds.every((id, index) => id === nextLayout.visibleTabIds[index]) &&
        prev.overflowTabIds.every((id, index) => id === nextLayout.overflowTabIds[index]) &&
        prev.hiddenActionIds.every((id, index) => id === nextLayout.hiddenActionIds[index])
          ? prev
          : nextLayout,
      );
    };

    recalculate();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(recalculate);
    observer.observe(headerEl);
    observer.observe(measureEl);
    if (actionsRef.current) observer.observe(actionsRef.current);
    return () => observer.disconnect();
  }, [
    actionPlan,
    layout.bottomOpen,
    layout.bottomTab,
    showPanelIcons,
    totalProblems,
    visibleTabKey,
    visibleTabs,
    dirty,
    activeSession?.name,
    activeSession?.info?.shell,
    outputState.activeLabel,
  ]);

  const visibleTabIdSet = new Set(visibleTabs.map((tab) => tab.id));
  const actionIdSet = new Set(actionPlan.specs.map((spec) => spec.id));
  const effectiveHeaderLayout: BottomPanelHeaderLayout =
    headerLayout &&
    headerLayout.visibleTabIds.every((id) => visibleTabIdSet.has(id)) &&
    headerLayout.overflowTabIds.every((id) => visibleTabIdSet.has(id)) &&
    headerLayout.visibleTabIds.length + headerLayout.overflowTabIds.length === visibleTabs.length &&
    headerLayout.hiddenActionIds.every((id) => actionIdSet.has(id))
      ? headerLayout
      : {
          visibleTabIds: visibleTabs.map((tab) => tab.id),
          overflowTabIds: [],
          hiddenActionIds: [],
        };
  const visibleTabIdLookup = new Set(effectiveHeaderLayout.visibleTabIds);
  const overflowTabIdLookup = new Set(effectiveHeaderLayout.overflowTabIds);
  const hiddenActions = new Set(effectiveHeaderLayout.hiddenActionIds);
  const displayedTabDefs = visibleTabs.filter((tab) => visibleTabIdLookup.has(tab.id));
  const overflowTabDefs = visibleTabs.filter((tab) => overflowTabIdLookup.has(tab.id));
  const hasTabOverflow = overflowTabDefs.length > 0;

  const buildTabMenuItem = (tabDef: PanelTabDefinition): NavigatorMenuItem => {
    const badge = tabBadge(tabDef.id);
    const badgeText = badge !== undefined ? formatBadgeCount(badge) : "";
    return {
      label: badgeText ? `${t(tabDef.label)} (${badgeText})` : t(tabDef.label),
      icon: tabDef.icon,
      checked: layout.bottomTab === tabDef.id,
      run: () => changeLayout({ bottomTab: tabDef.id }),
    };
  };

  const terminalMoreMenuItems: NavigatorMenuItem[] = (() => {
    const collapsedPrefix: NavigatorMenuItem[] = [];
    if (hiddenActions.has("session") && !showSessionsSidebar && activeSession) {
      collapsedPrefix.push({
        label: sessionName(activeSession),
        icon: "terminal",
        submenu: sessionsMenuItems,
      });
    }
    if (hiddenActions.has("newTerminal")) {
      collapsedPrefix.push({
        label: t("新建终端"),
        icon: "plus",
        shortcut: mac ? ["⌃", "⇧", "`"] : ["Ctrl", "Shift", "`"],
        run: () => addSession(),
      });
    }
    if (hiddenActions.has("split") && !showSessionsSidebar) {
      collapsedPrefix.push({
        label: t("拆分终端"),
        icon: "split-horizontal",
        shortcut: [mac ? "⌘" : "Ctrl", "\\"],
        run: toggleSplit,
      });
    }
    if (hiddenActions.has("kill") && !showSessionsSidebar) {
      collapsedPrefix.push({
        label: t("终止终端"),
        icon: "trash",
        run: () => closeSession(activeSessionId),
      });
    }
    if (collapsedPrefix.length === 0) return moreMenuItems;
    return [
      ...collapsedPrefix,
      ...moreMenuItems.map((item, index) => (index === 0 ? { ...item, separator: true } : item)),
    ];
  })();

  const problemsOverflowMenuItems: NavigatorMenuItem[] = (() => {
    const items: NavigatorMenuItem[] = [];
    if (hiddenActions.has("severityFilter")) {
      items.push({
        label: t("更多筛选条件"),
        icon: "filter",
        submenu: problemFilterMenuItems,
      });
    }
    if (hiddenActions.has("collapse") && groupedProblems.length > 0) {
      items.push({
        label: allProblemsCollapsed ? t("全部展开") : t("全部折叠"),
        icon: allProblemsCollapsed ? "expand" : "collapse",
        run: toggleCollapseAllProblems,
      });
    }
    if (hiddenActions.has("openChecks") && openChecks) {
      items.push({
        label: t("完整检查"),
        icon: "arrow",
        run: openChecks,
      });
    }
    return items;
  })();

  const toggleTabVisibility = (tabId: string) => {
    const isCurrentlyHidden = hiddenTabs.includes(tabId);
    let nextHidden: string[];
    if (isCurrentlyHidden) {
      nextHidden = hiddenTabs.filter((id) => id !== tabId);
    } else {
      if (visibleTabs.length <= 1) return;
      nextHidden = [...hiddenTabs, tabId];
      if (layout.bottomTab === tabId) {
        const nextActive = PANEL_TABS.find((t) => !nextHidden.includes(t.id));
        if (nextActive) {
          changeLayout({ bottomTab: nextActive.id });
        }
      }
    }
    changeLayout({ hiddenBottomTabs: nextHidden });
  };

  const buildContextMenuItems = (): NavigatorMenuItem[] => {
    if (!contextMenu) return [];

    // 1. Terminal Session Context Menu (VS Code Terminal Tab Context Menu)
    if (contextMenu.type === "session") {
      const sess = sessions.find((s) => s.id === contextMenu.sessionId) ?? activeSession;
      return [
        {
          label: t("拆分终端"),
          shortcut: mac ? ["⌘", "\\"] : ["Ctrl", "\\"],
          run: () => toggleSplit(),
        },
        {
          label: t("将终端移动到编辑器区域"),
          run: () => notify?.(t("将终端移动到编辑器区域")),
        },
        {
          label: t("将终端移动到新窗口"),
          run: () => notify?.(t("将终端移动到新窗口")),
        },
        {
          label: t("更改颜色…"),
          separator: true,
          run: () => notify?.(t("更改颜色…")),
        },
        {
          label: t("更改图标…"),
          run: () => notify?.(t("更改图标…")),
        },
        {
          label: t("重命名…"),
          shortcut: ["↩"],
          run: () => {
            const next = window.prompt(t("重命名…"), sess ? sessionName(sess) : "Shell");
            if (next && next.trim()) {
              setSessions((prev) =>
                prev.map((s) => (s.id === contextMenu.sessionId ? { ...s, name: next.trim() } : s)),
              );
            }
          },
        },
        {
          label: t("切换大小以适应内容宽度"),
          shortcut: mac ? ["⌥", "Z"] : ["Alt", "Z"],
          run: () => notify?.(t("切换大小以适应内容宽度")),
        },
        {
          label: t("终止终端"),
          separator: true,
          shortcut: mac ? ["⌘", "⌫"] : ["Ctrl", "Backspace"],
          run: () => closeSession(contextMenu.sessionId),
        },
      ];
    }

    // 2. Terminal Viewport Context Menu (VS Code Terminal Body Context Menu)
    if (contextMenu.type === "terminal-viewport") {
      const terminal = controls.get(contextMenu.sessionId);
      return [
        {
          label: t("将终端选定内容或输出添加到对话"),
          shortcut: mac ? ["⌘", "L"] : ["Ctrl", "L"],
          run: () => notify?.(t("将终端选定内容或输出添加到对话")),
        },
        {
          label: t("复制"),
          separator: true,
          shortcut: mac ? ["⌘", "C"] : ["Ctrl", "C"],
          run: () => {
            const selection = terminal?.getSelection();
            if (selection) void navigator.clipboard.writeText(selection);
          },
        },
        {
          label: t("复制为 HTML"),
          run: () => {
            const selection = terminal?.getSelection();
            if (!selection) return;
            const pre = document.createElement("pre");
            pre.textContent = selection;
            void navigator.clipboard.write([
              new ClipboardItem({ "text/html": new Blob([pre.outerHTML], { type: "text/html" }) }),
            ]);
          },
        },
        {
          label: t("粘贴"),
          shortcut: mac ? ["⌘", "V"] : ["Ctrl", "V"],
          run: async () => {
            if (!terminal) return;
            const text = await navigator.clipboard.readText();
            terminal.focus();
            terminal.paste(text);
          },
        },
        {
          label: t("全选"),
          shortcut: mac ? ["⌘", "A"] : ["Ctrl", "A"],
          run: () => terminal?.selectAll(),
        },
        {
          label: t("清空"),
          separator: true,
          shortcut: mac ? ["⌘", "K"] : ["Ctrl", "K"],
          run: () => terminal?.clear(),
        },
        {
          label: t("终止终端"),
          separator: true,
          run: () => closeSession(contextMenu.sessionId),
        },
        {
          label: t("切换大小以适应内容宽度"),
          separator: true,
          shortcut: mac ? ["⌥", "Z"] : ["Alt", "Z"],
          run: () => notify?.(t("切换大小以适应内容宽度")),
        },
      ];
    }

    // 3. Header Actions Toolbar Context Menu (VS Code Toolbar Customize Context Menu)
    if (contextMenu.type === "actions-toolbar") {
      return [
        {
          label: t("隐藏"),
          run: contextMenu.actionId ? () => notify?.(t("隐藏")) : undefined,
        },
        {
          label: t("聚焦终端"),
          separator: true,
          checked: true,
          checkbox: true,
          run: () => controls.get(activeSessionId)?.focus(),
        },
        {
          label: t("新建终端"),
          checked: true,
          checkbox: true,
          run: () => addSession(),
        },
        {
          label: t("拆分终端"),
          checked: Boolean(splitSession),
          checkbox: true,
          run: () => toggleSplit(),
        },
        {
          label: t("终止终端"),
          checked: true,
          checkbox: true,
          run: () => closeSession(activeSessionId),
        },
        {
          label: t("滚动到上一命令"),
          run: () => {},
        },
        {
          label: t("滚动到下一命令"),
          run: () => {},
        },
        {
          label: t("清空终端"),
          run: () => clearSession(activeSessionId),
        },
        {
          label: t("运行活动文件"),
          run: runActiveFile,
        },
        {
          label: t("运行选定文本"),
          run: runSelectedText,
        },
        {
          label: t("开始听写"),
          run: () => notify?.(t("开始听写")),
        },
        {
          label: t("重置菜单"),
          separator: true,
          run: () => {},
        },
      ];
    }

    // 4 & 5. Header Blank or Tab Context Menu
    const items: NavigatorMenuItem[] = [];

    // If right-clicked on a specific tab (VS Code Tab Context Menu)
    if (contextMenu.type === "tab") {
      const targetTabDef = PANEL_TABS.find((t) => t.id === contextMenu.tabId);
      const targetTabName = targetTabDef ? t(targetTabDef.label) : contextMenu.tabId;
      const targetHasBadge = contextMenu.tabId === "problems";
      const isBadgeHidden = Boolean(hideBadges[contextMenu.tabId]);

      // 1. Configure Keybinding
      items.push({
        label: t("配置键绑定"),
        run: () => {
          window.dispatchEvent(new CustomEvent("texsys:command:openKeybindings"));
          notify?.(`${t("配置键绑定")}: ${targetTabName}`);
        },
      });

      // 2. Hide '{tabName}'
      items.push({
        label: t("隐藏“{name}”", { name: targetTabName }),
        run: visibleTabs.length > 1 ? () => toggleTabVisibility(contextMenu.tabId) : undefined,
      });

      // 3. Hide Badge / Show Badge (for tabs with badge)
      if (targetHasBadge) {
        items.push({
          label: isBadgeHidden ? t("显示徽标") : t("隐藏徽标"),
          run: () => {
            changeLayout({
              hideBadges: {
                ...hideBadges,
                [contextMenu.tabId]: !isBadgeHidden,
              },
            });
          },
        });
      }

      // 4. Move To >
      items.push({
        label: t("移动至"),
        submenu: [
          {
            label: t("面板"),
            checked: true,
            run: () => {},
          },
          {
            label: t("辅助侧边栏"),
            checked: false,
            run: () => {
              notify?.(t("辅助侧边栏"));
            },
          },
        ],
      });

      // Separator before panel views list
      items.push({ label: "", separator: true });
    }

    // Panel views visibility check list (Problems, Output, Tasks and logs, Debug Console, Terminal, Ports, Comments)
    PANEL_TABS.forEach((viewTab) => {
      const isChecked = !hiddenTabs.includes(viewTab.id);
      items.push({
        label: t(viewTab.label),
        checked: isChecked,
        checkbox: true,
        run: () => toggleTabVisibility(viewTab.id),
      });
    });

    // Separator before panel options
    items.push({
      label: "",
      separator: true,
    });

    // Panel Position >
    items.push({
      label: t("面板位置"),
      submenu: [
        {
          label: t("底部"),
          checked: panelPosition === "bottom",
          run: () => changeLayout({ panelPosition: "bottom" }),
        },
        {
          label: t("左侧"),
          checked: panelPosition === "left",
          run: () => changeLayout({ panelPosition: "left" }),
        },
        {
          label: t("右侧"),
          checked: panelPosition === "right",
          run: () => changeLayout({ panelPosition: "right" }),
        },
      ],
    });

    // Align Panel >
    items.push({
      label: t("对齐面板"),
      submenu: [
        {
          label: t("居中"),
          checked: panelAlign === "center",
          run: () => changeLayout({ panelAlign: "center" }),
        },
        {
          label: t("两端对齐"),
          checked: panelAlign === "justify",
          run: () => changeLayout({ panelAlign: "justify" }),
        },
        {
          label: t("靠左"),
          checked: panelAlign === "left",
          run: () => changeLayout({ panelAlign: "left" }),
        },
        {
          label: t("靠右"),
          checked: panelAlign === "right",
          run: () => changeLayout({ panelAlign: "right" }),
        },
      ],
    });

    // Show Icons
    items.push({
      label: t("显示图标"),
      checked: showPanelIcons,
      checkbox: true,
      run: () => changeLayout({ showPanelIcons: !showPanelIcons }),
    });

    // Hide Panel (⌘J)
    items.push({
      label: t("隐藏面板"),
      shortcut: mac ? ["⌘", "J"] : ["Ctrl", "J"],
      run: () => changeLayout({ bottomOpen: false, bottomMaximized: false }),
    });

    return items;
  };

  const handleHeaderDoubleClick = (event: React.MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest("button, input")) return;
    changeLayout({ bottomMaximized: !layout.bottomMaximized, bottomOpen: true });
  };

  const handleHeaderContextMenu = (event: React.MouseEvent<HTMLDivElement>) => {
    if ((event.target as HTMLElement).closest("input")) return;
    if (layout.bottomTab === "terminal") {
      const actionsToolbar = (event.target as HTMLElement).closest(".bottom-panel-actions");
      if (actionsToolbar) {
        event.preventDefault();
        event.stopPropagation();
        const btn = (event.target as HTMLElement).closest("button");
        const actionId = btn?.getAttribute("aria-label") ?? btn?.getAttribute("title");
        setContextMenu({
          type: "actions-toolbar",
          actionId: actionId ?? undefined,
          point: { x: event.clientX, y: event.clientY },
        });
        return;
      }
    }
    if ((event.target as HTMLElement).closest(".terminal-header-session-wrapper")) {
      return;
    }
    if ((event.target as HTMLElement).closest("button")) return;
    event.preventDefault();
    setContextMenu({ type: "header", point: { x: event.clientX, y: event.clientY } });
  };

  return (
    <>
      <div
        ref={headerRef}
        className="bottom-panel-header"
        onDoubleClick={handleHeaderDoubleClick}
        onContextMenu={handleHeaderContextMenu}
      >
        <div className="bottom-tabs-measure" ref={measureRef} aria-hidden="true" inert>
          {visibleTabs.map((tabDef) => {
            const badge = tabBadge(tabDef.id);
            return (
              <span
                key={tabDef.id}
                className={`inline-tab${layout.bottomTab === tabDef.id ? " is-focused" : ""}`}
              >
                {showPanelIcons && tabDef.icon && (
                  <span className="tab-icon">
                    <Icon name={tabDef.icon} />
                  </span>
                )}
                <span>{t(tabDef.label)}</span>
                {badge !== undefined && (
                  <span className="tab-badge">{formatBadgeCount(badge)}</span>
                )}
              </span>
            );
          })}
          <span className="bottom-tabs-overflow-trigger panel-header-action">
            <Icon name="more" size={16} strokeWidth={1.5} />
          </span>
        </div>

        <div
          className="bottom-panel-tabs-region"
          data-align={hasTabOverflow ? "left" : panelAlign}
          data-overflow={hasTabOverflow ? "true" : undefined}
        >
          {displayedTabDefs.length > 0 && (
            <InlineTabStrip
              className="bottom-tabs"
              label={t("底部工具")}
              showIcons={showPanelIcons}
              align={hasTabOverflow ? "left" : panelAlign}
              tabs={displayedTabDefs.map((tabDef) => ({
                id: tabDef.id,
                label: t(tabDef.label),
                icon: tabDef.icon,
                badge: tabBadge(tabDef.id),
                focused: layout.bottomTab === tabDef.id,
              }))}
              onSelect={(id) => changeLayout({ bottomTab: id })}
              onContextMenu={(event, id) => {
                setContextMenu({
                  type: "tab",
                  tabId: id,
                  point: { x: event.clientX, y: event.clientY },
                });
              }}
            />
          )}
          {hasTabOverflow && (
            <NavigatorMenu
              label={t("更多面板视图")}
              title={t("更多面板视图")}
              items={overflowTabDefs.map(buildTabMenuItem)}
              placement="start"
              direction="auto"
              triggerClassName="bottom-tabs-overflow-trigger panel-header-action"
              triggerIcon={<Icon name="more" size={16} strokeWidth={1.5} />}
            />
          )}
        </div>

        {layout.bottomTab === "terminal" ? (
          <div
            ref={actionsRef}
            className="bottom-panel-actions"
            role="toolbar"
            aria-label={t("终端操作")}
            onContextMenu={(e) => {
              e.preventDefault();
              e.stopPropagation();
              const btn = (e.target as HTMLElement).closest("button");
              const actionId = btn?.getAttribute("aria-label") ?? btn?.getAttribute("title");
              setContextMenu({
                type: "actions-toolbar",
                actionId: actionId ?? undefined,
                point: { x: e.clientX, y: e.clientY },
              });
            }}
          >
            {/* Session indicator / switcher in single-terminal mode (VS Code Image 4) */}
            {!showSessionsSidebar && activeSession && !hiddenActions.has("session") && (
              <div
                className="terminal-header-session-wrapper"
                data-action-id="terminal:session"
                onMouseEnter={(e) =>
                  handleSessionMouseEnter(activeSession.id, e.currentTarget, "header")
                }
                onMouseLeave={handleSessionMouseLeave}
                onMouseDown={clearHoverImmediately}
                onContextMenu={(e) => {
                  clearHoverImmediately();
                  e.preventDefault();
                  e.stopPropagation();
                  setContextMenu({
                    type: "session",
                    sessionId: activeSession.id,
                    point: { x: e.clientX, y: e.clientY },
                  });
                }}
              >
                <NavigatorMenu
                  label={sessionName(activeSession)}
                  items={sessionsMenuItems}
                  placement="start"
                  direction="down"
                  triggerClassName="terminal-header-session"
                  triggerIcon={
                    <>
                      <span className="terminal-session-icon">
                        <Icon name="terminal" size={15} strokeWidth={1.5} />
                      </span>
                      <span className="terminal-session-title">{sessionName(activeSession)}</span>
                      {dirty && (
                        <span className="terminal-session-warning" title={t("有未暂存变更")}>
                          <Icon name="warning" size={13} strokeWidth={1.5} />
                        </span>
                      )}
                    </>
                  }
                />
              </div>
            )}

            {/* New Terminal split button: + ⌵ */}
            {!hiddenActions.has("newTerminal") && (
              <div className="panel-split-button" data-action-id="terminal:newTerminal">
                <button
                  type="button"
                  className="panel-split-main"
                  title={`${t("新建终端")} ${mac ? "(⌃⇧`)" : "(Ctrl+Shift+`)"}`}
                  aria-label={t("新建终端")}
                  onClick={() => addSession()}
                >
                  <Icon name="plus" size={16} strokeWidth={1.5} />
                </button>
                <NavigatorMenu
                  label={t("新建终端与配置")}
                  title={t("新建终端与配置")}
                  items={profileMenuItems}
                  placement="start"
                  direction="down"
                  triggerClassName="panel-split-chevron"
                  triggerIcon={<Icon name="chevron-down" size={14} strokeWidth={1.5} />}
                />
              </div>
            )}

            {/* Split Terminal button when single terminal */}
            {!showSessionsSidebar && !hiddenActions.has("split") && (
              <button
                type="button"
                className="panel-header-action"
                data-action-id="terminal:split"
                title={`${t("拆分终端")} ${mac ? "(⌘\\)" : "(Ctrl+\\)"}`}
                aria-label={t("拆分终端")}
                onClick={toggleSplit}
              >
                <Icon name="split-horizontal" size={16} strokeWidth={1.5} />
              </button>
            )}

            {/* Kill / Close Terminal button when single terminal */}
            {!showSessionsSidebar && !hiddenActions.has("kill") && (
              <button
                type="button"
                className="panel-header-action"
                data-action-id="terminal:kill"
                title={t("终止终端")}
                aria-label={t("终止终端")}
                onClick={() => closeSession(activeSessionId)}
              >
                <Icon name="trash" size={16} strokeWidth={1.5} />
              </button>
            )}

            {/* More actions menu */}
            <span className="bottom-panel-action-slot" data-action-id="terminal:more">
              <NavigatorMenu
                label={t("更多")}
                title={t("更多操作…")}
                items={terminalMoreMenuItems}
                direction="down"
                triggerClassName="panel-header-action"
                triggerIcon={<Icon name="more" size={16} strokeWidth={1.5} />}
              />
            </span>

            <div
              className="panel-actions-separator"
              data-action-id="terminal:sep"
              aria-hidden="true"
            />

            {/* Maximize / Restore Panel button */}
            <button
              type="button"
              className="panel-header-action"
              data-action-id="panel:maximize"
              title={layout.bottomMaximized ? t("还原面板大小") : t("最大化面板大小")}
              aria-label={layout.bottomMaximized ? t("还原面板大小") : t("最大化面板大小")}
              onClick={() =>
                changeLayout({ bottomMaximized: !layout.bottomMaximized, bottomOpen: true })
              }
            >
              <Icon
                name={panelMaximizeIcon(panelPosition, Boolean(layout.bottomMaximized))}
                size={15}
                strokeWidth={1.6}
              />
            </button>

            {/* Close Panel button */}
            <button
              type="button"
              className="panel-header-action"
              data-action-id="panel:close"
              title={t("关闭面板")}
              aria-label={t("关闭面板")}
              onClick={() => changeLayout({ bottomOpen: false, bottomMaximized: false })}
            >
              <Icon name="close" size={15} strokeWidth={1.6} />
            </button>
          </div>
        ) : (
          <div
            ref={actionsRef}
            className="bottom-panel-actions"
            role="toolbar"
            aria-label={t("面板操作")}
          >
            {layout.bottomTab === "problems" && (
              <>
                {!hiddenActions.has("filter") && (
                  <div className="problems-filter-box" data-action-id="problems:filter">
                    <input
                      type="text"
                      className="problems-filter-input"
                      value={problemFilter}
                      onChange={(event) => setProblemFilter(event.target.value)}
                      placeholder={t("筛选(例如文本、路径)")}
                      aria-label={t("筛选问题")}
                    />
                    {problemFilter && (
                      <button
                        type="button"
                        className="problems-filter-clear"
                        title={t("清除筛选")}
                        aria-label={t("清除筛选")}
                        onClick={() => setProblemFilter("")}
                      >
                        <Icon name="close" size={12} strokeWidth={1.7} />
                      </button>
                    )}
                  </div>
                )}
                {!hiddenActions.has("severityFilter") && (
                  <span
                    className="bottom-panel-action-slot"
                    data-action-id="problems:severityFilter"
                  >
                    <NavigatorMenu
                      label={t("更多筛选条件")}
                      title={t("更多筛选条件")}
                      items={problemFilterMenuItems}
                      direction="down"
                      triggerClassName={`panel-header-action${severityFilter !== "all" ? " is-active" : ""}`}
                      triggerIcon={<Icon name="filter" size={14} strokeWidth={1.6} />}
                    />
                  </span>
                )}
                {groupedProblems.length > 0 && !hiddenActions.has("collapse") && (
                  <button
                    type="button"
                    className="panel-header-action"
                    data-action-id="problems:collapse"
                    title={allProblemsCollapsed ? t("全部展开") : t("全部折叠")}
                    aria-label={allProblemsCollapsed ? t("全部展开") : t("全部折叠")}
                    onClick={toggleCollapseAllProblems}
                  >
                    <Icon
                      name={allProblemsCollapsed ? "expand" : "collapse"}
                      size={14}
                      strokeWidth={1.6}
                    />
                  </button>
                )}
                {openChecks && !hiddenActions.has("openChecks") && (
                  <button
                    type="button"
                    className="panel-text-action"
                    data-action-id="problems:openChecks"
                    onClick={openChecks}
                  >
                    {t("完整检查")}
                    <Icon name="arrow" size={13} />
                  </button>
                )}
                {problemsOverflowMenuItems.length > 0 && (
                  <span className="bottom-panel-action-slot" data-action-id="problems:more">
                    <NavigatorMenu
                      label={t("更多操作…")}
                      title={t("更多操作…")}
                      items={problemsOverflowMenuItems}
                      placement="end"
                      direction="auto"
                      triggerClassName="panel-header-action"
                      triggerIcon={<Icon name="more" size={16} strokeWidth={1.5} />}
                    />
                  </span>
                )}
                {(!hiddenActions.has("filter") ||
                  !hiddenActions.has("severityFilter") ||
                  (groupedProblems.length > 0 && !hiddenActions.has("collapse")) ||
                  (openChecks && !hiddenActions.has("openChecks")) ||
                  problemsOverflowMenuItems.length > 0) && (
                  <div
                    className="panel-actions-separator"
                    data-action-id="problems:sep"
                    aria-hidden="true"
                  />
                )}
              </>
            )}

            {layout.bottomTab === "output" && (
              <OutputToolbar state={outputState} hiddenActions={hiddenActions} />
            )}

            <button
              type="button"
              className="panel-header-action"
              data-action-id="panel:maximize"
              title={layout.bottomMaximized ? t("还原面板大小") : t("最大化面板大小")}
              aria-label={layout.bottomMaximized ? t("还原面板大小") : t("最大化面板大小")}
              onClick={() =>
                changeLayout({ bottomMaximized: !layout.bottomMaximized, bottomOpen: true })
              }
            >
              <Icon
                name={panelMaximizeIcon(panelPosition, Boolean(layout.bottomMaximized))}
                size={15}
                strokeWidth={1.6}
              />
            </button>

            <button
              type="button"
              className="panel-header-action"
              data-action-id="panel:close"
              title={t("关闭面板")}
              aria-label={t("关闭面板")}
              onClick={() => changeLayout({ bottomOpen: false, bottomMaximized: false })}
            >
              <Icon name="close" size={15} strokeWidth={1.6} />
            </button>
          </div>
        )}
      </div>

      {contextMenu && (
        <NavigatorMenu
          label={
            contextMenu.type === "session"
              ? t("终端会话操作")
              : contextMenu.type === "terminal-viewport"
                ? t("终端操作")
                : contextMenu.type === "actions-toolbar"
                  ? t("终端操作")
                  : contextMenu.type === "tab"
                    ? t("选项卡操作")
                    : t("面板操作")
          }
          point={contextMenu.point}
          onDismiss={() => setContextMenu(null)}
          items={buildContextMenuItems()}
        />
      )}

      <div className="bottom-panel-content" hidden={layout.bottomTab !== "problems"}>
        {groupedProblems.length > 0 && (
          <section className="problems-tree" role="tree" aria-label={t("源码诊断")}>
            {groupedProblems.map((group) => {
              const collapsed = collapsedFiles.has(group.filePath);
              return (
                <div
                  className="problems-file-group"
                  key={group.filePath}
                  role="treeitem"
                  aria-expanded={!collapsed}
                >
                  <button
                    type="button"
                    className="problems-file-row"
                    onClick={() => toggleFileCollapsed(group.filePath)}
                  >
                    <Icon
                      name={collapsed ? "chevron-right" : "chevron-down"}
                      size={13}
                      strokeWidth={1.6}
                    />
                    <Icon name="file" size={14} strokeWidth={1.5} />
                    <span className="problems-file-name">{group.fileName}</span>
                    {group.dirPath && <span className="problems-file-dir">{group.dirPath}</span>}
                    <span className="problems-file-badge">{group.items.length}</span>
                  </button>
                  {!collapsed && (
                    <div className="problems-file-items" role="group">
                      {group.items.map((problem, index) => (
                        <button
                          className={`problems-item-row is-${problem.severity}`}
                          type="button"
                          key={`${problem.path}:${problem.line}:${problem.column}:${index}`}
                          onClick={() => core?.openSourceProblem(problem)}
                        >
                          <span className={`problems-severity-icon is-${problem.severity}`}>
                            <Icon
                              name={problem.severity === "error" ? "error-circle" : "warning"}
                              size={14}
                              strokeWidth={1.6}
                            />
                          </span>
                          <span className="problems-item-message">{problem.message}</span>
                          <span className="problems-item-loc">
                            [
                            {t("行 {line}, 列 {column}", {
                              line: problem.line,
                              column: problem.column,
                            })}
                            ]
                          </span>
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              );
            })}
          </section>
        )}
        {sourceProblems.length > 0 && groupedProblems.length === 0 && (
          <div className="problems-empty-state">
            <span>{t("没有与当前筛选条件匹配的问题。")}</span>
            <button
              type="button"
              className="problems-clear-link"
              onClick={() => {
                setProblemFilter("");
                setSeverityFilter("all");
              }}
            >
              {t("清除筛选")}
            </button>
          </div>
        )}
        {problemsContent ??
          (!sourceProblems.length && (
            <p className="problems-empty-state">{t("目前为止在工作区中未检测到问题。")}</p>
          ))}
      </div>

      <div
        className="bottom-panel-content output-tab-content"
        hidden={layout.bottomTab !== "output"}
      >
        <OutputViewport state={outputState} fontSize={terminalFontSize} />
      </div>

      <div className="bottom-panel-content" hidden={layout.bottomTab !== "tasks"}>
        {taskPanel}
      </div>

      <div className="bottom-panel-content" hidden={layout.bottomTab !== "debug"}>
        <div className="bottom-panel-empty-view">
          <p>{t("暂无活动调试会话。")}</p>
        </div>
      </div>

      <div className="bottom-panel-content" hidden={layout.bottomTab !== "ports"}>
        <div className="bottom-panel-empty-view">
          <p>{t("当前没有已转发的端口。")}</p>
        </div>
      </div>

      <div className="bottom-panel-content" hidden={layout.bottomTab !== "comments"}>
        <div className="bottom-panel-empty-view">
          <p>{t("目前为止在工作区中未检测到注释。")}</p>
        </div>
      </div>

      <div
        className="bottom-panel-content terminal-tab-content"
        hidden={layout.bottomTab !== "terminal"}
      >
        <div
          className="terminal-panel-body"
          role="region"
          aria-label={t("终端")}
          style={{ fontSize: terminalFontSize }}
        >
          <div className="terminal-view-area" ref={panel}>
            {sessions.map((session) => {
              const isSecondary = session.id === splitSessionId;
              return (
                <TerminalPane
                  key={session.id}
                  session={session}
                  visible={
                    layout.bottomOpen &&
                    layout.bottomTab === "terminal" &&
                    (isSecondary || session.id === primary?.id)
                  }
                  focused={session.id === activeSessionId}
                  split={Boolean(splitSession) && !isSecondary}
                  fontSize={terminalFontSize}
                  controls={controls}
                  onFocus={() => setFocusedPane(isSecondary ? "secondary" : "primary")}
                  onReady={terminalReady}
                  onContextMenu={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    setContextMenu({
                      type: "terminal-viewport",
                      sessionId: session.id,
                      point: { x: event.clientX, y: event.clientY },
                    });
                  }}
                />
              );
            })}
          </div>

          {/* Terminal layout component: Sessions list on the right (hidden when only 1 terminal session and no split, matching VS Code singleTerminal hideCondition) */}
          {showSessionsSidebar && (
            <aside className="terminal-sessions-sidebar" role="tablist" aria-label={t("终端会话")}>
              {sessions.map((sess, idx) => {
                const branch =
                  splitSession &&
                  (sess.id === primary?.id ? "┌" : sess.id === splitSession.id ? "└" : null);
                const isActive = sess.id === activeSessionId;
                return (
                  <div
                    key={sess.id}
                    className={`terminal-session-row ${isActive ? "is-active" : ""}`}
                    role="tab"
                    aria-selected={isActive}
                    tabIndex={0}
                    onMouseEnter={(e) =>
                      handleSessionMouseEnter(sess.id, e.currentTarget, "sidebar")
                    }
                    onMouseLeave={handleSessionMouseLeave}
                    onContextMenu={(e) => {
                      clearHoverImmediately();
                      e.preventDefault();
                      e.stopPropagation();
                      setContextMenu({
                        type: "session",
                        sessionId: sess.id,
                        point: { x: e.clientX, y: e.clientY },
                      });
                    }}
                    onClick={() => {
                      clearHoverImmediately();
                      selectSession(sess.id);
                    }}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        selectSession(sess.id);
                      }
                    }}
                  >
                    {branch && (
                      <span className="terminal-tree-branch" aria-hidden="true">
                        {branch}
                      </span>
                    )}
                    <span className="terminal-row-icon">
                      <Icon name="terminal" size={15} strokeWidth={1.5} />
                    </span>
                    <span className="terminal-row-name">
                      {sessions.length > 1 ? `${idx + 1}: ${sessionName(sess)}` : sessionName(sess)}
                    </span>
                    {dirty && idx === 0 && (
                      <span className="terminal-row-warning" title={t("有未暂存变更")}>
                        <Icon name="warning" size={13} strokeWidth={1.5} />
                      </span>
                    )}
                    <div className="terminal-row-tools">
                      <button
                        type="button"
                        className="terminal-row-tool"
                        title={`${t("拆分终端")} ${mac ? "(⌘\\)" : "(Ctrl+\\)"}`}
                        aria-label={t("拆分终端")}
                        onClick={(e) => {
                          e.stopPropagation();
                          clearHoverImmediately();
                          toggleSplit();
                        }}
                      >
                        <Icon name="split-horizontal" size={15} strokeWidth={1.5} />
                      </button>
                      <button
                        type="button"
                        className="terminal-row-tool"
                        title={t("终止终端")}
                        aria-label={t("终止终端")}
                        onClick={(e) => {
                          e.stopPropagation();
                          clearHoverImmediately();
                          closeSession(sess.id);
                        }}
                      >
                        <Icon name="trash" size={15} strokeWidth={1.5} />
                      </button>
                    </div>
                  </div>
                );
              })}
            </aside>
          )}
        </div>
      </div>

      {hoveredSession && hoveredSessionData && (
        <TerminalHoverCard
          session={hoveredSessionData}
          anchor={hoveredSession.anchor}
          variant={hoveredSession.variant}
          onMouseEnter={() => {
            if (hoverTimeoutRef.current) clearTimeout(hoverTimeoutRef.current);
          }}
          onMouseLeave={handleSessionMouseLeave}
          onDismiss={clearHoverImmediately}
        />
      )}
    </>
  );
}
