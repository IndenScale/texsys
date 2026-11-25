# 无界面 CI / OCI 容器镜像（Headless Runner）

本目录提供用于无界面执行 System Design Automation 的标准 OCI 容器定义 [Containerfile](Containerfile)，不依赖 Electron、桌面图形会话或 Tex Studio，可直接用于 GitHub Actions `container:`、GitLab CI `image:`、Kubernetes / Argo Workflows 与本地 Docker / Podman。

## 本地构建与无界面运行

```bash
docker build -f integrations/ci/Containerfile -t texsys-headless:local .
docker run --rm -v "$PWD/examples/minimal:/workspace" texsys-headless:local check
docker run --rm -v "$PWD/examples/minimal:/workspace" texsys-headless:local diagnostics --format sarif -o build/diagnostics.sarif
```

## 与 GitHub Actions / GitLab CI 集成

- GitHub Actions 可直接使用仓库内置的 Composite Action：`.github/actions/texsys-verify`，或通过 `texsys ide sync --github-actions` 生成标准工作流。
- GitLab CI 可在 `.gitlab-ci.yml` 中指定构建后的镜像并执行 `texsys lock --check`、`texsys check`、`texsys build` 与 `texsys diagnostics --format sarif -o build/diagnostics.sarif`。
