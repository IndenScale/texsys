import { compileExcludes } from "./file-visibility.mjs";
export { DEFAULT_EXCLUDES, stripJsonc, compileExcludes } from "./file-visibility.mjs";

export async function readWorkspaceExcludes(
  root: FileSystemDirectoryHandle,
): Promise<(relative: string) => boolean> {
  try {
    const directory = await root.getDirectoryHandle(".vscode");
    const file = await directory.getFileHandle("settings.json");
    return compileExcludes(await (await file.getFile()).text());
  } catch {
    return compileExcludes();
  }
}
