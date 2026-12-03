// 对话 Markdown → 结构化块（docx/pdf/xlsx 共用）
// 用 marked.lexer 拿标准 AST，再降为纯文本块
import { marked, type Tokens } from "marked";

export type InlineText = { bold?: boolean; italic?: boolean; code?: boolean; text: string };

export type ExportBlock =
  | { kind: "heading"; depth: number; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "code"; lang: string; text: string }
  | { kind: "quote"; text: string }
  | { kind: "list"; ordered: boolean; items: string[] }
  | { kind: "table"; header: string[]; rows: string[][] }
  | { kind: "divider" };

/** 把 marked 的 inline token 树降为纯文本 */
export function inlineToText(tokens: any[]): string {
  if (!tokens) return "";
  return tokens
    .map((t) => {
      switch (t.type) {
        case "text":
          return inlineToText(t.tokens ?? []) || t.text;
        case "escape":
        case "em":
        case "strong":
          return inlineToText(t.tokens ?? []);
        case "del":
          return inlineToText(t.tokens ?? []);
        case "codespan":
          return t.text;
        case "link":
          return (inlineToText(t.tokens ?? []) || t.text) + `（${t.href}）`;
        case "image":
          return t.text || t.href || "";
        case "br":
          return "\n";
        default:
          return t.text ?? "";
      }
    })
    .join("");
}

/** markdown 字符串 → 导出块列表 */
export function parseMarkdown(md: string): ExportBlock[] {
  const out: ExportBlock[] = [];
  const toks = marked.lexer(md ?? "");
  for (const t of toks as any[]) {
    switch (t.type) {
      case "heading":
        out.push({ kind: "heading", depth: t.depth, text: inlineToText(t.tokens) });
        break;
      case "paragraph":
        out.push({ kind: "paragraph", text: inlineToText(t.tokens) });
        break;
      case "code":
        out.push({ kind: "code", lang: t.lang ?? "", text: t.text });
        break;
      case "blockquote":
        out.push({ kind: "quote", text: inlineToText(t.tokens) });
        break;
      case "list": {
        const items = (t.items ?? []).map((li: any) =>
          (li.tokens ?? []).map((tk: any) =>
            tk.type === "text" ? inlineToText(tk.tokens ?? []) : inlineToText([tk]),
          ).join("\n"),
        );
        out.push({ kind: "list", ordered: !!t.ordered, items });
        break;
      }
      case "table": {
        const tbl = t as Tokens.Table;
        out.push({
          kind: "table",
          header: tbl.header.map((h: any) => inlineToText(h.tokens)),
          rows: tbl.rows.map((r: any[]) => r.map((c) => inlineToText(c.tokens))),
        });
        break;
      }
      case "hr":
        out.push({ kind: "divider" });
        break;
      case "html": {
        const plain = String(t.raw ?? "").replace(/<[^>]*>/g, "").trim();
        if (plain) out.push({ kind: "paragraph", text: plain });
        break;
      }
      case "space":
      default:
        break;
    }
  }
  return out;
}

export interface ExportMessage {
  role: "user" | "assistant" | "system";
  /** 用户消息原文 / 助手消息 markdown 正文 */
  text: string;
  /** 思考过程（如有） */
  reasoning?: string;
  /** 工具调用记录（如有） */
  tools?: { name: string; status: string; args?: string; preview?: string }[];
}

/** assistant-ui 线程消息 → 导出消息 */
export function toExportMessages(threadMsgs: readonly any[]): ExportMessage[] {
  return threadMsgs.map((m) => {
    let text = "";
    let reasoning: string | undefined;
    const tools: ExportMessage["tools"] = [];
    for (const p of m.content ?? []) {
      if (p?.type === "text" && p.text) text += (text ? "\n\n" : "") + p.text;
      else if (p?.type === "data-reasoning" && p.data?.text) {
        reasoning = (reasoning ? reasoning + "\n" : "") + p.data.text;
      } else if (p?.type === "data-tool" && p.data?.name) {
        tools.push({
          name: p.data.name,
          status: p.data.status,
          args: p.data.args,
          preview: p.data.preview,
        });
      } else if (p?.type === "tool-call") {
        tools.push({
          name: p.toolName,
          status: p.state ?? "done",
          args: typeof p.args === "string" ? p.args : JSON.stringify(p.args),
          preview: p.result != null ? String(p.result).slice(0, 400) : undefined,
        });
      }
    }
    return { role: m.role, text, reasoning, tools: tools.length ? tools : undefined };
  });
}

/** 导出文件名（会话标题 + 时间戳） */
export function exportFileName(title: string, ext: string): string {
  const safe = (title || "小凡对话")
    .replace(/[\\/:*?"<>|\r\n]+/g, "_")
    .slice(0, 40);
  const d = new Date();
  const ts = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
  return `${safe}_${ts}.${ext}`;
}

/** 浏览器端保存 Blob（Vite / Tauri WebView2 / Capacitor 通用，不依赖任何原生插件） */
export function saveBlob(blob: Blob, fileName: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = fileName;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

/** 收集整个会话里的 markdown 表格（给 Excel 导出） */
export function collectTables(msgs: ExportMessage[]) {
  const tables: { header: string[]; rows: string[][] }[] = [];
  for (const m of msgs) {
    for (const b of parseMarkdown(m.text)) {
      if (b.kind === "table") tables.push({ header: b.header, rows: b.rows });
    }
  }
  return tables;
}
