import React, { useId, useLayoutEffect, useRef } from "react";
import { t } from "../i18n";
import { Icon } from "../ui";

const ACCESS_AREAS = [
  [
    "folder",
    "文件和文件夹",
    "读取、创建、修改或删除运行智能体的账户能访问的文件，包括工作区以外的文件。",
  ],
  ["terminal", "终端命令", "以运行智能体的账户执行终端命令、安装软件或更改设置。"],
  ["globe", "互联网", "访问网站，并通过网络发送和接收数据。"],
] as const;

export function FullAccessWarning({
  onCancel,
  onConfirm,
  onLearnMore,
}: {
  onCancel: () => void;
  onConfirm: () => void;
  onLearnMore: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const titleId = useId();
  const descriptionId = useId();

  useLayoutEffect(() => {
    dialog.current?.showModal();
    cancelButton.current?.focus();
  }, []);

  return (
    <dialog
      ref={dialog}
      className="ag-access-warning"
      role="alertdialog"
      aria-modal="true"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      onCancel={(event) => {
        event.preventDefault();
        onCancel();
      }}
    >
      <h2 id={titleId}>
        <Icon name="warning" size={17} />
        {t("要开启完全访问权限吗？")}
      </h2>
      <p id={descriptionId}>{t("开启后，智能体可以在不请求批准的情况下执行以下操作：")}</p>
      <ul>
        {ACCESS_AREAS.map(([icon, label, description]) => (
          <li key={icon}>
            <Icon name={icon} size={18} />
            <span>
              <span className="ag-access-label">{t(label)}</span>
              <span className="ag-access-detail">{t(description)}</span>
            </span>
          </li>
        ))}
      </ul>
      <p className="ag-access-risk">
        {t("这可能导致数据丢失或泄露。你可以随时切回「请求批准」。")}
        <button type="button" className="ag-permission-help-link" onClick={onLearnMore}>
          {t("了解更多")}
        </button>
      </p>
      <div className="ag-access-actions">
        <button ref={cancelButton} type="button" className="ag-button" onClick={onCancel}>
          {t("取消")}
        </button>
        <button type="button" className="ag-button is-danger" onClick={onConfirm}>
          <Icon name="warning" size={14} />
          {t("确认开启")}
        </button>
      </div>
    </dialog>
  );
}
