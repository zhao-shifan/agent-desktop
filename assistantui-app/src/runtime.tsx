// assistant-ui 运行时：ExternalStoreRuntime 桥接
// v2：消息分支树（messageRepository）、消息编辑、附件 adapter、追问建议
import { ReactNode, useCallback, useMemo } from "react";
import {
  AssistantRuntimeProvider,
  ExportedMessageRepository,
  ThreadMessageLike,
  useExternalStoreRuntime,
  useAuiState,
} from "@assistant-ui/react";
import { useStore, ChatMessage, effectiveProfile } from "./store";

/** 内部消息 → assistant-ui 标准消息（原生 reasoning / tool-call part） */
function convertMessage(m: ChatMessage): ThreadMessageLike {
  const content: any[] = [];
  for (const p of m.parts) {
    switch (p.type) {
      case "text":
        if (p.text) content.push({ type: "text", text: p.text });
        break;
      case "reasoning":
        if (p.text) content.push({ type: "reasoning", text: p.text });
        break;
      case "image":
        content.push({ type: "image", image: p.url, filename: p.name });
        break;
      case "file":
        content.push({
          type: "file",
          filename: p.name,
          data: "",
          mimeType: "application/octet-stream",
        });
        break;
      case "tool": {
        let args: any = {};
        try {
          args = p.args ? JSON.parse(p.args) : {};
        } catch {
          args = {};
        }
        content.push({
          type: "tool-call",
          toolCallId: p.id,
          toolName: p.name,
          args,
          argsText: typeof p.args === "string" ? p.args : JSON.stringify(p.args ?? {}),
          result: p.preview,
          isPreliminary: p.status === "running",
          isError: p.status === "denied",
        });
        break;
      }
    }
  }
  return {
    role: m.role,
    id: m.id,
    createdAt: new Date(m.createdAt),
    content: content.length ? content : [{ type: "text", text: "" }],
  };
}

/** 附件 adapter：图片 + 文本类文件；前端校验大小/类型，绝不依赖原生插件 */
const MAX_FILE_MB = 10;
const ACCEPT =
  "image/png,image/jpeg,image/webp,image/gif,text/plain,text/markdown,text/csv,application/json,.txt,.md,.csv,.json,.py,.js,.ts,.html,.css,.log,.yaml,.yml";

function makeAttachmentAdapter() {
  return {
    accept: ACCEPT,
    async add({ file }: { file: File }) {
      const over = file.size > MAX_FILE_MB * 1024 * 1024;
      if (over) throw new Error(`文件超过 ${MAX_FILE_MB}MB 上限`);
      if (!fileMatches(file)) throw new Error("不支持的文件类型");
      return {
        id: crypto.randomUUID?.() ?? `${Date.now()}`,
        type: file.type.startsWith("image/") ? "image" : "document",
        name: file.name,
        contentType: file.type || "application/octet-stream",
        file,
        status: { type: "requires-action", reason: "composer-send" } as const,
      };
    },
    async remove() {},
    async send(attachment: any) {
      if (attachment.type === "image") {
        const dataUrl = await fileToDataUrl(attachment.file);
        return {
          ...attachment,
          status: { type: "complete" } as const,
          content: [{ type: "image", image: dataUrl, filename: attachment.name }],
        };
      }
      // 文本类文件读为文本注入
      const text = await attachment.file.text();
      const clipped = text.length > 8000 ? text.slice(0, 8000) + "\n…（已截断）" : text;
      return {
        ...attachment,
        status: { type: "complete" } as const,
        content: [
          {
            type: "text",
            text: `【附件 ${attachment.name}】\n${clipped}`,
          },
        ],
      };
    },
  };
}

function fileMatches(file: File) {
  if (file.type.startsWith("image/")) return true;
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  const ok = ["txt", "md", "csv", "json", "py", "js", "ts", "html", "css", "log", "yaml", "yml"];
  return file.type.startsWith("text/") || ok.includes(ext);
}

function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result));
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

