// 自定义设置弹窗（非 alert/confirm）
// v2：模型档案管理 + systemPrompt/topP + 审批/建议/虚拟滚动开关
import { useEffect, useState } from "react";
import { useStore, ModelProfile } from "../store";

const uid = () => (crypto.randomUUID?.() ?? `${Date.now()}`);

export function SettingsModal() {
  const open = useStore((s) => s.settingsOpen);
  const setOpen = useStore((s) => s.openSettings);
  const settings = useStore((s) => s.settings);
  const saveSettings = useStore((s) => s.saveSettings);
  const [draft, setDraft] = useState(settings);

  useEffect(() => {
    if (open) setDraft(settings);
  }, [open, settings]);

  if (!open) return null;

  const activeIdx =
    draft.profiles.findIndex((p) => p.id === draft.activeProfileId) >= 0
      ? draft.profiles.findIndex((p) => p.id === draft.activeProfileId)
      : 0;
  const active = draft.profiles[activeIdx] ?? draft.profiles[0];

  const patchActive = (p: Partial<ModelProfile>) =>
    setDraft({
      ...draft,
      profiles: draft.profiles.map((x, i) => (i === activeIdx ? { ...x, ...p } : x)),
    });

  const toggle = (k: "approveTools" | "followups" | "virtualScroll", label: string, tip: string) => (
    <label className="form-row toggle-row">
      <div>
        <span className="form-label">{label}</span>
        <em className="toggle-tip">{tip}</em>
      </div>
      <input
        type="checkbox"
        checked={draft[k]}
        onChange={(e) => setDraft({ ...draft, [k]: e.target.checked })}
      />
    </label>
  );

  return (
    <div className="modal-mask" onClick={() => setOpen(false)}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <header className="modal-head">
          <h2>设置</h2>
          <button className="icon-btn" onClick={() => setOpen(false)}>✕</button>
        </header>
        <div className="modal-body">
          {/* ---- 模型档案 ---- */}
          <h3 className="section-title">模型档案</h3>
          <div className="profile-tabs">
            {draft.profiles.map((p, i) => (
              <button
                key={p.id}
                className={`profile-tab ${i === activeIdx ? "on" : ""}`}
                onClick={() => setDraft({ ...draft, activeProfileId: p.id })}
              >
                {p.label || "未命名"}
              </button>
            ))}
            <button
              className="profile-tab add"
              onClick={() => {
                const id = uid();
                setDraft({
                  ...draft,
                  profiles: [
                    ...draft.profiles,
                    {
                      id,
                      label: "新档案",
                      baseUrl: "",
                      apiKey: "",
                      model: "",
                      temperature: 0.7,
                      topP: 1,
                      reasoning: "auto",
                    },
                  ],
                  activeProfileId: id,
                });
              }}
            >
              ＋
            </button>
          </div>
          {active && (
            <>
              <label className="form-row">
                <span className="form-label">显示名</span>
                <input
                  type="text"
                  value={active.label}
                  onChange={(e) => patchActive({ label: e.target.value })}
                />
              </label>
              <label className="form-row">
                <span className="form-label">后端地址（baseUrl）</span>
                <em className="toggle-tip">留空 = 用服务端托管配置（agent_data/model_config.json）</em>
                <input
                  type="text"
                  value={active.baseUrl}
                  onChange={(e) => patchActive({ baseUrl: e.target.value })}
                />
              </label>
              <label className="form-row">
                <span className="form-label">模型名</span>
                <input
                  type="text"
                  value={active.model}
                  placeholder="服务端托管模式可留空"
                  onChange={(e) => patchActive({ model: e.target.value })}
                />
              </label>
              {active.baseUrl && (
                <label className="form-row">
                  <span className="form-label">API Key（仅直连模式需要）</span>
                  <input
                    type="password"
                    value={active.apiKey}
                    onChange={(e) => patchActive({ apiKey: e.target.value })}
                  />
                </label>
              )}
              <div className="two-col">
                <label className="form-row">
                  <span className="form-label">温度 temperature</span>
                  <input
                    type="number"
                    step="0.1"
                    min="0"
                    max="2"
                    value={active.temperature}
                    onChange={(e) =>
                      patchActive({ temperature: Number(e.target.value) || 0 })
                    }
                  />
                </label>
                <label className="form-row">
                  <span className="form-label">top_p</span>
                  <input
                    type="number"
                    step="0.05"
                    min="0"
                    max="1"
                    value={active.topP}
                    onChange={(e) => patchActive({ topP: Number(e.target.value) || 1 })}
                  />
                </label>
              </div>
              <label className="form-row">
                <span className="form-label">推理深度</span>
                <select
                  value={active.reasoning}
                  onChange={(e) =>
                    patchActive({ reasoning: e.target.value as ModelProfile["reasoning"] })
                  }
                >
                  {["auto", "off", "low", "medium", "high"].map((v) => (
                    <option key={v} value={v}>{v}</option>
                  ))}
                </select>
              </label>
            </>
          )}

          {/* ---- 通用 ---- */}
          <h3 className="section-title">对话行为</h3>
          <label className="form-row">
            <span className="form-label">自定义 system prompt</span>
            <em className="toggle-tip">追加在小凡人设之后（服务端截 4000 字）</em>
            <textarea
              className="sys-prompt"
              rows={3}
              value={draft.systemPrompt}
              onChange={(e) => setDraft({ ...draft, systemPrompt: e.target.value })}
            />
          </label>
          {toggle(
            "approveTools",
            "工具人工审批",
            "模型发起工具调用时先弹窗确认，后端批准后才执行",
          )}
          {toggle(
            "followups",
            "追问建议",
            "AI 回答结束后由后端生成 3 条推荐追问按钮",
          )}
          {toggle(
            "virtualScroll",
            "长会话虚拟滚动",
            "消息量大时跳过屏外消息渲染，避免卡顿",
          )}

          <h3 className="section-title">MCP 服务</h3>
          <button
            className="btn ghost"
            onClick={() => {
              setOpen(false);
              useStore.getState().openMcp(true);
            }}
          >
            打开 MCP 管理面板…
          </button>
        </div>
        <footer className="modal-foot">
          <button className="btn ghost" onClick={() => setOpen(false)}>取消</button>
          <button
            className="btn primary"
            onClick={() => {
              saveSettings(draft);
              setOpen(false);
            }}
          >
            保存
          </button>
        </footer>
      </div>
    </div>
  );
}
