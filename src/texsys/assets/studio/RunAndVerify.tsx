import React, { useCallback, useEffect, useMemo, useState } from "react";
import { t } from "./i18n";
import { outputStore } from "./output-model";
import {
  discoverAutomaticConfigs,
  discoverEvidenceFiles,
  generateDefaultLaunchJson,
  generateDefaultTasksJson,
  parseLaunchJson,
  parseTasksJson,
  resolveRunItems,
  type LaunchJsonParseResult,
  type ResolvedRunItem,
  type RunRecord,
  type TasksJsonParseResult,
} from "./run-and-verify-model";
import { SidePaneContainer, SideWelcomeGuide, type SidePaneDescriptor } from "./SidePaneView";
import { Icon } from "./ui";
import type { FilePreview } from "./sdk";
import "./run-and-verify.css";

type RunAndVerifyProps = {
  active: boolean;
  projectName?: string;
  projectRevision: string;
  files: readonly string[];
  activeFile?: string;
  api: <T>(path: string, body?: unknown) => Promise<T>;
  openFile: (path: string) => void;
  refreshFiles: () => void;
  notify: (message: string, error?: boolean) => void;
  runTerminalCommand: (command: string) => void;
};

const LAUNCH_CANDIDATES = [".vscode/launch.json", ".texsys/launch.json"] as const;

