import { useCallback, useEffect, useRef, useState } from "react";
import { legacyConfig } from "../../lib/legacy";
import {
  getBridgeActiveId,
  getBridgeBusy,
  isChatReady,
  markChatFrameLoaded,
  parseBranchSessionMessage,
  parseChatFileMessage,
  parseChatMessage,
  parseChatStatusMessage,
  parseOpenFileMessage,
  requestOpenSession,
  setBridgeActiveId,
  setBridgeBusy,
  setChatFrame,
  subscribeChatBridge,
} from "../../lib/chatBridge";
import { findWorkbenchNode, useWorkbench } from "../../store/workbench";
import { applyWorkbenchTheme } from "../../lib/theme";
import { chatFileId, registerChatBlob } from "../../lib/chatFiles";
import { openFileNode } from "../../lib/dockController";
import { PreviewLoading } from "../Previews/PreviewParts";
import { LegacyMissing } from "./LegacyMissing";
import { useLegacyAvailability } from "./useLegacyAvailability";

export function ChatHost() {
  // 首次挂载把当前会话拼进 iframe url（?sessionId=xxx）；
  // 副本 bridge 读取该参数自动切到对应会话，sessionId 即后端 threadId
  // （chat.html 的 /api/chat 请求体自带 sessionId: curId，见 index.html:3859）。
  // 后续会话切换走 postMessage openSession，不重载 iframe。
  // ⚠ url 必须只在挂载时计算一次（useState 惰性初始化）：此前写在函数体里，
  // 每次渲染 Date.now() 都变 → React 视为 src 属性更新 → iframe 重新导航 →
  // 正在流式的请求被掐断、聊天区闪一下、回复永远看不见（核心 bug）。
  const [url] = useState(() => {
    const initialActiveId = useWorkbench.getState().activeSessionId;
    const cacheBust = `v=${Date.now()}`;
    return initialActiveId
      ? `${legacyConfig.chat}?sessionId=${encodeURIComponent(initialActiveId)}&${cacheBust}`
      : `${legacyConfig.chat}?${cacheBust}`;
  });
  const { status, recheck } = useLegacyAvailability(legacyConfig.chat, "chat");
  const iframeRef = useRef<HTMLIFrameElement | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [bridgeReady, setBridgeReady] = useState(() => isChatReady());
  const activeSessionId = useWorkbench((state) => state.activeSessionId);

  useEffect(() => {
    setBridgeReady(isChatReady());
    return subscribeChatBridge(() => setBridgeReady(isChatReady()));
  }, []);

  useEffect(() => {
    const handler = (event: MessageEvent) => {
      const frame = iframeRef.current;
      if (!frame || event.source !== frame.contentWindow) return;
      if (event.origin !== window.location.origin) return;
      const data = event.data;
      if (data && typeof data === "object" && data.__wb === 1 && data.type === "theme") {
        applyWorkbenchTheme(typeof data.theme === "string" ? data.theme : "");
        return;
      }

      // 会话运行状态（只读探测事件）→ 左栏状态标签；桥只透传，不介入审批/消息流
      const statusEvent = parseChatStatusMessage(event.data);
      if (statusEvent) {
        setBridgeBusy(statusEvent.state === "running" || statusEvent.state === "pending_approval");
        useWorkbench
          .getState()
          .setSessionStatus(statusEvent.chatId || useWorkbench.getState().activeSessionId, statusEvent.state);
        return;
      }

      // 问题3：旧页在消息上开分支 → 立即把工作台切到新分支，避免 follow effect 拽回父会话
      const branch = parseBranchSessionMessage(event.data);
      if (branch) {
        setBridgeActiveId(branch.id);
        useWorkbench.getState().adoptBranchSession(branch.id);
        return;
      }

      // 规则 1：旧页生成 / 导出文件 → 自动进当前会话的「文档」
      const incoming = parseChatFileMessage(event.data);
      if (incoming) {
        const store = useWorkbench.getState();
        const chatId = incoming.chatId || store.activeSessionId;
        if (!chatId) return;
        const id = chatFileId(chatId, incoming.name);
        let url: string | undefined;
        if (incoming.blob) url = registerChatBlob(id, incoming.blob);
        store.addFileToChatFolder(chatId, {
          id,
          name: incoming.name,
          url,
          ext: incoming.ext,
          size: incoming.size,
        });
        return;
      }

      // 聊天卡片上的「在右侧打开」
      const openRequest = parseOpenFileMessage(event.data);
      if (openRequest) {
        const store = useWorkbench.getState();
        const node = findWorkbenchNode(store, `file:${openRequest.fileId}`);
        if (node) openFileNode(node);
        else store.notify("这个文件还没同步到工作台，请重新生成一次", "error");
        return;
      }

      const parsed = parseChatMessage(event.data);
      if (!parsed) return;
      setBridgeActiveId(parsed.activeId);
      useWorkbench.getState().setLegacyStatus("chat", "ready");
      useWorkbench.getState().syncLegacySessions(parsed.sessions, parsed.activeId);
      setBridgeReady(true);
    };
    window.addEventListener("message", handler);
    return () => window.removeEventListener("message", handler);
  }, []);

  useEffect(() => {
    if (!bridgeReady || status !== "ready") return;
    if (!activeSessionId) return;
    // 流式进行中禁止拽会话：openSession 会让旧页重渲染消息区，把正在流式的
    // 回复气泡所在的 DOM 丢弃——表现为"回复看不见、请求被客户端掐断、运行中卡住"。
    if (getBridgeBusy()) return;
    if (getBridgeActiveId() === activeSessionId) return;
    requestOpenSession(activeSessionId);
  }, [activeSessionId, bridgeReady, status]);

  const handleLoad = useCallback(() => {
    setLoaded(true);
    const frame = iframeRef.current;
    if (frame) {
      setChatFrame(frame);
      markChatFrameLoaded();
      useWorkbench.getState().setLegacyStatus("chat", "ready");
    }
  }, []);

  const setRef = useCallback((element: HTMLIFrameElement | null) => {
    iframeRef.current = element;
    setChatFrame(element);
    if (!element) setLoaded(false);
  }, []);

  if (status === "missing") {
    return <LegacyMissing page="chat" url={url} onRecheck={recheck} />;
  }

  if (status === "checking") {
    return (
      <div className="wb-legacy-loading">
        <PreviewLoading label="正在检测对话页…" />
      </div>
    );
  }

  return (
    <div className="wb-legacy-host">
      <iframe
        ref={setRef}
        className="wb-legacy-frame"
        src={url}
        title="小凡智能体 · 对话"
        allow="clipboard-read; clipboard-write"
        onLoad={handleLoad}
      />
      {!loaded ? (
        <div className="wb-legacy-loading is-overlay">
          <PreviewLoading label="正在载入对话页…" />
        </div>
      ) : null}
    </div>
  );
}
