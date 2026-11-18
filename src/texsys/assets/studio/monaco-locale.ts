import { getLocale } from "./i18n";
import "monaco-editor/nls/lang/zh-cn.js";

// Monaco resolves built-in labels when its modules are evaluated.
if (getLocale() === "en") {
  Reflect.deleteProperty(globalThis, "_VSCODE_NLS_MESSAGES");
  Reflect.deleteProperty(globalThis, "_VSCODE_NLS_LANGUAGE");
}

// The separate JSON worker's language service emits these standard diagnostics in English.
const jsonDiagnostics = new Map([
  ["Invalid unicode sequence in string.", "字符串中的 Unicode 序列无效。"],
  ["Invalid escape character in string.", "字符串中的转义字符无效。"],
  ["Unexpected end of number.", "数字意外结束。"],
  ["Unexpected end of comment.", "注释意外结束。"],
  ["Unexpected end of string.", "字符串意外结束。"],
  [
    "Invalid characters in string. Control characters must be escaped.",
    "字符串包含无效字符。控制字符必须转义。",
  ],
  ["Value expected", "缺少值。"],
  ["Trailing comma", "不允许使用尾随逗号。"],
  ["Expected comma", "缺少逗号。"],
  ["Expected comma or closing bracket", "缺少逗号或右方括号。"],
  ["Expected comma or closing brace", "缺少逗号或右花括号。"],
  ["Property keys must be doublequoted", "属性名必须用双引号括起。"],
  ["Duplicate object key", "对象包含重复的属性名。"],
  ["Colon expected", "缺少冒号。"],
  ["Property expected", "缺少属性。"],
  ["Invalid number format.", "数字格式无效。"],
  ["Expected a JSON object, array or literal.", "此处应为 JSON 对象、数组或字面量。"],
  ["End of file expected.", "文件应在此处结束。"],
  ["Comments are not permitted in JSON.", "JSON 不允许注释。"],
]);

export function localizeJsonDiagnostic(message: string) {
  return getLocale() === "zh-CN" ? (jsonDiagnostics.get(message) ?? message) : message;
}
