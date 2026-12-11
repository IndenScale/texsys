import React, { Component } from "react";
import { Empty } from "./ui";
import { t } from "./i18n";

export class WorkbenchBoundary extends Component<
  { children: React.ReactNode; fallback?: React.ReactNode },
  { error: string }
> {
  state = { error: "" };
  static getDerivedStateFromError(error: Error) {
    return { error: error.message };
  }
  render() {
    return this.state.error
      ? (this.props.fallback ?? (
          <Empty title={t("工作台暂时无法显示")}>
            {this.state.error}
            {t("。请刷新项目，检查输入和插件诊断。")}
          </Empty>
        ))
      : this.props.children;
  }
}
