import React, { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { EditorControlTarget } from "./EditorControlSlot";
import { EditorTabRow } from "./EditorTabRow";
import { t } from "./i18n";
import type { NavigatorMenuItem } from "./NavigatorMenu";

export function EditorGroupSurface({
  id,
  focused,
  focus,
  closeFocusRequest,
  hasTabs,
  menuItems,
  tabs,
  actions,
  children,
}: {
  id: string;
  focused: boolean;
  focus: () => void;
  closeFocusRequest: number;
  hasTabs: boolean;
  menuItems: (tab?: string) => NavigatorMenuItem[];
  tabs: ReactNode;
  actions: ReactNode;
  children: ReactNode;
}) {
  const tabList = useRef<HTMLDivElement>(null);
  const documentArea = useRef<HTMLDivElement>(null);
  const [previewActions, setPreviewActions] = useState<HTMLDivElement | null>(null);
  const lastCloseFocus = useRef(closeFocusRequest);
  useLayoutEffect(() => {
    const changed = lastCloseFocus.current !== closeFocusRequest;
    lastCloseFocus.current = closeFocusRequest;
    if (!changed || !focused) return;
    const list = tabList.current;
    if (!list) return;
    const selected =
      !list.hidden &&
      Array.from(
        list.querySelectorAll<HTMLButtonElement>('[role="tab"][aria-selected="true"]'),
      ).find((tab) => !tab.closest(".inactive"));
    const emptyEditor = documentArea.current?.querySelector<HTMLElement>(".studio-empty-editor");
    (selected || emptyEditor || documentArea.current)?.focus();
  }, [closeFocusRequest, focused]);
  const lastSelectedTab = useRef<Element | null>(null);
  useLayoutEffect(() => {
    const list = tabList.current;
    if (!list) return;
    const selected = Array.from(list.querySelectorAll('[role="tab"][aria-selected="true"]')).find(
      (tab) => !tab.closest(".inactive"),
    );
    if (selected === lastSelectedTab.current) return;
    lastSelectedTab.current = selected ?? null;
    if (!selected) return;
    const tab = (selected.closest(".core-file-tab, .page-tab") ?? selected).getBoundingClientRect();
    const visible = list.getBoundingClientRect();
    if (tab.left < visible.left) list.scrollLeft += tab.left - visible.left;
    else if (tab.right > visible.right) list.scrollLeft += tab.right - visible.right;
  });
  return (
    <div
      data-editor-group={id}
      className={`core-editor-surface${hasTabs ? "" : " no-tabs"}${focused ? " is-focused" : ""}`}
      onFocusCapture={focus}
      onPointerDownCapture={focus}
    >
      <EditorTabRow
        focused={focused}
        tabList={tabList}
        items={menuItems}
        actions={
          actions && (
            <div className="core-document-actions" role="group" aria-label={t("文档操作")}>
              <div ref={setPreviewActions} className="core-preview-actions" />
              {actions}
            </div>
          )
        }
      >
        {tabs}
      </EditorTabRow>
      <div
        className="core-surface-content"
        ref={documentArea}
        role="group"
        aria-label={t("文档区域")}
        tabIndex={-1}
      >
        <EditorControlTarget.Provider value={previewActions}>
          {children}
        </EditorControlTarget.Provider>
      </div>
    </div>
  );
}
