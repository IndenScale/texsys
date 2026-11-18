import React, { createContext, useContext, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { t } from "./i18n";
import { NavigatorMenu, type NavigatorMenuItem } from "./NavigatorMenu";
import { editorMenuPoint, tabMenuForEvent, type EditorMenuPoint } from "./editor-tab-menu";
import { useUserPreferences } from "./user-preferences";

export const EditorTitlebarActions = createContext<HTMLElement | null>(null);

export function EditorTabRow({
  children,
  actions,
  focused,
  tabList,
  items,
}: {
  children: ReactNode;
  actions?: ReactNode;
  focused: boolean;
  tabList?: React.Ref<HTMLDivElement>;
  items: (tab?: string) => NavigatorMenuItem[];
}) {
  const titlebar = useContext(EditorTitlebarActions);
  const { editorTabs, editorActions } = useUserPreferences();
  const [menu, setMenu] = useState<{ point: EditorMenuPoint; tab?: string }>();
  const inTitlebar =
    editorActions === "titleBar" || (editorActions === "default" && editorTabs === "hidden");
  const showActions = editorActions !== "hidden" && !!actions;
  const openMenu = (
    event: React.MouseEvent<HTMLDivElement> | React.KeyboardEvent<HTMLDivElement>,
  ) => {
    if (event.target instanceof Element && event.target.closest('[role="menu"]')) {
      if (event.type === "contextmenu") event.preventDefault();
      return;
    }
    const point = editorMenuPoint(event);
    if (!point) return;
    const tab = tabMenuForEvent(event.currentTarget, event.target);
    const anchor =
      point.anchor.closest("[data-editor-menu-tab]")?.querySelector<HTMLElement>('[role="tab"]') ??
      event.currentTarget;
    setMenu({ point: { ...point, anchor }, tab });
  };
  return (
    <div
      className="core-document-tabs"
      data-editor-tabs={editorTabs}
      tabIndex={-1}
      role="group"
      aria-label={t("编辑器标签栏")}
      onContextMenu={openMenu}
      onKeyDown={openMenu}
    >
      <div className="core-document-tab-list" ref={tabList} hidden={editorTabs === "hidden"}>
        {children}
      </div>
      {showActions && (!inTitlebar || !titlebar) && actions}
      {showActions && inTitlebar && titlebar && focused && createPortal(actions, titlebar)}
      {menu && (
        <NavigatorMenu
          label={t(menu.tab ? "编辑器标签页操作" : "编辑器标签栏操作")}
          point={menu.point}
          returnFocus={menu.point.anchor}
          items={items(menu.tab)}
          onDismiss={() => setMenu((current) => (current === menu ? undefined : current))}
        />
      )}
    </div>
  );
}
