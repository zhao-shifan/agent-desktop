// MCP 服务管理面板（自写弹窗 + 表单；配置下发后端，连接/工具发现在 Python 侧完成）
import { useEffect, useState } from "react";
import { useStore, effectiveProfile } from "../store";

interface McpServer {
  name: string;
  command?: string;
  args?: string[];
  url?: string;
  enabled?: boolean;
}

export function McpModal() {
  const open = useStore((s) => s.mcpOpen);
  const setOpen = useStore((s) => s.openMcp);
  const settings = useStore((s) => s.settings);
  const [servers, setServers] = useState<McpServer[]>([]);
  const [mounted, setMounted] = useState<Record<string, string[]>>({});
  const [lifecycle, setLifecycle] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const base = effectiveProfile(settings).baseUrl.replace(/\/+$/, "");

  const refresh = async () => {
    try {
      const r = await fetch(`${base}/api/mcp`);
      const j = await r.json();
      setServers(j.config?.servers ?? []);
      setMounted(j.mounted ?? {});
      setLifecycle(j.lifecycle ?? {});
    } catch (e: any) {
      setMsg(`读取失败：${e?.message ?? e}`);
    }
  };

  useEffect(() => {
    if (open) {
      setMsg(null);
      refresh();
    }
  }, [open]);

  if (!open) return null;

  const save = async () => {
    setLoading(true);
    setMsg(null);
    try {
      const r = await fetch(`${base}/api/mcp`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ servers }),
      });
      const j = await r.json();
      if (j.error) setMsg(`保存失败：${j.error}`);
      else {
        setMounted(j.mounted ?? {});
        setLifecycle(j.lifecycle ?? {});
        setMsg(
          `已保存并重载。已挂载工具：${j.total ?? 0} 个` +
            (Object.entries(j.lifecycle ?? {})
              .filter(([, v]) => v !== "ready")
              .map(([k, v]) => `\n· ${k}: ${v}`)
              .join("") || ""),
        );
      }
    } catch (e: any) {
      setMsg(`保存失败：${e?.message ?? e}`);
    } finally {
      setLoading(false);
    }
  };

  const patch = (i: number, p: Partial<McpServer>) =>
    setServers(servers.map((s, idx) => (idx === i ? { ...s, ...p } : s)));

  return (
    <div className="modal-mask" onClick={() => setOpen(false)}>
      <div className="modal mcp-modal" onClick={(e) => e.stopPropagation()}>
        <header className="modal-head">
          <h2>MCP 服务</h2>
          <button className="icon-btn" onClick={() => setOpen(false)}>✕</button>
        </header>
        <div className="modal-body">
          <p className="form-label">
            配置保存在服务端 agent_data/mcp_servers.json；MCP 连接与工具发现全部在后端完成，
            前端只管理配置。stdio 服务填命令，远程服务填 URL。
          </p>
          {servers.map((s, i) => (
            <div key={i} className="mcp-item">
              <div className="mcp-row">
                <input
                  className="mcp-name"
                  value={s.name ?? ""}
                  placeholder="名称"
                  onChange={(e) => patch(i, { name: e.target.value })}
                />
                <label className="mcp-toggle">
                  <input
                    type="checkbox"
                    checked={s.enabled !== false}
                    onChange={(e) => patch(i, { enabled: e.target.checked })}
                  />
                  启用
                </label>
                <button
                  className="icon-btn"
                  aria-label="删除该服务"
                  onClick={() => setServers(servers.filter((_, idx) => idx !== i))}
                >
                  ✕
                </button>
              </div>
              <div className="mcp-row">
                {s.url ? (
                  <input
                    value={s.url}
                    placeholder="https://…/mcp（http/sse）"
                    onChange={(e) => patch(i, { url: e.target.value, command: undefined })}
                  />
                ) : (
                  <>
                    <input
                      className="mcp-cmd"
                      value={s.command ?? ""}
                      placeholder="stdio 命令，如 npx"
                      onChange={(e) => patch(i, { command: e.target.value, url: undefined })}
                    />
                    <input
                      value={(s.args ?? []).join(" ")}
                      placeholder="参数（空格分隔）"
                      onChange={(e) =>
                        patch(i, {
                          args: e.target.value.split(" ").filter(Boolean),
                        })
                      }
                    />
                  </>
                )}
              </div>
              <div className="mcp-status">
                {lifecycle[s.name] && (
                  <span className={lifecycle[s.name] === "ready" ? "ok" : "bad"}>
                    {lifecycle[s.name] === "ready"
                      ? `已挂载 ${mounted[s.name]?.length ?? 0} 个工具`
                      : `状态：${lifecycle[s.name]}`}
                  </span>
                )}
              </div>
            </div>
          ))}
          <button
            className="btn ghost"
            onClick={() =>
              setServers([...servers, { name: "", command: "", args: [], enabled: true }])
            }
          >
            ＋ 添加服务
          </button>
          {msg && <pre className="mcp-msg">{msg}</pre>}
        </div>
        <footer className="modal-foot">
          <button className="btn ghost" onClick={() => setOpen(false)}>关闭</button>
          <button className="btn primary" onClick={save} disabled={loading}>
            {loading ? "保存中…" : "保存并重载"}
          </button>
        </footer>
      </div>
    </div>
  );
}
