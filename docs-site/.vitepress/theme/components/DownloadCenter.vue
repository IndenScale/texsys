<script setup lang="ts">
import { computed, ref } from "vue";
import manifest from "../../data/release-manifest.json";

type TrackId = "studio" | "vscode" | "cli" | "mcp";

const activeTrackId = ref<TrackId>("studio");
const copiedKey = ref<string>("");

const tracks = [
  { id: "studio" as const, label: "Tex Studio 桌面端" },
  { id: "vscode" as const, label: "VS Code / Antigravity 扩展" },
  { id: "cli" as const, label: "texsys CLI & 包源" },
  { id: "mcp" as const, label: "AI 智能体（MCP）" },
];

const activeTrack = computed(() => manifest.tracks[activeTrackId.value]);

async function copyBlock(key: string, lines: string[] | string) {
  const text = Array.isArray(lines) ? lines.join("\n") : lines;
  try {
    await navigator.clipboard.writeText(text);
    copiedKey.value = key;
    setTimeout(() => {
      if (copiedKey.value === key) copiedKey.value = "";
    }, 2000);
  } catch {
    copiedKey.value = "";
  }
}
</script>

<template>
  <div class="tx-dl-page">
    <section class="tx-dl-hero">
      <div class="tx-dl-inner">
        <div class="tx-dl-eyebrow">
          <span>版本 {{ manifest.version }}</span>
          <span>·</span>
          <span>{{ manifest.channel }}</span>
          <span>·</span>
          <span>发布日期 {{ manifest.releaseDate }}</span>
        </div>
        <h1>下载与安装 TexSys</h1>
        <p class="tx-dl-lead">
          选择适合你工作流的安装入口：下载内嵌 Python 3.12 的
          <strong>Tex Studio 桌面端安装包</strong>，获取
          <strong>VS Code / Antigravity 扩展（.vsix）</strong>，或通过单行脚本安装无界面
          <strong>texsys CLI</strong> 并直接接入只读静态 <strong>TPM 包源</strong>。
        </p>

        <div class="tx-dl-tabs" role="tablist" aria-label="下载形态切换">
          <button
            v-for="tab in tracks"
            :key="tab.id"
            type="button"
            role="tab"
            :aria-selected="activeTrackId === tab.id"
            class="tx-dl-tab"
            :class="{ active: activeTrackId === tab.id }"
            @click="activeTrackId = tab.id"
          >
            {{ tab.label }}
          </button>
        </div>
      </div>
    </section>

    <section class="tx-dl-content">
      <div class="tx-dl-inner">
        <div class="tx-dl-grid">
          <!-- Main Card -->
          <div class="tx-dl-main">
            <div class="tx-track-header">
              <span class="tx-track-badge">{{ activeTrack.badge }}</span>
              <h2>{{ activeTrack.name }}</h2>
              <p>{{ activeTrack.summary }}</p>
            </div>

            <!-- VS Code VSIX direct download card -->
            <div v-if="activeTrackId === 'vscode'" class="tx-direct-artifact">
              <div class="tx-artifact-info">
                <div class="tx-artifact-name">{{ manifest.tracks.vscode.vsix.filename }}</div>
                <div class="tx-artifact-meta tx-mono-num">
                  大小：{{ manifest.tracks.vscode.vsix.sizeLabel }} · 兼容
                  {{ manifest.tracks.vscode.vsix.engine }}
                </div>
                <div class="tx-artifact-sha tx-mono-num">
                  SHA-256: {{ manifest.tracks.vscode.vsix.sha256 }}
                </div>
              </div>
              <a
                :href="manifest.tracks.vscode.vsix.href"
                download="texsys-vscode-0.1.1.vsix"
                class="tx-download-btn"
              >
                下载 VSIX 安装包
              </a>
            </div>

            <!-- Desktop platform matrix with direct release links -->
            <div v-if="activeTrackId === 'studio'" class="tx-platform-list">
              <div
                v-for="plat in manifest.tracks.studio.platforms"
                :key="plat.id"
                class="tx-platform-row"
                :class="{ verified: plat.status === 'verified-local' }"
              >
                <div class="tx-plat-head">
                  <div>
                    <div class="tx-plat-name">{{ plat.label }}</div>
                    <div class="tx-plat-meta tx-mono-num">
                      {{ plat.filename }} · {{ plat.sizeLabel }}
                    </div>
                  </div>
                  <a :href="plat.href" target="_blank" rel="noopener" class="tx-plat-dl">
                    {{
                      plat.status === "verified-local" ? "GitHub Release 下载 ↗" : "发布包下载 ↗"
                    }}
                  </a>
                </div>
                <div v-if="plat.sha256" class="tx-artifact-sha tx-mono-num">
                  SHA-256: {{ plat.sha256 }}
                </div>
                <div class="tx-plat-note">{{ plat.note }}</div>
              </div>
            </div>

            <!-- CLI static script + wheel bundle + static registry cards -->
            <div v-if="activeTrackId === 'cli'" class="tx-cli-cards">
              <div class="tx-direct-artifact">
                <div class="tx-artifact-info">
                  <div class="tx-artifact-name">{{ manifest.tracks.cli.bundle.filename }}</div>
                  <div class="tx-artifact-meta tx-mono-num">
                    包含核心内核与全套官方能力包（{{ manifest.tracks.cli.bundle.sizeLabel }}）
                  </div>
                  <div class="tx-artifact-sha tx-mono-num">
                    SHA-256: {{ manifest.tracks.cli.bundle.sha256 }}
                  </div>
                </div>
                <div class="tx-btn-group">
                  <a
                    :href="manifest.tracks.cli.scripts.shHref"
                    download="install.sh"
                    class="tx-secondary-dl"
                  >
                    install.sh
                  </a>
                  <a
                    :href="manifest.tracks.cli.scripts.ps1Href"
                    download="install.ps1"
                    class="tx-secondary-dl"
                  >
                    install.ps1
                  </a>
                  <a
                    :href="manifest.tracks.cli.bundle.href"
                    target="_blank"
                    rel="noopener"
                    class="tx-download-btn"
                  >
                    下载 Wheel 包 ↗
                  </a>
                </div>
              </div>
            </div>

            <!-- Install commands -->
            <div class="tx-cmd-card">
              <div class="tx-cmd-head">
                <span>{{
                  activeTrackId === "cli" ? "macOS / Linux 安装命令" : "安装与启动步骤"
                }}</span>
                <button
                  type="button"
                  class="tx-copy-btn"
                  @click="copyBlock('install', activeTrack.installCommands)"
                >
                  {{ copiedKey === "install" ? "已复制" : "复制命令" }}
                </button>
              </div>
              <pre
                class="tx-cmd-pre"
              ><code>{{ activeTrack.installCommands.join("\n") }}</code></pre>
            </div>

            <!-- Windows CLI install card -->
            <div v-if="activeTrackId === 'cli'" class="tx-cmd-card">
              <div class="tx-cmd-head">
                <span>Windows PowerShell 安装命令</span>
                <button
                  type="button"
                  class="tx-copy-btn"
                  @click="copyBlock('wincli', manifest.tracks.cli.windowsCommands)"
                >
                  {{ copiedKey === "wincli" ? "已复制" : "复制命令" }}
                </button>
              </div>
              <pre
                class="tx-cmd-pre"
              ><code>{{ manifest.tracks.cli.windowsCommands.join("\n") }}</code></pre>
            </div>

            <!-- Static TPM Registry card -->
            <div v-if="activeTrackId === 'cli'" class="tx-cmd-card">
              <div class="tx-cmd-head">
                <span>
                  只读静态 TPM 能力包源（已托管
                  {{ manifest.tracks.cli.registry.packageCount }} 个官方包）
                </span>
                <div class="tx-head-links">
                  <a
                    :href="manifest.tracks.cli.registry.indexHref"
                    target="_blank"
                    rel="noopener"
                    class="tx-inline-link"
                  >
                    查看 index.json
                  </a>
                  <button
                    type="button"
                    class="tx-copy-btn"
                    @click="copyBlock('registry', manifest.tracks.cli.registry.sampleCommand)"
                  >
                    {{ copiedKey === "registry" ? "已复制" : "复制命令" }}
                  </button>
                </div>
              </div>
              <pre
                class="tx-cmd-pre"
              ><code>{{ manifest.tracks.cli.registry.sampleCommand }}</code></pre>
            </div>

            <!-- Optional OCI container commands -->
            <div v-if="activeTrackId === 'cli'" class="tx-cmd-card">
              <div class="tx-cmd-head">
                <span>无界面 OCI 容器（Docker / Podman）</span>
                <button
                  type="button"
                  class="tx-copy-btn"
                  @click="copyBlock('container', manifest.tracks.cli.containerCommands)"
                >
                  {{ copiedKey === "container" ? "已复制" : "复制命令" }}
                </button>
              </div>
              <pre
                class="tx-cmd-pre"
              ><code>{{ manifest.tracks.cli.containerCommands.join("\n") }}</code></pre>
            </div>

            <!-- Optional MCP JSON snippet -->
            <div v-if="activeTrackId === 'mcp'" class="tx-cmd-card">
              <div class="tx-cmd-head">
                <span>标准 .vscode/mcp.json 配置模板</span>
                <button
                  type="button"
                  class="tx-copy-btn"
                  @click="copyBlock('mcpjson', manifest.tracks.mcp.mcpConfigJson)"
                >
                  {{ copiedKey === "mcpjson" ? "已复制" : "复制 JSON" }}
                </button>
              </div>
              <pre class="tx-cmd-pre"><code>{{ manifest.tracks.mcp.mcpConfigJson }}</code></pre>
            </div>

            <!-- Quick verification -->
            <div class="tx-cmd-card tx-verify-card">
              <div class="tx-cmd-head">
                <span>安装后快速确认</span>
                <button
                  type="button"
                  class="tx-copy-btn"
                  @click="copyBlock('verify', activeTrack.verifyCommand)"
                >
                  {{ copiedKey === "verify" ? "已复制" : "复制命令" }}
                </button>
              </div>
              <pre class="tx-cmd-pre"><code>{{ activeTrack.verifyCommand }}</code></pre>
            </div>

            <!-- Handoff to corresponding Quickstart tab -->
            <div class="tx-dl-handoff">
              <div class="tx-dl-handoff-copy">
                <div class="tx-dl-handoff-title">安装好了？</div>
                <p class="tx-dl-handoff-desc">
                  直接进入对应的快速入门控制台，5 分钟跑通第一个工程并体验一次真实校核反馈。
                </p>
              </div>
              <a :href="`/docs/?tab=${activeTrackId}`" class="tx-download-btn">
                前往对应快速入门 →
              </a>
            </div>
          </div>

          <!-- Side Column -->
          <aside class="tx-dl-aside">
            <div class="tx-aside-box">
              <h3>前置环境要求</h3>
              <ul>
                <li v-for="req in activeTrack.requirements" :key="req">{{ req }}</li>
              </ul>
            </div>

            <div class="tx-aside-box">
              <h3>校验清单与官方仓库</h3>
              <p>
                全部桌面安装包、CLI 轮子包与静态包源归档均可通过校验清单与
                <code>SHA256SUMS.txt</code> 核对完整性。
              </p>
              <div class="tx-aside-links">
                <a :href="manifest.releaseUrl" target="_blank" rel="noopener">
                  GitHub Release {{ manifest.version }} ↗
                </a>
                <a href="/downloads/checksums.json" target="_blank" rel="noopener">
                  查看 checksums.json
                </a>
                <a href="/registry/index.json" target="_blank" rel="noopener">
                  查看静态 TPM Registry 索引
                </a>
                <a href="/docs/setup/installation">进阶安装与源码构建 →</a>
                <a href="/releases">查看版本能力边界 →</a>
              </div>
            </div>

            <div class="tx-aside-box tx-track-b-box">
              <h3>版本与环境说明</h3>
              <p>{{ activeTrack.trackBNote }}</p>
            </div>
          </aside>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.tx-dl-hero {
  padding: 48px 24px 0;
  background: var(--vp-c-bg-alt);
  border-bottom: 1px solid var(--vp-c-divider);
}

