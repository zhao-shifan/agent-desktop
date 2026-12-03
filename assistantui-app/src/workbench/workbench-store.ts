// ============================================================
// 工作台全局状态（zustand + localStorage 持久化）
// 分区：右侧面板 / 预览资源 / 模型接入配置 / 主题外观配置
// ============================================================
import { create } from "zustand";

export type RightTab = "web" | "docx" | "terminal" | "gitdiff";

export interface ModelAccessConfig {
  provider: string; // 服务商：zhipu（智谱 GLM）等
  baseUrl: string;
  apiKey: string;
  model: string;
  temperature: number; // 创造力
  reasoning: "auto" | "off" | "low" | "medium" | "high";
}

export interface ThemeAppearance {
  wallpaper: string | null; // 背景图（dataURL / URL）
  blurPx: number; // 毛玻璃模糊度（px）
  tint: number; // 色调偏移（hue-rotate deg）
  scrimOpacity: number; // 遮罩浓度（0-100）
}

interface WorkbenchState {
  // ---- 右侧面板 ----
  rightOpen: boolean;
  activeTab: RightTab;
  toggleRight(): void;
  setRight(open: boolean): void;
  openTab(tab: RightTab): void;

  // ---- 左侧：会话侧栏 / 文件树 ----
  sidebarOpen: boolean;
  filesOpen: boolean; // 文件树默认不占位，打开文件夹/项目后才出现
  setSidebar(open: boolean): void;
  setFiles(open: boolean): void;

  // ---- 预览资源 blob ----
  webBlobUrl: string | null; // 网页 artifact（text/html blob URL，iframe 渲染）
  docxBlobUrl: string | null; // Word artifact（docx 二进制 blob URL，docx-preview 渲染）
  setWebArtifact(html: string): void;
  setDocxArtifact(markdown: string): void; // markdown → docx blob（复用 src/export/docx.ts 的转换）
  clearArtifacts(): void;

  // ---- 模型接入 ----
  modelConfig: ModelAccessConfig;
  saveModelConfig(patch: Partial<ModelAccessConfig>): void;

  // ---- 主题外观 ----
  appearance: ThemeAppearance;
  saveAppearance(patch: Partial<ThemeAppearance>): void;
}

const LS = "xf.workbench.v1";

function load<T>(fallback: T): T {
  try {
    const raw = localStorage.getItem(LS);
    return raw ? { ...fallback, ...JSON.parse(raw) } : fallback;
  } catch {
    return fallback;
  }
}

function persist(patch: Record<string, unknown>) {
  try {
    const cur = JSON.parse(localStorage.getItem(LS) || "{}");
    localStorage.setItem(LS, JSON.stringify({ ...cur, ...patch }));
  } catch {
    /* ignore */
  }
}

// 适配智谱 GLM 的服务商预设（baseUrl / 常用模型）
export const PROVIDER_PRESETS: Record<
  string,
  { label: string; baseUrl: string; models: string[] }
> = {
  zhipu: {
    label: "智谱 GLM",
    baseUrl: "https://open.bigmodel.cn/api/paas/v4",
    models: ["glm-4.6", "glm-4.5", "glm-4.5-air", "glm-4-flash", "glm-4-flashx", "glm-4v-plus"],
  },
  custom: { label: "自定义（OpenAI 兼容）", baseUrl: "", models: [] },
};

const DEFAULT_MODEL: ModelAccessConfig = {
  provider: "zhipu",
  baseUrl: PROVIDER_PRESETS.zhipu.baseUrl,
  apiKey: "",
  model: "glm-4-flash",
  temperature: 0.7,
  reasoning: "auto",
};

const DEFAULT_THEME: ThemeAppearance = {
  wallpaper: null,
  blurPx: 10,
  tint: 0,
  scrimOpacity: 45,
};

