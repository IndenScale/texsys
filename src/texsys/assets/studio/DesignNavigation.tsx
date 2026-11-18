import React, { useEffect, useMemo, useState } from "react";
import { ExplorerTree } from "./ExplorerTree";
import { writeAgentContextDrag, type AgentContextReference } from "./agent-context";
import {
  CatalogControls,
  CatalogGroups,
  groupByTag,
  matchesCatalog,
  tagFields,
  tagGroupings,
  type CatalogGroup,
  type CatalogRow,
  type CatalogTags,
} from "./CatalogBrowser";
import { localizeError, t } from "./i18n";
import { LAYOUT_OCCURRENCE_DRAG } from "./layout-model";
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
export type Definition = {
  name: string;
  file: string;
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
export type DesignView = "model";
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

type DesignCatalogRow = CatalogRow & {
  selection: DesignSelection;
  groupId: string;
  groupLabel: string;
  tags: CatalogTags;
  searchFields: string[];
};

function libraryCatalog(index: DesignIndex, byTag: boolean): DesignCatalogRow[] {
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
    const scope = [origin, ...owners].join(" / ");
    const type = t(libraryLabels[item.kind]);
    const displayName = definition.module_package?.name ?? definition.name;
    const identifier = displayName !== definition.name ? definition.name : undefined;
    return {
      id: item.definition,
      name: displayName,
      detail: byTag ? [identifier, scope].filter(Boolean).join(" · ") : identifier,
      icon: item.kind === "modules" ? "module" : "cube",
      selection: { definition: item.definition },
      groupId: (item.owner ?? item.source ?? "project") + ":" + item.kind,
      groupLabel: scope + " · " + type,
      tags: item.tags,
      searchFields: [
        definition.name,
        definition.module_package?.name ?? "",
        definition.file,
        scope,
        type,
        definition.model?.manufacturer ?? "",
      ],
    };
  });
}

