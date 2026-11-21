import React, { useRef, useState } from "react";
import { ExplorerTree } from "./ExplorerTree";
import { t } from "./i18n";
import { NavigatorMenu } from "./NavigatorMenu";
import { NavigatorButton } from "./NavigatorPanel";
import { SidePaneContainer, type SidePaneDescriptor } from "./SidePaneView";
import { Icon } from "./ui";
import type { TreeEntry } from "./workspace-model";

export type CatalogTags = Record<string, string[]>;
export type CatalogGrouping = { id: string; label: string };
export type CatalogViewOption = {
  id: string;
  label: string;
  icon?: string;
  title?: string;
};
export type CatalogRow = { id: string; name: string; detail?: string; icon: string };
export type CatalogGroup<T> = { id: string; label: string; items: T[] };
export type CatalogSection<T> = {
  id: string;
  label: string;
  icon?: string;
  items: T[];
  emptyHint?: string;
};

export function dimensionLabel(dimension: string) {
  return dimension;
}

export function tagGroupings(tags: CatalogTags[], defaults: string[] = []): CatalogGrouping[] {
  const keys = new Set(defaults);
  for (const item of tags) Object.keys(item).forEach((key) => keys.add(key));
  return [...keys]
    .sort((left, right) => left.localeCompare(right, undefined, { numeric: true }))
    .map((dimension) => ({
      id: "tag:" + dimension,
      label: dimensionLabel(dimension),
    }));
}

export function tagFields(tags: CatalogTags): string[] {
  return Object.entries(tags).flatMap(([dimension, values]) => [
    dimension,
    dimensionLabel(dimension),
    ...values,
  ]);
}

export function matchesCatalog(query: string, ...fields: (string | null | undefined)[]) {
  const normalize = (value: string) => value.normalize("NFKC").toLocaleLowerCase();
  const tokens = normalize(query.trim()).split(/\s+/).filter(Boolean);
  const text = normalize(fields.filter(Boolean).join(" "));
  return tokens.every((token) => text.includes(token));
}

export function groupByTag<T>(
  items: T[],
  dimension: string,
  tags: (item: T) => CatalogTags,
): CatalogGroup<T>[] {
  const values = new Map<string | null, T[]>();
  for (const item of items) {
    const labels = tags(item);
    const assigned = Object.hasOwn(labels, dimension) ? labels[dimension] : [];
    for (const value of assigned.length ? assigned : [null]) {
      const group = values.get(value) ?? [];
      group.push(item);
      values.set(value, group);
    }
  }
  return [...values]
    .sort(([left], [right]) =>
      left === null
        ? 1
        : right === null
          ? -1
          : left.localeCompare(right, undefined, { numeric: true }),
    )
    .map(([value, group]) => ({
      id: value === null ? "untagged" : "value:" + value,
      label: value ?? t("未标注"),
      items: group,
    }));
}

export function CatalogControls({
  searchLabel,
  query,
  setQuery,
  views,
  activeView,
  setActiveView,
  tagOptions = [],
  activeTag,
  setActiveTag,
  onEditTags,
  countLabel,
}: {
  searchLabel: string;
  query: string;
  setQuery: (query: string) => void;
  views: CatalogViewOption[];
  activeView: string;
  setActiveView: (view: string) => void;
  tagOptions?: CatalogGrouping[];
  activeTag?: string | null;
  setActiveTag?: (tag: string | null) => void;
  onEditTags?: () => void;
  countLabel?: string;
}) {
  const input = useRef<HTMLInputElement>(null);
  const activeTagLabel = activeTag
    ? (tagOptions.find((item) => item.id === activeTag)?.label ?? activeTag.replace(/^tag:/, ""))
    : null;
  const clear = () => {
    setQuery("");
    input.current?.focus();
  };
  return (
    <div className="core-catalog-controls">
      <div className="core-catalog-search">
        <Icon name="search" size={15} />
        <input
          ref={input}
          type="search"
          aria-label={searchLabel}
          placeholder={searchLabel}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Escape" && query) {
              event.preventDefault();
              event.stopPropagation();
              clear();
            }
          }}
        />
        {countLabel && query.trim() !== "" && (
          <small className="core-catalog-search-count" role="status">
            {countLabel}
          </small>
        )}
        {query && <NavigatorButton label={t("清除搜索")} icon="close" onClick={clear} />}
      </div>
      {views.length > 1 && (
        <div className="core-catalog-view-cards" role="tablist" aria-label={t("切换视图")}>
          {views.map((item) => {
            const selected = !activeTag && activeView === item.id;
            return (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={selected}
                className={selected ? "core-catalog-view-card active" : "core-catalog-view-card"}
                title={item.title ?? item.label}
                onClick={() => {
                  setActiveTag?.(null);
                  setActiveView(item.id);
                }}
              >
                {item.icon && <Icon name={item.icon} size={13} />}
                <span>{item.label}</span>
              </button>
            );
          })}
        </div>
      )}
      {tagOptions.length > 0 && setActiveTag && (
        <div className="core-catalog-toolbar">
          <NavigatorMenu
            label={t("按标签分组")}
            title={activeTagLabel ?? t("按标签分组")}
            placement="start"
            triggerClassName={
              activeTag ? "core-catalog-grouping active" : "core-catalog-grouping"
            }
            triggerIcon={
              <>
                <Icon name="tag" size={13} />
                <span>{activeTagLabel ? t("标签：{0}", { 0: activeTagLabel }) : t("标签分组")}</span>
                <Icon name="chevron" size={12} />
              </>
            }
            items={[
              ...(activeTag
                ? [
                    {
                      label: t("返回当前视图"),
                      run: () => setActiveTag(null),
                      separator: true,
                    },
                  ]
                : []),
              ...tagOptions.map((item) => ({
                label: item.label,
                checked: item.id === activeTag,
                run: () => setActiveTag(item.id),
              })),
            ]}
          />
          {onEditTags && (
            <NavigatorButton label={t("编辑标签配置")} icon="edit" onClick={onEditTags} />
          )}
        </div>
      )}
    </div>
  );
}

