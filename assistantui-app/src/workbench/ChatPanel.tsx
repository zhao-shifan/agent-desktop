// 中间聊天面板：旧版 .main > .chat > .chat-inner 结构
import { ThreadPrimitive } from "@assistant-ui/react";
import { MessageItem } from "../components/Message";
import { Composer } from "../components/Composer";
import { useStore } from "../store";

export function ChatPanel() {
  const isRunning = useStore((s) => s.isRunning);
  const messages = useStore((s) => s.messagesByThread[s.activeThreadId]) ?? [];
  const virtualScroll = useStore((s) => s.settings.virtualScroll);
  const showHero = messages.length === 0;

  return (
    <div className="main" style={{ height: "100%", minHeight: 0 }}>
      <div className="chat" style={{ flex: 1, minHeight: 0 }}>
        <div className="chat-inner">
          {showHero && (
            <div className="welcome">
              <div className="mark" style={{ width: 64, minWidth: 64, padding: 0 }}>
                凡
              </div>
              <h2>你好，我是小凡</h2>
              <p>能搜网页、查天气、读写文件。有什么想问的？</p>
              <div className="hints">
                {["帮我写个周报", "查一下今天的天气", "总结一下这篇文章"].map((h) => (
                  <button key={h} className="hint" onClick={() => useStore.getState().send(h)}>
                    {h}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div className={virtualScroll ? "msg-list virtual" : "msg-list"}>
            <ThreadPrimitive.Messages
              components={{ UserMessage: MessageItem, AssistantMessage: MessageItem }}
            />
          </div>
        </div>
      </div>
      <Composer />
      {isRunning && <div className="running-indicator" aria-hidden />}
    </div>
  );
}
