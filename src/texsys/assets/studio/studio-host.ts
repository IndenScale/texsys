import { localizeError, t } from "./i18n";
import { resolveStudioRoute, studioRoutes, type StudioRequest } from "./studio-routes";
import { webStudioStreams, type StudioStreams } from "./studio-streams";
import { webWorkspaceHost, type WorkspaceHost } from "./workspace-host";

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

export const webStudioHost: StudioHost = {
  workspace: webWorkspaceHost,
  streams: webStudioStreams,
  async request({ method, query, body, jobId }, signal) {
    const [verb, template] = studioRoutes[method];
    const path = template.replace(":jobId", encodeURIComponent(jobId ?? ""));
    const search = new URLSearchParams(query).toString();
    const token =
      document.querySelector<HTMLMetaElement>('meta[name="tex-studio-token"]')?.content ?? "";
    const response = await fetch(search ? `${path}?${search}` : path, {
      signal,
      method: verb,
      headers: {
        "X-Tex-Studio-Token": token,
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (!response.ok) {
      const error = (await response.json().catch(() => null))?.error;
      const message =
        typeof error === "string" && error
          ? localizeError(error)
          : t("请求失败（HTTP {0}）。", { 0: response.status });
      throw new StudioRequestError(message, response.status);
    }
    if (method === "artifacts.read")
      return {
        bytes: new Uint8Array(await response.arrayBuffer()),
        mediaType: response.headers.get("Content-Type") ?? "application/octet-stream",
      } satisfies ArtifactData;
    return response.json();
  },
};

let currentHost = webStudioHost;
export const getStudioHost = () => currentHost;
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
