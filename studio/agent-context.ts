export type SourceRange = {
  startLine: number;
  startColumn: number;
  endLine: number;
  endColumn: number;
};

export type AgentContextReference =
  | { kind: "file"; path: string }
  | { kind: "directory"; path: string; label: string }
  | { kind: "selection"; path: string; text: string; range?: SourceRange };

export const MAX_AGENT_CONTEXT = 16;
export const MAX_AGENT_SELECTION_BYTES = 16 * 1024;
export const AGENT_CONTEXT_DRAG_TYPE = "application/x-texsys-agent-context";
export const AGENT_CONTEXT_ADD = "add-reference";

const editorSelectionActions = new WeakMap<Element, () => boolean>();

export function registerAgentSelectionAction(editor: Element, addSelection: () => boolean) {
  editorSelectionActions.set(editor, addSelection);
  return () => {
    editorSelectionActions.delete(editor);
  };
}

export function addAgentSelectionAt(target: Element | null) {
  for (let element = target; element; element = element.parentElement) {
    const addSelection = editorSelectionActions.get(element);
    if (addSelection) return addSelection();
  }
  return false;
}

export function agentContextReference(value: unknown): AgentContextReference | undefined {
  // Historic messages and existing API callers represent files by path alone.
  if (typeof value === "string" && value) return { kind: "file", path: value };
  if (!value || typeof value !== "object") return;
  const item = value as Partial<AgentContextReference>;
  if (typeof item.path !== "string" || !item.path || item.path.includes("\0")) return;
  switch (item.kind) {
    case "file":
      return { kind: "file", path: item.path };
    case "directory":
      if (typeof item.label === "string" && item.label)
        return { kind: "directory", path: item.path, label: item.label };
      return;
    case "selection": {
      if (typeof item.text !== "string" || !item.text) return;
      const range = item.range;
      if (range !== undefined) {
        if (!range || typeof range !== "object") return;
        const { startLine, startColumn, endLine, endColumn } = range;
        if (
          ![startLine, startColumn, endLine, endColumn].every(
            (value) => Number.isSafeInteger(value) && value >= 1,
          ) ||
          endLine < startLine ||
          (endLine === startLine && endColumn <= startColumn)
        )
          return;
      }
      return { kind: "selection", path: item.path, text: item.text, range };
    }
  }
}

export function writeAgentContextDrag(transfer: DataTransfer, reference: AgentContextReference) {
  transfer.setData(AGENT_CONTEXT_DRAG_TYPE, JSON.stringify(reference));
  transfer.effectAllowed = "copy";
}

export function readAgentContextDrag(transfer: DataTransfer) {
  try {
    return agentContextReference(JSON.parse(transfer.getData(AGENT_CONTEXT_DRAG_TYPE)));
  } catch {
    return undefined;
  }
}

export function contextReferenceKey(reference: AgentContextReference) {
  if (reference.kind !== "selection") return JSON.stringify([reference.kind, reference.path]);
  const { range, path, text } = reference;
  return JSON.stringify([
    reference.kind,
    path,
    range?.startLine,
    range?.startColumn,
    range?.endLine,
    range?.endColumn,
    text,
  ]);
}

export function mergeContextReferences(
  current: AgentContextReference[],
  added: AgentContextReference[],
) {
  const seen = new Set(current.map(contextReferenceKey));
  return [
    ...current,
    ...added.filter((item) => {
      const key = contextReferenceKey(item);
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    }),
  ].slice(0, MAX_AGENT_CONTEXT);
}
