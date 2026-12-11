import { englishMessages } from "./messages";
import { chineseServiceErrors } from "./service-error-messages";

export type Locale = "zh-CN" | "en";
export const defaultLocale: Locale = "zh-CN";
export const localeStorageKey = "texsys.studio.locale";
export const supportedLocales: readonly Locale[] = ["zh-CN", "en"];

export function parseLocale(value: string | null): Locale {
  return value === "en" ? "en" : defaultLocale;
}

function readLocale(): Locale {
  try {
    return parseLocale(localStorage.getItem(localeStorageKey));
  } catch {
    return defaultLocale;
  }
}

// The workbench and Monaco use the same locale for the lifetime of this page.
const locale = readLocale();
export const getLocale = () => locale;
export const useLocale = getLocale;

export function saveLocale(next: Locale): boolean {
  if (!supportedLocales.includes(next)) return false;
  try {
    localStorage.setItem(localeStorageKey, next);
    return true;
  } catch {
    return false;
  }
}

export function translate(
  language: Locale,
  message: string,
  values: Record<string, unknown> = {},
): string {
  const template =
    language === "en" && Object.hasOwn(englishMessages, message)
      ? englishMessages[message]
      : message;
  return template.replace(/\{(\w+)\}/g, (placeholder, key: string) =>
    Object.hasOwn(values, key) ? String(values[key]) : placeholder,
  );
}

export function t(message: string, values?: Record<string, unknown>): string;
export function t(message: undefined, values?: Record<string, unknown>): undefined;
export function t(
  message: string | undefined,
  values?: Record<string, unknown>,
): string | undefined;
export function t(
  message: string | undefined,
  values?: Record<string, unknown>,
): string | undefined {
  return message === undefined ? undefined : translate(locale, message, values);
}

/** The server appends details such as a path or a regex parser error to these prefixes. */
export function localizeError(message: string): string {
  const legacy = chineseServiceErrors.get(message);
  if (legacy) return locale === "zh-CN" ? legacy : message;
  const aiStatus = /^AI 服务返回 HTTP (\d{3})，请检查连接设置或服务状态。$/.exec(message);
  if (aiStatus) return t("AI 服务返回 HTTP {0}，请检查连接设置或服务状态。", { "0": aiStatus[1] });
  const registryStatus = /^Open VSX 请求失败（HTTP (\d{3})）。$/.exec(message);
  if (registryStatus) return t("Open VSX 请求失败（HTTP {0}）。", { 0: registryStatus[1] });
  const workerExit = /^Worker exited with code (-?\d+); inspect its log\.$/.exec(message);
  if (workerExit) return t("后台进程已退出（退出码 {0}）。请查看任务日志。", { 0: workerExit[1] });
  const libraryManifest = /^Library folder must contain texsys\.toml: (.+)$/s.exec(message);
  if (libraryManifest) return t("部件库文件夹必须包含 texsys.toml：{0}", { 0: libraryManifest[1] });
  const missingEntry = /^Referenced entry is absent from the installed package: (.+)$/s.exec(
    message,
  );
  if (missingEntry) return t("已安装的包中缺少引用的条目：{0}", { 0: missingEntry[1] });
  const libraryLimit = /^Select at most (\d+) library folders\.$/.exec(message);
  if (libraryLimit) return t("最多选择 {0} 个部件库文件夹。", { 0: libraryLimit[1] });
  const prefix = [
    "正则表达式无效：",
    "替换表达式无效：",
    "替换后文件超过 1 MiB：",
    "无法执行 Git：",
  ].find((candidate) => message.startsWith(candidate));
  return prefix ? t(prefix) + message.slice(prefix.length) : t(message);
}
