import React, { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { t } from "./i18n";
import { NavigatorSash } from "./NavigatorSash";
import { Icon } from "./ui";
import "./side-panes.css";

export const SIDE_PANE_HEADER_HEIGHT = 28;
const DEFAULT_MIN_BODY_HEIGHT = 52;

export type SidePaneRenderControls = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  bodyHeight?: number;
};

export type SidePaneDescriptor = {
  id: string;
  title: string;
  icon?: string;
  badge?: string | number;
  actions?: ReactNode;
  alwaysShowActions?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  defaultWeight?: number;
  preferredHeight?: number;
  fixedBodyHeight?: number;
  minBodyHeight?: number;
  resizable?: boolean;
  dataTier?: string;
  className?: string;
  bodyClassName?: string;
  bodyId?: string;
  bodyRef?: React.Ref<HTMLDivElement>;
  toggleRef?: React.Ref<HTMLButtonElement>;
  toggleTitle?: string;
  toggleClassName?: string;
  headerProps?: React.HTMLAttributes<HTMLDivElement>;
  body?: ReactNode;
  renderPane?: (controls: SidePaneRenderControls) => ReactNode;
};

export function distributePaneHeights(
  panes: Pick<
    SidePaneDescriptor,
    "id" | "open" | "defaultWeight" | "preferredHeight" | "fixedBodyHeight" | "minBodyHeight"
  >[],
  containerHeight: number,
  weights: Record<string, number>,
): number[] {
  const result = panes.map(() => 0);
  if (containerHeight <= 0 || panes.length === 0) return result;
  let available = Math.max(0, containerHeight - panes.length * SIDE_PANE_HEADER_HEIGHT);
  const openIndices = panes.map((pane, index) => (pane.open ? index : -1)).filter((i) => i >= 0);
  if (openIndices.length === 0 || available === 0) return result;

  // 1. Reserve fixed-height open panes first (e.g. compact single-row sections).
  const variableIndices: number[] = [];
  for (const index of openIndices) {
    const fixed = panes[index].fixedBodyHeight;
    if (typeof fixed === "number" && Number.isFinite(fixed) && fixed >= 0) {
      const clamped = Math.min(available, Math.round(fixed));
      result[index] = clamped;
      available = Math.max(0, available - clamped);
    } else {
      variableIndices.push(index);
    }
  }
  if (variableIndices.length === 0 || available === 0) return result;

  const mins = new Map<number, number>();
  const rawMinSum = variableIndices.reduce(
    (sum, index) => sum + Math.max(0, panes[index].minBodyHeight ?? DEFAULT_MIN_BODY_HEIGHT),
    0,
  );
  const minScale = rawMinSum > available && rawMinSum > 0 ? available / rawMinSum : 1;
  for (const index of variableIndices) {
    mins.set(index, Math.floor((panes[index].minBodyHeight ?? DEFAULT_MIN_BODY_HEIGHT) * minScale));
  }

  // 2. When no user drag overrides exist and some open panes declare preferredHeight while others are flexible,
  //    honor preferredHeight (like VS Code Outline/Timeline/Graph) and let flexible panes fill the remainder.
  const hasUserWeights = variableIndices.some((index) => Object.hasOwn(weights, panes[index].id));
  const preferredIndices = variableIndices.filter(
    (index) =>
      typeof panes[index].preferredHeight === "number" &&
      Number.isFinite(panes[index].preferredHeight),
  );
  const flexibleIndices = variableIndices.filter(
    (index) =>
      !(
        typeof panes[index].preferredHeight === "number" &&
        Number.isFinite(panes[index].preferredHeight)
      ),
  );

  let remaining = available;
  let flexIndices = [...variableIndices];
  const locked = new Map<number, number>();

  if (!hasUserWeights && preferredIndices.length > 0 && flexibleIndices.length > 0) {
    const flexMinSum = flexibleIndices.reduce((sum, index) => sum + (mins.get(index) ?? 0), 0);
    const maxForPreferred = Math.max(0, remaining - flexMinSum);
    const rawPreferredSum = preferredIndices.reduce(
      (sum, index) => sum + Math.max(mins.get(index) ?? 0, Math.round(panes[index].preferredHeight!)),
      0,
    );
    const prefScale =
      rawPreferredSum > maxForPreferred && rawPreferredSum > 0
        ? maxForPreferred / rawPreferredSum
        : 1;
    for (const index of preferredIndices) {
      const target = Math.max(mins.get(index) ?? 0, Math.round(panes[index].preferredHeight!));
      const h = Math.max(mins.get(index) ?? 0, Math.floor(target * prefScale));
      locked.set(index, h);
      remaining = Math.max(0, remaining - h);
    }
    flexIndices = flexibleIndices;
  }

  while (flexIndices.length > 0) {
    const totalWeight = flexIndices.reduce((sum, index) => {
      const pane = panes[index];
      const w = weights[pane.id] ?? pane.preferredHeight ?? pane.defaultWeight ?? 1;
      return sum + Math.max(0.1, w);
    }, 0);
    let clampedAny = false;
    const nextFlex: number[] = [];
    for (const index of flexIndices) {
      const pane = panes[index];
      const w = Math.max(0.1, weights[pane.id] ?? pane.preferredHeight ?? pane.defaultWeight ?? 1);
      const proposed = (remaining * w) / totalWeight;
      const floor = mins.get(index) ?? 0;
      if (proposed < floor) {
        locked.set(index, floor);
        remaining = Math.max(0, remaining - floor);
        clampedAny = true;
      } else {
        nextFlex.push(index);
      }
    }
    if (!clampedAny) {
      let distributed = 0;
      flexIndices.forEach((index, pos) => {
        const pane = panes[index];
        const w = Math.max(0.1, weights[pane.id] ?? pane.preferredHeight ?? pane.defaultWeight ?? 1);
        const h =
          pos === flexIndices.length - 1
            ? Math.max(0, Math.round(remaining - distributed))
            : Math.round((remaining * w) / totalWeight);
        locked.set(index, h);
        distributed += h;
      });
      break;
    }
    flexIndices = nextFlex;
  }

  for (const [index, height] of locked) result[index] = height;
  return result;
}