export function CatalogSections<T extends CatalogRow>({
  sections,
  searching = false,
  open,
  canDrag,
  drag,
}: {
  sections: CatalogSection<T>[];
  searching?: boolean;
  open: (row: T) => void;
  canDrag: (row: T) => boolean;
  drag: (row: T, transfer: DataTransfer) => void;
}) {
  const [toggled, setToggled] = useState<Record<string, boolean>>({});
  const [selected, select] = useState("");
  const emptyExpanded = new Set<string>();

  const panes: SidePaneDescriptor[] = sections.map((section) => {
    const hasItems = section.items.length > 0;
    const isOpen =
      searching && hasItems
        ? true
        : Object.hasOwn(toggled, section.id)
          ? toggled[section.id]
          : hasItems;
    const destinations = new Map<string, T>();
    const entries: TreeEntry[] = section.items.map((item) => {
      const path = `${section.id}/${encodeURIComponent(item.id)}`;
      destinations.set(path, item);
      return {
        path,
        name: item.name,
        detail: item.detail,
        icon: item.icon,
        directory: false,
        depth: 0,
        virtual: true,
        opensDocument: true,
      };
    });
    return {
      id: section.id,
      title: section.label,
      icon: section.icon,
      badge: section.items.length,
      dataTier: section.id,
      open: isOpen,
      defaultWeight: Math.max(1.2, Math.min(section.items.length || 1, 6)),
      minBodyHeight: 48,
      bodyClassName: "core-tier-section-body",
      onOpenChange: (nextOpen) =>
        setToggled((previous) => ({
          ...previous,
          [section.id]: nextOpen,
        })),
      body:
        entries.length > 0 ? (
          <ExplorerTree
            label={section.label}
            entries={entries}
            expanded={emptyExpanded}
            selected={selected}
            select={select}
            toggle={() => {}}
            isDraggable={(path) => {
              const row = destinations.get(path);
              return row ? canDrag(row) : false;
            }}
            onDragEntry={(path, transfer) => {
              const row = destinations.get(path);
              if (row) drag(row, transfer);
            }}
            open={(path) => {
              const item = destinations.get(path);
              if (item) open(item);
            }}
          />
        ) : (
          <p className="core-tier-section-empty">
            {section.emptyHint ?? t("当前层级暂无对象。")}
          </p>
        ),
    };
  });

  return <SidePaneContainer className="core-tier-sections" panes={panes} />;
}

export function CatalogGroups<T extends CatalogRow>({
  label,
  groups,
  open,
  canDrag,
  drag,
}: {
  label: string;
  groups: CatalogGroup<T>[];
  open: (row: T) => void;
  canDrag: (row: T) => boolean;
  drag: (row: T, transfer: DataTransfer) => void;
}) {
  const [collapsed, setCollapsed] = useState(() => new Set<string>());
  const [selected, select] = useState("");
  const expanded = new Set<string>();
  const entries: TreeEntry[] = [];
  const destinations = new Map<string, T>();
  for (const group of groups) {
    if (!group.items.length) continue;
    const path = encodeURIComponent(group.id);
    entries.push({
      path,
      name: group.label,
      detail: String(group.items.length),
      directory: true,
      depth: 0,
      virtual: true,
    });
    if (collapsed.has(path)) continue;
    expanded.add(path);
    for (const item of group.items) {
      const child = path + "/" + encodeURIComponent(item.id);
      entries.push({
        path: child,
        name: item.name,
        detail: item.detail,
        directory: false,
        depth: 1,
        icon: item.icon,
        virtual: true,
      });
      destinations.set(child, item);
    }
  }
  return (
    <ExplorerTree
      label={label}
      entries={entries}
      expanded={expanded}
      selected={selected}
      select={select}
      toggle={(path) =>
        setCollapsed((previous) => {
          const next = new Set(previous);
          if (next.has(path)) next.delete(path);
          else next.add(path);
          return next;
        })
      }
      isDraggable={(path) => {
        const row = destinations.get(path);
        return row ? canDrag(row) : false;
      }}
      onDragEntry={(path, transfer) => {
        const row = destinations.get(path);
        if (row) drag(row, transfer);
      }}
      open={(path) => {
        const item = destinations.get(path);
        if (item) open(item);
      }}
    />
  );
}
