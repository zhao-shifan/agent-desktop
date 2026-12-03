// 小凡智能体 · 全局状态（zustand）v2
// v2：消息树化（支持分支）、工具审批、追问建议、模型档案、附件请求参数
import { create } from "zustand";
import { ExportedMessageRepository } from "@assistant-ui/react";

export type ChatPart =
  | { type: "text"; text: string }
  | { type: "reasoning"; text: string }
  | { type: "image"; url: string; name?: string }
  | { type: "file"; name: string; note?: string }
  | {
      type: "tool";
      id: string;
      name: string;
      status: "running" | "done" | "denied";
      args?: string;
      preview?: string;
    };

export interface ChatMessage {
  id: string;
  parentId: string | null; // 分支树：指向父消息
  role: "user" | "assistant";
  parts: ChatPart[];
  createdAt: number;
}

export interface ThreadMeta {
  id: string;
  title: string;
  createdAt: number;
  pinned?: boolean; // 置顶（旧版 .pin-tag + 排序置顶在前）
}

export interface ModelProfile {
  id: string;
  label: string; // 显示名，如 "DeepSeek V3"
  baseUrl: string; // 空 = 服务端托管模式
  apiKey: string;
  model: string;
  temperature: number;
  topP: number;
  reasoning: "auto" | "off" | "low" | "medium" | "high";
}

export interface Settings {
  systemPrompt: string; // 追加在人设之后
  approveTools: boolean; // 工具人工审批
  followups: boolean; // 追问建议（后端下发）
  virtualScroll: boolean; // 长会话虚拟滚动
  webSearch: boolean; // 输入框「联网搜索」胶囊
  deepThink: boolean; // 输入框「深度思考」胶囊
  profiles: ModelProfile[];
  activeProfileId: string;
}

export interface ThemeSettings {
  skin: "ink" | "porcelain" | "ember";
  wallpaper: string | null;
  wallpaperDim: number;
}

export interface Suggestion {
  title?: string;
  label?: string;
  prompt: string;
}

export interface PendingApproval {
  id: string;
  name: string;
  args?: string;
}

const LS = {
  settings: "xf.settings.v2",
  theme: "xf.theme.v1",
  threads: "xf.threads.v1",
  messages: "xf.messages.v2",
  heads: "xf.heads.v2",
};

function load<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return fallback;
    return { ...fallback, ...JSON.parse(raw) } as T;
  } catch {
    return fallback;
  }
}

function loadArr<T>(key: string, fallback: T[]): T[] {
  try {
    const raw = localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T[]) : fallback;
  } catch {
    return fallback;
  }
}

