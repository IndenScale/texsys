import "./design-catalog.css";
import {
  canInstantiateTemplate,
  designSourcePrefix,
  instantiateTemplateRequest,
} from "./design-instantiation";
import React, { useEffect, useMemo, useRef, useState } from "react";
import { ExplorerTree } from "./ExplorerTree";
import { writeAgentContextDrag, type AgentContextReference } from "./agent-context";
import {
  CatalogControls,
  CatalogGroups,
  CatalogSections,
  groupByTag,
  matchesCatalog,
  tagFields,
  tagGroupings,
  type CatalogGroup,
  type CatalogRow,
  type CatalogSection,
  type CatalogTags,
  type CatalogViewOption,
} from "./CatalogBrowser";
import { localizeError, t } from "./i18n";
import { LAYOUT_DEFINITION_DRAG, LAYOUT_OCCURRENCE_DRAG } from "./layout-model";
import { Empty, Icon } from "./ui";
import type { TreeEntry } from "./workspace-model";

type Binding = { value?: number; unit: string; state: string; source: string };
export type Instance = {
  name: string;
  type: string;
  definition: string | null;
  parameters: Record<string, Binding>;
};
export type ModuleAsset = {
  kind: string;
  path: string;
  source: string;
  fidelity: string;
};
export type DesignTier = "macro" | "cell" | "device";
export type Definition = {
  name: string;
  file: string;
  tier?: DesignTier;
  instances: Instance[];
  ports: Record<string, { kind: string; direction: string }>;
  behavior: { reference: string; parameters: Record<string, Binding> } | null;
  connections: { id?: string; from: string; to: string }[];
  source?: string;
  entry?: string;
  model?: {
    family: string;
    manufacturer: string;
    model: string;
    specifications?: Record<string, string | number | boolean>;
    reference?: string;
  };
  module_package?: { name: string; version: string; assets?: Record<string, ModuleAsset> };
  preview_asset?: { id: string; svg: string };
  envelope_m?: [number, number, number];
};
export type LayoutIndexEntry = {
  file: string;
  component: string;
  frame: { reference: string };
  placements: Record<string, "fixed" | "partial" | "unplaced">;
};
type LibraryItem = {
  definition: string;
  kind: "cells" | "devices" | "modules" | "models";
  owner: string | null;
  folder: string | null;
  tags: CatalogTags;
  source?: string;
};
export type LibrarySource = {
  id: string;
  path: string;
  name: string;
  version: string;
  digest: string;
  locked: boolean;
  kind?: "component";
  cli_hint?: string;
};
type SaveLibraryReference = (
  source: LibrarySource,
  entry: string,
  previousDigest?: string,
) => Promise<void>;
export type DesignIndex = {
  source_directory?: string;
  root: string | null;
  definitions: Record<string, Definition>;
  library: LibraryItem[];
  diagnostics: { file: string; message: string }[];
  tag_errors: string[];
  instance_tags: Record<string, CatalogTags>;
  sources: LibrarySource[];
  requested_sources?: { folder: string; source_id: string }[];
  source_errors: { path: string; message: string }[];
  references: { package: string; version: string; digest: string; entry: string }[];
  layouts?: LayoutIndexEntry[];
};
export type DesignView = "model" | "layout-source";
export type DesignSelection = { definition: string } | { occurrence: string[] };
export type DesignEditRequest = {
  source: string;
  operations: Record<string, unknown>[];
  importTarget?: { alias: string; path: string; instanceId: string };
};
type OpenDesign = (selection: DesignSelection, view?: DesignView) => void;
type EditDesign = (request: DesignEditRequest) => Promise<void>;
const libraryLabels = { cells: "单元", devices: "器件", modules: "模块", models: "型号" };
const placementStates = {
  fixed: "固定",
  partial: "部分定位",
  unplaced: "未放置",
} as const;

function sourceLabel(source: LibrarySource) {
  return [source.name, source.version, source.locked ? t("已锁定") : ""]
    .filter(Boolean)
    .join(" · ");
}

function isProjectFile(definitionKey: string, file: string) {
  return (
    !definitionKey.startsWith("@") &&
    !definitionKey.startsWith("external:") &&
    !file.startsWith("@")
  );
}

function nextIdentifier(prefix: string, existing: Iterable<string>) {
  const taken = new Set(existing);
  let index = 1;
  while (taken.has(`${prefix}-${index}`)) index += 1;
  return `${prefix}-${index}`;
}

export function designDocumentKey(selection: DesignSelection) {
  return "definition" in selection
    ? "\0definition:" + selection.definition
    : "\0instance:" + selection.occurrence.join(".");
}

export function resolveDesign(index: DesignIndex, selection: DesignSelection) {
  if ("definition" in selection) {
    return {
      key: selection.definition,
      definition: index.definitions[selection.definition],
      instance: undefined,
    };
  }
  let key = index.root;
  let instance: Instance | undefined;
  for (const name of selection.occurrence) {
    if (!key) return;
    instance = index.definitions[key]?.instances.find((item) => item.name === name);
    key = instance?.definition ?? null;
    if (!instance) return;
  }
  return { key, definition: key ? index.definitions[key] : undefined, instance };
}

function definitionOccurrences(index: DesignIndex, targetKey: string): string[][] {
  if (!index.root) return [];
  const matches: string[][] = [];
  const ancestors = new Set<string>();
  function visit(key: string, trail: string[]) {
    if (ancestors.has(key)) return;
    ancestors.add(key);
    for (const item of index.definitions[key]?.instances ?? []) {
      const next = [...trail, item.name];
      if (item.definition === targetKey) matches.push(next);
      if (item.definition) visit(item.definition, next);
    }
    ancestors.delete(key);
  }
  visit(index.root, []);
  return matches;
}

const DESIGN_TIERS: { id: DesignTier; label: string; icon: string }[] = [
  { id: "macro", label: "Macro", icon: "system" },
  { id: "cell", label: "Cell", icon: "module" },
  { id: "device", label: "Device", icon: "cube" },
];

function normalizeTier(value?: string): DesignTier | null {
  const cleaned = value?.trim().toLowerCase();
  return cleaned === "macro" || cleaned === "cell" || cleaned === "device" ? cleaned : null;
}

function tierIcon(tier: DesignTier) {
  return tier === "macro" ? "system" : tier === "cell" ? "module" : "cube";
}

