// 纯文本导出：原生 Blob，不引第三方包
import type { ExportMessage } from "./blocks";
import { exportFileName, saveBlob } from "./blocks";

export function exportTxt(msgs: ExportMessage[], title: string) {
  const lines: string[] = [title || "小凡对话记录", `导出时间：${new Date().toLocaleString("zh-CN")} · 小凡智能体`, "=".repeat(40), ""];
  for (const m of msgs) {
    lines.push(`【${m.role === "user" ? "我" : "小凡"}】`);
    if (m.tools?.length) lines.push(`（工具调用：${m.tools.map((t) => t.name).join("、")}）`);
    lines.push(m.text || "（无文本内容）", "");
  }
  saveBlob(new Blob([lines.join("\n")], { type: "text/plain;charset=utf-8" }), exportFileName(title, "txt"));
}
