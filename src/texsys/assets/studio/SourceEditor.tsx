import React, { useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { localizeJsonDiagnostic } from "./monaco-locale";
import {
  editor,
  KeyCode,
  KeyMod,
  MarkerSeverity,
  Uri,
  type IPosition,
} from "monaco-editor/editor/editor.api.js";
import EditorWorker from "monaco-editor/editor/editor.worker.js?worker";
import JsonWorker from "monaco-editor/language/json/json.worker.js?worker";
import "monaco-editor/features/codicon/register.js";
import "monaco-editor/editor/browser/coreCommands.js";
import "monaco-editor/editor/contrib/bracketMatching/browser/bracketMatching.js";
import "monaco-editor/editor/contrib/clipboard/browser/clipboard.js";
import "monaco-editor/editor/contrib/codeAction/browser/codeActionContributions.js";
import "monaco-editor/editor/contrib/colorPicker/browser/colorPickerContribution.js";
import "monaco-editor/editor/contrib/comment/browser/comment.js";
import "monaco-editor/editor/contrib/contextmenu/browser/contextmenu.js";
import "monaco-editor/editor/contrib/cursorUndo/browser/cursorUndo.js";
import "monaco-editor/editor/contrib/documentSymbols/browser/documentSymbols.js";
import "monaco-editor/editor/contrib/find/browser/findController.js";
import "monaco-editor/editor/contrib/folding/browser/folding.js";
import "monaco-editor/editor/contrib/format/browser/formatActions.js";
import "monaco-editor/editor/contrib/gotoError/browser/gotoError.js";
import "monaco-editor/editor/contrib/gotoSymbol/browser/goToCommands.js";
import "monaco-editor/editor/contrib/gotoSymbol/browser/link/goToDefinitionAtPosition.js";
import "monaco-editor/editor/contrib/gotoSymbol/browser/peek/referencesController.js";
import "monaco-editor/editor/contrib/hover/browser/hoverContribution.js";
import "monaco-editor/editor/contrib/indentation/browser/indentation.js";
import "monaco-editor/editor/contrib/inlayHints/browser/inlayHintsContribution.js";
import "monaco-editor/editor/contrib/linesOperations/browser/linesOperations.js";
import "monaco-editor/editor/contrib/links/browser/links.js";
import "monaco-editor/editor/contrib/multicursor/browser/multicursor.js";
import "monaco-editor/editor/contrib/parameterHints/browser/parameterHints.js";
import "monaco-editor/editor/contrib/rename/browser/rename.js";
import "monaco-editor/editor/contrib/semanticTokens/browser/documentSemanticTokens.js";
import "monaco-editor/editor/contrib/smartSelect/browser/smartSelect.js";
import "monaco-editor/editor/contrib/suggest/browser/suggestController.js";
import "monaco-editor/features/snippet/register.js";
import "monaco-editor/editor/contrib/toggleTabFocusMode/browser/toggleTabFocusMode.js";
import "monaco-editor/editor/contrib/tokenization/browser/tokenization.js";
import "monaco-editor/editor/contrib/wordHighlighter/browser/wordHighlighter.js";
import "monaco-editor/editor/contrib/wordOperations/browser/wordOperations.js";
import { getLspClient } from "./lsp-client";
import "monaco-editor/language/json/monaco.contribution.js";
import "monaco-editor/languages/definitions/html/register.js";
import "monaco-editor/languages/definitions/ini/register.js";
import "monaco-editor/languages/definitions/markdown/register.js";
import "monaco-editor/languages/definitions/javascript/register.js";
import "monaco-editor/languages/definitions/typescript/register.js";
import "monaco-editor/languages/definitions/python/register.js";
import "monaco-editor/languages/definitions/shell/register.js";
import "monaco-editor/languages/definitions/xml/register.js";
import "monaco-editor/languages/definitions/yaml/register.js";
import { getLocale, t } from "./i18n";
import {
  type AgentContextReference,
  registerAgentSelectionAction,
  writeAgentContextDrag,
} from "./agent-context";
import { ContextSelectionButton } from "./ContextSelectionButton";
import type { SourceEditorStatus, SourceStatusAction } from "./editor-groups";
import type { SourceEditCommand } from "./menus";
import "./toml-language";
import { useUserPreferences } from "./user-preferences";
import {
  sourceFileFormat,
  sourceOffset,
  detectedSourceLanguage,
  type SearchMatch,
} from "./workspace-model";

globalThis.MonacoEnvironment = {
  getWorker: (_id, label) => (label === "json" ? new JsonWorker() : new EditorWorker()),
};

if (getLocale() === "zh-CN") {
  editor.onDidChangeMarkers((resources) => {
    for (const resource of resources) {
      const model = editor.getModel(resource);
      if (model?.getLanguageId() !== "json") continue;
      const markers = editor.getModelMarkers({ owner: "json", resource });
      const localized = markers.map((marker) => localizeJsonDiagnostic(marker.message));
      if (markers.some((marker, index) => marker.message !== localized[index])) {
        editor.setModelMarkers(
          model,
          "json",
          markers.map((marker, index) => ({
            ...marker,
            message: localized[index],
          })),
        );
      }
    }
  });
}

const markdownPunctuation = Object.fromEntries(
  [..."，。！？；：、（）【】《》〈〉「」『』“”‘’…—"].map(
    (character) => [character, true] as const,
  ),
);

type ModelState = {
  model: editor.ITextModel;
  viewStates: Map<string, editor.ICodeEditorViewState | null>;
  languageOverride?: string;
};
export type SourceModels = Map<string, ModelState>;
const editorViews = new WeakMap<editor.ICodeEditor, string>();
const sourceReports = new WeakMap<editor.ICodeEditor, () => void>();

export type SourceProblem = {
  path: string;
  line: number;
  column: number;
  message: string;
  severity: "error" | "warning";
  source?: string;
  code?: string;
};

export function watchSourceProblems(
  models: SourceModels,
  report: (items: SourceProblem[]) => void,
) {
  const lsp = getLspClient();
  const update = () => {
    const markerItems: SourceProblem[] = [...models].flatMap(([path, { model }]) =>
      editor
        .getModelMarkers({ resource: model.uri })
        .filter((item) => !item.owner.startsWith("lsp:"))
        .flatMap((item): SourceProblem[] =>
          item.severity === MarkerSeverity.Error || item.severity === MarkerSeverity.Warning
            ? [
                {
                  path,
                  line: item.startLineNumber,
                  column: item.startColumn,
                  message: item.message,
                  severity: item.severity === MarkerSeverity.Error ? "error" : "warning",
                  source: item.source,
                  code: typeof item.code === "object" ? item.code.value : item.code,
                },
              ]
            : [],
        ),
    );
    const lspItems: SourceProblem[] = lsp.getAllProblems().map((item) => ({
      path: item.path,
      line: item.line,
      column: item.column,
      message: item.message,
      severity: item.severity,
      source: item.source,
      code: item.code,
    }));
    report([...markerItems, ...lspItems]);
  };
  const listener = editor.onDidChangeMarkers(update);
  const unsubLsp = lsp.subscribeProblems(update);
  update();
  return () => {
    listener.dispose();
    unsubLsp();
  };
}

export function formatSourceDocument(path: string, models: SourceModels, viewId?: string) {
  const target = visibleSourceEditor(path, models, viewId);
  if (!target) return;
  void target.code.getAction("editor.action.formatDocument")?.run();
}

export function runSourceStatusAction(
  path: string,
  models: SourceModels,
  viewId: string,
  action: Exclude<SourceStatusAction, { kind: "format" }>,
) {
  const target = visibleSourceEditor(path, models, viewId);
  if (!target) return;
  const { code, model } = target;
  if (action.kind === "language") {
    const state = models.get(path)!;
    state.languageOverride = action.language === "auto" ? undefined : action.language;
    editor.setModelLanguage(model, state.languageOverride ?? detectedSourceLanguage(path));
    for (const view of editor.getEditors())
      if (view.getModel() === model) sourceReports.get(view)?.();
    return;
  }
  if (action.kind === "indent") {
    model.updateOptions({
      ...(action.insertSpaces !== undefined && { insertSpaces: action.insertSpaces }),
      ...(action.tabSize !== undefined && { tabSize: action.tabSize, indentSize: action.tabSize }),
    });
    return;
  }
  void code
    .getAction(
      action.insertSpaces ? "editor.action.indentationToSpaces" : "editor.action.indentationToTabs",
    )
    ?.run();
}

export function revealSourceOutline(
  path: string,
  models: SourceModels,
  range: { startLine: number; startColumn: number; endLine: number; endColumn: number },
  viewId?: string,
) {
  const target = visibleSourceEditor(path, models, viewId);
  if (!target) return;
  const selection = {
    startLineNumber: range.startLine,
    startColumn: range.startColumn,
    endLineNumber: range.endLine,
    endColumn: range.endColumn,
  };
  target.code.setSelection(selection);
  target.code.revealRangeInCenter(selection);
}

// The desktop dispatcher owns the Cmd/Ctrl+K prefix. Keep the chords supplied by
// the source editor's loaded Monaco contributions available through that dispatcher.
const sourceChordActions: Record<string, string> = {
  C: "editor.action.addCommentLine",
  U: "editor.action.removeCommentLine",
  D: "editor.action.moveSelectionToNextFindMatch",
  "[": "editor.foldRecursively",
  "]": "editor.unfoldRecursively",
  L: "editor.toggleFold",
  "Shift L": "editor.toggleFoldRecursively",
  "/": "editor.foldAllBlockComments",
  "8": "editor.foldAllMarkerRegions",
  "9": "editor.unfoldAllMarkerRegions",
  "-": "editor.foldAllExcept",
  "=": "editor.unfoldAllExcept",
  "0": "editor.foldAll",
  J: "editor.unfoldAll",
  ",": "editor.createFoldingRangeFromSelection",
  ".": "editor.removeManualFoldingRanges",
  ...Object.fromEntries(
    Array.from({ length: 7 }, (_, index) => {
      const level = index + 1;
      return [String(level), `editor.foldLevel${level}`];
    }),
  ),
};

export function sourceChordBindings(mac: boolean) {
  const mod = mac ? "⌘" : "Ctrl";
  return Object.entries(sourceChordActions).map(([stroke, id]) => ({
    id,
    keys: [mod, "K", "then", mod, ...stroke.split(" ")],
  }));
}

export function runSourceChord(id: string) {
  if (!Object.values(sourceChordActions).includes(id)) return;
  const action = editor
    .getEditors()
    .find((code) => code.hasTextFocus())
    ?.getAction(id);
  if (action?.isSupported()) void action.run();
}

export function selectedSourceText(path: string, models: SourceModels, viewId?: string) {
  const target = visibleSourceEditor(path, models, viewId);
  const selection = target?.code.getSelection();
  return selection ? target!.model.getValueInRange(selection) : "";
}

export function supportsSourceLineComments(path: string) {
  return [
    "cjs",
    "css",
    "cts",
    "htm",
    "html",
    "ini",
    "js",
    "jsonc",
    "jsx",
    "md",
    "mjs",
    "mts",
    "py",
    "sh",
    "svg",
    "toml",
    "ts",
    "tsx",
    "xml",
    "yaml",
    "yml",
  ].includes(sourceFileFormat(path));
}

function visibleSourceEditor(path: string, models: SourceModels, viewId?: string) {
  const model = models.get(path)?.model;
  if (!model || model.isDisposed()) return;
  const candidates = editor
    .getEditors()
    .filter(
      (candidate) =>
        candidate.getModel() === model &&
        (viewId === undefined || editorViews.get(candidate) === viewId) &&
        candidate.getDomNode()?.getClientRects().length,
    );
  const code = candidates.find((candidate) => candidate.hasWidgetFocus()) ?? candidates[0];
  return code ? { model, code } : undefined;
}

export function goToSourcePosition(
  path: string,
  models: SourceModels,
  input: string,
  viewId?: string,
) {
  const match = /^([1-9]\d*)(?::([1-9]\d*))?$/.exec(input.trim());
  const target = visibleSourceEditor(path, models, viewId);
  if (!match || !target) return false;
  const lineNumber = Number(match[1]);
  const column = Number(match[2] ?? 1);
  if (
    lineNumber > target.model.getLineCount() ||
    column > target.model.getLineMaxColumn(lineNumber)
  )
    return false;
  const position = { lineNumber, column };
  target.code.setPosition(position);
  target.code.revealPositionInCenter(position);
  requestAnimationFrame(() => target.code.focus());
  return true;
}

export function runSourceEditCommand(
  path: string,
  models: SourceModels,
  command: SourceEditCommand,
  viewId?: string,
) {
  const target = visibleSourceEditor(path, models, viewId);
  if (!target) return;
  const { model, code } = target;
  code.focus();
  switch (command) {
    case "editor.undo":
      if (model.canUndo()) void model.undo();
      break;
    case "editor.redo":
      if (model.canRedo()) void model.redo();
      break;
    case "editor.find":
      void code.getAction("actions.find")?.run();
      break;
    case "editor.replace":
      void code.getAction("editor.action.startFindReplaceAction")?.run();
      break;
    case "editor.comment":
      if (supportsSourceLineComments(path)) void code.getAction("editor.action.commentLine")?.run();
      break;
    case "editor.selectAll":
      code.setSelection(model.getFullModelRange());
      break;
    case "editor.nextMatch":
      void code.getAction("editor.action.addSelectionToNextFindMatch")?.run();
      break;
    case "editor.allMatches":
      void code.getAction("editor.action.selectHighlights")?.run();
      break;
  }
}

function reportSourceStatus(
  code: editor.ICodeEditor,
  report: ((status: SourceEditorStatus) => void) | undefined,
  languageOverride = "auto",
) {
  const model = code.getModel();
  const position = code.getPosition();
  if (!report || !model || !position) return;
  const { tabSize, insertSpaces } = model.getOptions();
  const selections = code.getSelections() ?? [];
  report({
    languageOverride,
    selected: selections.reduce((count, range) => count + model.getCharacterCountInRange(range), 0),
    selections: selections.length,
    line: position.lineNumber,
    column: position.column,
    tabSize,
    insertSpaces,
    language: model.getLanguageId(),
  });
}

function bindSourceSelectionDrag(
  code: editor.IStandaloneCodeEditor,
  element: HTMLElement,
  reference: () => AgentContextReference | undefined,
) {
  let press: { target: HTMLElement; position: IPosition; started: boolean } | undefined;
  const clear = () => {
    press?.target.removeAttribute("draggable");
    press = undefined;
  };
  const startPress = (event: PointerEvent) => {
    clear();
    if (
      event.button !== 0 ||
      event.pointerType !== "mouse" ||
      event.shiftKey ||
      event.altKey ||
      event.metaKey ||
      event.ctrlKey ||
      !(event.target instanceof HTMLElement)
    )
      return;
    const hit = code.getTargetAtClientPoint(event.clientX, event.clientY);
    const selection = code.getSelection();
    if (
      hit?.type !== editor.MouseTargetType.CONTENT_TEXT ||
      !selection ||
      selection.isEmpty() ||
      !selection.containsPosition(hit.position)
    )
      return;

    // Monaco paints its selection instead of selecting DOM text. Mark the hit element
    // draggable before the browser processes mousedown.
    press = { target: event.target, position: hit.position, started: false };
    press.target.draggable = true;
  };
  const handleMouseDown = (event: MouseEvent) => {
    if (!press) return;
    if (event.detail > 1) {
      clear();
      return;
    }
    // Leave this press to the browser's drag gesture instead of Monaco's pointer capture.
    event.stopPropagation();
  };
  const endPress = (event: MouseEvent) => {
    if (!press || press.started) return;
    const { position } = press;
    clear();
    if (event.target instanceof Node && element.contains(event.target)) {
      code.setPosition(position);
      code.focus();
    }
  };
  const startDrag = (event: DragEvent) => {
    if (!press || event.target !== press.target || !event.dataTransfer) return;
    const item = reference();
    if (!item) {
      event.preventDefault();
      clear();
      return;
    }
    press.started = true;
    writeAgentContextDrag(event.dataTransfer, item);
  };
  element.addEventListener("pointerdown", startPress, true);
  element.addEventListener("mousedown", handleMouseDown, true);
  window.addEventListener("mouseup", endPress, true);
  element.addEventListener("dragstart", startDrag);
  window.addEventListener("dragend", clear, true);
  return () => {
    clear();
    element.removeEventListener("pointerdown", startPress, true);
    element.removeEventListener("mousedown", handleMouseDown, true);
    window.removeEventListener("mouseup", endPress, true);
    element.removeEventListener("dragstart", startDrag);
    window.removeEventListener("dragend", clear, true);
  };
}

export function SourceEditor({
  viewId = "primary",
  path,
  value,
  models,
  visible,
  location,
  focusRequest,
  onFocusHandled,
  onChange,
  onStatus,
  onFocus,
  addAgentContext,
  onOpenCommandPalette,
}: {
  viewId?: string;
  path: string;
  value: string;
  models: SourceModels;
  visible: boolean;
  location?: SearchMatch;
  focusRequest?: { origin: Element | null };
  onFocusHandled: () => void;
  onChange: (value: string) => void;
  onStatus?: (status: SourceEditorStatus) => void;
  onFocus?: () => void;
  addAgentContext?: (reference: AgentContextReference) => void;
  onOpenCommandPalette?: () => void;
}) {
  const container = useRef<HTMLDivElement>(null);
  const instance = useRef<editor.IStandaloneCodeEditor>(null);
  const attached = useRef<ModelState>(null);
  const callbacks = useRef({ onChange, onStatus, onFocus, onOpenCommandPalette });
  callbacks.current = { onChange, onStatus, onFocus, onOpenCommandPalette };
  const [selectionWidget] = useState(() => document.createElement("div"));
  const selectedReference = (): AgentContextReference | undefined => {
    const code = instance.current;
    const model = code?.getModel();
    const range = code?.getSelection();
    if (!model || !range || range.isEmpty()) return;
    return {
      kind: "selection",
      path,
      text: model.getValueInRange(range),
      range: {
        startLine: range.startLineNumber,
        startColumn: range.startColumn,
        endLine: range.endLineNumber,
        endColumn: range.endColumn,
      },
    };
  };
  const contextAction = useRef({ addAgentContext, selectedReference });
  contextAction.current = { addAgentContext, selectedReference };
  const addSelectionLabel = t("将所选内容添加到对话");
  const commandPaletteLabel = t("命令面板…");
  const label = t("文件内容");
  const language = detectedSourceLanguage(path);
  const { editorFontSize, editorWordWrap, editorLineNumbers, editorMinimap, editorScreenReader } =
    useUserPreferences();

  useLayoutEffect(() => {
    const code = editor.create(container.current!, {
      model: null,
      automaticLayout: true,
      fontFamily: "ui-monospace, SFMono-Regular, Menlo, Consolas, monospace",
      lineNumbersMinChars: 3,
      wrappingIndent: "same",
      padding: { top: 8, bottom: 8 },
      scrollBeyondLastLine: false,
      fixedOverflowWidgets: true,
      // Studio mounts Monaco in the light DOM so popup controls can use workbench styles.
      useShadowDOM: false,
      inlayHints: { enabled: "on" },
      "semanticHighlighting.enabled": true,
      parameterHints: { enabled: true },
      suggestOnTriggerCharacters: true,
    });
    instance.current = code;
    editorViews.set(code, viewId);
    const change = code.onDidChangeModelContent((event) => {
      const activeModel = code.getModel();
      if (activeModel) {
        const relPath = getLspClient().uriToPath(activeModel.uri.toString());
        if (relPath) {
          const changes = event.isFlush
            ? undefined
            : event.changes.map((c) => ({
                range: {
                  start: { line: c.range.startLineNumber - 1, character: c.range.startColumn - 1 },
                  end: { line: c.range.endLineNumber - 1, character: c.range.endColumn - 1 },
                },
                text: c.text,
              }));
          getLspClient().didChange(
            relPath,
            activeModel.getVersionId(),
            activeModel.getValue(),
            changes,
          );
        }
      }
      if (!event.isFlush) callbacks.current.onChange(code.getValue());
    });
    const report = () =>
      reportSourceStatus(code, callbacks.current.onStatus, attached.current?.languageOverride);
    sourceReports.set(code, report);
    const statusListeners = [
      code.onDidChangeCursorSelection(report),
      code.onDidChangeModelOptions(report),
      code.onDidChangeModelLanguage(report),
    ];
    const focus = code.onDidFocusEditorWidget(() => callbacks.current.onFocus?.());
    return () => {
      if (attached.current && !attached.current.model.isDisposed())
        attached.current.viewStates.set(viewId, code.saveViewState());
      attached.current = null;
      instance.current = null;
      change.dispose();
      statusListeners.forEach((listener) => listener.dispose());
      focus.dispose();
      editorViews.delete(code);
      sourceReports.delete(code);
      code.dispose();
    };
  }, [viewId]);

  useLayoutEffect(() => {
    if (!onOpenCommandPalette) return;
    const code = instance.current!;
    const action = code.addAction({
      id: "texsys.workbench.command-palette",
      label: commandPaletteLabel,
      keybindings: [KeyMod.CtrlCmd | KeyMod.Shift | KeyCode.KeyP],
      keybindingContext: "editorTextFocus",
      contextMenuGroupId: "z_commands",
      contextMenuOrder: 1,
      run: () => {
        callbacks.current.onOpenCommandPalette?.();
      },
    });
    return () => action.dispose();
  }, [viewId, Boolean(onOpenCommandPalette), commandPaletteLabel]);

  useLayoutEffect(() => {
    if (!addAgentContext) return;
    const code = instance.current!;
    const addSelection = () => {
      const { addAgentContext, selectedReference } = contextAction.current;
      const item = selectedReference();
      if (!item || !addAgentContext) return false;
      addAgentContext(item);
      return true;
    };
    const action = code.addAction({
      id: "texsys.agent.add-selection",
      label: addSelectionLabel,
      precondition: "editorHasSelection",
      keybindings: [KeyMod.CtrlCmd | KeyCode.KeyL],
      keybindingContext: "editorTextFocus",
      contextMenuGroupId: "1_modification",
      run: () => {
        addSelection();
      },
    });
    const unregisterShortcut = registerAgentSelectionAction(
      container.current!,
      () => code.hasTextFocus() && addSelection(),
    );
    const unbindDrag = bindSourceSelectionDrag(code, container.current!, () =>
      contextAction.current.selectedReference(),
    );
    return () => {
      action.dispose();
      unregisterShortcut();
      unbindDrag();
    };
  }, [viewId, Boolean(addAgentContext), addSelectionLabel]);

  useLayoutEffect(() => {
    if (!visible || !addAgentContext) return;
    const code = instance.current!;
    let selectingWithMouse = false;
    const widget: editor.IContentWidget = {
      getId: () => "texsys.agent.selection-widget",
      getDomNode: () => selectionWidget,
      getPosition: () => {
        const selection = code.getSelection();
        if (selectingWithMouse || !selection || selection.isEmpty()) return null;
        const { endLineNumber, endColumn } = selection;
        const position =
          endColumn === 1 && endLineNumber > selection.startLineNumber
            ? {
                lineNumber: endLineNumber - 1,
                column: code.getModel()!.getLineMaxColumn(endLineNumber - 1),
              }
            : selection.getEndPosition();
        return {
          position,
          positionAffinity: editor.PositionAffinity.Left,
          preference: [
            editor.ContentWidgetPositionPreference.BELOW,
            editor.ContentWidgetPositionPreference.ABOVE,
          ],
        };
      },
    };
    code.addContentWidget(widget);
    const layoutWidget = () => code.layoutContentWidget(widget);
    const selectionChange = code.onDidChangeCursorSelection(layoutWidget);
    const modelChange = code.onDidChangeModel(layoutWidget);
    const mouseDown = code.onMouseDown(({ event, target }) => {
      if (!event.leftButton || target.type === editor.MouseTargetType.CONTENT_WIDGET) return;
      // Keep pointer hit testing on the text until mouse selection ends.
      selectingWithMouse = true;
      layoutWidget();
    });
    const endMouseSelection = () => {
      if (!selectingWithMouse) return;
      selectingWithMouse = false;
      layoutWidget();
    };
    window.addEventListener("mouseup", endMouseSelection, true);
    window.addEventListener("blur", endMouseSelection);
    return () => {
      window.removeEventListener("mouseup", endMouseSelection, true);
      window.removeEventListener("blur", endMouseSelection);
      mouseDown.dispose();
      selectionChange.dispose();
      modelChange.dispose();
      code.removeContentWidget(widget);
    };
  }, [viewId, visible, Boolean(addAgentContext), selectionWidget]);

  useLayoutEffect(() => {
    instance.current?.updateOptions({
      ariaLabel: label,
      accessibilitySupport: editorScreenReader ? "on" : "auto",
      fontSize: editorFontSize,
      lineHeight: Math.round((editorFontSize * 21) / 13),
      lineNumbers: editorLineNumbers ? "on" : "off",
      wordWrap: editorWordWrap,
      minimap: { enabled: editorMinimap, renderCharacters: false, showSlider: "mouseover" },
      unicodeHighlight: { allowedCharacters: language === "markdown" ? markdownPunctuation : {} },
    });
  }, [
    viewId,
    label,
    language,
    editorFontSize,
    editorWordWrap,
    editorLineNumbers,
    editorMinimap,
    editorScreenReader,
  ]);

  useLayoutEffect(() => {
    const code = instance.current!;
    let next = models.get(path);
    if (next && next.model.getLanguageId() !== (next.languageOverride ?? language))
      editor.setModelLanguage(next.model, next.languageOverride ?? language);
    if (attached.current === next && next) {
      if (next.model.getValue() !== value) next.model.setValue(value);
      reportSourceStatus(code, callbacks.current.onStatus, next.languageOverride);
      return;
    }
    if (attached.current && !attached.current.model.isDisposed())
      attached.current.viewStates.set(viewId, code.saveViewState());
    if (!next) {
      const lsp = getLspClient();
      const uri = Uri.parse(lsp.pathToUri(path));
      const existing = editor.getModel(uri);
      const model =
        existing && !existing.isDisposed() ? existing : editor.createModel(value, language, uri);
      if (model.getValue() !== value) model.setValue(value);
      if (model.getLanguageId() !== language) editor.setModelLanguage(model, language);
      model.updateOptions({ tabSize: 2, insertSpaces: true });
      model.onWillDispose(() => {
        lsp.didClose(path);
      });
      void lsp.didOpen(path, model.getLanguageId(), model.getVersionId(), model.getValue());
      next = { model, viewStates: new Map() };
      models.set(path, next);
    } else if (next.model.getValue() !== value) {
      next.model.setValue(value);
      next.viewStates.clear();
    }
    attached.current = next;
    code.setModel(next.model);
    const viewState = next.viewStates.get(viewId);
    if (viewState) code.restoreViewState(viewState);
    reportSourceStatus(code, callbacks.current.onStatus, next.languageOverride);
  }, [models, path, value, language, viewId]);

  useLayoutEffect(() => {
    const code = instance.current;
    const model = code?.getModel();
    if (!visible || !location || !code || !model) return;
    const content = model.getValue();
    const startOffset = sourceOffset(content, location.line, location.column);
    const endOffset = sourceOffset(content, location.line, location.end_column);
    const start = model.getPositionAt(startOffset);
    const end = model.getPositionAt(Math.max(startOffset, endOffset));
    code.setSelection({
      startLineNumber: start.lineNumber,
      startColumn: start.column,
      endLineNumber: end.lineNumber,
      endColumn: end.column,
    });
    code.revealPositionInCenter(start);
    if (!focusRequest) code.focus();
  }, [viewId, path, visible, location]);

  useLayoutEffect(() => {
    if (!visible || !focusRequest) return;
    if (document.activeElement === focusRequest.origin || document.activeElement === document.body)
      instance.current?.focus();
    onFocusHandled();
  }, [viewId, visible, focusRequest, onFocusHandled]);

  return (
    <div className="core-code-editor">
      <div className="core-code-editor-content" ref={container} />
      {visible &&
        addAgentContext &&
        createPortal(
          <ContextSelectionButton reference={selectedReference} add={addAgentContext} />,
          selectionWidget,
        )}
    </div>
  );
}
