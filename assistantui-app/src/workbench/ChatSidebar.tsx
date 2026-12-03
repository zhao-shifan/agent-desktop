// 旧版侧栏 —— 完全按 index.html 的 renderSessions / 会话 ⋯ 菜单 / 搜索 / 内联重命名实现
// 置顶排序、📌 标签、⋯ 菜单（重命名/置顶/删除）、行内输入框改名
import { useEffect, useRef, useState } from "react";
import { useStore, effectiveProfile } from "../store";

export function ChatSidebar({
  onCollapse,
  onMenu,
}: {
  onCollapse: () => void;
  onMenu: (key: "mcp" | "skills" | "theme" | "model") => void;
}) {
  const threads = useStore((s) => s.threads);
  const activeThreadId = useStore((s) => s.activeThreadId);
  const settings = useStore((s) => s.settings);
  const profile = effectiveProfile(settings);
  const [query, setQuery] = useState("");
  const [showSearch, setShowSearch] = useState(false);
  const [menuId, setMenuId] = useState<string | null>(null);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const menuRef = useRef<HTMLDivElement>(null);

  // 点击空白关闭 ⋯ 菜单（旧版 document click）
  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenuId(null);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const q = query.trim().toLowerCase();
  const shown = threads
    .filter((t) => !q || (t.title || "").toLowerCase().includes(q))
    .slice()
    .sort((a, b) => (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0)); // 置顶在前

  return (
    <aside className="sidebar" style={{ width: "100%", height: "100%" }}>
      <button className="collapse-btn" onClick={onCollapse} title="折叠侧栏">
        ‹
      </button>

      <div className="brand">
        <h1>小凡智能体</h1>
        <p>私人 AI 助手</p>
      </div>

      <button className="btn-new" onClick={() => useStore.getState().createThread()}>
        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
          <path d="M12 5v14M5 12h14" />
        </svg>
        新的对话
      </button>

      <div className="sess-head">
        <span className="sess-label" style={{ padding: 0 }}>
          历史对话
        </span>
        <button
          className="sess-search-btn"
          title="搜索会话"
          onClick={() => {
            setShowSearch(!showSearch);
            if (showSearch) setQuery("");
          }}
        >
          🔍
        </button>
      </div>
      {showSearch && (
        <input
          className="sess-search"
          style={{ display: "block" }}
          autoFocus
          placeholder="搜索会话标题…"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
      )}

      <div className="sessions">
        {shown.length === 0 && (
          <div className="sess-label">
            {q ? "没有匹配的会话" : "还没有对话，上面点「新的对话」开始"}
          </div>
        )}
        {shown.map((t) => (
          <div
            key={t.id}
            className={`sess ${t.id === activeThreadId ? "active" : ""}`}
            onClick={() => useStore.getState().switchThread(t.id)}
          >
            {t.pinned && (
              <span className="pin-tag" title="已置顶">
                📌
              </span>
            )}
            {renamingId === t.id ? (
              <input
                className="sess-rename"
                defaultValue={t.title}
                autoFocus
                onFocus={(e) => e.currentTarget.select()}
                onClick={(e) => e.stopPropagation()}
                onKeyDown={(e) => {
                  e.stopPropagation();
                  if (e.key === "Enter") {
                    useStore.getState().renameThread(t.id, (e.target as HTMLInputElement).value);
                    setRenamingId(null);
                  } else if (e.key === "Escape") {
                    setRenamingId(null);
                  }
                }}
                onBlur={(e) => {
                  useStore.getState().renameThread(t.id, e.target.value);
                  setRenamingId(null);
                }}
              />
            ) : (
              <span className="sess-title" style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>
                {t.title}
              </span>
            )}
            <button
              className={`sess-more ${t.pinned ? "always" : ""}`}
              title="更多"
              onClick={(e) => {
                e.stopPropagation();
                setMenuId(menuId === t.id ? null : t.id);
              }}
            >
              ⋯
            </button>
            <button
              className="del"
              title="删除对话"
              onClick={(e) => {
                e.stopPropagation();
                useStore.getState().deleteThread(t.id);
              }}
            >
              ✕
            </button>

            {/* ⋯ 菜单（旧版 sess-menu） */}
            {menuId === t.id && (
              <div
                className="sess-menu show"
                ref={menuRef}
                style={{ position: "absolute", right: 8, top: 40, zIndex: 200 }}
                onClick={(e) => e.stopPropagation()}
              >
                <button
                  onClick={() => {
                    setMenuId(null);
                    setRenamingId(t.id);
                  }}
                >
                  ✏️ 重命名
                </button>
                <button
                  onClick={() => {
                    useStore.getState().togglePinThread(t.id);
                    setMenuId(null);
                  }}
                >
                  {t.pinned ? "📌 取消置顶" : "📌 置顶"}
                </button>
                <button
                  className="danger"
                  onClick={() => {
                    useStore.getState().deleteThread(t.id);
                    setMenuId(null);
                  }}
                >
                  🗑 删除
                </button>
              </div>
            )}
          </div>
        ))}
      </div>

      <div className="side-foot">
        <button className="btn-settings" onClick={() => onMenu("mcp")}>
          🧩 MCP 工具
        </button>
        <button className="btn-settings" onClick={() => onMenu("skills")}>
          ✨ 技能
        </button>
        <button className="btn-settings" onClick={() => onMenu("theme")}>
          🎨 主题外观
        </button>
        <button className="btn-settings" onClick={() => onMenu("model")}>
          🔑 模型接入设置
        </button>
        <div className="conn-line">
          <span className={`dot ${profile.baseUrl && profile.apiKey ? "ok" : ""}`} />
          {profile.baseUrl
            ? `已接入 · ${profile.model || "自定义"}`
            : "未接入 · 去设置里配模型"}
        </div>
        <div className="version-line">小凡工作台 v0.3</div>
      </div>
    </aside>
  );
}
