export type DesignIndexPayload = {
  definitions?: Record<
    string,
    {
      name?: string;
      file?: string;
      component?: string;
      instances?: Array<{ name?: string; component?: string; definition?: string }>;
      model?: { family?: string; manufacturer?: string; model?: string };
    }
  >;
  library?: Array<{
    definition?: string;
    kind?: string;
    owner?: string | null;
    label?: string;
  }>;
  instances?: Array<{
    path?: string;
    name?: string;
    component?: string;
    definition?: string;
    file?: string;
    children?: unknown[];
  }>;
  layouts?: Array<{ path?: string; component?: string }>;
};

export type DesignTreeNode = {
  id: string;
  label: string;
  description?: string;
  file?: string;
  symbol?: string;
  children: DesignTreeNode[];
};

export function buildLibraryTree(index: DesignIndexPayload): DesignTreeNode[] {
  const defs = index.definitions ?? {};
  const entries = index.library ?? [];
  const groups = new Map<string, DesignTreeNode[]>();

  for (const entry of entries) {
    const defId = entry.definition ?? "";
    const def = defs[defId];
    const groupKey = entry.owner || entry.kind || "Project Library";
    const label = entry.label || def?.name || defId.split("#").pop() || defId;
    const file = def?.file || (defId.includes("#") ? defId.split("#")[0] : undefined);
    const symbol = defId.includes("#") ? defId.split("#").pop() : label;
    const list = groups.get(groupKey) ?? [];
    list.push({
      id: `lib:${groupKey}:${defId || label}`,
      label,
      description: def?.model?.manufacturer || file,
      file,
      symbol,
      children: [],
    });
    groups.set(groupKey, list);
  }

  // Fall back to direct definitions if library array is empty
  if (groups.size === 0) {
    const items: DesignTreeNode[] = [];
    for (const [defId, def] of Object.entries(defs)) {
      const label = def.name || defId.split("#").pop() || defId;
      const file = def.file || (defId.includes("#") ? defId.split("#")[0] : undefined);
      items.push({
        id: `def:${defId}`,
        label,
        description: file,
        file,
        symbol: label,
        children: [],
      });
    }
    return items.sort((a, b) => a.label.localeCompare(b.label));
  }

  return [...groups.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([groupName, children]) => ({
      id: `lib-group:${groupName}`,
      label: groupName,
      description: `${children.length}`,
      children: children.sort((a, b) => a.label.localeCompare(b.label)),
    }));
}

function mapInstanceNode(
  raw: Record<string, unknown>,
  defs: DesignIndexPayload["definitions"],
): DesignTreeNode {
  const pathStr = String(raw.path ?? raw.name ?? "instance");
  const name = String(raw.name ?? pathStr.split(".").pop() ?? pathStr);
  const component = typeof raw.component === "string" ? raw.component : undefined;
  const defId = typeof raw.definition === "string" ? raw.definition : undefined;
  const def = defId ? defs?.[defId] : undefined;
  const file = typeof raw.file === "string" ? raw.file : def?.file;
  const rawChildren = Array.isArray(raw.children) ? raw.children : [];
  return {
    id: `inst:${pathStr}`,
    label: name,
    description: component,
    file,
    symbol: name,
    children: rawChildren
      .filter((c): c is Record<string, unknown> => Boolean(c) && typeof c === "object")
      .map((c) => mapInstanceNode(c, defs)),
  };
}

export function buildInstancesTree(index: DesignIndexPayload): DesignTreeNode[] {
  const defs = index.definitions ?? {};
  if (Array.isArray(index.instances) && index.instances.length > 0) {
    return index.instances
      .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object")
      .map((item) => mapInstanceNode(item, defs));
  }
  // Fallback: derive hierarchy from definitions that have instances
  const roots: DesignTreeNode[] = [];
  for (const [defId, def] of Object.entries(defs)) {
    const insts = def.instances ?? [];
    if (!insts.length) continue;
    roots.push({
      id: `inst-root:${defId}`,
      label: def.name || defId.split("#").pop() || defId,
      description: def.file,
      file: def.file,
      symbol: def.name,
      children: insts.map((inst, idx) => ({
        id: `inst:${defId}:${inst.name ?? idx}`,
        label: inst.name ?? `instance-${idx}`,
        description: inst.component,
        file: def.file,
        symbol: inst.name,
        children: [],
      })),
    });
  }
  return roots;
}