.tx-dl-inner {
  max-width: 1240px;
  margin: 0 auto;
}

.tx-dl-eyebrow {
  display: inline-flex;
  flex-wrap: wrap;
  gap: 8px;
  font-family: var(--tx-font-mono);
  font-size: 12px;
  color: var(--vp-c-brand-1);
  margin-bottom: 12px;
}

.tx-dl-hero h1 {
  margin: 0 0 12px;
  font-size: 38px;
  font-weight: 600;
  letter-spacing: -0.025em;
  color: var(--vp-c-text-1);
}

.tx-dl-lead {
  margin: 0 0 28px;
  max-width: 740px;
  font-size: 15px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-dl-lead strong {
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-dl-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.tx-dl-tab {
  padding: 10px 14px;
  border: 0;
  border-bottom: 2px solid transparent;
  background: transparent;
  color: var(--vp-c-text-2);
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  transition:
    color 140ms var(--tx-ease-standard),
    border-color 140ms var(--tx-ease-standard);
}

.tx-dl-tab:hover {
  color: var(--vp-c-text-1);
}

.tx-dl-tab.active {
  color: var(--vp-c-brand-1);
  border-bottom-color: var(--vp-c-brand-1);
}

.tx-dl-content {
  padding: 36px 24px 64px;
}

.tx-dl-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 28px;
}

@media (min-width: 960px) {
  .tx-dl-grid {
    grid-template-columns: 1.45fr 0.75fr;
  }
}

.tx-track-header {
  margin-bottom: 22px;
}

.tx-track-badge {
  display: inline-block;
  padding: 2px 9px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-brand-soft);
  color: var(--vp-c-brand-1);
  font-size: 12px;
  font-weight: 500;
  margin-bottom: 10px;
}

