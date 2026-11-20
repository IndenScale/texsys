export type TerminalProfile = "default" | "zsh" | "bash";
export type TerminalInfo = { pid: number; shell: string; commandLine: string };

export type TerminalStart = {
  shell: TerminalProfile;
  command?: string;
  cwd?: "project" | "repository";
  cols: number;
  rows: number;
};

export type TerminalEvents = {
  ready(info: TerminalInfo): void;
  data(bytes: Uint8Array, acknowledge: () => void): void;
  exit(code: number): void;
  error(message: string): void;
  disconnected(): void;
};

export type TerminalConnection = {
  /** False means the full input was rejected by the flow-control window. */
  write(bytes: Uint8Array): boolean;
  resize(cols: number, rows: number): void;
  close(): void;
};

export type LspStreamEvent =
  | {
      type: "diagnostics";
      serverId: string;
      uri: string;
      path: string;
      diagnostics: unknown[];
    }
  | {
      type: "status";
      servers: unknown[];
    }
  | {
      type: "log";
      serverId: string;
      level: "error" | "warn" | "info" | "debug";
      message: string;
    };

export type StudioStreams = {
  htmlPreviewUrl: string;
  /** Events start after the connection handle is returned. */
  openTerminal(options: TerminalStart, events: TerminalEvents): TerminalConnection | undefined;
  subscribeLsp?(listener: (event: LspStreamEvent) => void): () => void;
};
