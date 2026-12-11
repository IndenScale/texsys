import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { t } from "./i18n";
import { NavigatorMenu, type NavigatorMenuItem } from "./NavigatorMenu";
import { editorMenuPoint, tabMenuForEvent, type EditorMenuPoint } from "./editor-tab-menu";
import { useUserPreferences } from "./user-preferences";

export const EditorTitlebarActions = createContext<HTMLElement | null>(null);

interface TabScrollMetrics {
  overflow: boolean;
  canScrollLeft: boolean;
  canScrollRight: boolean;
  thumbLeft: number;
  thumbWidth: number;
}

const EMPTY_METRICS: TabScrollMetrics = {
  overflow: false,
  canScrollLeft: false,
  canScrollRight: false,
  thumbLeft: 0,
  thumbWidth: 0,
};

const MIN_THUMB_WIDTH = 24;
const HOVER_HIDE_DELAY_MS = 450;
const FLASH_HIDE_DELAY_MS = 900;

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
  const [metrics, setMetrics] = useState<TabScrollMetrics>(EMPTY_METRICS);
  const [scrollbarVisible, setScrollbarVisible] = useState(false);
  const [dragging, setDragging] = useState(false);

  const listRef = useRef<HTMLDivElement | null>(null);
  const trackRef = useRef<HTMLDivElement | null>(null);
  const hoveringRef = useRef(false);
  const draggingRef = useRef(false);
  const hideTimerRef = useRef<number | null>(null);
  const prevScrollWidthRef = useRef(0);
  const dragStateRef = useRef<{
    pointerId: number;
    startX: number;
    startScrollLeft: number;
  } | null>(null);

  const setListNode = useCallback(
    (node: HTMLDivElement | null) => {
      listRef.current = node;
      if (typeof tabList === "function") tabList(node);
      else if (tabList && "current" in tabList) {
        (tabList as React.MutableRefObject<HTMLDivElement | null>).current = node;
      }
    },
    [tabList],
  );

  const clearHideTimer = useCallback(() => {
    if (hideTimerRef.current !== null) {
      window.clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);

  const scheduleHide = useCallback(
    (delay: number) => {
      clearHideTimer();
      hideTimerRef.current = window.setTimeout(() => {
        hideTimerRef.current = null;
        if (!hoveringRef.current && !draggingRef.current) {
          setScrollbarVisible(false);
        }
      }, delay);
    },
    [clearHideTimer],
  );

  const revealScrollbar = useCallback(
    (delay: number) => {
      setScrollbarVisible(true);
      if (!hoveringRef.current && !draggingRef.current) {
        scheduleHide(delay);
      } else {
        clearHideTimer();
      }
    },
    [clearHideTimer, scheduleHide],
  );

  const syncMetrics = useCallback(
    (revealOnGrowth = false) => {
      const list = listRef.current;
      if (!list || list.hidden) {
        prevScrollWidthRef.current = 0;
        clearHideTimer();
        setScrollbarVisible(false);
        setMetrics((prev) => (prev.overflow ? EMPTY_METRICS : prev));
        return false;
      }
      const { scrollWidth, clientWidth, scrollLeft } = list;
      const maxScroll = Math.max(0, scrollWidth - clientWidth);
      const overflow = maxScroll > 1;
      const trackWidth = trackRef.current?.clientWidth || clientWidth;
      const thumbWidth =
        overflow && trackWidth > 0
          ? Math.max(
              MIN_THUMB_WIDTH,
              Math.min(trackWidth, (clientWidth / scrollWidth) * trackWidth),
            )
          : 0;
      const thumbLeft =
        overflow && maxScroll > 0
          ? (scrollLeft / maxScroll) * Math.max(0, trackWidth - thumbWidth)
          : 0;
      const next: TabScrollMetrics = {
        overflow,
        canScrollLeft: overflow && scrollLeft > 1,
        canScrollRight: overflow && scrollLeft < maxScroll - 1,
        thumbLeft,
        thumbWidth,
      };
      setMetrics((prev) =>
        prev.overflow === next.overflow &&
        prev.canScrollLeft === next.canScrollLeft &&
        prev.canScrollRight === next.canScrollRight &&
        Math.abs(prev.thumbLeft - next.thumbLeft) < 0.5 &&
        Math.abs(prev.thumbWidth - next.thumbWidth) < 0.5
          ? prev
          : next,
      );
      const grew = scrollWidth > prevScrollWidthRef.current + 1;
      prevScrollWidthRef.current = scrollWidth;
      if (!overflow) {
        clearHideTimer();
        setScrollbarVisible(false);
      } else if (revealOnGrowth && grew) {
        revealScrollbar(FLASH_HIDE_DELAY_MS);
      }
      return overflow;
    },
    [clearHideTimer, revealScrollbar],
  );

  useEffect(() => {
    const list = listRef.current;
    if (!list) return;

    syncMetrics(false);

    const onScroll = () => {
      if (syncMetrics(false)) {
        revealScrollbar(FLASH_HIDE_DELAY_MS);
      }
    };

    const onWheel = (event: WheelEvent) => {
      if (list.scrollWidth <= list.clientWidth + 1) return;
      if (Math.abs(event.deltaY) <= Math.abs(event.deltaX)) return;
      event.preventDefault();
      list.scrollLeft += event.deltaY;
    };

    let rafId: number | null = null;
    const scheduleSync = (revealOnGrowth: boolean) => {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      rafId = window.requestAnimationFrame(() => {
        rafId = null;
        syncMetrics(revealOnGrowth);
      });
    };

    const resizeObserver = new ResizeObserver(() => scheduleSync(false));
    resizeObserver.observe(list);
    if (trackRef.current) resizeObserver.observe(trackRef.current);

    const mutationObserver = new MutationObserver(() => scheduleSync(true));
    mutationObserver.observe(list, { childList: true, subtree: true });

    list.addEventListener("scroll", onScroll, { passive: true });
    list.addEventListener("wheel", onWheel, { passive: false });

    return () => {
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      clearHideTimer();
      resizeObserver.disconnect();
      mutationObserver.disconnect();
      list.removeEventListener("scroll", onScroll);
      list.removeEventListener("wheel", onWheel);
    };
  }, [clearHideTimer, editorTabs, revealScrollbar, syncMetrics]);

  const handleViewportPointerEnter = () => {
    hoveringRef.current = true;
    clearHideTimer();
    if (syncMetrics(false)) {
      setScrollbarVisible(true);
    }
  };

  const handleViewportPointerLeave = () => {
    hoveringRef.current = false;
    if (!draggingRef.current && metrics.overflow) {
      scheduleHide(HOVER_HIDE_DELAY_MS);
    }
  };

  const handleThumbPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0) return;
    const list = listRef.current;
    if (!list || !metrics.overflow) return;
    event.preventDefault();
    event.stopPropagation();
    draggingRef.current = true;
    setDragging(true);
    clearHideTimer();
    setScrollbarVisible(true);
    dragStateRef.current = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startScrollLeft: list.scrollLeft,
    };
    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const handleThumbPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragStateRef.current;
    const list = listRef.current;
    if (!drag || drag.pointerId !== event.pointerId || !list) return;
    const maxScroll = Math.max(0, list.scrollWidth - list.clientWidth);
    const trackWidth = trackRef.current?.clientWidth || list.clientWidth;
    const travel = Math.max(0, trackWidth - metrics.thumbWidth);
    if (maxScroll <= 0 || travel <= 0) return;
    const deltaX = event.clientX - drag.startX;
    list.scrollLeft = drag.startScrollLeft + (deltaX / travel) * maxScroll;
  };

  const endThumbDrag = (event: React.PointerEvent<HTMLDivElement>) => {
    const drag = dragStateRef.current;
    if (!drag || drag.pointerId !== event.pointerId) return;
    dragStateRef.current = null;
    draggingRef.current = false;
    setDragging(false);
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    if (!hoveringRef.current) {
      scheduleHide(HOVER_HIDE_DELAY_MS);
    }
  };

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
      <div
        className="core-document-tab-viewport"
        hidden={editorTabs === "hidden"}
        data-overflow-left={metrics.canScrollLeft ? "true" : undefined}
        data-overflow-right={metrics.canScrollRight ? "true" : undefined}
        onPointerEnter={handleViewportPointerEnter}
        onPointerLeave={handleViewportPointerLeave}
      >
        <div
          className="core-document-tab-scrollbar"
          ref={trackRef}
          aria-hidden="true"
          data-visible={metrics.overflow && scrollbarVisible ? "true" : undefined}
          data-dragging={dragging ? "true" : undefined}
        >
          <div
            className="core-document-tab-scrollbar-thumb"
            style={{
              width: `${metrics.thumbWidth}px`,
              transform: `translateX(${metrics.thumbLeft}px)`,
            }}
            onPointerDown={handleThumbPointerDown}
            onPointerMove={handleThumbPointerMove}
            onPointerUp={endThumbDrag}
            onPointerCancel={endThumbDrag}
          />
        </div>
        <div className="core-document-tab-list" ref={setListNode} hidden={editorTabs === "hidden"}>
          {children}
        </div>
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
