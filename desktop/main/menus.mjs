import { Menu } from "electron";
const keyNames = {
  "⌘": "Command",
  "⇧": "Shift",
  "⌃": "Control",
  "⌥": "Alt",
  "←": "Left",
  "→": "Right",
};
function accelerator(keys) {
  if (!Array.isArray(keys) || keys.length > 4) return undefined;
  const parts = keys.map((key) => keyNames[key] || key);
  return parts.every(
    (key) =>
      typeof key === "string" &&
      /^(Command|Shift|Ctrl|Control|Alt|Left|Right|Enter|PageUp|PageDown|F(?:[1-9]|1[0-9])|[A-Z0-9/,`\\[\]-])$/.test(
        key,
      ),
  )
    ? parts.join("+")
    : undefined;
}
export function installMenu(record, recents, open, send, newWindow, debug) {
  const english = (record?.menu?.locale ?? "zh-CN") === "en";
  const t = (zh, en) => (english ? en : zh);
  const entries = recents.entries().filter((entry) => entry.kind === "directory");
  const recent = {
    label: t("最近打开的工程", "Open Recent"),
    submenu: entries.length
      ? entries.map((entry) => ({
          label: entry.path,
          click: () => open(entry.path),
        }))
      : [{ label: t("暂无最近工程", "No Recent Projects"), enabled: false }],
  };
  const debugItems = debug?.enabled
    ? [
        { role: "toggleDevTools", label: t("切换开发者工具", "Toggle Developer Tools") },
        ...(debug.openLogs
          ? [{ label: t("打开调试日志目录", "Open Debug Logs Folder"), click: debug.openLogs }]
          : []),
      ]
    : [];
  const groups = record?.menu?.groups || [{ label: t("文件", "File"), items: [] }];
  let hasViewDebug = false;
  const template = groups.map((group, index) => {
    const submenu = [];
    for (const item of group.items) {
      if (item.separator && submenu.length) submenu.push({ type: "separator" });
      submenu.push({
        label: item.label,
        enabled: item.enabled,
        accelerator: accelerator(item.keys),
        ...(typeof item.checked === "boolean" ? { type: "checkbox", checked: item.checked } : {}),
        click: () => send(record, { type: "command", id: item.id }),
      });
    }
    if (index === 0) {
      if (!record)
        submenu.push({
          label: t("新建窗口", "New Window"),
          accelerator: "CmdOrCtrl+Shift+N",
          click: newWindow,
        });
      submenu.push(recent);
    }
    if (group.items.some((item) => item.id === "editor.undo"))
      submenu.push({ type: "separator" }, { role: "cut" }, { role: "copy" }, { role: "paste" });
    if (debugItems.length && group.items.some((item) => item.id === "view.fullscreen")) {
      submenu.push({ type: "separator" }, ...debugItems);
      hasViewDebug = true;
    }
    return { label: group.label, submenu };
  });
  if (debugItems.length && !hasViewDebug) {
    template.push({ label: t("视图", "View"), submenu: debugItems });
  }
  if (process.platform === "darwin") template.unshift({ role: "appMenu" });
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

const punctuation = {
  ",": "Comma",
  ".": "Period",
  "-": "Minus",
  "=": "Equal",
  "[": "BracketLeft",
  "]": "BracketRight",
  "/": "Slash",
  "\\": "Backslash",
  "`": "Backquote",
};
const nativeKey = {
  "←": "ArrowLeft",
  "→": "ArrowRight",
};
const nativeModifier = {
  "⌘": "meta",
  "⌃": "control",
  Ctrl: "control",
  "⇧": "shift",
  Shift: "shift",
  "⌥": "alt",
  Alt: "alt",
};
const modifiers = ["meta", "control", "shift", "alt"];

function matchesStroke(stroke, input) {
  const key = stroke.at(-1);
  const flags = stroke.slice(0, -1).map((part) => nativeModifier[part]);
  if (!modifiers.every((modifier) => Boolean(input[modifier]) === flags.includes(modifier)))
    return false;
  const code = /^[A-Z]$/.test(key)
    ? "Key" + key
    : /^\d$/.test(key)
      ? "Digit" + key
      : (punctuation[key] ?? nativeKey[key] ?? key);
  return input.code === code || input.key?.toUpperCase() === key.toUpperCase();
}

export function createWorkbenchKeyboard(run) {
  let pending;
  let expires = 0;
  return {
    reset() {
      pending = undefined;
    },
    handle(event, input, bindings) {
      if (input.type !== "keyDown" || /^(Meta|Control|Shift|Alt)(Left|Right)$/.test(input.code))
        return;
      if (input.isComposing) {
        pending = undefined;
        return;
      }
      const continuation = expires > Date.now() ? pending : undefined;
      if (!input.isAutoRepeat) pending = undefined;
      if (continuation) {
        const match = continuation.find(({ stroke }) => matchesStroke(stroke, input));
        if (match || input.code === "Escape") {
          event.preventDefault();
          if (match && !input.isAutoRepeat && bindings.some(({ id }) => id === match.id))
            run(match.id);
          return;
        }
      }
      const candidates = [];
      for (const { id, keys } of bindings) {
        const separator = keys.indexOf("then");
        if (!matchesStroke(separator < 0 ? keys : keys.slice(0, separator), input)) continue;
        event.preventDefault();
        if (input.isAutoRepeat) return;
        if (separator < 0) {
          run(id);
          return;
        }
        candidates.push({ id, stroke: keys.slice(separator + 1) });
      }
      if (candidates.length) {
        pending = candidates;
        expires = Date.now() + 2000;
      }
    },
  };
}