export function resolveDesignTier(
  index: DesignIndex,
  definitionKey: string | null,
  libraryKind?: LibraryItem["kind"],
  tags?: CatalogTags,
): DesignTier {
  const definition = definitionKey ? index.definitions[definitionKey] : undefined;
  const explicit = normalizeTier(definition?.tier) ?? normalizeTier(tags?.tier?.[0]);
  if (explicit) return explicit;
  if (libraryKind === "devices" || libraryKind === "models") return "device";
  if (libraryKind === "cells") return "cell";
  if (definitionKey && definitionKey === index.root) return "macro";
  if (!definition || definition.instances.length === 0) return "device";
  const hasCompositeChild = definition.instances.some((child) => {
    const childDef = child.definition ? index.definitions[child.definition] : undefined;
    return Boolean(childDef && childDef.instances.length > 0);
  });
  return hasCompositeChild ? "macro" : "cell";
}

type DesignCatalogRow = CatalogRow & {
  selection: DesignSelection;
  tier: DesignTier;
  isRoot?: boolean;
  groupId: string;
  groupLabel: string;
  typeGroupId: string;
  typeGroupLabel: string;
  tags: CatalogTags;
  searchFields: string[];
};

function libraryCatalog(index: DesignIndex): DesignCatalogRow[] {
  const byDefinition = new Map(index.library.map((item) => [item.definition, item]));
  const sources = new Map(index.sources.map((source) => [source.id, source]));
  return index.library.map((item) => {
    const definition = index.definitions[item.definition];
    const owners = [];
    for (let owner = item.owner; owner; owner = byDefinition.get(owner)?.owner ?? null) {
      owners.unshift(index.definitions[owner].name);
    }
    const source = item.source ? sources.get(item.source) : undefined;
    const origin = source ? sourceLabel(source) : t("项目部件库");
    const originShort = source ? source.name : t("本地");
    const scope = [origin, ...owners].join(" / ");
    const type = t(libraryLabels[item.kind]);
    const displayName = definition.module_package?.name ?? definition.name;
    const identifier = displayName !== definition.name ? definition.name : undefined;
    const tier = resolveDesignTier(index, item.definition, item.kind, item.tags);
    return {
      id: item.definition,
      name: displayName,
      detail: [identifier, owners.length ? owners.join(" / ") : originShort]
        .filter(Boolean)
        .join(" · "),
      icon: tierIcon(tier),
      selection: { definition: item.definition },
      tier,
      groupId: (item.owner ?? item.source ?? "project") + ":" + item.kind,
      groupLabel: scope + " · " + type,
      typeGroupId: item.kind,
      typeGroupLabel: type,
      tags: item.tags,
      searchFields: [
        definition.name,
        definition.module_package?.name ?? "",
        definition.file,
        scope,
        originShort,
        type,
        tier,
        item.definition.split("#").at(-1) ?? "",
        definition.model?.model ?? "",
        definition.model?.manufacturer ?? "",
        definition.model?.family ?? "",
      ],
    };
  });
}

function instanceCatalog(index: DesignIndex): DesignCatalogRow[] {
  if (!index.root) return [];
  const rootDef = index.definitions[index.root];
  if (!rootDef) return [];
  const rootName = rootDef.name;
  const libraryKindByDef = new Map(index.library.map((item) => [item.definition, item.kind]));
  const rows: DesignCatalogRow[] = [];
  const rootTags = index.instance_tags?.[rootName] ?? {};
  const rootTier = resolveDesignTier(index, index.root, libraryKindByDef.get(index.root), rootTags);
  rows.push({
    id: rootName,
    name: rootName,
    detail: rootDef.instances.length
      ? t("{0} 个子实例", { 0: rootDef.instances.length })
      : t("系统入口"),
    icon: tierIcon(rootTier),
    selection: { occurrence: [] },
    tier: rootTier,
    isRoot: true,
    groupId: rootName,
    groupLabel: rootName,
    typeGroupId: index.root,
    typeGroupLabel: rootDef.module_package?.name ?? rootName,
    tags: rootTags,
    searchFields: [rootName, rootDef.file, rootTier],
  });
  const ancestors = new Set<string>();
  function visit(key: string, parent: string[]) {
    if (ancestors.has(key)) return;
    ancestors.add(key);
    const parentPath = [rootName, ...parent].join(".");
    const compactParent = parent.join(".");
    for (const item of index.definitions[key]?.instances ?? []) {
      const occurrence = [...parent, item.name];
      const path = parentPath + "." + item.name;
      const definition = item.definition ? index.definitions[item.definition] : undefined;
      const typeLabel = definition?.module_package?.name ?? definition?.name ?? item.type;
      const tags = index.instance_tags?.[path] ?? {};
      const tier = resolveDesignTier(
        index,
        item.definition,
        item.definition ? libraryKindByDef.get(item.definition) : undefined,
        tags,
      );
      rows.push({
        id: path,
        name: item.name,
        detail: compactParent ? `${compactParent} · ${typeLabel}` : typeLabel,
        icon: tierIcon(tier),
        selection: { occurrence },
        tier,
        groupId: parentPath,
        groupLabel: parentPath,
        typeGroupId: item.definition ?? item.type,
        typeGroupLabel: typeLabel,
        tags,
        searchFields: [
          path,
          compactParent,
          item.type,
          typeLabel,
          tier,
          definition?.name ?? "",
          definition?.module_package?.name ?? "",
        ],
      });
      if (item.definition) visit(item.definition, occurrence);
    }
    ancestors.delete(key);
  }
  visit(index.root, []);
  return rows;
}

function filterCatalogRows(rows: DesignCatalogRow[], query: string) {
  if (!query.trim()) return rows;
  return rows.filter((row) =>
    matchesCatalog(query, row.name, ...row.searchFields, ...tagFields(row.tags)),
  );
}

function groupCatalogRows(
  rows: DesignCatalogRow[],
  mode: "scope" | "types" | string,
): CatalogGroup<DesignCatalogRow>[] {
  if (mode.startsWith("tag:")) {
    return groupByTag(rows, mode.slice(4), (row) => row.tags);
  }
  const groups = new Map<string, CatalogGroup<DesignCatalogRow>>();
  for (const row of rows) {
    const id = mode === "types" ? row.typeGroupId : row.groupId;
    const label = mode === "types" ? row.typeGroupLabel : row.groupLabel;
    const group = groups.get(id) ?? { id, label, items: [] };
    group.items.push(row);
    groups.set(id, group);
  }
  const result = [...groups.values()];
  if (mode === "types") {
    result.sort((left, right) =>
      left.label.localeCompare(right.label, undefined, { numeric: true }),
    );
  }
  return result;
}