export const useWorkbench = create<WorkbenchState>((set, get) => {
  const saved = load<{
    modelConfig: ModelAccessConfig;
    appearance: ThemeAppearance;
  }>({ modelConfig: DEFAULT_MODEL, appearance: DEFAULT_THEME });

  return {
    rightOpen: false, // 默认折叠：刚打开不占空间
    activeTab: "web",
    sidebarOpen: true,
    filesOpen: false, // 文件树默认隐藏
    setSidebar(open) {
      set({ sidebarOpen: open });
    },
    setFiles(open) {
      set({ filesOpen: open });
    },
    toggleRight() {
      set((s) => ({ rightOpen: !s.rightOpen }));
    },
    setRight(open) {
      set({ rightOpen: open });
    },
    openTab(tab) {
      set({ activeTab: tab, rightOpen: true }); // 联动：切 tab 自动展开面板
    },

    webBlobUrl: null,
    docxBlobUrl: null,

    setWebArtifact(html) {
      // 网页 artifact：内容包成完整 HTML，转 blob URL 供 iframe 沙箱渲染
      const doc = /^<!doctype|<html/i.test(html)
        ? html
        : `<!doctype html><html><head><meta charset="utf-8"><style>body{font:14px/1.7 sans-serif;color:#222;padding:16px;background:#fff}table{border-collapse:collapse}td,th{border:1px solid #ccc;padding:4px 8px}</style></head><body>${html}</body></html>`;
      const url = URL.createObjectURL(
        new Blob([doc], { type: "text/html;charset=utf-8" }),
      );
      const prev = get().webBlobUrl;
      if (prev) URL.revokeObjectURL(prev);
      set({ webBlobUrl: url, rightOpen: true, activeTab: "web" }); // 胶水：自动展开+切 tab
    },

    async setDocxArtifact(markdown) {
      // 文档 artifact：markdown → docx 二进制 blob（复用现有导出转换，前端生成）
      const { exportDocxBlob } = await import("../export/docx");
      const blob = await exportDocxBlob(markdown, "小凡生成的文档");
      const url = URL.createObjectURL(blob);
      const prev = get().docxBlobUrl;
      if (prev) URL.revokeObjectURL(prev);
      set({ docxBlobUrl: url, rightOpen: true, activeTab: "docx" }); // 胶水：自动展开+切 tab
    },

    clearArtifacts() {
      const { webBlobUrl, docxBlobUrl } = get();
      if (webBlobUrl) URL.revokeObjectURL(webBlobUrl);
      if (docxBlobUrl) URL.revokeObjectURL(docxBlobUrl);
      set({ webBlobUrl: null, docxBlobUrl: null });
    },

    modelConfig: saved.modelConfig,
    saveModelConfig(patch) {
      set((s) => {
        const modelConfig = { ...s.modelConfig, ...patch };
        persist({ modelConfig });
        return { modelConfig };
      });
    },

    appearance: saved.appearance,
    saveAppearance(patch) {
      set((s) => {
        const appearance = { ...s.appearance, ...patch };
        persist({ appearance });
        return { appearance };
      });
    },
  };
});

// ============================================================
// 联动胶水：监听聊天工具回调，自动判断产出类型触发右侧面板
// （在 store.upsertTool 里由 ChatArea 调用；此处只做判断逻辑）
// ============================================================
export function glueOnToolEvent(tool: {
  name: string;
  status: string;
  preview?: string;
  args?: string;
}) {
  if (tool.status !== "done") return; // 只在工具完成时判定
  const wb = useWorkbench.getState();
  // 1) 网页类工具 → 网页预览（fetch_url 拿到的正文/HTML、web_search 的结果页）
  if (tool.name === "fetch_url" && tool.preview) {
    wb.setWebArtifact(tool.preview);
  }
  // 2) 文档类产出：write_file 目标是 .docx/.md 或导出标记时 → Word 预览
  if (tool.name === "write_file" && /\.(docx?|md)\b/i.test(tool.args ?? "")) {
    wb.setDocxArtifact(tool.preview ?? "");
  }
  // TODO: 后续 MCP 工具产出类型在这里按 name 扩展
}
