import {
  editor,
  languages,
  MarkerSeverity,
  MarkerTag,
  Uri,
  type CancellationToken,
  type IDisposable,
  type IMarkdownString,
  type IRange,
  type Position,
} from "monaco-editor/editor/editor.api.js";
import type { StudioLspClient } from "./lsp-client";
import type {
  LspCodeAction,
  LspCompletionItem,
  LspCompletionList,
  LspDiagnostic,
  LspDocumentHighlight,
  LspDocumentSymbol,
  LspFoldingRange,
  LspHover,
  LspInlayHint,
  LspLocation,
  LspLocationLink,
  LspMarkedString,
  LspMarkupContent,
  LspPosition,
  LspRange,
  LspSemanticTokensResult,
  LspSignatureHelp,
  LspSymbolInformation,
  LspTextEdit,
  LspWorkspaceEdit,
} from "./lsp-types";

const LSP_LANGUAGES = [
  "json",
  "python",
  "typescript",
  "javascript",
  "toml",
  "yaml",
  "markdown",
  "shell",
  "c",
  "cpp",
  "rust",
  "go",
];

const DEFAULT_SEMANTIC_LEGEND: languages.SemanticTokensLegend = {
  tokenTypes: [
    "namespace",
    "type",
    "class",
    "enum",
    "interface",
    "struct",
    "typeParameter",
    "parameter",
    "variable",
    "property",
    "enumMember",
    "event",
    "function",
    "method",
    "macro",
    "keyword",
    "modifier",
    "comment",
    "string",
    "number",
    "regexp",
    "operator",
    "decorator",
  ],
  tokenModifiers: [
    "declaration",
    "definition",
    "readonly",
    "static",
    "deprecated",
    "abstract",
    "async",
    "modification",
    "documentation",
    "defaultLibrary",
  ],
};

function toLspPosition(pos: Position): LspPosition {
  return { line: pos.lineNumber - 1, character: pos.column - 1 };
}

function toLspRange(range: IRange): LspRange {
  return {
    start: { line: range.startLineNumber - 1, character: range.startColumn - 1 },
    end: { line: range.endLineNumber - 1, character: range.endColumn - 1 },
  };
}

export function toMonacoRange(range: LspRange): IRange {
  return {
    startLineNumber: range.start.line + 1,
    startColumn: range.start.character + 1,
    endLineNumber: range.end.line + 1,
    endColumn: range.end.character + 1,
  };
}

function toMonacoMarkdown(
  value: string | LspMarkupContent | LspMarkedString | undefined,
): IMarkdownString | undefined {
  if (!value) return undefined;
  if (typeof value === "string") return { value, isTrusted: false };
  if ("kind" in value) {
    return {
      value: value.kind === "markdown" ? value.value : escapeMarkdownText(value.value),
      isTrusted: false,
    };
  }
  return {
    value: `\`\`\`${value.language}\n${value.value}\n\`\`\``,
    isTrusted: false,
  };
}

