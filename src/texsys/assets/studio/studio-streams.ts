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

export type StudioStreams = {
  htmlPreviewUrl: string;
  /** Events start after the connection handle is returned. */
  openTerminal(options: TerminalStart, events: TerminalEvents): TerminalConnection | undefined;
};

export const webStudioStreams: StudioStreams = {
  htmlPreviewUrl: "/api/html-preview",
  openTerminal(options, events) {
    const token = document.querySelector<HTMLMetaElement>('meta[name="tex-studio-token"]')?.content;
    if (!token) return;
    const url = new URL("/api/terminal/ws", window.location.href);
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    const socket = new WebSocket(url, ["texsys-terminal-v1", token]);
    socket.binaryType = "arraybuffer";
    const control = (message: object) => {
      if (socket.readyState === WebSocket.OPEN) socket.send(JSON.stringify(message));
    };
    socket.onopen = () => control({ type: "start", ...options });
    socket.onmessage = ({ data }) => {
      if (data instanceof ArrayBuffer) {
        const bytes = new Uint8Array(data);
        let acknowledged = false;
        events.data(bytes, () => {
          if (!acknowledged) control({ type: "ack", bytes: bytes.length });
          acknowledged = true;
        });
        return;
      }
      const message = JSON.parse(data);
      switch (message.type) {
        case "ready":
          events.ready({
            pid: message.pid,
            shell: message.shell,
            commandLine: message.commandLine,
          });
          break;
        case "exit":
          events.exit(message.code);
          break;
        case "error":
          events.error(message.message);
          break;
      }
    };
    socket.onclose = () => events.disconnected();
    return {
      write(bytes) {
        if (socket.readyState !== WebSocket.OPEN) return false;
        if (socket.bufferedAmount + bytes.length > 128 * 1024) return false;
        for (let offset = 0; offset < bytes.length; offset += 16 * 1024) {
          socket.send(bytes.slice(offset, offset + 16 * 1024));
        }
        return true;
      },
      resize(cols, rows) {
        control({ type: "resize", cols, rows });
      },
      close() {
        socket.onopen = socket.onmessage = socket.onclose = null;
        control({ type: "close" });
        socket.close();
      },
    };
  },
};
