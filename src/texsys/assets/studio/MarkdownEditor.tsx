import React, { useEffect, useRef, useState } from "react";
import { createMarkdownEditor, type MarkdownEditorController } from "./markdown-editor";
import { type AgentContextReference, writeAgentContextDrag } from "./agent-context";
import { ContextSelectionButton } from "./ContextSelectionButton";
import { NavigatorMenu } from "./NavigatorMenu";
import { agentSelectionKeys, isAgentSelectionShortcut } from "./menus";
import { t } from "./i18n";
import "@milkdown/kit/prose/view/style/prosemirror.css";
import "./markdown-preview.css";
import "./markdown-editor.css";

export function MarkdownEditor({
  path,
  value,
  onChange,
  onFocus,
  addAgentContext,
}: {
  path: string;
  value: string;
  onChange: (value: string) => void;
  onFocus?: () => void;
  addAgentContext?: (reference: AgentContextReference) => void;
}) {
  const root = useRef<HTMLDivElement>(null);
  const instance = useRef<MarkdownEditorController | null>(null);
  const latest = useRef({ value, onChange, onFocus });
  latest.current = { value, onChange, onFocus };
  const [error, setError] = useState("");
  const [hasSelection, setHasSelection] = useState(false);
  const [menu, setMenu] = useState<{
    point: { x: number; y: number };
    editor: HTMLElement;
    reference: AgentContextReference;
  }>();
  const macKeys = /Mac|iPhone|iPad/.test(navigator.platform);
  const addSelectionLabel = t("将所选内容添加到对话");
  const selectedReference = (point?: {
    left: number;
    top: number;
  }): AgentContextReference | undefined => {
    const text = instance.current?.selectedText(point);
    if (text) return { kind: "selection", path, text };
  };
  useEffect(() => {
    let cancelled = false;
    setError("");
    setHasSelection(false);
    setMenu(undefined);
    const created = createMarkdownEditor({
      root: root.current!,
      value: latest.current.value,
      label: t("Markdown 编辑器"),
      onChange: (content) => latest.current.onChange(content),
      onFocus: () => latest.current.onFocus?.(),
      onSelectionChange: (selected) => {
        if (!cancelled) setHasSelection(selected);
      },
    });
    void created.then(
      (controller) => {
        if (cancelled) return;
        instance.current = controller;
        controller.setValue(latest.current.value);
      },
      (reason: unknown) => {
        if (!cancelled) setError(String(reason));
      },
    );
    return () => {
      cancelled = true;
      instance.current = null;
      void created.then(
        (controller) => controller.destroy(),
        () => {},
      );
    };
  }, [path]);
  useEffect(() => instance.current?.setValue(value), [value]);
  return (
    <div className="core-markdown-editor markdown-preview core-context-selectable">
      {error && <p role="alert">{error}</p>}
      <div
        ref={root}
        onKeyDownCapture={(event) => {
          if (!addAgentContext || event.nativeEvent.isComposing || event.keyCode === 229) return;
          if (isAgentSelectionShortcut(event.nativeEvent, macKeys)) {
            const reference = selectedReference();
            if (!reference) return;
            event.preventDefault();
            event.stopPropagation();
            if (!event.repeat) addAgentContext(reference);
          } else if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) {
            const reference = selectedReference();
            const editor = root.current?.querySelector<HTMLElement>(".ProseMirror");
            const selection = window.getSelection();
            if (!reference || !editor || !selection?.rangeCount) return;
            event.preventDefault();
            const { left, bottom } = selection.getRangeAt(0).getBoundingClientRect();
            setMenu({ point: { x: left, y: bottom }, editor, reference });
          }
        }}
        onContextMenu={(event) => {
          if (!addAgentContext) return;
          const { clientX, clientY } = event;
          const reference = selectedReference({ left: clientX, top: clientY });
          const editor = root.current?.querySelector<HTMLElement>(".ProseMirror");
          if (!reference || !editor) return;
          event.preventDefault();
          setMenu({ point: { x: clientX, y: clientY }, editor, reference });
        }}
        onDragStart={(event) => {
          if (!addAgentContext) return;
          const reference = selectedReference({ left: event.clientX, top: event.clientY });
          if (!reference) return;
          // Keep ProseMirror's internal move/copy behavior. The composer requests copy on drop.
          const { effectAllowed } = event.dataTransfer;
          writeAgentContextDrag(event.dataTransfer, reference);
          event.dataTransfer.effectAllowed = effectAllowed;
        }}
      />
      {hasSelection && addAgentContext && (
        <ContextSelectionButton reference={selectedReference} add={addAgentContext} />
      )}
      {menu && addAgentContext && (
        <NavigatorMenu
          label={addSelectionLabel}
          point={menu.point}
          returnFocus={menu.editor}
          onDismiss={() => setMenu(undefined)}
          items={[
            {
              label: addSelectionLabel,
              shortcut: agentSelectionKeys(macKeys),
              run: () => addAgentContext(menu.reference),
            },
          ]}
        />
      )}
    </div>
  );
}
