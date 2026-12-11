import React, { useEffect, useRef, useState, type ReactNode } from "react";
import { t } from "./i18n";
import { primaryEditorGroup } from "./editor-groups";
import type { SplitDirection } from "./editor-tab-menu";

type GroupLayout =
  string | { id: string; vertical: boolean; first: GroupLayout; second: GroupLayout };

function prune(layout: GroupLayout, ids: ReadonlySet<string>): GroupLayout | undefined {
  if (typeof layout === "string") return ids.has(layout) ? layout : undefined;
  const first = prune(layout.first, ids);
  const second = prune(layout.second, ids);
  return first && second ? { ...layout, first, second } : (first ?? second);
}

function insert(
  layout: GroupLayout,
  source: string,
  direction: SplitDirection,
  id: string,
): GroupLayout {
  if (typeof layout !== "string") {
    return {
      ...layout,
      first: insert(layout.first, source, direction, id),
      second: insert(layout.second, source, direction, id),
    };
  }
  if (layout !== source) return layout;
  const before = direction === "up" || direction === "left";
  return {
    id,
    vertical: direction === "up" || direction === "down",
    first: before ? id : source,
    second: before ? source : id,
  };
}

function groupOrder(tree: GroupLayout): string[] {
  return typeof tree === "string"
    ? [tree]
    : [...groupOrder(tree.first), ...groupOrder(tree.second)];
}

export function useEditorGroupLayout(ids: string[]) {
  const [tree, setTree] = useState<GroupLayout>(primaryEditorGroup);
  return {
    tree,
    order: groupOrder(tree).filter((id) => ids.includes(id)),
    add(source: string, direction: SplitDirection) {
      const id = crypto.randomUUID();
      setTree((previous) =>
        insert(prune(previous, new Set(ids)) ?? primaryEditorGroup, source, direction, id),
      );
      return id;
    },
  };
}

export function EditorGroupLayout({
  tree,
  ids,
  render,
  maximized,
  layoutRef,
}: {
  tree: GroupLayout;
  ids: string[];
  render: (id: string) => ReactNode;
  maximized?: string;
  layoutRef?: React.Ref<HTMLDivElement>;
}) {
  const layout = prune(tree, new Set(ids));
  return (
    <div
      ref={layoutRef}
      className={`core-editor-groups${ids.length > 1 ? " is-split" : ""}`}
      data-maximized-editor={maximized}
    >
      {layout && <EditorSplit layout={layout} render={render} />}
    </div>
  );
}

function EditorSplit({
  layout,
  render,
}: {
  layout: GroupLayout;
  render: (id: string) => ReactNode;
}) {
  if (typeof layout === "string") return render(layout);
  return <EditorSplitBranch key={layout.id} layout={layout} render={render} />;
}

function EditorSplitBranch({
  layout,
  render,
}: {
  layout: Exclude<GroupLayout, string>;
  render: (id: string) => ReactNode;
}) {
  const [ratio, setRatio] = useState(50);
  const { vertical } = layout;
  const cleanup = useRef<() => void>(undefined);
  useEffect(() => () => cleanup.current?.(), []);
  const clamp = (value: number) => Math.max(20, Math.min(80, value));
  const tracks = `minmax(0, ${ratio}fr) 5px minmax(0, ${100 - ratio}fr)`;
  return (
    <div
      className="core-editor-split"
      style={vertical ? { gridTemplateRows: tracks } : { gridTemplateColumns: tracks }}
    >
      <EditorSplit layout={layout.first} render={render} />
      <div
        className="core-editor-divider"
        role="separator"
        aria-label={t("调整编辑器分栏大小")}
        aria-orientation={vertical ? "horizontal" : "vertical"}
        aria-valuemin={20}
        aria-valuemax={80}
        aria-valuenow={Math.round(ratio)}
        tabIndex={0}
        onDoubleClick={() => setRatio(50)}
        onKeyDown={(event) => {
          const decrease = vertical ? "ArrowUp" : "ArrowLeft";
          const increase = vertical ? "ArrowDown" : "ArrowRight";
          if (event.key !== decrease && event.key !== increase) return;
          event.preventDefault();
          setRatio(clamp(ratio + (event.key === decrease ? -5 : 5)));
        }}
        onPointerDown={(event) => {
          if (event.button !== 0) return;
          event.preventDefault();
          cleanup.current?.();
          const target = event.currentTarget;
          const rect = target.parentElement!.getBoundingClientRect();
          const pointer = event.pointerId;
          target.setPointerCapture(pointer);
          const move = (next: PointerEvent) => {
            if (next.pointerId !== pointer) return;
            const offset = vertical ? next.clientY - rect.top : next.clientX - rect.left;
            setRatio(clamp((100 * offset) / (vertical ? rect.height : rect.width)));
          };
          const end = () => {
            target.removeEventListener("pointermove", move);
            target.removeEventListener("lostpointercapture", end);
            window.removeEventListener("keydown", key);
            cleanup.current = undefined;
          };
          const key = (next: KeyboardEvent) => {
            if (next.key !== "Escape") return;
            next.preventDefault();
            setRatio(ratio);
            if (target.hasPointerCapture(pointer)) target.releasePointerCapture(pointer);
            end();
          };
          target.addEventListener("pointermove", move);
          target.addEventListener("lostpointercapture", end);
          window.addEventListener("keydown", key);
          cleanup.current = end;
        }}
      />
      <EditorSplit layout={layout.second} render={render} />
    </div>
  );
}
