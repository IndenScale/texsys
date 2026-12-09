import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createMarkdownEditor, type MarkdownEditorController } from "./markdown-editor";
import {
  type AgentContextReference,
  registerAgentSelectionAction,
  writeAgentContextDrag,
} from "./agent-context";
import { ContextSelectionButton } from "./ContextSelectionButton";
import { NavigatorMenu } from "./NavigatorMenu";
import { newAgentSessionKeys } from "./menus";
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
  const surface = useRef<HTMLDivElement>(null);
  const root = useRef<HTMLDivElement>(null);
  const selectionWidget = useRef<HTMLDivElement>(null);
  const instance = useRef<MarkdownEditorController | null>(null);
  const latest = useRef({ value, onChange, onFocus, addAgentContext, path });
  latest.current = { value, onChange, onFocus, addAgentContext, path };
  const [error, setError] = useState("");
  const [selectionVersion, setSelectionVersion] = useState(0);
  const [menu, setMenu] = useState<{
    point: { x: number; y: number };
    editor: HTMLElement;
    reference?: AgentContextReference;
  }>();
  const macKeys = /Mac|iPhone|iPad/.test(navigator.platform);
  const mod = macKeys ? "⌘" : "Ctrl";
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
    setSelectionVersion(0);
    setMenu(undefined);
    const created = createMarkdownEditor({
      root: root.current!,
      value: latest.current.value,
      label: t("Markdown 编辑器"),
      onChange: (content) => latest.current.onChange(content),
      onFocus: () => latest.current.onFocus?.(),
      onSelectionChange: (selected) => {
        if (!cancelled) setSelectionVersion((previous) => (selected ? previous + 1 : 0));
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
  useLayoutEffect(
    () =>
      registerAgentSelectionAction(root.current!, () => {
        const { addAgentContext, path } = latest.current;
        const text = instance.current?.selectedText();
        if (!text || !addAgentContext) return false;
        addAgentContext({ kind: "selection", path, text });
        return true;
      }),
    [],
  );
  useLayoutEffect(() => {
    const viewport = surface.current;
    const widget = selectionWidget.current;
    if (!viewport || !widget) return;
    const placeWidget = () => {
      const bounds = viewport.getBoundingClientRect();
      const anchor = instance.current?.selectionEndRect();
      if (!anchor || anchor.bottom < bounds.top || anchor.top > bounds.bottom) {
        widget.style.visibility = "hidden";
        return;
      }
      const left = Math.max(
        0,
        Math.min(anchor.right - bounds.left, viewport.clientWidth - widget.offsetWidth),
      );
      const top =
        anchor.bottom + widget.offsetHeight <= bounds.bottom
          ? anchor.bottom
          : Math.max(bounds.top, anchor.top - widget.offsetHeight);
      widget.style.left = `${left + viewport.scrollLeft}px`;
      widget.style.top = `${top - bounds.top + viewport.scrollTop}px`;
      widget.style.visibility = "visible";
    };
    placeWidget();
    const resize = new ResizeObserver(placeWidget);
    resize.observe(viewport);
    resize.observe(widget);
    viewport.addEventListener("scroll", placeWidget, { passive: true });
    return () => {
      resize.disconnect();
      viewport.removeEventListener("scroll", placeWidget);
    };
  }, [selectionVersion, Boolean(addAgentContext)]);
  return (
    <div className="core-markdown-editor markdown-preview" ref={surface}>
      {error && <p role="alert">{error}</p>}
      <div
        ref={root}
        onKeyDownCapture={(event) => {
          if (!addAgentContext || event.nativeEvent.isComposing || event.keyCode === 229) return;
          if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) {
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
          const { clientX, clientY } = event;
          const editor = root.current?.querySelector<HTMLElement>(".ProseMirror");
          if (!editor) return;
          const reference = selectedReference({ left: clientX, top: clientY });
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
      {selectionVersion > 0 && addAgentContext && (
        <div className="core-markdown-selection-widget" ref={selectionWidget}>
          <ContextSelectionButton reference={selectedReference} add={addAgentContext} />
        </div>
      )}
      {menu && (
        <NavigatorMenu
          label={t("Markdown 编辑器")}
          point={menu.point}
          returnFocus={menu.editor}
          onDismiss={() => setMenu(undefined)}
          items={[
            ...(menu.reference && addAgentContext
              ? [
                  {
                    label: addSelectionLabel,
                    shortcut: newAgentSessionKeys(macKeys),
                    run: () => addAgentContext(menu.reference!),
                  },
                ]
              : []),
            {
              label: t("剪切"),
              separator: Boolean(menu.reference && addAgentContext),
              shortcut: [mod, "X"],
              run: menu.reference
                ? () => {
                    menu.editor.focus({ preventScroll: true });
                    document.execCommand("cut");
                  }
                : undefined,
            },
            {
              label: t("复制"),
              shortcut: [mod, "C"],
              run: menu.reference
                ? () => {
                    menu.editor.focus({ preventScroll: true });
                    if (
                      !document.execCommand("copy") &&
                      menu.reference?.kind === "selection" &&
                      menu.reference.text
                    ) {
                      void navigator.clipboard?.writeText(menu.reference.text);
                    }
                  }
                : undefined,
            },
            {
              label: t("粘贴"),
              shortcut: [mod, "V"],
              run: () => {
                menu.editor.focus({ preventScroll: true });
                void navigator.clipboard?.readText().then((text) => {
                  if (text) document.execCommand("insertText", false, text);
                });
              },
            },
          ]}
        />
      )}
    </div>
  );
}
