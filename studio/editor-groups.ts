import type { TextFormat, TextFormatChange } from "./sdk";
import {
  formatDefaultPresentation,
  type FilePreviewKind,
  type SearchMatch,
} from "./workspace-model";
import type { PreviewViewport, SceneControlsPosition, SceneInspection } from "./preview-viewport";

export type EditorPresentation = "source" | "preview" | "markdown-editor";
export type SourceEditorStatus = {
  line: number;
  column: number;
  tabSize: number;
  insertSpaces: boolean;
  language: string;
  languageOverride: string;
  selected: number;
  selections: number;
  format?: TextFormat;
  formatEditable?: boolean;
};

export type SourceStatusAction =
  | { kind: "indent"; tabSize?: number; insertSpaces?: boolean }
  | { kind: "convertIndent"; insertSpaces: boolean }
  | { kind: "language"; language: string }
  | { kind: "format"; change: TextFormatChange };

export const sourceLanguages = {
  auto: "自动检测",
  plaintext: "纯文本",
  json: "JSON",
  html: "HTML",
  xml: "XML",
  markdown: "Markdown",
  ini: "INI",
  toml: "TOML",
  python: "Python",
  shell: "Shell",
  yaml: "YAML",
} as const;

export type EditorView = {
  path: string;
  pinned?: boolean;
  transient?: boolean;
  presentation?: EditorPresentation;
  location?: SearchMatch;
  viewport?: PreviewViewport;
  sceneInspection?: SceneInspection;
  sceneControlsPosition?: SceneControlsPosition;
};
export type EditorGroup = {
  id: string;
  views: EditorView[];
  activePath: string | null;
  locked?: boolean;
};

export function editorGroupForOpen(groups: EditorGroup[], focused: string, path?: string) {
  const current = groups.find((group) => group.id === focused) ?? groups[0];
  if (!current || !current.locked || current.views.some((view) => view.path === path))
    return current?.id;
  return (
    groups.find((group) => group.views.some((view) => view.path === path))?.id ??
    groups.find((group) => !group.locked)?.id
  );
}

export function toggleEditorGroupLock(groups: EditorGroup[], id: string) {
  return groups.map((group) => (group.id === id ? { ...group, locked: !group.locked } : group));
}
export type EditorGroupTab = {
  id: string;
  label: string;
  description?: string;
  icon?: string;
  dirty?: boolean;
  selected?: boolean;
  select: () => void;
  close: () => boolean | Promise<boolean>;
};

/** Wait for each editor's normal close workflow; cancellation leaves the rest open. */
export async function closeEditorsInOrder(tabs: readonly EditorGroupTab[]): Promise<boolean> {
  for (const tab of tabs) {
    if (!(await tab.close())) return false;
  }
  return true;
}
export function adjacentEditor<T>(tabs: readonly T[], index: number, forward: boolean) {
  if (tabs.length < 2) return undefined;
  if (index < 0) return forward ? tabs[0] : tabs.at(-1);
  return tabs[(index + (forward ? 1 : -1) + tabs.length) % tabs.length];
}

