import type { SplitDirection } from "./editor-tab-menu";
import { t } from "./i18n";
import type { NavigatorMenuItem } from "./NavigatorMenu";

export function editorGroupLockItem(
  locked: boolean | undefined,
  toggle: () => void,
): NavigatorMenuItem {
  return { label: t("锁定组"), checkbox: true, checked: Boolean(locked), run: toggle };
}

export function editorGroupMenuItems(
  fileItems: NavigatorMenuItem[],
  {
    split,
    locked,
    toggleLock,
    closeGroup,
  }: {
    split?: (direction: SplitDirection) => void;
    locked?: boolean;
    toggleLock: () => void;
    closeGroup?: () => void;
  },
): NavigatorMenuItem[] {
  const newWindow = fileItems.find((item) => item.id === "file.newWindow");
  const files = fileItems.filter((item) => item !== newWindow);
  const separator: NavigatorMenuItem = { label: "", separator: true };
  return [
    ...files,
    ...(files.length ? [separator] : []),
    { label: t("向上拆分"), run: split && (() => split("up")) },
    { label: t("向下拆分"), run: split && (() => split("down")) },
    { label: t("向左拆分"), run: split && (() => split("left")) },
    { label: t("向右拆分"), run: split && (() => split("right")) },
    ...(newWindow ? [separator, { ...newWindow, separator: false }] : []),
    separator,
    editorGroupLockItem(locked, toggleLock),
    ...(closeGroup ? [{ label: t("关闭组"), run: closeGroup }] : []),
  ];
}
