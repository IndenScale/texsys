import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  resolveDesign,
  type DesignEditRequest,
  type DesignIndex,
  type DesignSelection,
} from "./DesignNavigation";
import {
  canInstantiateTemplate,
  designSourcePrefix,
  instantiateTemplateRequest,
} from "./design-instantiation";
import { localizeError, t, useLocale } from "./i18n";
import {
  LAYOUT_DEFINITION_DRAG,
  LAYOUT_OCCURRENCE_DRAG,
  detach,
  moveTo,
  ownership,
  parseLayout,
  placeAt,
  removePlacement,
  resolvePoses,
  serializeLayout,
  snap,
  updatePlacement,
  type Freedom,
  type LayoutDocument,
  type LayoutState,
  type Placement,
  type Pose,
} from "./layout-model";
import { Empty, Icon } from "./ui";
import {
  CanvasButton,
  GRID,
  LAYOUT_ROW_DRAG,
  LayoutCanvas,
  type CanvasActions,
} from "./LayoutCanvas";
import "./layout-editor.css";

type Point = [number, number];
type NewInstance = { definition: string; name: string; point: Point };
type History = { current: string; past: string[]; future: string[] };

const stateLabels: Record<LayoutState, string> = {
  fixed: "固定",
  partial: "部分定位",
  unplaced: "未放置",
};
const ownershipLabels = { manual: "手工", generated: "生成", detached: "已脱离" } as const;
const freedoms: Freedom[] = ["x", "y", "z", "rotation"];

function NumberField({
  label,
  value,
  step,
  disabled,
  onCommit,
}: {
  label: string;
  value: number;
  step: number;
  disabled?: boolean;
  onCommit: (value: number) => void;
}) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const commit = () => {
    const parsed = Number(text);
    if (text.trim() !== "" && Number.isFinite(parsed) && parsed !== value) onCommit(parsed);
    else setText(String(value));
  };
  return (
    <label className="layout-editor-field">
      <span>{label}</span>
      <input
        type="number"
        step={step}
        value={text}
        disabled={disabled}
        onChange={(event) => setText(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            event.currentTarget.blur();
          }
          if (event.key === "Escape") setText(String(value));
        }}
      />
    </label>
  );
}

