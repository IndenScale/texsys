import React from "react";
import { type AgentContextReference, writeAgentContextDrag } from "./agent-context";
import { t } from "./i18n";
import { agentSelectionKeys } from "./menus";
import { Icon } from "./ui";

export function ContextSelectionButton({
  reference,
  add,
}: {
  reference: () => AgentContextReference | undefined;
  add: (reference: AgentContextReference) => void;
}) {
  const label = t("将所选内容添加到对话");
  const keys = agentSelectionKeys(/Mac|iPhone|iPad/.test(navigator.platform));
  return (
    <button
      type="button"
      className="core-context-selection-button"
      title={`${label} (${keys.join(" ")})`}
      aria-label={label}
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
      <Icon name="plus" size={16} />
      {t("添加到对话")}
    </button>
  );
}