function instanceCatalog(index: DesignIndex, byTag: boolean): DesignCatalogRow[] {
  if (!index.root) return [];
  const rootName = index.definitions[index.root].name;
  const rows: DesignCatalogRow[] = [];
  const ancestors = new Set<string>();
  function visit(key: string, parent: string[]) {
    if (ancestors.has(key)) return;
    ancestors.add(key);
    const parentPath = [rootName, ...parent].join(".");
    for (const item of index.definitions[key].instances) {
      const occurrence = [...parent, item.name];
      const path = parentPath + "." + item.name;
      const definition = item.definition ? index.definitions[item.definition] : undefined;
      const typeLabel = definition?.module_package?.name ?? definition?.name ?? item.type;
      rows.push({
        id: path,
        name: item.name,
        detail: byTag ? `${parentPath} · ${typeLabel}` : typeLabel,
        icon: definition?.instances.length ? "system" : "cube",
        selection: { occurrence },
        groupId: parentPath,
        groupLabel: parentPath,
        tags: index.instance_tags?.[path] ?? {},
        searchFields: [
          path,
          item.type,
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

function catalogResults(rows: DesignCatalogRow[], query: string, grouping: string) {
  const matching = rows.filter((row) =>
    matchesCatalog(query, row.name, ...row.searchFields, ...tagFields(row.tags)),
  );
  if (grouping.startsWith("tag:"))
    return groupByTag(matching, grouping.slice(4), (row) => row.tags);
  const groups = new Map<string, CatalogGroup<DesignCatalogRow>>();
  for (const row of matching) {
    const group = groups.get(row.groupId) ?? { id: row.groupId, label: row.groupLabel, items: [] };
    group.items.push(row);
    groups.set(row.groupId, group);
  }
  return [...groups.values()];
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
  const [expanded, setExpanded] = useState(
    () => new Set(["library", "library/types", "library/types/modules", "root"]),
  );
  const [selected, select] = useState("");
  const [query, setQuery] = useState("");
  const [grouping, setGrouping] = useState("default");
  const libraryMode = mode === "library";
  const groupings = [
    { id: "default", label: t(libraryMode ? "库来源" : "项目层级") },
    ...(libraryMode
      ? tagGroupings(
          index.library.map((item) => item.tags),
          ["discipline", "family"],
        )
      : tagGroupings(Object.values(index.instance_tags ?? {}), ["floor", "discipline", "lot"])),
  ];
  const activeGrouping = groupings.some((item) => item.id === grouping) ? grouping : "default";
  const byTag = activeGrouping.startsWith("tag:");
  const showResults = query.trim() !== "" || activeGrouping !== "default";
  const rows = useMemo(
    () =>
      showResults
        ? libraryMode
          ? libraryCatalog(index, byTag)
          : instanceCatalog(index, byTag)
        : [],
    [showResults, libraryMode, index, byTag],
  );
  const groups = catalogResults(rows, query, activeGrouping);
  const tagErrors = index.tag_errors.filter((error) =>
    error.startsWith(libraryMode ? "studio.library_tags" : "studio.instance_tags"),
  );
  const entries: TreeEntry[] = [];
  const destinations = new Map<string, { selection: DesignSelection; view?: DesignView }>();
  const dragPayloads = new Map<string, { occurrence?: string[]; file?: string }>();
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
  function appendLibrary(owner: string | null, path: string, source?: string, models = false) {
    const kinds = models ? (["models"] as const) : (["cells", "devices", "modules"] as const);
    for (const kind of kinds) {
      const items = index.library.filter(
        (item) => item.owner === owner && item.kind === kind && item.source === source,
      );
      if (!items.length) continue;
      append(path + "/" + kind, t(libraryLabels[kind]), "folder", () => {
        for (const item of items) {
          const definition = index.definitions[item.definition];
          const child = path + "/" + kind + "/" + encodeURIComponent(item.definition);
          const selection = { definition: item.definition };
          const label = definition.module_package?.name ?? definition.name;
          const detail = label !== definition.name ? definition.name : undefined;
          if (isProjectFile(item.definition, definition.file)) {
            dragPayloads.set(child, { file: definition.file });
          }
          if (kind === "modules") {
            const hasPrivateLibrary = index.library.some(
              (member) => member.owner === item.definition,
            );
            append(
              child,
              label,
              "module",
              hasPrivateLibrary
                ? () => {
                    append(child + "/library", t("模块部件库"), "folder", () =>
                      appendLibrary(item.definition, child + "/library", source),
                    );
                  }
                : undefined,
              { selection, view: "model" },
              detail,
            );
          } else {
            append(child, label, "cube", undefined, { selection }, detail);
          }
        }
      });
    }
  }
  function appendSource(path: string, name: string, icon: string, source?: string) {
    const items = index.library.filter((item) => item.owner === null && item.source === source);
    append(path, name, icon, () => {
      if (items.some((item) => item.kind !== "models")) {
        append(path + "/types", t("类型"), "folder", () =>
          appendLibrary(null, path + "/types", source),
        );
      }
      if (items.some((item) => item.kind === "models")) {
        appendLibrary(null, path, source, true);
      }
    });
  }
  function appendInstance(
    path: string,
    occurrence: string[],
    name: string,
    key: string | null,
    ancestors: Set<string>,
    detail?: string,
    parentKey?: string | null,
  ) {
    const selection = { occurrence };
    if (occurrence.length > 0) {
      const parentDef = parentKey ? index.definitions[parentKey] : undefined;
      const parentFile =
        parentKey && parentDef && isProjectFile(parentKey, parentDef.file)
          ? parentDef.file
          : undefined;
      dragPayloads.set(path, { occurrence, file: parentFile });
    }
    const children = key ? (index.definitions[key]?.instances ?? []) : [];
    if (!key || ancestors.has(key) || !children.length) {
      append(path, name, "cube", undefined, { selection }, detail);
      return;
    }
    const next = new Set([...ancestors, key]);
    append(
      path,
      name,
      "system",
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
            key,
          );
        }
      },
      { selection, view: "model" },
      detail,
    );
  }

  if (mode === "library" && !showResults) {
    if (index.library.some((item) => !item.source && item.owner === null)) {
      appendSource("library", t("项目部件库"), "folder");
    }
    for (const source of index.sources) {
      const path = "library-" + source.id;
      appendSource(path, sourceLabel(source), "library", source.id);
    }
  }
  if (mode === "instances" && !showResults && index.root) {
    appendInstance("root", [], index.definitions[index.root].name, index.root, new Set());
  }
  return (
    <>
      <CatalogControls
        searchLabel={t(libraryMode ? "搜索部件库" : "搜索项目实例")}
        query={query}
        setQuery={setQuery}
        grouping={activeGrouping}
        groupings={groupings}
        setGrouping={setGrouping}
        onEditTags={editTags}
      />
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
        <p
          className="core-hint"
          title={index.diagnostics.map((item) => item.file + " · " + item.message).join("\n")}
        >
          {t("部分 SDL 定义无法读取或引用。")}
        </p>
      )}
      {showResults ? (
        groups.length ? (
          <CatalogGroups
            key={activeGrouping + ":" + query.trim()}
            label={t(libraryMode ? "部件库搜索结果" : "实例搜索结果")}
            groups={groups}
            open={(row) => open(row.selection, "model")}
          />
        ) : (
          <p className="core-hint">
            {t(libraryMode ? "没有匹配的部件定义。" : "没有匹配的项目实例。")}
          </p>
        )
      ) : entries.length ? (
        <ExplorerTree
          label={t(mode === "library" ? "部件库" : "项目实例")}
          entries={entries}
          expanded={expanded}
          selected={selected}
          select={select}
          isDraggable={(path) => dragPayloads.has(path)}
          onDragEntry={(path, transfer) => {
            const payload = dragPayloads.get(path);
            if (!payload) return;
            if (payload.occurrence)
              transfer.setData(LAYOUT_OCCURRENCE_DRAG, payload.occurrence.join("."));
            if (payload.file) writeAgentContextDrag(transfer, { kind: "file", path: payload.file });
          }}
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
      )}
    </>
  );
}

export function DesignDocument({
  index,
  selection,
  openFile,
  referenceEntry,
  openDesign,
  editDesign,
  addAgentContext,
}: {
  index: DesignIndex;
  selection: DesignSelection;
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
  const parentDef =
    occurrence && occurrence.length > 0
      ? occurrence.length === 1
        ? index.root
          ? index.definitions[index.root]
          : undefined
        : resolveDesign(index, { occurrence: occurrence.slice(0, -1) })?.definition
      : undefined;
  const parentFile =
    parentDef?.file && !parentDef.file.startsWith("@") ? parentDef.file : undefined;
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
            <Icon name="cube" size={28} />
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
          <p>
            {t("族")} · {model.family}
          </p>
          <p>
            {t("厂家")} · {model.manufacturer}
          </p>
          {model.reference && (
            <p>
              {t("资料来源")} · {model.reference}
            </p>
          )}
          {Object.entries(model.specifications ?? {}).map(([name, value]) => (
            <p key={name}>
              {name} · {String(value)}
            </p>
          ))}
        </div>
      </section>
    );
  }
  const label = t(isModule ? "模块概览" : occurrence ? "实例概览" : "定义概览");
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
  const rootDef = index.root ? index.definitions[index.root] : undefined;
  const rootFile = rootDef && !rootDef.file.startsWith("@") ? rootDef.file : undefined;
  const sourcePrefix =
    rootFile && rootFile.includes("/") ? rootFile.slice(0, rootFile.indexOf("/") + 1) : "";
  const rootSource =
    rootFile && sourcePrefix && rootFile.startsWith(sourcePrefix)
      ? rootFile.slice(sourcePrefix.length)
      : rootFile;
  const canEdit = Boolean(editDesign && rootDef && rootSource && !lockedOut);

  return (
    <section className="core-design-document" aria-label={heading}>
      <header className="core-design-header">
        <div className="core-design-identity">
          <Icon name={isModule ? "module" : "system"} size={28} />
          <div>
            <div className="core-design-context">
              {label}
              {definition.module_package?.version &&
                " · " + t("模块版本 {0}", { 0: definition.module_package.version })}
              {source && " · " + sourceLabel(source) + " · " + t("只读")}
            </div>
            <h1 title={heading}>{heading}</h1>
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
        {(definition.module_package || definition.envelope_m) && (
          <>
            <h3>{t("工程资料")}</h3>
            {definition.envelope_m && (
              <p>
                {t("设备包络 {0} × {1} × {2} m", {
                  0: definition.envelope_m[0],
                  1: definition.envelope_m[1],
                  2: definition.envelope_m[2],
                })}
              </p>
            )}
            {moduleAssets.length > 0 && (
              <ul>
                {moduleAssets.map(([assetId, asset]) => {
                  const assetFile = localAssetRoot ? `${localAssetRoot}/${asset.path}` : asset.path;
                  return (
                    <li key={assetId}>
                      <span>
                        {assetId} · {asset.kind} · {asset.fidelity} · {asset.source}
                      </span>
                      {!lockedOut && localAssetRoot && (
                        <>
                          {" "}
                          <button
                            type="button"
                            className="core-design-link"
                            onClick={() => openFile(assetFile)}
                          >
                            {t("打开 {0}", { 0: asset.path })}
                          </button>
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}
        <dl className="core-design-summary">
          <div>
            <dt>{t("子实例")}</dt>
            <dd>{definition.instances.length}</dd>
          </div>
          <div>
            <dt>{t("端口")}</dt>
            <dd>{ports.length}</dd>
          </div>
          <div>
            <dt>{t("连接")}</dt>
            <dd>{definition.connections.length}</dd>
          </div>
        </dl>
        <h3>{t("端口")}</h3>
        {ports.length ? (
          <ul>
            {ports.map(([name, port]) => (
              <li key={name}>
                {name} · {port.kind} · {port.direction}
              </li>
            ))}
          </ul>
        ) : (
          <p>{t("未声明端口。")}</p>
        )}
        <h3>{t("参数")}</h3>
        {bindings.length ? (
          <ul>
            {bindings.map(([name, binding]) => {
              const overridden = Boolean(
                occurrence &&
                scope.instance?.parameters &&
                Object.hasOwn(scope.instance.parameters, name),
              );
              return (
                <li key={name} title={binding.source}>
                  {name} · {binding.value ?? t("待定")} {binding.unit} · {t(binding.state)}
                  {occurrence && (
                    <span className="core-design-badge">{t(overridden ? "项目覆盖" : "默认")}</span>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p>{t("未声明参数。")}</p>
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
        {canEdit && editDesign && rootDef && rootFile && rootSource && (
          <DesignEditSections
            key={designDocumentKey(selection)}
            index={index}
            definitionKey={scope.key}
            definition={definition}
            occurrence={occurrence}
            rootDef={rootDef}
            rootFile={rootFile}
            rootSource={rootSource}
            sourcePrefix={sourcePrefix}
            openFile={openFile}
            openDesign={openDesign}
            editDesign={editDesign}
          />
        )}
      </div>
    </section>
  );
}

function DesignEditSections({
  index,
  definitionKey,
  definition,
  occurrence,
  rootDef,
  rootFile,
  rootSource,
  sourcePrefix,
  openFile,
  openDesign,
  editDesign,
}: {
  index: DesignIndex;
  definitionKey: string;
  definition: Definition;
  occurrence: string[] | undefined;
  rootDef: Definition;
  rootFile: string;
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

  const showInstantiate = !occurrence && definitionKey !== index.root && !definition.model;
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
        <section className="core-design-section">
          <h3>{t("在项目实例化")}</h3>
          <form
            className="core-design-inline-form"
            onSubmit={(event) => {
              event.preventDefault();
              const id = instanceId.trim();
              if (!id || busy) return;
              const defFile = definitionKey.split("#")[0];
              if (defFile === rootFile) {
                void runEdit(
                  {
                    source: rootSource,
                    operations: [{ op: "add-instance", id, component: definition.name }],
                  },
                  () => openDesign?.({ occurrence: [id] }, "model"),
                );
              } else {
                const importPath = defFile.startsWith("@")
                  ? defFile
                  : defFile.startsWith(sourcePrefix)
                    ? defFile.slice(sourcePrefix.length)
                    : defFile;
                void runEdit(
                  {
                    source: rootSource,
                    operations: [],
                    importTarget: { alias: definition.name, path: importPath, instanceId: id },
                  },
                  () => openDesign?.({ occurrence: [id] }, "model"),
                );
              }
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
