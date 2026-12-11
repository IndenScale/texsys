import React from "react";
import { type AgentContextReference, writeAgentContextDrag } from "./agent-context";
import { t } from "./i18n";
import { newAgentSessionKeys } from "./menus";

export function ContextSelectionButton({
  reference,
  add,
}: {
  reference: () => AgentContextReference | undefined;
  add: (reference: AgentContextReference) => void;
}) {
  const label = t("将所选内容添加到对话");
  const mac = /Mac|iPhone|iPad/.test(navigator.platform);
  const shortcut = newAgentSessionKeys(mac).join(mac ? "" : "+");
  const fallback = mac ? "⌘⇧Y" : "Ctrl+Shift+Y";
  return (
    <button
      type="button"
      className="core-context-selection-button"
      title={`${label} (${shortcut} / ${fallback})`}
      aria-label={label}
      aria-keyshortcuts={mac ? "Meta+L Meta+Shift+Y" : "Control+L Control+Shift+Y"}
      draggable
      onClick={() => {
        const item = reference();
        if (item) add(item);
      }}
      onDragStart={(event) => {
        const item = reference();
        if (item) writeAgentContextDrag(event.dataTransfer, item);
        else event.preventDefault();
      }}
    >
      {t("添加到对话")}
      <kbd aria-hidden="true">{shortcut}</kbd>
    </button>
  );
}