export const primaryEditorGroup = "primary";
export const secondaryEditorGroup = "secondary";
export const emptyEditorGroup = (id = primaryEditorGroup): EditorGroup => ({
  id,
  views: [],
  activePath: null,
});
export function openEditorView(
  groups: EditorGroup[],
  groupId: string,
  path: string | null,
  patch: Partial<Omit<EditorView, "path">> = {},
): EditorGroup[] {
  const existing = groups.some((group) => group.id === groupId)
    ? groups
    : [...groups, emptyEditorGroup(groupId)];
  return existing.map((group) => {
    if (group.id !== groupId) return group;
    return {
      ...group,
      activePath: path,
      views:
        path === null
          ? group.views
          : group.views.some((view) => view.path === path)
            ? group.views.map((view) => (view.path === path ? { ...view, ...patch } : view))
            : [...group.views, { path, ...patch }],
    };
  });
}
export function updateEditorView(
  groups: EditorGroup[],
  groupId: string,
  path: string,
  patch: Partial<Omit<EditorView, "path">>,
): EditorGroup[] {
  return groups.map((group) =>
    group.id === groupId
      ? {
          ...group,
          views: group.views.map((view) => (view.path === path ? { ...view, ...patch } : view)),
        }
      : group,
  );
}
export function closeEditorView(
  groups: EditorGroup[],
  groupId: string,
  path: string,
  keepGroup = false,
): EditorGroup[] {
  const target = groups.find((group) => group.id === groupId);
  if (!target?.views.some((view) => view.path === path)) return groups;
  return groups
    .map((group) => {
      if (group.id !== groupId) return group;
      const index = group.views.findIndex((view) => view.path === path);
      const views = group.views.filter((view) => view.path !== path);
      return {
        ...group,
        views,
        activePath:
          group.activePath === path
            ? ((views[index] ?? views[index - 1])?.path ?? null)
            : group.activePath,
      };
    })
    .filter(
      (group) =>
        keepGroup ||
        group.id !== groupId ||
        group.id === primaryEditorGroup ||
        group.locked ||
        group.views.length > 0,
    );
}
export function removeEditorDocument(groups: EditorGroup[], path: string): EditorGroup[] {
  return groups.reduce((next, group) => closeEditorView(next, group.id, path), groups);
}
export function editorViewCount(groups: EditorGroup[], path: string): number {
  return groups.reduce(
    (count, group) => count + Number(group.views.some((view) => view.path === path)),
    0,
  );
}

export function renameEditorDocument(
  groups: EditorGroup[],
  previousPath: string,
  nextPath: string,
): EditorGroup[] {
  return groups.map((group) => ({
    ...group,
    activePath: group.activePath === previousPath ? nextPath : group.activePath,
    views: group.views.map((view) =>
      view.path === previousPath ? { ...view, path: nextPath, location: undefined } : view,
    ),
  }));
}

export function resolvedEditorPresentation(
  kind: FilePreviewKind | undefined,
  requested?: EditorPresentation,
): EditorPresentation {
  if (!kind || (requested === "markdown-editor" && kind !== "markdown")) return "source";
  return requested ?? formatDefaultPresentation(kind);
}

/** Capture the preference once. Reopening an existing view retains its explicit opener. */
export function initializeEditorView(
  groups: EditorGroup[],
  groupId: string,
  path: string,
  presentation: EditorPresentation,
): EditorGroup[] {
  return groups.map((group) =>
    group.id === groupId
      ? {
          ...group,
          views: group.views.map((view) =>
            view.path === path && !view.presentation ? { ...view, presentation } : view,
          ),
        }
      : group,
  );
}

export function orderedEditorViews(views: EditorView[]): EditorView[] {
  return [...views.filter((view) => view.pinned), ...views.filter((view) => !view.pinned)];
}

export function moveEditorView(
  groups: EditorGroup[],
  fromGroupId: string,
  path: string,
  toGroupId: string,
  targetPath?: string,
): EditorGroup[] {
  const source = groups.find((group) => group.id === fromGroupId);
  const moving = source?.views.find((view) => view.path === path);
  if (!moving) return groups;
  if (fromGroupId === toGroupId) {
    if (!targetPath || targetPath === path) return groups;
    return groups.map((group) => {
      if (group.id !== fromGroupId) return group;
      const ordered = orderedEditorViews(group.views);
      const without = ordered.filter((view) => view.path !== path);
      const targetIndex = without.findIndex((view) => view.path === targetPath);
      if (targetIndex < 0) return group;
      const next = [...without];
      next.splice(targetIndex, 0, moving);
      return { ...group, views: next };
    });
  }
  const inserted = groups.map((group) => {
    if (group.id !== toGroupId) return group;
    const without = orderedEditorViews(group.views).filter((view) => view.path !== path);
    const existing = group.views.find((view) => view.path === path);
    const entry = existing ?? { ...moving, transient: false };
    const targetIndex = targetPath ? without.findIndex((view) => view.path === targetPath) : -1;
    const next = [...without];
    if (targetIndex >= 0) next.splice(targetIndex, 0, entry);
    else next.push(entry);
    return { ...group, views: next, activePath: path };
  });
  return closeEditorView(inserted, fromGroupId, path);
}

export function replaceablePreview(
  group: EditorGroup | undefined,
  path: string,
  isSaved: (path: string) => boolean,
) {
  if (!group || group.views.some((view) => view.path === path)) return undefined;
  return group.views.find((view) => view.transient && view.path !== path && isSaved(view.path));
}
