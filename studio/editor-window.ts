import { useEffect } from "react";
import { flushSync } from "react-dom";
import { t } from "./i18n";
import { getStudioHost } from "./studio-host";
import type { WorkspaceKind } from "./workspace-host";

export function openEditorWindow<T>(
  workspace: WorkspaceKind,
  value: T,
  received: (() => void) | undefined,
  notify: (message: string, error?: boolean) => void,
) {
  void getStudioHost()
    .workspace.sendEditor(workspace, value)
    .then(received, (error: unknown) => {
      notify(t(error instanceof Error ? error.message : String(error)), true);
    });
}

export function useIncomingEditor<T>(receive: (value: T) => void) {
  useEffect(
    () => getStudioHost().workspace.receiveEditor((value) => flushSync(() => receive(value as T))),
    [],
  );
}
