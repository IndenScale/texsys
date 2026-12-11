export const DEFAULT_EXCLUDES: Record<string, boolean>;
export function stripJsonc(text: string): string;
export function compileExcludes(settingsText?: string): (relative: string) => boolean;