.tx-track-header h2 {
  margin: 0 0 8px;
  font-size: 24px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-track-header p {
  margin: 0;
  font-size: 14.5px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-direct-artifact {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 20px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--tx-brand-border);
  background: var(--vp-c-brand-soft);
  margin-bottom: 18px;
}

.tx-artifact-name {
  font-family: var(--tx-font-mono);
  font-size: 15px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-artifact-meta {
  font-size: 12.5px;
  color: var(--vp-c-text-2);
  margin-top: 4px;
}

.tx-artifact-sha {
  font-size: 11px;
  color: var(--vp-c-text-2);
  margin-top: 4px;
  word-break: break-all;
}

.tx-btn-group {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.tx-secondary-dl {
  display: inline-flex;
  align-items: center;
  height: 36px;
  padding: 0 12px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--tx-control-border);
  background: var(--tx-control-bg);
  color: var(--vp-c-text-1);
  font-family: var(--tx-font-mono);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
}

.tx-secondary-dl:hover {
  border-color: var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
}

.tx-download-btn {
  display: inline-flex;
  align-items: center;
  height: 38px;
  padding: 0 18px;
  border-radius: var(--tx-radius-control);
  background: var(--vp-c-brand-1);
  color: var(--tx-btn-primary-ink);
  font-size: 13.5px;
  font-weight: 500;
  text-decoration: none;
}

.tx-download-btn:hover {
  background: var(--vp-c-brand-2);
  color: var(--tx-btn-primary-ink);
}

.tx-platform-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-bottom: 18px;
}

.tx-platform-row {
  padding: 14px 16px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
}

.tx-platform-row.verified {
  border-color: var(--tx-brand-border);
  background: var(--vp-c-brand-soft);
}

.tx-plat-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.tx-plat-name {
  font-size: 14px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-plat-meta {
  font-size: 12px;
  color: var(--vp-c-text-2);
  margin-top: 2px;
}

.tx-plat-dl {
  display: inline-flex;
  align-items: center;
  height: 30px;
  padding: 0 12px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
  background: var(--tx-control-bg);
  font-size: 12px;
  font-weight: 500;
  text-decoration: none;
}

.tx-plat-dl:hover {
  background: var(--vp-c-brand-1);
  color: var(--tx-btn-primary-ink);
}

.tx-plat-note {
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--vp-c-text-2);
  margin-top: 6px;
}

.tx-cmd-card {
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  overflow: hidden;
  margin-bottom: 16px;
}

.tx-verify-card {
  border-color: var(--tx-brand-border);
}

.tx-cmd-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 9px 14px;
  background: var(--vp-c-bg-alt);
  border-bottom: 1px solid var(--vp-c-divider);
  font-size: 12.5px;
  font-weight: 500;
  color: var(--vp-c-text-2);
}

