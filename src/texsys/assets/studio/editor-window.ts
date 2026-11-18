import { useEffect } from "react";
import { flushSync } from "react-dom";
import { t } from "./i18n";

const prefix = "texsys:editor:";

export function openEditorWindow<T>(
  workspace: "project" | "empty",
  value: T,
  received: (() => void) | undefined,
  notify: (message: string, error?: boolean) => void,
) {
  const token = crypto.randomUUID();
  const url = new URL(location.href);
  url.searchParams.set("workspace", workspace);
  url.hash = new URLSearchParams({ editor: token }).toString();
  const child = window.open(url, "_blank", "popup");
  if (!child) {
    notify(t("浏览器阻止了新窗口。"), true);
    return;
  }
  function stop() {
    clearTimeout(timer);
    window.removeEventListener("message", message);
  }
  function message(event: MessageEvent) {
    if (event.origin !== location.origin || event.source !== child || event.data?.token !== token)
      return;
    if (event.data.type === prefix + "ready") {
      try {
        child?.postMessage({ type: prefix + "data", token, value }, location.origin);
      } catch {
        stop();
        notify(t("新窗口无法读取此编辑器。"), true);
      }
    } else if (event.data.type === prefix + "received") {
      stop();
      received?.();
    } else if (event.data.type === prefix + "rejected") {
      stop();
      notify(t("新窗口无法读取此编辑器。"), true);
    }
  }
  window.addEventListener("message", message);
  const timer = setTimeout(() => {
    stop();
    notify(t("新窗口未确认接收，原编辑器已保留。"), true);
  }, 30000);
}

export function useIncomingEditor<T>(receive: (value: T) => void) {
  useEffect(() => {
    const transfer = new URLSearchParams(window.location.hash.slice(1)).get("editor");
    const opener = window.opener;
    if (!transfer || !opener) return;
    const message = (event: MessageEvent) => {
      if (
        event.origin !== location.origin ||
        event.source !== opener ||
        event.data?.token !== transfer ||
        event.data.type !== prefix + "data"
      )
        return;
      let result = "received";
      try {
        flushSync(() => receive(event.data.value));
      } catch {
        result = "rejected";
      }
      const url = new URL(location.href);
      url.hash = "";
      history.replaceState(history.state, "", url);
      opener.postMessage({ type: prefix + result, token: transfer }, location.origin);
      window.opener = null;
      window.removeEventListener("message", message);
    };
    window.addEventListener("message", message);
    opener.postMessage({ type: prefix + "ready", token: transfer }, location.origin);
    return () => window.removeEventListener("message", message);
  }, []);
}
