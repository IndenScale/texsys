export type LspPosition = { line: number; character: number };
export type LspRange = { start: LspPosition; end: LspPosition };

export type LspLocation = {
  uri: string;
  range: LspRange;
};

export type LspLocationLink = {
  originSelectionRange?: LspRange;
  targetUri: string;
  targetRange: LspRange;
  targetSelectionRange: LspRange;
};

export type LspDiagnosticRelatedInformation = {
  location: LspLocation;
  message: string;
};

export type LspDiagnostic = {
  range: LspRange;
  severity?: 1 | 2 | 3 | 4;
  code?: string | number;
  codeDescription?: { href: string };
  source?: string;
  message: string;
  tags?: number[];
  relatedInformation?: LspDiagnosticRelatedInformation[];
  data?: unknown;
};

export type LspMarkupContent = {
  kind: "plaintext" | "markdown";
  value: string;
};

export type LspMarkedString = string | { language: string; value: string };

export type LspTextEdit = {
  range: LspRange;
  newText: string;
};

export type LspCommand = {
  title: string;
  command: string;
  arguments?: unknown[];
};

export type LspCompletionItem = {
  label: string;
  labelDetails?: { detail?: string; description?: string };
  kind?: number;
  tags?: number[];
  detail?: string;
  documentation?: string | LspMarkupContent;
  deprecated?: boolean;
  preselect?: boolean;
  sortText?: string;
  filterText?: string;
  insertText?: string;
  insertTextFormat?: 1 | 2;
  textEdit?: LspTextEdit | { insert: LspRange; replace: LspRange; newText: string };
  additionalTextEdits?: LspTextEdit[];
  commitCharacters?: string[];
  command?: LspCommand;
  data?: unknown;
  _serverId?: string;
};

export type LspCompletionList = {
  isIncomplete: boolean;
  items: LspCompletionItem[];
};

export type LspHover = {
  contents: (LspMarkupContent | LspMarkedString)[];
  range?: LspRange;
};

export type LspParameterInfo = {
  label: string | [number, number];
  documentation?: string | LspMarkupContent;
};

export type LspSignatureInfo = {
  label: string;
  documentation?: string | LspMarkupContent;
  parameters?: LspParameterInfo[];
  activeParameter?: number;
};

export type LspSignatureHelp = {
  signatures: LspSignatureInfo[];
  activeSignature?: number;
  activeParameter?: number;
};

export type LspDocumentSymbol = {
  name: string;
  detail?: string;
  kind: number;
  tags?: number[];
  range: LspRange;
  selectionRange: LspRange;
  children?: LspDocumentSymbol[];
};

export type LspSymbolInformation = {
  name: string;
  kind: number;
  tags?: number[];
  containerName?: string;
  location: LspLocation;
  path?: string;
};

export type LspDocumentHighlight = {
  range: LspRange;
  kind?: 1 | 2 | 3;
};

export type LspTextDocumentEdit = {
  textDocument: { uri: string; version?: number | null };
  edits: LspTextEdit[];
};

export type LspWorkspaceEdit = {
  changes?: Record<string, LspTextEdit[]>;
  documentChanges?: (
    LspTextDocumentEdit | { kind: string; uri?: string; oldUri?: string; newUri?: string }
  )[];
};

export type LspCodeAction = {
  title: string;
  kind?: string;
  diagnostics?: LspDiagnostic[];
  isPreferred?: boolean;
  disabled?: { reason: string };
  edit?: LspWorkspaceEdit;
  command?: LspCommand;
  data?: unknown;
  _serverId?: string;
};

export type LspInlayHintLabelPart = {
  value: string;
  tooltip?: string | LspMarkupContent;
  location?: LspLocation;
};

export type LspInlayHint = {
  position: LspPosition;
  label: string | LspInlayHintLabelPart[];
  kind?: 1 | 2;
  textEdits?: LspTextEdit[];
  tooltip?: string | LspMarkupContent;
  paddingLeft?: boolean;
  paddingRight?: boolean;
};

export type LspSemanticTokensResult = {
  resultId?: string;
  data: number[];
  legend?: {
    tokenTypes: string[];
    tokenModifiers: string[];
  } | null;
};

export type LspFoldingRange = {
  startLine: number;
  startCharacter?: number;
  endLine: number;
  endCharacter?: number;
  kind?: "comment" | "imports" | "region";
};

export type LspCapabilitySummary = {
  completion: boolean;
  hover: boolean;
  definition: boolean;
  declaration: boolean;
  typeDefinition: boolean;
  implementation: boolean;
  references: boolean;
  documentHighlight: boolean;
  documentSymbol: boolean;
  workspaceSymbol: boolean;
  signatureHelp: boolean;
  rename: boolean;
  prepareRename: boolean;
  codeAction: boolean;
  formatting: boolean;
  rangeFormatting: boolean;
  inlayHint: boolean;
  semanticTokens: boolean;
  semanticTokensLegend: { tokenTypes: string[]; tokenModifiers: string[] } | null;
  foldingRange: boolean;
  triggerCharacters: string[];
  signatureTriggerCharacters: string[];
  signatureRetriggerCharacters: string[];
};

export type LspServerStatus = {
  id: string;
  name: string;
  languages: string[];
  available: boolean;
  command: string | null;
  state: "idle" | "starting" | "ready" | "error" | "stopped";
  error: string | null;
  serverInfo?: { name: string; version?: string } | null;
  capabilities: LspCapabilitySummary;
};

export type LspDiagnosticsEntry = {
  serverId: string;
  uri: string;
  path: string;
  diagnostics: LspDiagnostic[];
};

export type LspStateSnapshot = {
  rootUri: string;
  servers: LspServerStatus[];
  diagnostics: LspDiagnosticsEntry[];
};

export type LspLogEntry = {
  serverId: string;
  level: "error" | "warn" | "info" | "debug";
  message: string;
  timestamp: number;
};

export type LspContentChange = {
  range?: LspRange;
  text: string;
};