function escapeMarkdownText(text: string): string {
  return text.replace(/[\\`*_{}[\]()#+\-.!]/g, "\\$&");
}

function toAbortSignal(token: CancellationToken): AbortSignal {
  const controller = new AbortController();
  if (token.isCancellationRequested) {
    controller.abort();
  } else {
    token.onCancellationRequested(() => controller.abort());
  }
  return controller.signal;
}

function toMonacoSeverity(severity?: number): MarkerSeverity {
  if (severity === 1) return MarkerSeverity.Error;
  if (severity === 2) return MarkerSeverity.Warning;
  if (severity === 3) return MarkerSeverity.Info;
  return MarkerSeverity.Hint;
}

export function lspDiagnosticsToMarkers(diagnostics: LspDiagnostic[]): editor.IMarkerData[] {
  return diagnostics.map((diag) => {
    const tags: MarkerTag[] = [];
    if (diag.tags?.includes(1)) tags.push(MarkerTag.Unnecessary);
    if (diag.tags?.includes(2)) tags.push(MarkerTag.Deprecated);
    const code =
      diag.code !== undefined
        ? diag.codeDescription?.href
          ? { value: String(diag.code), target: Uri.parse(diag.codeDescription.href) }
          : String(diag.code)
        : undefined;
    return {
      severity: toMonacoSeverity(diag.severity),
      message: diag.message,
      source: diag.source,
      code,
      startLineNumber: diag.range.start.line + 1,
      startColumn: diag.range.start.character + 1,
      endLineNumber: diag.range.end.line + 1,
      endColumn: diag.range.end.character + 1,
      ...(tags.length ? { tags } : {}),
      ...(diag.relatedInformation?.length
        ? {
            relatedInformation: diag.relatedInformation.map((info) => ({
              resource: Uri.parse(info.location.uri),
              message: info.message,
              startLineNumber: info.location.range.start.line + 1,
              startColumn: info.location.range.start.character + 1,
              endLineNumber: info.location.range.end.line + 1,
              endColumn: info.location.range.end.character + 1,
            })),
          }
        : {}),
    };
  });
}

function mapCompletionKind(kind?: number): languages.CompletionItemKind {
  const map: Record<number, languages.CompletionItemKind> = {
    1: languages.CompletionItemKind.Text,
    2: languages.CompletionItemKind.Method,
    3: languages.CompletionItemKind.Function,
    4: languages.CompletionItemKind.Constructor,
    5: languages.CompletionItemKind.Field,
    6: languages.CompletionItemKind.Variable,
    7: languages.CompletionItemKind.Class,
    8: languages.CompletionItemKind.Interface,
    9: languages.CompletionItemKind.Module,
    10: languages.CompletionItemKind.Property,
    11: languages.CompletionItemKind.Unit,
    12: languages.CompletionItemKind.Value,
    13: languages.CompletionItemKind.Enum,
    14: languages.CompletionItemKind.Keyword,
    15: languages.CompletionItemKind.Snippet,
    16: languages.CompletionItemKind.Color,
    17: languages.CompletionItemKind.File,
    18: languages.CompletionItemKind.Reference,
    19: languages.CompletionItemKind.Folder,
    20: languages.CompletionItemKind.EnumMember,
    21: languages.CompletionItemKind.Constant,
    22: languages.CompletionItemKind.Struct,
    23: languages.CompletionItemKind.Event,
    24: languages.CompletionItemKind.Operator,
    25: languages.CompletionItemKind.TypeParameter,
  };
  return (kind && map[kind]) || languages.CompletionItemKind.Text;
}

function mapSymbolKind(kind: number): languages.SymbolKind {
  // LSP SymbolKind (1..26) maps directly to Monaco SymbolKind (0..25)
  return Math.max(0, Math.min(25, kind - 1)) as languages.SymbolKind;
}

function toMonacoLocation(
  entry: LspLocation | LspLocationLink,
): languages.Location | languages.LocationLink {
  if ("targetUri" in entry) {
    return {
      uri: Uri.parse(entry.targetUri),
      range: toMonacoRange(entry.targetRange),
      originSelectionRange: entry.originSelectionRange
        ? toMonacoRange(entry.originSelectionRange)
        : undefined,
      targetSelectionRange: toMonacoRange(entry.targetSelectionRange),
    };
  }
  return {
    uri: Uri.parse(entry.uri),
    range: toMonacoRange(entry.range),
  };
}

function toMonacoDocumentSymbol(sym: LspDocumentSymbol): languages.DocumentSymbol {
  return {
    name: sym.name,
    detail: sym.detail ?? "",
    kind: mapSymbolKind(sym.kind),
    tags: (sym.tags ?? []) as languages.SymbolTag[],
    range: toMonacoRange(sym.range),
    selectionRange: toMonacoRange(sym.selectionRange),
    children: (sym.children ?? []).map(toMonacoDocumentSymbol),
  };
}

function toMonacoWorkspaceEdit(edit: LspWorkspaceEdit): languages.WorkspaceEdit {
  const edits: languages.IWorkspaceTextEdit[] = [];
  if (edit.changes) {
    for (const [uri, textEdits] of Object.entries(edit.changes)) {
      const resource = Uri.parse(uri);
      for (const te of textEdits) {
        edits.push({
          resource,
          versionId: undefined,
          textEdit: { range: toMonacoRange(te.range), text: te.newText },
        });
      }
    }
  }
  if (Array.isArray(edit.documentChanges)) {
    for (const change of edit.documentChanges) {
      if ("textDocument" in change && Array.isArray(change.edits)) {
        const resource = Uri.parse(change.textDocument.uri);
        for (const te of change.edits) {
          edits.push({
            resource,
            versionId: change.textDocument.version ?? undefined,
            textEdit: { range: toMonacoRange(te.range), text: te.newText },
          });
        }
      }
    }
  }
  return { edits };
}

function toMonacoTextEdits(edits: LspTextEdit[] | null | undefined): languages.TextEdit[] {
  if (!Array.isArray(edits)) return [];
  return edits.map((te) => ({ range: toMonacoRange(te.range), text: te.newText }));
}

export type LspMonacoHooks = {
  openLocation?: (
    path: string,
    range?: { line: number; column: number; endLine?: number; endColumn?: number },
  ) => void;
};

type TaggedCompletionItem = languages.CompletionItem & { _lspRaw?: LspCompletionItem };
type TaggedCodeAction = languages.CodeAction & { _lspRaw?: LspCodeAction };

/**
 * Registers all VS Code-aligned Monaco language providers backed by StudioLspClient,
 * plus live diagnostic marker sync and cross-file editor opening.
 */
export function registerLspMonacoProviders(
  client: StudioLspClient,
  hooks: LspMonacoHooks = {},
): IDisposable {
  const disposables: IDisposable[] = [];

  const pathForModel = (model: editor.ITextModel): string | null =>
    client.uriToPath(model.uri.toString());

  // 1. Live diagnostic marker synchronization onto open Monaco models
  const applyDiagnosticsToModel = (serverId: string, path: string, diags: LspDiagnostic[]) => {
    const uri = Uri.parse(client.pathToUri(path));
    const model = editor.getModel(uri);
    if (!model || model.isDisposed()) return;
    editor.setModelMarkers(model, `lsp:${serverId}`, lspDiagnosticsToMarkers(diags));
  };

  const unsubDiag = client.subscribeDiagnostics((entry) => {
    applyDiagnosticsToModel(entry.serverId, entry.path, entry.diagnostics);
  });
  disposables.push({ dispose: unsubDiag });

  // Also apply any cached diagnostics whenever a new Monaco model is created
  disposables.push(
    editor.onDidCreateModel((model) => {
      const relPath = pathForModel(model);
      if (!relPath) return;
      for (const entry of client.getDiagnosticsForPath(relPath)) {
        editor.setModelMarkers(
          model,
          `lsp:${entry.serverId}`,
          lspDiagnosticsToMarkers(entry.diagnostics),
        );
      }
    }),
  );

  // 2. Cross-file Go to Definition / References opener
  disposables.push(
    editor.registerEditorOpener({
      openCodeEditor(_source, resource, selectionOrPosition) {
        const relPath = client.uriToPath(resource.toString());
        if (!relPath || !hooks.openLocation) return false;
        let range:
          { line: number; column: number; endLine?: number; endColumn?: number } | undefined;
        if (selectionOrPosition) {
          if ("startLineNumber" in selectionOrPosition) {
            range = {
              line: selectionOrPosition.startLineNumber,
              column: selectionOrPosition.startColumn,
              endLine: selectionOrPosition.endLineNumber,
              endColumn: selectionOrPosition.endColumn,
            };
          } else {
            range = {
              line: selectionOrPosition.lineNumber,
              column: selectionOrPosition.column,
            };
          }
        }
        hooks.openLocation(relPath, range);
        return true;
      },
    }),
  );

  // 3. Completion + Resolve
  disposables.push(
    languages.registerCompletionItemProvider(LSP_LANGUAGES, {
      triggerCharacters: [".", ":", "/", "@", "<", '"', "'", " ", "("],
      async provideCompletionItems(model, position, context, token) {
        const relPath = pathForModel(model);
        if (!relPath) return { suggestions: [] };
        const result = await client.request<LspCompletionList>(
          {
            kind: "completion",
            path: relPath,
            position: toLspPosition(position),
            context: {
              triggerKind: context.triggerKind + 1,
              ...(context.triggerCharacter ? { triggerCharacter: context.triggerCharacter } : {}),
            },
          },
          toAbortSignal(token),
        );
        if (!result?.items?.length) return { suggestions: [] };
        const word = model.getWordUntilPosition(position);
        const defaultRange: IRange = {
          startLineNumber: position.lineNumber,
          endLineNumber: position.lineNumber,
          startColumn: word.startColumn,
          endColumn: word.endColumn,
        };
        const suggestions: TaggedCompletionItem[] = result.items.map((item) => {
          let range: IRange | { insert: IRange; replace: IRange } = defaultRange;
          let insertText = item.insertText ?? item.label;
          if (item.textEdit) {
            insertText = item.textEdit.newText;
            if ("insert" in item.textEdit && "replace" in item.textEdit) {
              range = {
                insert: toMonacoRange(item.textEdit.insert),
                replace: toMonacoRange(item.textEdit.replace),
              };
            } else if ("range" in item.textEdit) {
              range = toMonacoRange(item.textEdit.range);
            }
          }
          const isSnippet = item.insertTextFormat === 2;
          return {
            label: item.labelDetails
              ? {
                  label: item.label,
                  detail: item.labelDetails.detail,
                  description: item.labelDetails.description,
                }
              : item.label,
            kind: mapCompletionKind(item.kind),
            detail: item.detail,
            documentation: toMonacoMarkdown(item.documentation),
            sortText: item.sortText,
            filterText: item.filterText,
            preselect: item.preselect,
            insertText,
            insertTextRules: isSnippet
              ? languages.CompletionItemInsertTextRule.InsertAsSnippet
              : undefined,
            range,
            additionalTextEdits: item.additionalTextEdits?.length
              ? toMonacoTextEdits(item.additionalTextEdits)
              : undefined,
            commitCharacters: item.commitCharacters,
            tags:
              item.deprecated || item.tags?.includes(1)
                ? [languages.CompletionItemTag.Deprecated]
                : undefined,
            _lspRaw: item,
          };
        });
        return { incomplete: result.isIncomplete, suggestions };
      },
      async resolveCompletionItem(item, token) {
        const raw = (item as TaggedCompletionItem)._lspRaw;
        if (!raw?._serverId) return item;
        const resolved = await client.request<LspCompletionItem>(
          { kind: "completionResolve", serverId: raw._serverId, item: raw },
          toAbortSignal(token),
        );
        if (!resolved) return item;
        return {
          ...item,
          detail: resolved.detail ?? item.detail,
          documentation: toMonacoMarkdown(resolved.documentation) ?? item.documentation,
          additionalTextEdits: resolved.additionalTextEdits?.length
            ? toMonacoTextEdits(resolved.additionalTextEdits)
            : item.additionalTextEdits,
        };
      },
    }),
  );

  // 4. Hover
  disposables.push(
    languages.registerHoverProvider(LSP_LANGUAGES, {
      async provideHover(model, position, token) {
        const relPath = pathForModel(model);
        if (!relPath) return null;
        const hover = await client.request<LspHover>(
          { kind: "hover", path: relPath, position: toLspPosition(position) },
          toAbortSignal(token),
        );
        if (!hover?.contents?.length) return null;
        const contents = hover.contents
          .map((part) => toMonacoMarkdown(part))
          .filter((part): part is IMarkdownString => Boolean(part));
        if (!contents.length) return null;
        return {
          contents,
          ...(hover.range ? { range: toMonacoRange(hover.range) } : {}),
        };
      },
    }),
  );

  // 5. Definition / Declaration / TypeDefinition / Implementation
  const queryLocations = async (
    kind: "definition" | "declaration" | "typeDefinition" | "implementation",
    model: editor.ITextModel,
    position: Position,
    token: CancellationToken,
  ) => {
    const relPath = pathForModel(model);
    if (!relPath) return null;
    const result = await client.request<(LspLocation | LspLocationLink)[]>(
      { kind, path: relPath, position: toLspPosition(position) },
      toAbortSignal(token),
    );
    if (!Array.isArray(result) || !result.length) return null;
    return result.map(toMonacoLocation);
  };
  disposables.push(
    languages.registerDefinitionProvider(LSP_LANGUAGES, {
      provideDefinition: (m, p, t) => queryLocations("definition", m, p, t),
    }),
    languages.registerDeclarationProvider(LSP_LANGUAGES, {
      provideDeclaration: (m, p, t) => queryLocations("declaration", m, p, t),
    }),
    languages.registerTypeDefinitionProvider(LSP_LANGUAGES, {
      provideTypeDefinition: (m, p, t) => queryLocations("typeDefinition", m, p, t),
    }),
    languages.registerImplementationProvider(LSP_LANGUAGES, {
      provideImplementation: (m, p, t) => queryLocations("implementation", m, p, t),
    }),
  );

  // 6. References
  disposables.push(
    languages.registerReferenceProvider(LSP_LANGUAGES, {
      async provideReferences(model, position, context, token) {
        const relPath = pathForModel(model);
        if (!relPath) return [];
        const result = await client.request<LspLocation[]>(
          {
            kind: "references",
            path: relPath,
            position: toLspPosition(position),
            context: { includeDeclaration: context.includeDeclaration },
          },
          toAbortSignal(token),
        );
        if (!Array.isArray(result)) return [];
        return result.map((loc) => ({ uri: Uri.parse(loc.uri), range: toMonacoRange(loc.range) }));
      },
    }),
  );

  // 7. Document Highlight
  disposables.push(
    languages.registerDocumentHighlightProvider(LSP_LANGUAGES, {
      async provideDocumentHighlights(model, position, token) {
        const relPath = pathForModel(model);
        if (!relPath) return [];
        const result = await client.request<LspDocumentHighlight[]>(
          { kind: "documentHighlight", path: relPath, position: toLspPosition(position) },
          toAbortSignal(token),
        );
        if (!Array.isArray(result)) return [];
        return result.map((item) => ({
          range: toMonacoRange(item.range),
          kind:
            item.kind === 3
              ? languages.DocumentHighlightKind.Write
              : item.kind === 2
                ? languages.DocumentHighlightKind.Read
                : languages.DocumentHighlightKind.Text,
        }));
      },
    }),
  );

  // 8. Document Symbols (for Monaco Go to Symbol / Breadcrumbs)
  disposables.push(
    languages.registerDocumentSymbolProvider(LSP_LANGUAGES, {
      async provideDocumentSymbols(model, token) {
        const relPath = pathForModel(model);
        if (!relPath) return [];
        const result = await client.request<(LspDocumentSymbol | LspSymbolInformation)[]>(
          { kind: "documentSymbol", path: relPath },
          toAbortSignal(token),
        );
        if (!Array.isArray(result) || !result.length) return [];
        return result.map((entry) => {
          if ("selectionRange" in entry) return toMonacoDocumentSymbol(entry);
          const range = toMonacoRange(entry.location.range);
          return {
            name: entry.name,
            detail: entry.containerName ?? "",
            kind: mapSymbolKind(entry.kind),
            tags: (entry.tags ?? []) as languages.SymbolTag[],
            range,
            selectionRange: range,
            children: [],
          };
        });
      },
    }),
  );

  // 9. Signature Help
  disposables.push(
    languages.registerSignatureHelpProvider(LSP_LANGUAGES, {
      signatureHelpTriggerCharacters: ["(", ","],
      signatureHelpRetriggerCharacters: [",", ")"],
      async provideSignatureHelp(model, position, token, context) {
        const relPath = pathForModel(model);
        if (!relPath) return null;
        const result = await client.request<LspSignatureHelp>(
          {
            kind: "signatureHelp",
            path: relPath,
            position: toLspPosition(position),
            context: {
              triggerKind: context.triggerKind,
              triggerCharacter: context.triggerCharacter,
              isRetrigger: context.isRetrigger,
            },
          },
          toAbortSignal(token),
        );
        if (!result?.signatures?.length) return null;
        return {
          value: {
            signatures: result.signatures.map((sig) => ({
              label: sig.label,
              documentation: toMonacoMarkdown(sig.documentation),
              parameters: (sig.parameters ?? []).map((param) => ({
                label: param.label,
                documentation: toMonacoMarkdown(param.documentation),
              })),
              activeParameter: sig.activeParameter,
            })),
            activeSignature: result.activeSignature ?? 0,
            activeParameter: result.activeParameter ?? 0,
          },
          dispose() {},
        };
      },
    }),
  );

  // 10. Rename + PrepareRename
  disposables.push(
    languages.registerRenameProvider(LSP_LANGUAGES, {
      async resolveRenameLocation(model, position, token) {
        const relPath = pathForModel(model);
        if (!relPath)
          return {
            range: { startLineNumber: 1, startColumn: 1, endLineNumber: 1, endColumn: 1 },
            text: "",
            rejectReason: "No file",
          };
        const result = await client.request<{ range: LspRange; placeholder?: string } | LspRange>(
          { kind: "prepareRename", path: relPath, position: toLspPosition(position) },
          toAbortSignal(token),
        );
        if (!result) {
          const word = model.getWordAtPosition(position);
          if (!word) {
            return {
              range: {
                startLineNumber: position.lineNumber,
                startColumn: position.column,
                endLineNumber: position.lineNumber,
                endColumn: position.column,
              },
              text: "",
              rejectReason: "Cannot rename this symbol.",
            };
          }
          return {
            range: {
              startLineNumber: position.lineNumber,
              startColumn: word.startColumn,
              endLineNumber: position.lineNumber,
              endColumn: word.endColumn,
            },
            text: word.word,
          };
        }
        const range = "range" in result ? result.range : result;
        const monacoRange = toMonacoRange(range);
        return {
          range: monacoRange,
          text:
            ("placeholder" in result && result.placeholder) || model.getValueInRange(monacoRange),
        };
      },
      async provideRenameEdits(model, position, newName, token) {
        const relPath = pathForModel(model);
        if (!relPath) return null;
        const edit = await client.request<LspWorkspaceEdit>(
          { kind: "rename", path: relPath, position: toLspPosition(position), newName },
          toAbortSignal(token),
        );
        if (!edit) return null;
        return toMonacoWorkspaceEdit(edit);
      },
    }),
  );

  // 11. Code Actions (Quick Fix / Refactor / Organize Imports) + Resolve
  disposables.push(
    languages.registerCodeActionProvider(LSP_LANGUAGES, {
      async provideCodeActions(model, range, context, token) {
        const relPath = pathForModel(model);
        if (!relPath) return { actions: [], dispose() {} };
        const diagnostics = context.markers.map((m) => ({
          range: toLspRange(m),
          severity:
            m.severity === MarkerSeverity.Error
              ? 1
              : m.severity === MarkerSeverity.Warning
                ? 2
                : m.severity === MarkerSeverity.Info
                  ? 3
                  : 4,
          code: typeof m.code === "object" ? m.code.value : m.code,
          source: m.source,
          message: m.message,
        }));
        const result = await client.request<LspCodeAction[]>(
          {
            kind: "codeAction",
            path: relPath,
            range: toLspRange(range),
            context: {
              diagnostics,
              ...(context.only ? { only: [context.only] } : {}),
            },
          },
          toAbortSignal(token),
        );
        if (!Array.isArray(result) || !result.length) return { actions: [], dispose() {} };
        const actions: TaggedCodeAction[] = result.map((act) => ({
          title: act.title,
          kind: act.kind,
          isPreferred: act.isPreferred,
          disabled: act.disabled?.reason,
          edit: act.edit ? toMonacoWorkspaceEdit(act.edit) : undefined,
          _lspRaw: act,
        }));
        return { actions, dispose() {} };
      },
      async resolveCodeAction(action, token) {
        const raw = (action as TaggedCodeAction)._lspRaw;
        if (!raw?._serverId || action.edit) return action;
        const resolved = await client.request<LspCodeAction>(
          { kind: "codeActionResolve", serverId: raw._serverId, item: raw },
          toAbortSignal(token),
        );
        if (!resolved?.edit) return action;
        return {
          ...action,
          edit: toMonacoWorkspaceEdit(resolved.edit),
        };
      },
    }),
  );

  // 12. Document & Range Formatting
  disposables.push(
    languages.registerDocumentFormattingEditProvider(LSP_LANGUAGES, {
      async provideDocumentFormattingEdits(model, options, token) {
        const relPath = pathForModel(model);
        if (!relPath) return [];
        const edits = await client.request<LspTextEdit[]>(
          { kind: "formatting", path: relPath, options },
          toAbortSignal(token),
        );
        return toMonacoTextEdits(edits);
      },
    }),
  );
  disposables.push(
    languages.registerDocumentRangeFormattingEditProvider(LSP_LANGUAGES, {
      async provideDocumentRangeFormattingEdits(model, range, options, token) {
        const relPath = pathForModel(model);
        if (!relPath) return [];
        const edits = await client.request<LspTextEdit[]>(
          { kind: "rangeFormatting", path: relPath, range: toLspRange(range), options },
          toAbortSignal(token),
        );
        return toMonacoTextEdits(edits);
      },
    }),
  );

  // 13. Inlay Hints
  disposables.push(
    languages.registerInlayHintsProvider(LSP_LANGUAGES, {
      async provideInlayHints(model, range, token) {
        const relPath = pathForModel(model);
        if (!relPath) return { hints: [], dispose() {} };
        const hints = await client.request<LspInlayHint[]>(
          { kind: "inlayHint", path: relPath, range: toLspRange(range) },
          toAbortSignal(token),
        );
        if (!Array.isArray(hints) || !hints.length) return { hints: [], dispose() {} };
        return {
          hints: hints.map((hint) => ({
            position: { lineNumber: hint.position.line + 1, column: hint.position.character + 1 },
            label:
              typeof hint.label === "string"
                ? hint.label
                : hint.label.map((part) => ({
                    label: part.value,
                    tooltip: toMonacoMarkdown(part.tooltip),
                    location: part.location
                      ? {
                          uri: Uri.parse(part.location.uri),
                          range: toMonacoRange(part.location.range),
                        }
                      : undefined,
                  })),
            kind:
              hint.kind === 1
                ? languages.InlayHintKind.Type
                : hint.kind === 2
                  ? languages.InlayHintKind.Parameter
                  : undefined,
            tooltip: toMonacoMarkdown(hint.tooltip),
            paddingLeft: hint.paddingLeft,
            paddingRight: hint.paddingRight,
            textEdits: hint.textEdits ? toMonacoTextEdits(hint.textEdits) : undefined,
          })),
          dispose() {},
        };
      },
    }),
  );

  // 14. Semantic Tokens
  disposables.push(
    languages.registerDocumentSemanticTokensProvider(LSP_LANGUAGES, {
      getLegend: () => DEFAULT_SEMANTIC_LEGEND,
      async provideDocumentSemanticTokens(model, _lastResultId, token) {
        const relPath = pathForModel(model);
        if (!relPath) return null;
        const result = await client.request<LspSemanticTokensResult>(
          { kind: "semanticTokensFull", path: relPath },
          toAbortSignal(token),
        );
        if (!result?.data?.length) return null;
        return {
          resultId: result.resultId,
          data: new Uint32Array(result.data),
        };
      },
      releaseDocumentSemanticTokens() {},
    }),
  );

  // 15. Folding Ranges
  disposables.push(
    languages.registerFoldingRangeProvider(LSP_LANGUAGES, {
      async provideFoldingRanges(model, _context, token) {
        const relPath = pathForModel(model);
        if (!relPath) return [];
        const ranges = await client.request<LspFoldingRange[]>(
          { kind: "foldingRange", path: relPath },
          toAbortSignal(token),
        );
        if (!Array.isArray(ranges) || !ranges.length) return [];
        return ranges.map((r) => ({
          start: r.startLine + 1,
          end: r.endLine + 1,
          kind:
            r.kind === "comment"
              ? languages.FoldingRangeKind.Comment
              : r.kind === "imports"
                ? languages.FoldingRangeKind.Imports
                : r.kind === "region"
                  ? languages.FoldingRangeKind.Region
                  : undefined,
        }));
      },
    }),
  );

  return {
    dispose() {
      for (const d of disposables) d.dispose();
    },
  };
}