export function LayoutEditor({
  path,
  value,
  onChange,
  onFocus,
  index,
  openDesign,
  openSource,
  editDesign,
  readBuffer,
  notify,
}: {
  path: string;
  value: string;
  onChange: (content: string) => void;
  onFocus?: () => void;
  index?: DesignIndex;
  openDesign?: (selection: DesignSelection) => void;
  openSource?: () => void;
  editDesign?: (request: DesignEditRequest) => Promise<void>;
  readBuffer?: () => string | undefined;
  notify?: (message: string, error?: boolean) => void;
}) {
  useLocale();
  const parsed = useMemo(() => parseLayout(value), [value]);
  const document = parsed.document;
  const canvas = useRef<CanvasActions>(null);
  const [selected, setSelected] = useState("");
  const [snapOn, setSnapOn] = useState(true);
  const [showInspector, setShowInspector] = useState<boolean>();
  const [message, setMessage] = useState("");
  const [proposal, setProposal] = useState<NewInstance>();
  const [busy, setBusy] = useState(false);
  const [pendingDefinitions, setPendingDefinitions] = useState<Record<string, string>>({});
  const inspector = useRef<HTMLElement>(null);
  useEffect(() => {
    if (inspector.current) inspector.current.scrollTop = 0;
  }, [selected, proposal?.definition]);
  const running = useRef(false);
  const mounted = useRef(true);
  const buffer = useRef(value);
  buffer.current = value;
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  const heldArrow = useRef<{ key: string; name: string; content: string } | undefined>(undefined);
  const history = useRef<History>({ current: value, past: [], future: [] });
  const [, updateHistory] = useState(0);
  const inspectorState = showInspector === undefined ? "auto" : showInspector ? "open" : "closed";

  const sourcePrefix = index ? designSourcePrefix(index) : "";
  const componentKey = useMemo(() => {
    if (!document) return "";
    const key = sourcePrefix + document.component;
    if (index?.definitions[key]) return key;
    if (index?.definitions["./" + key]) return "./" + key;
    return key;
  }, [document, index, sourcePrefix]);
  const owner = index?.definitions[componentKey];
  const instances = useMemo(
    () => new Map(owner?.instances.map((item) => [item.name, item])),
    [owner],
  );
  useEffect(() => {
    if (Object.keys(pendingDefinitions).some((name) => instances.has(name))) {
      setPendingDefinitions((previous) =>
        Object.fromEntries(Object.entries(previous).filter(([name]) => !instances.has(name))),
      );
    }
  }, [instances, pendingDefinitions]);
  const instanceNames = [...instances.keys()];
  const names = [...new Set([...instanceNames, ...Object.keys(document?.placements ?? {})])].sort(
    (left, right) => left.localeCompare(right, undefined, { numeric: true }),
  );
  const info = (name: string) => {
    const instance = instances.get(name);
    const created = Object.hasOwn(pendingDefinitions, name) ? pendingDefinitions[name] : undefined;
    const key = instance?.definition ?? created;
    const definition = key ? index?.definitions[key] : undefined;
    const envelope = definition?.envelope_m;
    return {
      known: !!instance || !!created || !owner,
      label: definition?.module_package?.name ?? definition?.name ?? instance?.type,
      footprint: envelope ? ([envelope[0], envelope[1]] as const) : undefined,
    };
  };
  const poses = useMemo(
    () => (document ? resolvePoses(document) : new Map<string, Pose>()),
    [document],
  );
  if (!document)
    return (
      <Empty
        title={t("无法以布局编辑器显示此文件")}
        action={
          openSource ? (
            <button type="button" className="core-design-source" onClick={openSource}>
              {t("使用文本编辑器")}
            </button>
          ) : undefined
        }
      >
        {t("布局源需要有效的 JSON 和 schema_version 1 的字段。")}
      </Empty>
    );

  const displayedDoc = document;
  const availableHistory = history.current.current === value ? history.current : undefined;
  function commit(next: LayoutDocument, previous = value, continueGesture = false) {
    const content = serializeLayout(next);
    if (content === previous) return content;
    const past = history.current.current === previous ? history.current.past : [];
    history.current = {
      current: content,
      past: continueGesture ? past : [...past.slice(-49), previous],
      future: [],
    };
    updateHistory((n) => n + 1);
    onChange(content);
    return content;
  }
  function navigateHistory(redo: boolean) {
    if (!availableHistory) return;
    const { past, future } = availableHistory;
    const next = redo ? future.at(-1) : past.at(-1);
    if (next === undefined) return;
    history.current = redo
      ? { current: next, past: [...past, value], future: future.slice(0, -1) }
      : { current: next, past: past.slice(0, -1), future: [...future, value] };
    updateHistory((n) => n + 1);
    onChange(next);
    setMessage("");
  }
  const record = selected ? document.placements[selected] : undefined;
  const center = (): Point => canvas.current?.center() ?? [0, 0];
  const selectItem = (name: string) => {
    setSelected(name);
    setMessage("");
    if (!running.current) setProposal(undefined);
  };
  const placed = names.filter((name) => poses.has(name));
  const unplaced = names.filter((name) => !poses.has(name));
  const occurrenceOf = (name: string) =>
    index && componentKey === index.root ? { occurrence: [name] } : undefined;
  const templates =
    index?.library.filter((item) => canInstantiateTemplate(index, item.definition, componentKey)) ??
    [];
  // The structured SDL operation addresses the root component of one writable source file.
  const canCreate = Boolean(
    editDesign &&
    owner &&
    index &&
    (index.root === componentKey ||
      index.library.some(
        (item) => item.definition === componentKey && !item.source && item.kind !== "models",
      )),
  );

  function placeName(name: string, point: Point) {
    selectItem(name);
    if (poses.has(name)) {
      canvas.current?.locate(name);
      setMessage(t("{0} 已在此布局中。拖动图上的实例可调整位置。", { 0: name }));
      return;
    }
    commit(placeAt(displayedDoc, name, ...point));
  }
  function startProposal(key: string, point: Point) {
    if (running.current) return;
    if (!canCreate || (key && !templates.some((item) => item.definition === key))) {
      setMessage(t("请在项目根部件的布局中使用项目库或已锁定的母版。"));
      return;
    }
    const stem = index?.definitions[key]?.name ?? "";
    let suffix = 1;
    while (names.includes(stem + "-" + suffix)) suffix++;
    setSelected("");
    setShowInspector(true);
    setMessage("");
    setProposal({ definition: key, name: stem ? stem + "-" + suffix : "", point });
  }
  async function instantiate() {
    if (!proposal || !editDesign || !canCreate || running.current || !index) return;
    const { definition: key, point } = proposal;
    const name = proposal.name.trim(),
      def = index.definitions[key];
    if (!def || !templates.some((item) => item.definition === key)) return;
    if (!/^[A-Za-z][A-Za-z0-9_-]*$/.test(name) || names.includes(name)) {
      setMessage(t("请输入未使用的实例标识。以英文字母开头，可含数字、短横线和下划线。"));
      return;
    }
    const request = instantiateTemplateRequest(index, key, componentKey, name);
    running.current = true;
    setBusy(true);
    setMessage("");
    try {
      await editDesign(request);
      // A split editor may have changed this buffer while the checked SDL edit was running.
      const latest = readBuffer ? readBuffer() : buffer.current;
      const doc = latest === undefined ? undefined : parseLayout(latest).document;
      if (!doc || doc.component !== displayedDoc.component || doc.placements[name]) {
        const msg = t("项目已创建 {0}。布局已关闭或发生变更，可从项目实例库将它放回布局。", {
          0: name,
        });
        notify?.(msg);
        if (mounted.current) setMessage(msg);
      } else {
        const next = placeAt(doc, name, ...point);
        if (mounted.current) {
          // The project index refresh may finish after this edit has been acknowledged.
          setPendingDefinitions((previous) => ({ ...previous, [name]: key }));
          commit(next, latest);
          setSelected(name);
        } else onChange(serializeLayout(next));
      }
      if (mounted.current) setProposal(undefined);
    } catch (error) {
      const msg = localizeError(error instanceof Error ? error.message : String(error));
      if (mounted.current) setMessage(msg);
      else notify?.(msg, true);
    } finally {
      running.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  function drop(transfer: DataTransfer, point: Point) {
    if (running.current) return;
    const key = transfer.getData(LAYOUT_DEFINITION_DRAG);
    if (key) {
      startProposal(key, point);
      return;
    }
    const local = transfer.getData(LAYOUT_ROW_DRAG);
    if (local) {
      try {
        const row = JSON.parse(local);
        if (row.path === path && row.component === componentKey && names.includes(row.name))
          placeName(row.name, point);
        else
          setMessage(t("只能放置 {0} 的直接实例。", { 0: owner?.name ?? displayedDoc.component }));
      } catch {
        setMessage(t("无法读取拖入的实例。"));
      }
      return;
    }
    const occurrence = transfer.getData(LAYOUT_OCCURRENCE_DRAG);
    if (!occurrence) return;
    const parts = occurrence.split("."),
      name = parts.at(-1) ?? "";
    const parent =
      parts.length === 1
        ? index?.root
        : index && resolveDesign(index, { occurrence: parts.slice(0, -1) })?.key;
    if (parent !== componentKey || !instanceNames.includes(name)) {
      setMessage(t("只能放置 {0} 的直接实例。", { 0: owner?.name ?? displayedDoc.component }));
      return;
    }
    placeName(name, point);
  }
  function commitMove(name: string, x: number, y: number, continueGesture = false) {
    const content = commit(moveTo(displayedDoc, name, x, y), value, continueGesture);
    if (displayedDoc.placements[name]?.origin)
      setMessage(t("{0} 已脱离生成器，此后由手工维护。", { 0: name }));
    return content;
  }
  const rows = (items: string[]) =>
    items.map((name) => {
      const placement = document.placements[name];
      const kind = placement ? ownership(placement) : undefined;
      const details = info(name);
      return (
        <li key={name}>
          <button
            type="button"
            className={`layout-editor-row${selected === name ? " selected" : ""}`}
            aria-pressed={selected === name}
            title={[name, details.label].filter(Boolean).join(" · ")}
            draggable={details.known}
            onDragStart={(event) => {
              event.dataTransfer.setData(
                LAYOUT_ROW_DRAG,
                JSON.stringify({ path, component: componentKey, name }),
              );
              event.dataTransfer.effectAllowed = "copy";
            }}
            onClick={() => {
              selectItem(name);
              if (poses.has(name)) canvas.current?.locate(name);
            }}
          >
            <span
              className={"layout-row-mark" + (poses.has(name) ? " placed" : "")}
              aria-hidden="true"
            />
            <span className="layout-editor-row-name">{name}</span>
            {details.label && <span className="layout-editor-row-detail">{details.label}</span>}
            {!details.known && <span className="layout-editor-badge bad">{t("未知实例")}</span>}
            {kind && kind !== "manual" && (
              <span className={`layout-editor-badge ${kind}`}>{t(ownershipLabels[kind])}</span>
            )}
          </button>
          {!poses.has(name) && details.known && (
            <button
              type="button"
              className="layout-editor-row-action"
              title={t("放置到视图中心")}
              onClick={() => placeName(name, center())}
            >
              {t("放置")}
            </button>
          )}
        </li>
      );
    });

  const canUnplace = () => {
    const children = Object.entries(document.placements)
      .filter(([, item]) => item.relative_to === selected)
      .map(([name]) => name);
    if (!children.length) return true;
    setMessage(t("请先调整相对于 {0} 定位的实例：{1}。", { 0: selected, 1: children.join(", ") }));
    return false;
  };
  const change = (update: Partial<Placement>) => {
    if (!selected || (update.state === "unplaced" && !canUnplace())) return;
    commit(updatePlacement(document, selected, update));
  };

  const keyboard = (event: React.KeyboardEvent<SVGSVGElement>) => {
    const step = event.shiftKey ? 1 : 0.1;
    const moves: Record<string, Point> = {
      ArrowLeft: [-step, 0],
      ArrowRight: [step, 0],
      ArrowUp: [0, step],
      ArrowDown: [0, -step],
    };
    const delta = moves[event.key],
      pose = poses.get(selected);
    if (delta && pose) {
      event.preventDefault();
      const held = heldArrow.current;
      const continuing =
        event.repeat && held?.key === event.key && held.name === selected && held.content === value;
      const content = commitMove(selected, pose.x + delta[0], pose.y + delta[1], continuing);
      heldArrow.current = { key: event.key, name: selected, content };
    } else if ((event.key === "Delete" || event.key === "Backspace") && record) {
      event.preventDefault();
      change({ state: "unplaced" });
    } else if (event.key === "Escape") selectItem("");
  };
  return (
    <section
      className={`layout-editor inspector-${inspectorState}`}
      aria-label={t("布局编辑器")}
      onFocus={onFocus}
      onBlur={() => {
        heldArrow.current = undefined;
      }}
      onKeyUp={(event) => {
        if (event.key === heldArrow.current?.key) heldArrow.current = undefined;
      }}
      onKeyDown={(event) => {
        if (
          (event.target as Element).closest("input,select,textarea") ||
          !(event.ctrlKey || event.metaKey)
        )
          return;
        const key = event.key.toLowerCase();
        if (key === "z" || key === "y") {
          event.preventDefault();
          event.stopPropagation();
          navigateHistory(key === "y" || event.shiftKey);
        }
      }}
    >
      <div className="layout-editor-toolbar">
        <span className="layout-view-icon">
          <Icon name="layers" size={19} />
        </span>
        <div className="layout-editor-heading">
          <strong>{t("平面布置")}</strong>
          <span title={document.component}>{document.frame.reference}</span>
        </div>
        <div className="layout-editor-toolgroup">
          <CanvasButton
            label={t("撤销布局编辑")}
            icon="undo"
            disabled={!availableHistory?.past.length}
            onClick={() => navigateHistory(false)}
          />
          <span className="layout-redo">
            <CanvasButton
              label={t("重做布局编辑")}
              icon="undo"
              disabled={!availableHistory?.future.length}
              onClick={() => navigateHistory(true)}
            />
          </span>
        </div>
        <button
          type="button"
          className="layout-snap-button"
          aria-pressed={snapOn}
          title={t("拖动摆放，方向键微调，按住 Alt 关闭 {0} m 吸附", { 0: GRID })}
          onClick={() => setSnapOn(!snapOn)}
        >
          <Icon name="grid" size={15} />
          <span>{t("吸附 {0} m", { 0: GRID })}</span>
        </button>
        <button
          type="button"
          className="layout-editor-tool layout-inspector-toggle"
          aria-label={t("切换布局实例面板")}
          title={t("切换布局实例面板")}
          onClick={(event) => {
            const parent = event.currentTarget.closest(".layout-editor");
            const visible = parent
              ?.querySelector<HTMLElement>(".layout-editor-inspector")
              ?.getClientRects().length;
            setShowInspector(!visible);
          }}
        >
          <Icon name="inspector" size={16} />
        </button>
      </div>
      <div className="layout-editor-body">
        <LayoutCanvas
          actions={canvas}
          document={document}
          poses={poses}
          info={info}
          selected={selected}
          select={selectItem}
          commitMove={commitMove}
          keyboard={keyboard}
          drop={drop}
          snapOn={snapOn}
          target={proposal?.point}
          emptyHint={
            names.length
              ? t("将待放置实例拖入平面，或在实例面板中选择「放置」。")
              : t("从母版库拖入第一个设备，或在实例面板中选择「添加母版」。")
          }
        />
        <aside ref={inspector} className="layout-editor-inspector" aria-label={t("布局实例")}>
          <div className="layout-inspector-heading">
            <strong>{t("布局实例")}</strong>
            {canCreate && templates.length > 0 && (
              <button
                type="button"
                className="layout-add-template"
                onClick={() => startProposal(templates[0].definition, center())}
                disabled={busy}
              >
                <Icon name="plus" size={13} />
                {t("添加母版")}
              </button>
            )}
          </div>
          {proposal && (
            <form
              className="layout-proposal"
              onSubmit={(event) => {
                event.preventDefault();
                void instantiate();
              }}
            >
              <label className="layout-editor-field">
                <span>{t("母版")}</span>
                <select
                  value={proposal.definition}
                  disabled={busy}
                  onChange={(event) => startProposal(event.target.value, proposal.point)}
                >
                  {templates.map((item) => (
                    <option key={item.definition} value={item.definition}>
                      {index!.definitions[item.definition].module_package?.name ??
                        index!.definitions[item.definition].name}
                    </option>
                  ))}
                </select>
              </label>
              <label className="layout-editor-field">
                <span>{t("新实例标识")}</span>
                <input
                  value={proposal.name}
                  autoFocus
                  disabled={busy}
                  onChange={(event) => setProposal({ ...proposal, name: event.target.value })}
                />
              </label>
              <div className="layout-editor-grid-fields">
                {(["X", "Y"] as const).map((axis, i) => (
                  <NumberField
                    key={axis}
                    disabled={busy}
                    label={t("{0} 坐标 (m)", { 0: axis })}
                    value={proposal.point[i]}
                    step={GRID}
                    onCommit={(next) =>
                      setProposal(
                        (prev) =>
                          prev && {
                            ...prev,
                            point:
                              i === 0 ? [snap(next), prev.point[1]] : [prev.point[0], snap(next)],
                          },
                      )
                    }
                  />
                ))}
              </div>
              <p className="layout-editor-note">
                {t("创建后实例立即写入项目，坐标随布局文件保存。")}
              </p>
              <div className="layout-editor-actions">
                <button
                  type="submit"
                  className="layout-create"
                  disabled={busy || !proposal.name.trim()}
                >
                  {busy ? t("正在创建实例…") : t("创建并放置")}
                </button>
                <button
                  type="button"
                  className="core-design-source"
                  disabled={busy}
                  onClick={() => {
                    setProposal(undefined);
                    setMessage("");
                  }}
                >
                  {t("取消")}
                </button>
              </div>
            </form>
          )}
          {selected && !proposal && (
            <div className="layout-editor-details">
              <h3>{t("对象属性")}</h3>
              <strong className="layout-selected-id">{selected}</strong>
              {info(selected).label && <p className="layout-editor-note">{info(selected).label}</p>}
              <p className="layout-editor-note">
                {info(selected).footprint
                  ? t("平面尺寸 {0} × {1} m", {
                      0: info(selected).footprint![0],
                      1: info(selected).footprint![1],
                    })
                  : t("尺寸待定，虚线仅标识位置。")}
              </p>
              {record ? (
                <>
                  <label className="layout-editor-field">
                    <span>{t("定位状态")}</span>
                    <select
                      value={record.state}
                      onChange={(event) => change({ state: event.target.value as LayoutState })}
                    >
                      {(Object.keys(stateLabels) as LayoutState[]).map((state) => (
                        <option key={state} value={state}>
                          {t(stateLabels[state])}
                        </option>
                      ))}
                    </select>
                  </label>
                  {record.state !== "unplaced" && record.position && (
                    <>
                      <div className="layout-editor-grid-fields">
                        {(["X", "Y", "Z"] as const).map((axis, axisIndex) => (
                          <NumberField
                            key={axis}
                            label={t("{0} 坐标 (m)", { 0: axis })}
                            step={GRID}
                            value={record.position![axisIndex]}
                            onCommit={(next) => {
                              const position = [...record.position!] as [number, number, number];
                              position[axisIndex] = snap(next);
                              change({ position });
                            }}
                          />
                        ))}
                        <NumberField
                          label={t("旋转 (°)")}
                          step={15}
                          value={record.rotation_deg ?? 0}
                          onCommit={(rotation) => change({ rotation_deg: rotation })}
                        />
                      </div>
                      {record.relative_to && (
                        <p className="layout-editor-note">
                          {t("坐标相对于 {0}。", { 0: record.relative_to })}
                        </p>
                      )}
                      {record.state === "partial" && (
                        <fieldset className="layout-editor-free">
                          <legend>{t("开放自由度")}</legend>
                          {freedoms.map((freedom) => (
                            <label key={freedom}>
                              <input
                                type="checkbox"
                                checked={record.free?.includes(freedom) ?? false}
                                onChange={(event) => {
                                  const free = new Set(record.free ?? []);
                                  if (event.target.checked) free.add(freedom);
                                  else free.delete(freedom);
                                  if (free.size)
                                    change({
                                      free: freedoms.filter((item) => free.has(item)),
                                    });
                                }}
                              />
                              {freedom === "rotation" ? t("旋转") : freedom.toUpperCase()}
                            </label>
                          ))}
                        </fieldset>
                      )}
                    </>
                  )}
                  <p className="layout-editor-note">
                    {record.origin
                      ? t("由 {0} 生成。修改会同时脱离生成器。", { 0: record.origin.generator })
                      : record.detached_from
                        ? t("已脱离 {0}，生成器不再改写此记录。", {
                            0: record.detached_from.generator,
                          })
                        : t("手工记录，生成器不会改写。")}
                  </p>
                  <div className="layout-editor-actions">
                    {record.origin && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => commit(detach(document, selected))}
                      >
                        {t("脱离生成器")}
                      </button>
                    )}
                    {record.state !== "unplaced" && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => change({ state: "unplaced" })}
                      >
                        {t("设为未放置")}
                      </button>
                    )}
                    {!record.origin && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => {
                          if (!canUnplace()) return;
                          commit(removePlacement(document, selected));
                          if (!instanceNames.includes(selected)) setSelected("");
                        }}
                      >
                        {t("删除记录")}
                      </button>
                    )}
                    {openDesign && occurrenceOf(selected) && (
                      <button
                        type="button"
                        className="core-design-source"
                        onClick={() => openDesign(occurrenceOf(selected)!)}
                      >
                        {t("打开实例")}
                      </button>
                    )}
                  </div>
                </>
              ) : (
                <p className="layout-editor-note">{t("此布局尚无该实例的记录。")}</p>
              )}
            </div>
          )}
          <div className="layout-ledger">
            <h3>{t("已放置 · {0}", { 0: placed.length })}</h3>
            <ul>{rows(placed)}</ul>
            <h3>{t("未放置 · {0}", { 0: unplaced.length })}</h3>
            {unplaced.length ? (
              <ul>{rows(unplaced)}</ul>
            ) : (
              <p className="layout-editor-note">{t("全部实例均已放置。")}</p>
            )}
          </div>
        </aside>
      </div>
      <div className="layout-editor-status" role="status">
        <Icon name={message ? "info" : "hand"} size={13} />
        <span title={message || undefined}>
          {message || t("拖动设备调整位置，拖动空白处平移，滚轮缩放。")}
        </span>
        {message && (
          <button type="button" aria-label={t("关闭提示")} onClick={() => setMessage("")}>
            <Icon name="close" size={13} />
          </button>
        )}
      </div>
    </section>
  );
}
