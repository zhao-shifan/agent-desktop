// ============================================================
// 消息渲染接线层（runtime → 模板）
// 只做：从 assistant-ui runtime 取消息状态、组装模板插槽、挂事件。
// 视觉 DOM 全在 workbench/templates.tsx（1:1 复刻旧 index.html）
// ============================================================
import { useState } from "react";
import { BranchPickerPrimitive } from "@assistant-ui/react";
import { Markdown } from "./Markdown";
import {
  useMessageParts,
  useMessageRole,
  useBranchInfo,
  useMessageId,
} from "../runtime";
import { useStore } from "../store";
import { exportDocx, exportPdf, exportTxt } from "../export/all";
import { useWorkbench } from "../workbench/workbench-store";
import {
  UserMessageFrame,
  AssistantMessageFrame,
  ActionsFrame,
  ContentFrame,
} from "../workbench/templates";

function partsToMarkdown(parts: any[]): string {
  return parts
    .filter((p) => p?.type === "text" && p.text)
    .map((p) => p.text)
    .join("\n\n");
}

/** 下载 blob（旧版 downloadBlob 同款：延后 revoke） */
function downloadBlob(blob: Blob, name: string) {
  const a = document.createElement("a");
  const url = URL.createObjectURL(blob);
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

const safeName = (t: string) => t.slice(0, 20).replace(/[\\/:*?"<>|]+/g, "_");

/** 分支切换：旧 .act 风格
 *  依赖 assistant-ui BranchPickerPrimitive（事件/切换逻辑由 runtime 负责） */
function BranchPicker() {
  const { position, count } = useBranchInfo();
  if (count <= 1) return null;
  return (
    <>
      <BranchPickerPrimitive.Previous className="act" title="上一版回答">
        ‹
      </BranchPickerPrimitive.Previous>
      <span className="act" style={{ cursor: "default" }}>
        {position} / {count}
      </span>
      <BranchPickerPrimitive.Next className="act" title="下一版回答">
        ›
      </BranchPickerPrimitive.Next>
    </>
  );
}

/** 旧版完整消息操作条（AI：预览/Word/MD/TXT/Excel/PDF；两者都有 复制/分支） */
function MessageActionItems({
  role,
  parts,
  msgId,
  extra,
}: {
  role: "user" | "assistant";
  parts: any[];
  msgId: string;
  extra?: React.ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [tip, setTip] = useState<string | null>(null);
  const text = partsToMarkdown(parts);
  if (!text.trim()) return null;

  const notify = (m: string) => {
    setTip(m);
    setTimeout(() => setTip(null), 1600);
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      notify("已复制到剪贴板");
    } catch {
      notify("复制失败（权限受限）");
    }
  };

  // 分支：以当前消息为父再生成一版（runtime onReload 语义）
  const branch = async () => {
    await useStore.getState().branchSend(msgId, null);
  };

  // 预览：走我们自己导出的 docx 转换 → 右侧 Word 预览（联动胶水）
  const preview = async () => {
    try {
      await useWorkbench.getState().setDocxArtifact(text);
      notify("已生成 Word 预览");
    } catch (e: any) {
      notify("预览失败：" + (e?.message ?? e));
    }
  };

  const runExport = async (fn: () => Promise<void> | void) => {
    if (busy) return;
    setBusy(true);
    try {
      await fn();
      notify("已导出");
    } catch (e: any) {
      notify("导出失败：" + (e?.message ?? e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      {tip && (
        <span className="exp-chip" style={{ color: "var(--accent2)" }}>
          {tip}
        </span>
      )}
      {extra}
      {role === "assistant" && (
        <>
          <span className="exp-chip" title="预览文档效果" onClick={() => runExport(preview)}>
            👁 预览
          </span>
          <span
            className="exp-chip"
            title="导出 Word 文档"
            onClick={() =>
              runExport(() => exportDocx([{ role: "assistant", text }], `小凡_${safeName(text)}`))
            }
          >
            📄 Word
          </span>
          <span
            className="exp-chip"
            title="导出 Markdown"
            onClick={() =>
              runExport(() =>
                downloadBlob(
                  new Blob([text], { type: "text/markdown;charset=utf-8" }),
                  `${safeName(text)}.md`,
                ),
              )
            }
          >
            📝 MD
          </span>
          <span
            className="exp-chip"
            title="导出纯文本"
            onClick={() =>
              runExport(() => exportTxt([{ role: "assistant", text }], `小凡_${safeName(text)}`))
            }
          >
            📃 TXT
          </span>
          <span
            className="exp-chip"
            title="导出表格为 Excel"
            onClick={() =>
              runExport(() =>
                import("../export/xlsx").then((x) =>
                  x.exportXlsx([{ role: "assistant", text }], `小凡_${safeName(text)}`),
                ),
              )
            }
          >
            📊 Excel
          </span>
          <span
            className="exp-chip"
            title="生成 PDF 文件"
            onClick={() =>
              runExport(() => exportPdf([{ role: "assistant", text }], `小凡_${safeName(text)}`))
            }
          >
            📕 PDF
          </span>
        </>
      )}
      <button className="act" onClick={copy} title="复制">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" width="12" height="12">
          <rect x="9" y="9" width="13" height="13" rx="2" />
          <path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1" />
        </svg>
        复制
      </button>
      <button className="act" onClick={branch} title="以这条消息再生成一版">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" width="12" height="12">
          <circle cx="6" cy="6" r="3" />
          <circle cx="18" cy="18" r="3" />
          <path d="M6 9v3a3 3 0 003 3h6" />
        </svg>
        分支
      </button>
      <BranchPicker />
    </>
  );
}

/** 用户消息：读 runtime 消息 → 旧版模板 */
function UserMessage({ parts, msgId }: { parts: any[]; msgId: string }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const isRunning = useStore((s) => s.isRunning);
  const text = parts
    .filter((p) => p?.type === "text" && p.text)
    .map((p) => p.text)
    .join("\n");
  const images = parts.filter((p) => p?.type === "image" && p.image);
  const files = parts.filter((p) => p?.type === "file" && p.filename);

  const saveEdit = async () => {
    if (!draft.trim()) return;
    setEditing(false);
    await useStore.getState().editUserMessage(msgId, draft);
  };

  return (
    <UserMessageFrame
      actions={
        !editing && !isRunning ? (
          <ActionsFrame>
            <MessageActionItems
              role="user"
              parts={parts}
              msgId={msgId}
              extra={
                <button
                  className="act"
                  title="编辑并重跑（生成新分支）"
                  onClick={() => {
                    setDraft(text);
                    setEditing(true);
                  }}
                >
                  ✎ 编辑
                </button>
              }
            />
          </ActionsFrame>
        ) : undefined
      }
    >
      {images.length > 0 && (
        <div className="bubble-imgs">
          {images.map((p, i) => (
            <img key={i} src={p.image} alt={p.filename ?? "图片"} className="bubble-img" />
          ))}
        </div>
      )}
      {files.length > 0 && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginBottom: 6 }}>
          {files.map((p, i) => (
            <span key={i} className="exp-chip">
              📎 {p.filename}
            </span>
          ))}
        </div>
      )}
      {editing ? (
        <div>
          <textarea
            className="mcp-in"
            value={draft}
            rows={3}
            onChange={(e) => setDraft(e.target.value)}
            style={{ width: "100%", minWidth: 220 }}
          />
          <div style={{ display: "flex", gap: 8, marginTop: 8, justifyContent: "flex-end" }}>
            <button className="btn-ghost" style={{ padding: "6px 14px" }} onClick={() => setEditing(false)}>
              取消
            </button>
            <button className="btn-primary" style={{ padding: "6px 14px" }} onClick={saveEdit} disabled={isRunning}>
              保存并重跑
            </button>
          </div>
        </div>
      ) : (
        <ContentFrame>{text}</ContentFrame>
      )}
    </UserMessageFrame>
  );
}

/** 工具调用行（旧 .tool-line） */
function ToolLine({ part }: { part: any }) {
  const [open, setOpen] = useState(false);
  const denied = part.isError;
  const running = part.isPreliminary;
  return (
    <div>
      <div
        className="tool-line"
        style={{
          cursor: "pointer",
          ...(denied ? { borderLeftColor: "#e5735f", background: "rgba(229,115,95,.06)" } : {}),
        }}
        onClick={() => setOpen(!open)}
      >
        {denied ? "⛔ 已拒绝" : running ? "⚙ 正在执行" : "✅ 已执行"} · {part.toolName}
        {open ? " ▾" : " ▸"}
      </div>
      {open && (
        <div style={{ marginBottom: 8 }}>
          {part.argsText && (
            <pre style={{ fontSize: 11.5, color: "var(--faint)", whiteSpace: "pre-wrap", margin: "2px 0 6px" }}>
              参数：{String(part.argsText).slice(0, 300)}
            </pre>
          )}
          {part.result != null && (
            <pre style={{ fontSize: 11.5, color: "var(--faint)", whiteSpace: "pre-wrap", margin: 0 }}>
              结果：{String(part.result).slice(0, 400)}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

export function MessageItem() {
  const parts = useMessageParts();
  const role = useMessageRole();
  const msgId = useMessageId();

  if (role === "user") return <UserMessage parts={parts} msgId={msgId} />;

  return (
    <AssistantMessageFrame
      actions={
        <ActionsFrame>
          <MessageActionItems role="assistant" parts={parts} msgId={msgId} />
        </ActionsFrame>
      }
    >
      {parts.map((p, i) => {
        if (!p) return null;
        if (p.type === "reasoning" && p.text)
          return (
            <div key={i} className="think-box">
              <div
                className="think-head"
                onClick={(e) => {
                  const body = (e.currentTarget.nextElementSibling as HTMLElement)?.style;
                  if (body) body.display = body.display === "none" ? "block" : "none";
                }}
              >
                💭 思考过程 ▾
              </div>
              <div className="think-body">{p.text}</div>
            </div>
          );
        if (p.type === "tool-call" && p.toolName)
          return <ToolLine key={p.toolCallId ?? i} part={p} />;
        if (p.type === "text" && p.text)
          return (
            <ContentFrame key={i}>
              <Markdown text={p.text} />
            </ContentFrame>
          );
        return null;
      })}
    </AssistantMessageFrame>
  );
}