export function RuntimeProvider({ children }: { children: ReactNode }) {
  const messagesByThread = useStore((s) => s.messagesByThread);
  const headsByThread = useStore((s) => s.headsByThread);
  const activeThreadId = useStore((s) => s.activeThreadId);
  const isRunning = useStore((s) => s.isRunning);
  const suggestions = useStore((s) => s.suggestions);

  const fullList = messagesByThread[activeThreadId] ?? [];
  const headId = headsByThread[activeThreadId];

  // 分支树仓库：完整树 + 当前 head（切换分支只动 head，树不丢）
  const messageRepository = useMemo(() => {
    if (!fullList.length) return undefined;
    try {
      return ExportedMessageRepository.fromBranchableArray(
        fullList.map((m) => ({ message: convertMessage(m), parentId: m.parentId })),
        { headId: headId ?? fullList[fullList.length - 1].id },
      );
    } catch {
      return undefined;
    }
  }, [fullList, headId]);

  const onNew = useCallback(async (message: any) => {
    const parts = Array.isArray(message.content) ? message.content : [];
    const text =
      parts
        .filter((c: any) => c.type === "text")
        .map((c: any) => c.text)
        .join("") ?? "";
    const images = parts
      .filter((c: any) => c.type === "image" && c.image)
      .map((c: any) => c.image);
    const fileNotes = parts
      .filter((c: any) => c.type === "file" && c.filename)
      .map((c: any) => c.filename);
    if (!text.trim() && !images.length) return;
    await useStore.getState().send(text, { images, fileNotes });
  }, []);

  const setMessages = useCallback((visible: readonly any[]) => {
    useStore.getState().setVisiblePath([...visible]);
  }, []);

  const onEdit = useCallback(async (message: any) => {
    // 编辑 = 在被编辑用户消息的父节点下开兄弟分支（assistant-ui 标准 AppendMessage 语义）
    const textPart = message.content?.find?.((c: any) => c.type === "text");
    const text = typeof message.content === "string" ? message.content : textPart?.text ?? "";
    if (!text.trim()) return;
    await useStore.getState().branchSend(message.parentId ?? null, text);
  }, []);

  const onReload = useCallback(async (parentId: string | null) => {
    // 重新生成 = 以传入的父（用户消息）开新分支
    await useStore.getState().branchSend(parentId ?? null, null);
  }, []);

  const onCancel = useCallback(async () => {
    useStore.getState().cancel();
  }, []);

  const runtime = useExternalStoreRuntime({
    messageRepository,
    messages: messageRepository ? undefined : ([] as ChatMessage[]),
    isRunning,
    convertMessage,
    setMessages,
    onNew,
    onEdit,
    onReload,
    onCancel,
    suggestions: suggestions.length ? suggestions : undefined,
    adapters: { attachments: makeAttachmentAdapter() },
  });

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      {children}
    </AssistantRuntimeProvider>
  );
}

/** 在消息组件内读取当前消息的内容部件（headless） */
export function useMessageParts(): any[] {
  return (
    useAuiState((s: any) => s.message?.content as any[] | undefined) ?? []
  );
}

/** 当前消息角色 */
export function useMessageRole(): "user" | "assistant" | "system" {
  return useAuiState((s: any) => s.message?.role) ?? "assistant";
}

/** 分支信息：当前消息在第几分支 / 共几分支 */
export function useBranchInfo(): { position: number; count: number } {
  const branchNumber = useAuiState((s: any) => s.message?.branchNumber) ?? 1;
  const branchCount = useAuiState((s: any) => s.message?.branchCount) ?? 1;
  return { position: branchNumber, count: branchCount };
}

/** 当前消息是否是本线程最后一条 */
export function useIsLast(): boolean {
  return useAuiState((s: any) => s.message?.isLast) ?? false;
}

/** 当前消息 id（导出等用途） */
export function useMessageId(): string {
  return useAuiState((s: any) => s.message?.id) ?? "";
}

export { effectiveProfile };
