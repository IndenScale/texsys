import React, { useState, type ReactNode, type Ref } from "react";
import { t } from "./i18n";
import { Keycaps } from "./Keycaps";
import { NavigatorMenu, type NavigatorMenuItem } from "./NavigatorMenu";

const macKeys = /Mac|iPhone|iPad/.test(navigator.platform);

function EditorBackground({ project }: { project: boolean }) {
  return (
    <div className="core-welcome">
      <div className="core-welcome-logo" aria-hidden="true">
        <svg viewBox="0 0 64 64" width="136" height="136" fill="currentColor">
          <path
            fillRule="evenodd"
            d="M5.5 4H22.5A1.5 1.5 0 0 1 24 5.5V12H50.5A1.5 1.5 0 0 1 52 13.5V40H58.5A1.5 1.5 0 0 1 60 41.5V58.5A1.5 1.5 0 0 1 58.5 60H41.5A1.5 1.5 0 0 1 40 58.5V52H13.5A1.5 1.5 0 0 1 12 50.5V24H5.5A1.5 1.5 0 0 1 4 22.5V5.5A1.5 1.5 0 0 1 5.5 4ZM24 16H48V40H41.5A1.5 1.5 0 0 0 40 41.5V48H16V24H22.5A1.5 1.5 0 0 0 24 22.5ZM8 8H20V20H8ZM44 44H56V56H44Z"
          />
        </svg>
      </div>
      <div className="core-welcome-shortcuts">
        <div className="core-welcome-shortcut">
          <span>{t("新建智能体会话")}</span>
          <Keycaps keys={macKeys ? ["⌘", "L"] : ["Ctrl", "L"]} />
        </div>
        {project && (
          <>
            <div className="core-welcome-shortcut">
              <span>{t("搜索文件")}</span>
              <Keycaps keys={macKeys ? ["⌘", "P"] : ["Ctrl", "P"]} />
            </div>
            <div className="core-welcome-shortcut">
              <span>{t("搜索项目内容")}</span>
              <Keycaps keys={macKeys ? ["⇧", "⌘", "F"] : ["Ctrl", "Shift", "F"]} />
            </div>
          </>
        )}
        <div className="core-welcome-shortcut">
          <span>{t("显示所有命令")}</span>
          <Keycaps keys={macKeys ? ["⇧", "⌘", "P"] : ["Ctrl", "Shift", "P"]} />
        </div>
      </div>
    </div>
  );
}

export function EmptyEditorArea({
  className = "",
  label = t("编辑区"),
  role = "region",
  project = false,
  items,
  children,
  ref,
}: {
  className?: string;
  label?: string;
  role?: "region" | "tabpanel";
  project?: boolean;
  items: NavigatorMenuItem[];
  children?: ReactNode;
  ref?: Ref<HTMLDivElement>;
}) {
  const [point, setPoint] = useState<{ x: number; y: number }>();

  return (
    <>
      <div
        ref={ref}
        className={`studio-empty-editor ${className}`}
        role={role}
        aria-label={label}
        tabIndex={0}
        onContextMenu={(event) => {
          event.preventDefault();
          event.currentTarget.focus({ preventScroll: true });
          setPoint({ x: event.clientX, y: event.clientY });
        }}
        onKeyDown={(event) => {
          if (event.key !== "ContextMenu" && !(event.shiftKey && event.key === "F10")) return;
          event.preventDefault();
          const { left, top } = (event.target as Element).getBoundingClientRect();
          setPoint({ x: left + 12, y: top + 12 });
        }}
      >
        {children ?? <EditorBackground project={project} />}
      </div>
      {point && (
        <NavigatorMenu
          label={t("编辑区操作")}
          items={items}
          point={point}
          onDismiss={() => setPoint(undefined)}
        />
      )}
    </>
  );
}
