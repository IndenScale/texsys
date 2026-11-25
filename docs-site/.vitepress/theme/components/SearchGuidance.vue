<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vitepress";

const router = useRouter();
const shellTarget = ref<HTMLElement | null>(null);
const showGuidance = ref(false);

let observer: MutationObserver | null = null;
let boundInput: HTMLInputElement | null = null;
let boundClearBtn: HTMLButtonElement | null = null;

interface QuickRoute {
  title: string;
  desc: string;
  href: string;
}

const quickRoutes: QuickRoute[] = [
  {
    title: "快速入门（选端上手）",
    desc: "桌面端、CLI、IDE 扩展或 AI 智能体控制台",
    href: "/docs/",
  },
  {
    title: "10 分钟交互式实操教程",
    desc: "从零初始化工程、亲手触发 L005 报错并查看语义差异",
    href: "/docs/get-started/tutorial",
  },
  {
    title: "Tex Studio 界面与快捷键",
    desc: "多编辑器组、3D 白模查看、Git 差异与键盘快捷键速查",
    href: "/docs/studio/user-interface",
  },
  {
    title: "在 VS Code / Antigravity 中使用",
    desc: "LSP 诊断定位、VSIX 扩展安装与 MCP 宿主配置",
    href: "/docs/setup/vscode",
  },
  {
    title: "计划式安全改图与 MCP 工具",
    desc: "内置智能体权限预设、11 项确定性工具与 plan → apply",
    href: "/docs/ai-agents/overview",
  },
  {
    title: "诊断规则码与故障排查",
    desc: "L001~L015 / PEX / SIM 规则码对照与常见阻塞排障",
    href: "/docs/reference/diagnostic-codes",
  },
];

const sampleKeywords = [
  "10 分钟教程",
  "快捷键",
  "诊断规则码",
  "Git 语义 Diff",
  "机柜规划",
  "内置智能体",
  "故障排查",
];

function syncSearchState() {
  const box = document.querySelector<HTMLElement>(".VPLocalSearchBox");
  const shell = box?.querySelector<HTMLElement>(".shell") ?? null;
  const input = box?.querySelector<HTMLInputElement>("#localsearch-input") ?? null;
  const clearBtn = box?.querySelector<HTMLButtonElement>(".clear-button") ?? null;

  if (!box || !shell || !input) {
    shellTarget.value = null;
    showGuidance.value = false;
    cleanupInputListeners();
    return;
  }

  if (boundInput !== input) {
    cleanupInputListeners();
    boundInput = input;
    boundInput.addEventListener("input", onInputChange);
    boundClearBtn = clearBtn;
    boundClearBtn?.addEventListener("click", onClearClick);
  }

  shellTarget.value = shell;
  showGuidance.value = input.value.trim().length === 0;
}

function onInputChange() {
  if (!boundInput) return;
  showGuidance.value = boundInput.value.trim().length === 0;
}

function onClearClick() {
  setTimeout(() => {
    syncSearchState();
  }, 0);
}

function cleanupInputListeners() {
  if (boundInput) {
    boundInput.removeEventListener("input", onInputChange);
    boundInput = null;
  }
  if (boundClearBtn) {
    boundClearBtn.removeEventListener("click", onClearClick);
    boundClearBtn = null;
  }
}

function closeSearchModal() {
  const backdrop = document.querySelector<HTMLElement>(".VPLocalSearchBox .backdrop");
  if (backdrop) {
    backdrop.click();
    return;
  }
  document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
}

function navigateTo(href: string) {
  closeSearchModal();
  router.go(href);
}

function applyKeyword(keyword: string) {
  const input = document.querySelector<HTMLInputElement>(".VPLocalSearchBox #localsearch-input");
  if (!input) return;
  input.value = keyword;
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.focus();
  showGuidance.value = false;
}

onMounted(() => {
  syncSearchState();
  observer = new MutationObserver(() => {
    syncSearchState();
  });
  observer.observe(document.body, { childList: true, subtree: false });
});

onBeforeUnmount(() => {
  observer?.disconnect();
  observer = null;
  cleanupInputListeners();
});
</script>

<template>
  <Teleport v-if="showGuidance && shellTarget" :to="shellTarget">
    <div class="tx-search-guidance" role="region" aria-label="快捷入口与搜索建议">
      <div class="tx-sg-section">
        <div class="tx-sg-heading">按目标直达</div>
        <div class="tx-sg-routes">
          <a
            v-for="item in quickRoutes"
            :key="item.href"
            :href="item.href"
            class="tx-sg-route-card"
            @click.prevent="navigateTo(item.href)"
          >
            <div class="tx-sg-route-body">
              <span class="tx-sg-route-title">{{ item.title }}</span>
              <span class="tx-sg-route-desc">{{ item.desc }}</span>
            </div>
            <span class="tx-sg-route-arrow" aria-hidden="true">→</span>
          </a>
        </div>
      </div>

      <div class="tx-sg-section">
        <div class="tx-sg-heading">试试这样搜</div>
        <div class="tx-sg-chips">
          <button
            v-for="kw in sampleKeywords"
            :key="kw"
            type="button"
            class="tx-sg-chip"
            @click="applyKeyword(kw)"
          >
            {{ kw }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>
