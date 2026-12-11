/** v1 plugin routes mapped to transport-independent operations. Domain operations run in Python. */
export const studioRoutes = {
  "domain.state": ["GET", "/api/state"],
  "domain.tasks": ["GET", "/api/tasks"],
  "domain.designIndex": ["GET", "/api/design-index"],
  "domain.preview": ["GET", "/api/preview"],
  "domain.previewArtifact": ["GET", "/api/preview/artifact"],
  "domain.scene": ["GET", "/api/scene"],
  "domain.sceneDraft": ["POST", "/api/scene"],
  "domain.sceneProperties": ["POST", "/api/scene/properties"],
  "domain.library": ["POST", "/api/library"],
  "domain.design": ["POST", "/api/design"],
  "domain.edit": ["POST", "/api/edit"],
  "domain.submitJob": ["POST", "/api/jobs"],
  "domain.cancelJob": ["POST", "/api/jobs/:jobId/cancel"],
  "files.list": ["GET", "/api/files"],
  "files.read": ["GET", "/api/file"],
  "files.change": ["POST", "/api/file"],
  "files.hostPath": ["GET", "/api/file/host"],
  "files.reveal": ["POST", "/api/file/reveal"],
  "artifacts.read": ["GET", "/api/artifact"],
  "search.query": ["GET", "/api/search"],
  "search.replace": ["POST", "/api/search/replace"],
  "git.status": ["GET", "/api/scm"],
  "git.change": ["POST", "/api/scm"],
  "git.branches": ["GET", "/api/scm/branches"],
  "git.checkout": ["POST", "/api/scm/branches"],
  "git.history": ["GET", "/api/scm/history"],
  "git.commitDiff": ["GET", "/api/scm/commit"],
  "git.diff": ["GET", "/api/scm/diff"],
  "terminal.run": ["POST", "/api/terminal"],
  "agent.state": ["GET", "/api/agent"],
  "agent.events": ["GET", "/api/agent/events"],
  "agent.create": ["POST", "/api/agent/sessions"],
  "agent.resume": ["POST", "/api/agent/resume"],
  "agent.mode": ["POST", "/api/agent/mode"],
  "agent.deleteHistory": ["POST", "/api/agent/history/delete"],
  "agent.prompt": ["POST", "/api/agent/prompt"],
  "agent.cancel": ["POST", "/api/agent/cancel"],
  "agent.permission": ["POST", "/api/agent/permission"],
  "agent.config": ["POST", "/api/agent/config"],
  "agent.close": ["POST", "/api/agent/close"],
  "ai.settings": ["GET", "/api/ai/settings"],
  "ai.saveSettings": ["POST", "/api/ai/settings"],
  "ai.test": ["POST", "/api/ai/test"],
  "ai.commitMessage": ["POST", "/api/ai/commit-message"],
  "extensions.state": ["GET", "/api/extensions"],
  "extensions.change": ["POST", "/api/extensions"],
  "extensions.recommendations": ["GET", "/api/extensions/recommendations"],
  "extensions.recommend": ["POST", "/api/extensions/recommendations"],
  "extensions.search": ["GET", "/api/extensions/search"],
  "extensions.detail": ["GET", "/api/extensions/detail"],
  "extensions.compatibility": ["GET", "/api/extensions/compatibility"],
  "lsp.state": ["GET", "/api/lsp"],
  "lsp.didOpen": ["POST", "/api/lsp/open"],
  "lsp.didChange": ["POST", "/api/lsp/change"],
  "lsp.didSave": ["POST", "/api/lsp/save"],
  "lsp.didClose": ["POST", "/api/lsp/close"],
  "lsp.request": ["POST", "/api/lsp/request"],
  "lsp.restart": ["POST", "/api/lsp/restart"],
} as const;

export type StudioMethod = keyof typeof studioRoutes;
export type StudioRequest = {
  method: StudioMethod;
  query: Record<string, string>;
  body?: unknown;
  jobId?: string;
};

const methods = new Map<string, StudioMethod>();
for (const method of Object.keys(studioRoutes) as StudioMethod[]) {
  const [verb, path] = studioRoutes[method];
  if (method !== "domain.cancelJob") methods.set(`${verb} ${path}`, method);
}

export function resolveStudioRoute(path: string, body?: unknown): StudioRequest | undefined {
  const index = path.indexOf("?");
  const pathname = index < 0 ? path : path.slice(0, index);
  const verb = body === undefined ? "GET" : "POST";
  const jobId = verb === "POST" && /^\/api\/jobs\/([\w-]+)\/cancel$/.exec(pathname)?.[1];
  const method = jobId ? "domain.cancelJob" : methods.get(`${verb} ${pathname}`);
  if (!method || path.includes("#")) return undefined;
  const query: Record<string, string> = Object.create(null);
  if (index >= 0)
    new URLSearchParams(path.slice(index + 1)).forEach((value, key) => {
      if (!Object.hasOwn(query, key)) query[key] = value;
    });
  return { method, query, ...(body === undefined ? {} : { body }), ...(jobId ? { jobId } : {}) };
}
