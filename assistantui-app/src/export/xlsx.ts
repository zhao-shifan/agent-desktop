// markdown 对话表格 → Excel (.xlsx)，仓库 SheetJS/sheetjs（Apache-2.0）
import type { ExportMessage } from "./blocks";
import { collectTables, exportFileName, saveBlob } from "./blocks";

export function hasTables(msgs: ExportMessage[]): boolean {
  return collectTables(msgs).length > 0;
}

export async function exportXlsx(msgs: ExportMessage[], title: string) {
  const XLSX = await import("xlsx");
  const tables = collectTables(msgs);
  if (!tables.length) throw new Error("当前对话里没有可导出的 markdown 表格");

  const wb = XLSX.utils.book_new();
  tables.forEach((t, i) => {
    const aoa = [t.header, ...t.rows];
    const ws = XLSX.utils.aoa_to_sheet(aoa);
    // 列宽：按内容长度粗估，中文按 2 计
    const width = Math.max(t.header.length, 1);
    ws["!cols"] = Array.from({ length: width }, (_, c) => {
      let w = 8;
      for (const row of aoa) {
        const v = String(row[c] ?? "");
        const len = [...v].reduce((n, ch) => n + (ch.charCodeAt(0) > 255 ? 2 : 1), 0);
        w = Math.min(Math.max(w, len + 2), 60);
      }
      return { wch: w };
    });
    XLSX.utils.book_append_sheet(wb, ws, `表格${i + 1}`);
  });

  const data = XLSX.write(wb, { bookType: "xlsx", type: "array" });
  saveBlob(
    new Blob([data], { type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" }),
    exportFileName(title, "xlsx"),
  );
}