export function RunAndVerify({
  active,
  projectName,
  projectRevision,
  files,
  activeFile,
  api,
  openFile,
  refreshFiles,
  notify,
  runTerminalCommand,
}: RunAndVerifyProps) {
  const [launchPath, setLaunchPath] = useState<string | null>(null);
  const [launchDoc, setLaunchDoc] = useState<LaunchJsonParseResult | undefined>(undefined);
  const [tasksPath, setTasksPath] = useState<string | null>(null);
  const [tasksDoc, setTasksDoc] = useState<TasksJsonParseResult | undefined>(undefined);
  const [tomlText, setTomlText] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [showAutomatic, setShowAutomatic] = useState(true);
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [creatingLaunch, setCreatingLaunch] = useState(false);

  const [openVerify, setOpenVerify] = useState(true);
  const [openPex, setOpenPex] = useState(true);
  const [openSim, setOpenSim] = useState(true);
  const [openCustom, setOpenCustom] = useState(true);
  const [openEvidence, setOpenEvidence] = useState(false);

  const existingLaunchPath = useMemo(
    () => LAUNCH_CANDIDATES.find((candidate) => files.includes(candidate)) ?? null,
    [files],
  );
  const hasTasksFile = useMemo(() => files.includes(".vscode/tasks.json"), [files]);

  const reloadMetadata = useCallback(async () => {
    const manifestPromise = files.includes("texsys.toml")
      ? api<FilePreview>(`/api/file?path=${encodeURIComponent("texsys.toml")}`)
          .then((res) => (typeof res.content === "string" ? res.content : ""))
          .catch(() => "")
      : Promise.resolve("");

    const tasksPromise = api<FilePreview>(
      `/api/file?path=${encodeURIComponent(".vscode/tasks.json")}`,
    )
      .then((res) =>
        typeof res.content === "string"
          ? { path: ".vscode/tasks.json", parsed: parseTasksJson(res.content) }
          : null,
      )
      .catch(() => null);

    const candidate = existingLaunchPath ?? ".vscode/launch.json";
    const launchPromise = api<FilePreview>(`/api/file?path=${encodeURIComponent(candidate)}`)
      .then((res) =>
        typeof res.content === "string"
          ? { path: candidate, parsed: parseLaunchJson(res.content) }
          : null,
      )
      .catch(async () => {
        if (candidate === ".vscode/launch.json") {
          try {
            const alt = await api<FilePreview>(
              `/api/file?path=${encodeURIComponent(".texsys/launch.json")}`,
            );
            if (typeof alt.content === "string") {
              return { path: ".texsys/launch.json", parsed: parseLaunchJson(alt.content) };
            }
          } catch {
            // Neither .vscode/launch.json nor .texsys/launch.json exists yet.
          }
        }
        return null;
      });

    const [manifest, tasks, launch] = await Promise.all([
      manifestPromise,
      tasksPromise,
      launchPromise,
    ]);
    setTomlText(manifest);
    if (tasks) {
      setTasksPath(tasks.path);
      setTasksDoc(tasks.parsed);
    } else {
      setTasksPath(null);
      setTasksDoc(undefined);
    }
    if (launch) {
      setLaunchPath(launch.path);
      setLaunchDoc(launch.parsed);
    } else {
      setLaunchPath(null);
      setLaunchDoc(undefined);
    }
  }, [api, existingLaunchPath, files, hasTasksFile]);

  useEffect(() => {
    if (!active) return;
    void reloadMetadata();
  }, [active, projectRevision, reloadMetadata]);

  const autoItems = useMemo(
    () => discoverAutomaticConfigs(files, tomlText, { activeFile }),
    [files, tomlText, activeFile],
  );
  const allItems = useMemo(
    () => resolveRunItems(tasksDoc, launchDoc, autoItems, { activeFile }),
    [tasksDoc, launchDoc, autoItems, activeFile],
  );

  useEffect(() => {
    if (!allItems.length) {
      setSelectedId("");
      return;
    }
    if (!allItems.some((item) => item.id === selectedId)) {
      setSelectedId(allItems[0].id);
    }
  }, [allItems, selectedId]);

  const selectedItem = useMemo(
    () => allItems.find((item) => item.id === selectedId) ?? allItems[0],
    [allItems, selectedId],
  );

  const evidenceFiles = useMemo(() => discoverEvidenceFiles(files), [files]);

  const executeItem = useCallback(
    (item: ResolvedRunItem | undefined) => {
      if (!item || !item.command.trim()) {
        notify(t("没有可执行的运行配置"), true);
        return;
      }
      setSelectedId(item.id);
      const record: RunRecord = {
        id: `${Date.now()}-${Math.random().toString(36).slice(2, 7)}`,
        itemId: item.id,
        name: item.name,
        category: item.category,
        badge: item.badge,
        command: item.command,
        startedAt: new Date().toLocaleTimeString(),
        revision: projectRevision,
        state: "dispatched",
        artifactHints: item.artifactHints,
      };
      setRuns((previous) => [record, ...previous].slice(0, 20));
      setOpenEvidence(true);
      outputStore.append("texsys-cli", `▶ ${item.name} (${item.source})\n$ ${item.command}`, {
        level: "info",
        timestamp: true,
      });
      runTerminalCommand(item.command);
    },
    [notify, projectRevision, runTerminalCommand],
  );

  const openOrCreateTasksJson = useCallback(async () => {
    if (tasksPath) {
      openFile(tasksPath);
      return;
    }
    if (creatingLaunch) return;
    setCreatingLaunch(true);
    try {
      await api("/api/file", { action: "mkdir", path: ".vscode" }).catch(() => undefined);
      const content = generateDefaultTasksJson(autoItems, projectName);
      await api<FilePreview>("/api/file", {
        action: "create_text",
        path: ".vscode/tasks.json",
        content,
      });
      setTasksPath(".vscode/tasks.json");
      setTasksDoc(parseTasksJson(content));
      refreshFiles();
      openFile(".vscode/tasks.json");
      notify(t("已创建 .vscode/tasks.json"));
    } catch (error) {
      notify(String(error), true);
    } finally {
      setCreatingLaunch(false);
    }
  }, [api, autoItems, creatingLaunch, notify, openFile, projectName, refreshFiles, tasksPath]);

  const openOrCreateLaunchJson = useCallback(async () => {
    if (launchPath) {
      openFile(launchPath);
      return;
    }
    if (creatingLaunch) return;
    setCreatingLaunch(true);
    try {
      await api("/api/file", { action: "mkdir", path: ".vscode" }).catch(() => undefined);
      const content = generateDefaultLaunchJson(autoItems, projectName);
      await api<FilePreview>("/api/file", {
        action: "create_text",
        path: ".vscode/launch.json",
        content,
      });
      setLaunchPath(".vscode/launch.json");
      setLaunchDoc(parseLaunchJson(content));
      refreshFiles();
      openFile(".vscode/launch.json");
      notify(t("已创建 .vscode/launch.json"));
    } catch (error) {
      notify(String(error), true);
    } finally {
      setCreatingLaunch(false);
    }
  }, [api, autoItems, creatingLaunch, launchPath, notify, openFile, projectName, refreshFiles]);

  const remainingAutoItems = useMemo(
    () => allItems.filter((item) => item.source === "auto"),
    [allItems],
  );
  const verifyItems = useMemo(
    () => allItems.filter((item) => item.category === "physical-verification"),
    [allItems],
  );
  const pexItems = useMemo(() => allItems.filter((item) => item.category === "pex"), [allItems]);
  const simItems = useMemo(
    () => allItems.filter((item) => item.category === "simulation"),
    [allItems],
  );
  const customItems = useMemo(
    () => allItems.filter((item) => item.category === "custom"),
    [allItems],
  );

  const renderItemList = (items: readonly ResolvedRunItem[], emptyLabel: string) => {
    if (!items.length) return <div className="run-verify-empty">{emptyLabel}</div>;
    return (
      <div className="run-verify-list">
        {items.map((item) => (
          <div
            key={item.id}
            className={`run-verify-row${selectedItem?.id === item.id ? " is-selected" : ""}`}
            onClick={() => setSelectedId(item.id)}
            onDoubleClick={() => executeItem(item)}
            title={`${item.name}\n$ ${item.command}`}
          >
            <span className="run-verify-badge" data-badge={item.badge}>
              {item.badge}
            </span>
            <div className="run-verify-row-main">
              <span className="run-verify-row-title">{item.name}</span>
              {item.description && (
                <span className="run-verify-row-sub">{t(item.description)}</span>
              )}
            </div>
            {item.source === "tasks.json" && (
              <span className="run-verify-source-tag" title={t("来自 tasks.json")}>
                {t("任务")}
              </span>
            )}
            {item.source === "launch.json" && (
              <span className="run-verify-source-tag" title={t("来自 launch.json")}>
                {t("配置")}
              </span>
            )}
            <button
              type="button"
              className="run-verify-row-run"
              aria-label={t("运行 {0}", { 0: item.name })}
              title={t("运行 {0}", { 0: item.name })}
              onClick={(event) => {
                event.stopPropagation();
                executeItem(item);
              }}
            >
              <Icon name="play" size={13} />
            </button>
          </div>
        ))}
      </div>
    );
  };

  // VS Code Run and Debug welcome screen when no launch.json exists and user has not expanded automatic configs,
  // or when the directory has no discoverable configurations yet.
  if ((!launchPath && !tasksPath && !showAutomatic) || allItems.length === 0) {
    return (
      <div className="run-verify-root">
        <SideWelcomeGuide
          blocks={[
            {
              kind: "text",
              content: (
                <>
                  <button
                    type="button"
                    className="side-welcome-doc-link"
                    onClick={() => {
                      if (activeFile) openFile(activeFile);
                      else if (files[0]) openFile(files[0]);
                    }}
                  >
                    {t("打开文件")}
                  </button>
                  {t("即可运行物理验证、寄生提取或高精度仿真。")}
                </>
              ),
            },
            {
              kind: "button",
              label: t("运行与验证"),
              primary: true,
              disabled: !selectedItem,
              onClick: () => executeItem(selectedItem),
            },
            {
              kind: "text",
              content: (
                <>
                  {t("要自定义运行与验证配置，请")}
                  <button
                    type="button"
                    className="side-welcome-doc-link"
                    disabled={creatingLaunch}
                    onClick={() => void openOrCreateLaunchJson()}
                  >
                    {t("创建 launch.json 文件")}
                  </button>
                  {t("。")}
                </>
              ),
            },
            ...(autoItems.length > 0
              ? [
                  {
                    kind: "button" as const,
                    label: t("显示自动发现的工程验证配置"),
                    primary: true,
                    onClick: () => setShowAutomatic(true),
                  },
                ]
              : []),
          ]}
        />
      </div>
    );
  }

  const panes: SidePaneDescriptor[] = [
    {
      id: "run-physical-verification",
      title: t("物理验证 (DRC / LVS / RC)"),
      badge: verifyItems.length || undefined,
      open: openVerify,
      onOpenChange: setOpenVerify,
      defaultWeight: 1.2,
      body: renderItemList(verifyItems, t("未发现物理验证配置")),
    },
    {
      id: "run-pex",
      title: t("寄生提取与后仿 (PEX)"),
      badge: pexItems.length || undefined,
      open: openPex,
      onOpenChange: setOpenPex,
      defaultWeight: 0.9,
      body: renderItemList(pexItems, t("未发现寄生提取配置")),
    },
    {
      id: "run-simulation",
      title: t("综合与高精度仿真"),
      badge: simItems.length || undefined,
      open: openSim,
      onOpenChange: setOpenSim,
      defaultWeight: 1.1,
      body: renderItemList(simItems, t("未发现综合或仿真工况")),
    },
    ...(customItems.length > 0
      ? [
          {
            id: "run-custom",
            title: t("自定义配置 (launch.json)"),
            badge: customItems.length,
            open: openCustom,
            onOpenChange: setOpenCustom,
            defaultWeight: 0.8,
            body: renderItemList(customItems, t("无自定义配置")),
          } satisfies SidePaneDescriptor,
        ]
      : []),
    {
      id: "run-evidence",
      title: t("运行记录与证据"),
      badge: runs.length + evidenceFiles.length || undefined,
      open: openEvidence,
      onOpenChange: setOpenEvidence,
      preferredHeight: 150,
      body: (
        <div className="run-verify-list">
          {runs.length > 0 && (
            <>
              <div className="run-verify-subgroup-label">{t("最近运行")}</div>
              {runs.map((run) => {
                const stale = Boolean(
                  projectRevision && run.revision && run.revision !== projectRevision,
                );
                return (
                  <div
                    key={run.id}
                    className="run-verify-row"
                    title={`${run.command}\n${run.startedAt}`}
                    onClick={() => {
                      const target = allItems.find((item) => item.id === run.itemId);
                      if (target) setSelectedId(target.id);
                    }}
                  >
                    <span className="run-verify-badge" data-badge={run.badge}>
                      {run.badge}
                    </span>
                    <div className="run-verify-row-main">
                      <span className="run-verify-row-title">{run.name}</span>
                      <span className="run-verify-row-sub">{run.startedAt}</span>
                    </div>
                    <span className={`run-verify-status-pill ${stale ? "is-stale" : "is-fresh"}`}>
                      {stale ? t("已过期") : t("当前")}
                    </span>
                  </div>
                );
              })}
            </>
          )}
          {evidenceFiles.length > 0 && (
            <>
              <div className="run-verify-subgroup-label">{t("签核与仿真产物")}</div>
              {evidenceFiles.map((filePath) => (
                <div
                  key={filePath}
                  className="run-verify-row"
                  title={filePath}
                  onClick={() => openFile(filePath)}
                >
                  <Icon name="file" size={13} />
                  <div className="run-verify-row-main">
                    <span className="run-verify-row-title">{filePath.split("/").pop()}</span>
                    <span className="run-verify-row-sub">{filePath}</span>
                  </div>
                </div>
              ))}
            </>
          )}
          {runs.length === 0 && evidenceFiles.length === 0 && (
            <div className="run-verify-empty">{t("尚无运行记录或构建产物")}</div>
          )}
        </div>
      ),
    },
  ];

  return (
    <div className="run-verify-root">
      <div className="run-verify-launchbar">
        <button
          type="button"
          className="run-verify-play"
          aria-label={t("开始运行")}
          title={selectedItem ? `${t("开始运行")}: ${selectedItem.name}` : t("开始运行")}
          disabled={!selectedItem}
          onClick={() => executeItem(selectedItem)}
        >
          <Icon name="play" size={15} />
        </button>
        <select
          className="run-verify-select"
          aria-label={t("选择运行与验证配置")}
          value={selectedItem?.id ?? ""}
          onChange={(event) => setSelectedId(event.target.value)}
        >
          {tasksDoc && tasksDoc.tasks.length > 0 && (
            <optgroup label={tasksPath ?? t("tasks.json 任务")}>
              {allItems
                .filter((item) => item.source === "tasks.json")
                .map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
            </optgroup>
          )}
          {launchDoc && launchDoc.configurations.length > 0 && (
            <optgroup label={launchPath ?? t("launch.json 配置")}>
              {allItems
                .filter((item) => item.source === "launch.json")
                .map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
            </optgroup>
          )}
          {remainingAutoItems.length > 0 && (
            <optgroup label={t("自动发现的工程验证")}>
              {remainingAutoItems.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </optgroup>
          )}
        </select>
        <button
          type="button"
          className="run-verify-gear"
          aria-label={
            tasksPath
              ? t("打开 tasks.json")
              : launchPath
                ? t("打开 launch.json")
                : t("创建 tasks.json 文件")
          }
          title={
            tasksPath
              ? t("打开 tasks.json")
              : launchPath
                ? t("打开 launch.json")
                : t("创建 tasks.json 文件")
          }
          onClick={() =>
            void (tasksPath || !launchPath ? openOrCreateTasksJson() : openOrCreateLaunchJson())
          }
        >
          <Icon name="settings" size={14} />
        </button>
      </div>

      {tasksDoc?.error ? (
        <div className="run-verify-hint-strip is-error">
          <span>{t("tasks.json 解析错误")}</span>
          <button
            type="button"
            className="run-verify-inline-link"
            onClick={() => tasksPath && openFile(tasksPath)}
          >
            {t("打开修复")}
          </button>
        </div>
      ) : launchDoc?.error ? (
        <div className="run-verify-hint-strip is-error">
          <span>{t("launch.json 解析错误")}</span>
          <button
            type="button"
            className="run-verify-inline-link"
            onClick={() => launchPath && openFile(launchPath)}
          >
            {t("打开修复")}
          </button>
        </div>
      ) : !tasksPath && !launchPath ? (
        <div className="run-verify-hint-strip">
          <span>{t("兼容 VS Code tasks.json / launch.json")}</span>
          <button
            type="button"
            className="run-verify-inline-link"
            disabled={creatingLaunch}
            onClick={() => void openOrCreateTasksJson()}
          >
            {t("创建 tasks.json 文件")}
          </button>
        </div>
      ) : null}

      <div className="run-verify-panes">
        <SidePaneContainer panes={panes} />
      </div>
    </div>
  );
}
