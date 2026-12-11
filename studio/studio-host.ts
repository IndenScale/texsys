import { localizeError } from "./i18n";
import { resolveStudioRoute, type StudioRequest } from "./studio-routes";
import type { StudioStreams } from "./studio-streams";
import type { WorkspaceHost } from "./workspace-host";

export type ArtifactData = { bytes: Uint8Array<ArrayBuffer>; mediaType: string };

export interface StudioHost {
  readonly workspace: WorkspaceHost;
  readonly streams: StudioStreams;
  request(request: StudioRequest, signal?: AbortSignal): Promise<unknown>;
}

export class StudioRequestError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

let currentHost: StudioHost;
export function getStudioHost() {
  if (!currentHost) throw new Error("StudioHost is not initialized.");
  return currentHost;
}
export function setStudioHost(host: StudioHost) {
  currentHost = host;
}

/** Adapter for the public WorkbenchProps.api(path, body?, signal?) contract. */
export async function studioApi<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const request = resolveStudioRoute(path, body);
  if (!request) throw new StudioRequestError(localizeError("Unknown API route."), 404);
  if (request.method === "artifacts.read") {
    const format = request.query.format;
    delete request.query.format;
    const { bytes, mediaType } = (await currentHost.request(request, signal)) as ArtifactData;
    if (format === "blob") return new Blob([bytes], { type: mediaType }) as T;
    const text = new TextDecoder().decode(bytes);
    return (format === "text" ? text : JSON.parse(text)) as T;
  }
  return (await currentHost.request(request, signal)) as T;
}
