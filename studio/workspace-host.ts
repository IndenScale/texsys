export type WorkspaceKind = "project" | "empty";

// Renderer components can display or pass back a reference. Only its issuing host opens it.
export type LocalFile = { readonly kind: "file"; readonly name: string };
export type LocalFolder = { readonly kind: "directory"; readonly name: string };
export type LocalEntry = LocalFolder | LocalFile;
export type RecentLocalEntry = { id: string; handle: LocalEntry };

export interface WelcomeFiles {
  openRecentFolder(entry: LocalFolder): Promise<void>;
  pickFile(): Promise<LocalFile | undefined>;
  pickSave(suggestedName: string): Promise<LocalFile | undefined>;
  sameEntry(first: LocalEntry, second: LocalEntry): Promise<boolean>;
  readText(file: LocalFile): Promise<string>;
  writeText(file: LocalFile, value: string): Promise<void>;
  recents(): Promise<RecentLocalEntry[]>;
  remember(entry: LocalEntry): Promise<RecentLocalEntry[]>;
  forget(id: string): Promise<RecentLocalEntry[]>;
}

export type NativeMenuGroup = {
  label: string;
  items: {
    id: string;
    label: string;
    enabled: boolean;
    checked?: boolean;
    separator?: boolean;
    keys?: string[];
  }[];
};
export interface WorkspaceHost {
  setMenu?(menu: {
    groups: NativeMenuGroup[];
    locale: string;
    bindings: { id: string; keys: string[] }[];
  }): Promise<void>;
  setDirty?(dirty: boolean): Promise<void>;
  initialKind(): WorkspaceKind;
  newWindow(): Promise<void>;
  openProject(): Promise<void>;
  cloneRepository?(url: string): Promise<{ canceled: boolean; path?: string }>;
  closeProject?(): Promise<void>;
  selectProject?(relativePath: string): Promise<{ path: string }>;
  openSubproject?(relativePath: string, newWindow?: boolean): Promise<void>;
  initProject?(relativePath?: string): Promise<{ path: string; created: string[] }>;
  closeWindow?(): Promise<void>;
  toggleFullscreen?(): Promise<void>;
  openProjectFile?(): Promise<string | undefined>;
  files: WelcomeFiles;
  /** Resolves only once the receiving renderer has accepted the draft. */
  sendEditor(workspace: WorkspaceKind, value: unknown): Promise<void>;
  receiveEditor(receive: (value: unknown) => void): (() => void) | undefined;
}