export function SidePane({
  id,
  title,
  icon,
  badge,
  actions,
  alwaysShowActions = false,
  open,
  onOpenChange,
  bodyHeight,
  fixedHeightPane = false,
  className,
  bodyClassName,
  bodyId,
  bodyRef,
  toggleRef,
  toggleTitle,
  toggleClassName,
  headerProps,
  dataTier,
  children,
}: {
  id?: string;
  title: string;
  icon?: string;
  badge?: string | number;
  actions?: ReactNode;
  alwaysShowActions?: boolean;
  open: boolean;
  onOpenChange?: (open: boolean) => void;
  bodyHeight?: number;
  fixedHeightPane?: boolean;
  className?: string;
  bodyClassName?: string;
  bodyId?: string;
  bodyRef?: React.Ref<HTMLDivElement>;
  toggleRef?: React.Ref<HTMLButtonElement>;
  toggleTitle?: string;
  toggleClassName?: string;
  headerProps?: React.HTMLAttributes<HTMLDivElement>;
  dataTier?: string;
  children: ReactNode;
}) {
  const fixedHeight = bodyHeight !== undefined;
  const { className: headerClassName, ...restHeaderProps } = headerProps ?? {};
  return (
    <section
      className={`side-pane${open ? " open" : ""}${fixedHeightPane ? " fixed-height" : ""}${className ? " " + className : ""}`}
      data-pane={id}
      data-tier={dataTier}
    >
      <div
        className={`side-pane-header${headerClassName ? " " + headerClassName : ""}`}
        {...restHeaderProps}
      >
        <button
          ref={toggleRef}
          type="button"
          className={`side-pane-toggle${toggleClassName ? " " + toggleClassName : ""}`}
          aria-expanded={open}
          aria-controls={bodyId}
          title={toggleTitle}
          onClick={() => onOpenChange?.(!open)}
        >
          <span className="side-pane-chevron" aria-hidden="true">
            <Icon name="chevron" size={14} />
          </span>
          {icon && (
            <span className="side-pane-icon" aria-hidden="true">
              <Icon name={icon} size={13} />
            </span>
          )}
          <span className="side-pane-title">{title}</span>
          {badge !== undefined && <span className="side-pane-badge">{badge}</span>}
        </button>
        {actions && (
          <div
            className={`side-pane-actions${alwaysShowActions ? " always-visible" : ""}`}
            onClick={(event) => {
              event.stopPropagation();
            }}
          >
            {actions}
          </div>
        )}
      </div>
      <div
        id={bodyId}
        className={`side-pane-body-frame${fixedHeight ? "" : " auto-height"}`}
        style={fixedHeight ? { height: open ? bodyHeight : 0 } : undefined}
        aria-hidden={!open}
        inert={!open ? true : undefined}
      >
        <div
          ref={bodyRef}
          className={`side-pane-body-inner${bodyClassName ? " " + bodyClassName : ""}`}
        >
          {children}
        </div>
      </div>
    </section>
  );
}

export type SideWelcomeAction = {
  label: string;
  onClick: () => void;
  primary?: boolean;
  disabled?: boolean;
};

export type SideWelcomeBlock =
  | { kind: "text"; content: ReactNode; muted?: boolean }
  | { kind: "button"; label: string; onClick: () => void; primary?: boolean; disabled?: boolean };

