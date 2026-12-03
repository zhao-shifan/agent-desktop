// ============================================================
// UI 渲染模板层（插槽）—— DOM 结构与类名 1:1 取自旧 index.html
// 只负责"长什么样"，不碰 runtime、不碰状态。
// 替换成你自己的 HTML 片段时，只改这里即可，runtime 接线不动。
// ============================================================
import type { ReactNode } from "react";

/** 用户消息框：旧版 .msg.user > .bubble（右对齐，无头像） */
export function UserMessageFrame({
  children,
  actions,
}: {
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="msg user">
      <div style={{ minWidth: 0, maxWidth: "100%", flex: 1 }}>
        <div className="bubble">{children}</div>
        {actions}
      </div>
    </div>
  );
}

/** 助手消息框：旧版 .msg.ai > .avatar(凡) + .bubble + 操作条 */
export function AssistantMessageFrame({
  children,
  actions,
}: {
  children: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="msg ai">
      <div className="avatar" aria-hidden>
        凡
      </div>
      <div style={{ minWidth: 0, maxWidth: "100%", flex: 1 }}>
        <div className="bubble">{children}</div>
        {actions}
      </div>
    </div>
  );
}

/** 消息操作条容器：旧版 .msg-actions（悬停淡入） */
export function ActionsFrame({ children }: { children: ReactNode }) {
  return <div className="msg-actions">{children}</div>;
}

/** markdown 正文容器：旧版 .content */
export function ContentFrame({ children }: { children: ReactNode }) {
  return <div className="content">{children}</div>;
}

/** 输入区外框：旧版 .composer-wrap > .composer + .status */
export function ComposerFrame({
  children,
  status,
}: {
  children: ReactNode;
  status?: ReactNode;
}) {
  return (
    <div className="composer-wrap">
      <div className="composer">{children}</div>
      <div className="status">{status}</div>
    </div>
  );
}

/** 输入区底部工具条：旧版 .composer-bar（左：能力胶囊；右：模型/发送） */
export function ComposerBarFrame({
  left,
  right,
}: {
  left: ReactNode;
  right: ReactNode;
}) {
  return (
    <div className="composer-bar">
      {left}
      <div className="bar-right">{right}</div>
    </div>
  );
}