export function buildTierSections(
  rows: DesignCatalogRow[],
  libraryMode: boolean,
): CatalogSection<DesignCatalogRow>[] {
  return DESIGN_TIERS.map((tier) => ({
    id: tier.id,
    label: tier.label,
    icon: tier.icon,
    items: rows.filter((row) => row.tier === tier.id),
    emptyHint: t(libraryMode ? "暂无该层级母版。" : "暂无该层级实例。"),
  }));
}

export function DesignExplorer({
  mode,
  index,
  open,
  editTags,
}: {
  mode: "library" | "instances";
  index: DesignIndex;
  open: OpenDesign;
  editTags?: () => void;
}) {
  const [expanded, setExpanded] = useState(() => {
    const firstSource = index.library.some((item) => !item.source && item.owner === null)
      ? "library"
      : "library-" + index.sources[0]?.id;
    return new Set(["root", firstSource]);
  });
  const [selected, select] = useState("");
  const [query, setQuery] = useState("");
  const [activeView, setActiveView] = useState("tiers");
  const [activeTag, setActiveTag] = useState<string | null>(null);
  const libraryMode = mode === "library";
  const views: CatalogViewOption[] = libraryMode
    ? [
        {
          id: "tiers",
          label: t("分层"),
          icon: "layers",
          title: t("按 Macro / Cell / Device 分层查看"),
        },
        {
          id: "sources",
          label: t("来源"),
          icon: "library",
          title: t("按部件库来源查看"),
        },
      ]
    : [
        {
          id: "tiers",
          label: t("分层"),
          icon: "layers",
          title: t("按 Macro / Cell / Device 分层查看"),
        },
        {
          id: "hierarchy",
          label: t("结构树"),
          icon: "system",
          title: t("按系统包含层级查看"),
        },
        {
          id: "types",
          label: t("类型"),
          icon: "cube",
          title: t("按母版类型聚合查看"),
        },
      ];
  const resolvedView = views.some((item) => item.id === activeView) ? activeView : "tiers";
  const tagOptions = useMemo(
    () =>
      libraryMode
        ? tagGroupings(
            index.library.map((item) => item.tags),
            [],
          )
        : tagGroupings(Object.values(index.instance_tags ?? {}), []),
    [libraryMode, index.library, index.instance_tags],
  );
  const resolvedTag =
    activeTag && tagOptions.some((item) => item.id === activeTag) ? activeTag : null;
  const hasQuery = query.trim() !== "";
  const allRows = useMemo(
    () => (libraryMode ? libraryCatalog(index) : instanceCatalog(index)),
    [libraryMode, index],
  );
  const matchingRows = useMemo(() => filterCatalogRows(allRows, query), [allRows, query]);
  const nonRootMatchingRows = useMemo(
    () => matchingRows.filter((row) => !row.isRoot),
    [matchingRows],
  );
  const tierSections = useMemo(
    () => buildTierSections(matchingRows, libraryMode),
    [matchingRows, libraryMode],
  );
  const groupedRows = useMemo(() => {
    if (resolvedTag) {
      const target = libraryMode ? matchingRows : nonRootMatchingRows;
      return groupCatalogRows(target, resolvedTag);
    }
    if (!libraryMode && resolvedView === "types") {
      return groupCatalogRows(nonRootMatchingRows, "types");
    }
    if (hasQuery && resolvedView !== "tiers") {
      const target = libraryMode ? matchingRows : nonRootMatchingRows;
      return groupCatalogRows(target, "scope");
    }
    return [];
  }, [resolvedTag, libraryMode, resolvedView, hasQuery, matchingRows, nonRootMatchingRows]);
  const tagErrors = index.tag_errors.filter((error) =>
    error.startsWith(libraryMode ? "studio.library_tags" : "studio.instance_tags"),
  );
  const entries: TreeEntry[] = [];
  const destinations = new Map<string, { selection: DesignSelection; view?: DesignView }>();
  const libraryKindByDef = useMemo(
    () => new Map(index.library.map((item) => [item.definition, item.kind])),
    [index.library],
  );

  const append = (
    path: string,
    name: string,
    icon: string,
    children?: () => void,
    destination?: { selection: DesignSelection; view?: DesignView },
    detail?: string,
  ) => {
    entries.push({
      path,
      name,
      detail,
      icon,
      directory: !!children,
      depth: path.split("/").length - 1,
      virtual: true,
      opensDocument: !!destination,
    });
    if (destination) destinations.set(path, destination);
    if (expanded.has(path)) children?.();
  };
  function appendLibrary(owner: string | null, path: string, source?: string) {
    for (const item of index.library.filter(
      (row) => row.owner === owner && row.source === source,
    )) {
      const definition = index.definitions[item.definition];
      const child = path + "/" + encodeURIComponent(item.definition);
      const name = definition.module_package?.name ?? definition.name;
      const hasChildren =
        item.kind === "modules" && index.library.some((member) => member.owner === item.definition);
      const tier = resolveDesignTier(index, item.definition, item.kind, item.tags);
      append(
        child,
        name,
        tierIcon(tier),
        hasChildren ? () => appendLibrary(item.definition, child, source) : undefined,
        { selection: { definition: item.definition }, view: "model" },
        name === definition.name ? t(libraryLabels[item.kind]) : definition.name,
      );
    }
  }
  function appendSource(path: string, name: string, source?: LibrarySource) {
    const count = index.library.filter(
      (item) => item.owner === null && item.source === source?.id,
    ).length;
    append(
      path,
      name,
      "library",
      () => appendLibrary(null, path, source?.id),
      undefined,
      source
        ? source.version + " · " + t(source.locked ? "已锁定" : "未导入")
        : t("{0} 项", { 0: count }),
    );
  }
  function appendInstance(
    path: string,
    occurrence: string[],
    name: string,
    key: string | null,
    ancestors: Set<string>,
    detail?: string,
  ) {
    const selection = { occurrence };
    const children = key ? (index.definitions[key]?.instances ?? []) : [];
    const tier = resolveDesignTier(
      index,
      key,
      key ? libraryKindByDef.get(key) : undefined,
    );
    if (!key || ancestors.has(key) || !children.length) {
      append(path, name, tierIcon(tier), undefined, { selection }, detail);
      return;
    }
    const next = new Set([...ancestors, key]);
    append(
      path,
      name,
      tierIcon(tier),
      () => {
        for (const child of children) {
          const childDef = child.definition ? index.definitions[child.definition] : undefined;
          const childDetail = childDef?.module_package?.name ?? childDef?.name ?? child.type;
          appendInstance(
            path + "/child-" + child.name,
            [...occurrence, child.name],
            child.name,
            child.definition,
            next,
            childDetail,
          );
        }
      },
      { selection, view: "model" },
      detail,
    );
  }

  const showTree = !resolvedTag && !hasQuery && (resolvedView === "sources" || resolvedView === "hierarchy");
  if (libraryMode && showTree) {
    if (index.library.some((item) => !item.source && item.owner === null)) {
      appendSource("library", t("项目部件库"));
    }
    for (const source of index.sources) {
      const path = "library-" + source.id;
      appendSource(path, source.name, source);
    }
  }
  if (!libraryMode && showTree && index.root) {
    appendInstance("root", [], index.definitions[index.root].name, index.root, new Set());
  }

  function canDrag(selection?: DesignSelection) {
    if (!selection) return false;
    if ("occurrence" in selection) return selection.occurrence.length > 0;
    const definition = index.definitions[selection.definition];
    if (!definition) return false;
    return (
      isProjectFile(selection.definition, definition.file) ||
      Boolean(index.root && canInstantiateTemplate(index, selection.definition, index.root))
    );
  }
  function drag(selection: DesignSelection | undefined, transfer: DataTransfer) {
    if (!selection || !canDrag(selection)) return;
    transfer.effectAllowed = "copy";
    if ("definition" in selection) {
      const definition = index.definitions[selection.definition];
      if (index.root && canInstantiateTemplate(index, selection.definition, index.root))
        transfer.setData(LAYOUT_DEFINITION_DRAG, selection.definition);
      if (isProjectFile(selection.definition, definition.file))
        writeAgentContextDrag(transfer, { kind: "file", path: definition.file });
    } else {
      const occurrence = selection.occurrence;
      transfer.setData(LAYOUT_OCCURRENCE_DRAG, occurrence.join("."));
      const parent = resolveDesign(index, { occurrence: occurrence.slice(0, -1) });
      if (parent?.key && parent.definition && isProjectFile(parent.key, parent.definition.file))
        writeAgentContextDrag(transfer, { kind: "file", path: parent.definition.file });
    }
  }

  const showTiers = !resolvedTag && resolvedView === "tiers";
  const hasAnyItems = libraryMode ? index.library.length > 0 : Boolean(index.root);
  const matchCount = showTiers
    ? matchingRows.length
    : new Set(groupedRows.flatMap((group) => group.items.map((row) => row.id))).size;

  const useTierPanes = hasAnyItems && showTiers && !(hasQuery && matchingRows.length === 0);

  return (
    <div className="core-object-browser">
      <CatalogControls
        searchLabel={t(libraryMode ? "搜索母版名称、型号或标签" : "搜索位号、母版或路径")}
        countLabel={hasQuery ? t("{0} 个结果", { 0: matchCount }) : undefined}
        query={query}
        setQuery={setQuery}
        views={views}
        activeView={resolvedView}
        setActiveView={setActiveView}
        tagOptions={tagOptions}
        activeTag={resolvedTag}
        setActiveTag={setActiveTag}
        onEditTags={editTags}
      />
      <div
        className={
          useTierPanes
            ? "core-object-browser-tree core-object-browser-panes"
            : "core-object-browser-tree"
        }
      >
        {libraryMode &&
          index.source_errors.map((error) => (
            <p className="core-hint" key={error.path} title={error.message}>
              {t("无法读取库目录")} · {error.path}
            </p>
          ))}
        {tagErrors.length > 0 && (
          <p className="core-hint" title={tagErrors.join("\n")}>
            {t("部分标签配置无效。")}
          </p>
        )}
        {index.diagnostics.length > 0 && (
          <details className="core-catalog-diagnostics">
            <summary>{t("索引诊断（{0}）", { 0: index.diagnostics.length })}</summary>
            <ul>
              {index.diagnostics.map((item, position) => (
                <li key={position}>
                  <code>{item.file}</code>
                  {localizeError(item.message)}
                </li>
              ))}
            </ul>
          </details>
        )}
        {!hasAnyItems ? (
          <p className="core-hint">
            {t(libraryMode ? "项目部件库中尚无定义。" : "尚无可读取的项目设计入口。")}
          </p>
        ) : showTiers ? (
          hasQuery && matchingRows.length === 0 ? (
            <div className="core-catalog-empty">
              <Icon name="search" size={22} />
              <p>{t(libraryMode ? "没有匹配的部件定义。" : "没有匹配的项目实例。")}</p>
              <button className="core-design-link" onClick={() => setQuery("")}>
                {t("清除搜索")}
              </button>
            </div>
          ) : (
            <CatalogSections
              sections={tierSections}
              searching={hasQuery}
              canDrag={(row) => canDrag(row.selection)}
              drag={(row, transfer) => drag(row.selection, transfer)}
              open={(row) => open(row.selection, "model")}
            />
          )
        ) : showTree ? (
          entries.length ? (
            <ExplorerTree
              label={t(mode === "library" ? "母版库" : "项目组成")}
              entries={entries}
              expanded={expanded}
              selected={selected}
              select={select}
              isDraggable={(path) => canDrag(destinations.get(path)?.selection)}
              onDragEntry={(path, transfer) => drag(destinations.get(path)?.selection, transfer)}
              toggle={(path) =>
                setExpanded((previous) => {
                  const next = new Set(previous);
                  if (next.has(path)) next.delete(path);
                  else next.add(path);
                  return next;
                })
              }
              open={(path) => {
                const item = destinations.get(path);
                if (item) open(item.selection, item.view);
              }}
            />
          ) : (
            <p className="core-hint">
              {t(mode === "library" ? "项目部件库中尚无定义。" : "尚无可读取的项目设计入口。")}
            </p>
          )
        ) : groupedRows.length ? (
          <CatalogGroups
            key={(resolvedTag ?? resolvedView) + ":" + query.trim()}
            label={t(libraryMode ? "母版分组结果" : "实例分组结果")}
            groups={groupedRows}
            canDrag={(row) => canDrag(row.selection)}
            drag={(row, transfer) => drag(row.selection, transfer)}
            open={(row) => open(row.selection, "model")}
          />
        ) : (
          <div className="core-catalog-empty">
            <Icon name="search" size={22} />
            <p>{t(libraryMode ? "没有匹配的部件定义。" : "没有匹配的项目实例。")}</p>
            {query && (
              <button className="core-design-link" onClick={() => setQuery("")}>
                {t("清除搜索")}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export function DesignDocument({
  index,
  selection,
  view,
  openFile,
  referenceEntry,
  openDesign,
  editDesign,
  addAgentContext,
}: {
  index: DesignIndex;
  selection: DesignSelection;
  view?: DesignView;
  openFile: (path: string) => void;
  referenceEntry: SaveLibraryReference;
  openDesign?: OpenDesign;
  editDesign?: EditDesign;
  addAgentContext?: (reference: AgentContextReference) => void;
}) {
  const scope = resolveDesign(index, selection);
  const definition = scope?.definition;
  if (!scope?.key || !definition) return <Empty title={t("无法解析设计对象")} />;
  const definitionKey = scope.key;
  const occurrence = "occurrence" in selection ? selection.occurrence : undefined;
  const source = index.sources.find((item) => item.id === definition.source);
  const lockedOut = Boolean(source && !source.locked);
  const libraryItem = index.library.find((item) => item.definition === scope.key);
  const reference =
    !occurrence && source && definition.entry && libraryItem?.owner === null ? (
      <LibraryReference
        key={scope.key + source.digest}
        entry={definition.entry}
        source={source}
        references={index.references}
        save={referenceEntry}
      />
    ) : undefined;
  const rootName = index.root ? (index.definitions[index.root]?.name ?? "") : "";
  const title = occurrence
    ? [rootName, ...occurrence].filter(Boolean).join(" / ")
    : definition.name;
  const displayName = definition.module_package?.name;
  const heading =
    occurrence || !displayName || displayName === definition.name
      ? title
      : `${displayName} · ${definition.name}`;
  const isModule = !occurrence && libraryItem?.kind === "modules";
  const parent = occurrence?.length
    ? resolveDesign(index, { occurrence: occurrence.slice(0, -1) })
    : undefined;
  const parentFile =
    parent?.key && parent.definition && isProjectFile(parent.key, parent.definition.file)
      ? parent.definition.file
      : undefined;
  const contextFile = occurrence
    ? occurrence.length === 0
      ? !source
        ? definition.file
        : undefined
      : parentFile
    : !source
      ? definition.file
      : undefined;
  const model = definition.model;
  if (model) {
    return (
      <section className="core-design-document" aria-label={heading}>
        <header className="core-design-header">
          <div className="core-design-identity">
            <span className="core-design-emblem">
              <Icon name="cube" size={24} />
            </span>
            <div>
              <div className="core-design-context">
                {t("型号")} · {source ? sourceLabel(source) + " · " + t("只读") : t("项目部件库")}
              </div>
              <h1>{heading}</h1>
            </div>
          </div>
          <div className="core-design-header-actions">
            {!lockedOut && addAgentContext && contextFile && (
              <button
                type="button"
                className="core-design-source"
                onClick={() => addAgentContext({ kind: "file", path: contextFile })}
              >
                {t("添加到对话")}
              </button>
            )}
            {reference}
          </div>
        </header>
        <div className="core-design-body">
          <h3>{t("资料与规格")}</h3>
          <dl className="core-object-specifications">
            <div>
              <dt>{t("族")}</dt>
              <dd>{model.family}</dd>
            </div>
            <div>
              <dt>{t("厂家")}</dt>
              <dd>{model.manufacturer}</dd>
            </div>
            {model.reference && (
              <div>
                <dt>{t("资料来源")}</dt>
                <dd>{model.reference}</dd>
              </div>
            )}
            {Object.entries(model.specifications ?? {}).map(([name, value]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{String(value)}</dd>
              </div>
            ))}
          </dl>
        </div>
      </section>
    );
  }
  const label = t(occurrence ? (occurrence.length ? "项目实例" : "项目组成") : "母版");
  const ports = Object.entries(definition.ports);
  const bindings = Object.entries({
    ...definition.behavior?.parameters,
    ...scope.instance?.parameters,
  });
  const moduleAssets = Object.entries(definition.module_package?.assets ?? {});
  const localAssetRoot =
    isProjectFile(scope.key, definition.file) && definition.file.includes("/")
      ? definition.file.slice(0, definition.file.lastIndexOf("/"))
      : "";
  const usages = !occurrence && index.root ? definitionOccurrences(index, scope.key) : [];
  const preview = definition.preview_asset;
  const previewAsset = preview && definition.module_package?.assets?.[preview.id];
  const rootDef = index.root ? index.definitions[index.root] : undefined;
  const rootFile = rootDef && !rootDef.file.startsWith("@") ? rootDef.file : undefined;
  const sourcePrefix = designSourcePrefix(index);
  const rootSource =
    rootFile &&
    (sourcePrefix && rootFile.startsWith(sourcePrefix)
      ? rootFile.slice(sourcePrefix.length)
      : rootFile
    ).replace(/^\.\//, "");
  const canEdit = Boolean(editDesign && rootDef && rootSource && !lockedOut);

  const editSections = canEdit && editDesign && rootDef && rootFile && rootSource && (
    <DesignEditSections
      key={designDocumentKey(selection)}
      index={index}
      focusLayout={view === "layout-source"}
      definitionKey={scope.key}
      definition={definition}
      occurrence={occurrence}
      rootDef={rootDef}
      rootSource={rootSource}
      sourcePrefix={sourcePrefix}
      openFile={openFile}
      openDesign={openDesign}
      editDesign={editDesign}
    />
  );

  return (
    <section className="core-design-document" aria-label={heading}>
      <header className="core-design-header">
        <div className="core-design-identity">
          <span className="core-design-emblem">
            <Icon name={occurrence ? "system" : isModule ? "module" : "cube"} size={24} />
          </span>
          <div>
            <div className="core-design-context">
              {label}
              {occurrence?.length
                ? " / " + [rootName, ...occurrence.slice(0, -1)].join(" / ")
                : source && " / " + source.name}
            </div>
            <h1 title={heading}>
              {occurrence ? (occurrence.at(-1) ?? rootName) : (displayName ?? definition.name)}
            </h1>
            <div className="core-design-origin">
              {occurrence || (displayName && displayName !== definition.name) ? (
                <code>{definition.name}</code>
              ) : (
                <code>{definition.file}</code>
              )}
              {definition.module_package?.version && (
                <span>{t("母版版本 {0}", { 0: definition.module_package.version })}</span>
              )}
              {source && (
                <span>
                  {t("库版本 {0}", { 0: source.version })} · {t(source.locked ? "已锁定" : "只读")}
                </span>
              )}
            </div>
          </div>
        </div>
        <div className="core-design-header-actions">
          {!lockedOut && occurrence && occurrence.length > 0 && openDesign && (
            <button
              type="button"
              className="core-design-source"
              onClick={() => openDesign({ definition: definitionKey }, "model")}
            >
              {t("查看母版")}
            </button>
          )}
          {!lockedOut && occurrence && occurrence.length > 0 && parentFile && (
            <button
              type="button"
              className="core-design-source"
              title={parentFile}
              onClick={() => openFile(parentFile)}
            >
              <Icon name="files" size={15} /> {t("查看声明源码")}
            </button>
          )}
          {!lockedOut && (!occurrence || occurrence.length === 0) && !source && (
            <button
              type="button"
              className="core-design-source"
              title={definition.file}
              onClick={() => openFile(definition.file)}
            >
              <Icon name="files" size={15} /> {t("查看源码")}
            </button>
          )}
          {!lockedOut && addAgentContext && contextFile && (
            <button
              type="button"
              className="core-design-source"
              onClick={() => addAgentContext({ kind: "file", path: contextFile })}
            >
              {t("添加到对话")}
            </button>
          )}
          {reference}
        </div>
      </header>
      <div className="core-design-body">
        {!occurrence && editSections}
        {(previewAsset || definition.envelope_m || moduleAssets.length > 0) && (
          <section className="core-object-assets">
            <h3>{t("工程资料")}</h3>
            {preview && previewAsset && (
              <figure className="core-object-figure">
                <div className="core-object-paper">
                  <img
                    alt={t(previewAsset.kind === "plan" ? "{0}平面示意" : "{0}原理符号", {
                      0: displayName ?? definition.name,
                    })}
                    src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(preview.svg)}`}
                  />
                </div>
                <figcaption>
                  <strong>{previewAsset.fidelity}</strong>
                  <span>{previewAsset.source}</span>
                </figcaption>
              </figure>
            )}
            {definition.envelope_m && (
              <p className="core-object-envelope">
                <Icon name="cube" size={16} />
                {t("设备包络 {0} × {1} × {2} m", {
                  0: definition.envelope_m[0],
                  1: definition.envelope_m[1],
                  2: definition.envelope_m[2],
                })}
              </p>
            )}
            {moduleAssets.length > 0 && (
              <details className="core-object-files">
                <summary>{t("资料清单（{0}）", { 0: moduleAssets.length })}</summary>
                <ul>
                  {moduleAssets.map(([assetId, asset]) => (
                    <li key={assetId}>
                      <div>
                        <strong>{asset.fidelity}</strong>
                        <small>{asset.source}</small>
                      </div>
                      {!lockedOut && localAssetRoot ? (
                        <button
                          type="button"
                          className="core-design-link"
                          onClick={() => openFile(`${localAssetRoot}/${asset.path}`)}
                        >
                          {t("打开 {0}", { 0: asset.path })}
                        </button>
                      ) : (
                        <code>{asset.path}</code>
                      )}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </section>
        )}
        {bindings.length > 0 && (
          <section>
            <h3>{t("工程参数")}</h3>
            <div className="core-object-table">
              <table>
                <thead>
                  <tr>
                    <th>{t("参数")}</th>
                    <th>{t("数值")}</th>
                    <th>{t("参数依据")}</th>
                  </tr>
                </thead>
                <tbody>
                  {bindings.map(([name, binding]) => {
                    const overridden = Boolean(
                      occurrence &&
                      scope.instance?.parameters &&
                      Object.hasOwn(scope.instance.parameters, name),
                    );
                    return (
                      <tr key={name}>
                        <th scope="row">
                          <code>{name}</code>
                        </th>
                        <td>
                          {binding.value ?? t("待定")} {binding.unit}
                        </td>
                        <td>
                          {t(
                            (
                              { known: "已知", assumed: "假设", unknown: "待定" } as Record<
                                string,
                                string
                              >
                            )[binding.state] ?? binding.state,
                          )}
                          {occurrence && (
                            <span className="core-design-badge">
                              {t(overridden ? "项目覆盖" : "默认")}
                            </span>
                          )}
                          <small>{binding.source}</small>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        )}
        {ports.length > 0 && (
          <section>
            <h3>{t("接口与介质")}</h3>
            <ul className="core-object-ports">
              {ports.map(([name, port]) => (
                <li key={name}>
                  <Icon
                    name={
                      port.direction === "in"
                        ? "back"
                        : port.direction === "out"
                          ? "forward"
                          : "system"
                    }
                    size={14}
                  />
                  <code>{name}</code>
                  <span>{port.kind}</span>
                  <small>
                    {t(
                      port.direction === "in" ? "流入" : port.direction === "out" ? "流出" : "双向",
                    )}
                  </small>
                </li>
              ))}
            </ul>
          </section>
        )}
        {definition.instances.length > 0 && (
          <details className="core-object-list" open={definition.instances.length <= 8}>
            <summary>
              {t("子实例")} <small>{definition.instances.length}</small>
            </summary>
            <ul className="core-object-children">
              {definition.instances.map((item) => (
                <li key={item.name}>
                  <Icon name="cube" size={15} />
                  {openDesign && (occurrence || item.definition) ? (
                    <button
                      type="button"
                      className="core-design-link"
                      onClick={() =>
                        openDesign(
                          occurrence
                            ? { occurrence: [...occurrence, item.name] }
                            : { definition: item.definition! },
                          "model",
                        )
                      }
                    >
                      {item.name}
                    </button>
                  ) : (
                    <code>{item.name}</code>
                  )}
                  <small>{item.type}</small>
                </li>
              ))}
            </ul>
          </details>
        )}
        {definition.connections.length > 0 && (occurrence?.length !== 0 || !canEdit) && (
          <details className="core-object-list" open={definition.connections.length <= 4}>
            <summary>
              {t("内部连接")} <small>{definition.connections.length}</small>
            </summary>
            <ul className="core-object-children">
              {definition.connections.map((item, ordinal) => (
                <li key={item.id ?? ordinal}>
                  <code>{item.from}</code>
                  <Icon name="forward" size={14} />
                  <code>{item.to}</code>
                </li>
              ))}
            </ul>
          </details>
        )}
        {!occurrence && index.root && openDesign && (
          <>
            <h3>{t("本项目使用位置")}</h3>
            {usages.length ? (
              lockedOut ? (
                <ul>
                  {usages.map((item) => (
                    <li key={item.join(".")}>{[rootName, ...item].filter(Boolean).join(" / ")}</li>
                  ))}
                </ul>
              ) : (
                <div className="core-design-actions">
                  {usages.map((item) => (
                    <button
                      key={item.join(".")}
                      type="button"
                      className="core-design-source"
                      onClick={() => openDesign({ occurrence: item }, "model")}
                    >
                      {[rootName, ...item].filter(Boolean).join(" / ")}
                    </button>
                  ))}
                </div>
              )
            ) : (
              <p>{t("当前项目尚未实例化此定义。")}</p>
            )}
          </>
        )}
        {occurrence && editSections}
      </div>
    </section>
  );
}

function DesignEditSections({
  index,
  focusLayout,
  definitionKey,
  definition,
  occurrence,
  rootDef,
  rootSource,
  sourcePrefix,
  openFile,
  openDesign,
  editDesign,
}: {
  index: DesignIndex;
  focusLayout: boolean;
  definitionKey: string;
  definition: Definition;
  occurrence: string[] | undefined;
  rootDef: Definition;
  rootSource: string;
  sourcePrefix: string;
  openFile: (path: string) => void;
  openDesign?: OpenDesign;
  editDesign: EditDesign;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [instanceId, setInstanceId] = useState(() =>
    nextIdentifier(
      definition.name,
      rootDef.instances.map((item) => item.name),
    ),
  );
  const layoutName = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (focusLayout) layoutName.current?.focus();
  }, [focusLayout]);
  const [layoutStem, setLayoutStem] = useState("room");
  const [frameRef, setFrameRef] = useState("L01/Room");

  const runEdit = async (request: DesignEditRequest, after?: () => void) => {
    setBusy(true);
    setError("");
    try {
      await editDesign(request);
      after?.();
    } catch (failure) {
      const text = failure instanceof Error ? failure.message : String(failure);
      setError(localizeError(text));
    } finally {
      setBusy(false);
    }
  };

  const showInstantiate =
    !occurrence && Boolean(index.root && canInstantiateTemplate(index, definitionKey, index.root));
  const topInstance = occurrence && occurrence.length === 1 ? occurrence[0] : undefined;
  const showTopology = Boolean(occurrence && (occurrence.length === 0 || occurrence.length === 1));
  const rootLayouts = (index.layouts ?? []).filter((item) => item.component === index.root);

  const endpoints = useMemo(() => {
    const list: { endpoint: string; instance: string; kind: string; direction: string }[] = [];
    for (const item of rootDef.instances) {
      const itemDef = item.definition ? index.definitions[item.definition] : undefined;
      for (const [portName, port] of Object.entries(itemDef?.ports ?? {})) {
        list.push({
          endpoint: `${item.name}.${portName}`,
          instance: item.name,
          kind: port.kind,
          direction: port.direction,
        });
      }
    }
    return list;
  }, [index.definitions, rootDef.instances]);

  const fromOptions = useMemo(() => {
    const items = endpoints.filter((item) => item.direction !== "in");
    if (!topInstance) return items;
    return [
      ...items.filter((item) => item.instance === topInstance),
      ...items.filter((item) => item.instance !== topInstance),
    ];
  }, [endpoints, topInstance]);

  const [fromEndpoint, setFromEndpoint] = useState(() => fromOptions[0]?.endpoint ?? "");
  const effectiveFrom = fromOptions.some((item) => item.endpoint === fromEndpoint)
    ? fromEndpoint
    : (fromOptions[0]?.endpoint ?? "");
  const fromKind = endpoints.find((item) => item.endpoint === effectiveFrom)?.kind;

  const toOptions = useMemo(() => {
    const items = endpoints.filter(
      (item) =>
        item.direction !== "out" &&
        item.endpoint !== effectiveFrom &&
        (!fromKind || item.kind === fromKind),
    );
    if (!topInstance) return items;
    const isFromTop = effectiveFrom.startsWith(topInstance + ".");
    if (isFromTop) return items;
    return [
      ...items.filter((item) => item.instance === topInstance),
      ...items.filter((item) => item.instance !== topInstance),
    ];
  }, [endpoints, effectiveFrom, fromKind, topInstance]);

  const [toEndpoint, setToEndpoint] = useState(() => toOptions[0]?.endpoint ?? "");
  const effectiveTo = toOptions.some((item) => item.endpoint === toEndpoint)
    ? toEndpoint
    : (toOptions[0]?.endpoint ?? "");

  const existingConnIds = rootDef.connections
    .map((item) => item.id)
    .filter((id): id is string => Boolean(id));
  const [connectionId, setConnectionId] = useState(() => nextIdentifier("link", existingConnIds));
  useEffect(() => {
    setConnectionId(nextIdentifier("link", existingConnIds));
  }, [rootDef.connections.length]);

  const visibleConnections = rootDef.connections.filter(
    (conn) =>
      !topInstance ||
      conn.from.startsWith(topInstance + ".") ||
      conn.to.startsWith(topInstance + "."),
  );

  return (
    <>
      {showInstantiate && (
        <section className="core-design-section core-object-instantiate">
          <h3>{t("在项目实例化")}</h3>
          <form
            className="core-design-inline-form"
            onSubmit={(event) => {
              event.preventDefault();
              const id = instanceId.trim();
              if (!id || busy) return;
              if (index.root)
                void runEdit(instantiateTemplateRequest(index, definitionKey, index.root, id), () =>
                  openDesign?.({ occurrence: [id] }, "model"),
                );
            }}
          >
            <input
              type="text"
              aria-label={t("新实例标识")}
              placeholder={t("新实例标识")}
              value={instanceId}
              disabled={busy}
              onChange={(event) => setInstanceId(event.target.value)}
            />
            <button
              type="submit"
              className="core-design-source"
              disabled={busy || !instanceId.trim()}
            >
              {t("新建实例")}
            </button>
          </form>
        </section>
      )}
      {showTopology && (
        <>
          <section className="core-design-section">
            <h3>{t("端口连接")}</h3>
            {visibleConnections.length ? (
              <ul>
                {visibleConnections.map((conn, index) => (
                  <li key={conn.id ?? `${conn.from}-${conn.to}`}>
                    <span>
                      {conn.id ? `${conn.id} · ` : ""}
                      {conn.from} → {conn.to}
                    </span>{" "}
                    <button
                      type="button"
                      className="core-design-link"
                      disabled={busy}
                      onClick={() => {
                        if (conn.id) {
                          void runEdit({
                            source: rootSource,
                            operations: [{ op: "remove-connection", id: conn.id }],
                          });
                        } else {
                          const tempId = nextIdentifier(`disconnect-${index + 1}`, existingConnIds);
                          void runEdit({
                            source: rootSource,
                            operations: [
                              {
                                op: "name-connection",
                                id: tempId,
                                from: conn.from,
                                to: conn.to,
                              },
                              { op: "remove-connection", id: tempId },
                            ],
                          });
                        }
                      }}
                    >
                      {t("断开")}
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <p>{t("暂无连接。")}</p>
            )}
            {fromOptions.length > 0 && toOptions.length > 0 && (
              <form
                className="core-design-inline-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  const id = connectionId.trim();
                  if (!id || !effectiveFrom || !effectiveTo || busy) return;
                  void runEdit({
                    source: rootSource,
                    operations: [
                      { op: "add-connection", id, from: effectiveFrom, to: effectiveTo },
                    ],
                  });
                }}
              >
                <input
                  type="text"
                  aria-label={t("连接标识")}
                  placeholder={t("连接标识")}
                  value={connectionId}
                  disabled={busy}
                  onChange={(event) => setConnectionId(event.target.value)}
                />
                <select
                  aria-label={t("起点端口")}
                  value={effectiveFrom}
                  disabled={busy}
                  onChange={(event) => setFromEndpoint(event.target.value)}
                >
                  {fromOptions.map((item) => (
                    <option key={item.endpoint} value={item.endpoint}>
                      {item.endpoint} ({item.kind})
                    </option>
                  ))}
                </select>
                <select
                  aria-label={t("终点端口")}
                  value={effectiveTo}
                  disabled={busy}
                  onChange={(event) => setToEndpoint(event.target.value)}
                >
                  {toOptions.map((item) => (
                    <option key={item.endpoint} value={item.endpoint}>
                      {item.endpoint} ({item.kind})
                    </option>
                  ))}
                </select>
                <button
                  type="submit"
                  className="core-design-source"
                  disabled={busy || !connectionId.trim() || !effectiveFrom || !effectiveTo}
                >
                  {t("添加连接")}
                </button>
              </form>
            )}
          </section>
          <section className="core-design-section">
            <h3>{t("布局位置")}</h3>
            {rootLayouts.length ? (
              <ul>
                {rootLayouts.map((layout) => {
                  const state = topInstance ? layout.placements[topInstance] : undefined;
                  return (
                    <li key={layout.file}>
                      <span>
                        {layout.file} · {layout.frame.reference}
                        {topInstance && (
                          <span className="core-design-badge">
                            {t(state ? placementStates[state] : "未记录")}
                          </span>
                        )}
                      </span>{" "}
                      <button
                        type="button"
                        className="core-design-link"
                        disabled={busy}
                        onClick={() => openFile(layout.file)}
                      >
                        {t("在布局编辑器打开")}
                      </button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p>{t("尚无布局源文件。")}</p>
            )}
            {occurrence?.length === 0 && (
              <form
                className="core-design-inline-form"
                onSubmit={(event) => {
                  event.preventDefault();
                  const stem = layoutStem.replace(/\.placement\.json$/i, "").trim();
                  const ref = frameRef.trim();
                  if (!stem || !ref || busy) return;
                  const layoutSource = `${stem}.placement.json`;
                  void runEdit(
                    {
                      source: layoutSource,
                      operations: [
                        {
                          op: "create-layout",
                          component: `${rootSource}#${rootDef.name}`,
                          frame: { reference: ref, units: "m", up_axis: "Z" },
                        },
                      ],
                    },
                    () => openFile(`${sourcePrefix}${layoutSource}`),
                  );
                }}
              >
                <input
                  type="text"
                  ref={layoutName}
                  aria-label={t("布局文件名")}
                  placeholder={t("布局文件名")}
                  value={layoutStem}
                  disabled={busy}
                  onChange={(event) => setLayoutStem(event.target.value)}
                />
                <input
                  type="text"
                  aria-label={t("参考坐标系")}
                  placeholder={t("参考坐标系")}
                  value={frameRef}
                  disabled={busy}
                  onChange={(event) => setFrameRef(event.target.value)}
                />
                <button
                  type="submit"
                  className="core-design-source"
                  disabled={busy || !layoutStem.trim() || !frameRef.trim()}
                >
                  {t("创建布局源")}
                </button>
              </form>
            )}
          </section>
          {topInstance && (
            <section className="core-design-section">
              <div className="core-design-actions">
                <button
                  type="button"
                  className="core-design-source"
                  disabled={busy}
                  onClick={() =>
                    void runEdit(
                      {
                        source: rootSource,
                        operations: [{ op: "remove-instance", id: topInstance }],
                      },
                      () => openDesign?.({ occurrence: [] }, "model"),
                    )
                  }
                >
                  {t("移除实例")}
                </button>
              </div>
            </section>
          )}
        </>
      )}
      {error && (
        <p className="core-error" role="alert">
          {error}
        </p>
      )}
    </>
  );
}