export function SideWelcomeGuide({
  summary,
  actions = [],
  blocks,
  footer,
}: {
  summary?: string;
  actions?: SideWelcomeAction[];
  blocks?: SideWelcomeBlock[];
  footer?: ReactNode;
}) {
  if (blocks && blocks.length > 0) {
    return (
      <div className="side-welcome-guide">
        {blocks.map((block, index) =>
          block.kind === "text" ? (
            <p
              key={index}
              className={block.muted ? "side-welcome-footer" : "side-welcome-summary"}
            >
              {block.content}
            </p>
          ) : (
            <button
              key={index}
              type="button"
              className={
                block.primary === false ? "side-welcome-action secondary" : "side-welcome-action"
              }
              disabled={block.disabled}
              onClick={block.onClick}
            >
              {block.label}
            </button>
          ),
        )}
      </div>
    );
  }
  return (
    <div className="side-welcome-guide">
      {summary && <p className="side-welcome-summary">{summary}</p>}
      {actions.length > 0 && (
        <div className="side-welcome-actions">
          {actions.map((item) => (
            <button
              key={item.label}
              type="button"
              className={
                item.primary === false ? "side-welcome-action secondary" : "side-welcome-action"
              }
              disabled={item.disabled}
              onClick={item.onClick}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
      {footer && <p className="side-welcome-footer">{footer}</p>}
    </div>
  );
}

export function SidePaneContainer({
  panes,
  className,
  onCommitHeights,
}: {
  panes: SidePaneDescriptor[];
  className?: string;
  onCommitHeights?: (heights: Record<string, number>) => void;
}) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [containerHeight, setContainerHeight] = useState(0);
  const [mounting, setMounting] = useState(true);
  const [weights, setWeights] = useState<Record<string, number>>({});

  useLayoutEffect(() => {
    const node = containerRef.current;
    if (!node) return;
    const measure = () => {
      const next = Math.floor(node.getBoundingClientRect().height);
      setContainerHeight((prev) => (prev === next ? prev : next));
    };
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    if (!mounting) return;
    const frame =
      typeof requestAnimationFrame === "function"
        ? requestAnimationFrame(() => setMounting(false))
        : (setTimeout(() => setMounting(false), 0) as unknown as number);
    return () => {
      if (typeof cancelAnimationFrame === "function") cancelAnimationFrame(frame);
      else clearTimeout(frame);
    };
  }, [mounting]);

  const heights = useMemo(
    () => distributePaneHeights(panes, containerHeight, weights),
    [panes, containerHeight, weights],
  );
  const measured = containerHeight > 0;

  const isResizable = (pane: SidePaneDescriptor) =>
    pane.resizable ?? pane.fixedBodyHeight === undefined;

  function findResizableOpenAbove(index: number) {
    for (let i = index; i >= 0; i -= 1) if (panes[i].open && isResizable(panes[i])) return i;
    return -1;
  }
  function findResizableOpenBelow(index: number) {
    for (let i = index; i < panes.length; i += 1) if (panes[i].open && isResizable(panes[i])) return i;
    return -1;
  }
  function hasResizableAbove(index: number) {
    for (let i = index; i >= 0; i -= 1) if (isResizable(panes[i])) return true;
    return false;
  }
  function hasResizableBelow(index: number) {
    for (let i = index; i < panes.length; i += 1) if (isResizable(panes[i])) return true;
    return false;
  }

  function startSashResize(sashIndex: number) {
    const above = findResizableOpenAbove(sashIndex);
    const below = findResizableOpenBelow(sashIndex + 1);
    const baseHeights = [...heights];

    if (above >= 0 && below >= 0) {
      const minAbove = panes[above].minBodyHeight ?? DEFAULT_MIN_BODY_HEIGHT;
      const minBelow = panes[below].minBodyHeight ?? DEFAULT_MIN_BODY_HEIGHT;
      const minDelta = -Math.max(0, baseHeights[above] - minAbove);
      const maxDelta = Math.max(0, baseHeights[below] - minBelow);
      return {
        minDelta,
        maxDelta,
        apply: (delta: number, commit: boolean) => {
          const nextWeights: Record<string, number> = {};
          const committed: Record<string, number> = {};
          panes.forEach((pane, idx) => {
            if (!pane.open || !isResizable(pane)) return;
            const h =
              idx === above
                ? Math.max(minAbove, baseHeights[above] + delta)
                : idx === below
                  ? Math.max(minBelow, baseHeights[below] - delta)
                  : baseHeights[idx];
            nextWeights[pane.id] = Math.max(1, h);
            committed[pane.id] = Math.round(h);
          });
          setWeights((prev) => ({ ...prev, ...nextWeights }));
          if (commit && delta) onCommitHeights?.(committed);
        },
      };
    }

    if (above >= 0 && isResizable(panes[sashIndex + 1]) && !panes[sashIndex + 1].open) {
      const target = sashIndex + 1;
      const minAbove = panes[above].minBodyHeight ?? DEFAULT_MIN_BODY_HEIGHT;
      const maxGrow = Math.max(0, baseHeights[above] - minAbove);
      return {
        minDelta: -maxGrow,
        maxDelta: 0,
        apply: (delta: number, commit: boolean) => {
          const grow = Math.max(0, -delta);
          if (grow <= 0) return;
          panes[target].onOpenChange(true);
          const nextWeights: Record<string, number> = {};
          const committed: Record<string, number> = {};
          panes.forEach((pane, idx) => {
            if (idx === target) {
              nextWeights[pane.id] = Math.max(1, grow);
              committed[pane.id] = Math.round(grow);
            } else if (idx === above) {
              const h = Math.max(minAbove, baseHeights[above] - grow);
              nextWeights[pane.id] = h;
              committed[pane.id] = Math.round(h);
            } else if (pane.open && isResizable(pane)) {
              nextWeights[pane.id] = Math.max(1, baseHeights[idx]);
              committed[pane.id] = Math.round(baseHeights[idx]);
            }
          });
          setWeights((prev) => ({ ...prev, ...nextWeights }));
          if (commit && delta) onCommitHeights?.(committed);
        },
      };
    }

    if (below >= 0 && isResizable(panes[sashIndex]) && !panes[sashIndex].open) {
      const target = sashIndex;
      const minBelow = panes[below].minBodyHeight ?? DEFAULT_MIN_BODY_HEIGHT;
      const maxGrow = Math.max(0, baseHeights[below] - minBelow);
      return {
        minDelta: 0,
        maxDelta: maxGrow,
        apply: (delta: number, commit: boolean) => {
          const grow = Math.max(0, delta);
          if (grow <= 0) return;
          panes[target].onOpenChange(true);
          const nextWeights: Record<string, number> = {};
          const committed: Record<string, number> = {};
          panes.forEach((pane, idx) => {
            if (idx === target) {
              nextWeights[pane.id] = Math.max(1, grow);
              committed[pane.id] = Math.round(grow);
            } else if (idx === below) {
              const h = Math.max(minBelow, baseHeights[below] - grow);
              nextWeights[pane.id] = h;
              committed[pane.id] = Math.round(h);
            } else if (pane.open && isResizable(pane)) {
              nextWeights[pane.id] = Math.max(1, baseHeights[idx]);
              committed[pane.id] = Math.round(baseHeights[idx]);
            }
          });
          setWeights((prev) => ({ ...prev, ...nextWeights }));
          if (commit && delta) onCommitHeights?.(committed);
        },
      };
    }

    return { minDelta: 0, maxDelta: 0, apply: () => {} };
  }

  return (
    <div
      ref={containerRef}
      className={`side-pane-view${measured ? "" : " is-unmeasured"}${mounting ? " is-mounting" : ""}${className ? " " + className : ""}`}
    >
      {panes.map((pane, index) => {
        const fixedPane = pane.fixedBodyHeight !== undefined;
        const paneHeight = fixedPane
          ? pane.fixedBodyHeight
          : measured
            ? heights[index]
            : undefined;
        const showSash =
          index > 0 &&
          !fixedPane &&
          isResizable(pane) &&
          hasResizableAbove(index - 1) &&
          hasResizableBelow(index);
        return (
          <React.Fragment key={pane.id}>
            {showSash && (
              <NavigatorSash
                label={t("调整 {0} 与 {1} 高度", {
                  0: panes[index - 1].title,
                  1: pane.title,
                })}
                min={0}
                max={containerHeight}
                value={heights[index - 1]}
                startResize={() => startSashResize(index - 1)}
                reset={() => {
                  setWeights({});
                  onCommitHeights?.({});
                }}
              />
            )}
            {pane.renderPane ? (
              pane.renderPane({
                open: pane.open,
                onOpenChange: pane.onOpenChange,
                bodyHeight: paneHeight,
              })
            ) : (
              <SidePane
                id={pane.id}
                title={pane.title}
                icon={pane.icon}
                badge={pane.badge}
                actions={pane.actions}
                alwaysShowActions={pane.alwaysShowActions}
                open={pane.open}
                onOpenChange={pane.onOpenChange}
                bodyHeight={paneHeight}
                fixedHeightPane={fixedPane}
                className={pane.className}
                bodyClassName={pane.bodyClassName}
                bodyId={pane.bodyId}
                bodyRef={pane.bodyRef}
                toggleRef={pane.toggleRef}
                toggleTitle={pane.toggleTitle}
                toggleClassName={pane.toggleClassName}
                headerProps={pane.headerProps}
                dataTier={pane.dataTier}
              >
                {pane.body}
              </SidePane>
            )}
          </React.Fragment>
        );
      })}
    </div>
  );
}