const uid = () =>
  (crypto.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`);

const DEFAULT_PROFILE: ModelProfile = {
  id: "server",
  label: "服务端默认",
  baseUrl: "",
  apiKey: "",
  model: "",
  temperature: 0.7,
  topP: 1,
  reasoning: "auto",
};

const DEFAULT_SETTINGS: Settings = {
  systemPrompt: "",
  approveTools: false,
  followups: true,
  virtualScroll: true,
  webSearch: true, // 旧版：联网默认开
  deepThink: false,
  profiles: [DEFAULT_PROFILE],
  activeProfileId: "server",
};

const newThread = (): ThreadMeta => ({ id: uid(), title: "新的对话", createdAt: Date.now() });

interface StoreState {
  settings: Settings;
  theme: ThemeSettings;
  threads: ThreadMeta[];
  activeThreadId: string;
  /** 每个会话的完整消息树（扁平、父先于子） */
  messagesByThread: Record<string, ChatMessage[]>;
  /** 每个会话当前可见分支的叶子 */
  headsByThread: Record<string, string>;
  isRunning: boolean;
  statusLine: string | null;
  suggestions: Suggestion[];
  pendingApproval: PendingApproval | null;
  sidebarOpen: boolean;
  settingsOpen: boolean;
  mcpOpen: boolean;
  abort: AbortController | null;

  saveSettings(patch: Partial<Settings>): void;
  /** 从 localStorage 重新读取设置（接入弹窗保存后即时生效） */
  reloadSettings(): void;
  setTheme(patch: Partial<ThemeSettings>): void;
  openSidebar(v: boolean): void;
  openSettings(v: boolean): void;
  openMcp(v: boolean): void;
  switchThread(id: string): void;
  createThread(): void;
  deleteThread(id: string): void;
  renameThread(id: string, title: string): void;
  togglePinThread(id: string): void;

  /** 分支切换（assistant-ui setMessages 回调）：只移动 head，不丢树 */
  setVisiblePath(visible: { id: string }[]): void;
  /** 从某消息 id 沿父链取可见路径（发请求用） */
  pathTo(headId: string): ChatMessage[];

  appendMessage(
    role: ChatMessage["role"],
    parts: ChatPart[],
    parentId: string | null,
  ): ChatMessage;
  updateMessage(id: string, fn: (m: ChatMessage) => ChatMessage): void;
  appendToText(id: string, delta: string): void;
  appendToReasoning(id: string, delta: string): void;
  upsertTool(id: string, tool: Extract<ChatPart, { type: "tool" }>): void;
  setStatus(s: string | null): void;

  send(text: string, extra?: { images?: string[]; fileNotes?: string[] }): Promise<void>;
  /** 从指定父消息开分支：有 text = 编辑版用户消息；无 = 重新生成回答 */
  branchSend(parentId: string | null, text: string | null): Promise<void>;
  cancel(): void;
  /** 重新生成 = 以最后一条用户消息为父，新建一个 assistant 分支 */
  regenerate(): Promise<void>;
  /** 编辑某条用户消息 = 新建同层兄弟分支并重跑 */
  editUserMessage(messageId: string, newText: string): Promise<void>;

  resolveApproval(approved: boolean): void;
}

function persistThreads(s: StoreState) {
  localStorage.setItem(LS.threads, JSON.stringify(s.threads));
}
function persistMessages(s: StoreState) {
  localStorage.setItem(LS.messages, JSON.stringify(s.messagesByThread));
  localStorage.setItem(LS.heads, JSON.stringify(s.headsByThread));
}

function titleFrom(text: string) {
  const t = text.replace(/\s+/g, " ").trim();
  return t.length > 18 ? t.slice(0, 18) + "…" : t || "新的对话";
}

/** 旧版存储迁移：补 parentId + 清理历史空 assistant 消息（v2 早版分支实现残留）+ 孤儿重挂 */
function migrate(list: ChatMessage[]): ChatMessage[] {
  // 1) 剔除空 assistant 消息（无任何内容部件）
  const kept = list.filter(
    (m) => !(m.role === "assistant" && m.parts.length === 0),
  );
  const ids = new Set(kept.map((m) => m.id));
  // 2) 逐条补 parentId；parentId 指向已剔除消息的孤儿 → 重挂到前一条
  let prev: string | null = null;
  return kept.map((m) => {
    const parentId =
      m.parentId && ids.has(m.parentId) ? m.parentId : prev;
    prev = m.id;
    return { ...m, parentId };
  });
}

/** 当前生效的请求配置：模型档案 baseUrl 非空 = 前端直连，否则服务端托管 */
export function effectiveProfile(settings: Settings): ModelProfile {
  return settings.profiles.find((p) => p.id === settings.activeProfileId) ?? settings.profiles[0] ?? DEFAULT_PROFILE;
}

export const useStore = create<StoreState>((set, get) => ({
  settings: load(LS.settings, DEFAULT_SETTINGS),
  theme: load(LS.theme, { skin: "ink", wallpaper: null, wallpaperDim: 45 }),
  threads: loadArr<ThreadMeta>(LS.threads, []),
  activeThreadId: "",
  messagesByThread: load(LS.messages, {} as Record<string, ChatMessage[]>),
  headsByThread: load(LS.heads, {} as Record<string, string>),
  isRunning: false,
  statusLine: null,
  suggestions: [],
  pendingApproval: null,
  sidebarOpen: false,
  settingsOpen: false,
  mcpOpen: false,
  abort: null,

  saveSettings(patch) {
    set((s) => {
      const settings = { ...s.settings, ...patch };
      localStorage.setItem(LS.settings, JSON.stringify(settings));
      return { settings };
    });
  },
  reloadSettings() {
    set({ settings: load(LS.settings, DEFAULT_SETTINGS) });
  },
  setTheme(patch) {
    set((s) => {
      const theme = { ...s.theme, ...patch };
      localStorage.setItem(LS.theme, JSON.stringify(theme));
      return { theme };
    });
  },
  openSidebar(v) {
    set({ sidebarOpen: v });
  },
  openSettings(v) {
    set({ settingsOpen: v });
  },
  openMcp(v) {
    set({ mcpOpen: v });
  },

  switchThread(id) {
    set((s) => {
      let threads = s.threads;
      if (!threads.find((t) => t.id === id)) {
        threads = [newThread(), ...threads];
        localStorage.setItem(LS.threads, JSON.stringify(threads));
      }
      return { activeThreadId: id, threads, sidebarOpen: false, suggestions: [] };
    });
  },
  createThread() {
    const t = newThread();
    set((s) => {
      const threads = [t, ...s.threads];
      localStorage.setItem(LS.threads, JSON.stringify(threads));
      return { threads, activeThreadId: t.id, sidebarOpen: false, suggestions: [] };
    });
  },
  deleteThread(id) {
    set((s) => {
      const threads = s.threads.filter((t) => t.id !== id);
      const messagesByThread = { ...s.messagesByThread };
      const headsByThread = { ...s.headsByThread };
      delete messagesByThread[id];
      delete headsByThread[id];
      localStorage.setItem(LS.threads, JSON.stringify(threads));
      persistMessages({ ...s, messagesByThread, headsByThread });
      let activeThreadId = s.activeThreadId;
      if (activeThreadId === id) activeThreadId = threads[0]?.id ?? "";
      return { threads, messagesByThread, headsByThread, activeThreadId };
    });
  },

  renameThread(id, title) {
    set((s) => {
      const threads = s.threads.map((t) =>
        t.id === id ? { ...t, title: title.trim() || t.title } : t,
      );
      localStorage.setItem(LS.threads, JSON.stringify(threads));
      return { threads };
    });
  },
  togglePinThread(id) {
    set((s) => {
      const threads = s.threads.map((t) =>
        t.id === id ? { ...t, pinned: !t.pinned } : t,
      );
      localStorage.setItem(LS.threads, JSON.stringify(threads));
      return { threads };
    });
  },

  setVisiblePath(visible) {
    if (!visible.length) return;
    set((s) => {
      const tid = s.activeThreadId;
      const head = visible[visible.length - 1].id;
      if (!s.messagesByThread[tid]?.some((m) => m.id === head)) return {};
      return { headsByThread: { ...s.headsByThread, [tid]: head } };
    });
  },

  pathTo(headId) {
    const s = get();
    const tid = s.activeThreadId;
    const all = s.messagesByThread[tid] ?? [];
    const byId = new Map(all.map((m) => [m.id, m]));
    const path: ChatMessage[] = [];
    let cur = byId.get(headId);
    while (cur) {
      path.unshift(cur);
      cur = cur.parentId ? byId.get(cur.parentId) : undefined;
    }
    return path;
  },

  appendMessage(role, parts, parentId) {
    const m: ChatMessage = { id: uid(), parentId, role, parts, createdAt: Date.now() };
    set((s) => {
      const tid = s.activeThreadId;
      const messagesByThread = {
        ...s.messagesByThread,
        [tid]: [...(s.messagesByThread[tid] ?? []), m],
      };
      const headsByThread = { ...s.headsByThread, [tid]: m.id };
      persistMessages({ ...s, messagesByThread, headsByThread });
      return { messagesByThread, headsByThread };
    });
    return m;
  },
  updateMessage(id, fn) {
    set((s) => {
      const tid = s.activeThreadId;
      const list = s.messagesByThread[tid] ?? [];
      const messagesByThread = {
        ...s.messagesByThread,
        [tid]: list.map((m) => (m.id === id ? fn(m) : m)),
      };
      persistMessages({ ...s, messagesByThread });
      return { messagesByThread };
    });
  },
  appendToText(id, delta) {
    get().updateMessage(id, (m) => {
      const parts = [...m.parts];
      const last = parts[parts.length - 1];
      if (last && last.type === "text") {
        parts[parts.length - 1] = { type: "text", text: last.text + delta };
      } else {
        parts.push({ type: "text", text: delta });
      }
      return { ...m, parts };
    });
  },
  appendToReasoning(id, delta) {
    get().updateMessage(id, (m) => {
      const parts = [...m.parts];
      const last = parts[parts.length - 1];
      if (last && last.type === "reasoning") {
        parts[parts.length - 1] = { type: "reasoning", text: last.text + delta };
      } else {
        parts.push({ type: "reasoning", text: delta });
      }
      return { ...m, parts };
    });
  },
  upsertTool(id, tool) {
    get().updateMessage(id, (m) => {
      const idx = m.parts.findIndex((p) => p.type === "tool" && p.id === tool.id);
      const parts = [...m.parts];
      if (idx >= 0) parts[idx] = { ...(parts[idx] as any), ...tool };
      else parts.push(tool);
      return { ...m, parts };
    });
    // 工作台联动胶水：监听工具回调，自动判断产出类型触发右侧面板
    import("./workbench/workbench-store").then(({ glueOnToolEvent }) =>
      glueOnToolEvent(tool),
    );
  },
  setStatus(s) {
    set({ statusLine: s });
  },

  async send(text, extra) {
    const s = get();
    if (!s.activeThreadId) s.createThread();
    const threadId = get().activeThreadId;

    const thread = get().threads.find((t) => t.id === threadId);
    if (thread && thread.title === "新的对话") {
      set((st) => {
        const threads = st.threads.map((t) =>
          t.id === threadId ? { ...t, title: titleFrom(text) } : t,
        );
        localStorage.setItem(LS.threads, JSON.stringify(threads));
        return { threads };
      });
    }

    const head = get().headsByThread[threadId] ?? null;
    const parts: ChatPart[] = [{ type: "text", text }];
    for (const url of extra?.images ?? []) parts.push({ type: "image", url });
    for (const note of extra?.fileNotes ?? []) parts.push({ type: "file", name: note });
    get().appendMessage("user", parts, head);
    set({ suggestions: [] });
    await runStream(get, set, threadId);
  },

  async branchSend(parentId, text) {
    if (!get().activeThreadId) return;
    if (text != null) {
      // 编辑重跑：新建用户消息分支，runStream 在其下挂回答
      get().appendMessage("user", [{ type: "text", text }], parentId);
    } else {
      // 重新生成：只把 head 挪回用户消息，runStream 再挂新的回答分支
      // （不要预建空 assistant 消息，否则树里会留空气泡）
      set((s) => ({
        headsByThread: { ...s.headsByThread, [s.activeThreadId]: parentId ?? "" },
      }));
    }
    set({ suggestions: [] });
    await runStream(get, set, get().activeThreadId);
  },

  cancel() {
    get().abort?.abort();
    set((s) => {
      const tid = s.activeThreadId;
      const list = s.messagesByThread[tid] ?? [];
      const head = s.headsByThread[tid];
      const last = [...list].reverse().find((m) => m.id === head);
      const messagesByThread = s.messagesByThread;
      if (last && last.role === "assistant") {
        messagesByThread[tid] = list.map((m) =>
          m.id === last.id
            ? {
                ...m,
                parts: m.parts.some((p) => p.type === "text")
                  ? m.parts
                  : [...m.parts, { type: "text", text: "（已停止）" }],
              }
            : m,
        );
      }
      return {
        isRunning: false,
        abort: null,
        statusLine: null,
        pendingApproval: null,
        messagesByThread,
      };
    });
  },

  async regenerate() {
    const s = get();
    const tid = s.activeThreadId;
    const head = s.headsByThread[tid];
    if (!head) return;
    const path = s.pathTo(head);
    const lastUser = [...path].reverse().find((m) => m.role === "user");
    if (!lastUser) return;
    await get().branchSend(lastUser.id, null); // 兄弟分支：重新生成回答
  },

  async editUserMessage(messageId, newText) {
    const s = get();
    const tid = s.activeThreadId;
    const target = (s.messagesByThread[tid] ?? []).find((m) => m.id === messageId);
    if (!target || target.role !== "user") return;
    await get().branchSend(target.parentId, newText); // 同层兄弟分支：编辑后重跑
  },

  resolveApproval(approved) {
    const s = get();
    const approval = s.pendingApproval;
    if (!approval) return;
    set({ pendingApproval: null });
    const base = effectiveProfile(s.settings).baseUrl.replace(/\/+$/, "");
    fetch(`${base}/api/approval`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ id: approval.id, approved }),
    }).catch(() => {});
  },
}));

/** 追加 assistant 消息并消费 SSE 流（写入当前 head 的新分支） */
async function runStream(
  get: () => StoreState,
  set: (fn: (s: StoreState) => Partial<StoreState>) => void,
  threadId: string,
) {
  const s = get();
  const settings = s.settings;
  const profile = effectiveProfile(settings);
  // head 此时指向刚追加的 user/assistant 消息
  const headId = s.headsByThread[threadId];
  const path = s.pathTo(headId);
  // OpenAI 消息数组：含图片的用户消息用多模态 content 数组，文件以文字注记
  const history = path
    .filter((m) => m.role !== "assistant" || m.parts.some((p) => p.type === "text"))
    .map((m) => {
      const text = m.parts
        .filter((p): p is Extract<ChatPart, { type: "text" }> => p.type === "text")
        .map((p) => p.text)
        .join("");
      const images = m.parts.filter(
        (p): p is Extract<ChatPart, { type: "image" }> => p.type === "image",
      );
      const files = m.parts.filter(
        (p): p is Extract<ChatPart, { type: "file" }> => p.type === "file",
      );
      const fileNote = files.length
        ? `\n（附件：${files.map((f) => f.name).join("、")}）`
        : "";
      if (m.role === "user" && images.length) {
        return {
          role: m.role,
          content: [
            { type: "text", text: (text + fileNote).trim() || "（见图片）" },
            ...images.map((img) => ({
              type: "image_url",
              image_url: { url: img.url },
            })),
          ],
        };
      }
      return { role: m.role, content: text + fileNote };
    })
    .filter((m) => (typeof m.content === "string" ? m.content.trim() : true));

  const assistant = get().appendMessage("assistant", [], headId);
  const abort = new AbortController();
  set(() => ({ isRunning: true, abort, statusLine: "思考中…" }));

  const direct = !!profile.baseUrl;
  const base = profile.baseUrl.replace(/\/+$/, "");
  const url = direct ? `${base}/api/chat` : `${base}/api/chat`;
  const body: any = direct
    ? {
        baseUrl: profile.baseUrl,
        apiKey: profile.apiKey,
        model: profile.model,
        temperature: profile.temperature,
        topP: profile.topP,
        reasoning: profile.reasoning,
        tools: true,
        approveTools: settings.approveTools,
        followups: settings.followups,
        systemPrompt: settings.systemPrompt,
        perm: { allowCommand: false },
        sessionId: threadId,
        messages: history,
        stream: true,
      }
    : {
        // 服务端托管：上游配置在 agent_data/model_config.json，
        // 事件协议与直连模式一致（/api/chat 双模式兜底见后端）
        baseUrl: "",
        apiKey: "",
        model: profile.model || "",
        temperature: profile.temperature,
        topP: profile.topP,
        reasoning: profile.reasoning,
        tools: true,
        approveTools: settings.approveTools,
        followups: settings.followups,
        systemPrompt: settings.systemPrompt,
        perm: { allowCommand: false },
        sessionId: threadId,
        messages: history,
        stream: true,
      };

  try {
    const res = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: abort.signal,
    });
    if (!res.ok || !res.body) {
      const detail = await res.text().catch(() => "");
      throw new Error(`服务返回 ${res.status} ${detail.slice(0, 200)}`);
    }

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    let gotText = false;

    // 服务端托管模式下思考流以 <think>…</think> 包在 content 里，此处拆分
    let inThink = false;
    let thinkBuf = "";
    const feedContent = (delta: string) => {
      thinkBuf += delta;
      while (thinkBuf) {
        if (inThink) {
          const end = thinkBuf.indexOf("</think>");
          if (end >= 0) {
            if (end > 0)
              get().appendToReasoning(assistant.id, thinkBuf.slice(0, end));
            thinkBuf = thinkBuf.slice(end + 8);
            inThink = false;
          } else {
            const safe = thinkBuf.slice(0, Math.max(0, thinkBuf.length - 8));
            if (safe) {
              get().appendToReasoning(assistant.id, safe);
              thinkBuf = thinkBuf.slice(safe.length);
            }
            break;
          }
        } else {
          const start = thinkBuf.indexOf("<think>");
          if (start >= 0) {
            if (start > 0) {
              gotText = true;
              get().appendToText(assistant.id, thinkBuf.slice(0, start));
            }
            thinkBuf = thinkBuf.slice(start + 7);
            inThink = true;
          } else {
            const safe = thinkBuf.slice(0, Math.max(0, thinkBuf.length - 7));
            if (safe) {
              gotText = true;
              get().appendToText(assistant.id, safe);
              thinkBuf = thinkBuf.slice(safe.length);
            }
            break;
          }
        }
      }
    };

    const handleEvent = (data: string) => {
      if (data === "[DONE]") return;
      let obj: any;
      try {
        obj = JSON.parse(data);
      } catch {
        return;
      }
      const delta = obj.choices?.[0]?.delta;
      if (delta?.content) feedContent(delta.content);
      if (delta?.reasoning_content) {
        get().appendToReasoning(assistant.id, delta.reasoning_content);
      }
      if (obj.thinking) {
        get().setStatus(`思考中 · ${obj.thinking.elapsed ?? 0}s`);
      }
      if (obj.tool) {
        const t = obj.tool;
        get().upsertTool(assistant.id, {
          type: "tool",
          id: t.id ?? `${t.name}-${Date.now()}`,
          name: t.name,
          status: t.status,
          args: t.args,
          preview: t.preview,
        });
        get().setStatus(
          t.status === "running"
            ? `正在执行 ${t.name}…`
            : t.status === "denied"
              ? null
              : null,
        );
      }
      if (obj.approval_request) {
        // HITL：后端等待人工确认（SSE 流保持打开）
        set(() => ({ pendingApproval: obj.approval_request, statusLine: "等待工具审批…" }));
      }
      if (obj.suggestions) {
        set(() => ({ suggestions: Array.isArray(obj.suggestions) ? obj.suggestions : [] }));
      }
      if (obj.error) {
        gotText = true;
        get().appendToText(assistant.id, `\n\n⚠️ ${obj.error}`);
      }
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let idx: number;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const rawEvent = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        for (const line of rawEvent.split("\n")) {
          if (line.startsWith("data:")) handleEvent(line.slice(5).trim());
        }
      }
    }
    if (!gotText) {
      get().appendToText(assistant.id, "（本次没有收到回复内容）");
    }
    if (thinkBuf) {
      if (inThink) get().appendToReasoning(assistant.id, thinkBuf);
      else get().appendToText(assistant.id, thinkBuf);
      thinkBuf = "";
    }
    set(() => ({ isRunning: false, statusLine: null, abort: null }));
  } catch (e: any) {
    if (e?.name === "AbortError") return;
    get().appendToText(assistant.id, `\n\n⚠️ 请求失败：${e?.message ?? e}`);
    set(() => ({ isRunning: false, statusLine: null, abort: null }));
  }
}

/** 初始化：没有会话就建一个（防 StrictMode 双跑重复建） */
let _ensured = false;
export function ensureThread() {
  if (_ensured) return;
  _ensured = true;
  const s = useStore.getState();
  // 迁移旧数据：补 parentId
  const migrated: Record<string, ChatMessage[]> = {};
  for (const [tid, list] of Object.entries(s.messagesByThread)) {
    migrated[tid] = migrate(list);
  }
  const heads = { ...s.headsByThread };
  for (const [tid, list] of Object.entries(migrated)) {
    const h = heads[tid];
    if (!list.length) delete heads[tid];
    else if (!h || !list.some((m) => m.id === h))
      heads[tid] = list[list.length - 1].id; // head 悬空 → 指回最新消息
  }
  useStore.setState({ messagesByThread: migrated, headsByThread: heads });

  const s2 = useStore.getState();
  if (!s2.activeThreadId) {
    if (s2.threads.length === 0) s2.createThread();
    else s2.switchThread(s2.threads[0].id);
  }
}

/** 供导出取整条可见路径 */
export function currentThreadMessages(): { msgs: ChatMessage[]; title: string } {
  const s = useStore.getState();
  const tid = s.activeThreadId;
  const head = s.headsByThread[tid];
  const msgs = head ? s.pathTo(head) : [];
  const title = s.threads.find((t) => t.id === tid)?.title ?? "小凡对话记录";
  return { msgs, title };
}
