import { useEffect, useSyncExternalStore } from "react";
import { t } from "../../../../../src/texsys/assets/studio/i18n";
import type { FilePreview, StudioActivityProps } from "../../../../../src/texsys/assets/studio/sdk";
import {
  defaults,
  inputsEqual,
  numericLimits,
  type NumericKey,
  plan,
  readSource,
  sourcePath,
  validInputs,
  writeSource,
  type Inputs,
  type Plan,
} from "./planner";

export type ActivityProps = StudioActivityProps;
export type Tab = "racks" | "scene" | "cables" | "checks";
type Session = {
  inputs: Inputs;
  invalidFields: Partial<Record<NumericKey, string>>;
  result: Plan;
  tab: Tab;
  status: "initial" | "loading" | "ready" | "saving" | "failed";
  error: string;
  errorDetail?: string;
  version?: string;
  saved?: string;
  dirty: boolean;
  conflict: boolean;
  readFailed: boolean;
  canUndo: boolean;
  canRedo: boolean;
  editEpoch: number;
};
type Draft = { inputs: Inputs; version?: string };
const MAX_HISTORY = 50;
const storageKey = (path: string) => "texsys.rack-planner.draft.v1:" + path;
function readDraft(key: string): Draft | undefined {
  try {
    const v = JSON.parse(localStorage.getItem(key) ?? "null");
    if (v && validInputs(v.inputs) && (v.version === undefined || typeof v.version === "string"))
      return v;
  } catch {
    /* Draft recovery is optional on hosts with restricted storage. */
  }
}
function missingFile(error: unknown) {
  const e = error as { status?: number; code?: string; message?: string } | null;
  return e?.status === 404 || e?.code === "ENOENT" || /\bENOENT\b/.test(e?.message ?? "");
}
export function createSession(projectPath: string) {
  const key = storageKey(projectPath);
  let past: Inputs[] = [];
  let future: Inputs[] = [];
  let state: Session = {
    inputs: defaults,
    invalidFields: {},
    result: plan(defaults),
    tab: "racks",
    status: "initial",
    error: "",
    dirty: false,
    conflict: false,
    readFailed: false,
    canUndo: false,
    canRedo: false,
    editEpoch: 0,
  };
  const listeners = new Set<() => void>();
  let surfaces = 0;
  function update(patch: Partial<Session>) {
    state = {
      ...state,
      ...patch,
      canUndo: past.length > 0,
      canRedo: future.length > 0,
    };
    for (const cb of listeners) cb();
  }
  function stash() {
    try {
      if (state.dirty)
        localStorage.setItem(key, JSON.stringify({ inputs: state.inputs, version: state.version }));
      else localStorage.removeItem(key);
    } catch {
      /* In-memory drafts remain available when storage is full. */
    }
  }
  function applyInputs(inputs: Inputs, invalidFields: Session["invalidFields"]) {
    const baseline = state.saved ?? writeSource(defaults);
    update({
      inputs,
      invalidFields,
      result: plan(inputs),
      dirty: state.conflict || writeSource(inputs) !== baseline,
      ...(state.conflict || state.readFailed ? {} : { error: "", errorDetail: undefined }),
      editEpoch: state.editEpoch + 1,
    });
    stash();
  }
  function edit(inputs: Inputs, invalidFields = state.invalidFields) {
    if (state.status !== "ready") return;
    if (!inputsEqual(inputs, state.inputs)) {
      past = [...past.slice(-(MAX_HISTORY - 1)), state.inputs];
      future = [];
    } else if (invalidFields === state.invalidFields) {
      return;
    }
    applyInputs(inputs, invalidFields);
  }
  function undo() {
    if (state.status !== "ready" || !past.length) return;
    const previous = past[past.length - 1];
    past = past.slice(0, -1);
    future = [state.inputs, ...future.slice(0, MAX_HISTORY - 1)];
    applyInputs(previous, {});
  }
  function redo() {
    if (state.status !== "ready" || !future.length) return;
    const [next, ...rest] = future;
    past = [...past.slice(-(MAX_HISTORY - 1)), state.inputs];
    future = rest;
    applyInputs(next, {});
  }
  function clearInvalidFields() {
    if (!Object.keys(state.invalidFields).length) return;
    update({ invalidFields: {} });
  }
  function dismissError() {
    if (!state.error || state.conflict || state.readFailed) return;
    update({ error: "", errorDetail: undefined });
  }
  function revertToSaved() {
    if (state.status !== "ready" || !state.saved || state.conflict) return;
    edit(readSource(state.saved), {});
  }
  function resetDefaults() {
    if (state.status !== "ready") return;
    edit(defaults, {});
  }
  function changeNumber(field: NumericKey, raw: string) {
    if (state.status !== "ready") return;
    const [min, max] = numericLimits[field];
    const value = Number(raw);
    if (raw.trim() === "" || !Number.isInteger(value) || value < min || value > max) {
      update({ invalidFields: { ...state.invalidFields, [field]: raw } });
      return;
    }
    const remaining = { ...state.invalidFields };
    delete remaining[field];
    edit({ ...state.inputs, [field]: value }, remaining);
  }
  async function load(api: ActivityProps["api"], discard = false) {
    if (state.status === "loading" || state.status === "saving") return;
    const previous = state.status;
    // Retain even a draft the user asked to discard until the replacement can actually be read.
    const local = state.dirty ? { inputs: state.inputs, version: state.version } : readDraft(key);
    const draft = discard ? undefined : local;
    let observedVersion: string | undefined;
    let observed = false;
    update({ status: "loading", error: "", errorDetail: undefined });
    try {
      let file: FilePreview | undefined;
      try {
        file = await api<FilePreview>("/api/file?path=" + sourcePath);
      } catch (error) {
        if (!missingFile(error)) throw error;
      }
      observed = !file || typeof file.version === "string";
      observedVersion = file?.version;
      if (file && (!file.previewable || !file.version)) throw new Error("invalid-rack-source");
      const diskInputs = file ? readSource(file.content ?? "") : defaults;
      const inputs = draft?.inputs ?? diskInputs;
      const saved = file ? writeSource(diskInputs) : undefined;
      const dirty = !!draft && writeSource(inputs) !== (saved ?? writeSource(defaults));
      const conflict = dirty && draft?.version !== file?.version;
      if (discard || !draft) {
        past = [];
        future = [];
      }
      update({
        inputs,
        invalidFields: discard ? {} : state.invalidFields,
        result: plan(inputs),
        status: "ready",
        version: conflict ? draft?.version : file?.version,
        saved,
        dirty,
        conflict,
        readFailed: false,
        error: conflict ? "rack-source-conflict" : "",
        editEpoch: inputsEqual(inputs, state.inputs) ? state.editEpoch : state.editEpoch + 1,
      });
      if (discard || draft) stash();
    } catch (error) {
      const errorDetail =
        error instanceof Error && typeof error.cause === "string" ? error.cause : undefined;
      const message = error instanceof SyntaxError ? "invalid-rack-source" : errorMessage(error);
      if (local)
        update({
          inputs: local.inputs,
          result: plan(local.inputs),
          version: local.version,
          dirty: true,
          conflict: state.conflict || (observed && observedVersion !== local.version),
          readFailed: true,
          status: "ready",
          error: message,
          errorDetail,
        });
      else
        update({
          status: previous === "ready" ? "ready" : "failed",
          error: message,
          errorDetail,
          readFailed: true,
        });
    }
  }
  async function save(api: ActivityProps["api"]) {
    if (Object.keys(state.invalidFields).length)
      throw new Error(t("修正标记的数值后即可保存或导出。当前显示上次有效的布局。"));
    if (state.conflict)
      throw new Error(t("磁盘方案已改变。可先导出本地记录，再重新读取磁盘方案。"));
    if (state.readFailed) throw new Error(t("重新读取磁盘版本后可继续保存，当前草稿将保留。"));
    if (state.status !== "ready" || (!state.dirty && state.saved)) return;
    const content = writeSource(state.inputs);
    update({ status: "saving", error: "", errorDetail: undefined });
    try {
      const file = await api<FilePreview>("/api/file", {
        action: state.version ? "save" : "create_text",
        path: sourcePath,
        version: state.version,
        content,
      });
      if (!file.version) throw new Error("missing-rack-version");
      update({
        status: "ready",
        version: file.version,
        saved: content,
        dirty: false,
        conflict: false,
      });
      stash();
    } catch (error) {
      const cause = error as { status?: number; code?: string } | null;
      const conflict =
        cause?.status === 409 ||
        cause?.code === "EEXIST" ||
        (!!state.version && missingFile(error));
      if (conflict) {
        update({ status: "ready", conflict: true, dirty: true, error: "rack-source-conflict" });
        stash();
      } else update({ status: "ready", error: errorMessage(error) });
      throw error;
    }
  }
  return {
    get: () => state,
    subscribe(cb: () => void) {
      listeners.add(cb);
      return () => {
        listeners.delete(cb);
      };
    },
    attach(api: ActivityProps["api"]) {
      if (++surfaces === 1) void load(api);
      return () => {
        surfaces--;
      };
    },
    edit,
    undo,
    redo,
    clearInvalidFields,
    dismissError,
    revertToSaved,
    resetDefaults,
    changeNumber,
    load,
    save,
    select(tab: Tab) {
      update({ tab });
    },
  };
}
function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : String(error);
}
const sessions = new Map<string, ReturnType<typeof createSession>>();
function sessionFor(path: string) {
  let session = sessions.get(path);
  if (!session) {
    session = createSession(path);
    sessions.set(path, session);
  }
  return session;
}
export async function saveActivity({ projectPath, api }: ActivityProps) {
  await sessionFor(projectPath).save(api);
}
export function useSession({ projectPath, api }: ActivityProps) {
  const current = sessionFor(projectPath);
  const state = useSyncExternalStore(current.subscribe, current.get);
  useEffect(() => current.attach(api), [current, api]);
  return {
    ...state,
    edit: current.edit,
    undo: current.undo,
    redo: current.redo,
    clearInvalidFields: current.clearInvalidFields,
    dismissError: current.dismissError,
    revertToSaved: current.revertToSaved,
    resetDefaults: current.resetDefaults,
    changeNumber: current.changeNumber,
    select: current.select,
    save: () =>
      current.save(api).catch(() => {
        /* Display the error in the editor. */
      }),
    reload: () => current.load(api),
    discardAndReload: () => current.load(api, true),
  };
}