function LibraryReference({
  entry,
  source,
  references,
  save,
}: {
  entry: string;
  source: LibrarySource;
  references: DesignIndex["references"];
  save: SaveLibraryReference;
}) {
  const [busy, setBusy] = useState(false);
  const [confirmReview, setConfirmReview] = useState(false);
  const [error, setError] = useState("");
  const pinned = references.some(
    (item) => item.package === source.name && item.entry === entry && item.digest === source.digest,
  );
  const previous = references.find(
    (item) => item.package === source.name && item.digest !== source.digest,
  );
  if (!source.locked)
    return (
      <div className="core-hint">
        <p>{t("此部件包尚未按当前版本导入项目。请先在终端导入，再刷新部件库。")}</p>
        {source.cli_hint && <code>{source.cli_hint}</code>}
      </div>
    );
  return (
    <div>
      {pinned ? (
        <span className="core-design-context">{t("已引用到项目")}</span>
      ) : (
        <button
          type="button"
          className="core-design-source"
          disabled={busy}
          onClick={async () => {
            if (previous && !confirmReview) {
              setConfirmReview(true);
              return;
            }
            setBusy(true);
            setError("");
            try {
              await save(source, entry, previous?.digest);
              setConfirmReview(false);
            } catch (failure) {
              setError(String(failure));
            } finally {
              setBusy(false);
            }
          }}
        >
          {t(previous ? (confirmReview ? "确认引用版本" : "复核部件引用") : "引用到项目")}
        </button>
      )}
      {previous && confirmReview && (
        <p className="core-hint">
          {t("将部件引用更新到已导入的锁定版本，项目依赖保持不变。")} {previous.version} →{" "}
          {source.version}{" "}
          <button type="button" disabled={busy} onClick={() => setConfirmReview(false)}>
            {t("取消")}
          </button>
        </p>
      )}
      {error && (
        <p className="core-error" role="alert">
          {error}
        </p>
      )}
    </div>
  );
}
