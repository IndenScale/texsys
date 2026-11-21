export type BottomPanelTabSize = {
  id: string;
  width: number;
};

export type BottomPanelActionSize = {
  id: string;
  width: number;
};

export type BottomPanelTabsLayout = {
  visibleIds: string[];
  overflowIds: string[];
};

export type BottomPanelHeaderLayout = {
  visibleTabIds: string[];
  overflowTabIds: string[];
  hiddenActionIds: string[];
};

/**
 * Partition bottom panel tabs into directly visible tabs and overflow menu tabs.
 * Never squeezes tabs: keeps the active tab + ordered prefix alongside the `...`
 * overflow button, or collapses all tabs into the `...` button when even one tab
 * cannot fit.
 */
export function computeBottomPanelTabsLayout(
  availableWidth: number,
  tabs: BottomPanelTabSize[],
  activeId: string,
  overflowTriggerWidth: number,
  gap = 4,
): BottomPanelTabsLayout {
  if (tabs.length === 0) {
    return { visibleIds: [], overflowIds: [] };
  }

  const space = Math.max(0, Math.floor(availableWidth));
  const measured = tabs.map((tab) => ({ id: tab.id, width: Math.ceil(Math.max(0, tab.width)) }));

  if (measured.length === 1) {
    return measured[0].width <= space
      ? { visibleIds: [measured[0].id], overflowIds: [] }
      : { visibleIds: [], overflowIds: [measured[0].id] };
  }

  const totalWidth =
    measured.reduce((sum, tab) => sum + tab.width, 0) + Math.max(0, measured.length - 1) * gap;

  if (totalWidth <= space) {
    return {
      visibleIds: measured.map((tab) => tab.id),
      overflowIds: [],
    };
  }

  const activeTab = measured.find((tab) => tab.id === activeId) ?? measured[0];
  const triggerWidth = Math.ceil(Math.max(0, overflowTriggerWidth));
  let used = activeTab.width + gap + triggerWidth;

  if (used > space) {
    return {
      visibleIds: [],
      overflowIds: measured.map((tab) => tab.id),
    };
  }

  const selected = new Set<string>([activeTab.id]);
  for (const tab of measured) {
    if (tab.id === activeTab.id) continue;
    if (used + gap + tab.width > space) break;
    used += gap + tab.width;
    selected.add(tab.id);
  }

  return {
    visibleIds: measured.filter((tab) => selected.has(tab.id)).map((tab) => tab.id),
    overflowIds: measured.filter((tab) => !selected.has(tab.id)).map((tab) => tab.id),
  };
}

/**
 * Lay out the bottom panel header without squeezing any control:
 * 1. Keep right-hand controls at natural width while collapsing overflowing tabs into `...`.
 * 2. When space is absolutely insufficient for even the `...` tab trigger alongside the
 *    right-hand controls, collapse whole right-hand controls in `collapseOrder` instead of
 *    shrinking or overlapping them.
 */
export function computeBottomPanelHeaderLayout({
  availableWidth,
  tabs,
  activeTabId,
  tabOverflowWidth,
  actions,
  collapseOrder,
  headerGap = 8,
  tabGap = 4,
  actionGap = 2,
}: {
  availableWidth: number;
  tabs: BottomPanelTabSize[];
  activeTabId: string;
  tabOverflowWidth: number;
  actions: BottomPanelActionSize[];
  collapseOrder: string[];
  headerGap?: number;
  tabGap?: number;
  actionGap?: number;
}): BottomPanelHeaderLayout {
  const space = Math.max(0, Math.floor(availableWidth));
  const triggerWidth = Math.ceil(Math.max(0, tabOverflowWidth));
  const minLeftWidth = tabs.length > 0 ? triggerWidth : 0;

  const measureActionsWidth = (hidden: Set<string>): number => {
    const kept = actions.filter((action) => !hidden.has(action.id));
    if (kept.length === 0) return 0;
    return (
      kept.reduce((sum, action) => sum + Math.ceil(Math.max(0, action.width)), 0) +
      Math.max(0, kept.length - 1) * actionGap
    );
  };

  const hidden = new Set<string>();
  const actionIds = new Set(actions.map((action) => action.id));
  let actionsWidth = measureActionsWidth(hidden);

  for (const candidateId of collapseOrder) {
    if (minLeftWidth + (actionsWidth > 0 ? headerGap + actionsWidth : 0) <= space) break;
    if (!actionIds.has(candidateId) || hidden.has(candidateId)) continue;
    hidden.add(candidateId);
    actionsWidth = measureActionsWidth(hidden);
  }

  const remainingForTabs = Math.max(0, space - (actionsWidth > 0 ? actionsWidth + headerGap : 0));
  const tabsLayout = computeBottomPanelTabsLayout(
    remainingForTabs,
    tabs,
    activeTabId,
    triggerWidth,
    tabGap,
  );

  return {
    visibleTabIds: tabsLayout.visibleIds,
    overflowTabIds: tabsLayout.overflowIds,
    hiddenActionIds: collapseOrder.filter((id) => hidden.has(id)),
  };
}
