import type { DesignEditRequest, DesignIndex } from "./DesignNavigation";

export function designSourcePrefix(index: DesignIndex) {
  const rootFile = index.root ? index.definitions[index.root]?.file : undefined;
  const directory =
    index.source_directory ?? (rootFile?.includes("/") ? rootFile.split("/")[0] : "");
  return directory && directory !== "." ? directory + "/" : "";
}

function sourceRelative(path: string, prefix: string) {
  return (prefix && path.startsWith(prefix) ? path.slice(prefix.length) : path).replace(
    /^\.\//,
    "",
  );
}

export function canInstantiateTemplate(index: DesignIndex, key: string, parentKey: string) {
  const definition = index.definitions[key];
  const parent = index.definitions[parentKey];
  if (
    !parent ||
    !definition ||
    definition.model ||
    key === parentKey ||
    parentKey.startsWith("@") ||
    parentKey.startsWith("external:") ||
    key.startsWith("external:")
  )
    return false;
  if (key.split("#")[0] === parentKey.split("#")[0]) return true;
  const item = index.library.find((row) => row.definition === key);
  if (!item || item.kind === "models") return false;
  if (item.source && !index.sources.some((source) => source.id === item.source && source.locked))
    return false;
  if (!item.owner) return true;
  const owner = index.library.find((row) => row.definition === item.owner);
  return (
    item.owner === parentKey || Boolean(owner?.folder && parent.file.startsWith(owner.folder + "/"))
  );
}

export function instantiateTemplateRequest(
  index: DesignIndex,
  key: string,
  parentKey: string,
  id: string,
): DesignEditRequest {
  const definition = index.definitions[key];
  const parentFile = parentKey.split("#")[0];
  const file = key.split("#")[0];
  const prefix = designSourcePrefix(index);
  const source = sourceRelative(parentFile, prefix);
  if (file === parentFile) {
    return { source, operations: [{ op: "add-instance", id, component: definition.name }] };
  }
  return {
    source,
    operations: [],
    importTarget: { alias: definition.name, path: sourceRelative(file, prefix), instanceId: id },
  };
}
