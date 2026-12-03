// 输入区：完全复刻旧版 index.html 的 composer 结构与样式
// .composer-wrap > .composer > textarea + .composer-bar(📎圆钮 / 深度思考 / 联网搜索 / 技能 / 模型 / 金色发送键)
import { useEffect, useRef } from "react";
import { ComposerPrimitive, useAuiState } from "@assistant-ui/react";
import { useStore, effectiveProfile } from "../store";
import { ComposerFrame, ComposerBarFrame } from "../workbench/templates";

/** 待发送附件缩略（旧版 .fchip / .img-chip） */
function PendingAttachments() {
  const attachments =
    useAuiState((s: any) => s.composer?.attachments as any[] | undefined) ?? [];
  if (!attachments.length) return null;
  return (
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", padding: "12px 12px 0" }}>
      {attachments.map((a: any) =>
        a.type === "image" && a.file ? (
          <span key={a.id} className="img-chip">
            <img src={URL.createObjectURL(a.file)} alt={a.name} />
          </span>
        ) : (
          <span key={a.id} className="fchip">
            <b>{a.name}</b>
          </span>
        ),
      )}
    </div>
  );
}

export function Composer() {
  const isRunning = useStore((s) => s.isRunning);
  const statusLine = useStore((s) => s.statusLine);
  const settings = useStore((s) => s.settings);
  const profile = effectiveProfile(settings);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // 自适应高度（旧版 max-height:220px）
  useEffect(() => {
    const el = inputRef.current;
    if (!el) return;
    const fit = () => {
      el.style.height = "auto";
      el.style.height = Math.min(el.scrollHeight, 220) + "px";
    };
    el.addEventListener("input", fit);
    fit();
    return () => el.removeEventListener("input", fit);
  }, []);

  const toggle = (k: "deepThink" | "webSearch") =>
    useStore.getState().saveSettings({ [k]: !settings[k] } as any);

  return (
    <ComposerFrame status={statusLine}>
      <PendingAttachments />
      <ComposerPrimitive.Root>
        <ComposerPrimitive.Input
          ref={inputRef as any}
          placeholder="输入你的问题…（Enter 发送 / Shift+Enter 换行）"
          rows={1}
        />
        <ComposerBarFrame
          left={
            <>
              <ComposerPrimitive.AddAttachment
                className="round-btn"
                title="添加附件（图片 / 文本文件，≤10MB）"
              >
                📎
              </ComposerPrimitive.AddAttachment>

              {/* 旧版能力胶囊（DeepSeek 风格） */}
              <button
                className={`mode-chip ${settings.deepThink ? "on" : ""}`}
                onClick={() => toggle("deepThink")}
                title="深度思考：让模型先推理再回答"
              >
                🖥 深度思考
              </button>
              <button
                className={`mode-chip ${settings.webSearch ? "on" : ""}`}
                onClick={() => toggle("webSearch")}
                title="联网搜索"
              >
                🌐 联网搜索
              </button>
              <span className="composer-note">支持文档 / 表格 / PDF / 代码</span>
            </>
          }
          right={
            <>
              <select className="model-select skill-select" title="技能" defaultValue="">
                <option value="">🛠 无技能</option>
                <option value="report">📄 周报生成</option>
                <option value="summary">📚 文章总结</option>
                <option value="translate">🌍 中英互译</option>
                <option value="code">💻 代码解释</option>
              </select>
              <span className="model-select" title="当前模型" style={{ cursor: "default" }}>
                {profile.model || "未接入"}
              </span>
              {isRunning ? (
                <ComposerPrimitive.Cancel className="btn-send stop" title="停止生成">
                  ■
                </ComposerPrimitive.Cancel>
              ) : (
                <ComposerPrimitive.Send className="btn-send" title="发送">
                  ↑
                </ComposerPrimitive.Send>
              )}
            </>
          }
        />
      </ComposerPrimitive.Root>
    </ComposerFrame>
  );
}
