import { t } from "./i18n";
import type { NavigatorMenuItem } from "./NavigatorMenu";
import { updateUserPreferences, type UserPreferences } from "./user-preferences";

export type SplitDirection = "up" | "down" | "left" | "right";
export type EditorMenuPoint = { x: number; y: number; anchor: HTMLElement };
export function editorMenuPoint(
  event: React.MouseEvent<HTMLElement> | React.KeyboardEvent<HTMLElement>,
) {
  if ("key" in event && event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10"))
    return;
  if (event.defaultPrevented) return;
  event.preventDefault();
  event.stopPropagation();
  const anchor = event.target instanceof HTMLElement ? event.target : event.currentTarget;
  if ("clientX" in event && (event.clientX || event.clientY)) {
    return { x: event.clientX, y: event.clientY, anchor };
  }
  const { left, bottom } = anchor.getBoundingClientRect();
  return { x: left, y: bottom, anchor };
}

export const tabBarOptions = [
  ["multiple", "多个标签页"],
  ["single", "单个标签页"],
  ["hidden", "隐藏"],
] as const;
export const editorActionsOptions = [
  ["default", "默认"],
  ["titleBar", "标题栏"],
  ["hidden", "隐藏"],
] as const;

const directions = [
  ["up", "向上拆分"],
  ["down", "向下拆分"],
  ["left", "向左拆分"],
  ["right", "向右拆分"],
] as const;

type EditorMenuActions = {
  split?: (direction: SplitDirection) => void;
  move?: () => void;
  copy?: () => void;
};

function splitItems(split: EditorMenuActions["split"]): NavigatorMenuItem[] {
  return directions.map(([direction, label], index) => ({
    label: t(label),
    separator: index === 0,
    run: split && (() => split(direction)),
  }));
}

function windowItems({ move, copy }: EditorMenuActions): NavigatorMenuItem[] {
  return [
    { label: t("移到新窗口"), separator: true, run: move },
    { label: t("复制到新窗口"), run: copy },
  ];
}

export function editorTabBarItems(
  actions: EditorMenuActions & {
    create?: NavigatorMenuItem;
    open?: NavigatorMenuItem;
    configure: () => void;
    editorTabs: UserPreferences["editorTabs"];
    editorActions: UserPreferences["editorActions"];
  },
): NavigatorMenuItem[] {
  return [
    { ...actions.create, label: t("新建文本文件") },
    { ...actions.open, label: t("打开文件…") },
    ...splitItems(actions.split),
    ...windowItems(actions),
    {
      label: t("标签栏"),
      separator: true,
      submenu: tabBarOptions.map(([value, label]) => ({
        label: t(label),
        checked: actions.editorTabs === value,
        run: () => updateUserPreferences({ editorTabs: value }),
      })),
    },
    {
      label: t("编辑器操作位置"),
      submenu: editorActionsOptions.map(([value, label]) => ({
        label: t(label),
        checked: actions.editorActions === value,
        run: () => updateUserPreferences({ editorActions: value }),
      })),
    },
    { label: t("配置标签页"), separator: true, run: actions.configure },
  ];
}

export function editorTabItems(
  actions: EditorMenuActions & {
    close?: () => void;
    closeShortcut?: string[];
    closeOthers?: () => void;
    closeRight?: () => void;
    closeSaved?: () => void;
    closeAll?: () => void;
    closeAllShortcut?: string[];
    copyPath?: () => void;
    copyRelativePath?: () => void;
    reopen?: () => void;
    revealNative?: () => void;
    revealExplorer?: () => void;
    keep?: () => void;
    keepShortcut?: string[];
    pin?: () => void;
    pinned?: boolean;
  },
): NavigatorMenuItem[] {
  return [
    { label: t("关闭"), shortcut: actions.closeShortcut, run: actions.close },
    { label: t("关闭其他"), run: actions.closeOthers },
    { label: t("关闭右侧"), run: actions.closeRight },
    { label: t("关闭已保存"), run: actions.closeSaved },
    { label: t("全部关闭"), shortcut: actions.closeAllShortcut, run: actions.closeAll },
    { label: t("复制路径"), separator: true, run: actions.copyPath },
    { label: t("复制相对路径"), run: actions.copyRelativePath },
    { label: t("选择重新打开方式…"), separator: true, run: actions.reopen },
    { label: t("在 Finder 中显示"), separator: true, run: actions.revealNative },
    { label: t("在资源管理器中显示"), run: actions.revealExplorer },
    { label: t("保持打开"), separator: true, shortcut: actions.keepShortcut, run: actions.keep },
    { label: t(actions.pinned ? "取消固定" : "固定"), run: actions.pin },
    ...splitItems(actions.split),
    ...windowItems(actions),
  ];
}

export function copyEditorPath(path: string, notify: (message: string, error?: boolean) => void) {
  void navigator.clipboard.writeText(path).catch(() => notify(t("无法写入剪贴板。"), true));
}

export function tabMenuForEvent(row: HTMLElement, target: EventTarget | null) {
  const tab =
    target instanceof Element ? target.closest<HTMLElement>("[data-editor-menu-tab]") : null;
  return tab && row.contains(tab) ? tab.dataset.editorMenuTab : undefined;
}
