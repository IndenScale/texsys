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
      /^(Command|Shift|Ctrl|Control|Alt|Left|Right|F(?:[1-9]|1[0-9])|[A-Z0-9/\\`[\]])$/.test(key),
  )
    ? parts.join("+")
    : undefined;
}
export function installMenu(record, recents, open, send, newWindow) {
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
  const groups = record?.menu?.groups || [{ label: t("文件", "File"), items: [] }];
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
    return { label: group.label, submenu };
  });
  if (process.platform === "darwin") template.unshift({ role: "appMenu" });
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}
