// 侧边栏：会话列表（含整会话导出入口）+ 换肤 + 背景图；桌面常驻，手机抽屉式
import { useState } from "react";
import { useStore, currentThreadMessages } from "../store";
import { exportDocx, exportPdf, exportTxt } from "../export/all";

/** 会话级导出：悬浮浮现小菜单（docx/pdf/txt），数据源 = 当前可见分支全部消息 */
function ThreadExportButton({ threadTitle }: { threadTitle: string }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const run = async (fn: (m: any, t: string) => Promise<void> | void) => {
    if (busy) return;
    setBusy(true);
    try {
      const { msgs, title } = currentThreadMessages();
      const exportMsgs = msgs.map((m) => ({
        role: m.role,
        text: m.parts
          .filter((p): p is Extract<import("../store").ChatPart, { type: "text" }> => p.type === "text")
          .map((p) => p.text)
          .join(""),
      }));
      await fn(exportMsgs, title || threadTitle);
    } finally {
      setBusy(false);
      setOpen(false);
    }
  };
  return (
    <span className="thread-export">
      <button
        className="thread-export-btn"
        title="导出整个会话"
        onClick={(e) => {
          e.stopPropagation();
          setOpen(!open);
        }}
      >
        ⇩
      </button>
      {open && (
        <span className="thread-export-pop">
          {([
            ["Word", exportDocx],
            ["PDF", exportPdf],
            ["TXT", exportTxt],
          ] as const).map(([label, fn]) => (
            <button
              key={label}
              className="thread-export-item"
              onClick={(e) => {
                e.stopPropagation();
                run(fn);
              }}
            >
              {busy ? "…" : label}
            </button>
          ))}
        </span>
      )}
    </span>
  );
}

export function Sidebar() {
  const threads = useStore((s) => s.threads);
  const activeId = useStore((s) => s.activeThreadId);
  const open = useStore((s) => s.sidebarOpen);
  const theme = useStore((s) => s.theme);
  const setTheme = useStore((s) => s.setTheme);
  const openSidebar = useStore((s) => s.openSidebar);
  const openSettings = useStore((s) => s.openSettings);
  const openMcp = useStore((s) => s.openMcp);
  const createThread = useStore((s) => s.createThread);
  const switchThread = useStore((s) => s.switchThread);
  const deleteThread = useStore((s) => s.deleteThread);

  return (
    <>
      <div
        className={`scrim ${open ? "show" : ""}`}
        onClick={() => openSidebar(false)}
      />
      <aside className={`sidebar ${open ? "show" : ""}`}>
        <div className="sidebar-head">
          <span className="brand">小凡智能体</span>
          <button
            className="icon-btn"
            onClick={() => openSidebar(false)}
            aria-label="关闭侧栏"
          >
            ✕
          </button>
        </div>

        <button className="new-chat" onClick={createThread}>
          ＋ 新的对话
        </button>

        <nav className="thread-list">
          {threads.map((t) => (
            <div
              key={t.id}
              className={`thread-item ${t.id === activeId ? "active" : ""}`}
              onClick={() => switchThread(t.id)}
            >
              <span className="thread-title">{t.title}</span>
              <span className="thread-actions" onClick={(e) => e.stopPropagation()}>
                <ThreadExportButton threadTitle={t.title} />
                <button
                  className="thread-del"
                  aria-label="删除会话"
                  onClick={() => deleteThread(t.id)}
                >
                  ✕
                </button>
              </span>
            </div>
          ))}
          {threads.length === 0 && (
            <p className="empty-hint">还没有对话，点上面开始吧。</p>
          )}
        </nav>

        <div className="sidebar-foot">
          <div className="skin-row" role="radiogroup" aria-label="皮肤">
            {(
              [
                ["ink", "墨青"],
                ["porcelain", "瓷白"],
                ["ember", "烬晚"],
              ] as const
            ).map(([id, name]) => (
              <button
                key={id}
                className={`skin-btn ${theme.skin === id ? "active" : ""}`}
                onClick={() => setTheme({ skin: id })}
              >
                <span className={`skin-dot skin-${id}`} aria-hidden />
                {name}
              </button>
            ))}
          </div>
          <label className="wallpaper-row">
            <span>背景图</span>
            <input
              type="file"
              accept="image/*"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (!f) return;
                const r = new FileReader();
                r.onload = () => setTheme({ wallpaper: String(r.result) });
                r.readAsDataURL(f);
              }}
            />
            {theme.wallpaper && (
              <button
                className="icon-btn"
                onClick={() => setTheme({ wallpaper: null })}
              >
                清除
              </button>
            )}
          </label>
          <button className="settings-btn" onClick={() => openMcp(true)}>
            🔌 MCP 服务
          </button>
          <button className="settings-btn" onClick={() => openSettings(true)}>
            ⚙ 设置
          </button>
        </div>
      </aside>
    </>
  );
}
