import React, { useEffect, useRef, useState } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import { localizeError, t } from "./i18n";
import { getStudioHost } from "./studio-host";
import type { TerminalConnection, TerminalInfo, TerminalProfile } from "./studio-streams";
import "@xterm/xterm/css/xterm.css";

export type { TerminalInfo, TerminalProfile } from "./studio-streams";

Terminal.strings.promptLabel = t("终端输入");
Terminal.strings.tooMuchOutput = t("终端输出过多，已暂停屏幕阅读器播报。");

export type TerminalSession = {
  id: string;
  name?: string;
  profile: TerminalProfile;
  command?: string;
  info?: TerminalInfo;
};
export type TerminalControls = Pick<
  Terminal,
  "clear" | "focus" | "getSelection" | "paste" | "scrollLines" | "selectAll"
>;

type Props = {
  session: TerminalSession;
  visible: boolean;
  focused: boolean;
  split: boolean;
  fontSize: number;
  controls: Map<string, TerminalControls>;
  onFocus: () => void;
  onReady: (id: string, info: TerminalInfo) => void;
  onContextMenu: (event: React.MouseEvent) => void;
};

export function TerminalPane({
  session: { id, profile, command },
  visible,
  focused,
  split,
  fontSize,
  controls,
  onFocus,
  onReady,
  onContextMenu,
}: Props) {
  const [opened, setOpened] = useState(false);
  const [status, setStatus] = useState("");
  const viewport = useRef<HTMLDivElement>(null);
  const emulator = useRef<HTMLDivElement>(null);
  const view = useRef<{ terminal: Terminal; fit: () => void } | null>(null);

  useEffect(() => {
    if (visible) setOpened(true);
  }, [visible]);

  useEffect(() => {
    const container = emulator.current;
    const parent = viewport.current;
    if (!opened || !container || !parent) return;
    setStatus(t("正在连接终端…"));
    const styles = getComputedStyle(parent);
    const terminal = new Terminal({
      cursorBlink: true,
      disableStdin: true,
      fontFamily: styles.fontFamily,
      fontSize: Number.parseFloat(styles.fontSize),
      scrollback: 3000,
      theme: {
        background: styles.backgroundColor,
        foreground: styles.color,
        cursor: styles.color,
        selectionBackground: "#2d91804d",
      },
    });
    const addon = new FitAddon();
    terminal.loadAddon(addon);
    terminal.open(container);
    const fit = () => {
      if (container.clientWidth && container.clientHeight) addon.fit();
    };
    const observer = new ResizeObserver(fit);
    observer.observe(container);
    view.current = { terminal, fit };
    controls.set(id, terminal);
    fit();

    let ready = false;
    let completed = false;
    const channel: TerminalConnection | undefined = getStudioHost().streams.openTerminal(
      { shell: profile, command, cols: terminal.cols, rows: terminal.rows },
      {
        ready(info) {
          ready = true;
          terminal.options.disableStdin = false;
          onReady(id, info);
          setStatus("");
          fit();
          channel?.resize(terminal.cols, terminal.rows);
        },
        data(bytes, acknowledge) {
          terminal.write(bytes, acknowledge);
        },
        exit(code) {
          completed = true;
          ready = false;
          terminal.options.disableStdin = true;
          setStatus(t("终端已退出（{code}）。", { code }));
          window.dispatchEvent(new Event("texsys:terminal:completed"));
        },
        error(message) {
          completed = true;
          ready = false;
          terminal.options.disableStdin = true;
          setStatus(localizeError(message));
        },
        disconnected() {
          ready = false;
          terminal.options.disableStdin = true;
          if (!completed) setStatus(t("终端连接已断开，请新建终端。"));
        },
      },
    );
    if (!channel) setStatus(t("终端服务不可用。"));
    const write = (bytes: Uint8Array) => {
      if (ready && channel) setStatus(channel.write(bytes) ? "" : t("终端输入过多，请分段粘贴。"));
    };
    const encoder = new TextEncoder();
    terminal.onData((data) => write(encoder.encode(data)));
    terminal.onBinary((data) => write(Uint8Array.from(data, (char) => char.charCodeAt(0))));
    terminal.onResize(({ cols, rows }) => {
      if (ready) channel?.resize(cols, rows);
    });
    terminal.parser.registerOscHandler(7777, (data) => {
      if (data !== "texsys-command-done") return false;
      window.dispatchEvent(new Event("texsys:terminal:completed"));
      return true;
    });

    return () => {
      observer.disconnect();
      channel?.close();
      controls.delete(id);
      view.current = null;
      terminal.dispose();
    };
  }, [opened, command, controls, id, onReady, profile]);

  useEffect(() => {
    const active = view.current;
    if (!active) return;
    active.terminal.options.fontSize = fontSize;
    if (visible) active.fit();
  }, [opened, fontSize, visible]);

  useEffect(() => {
    if (visible && focused) view.current?.terminal.focus();
  }, [opened, visible, focused]);

  return (
    <div
      className={`terminal-pane ${split ? "is-split" : ""} ${focused ? "is-focused" : ""}`}
      hidden={!visible}
      onFocus={onFocus}
      onContextMenu={onContextMenu}
      data-terminal-session={id}
    >
      <div className="terminal-viewport" style={{ fontSize }} ref={viewport}>
        <div className="terminal-emulator" ref={emulator} />
      </div>
      {status && (
        <div className="terminal-status" role="status">
          {status}
        </div>
      )}
    </div>
  );
}