.tx-head-links {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.tx-inline-link {
  font-size: 12px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  text-decoration: none;
}

.tx-inline-link:hover {
  text-decoration: underline;
}

.tx-copy-btn {
  padding: 3px 10px;
  border-radius: var(--tx-radius-control);
  border: 1px solid var(--tx-control-border);
  background: var(--tx-control-bg);
  color: var(--vp-c-text-1);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}

.tx-copy-btn:hover {
  border-color: var(--vp-c-brand-1);
  color: var(--vp-c-brand-1);
}

.tx-cmd-pre {
  margin: 0;
  padding: 14px 16px;
  background: var(--tx-surface-dark);
  color: #e4edf2;
  font-family: var(--tx-font-mono);
  font-size: 12.5px;
  line-height: 1.65;
  overflow-x: auto;
}

.tx-dl-aside {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.tx-aside-box {
  padding: 18px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
}

.tx-aside-box h3 {
  margin: 0 0 10px;
  font-size: 14.5px;
  font-weight: 600;
  color: var(--vp-c-text-1);
}

.tx-aside-box ul {
  margin: 0;
  padding-left: 18px;
  font-size: 13px;
  line-height: 1.7;
  color: var(--vp-c-text-2);
}

.tx-aside-box p {
  margin: 0 0 12px;
  font-size: 13px;
  line-height: 1.65;
  color: var(--vp-c-text-2);
}

.tx-aside-links {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tx-aside-links a {
  font-size: 13px;
  font-weight: 500;
  color: var(--vp-c-brand-1);
  text-decoration: none;
}

.tx-aside-links a:hover {
  text-decoration: underline;
}

.tx-track-b-box {
  border-color: var(--tx-brand-border);
  background: var(--vp-c-brand-soft);
}

.tx-track-b-box p {
  margin: 0;
  color: var(--vp-c-text-1);
}

.tx-dl-handoff {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 20px;
  border-radius: var(--tx-radius-card);
  border: 1px solid var(--vp-c-border);
  background: var(--vp-c-bg-alt);
}

.tx-dl-handoff-copy {
  min-width: 0;
}

.tx-dl-handoff-title {
  font-size: 15px;
  font-weight: 600;
  color: var(--vp-c-text-1);
  margin-bottom: 4px;
}

.tx-dl-handoff-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--vp-c-text-2);
}
</style>
