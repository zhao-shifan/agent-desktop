// markdown 对话 → Word (.docx)，仓库 dolanmiu/docx（MIT），纯浏览器端生成
import type { ExportBlock, ExportMessage } from "./blocks";
import { parseMarkdown, exportFileName, saveBlob } from "./blocks";

export async function exportDocx(msgs: ExportMessage[], title: string) {
  const { Document, Packer, Paragraph, TextRun, HeadingLevel, Table, TableRow, TableCell, WidthType, AlignmentType, BorderStyle } = await import("docx");

  const FONT = "Microsoft YaHei";
  const CODE_FONT = "Consolas";

  const para = (text: string, opts: any = {}) =>
    new Paragraph({
      spacing: { after: 120, line: 320 },
      ...opts,
      children: [new TextRun({ text, font: FONT, size: 21, ...opts.children })],
    });

  const headingParas: Record<number, (text: string) => any> = {
    1: (t) => new Paragraph({ heading: HeadingLevel.HEADING_1, spacing: { before: 240, after: 120 }, children: [new TextRun({ text: t, font: FONT, size: 32, bold: true })] }),
    2: (t) => new Paragraph({ heading: HeadingLevel.HEADING_2, spacing: { before: 200, after: 100 }, children: [new TextRun({ text: t, font: FONT, size: 28, bold: true })] }),
    3: (t) => new Paragraph({ heading: HeadingLevel.HEADING_3, spacing: { before: 160, after: 80 }, children: [new TextRun({ text: t, font: FONT, size: 24, bold: true })] }),
  };

  function blocksToElements(blocks: ExportBlock[]): any[] {
    const out: any[] = [];
    for (const b of blocks) {
      switch (b.kind) {
        case "heading":
          out.push((headingParas[Math.min(b.depth, 3)] ?? headingParas[3])(b.text));
          break;
        case "paragraph":
          for (const line of b.text.split("\n")) out.push(para(line));
          break;
        case "code": {
          for (const line of b.text.split("\n")) {
            out.push(
              new Paragraph({
                spacing: { after: 20, line: 260 },
                shading: { fill: "F2F4F3" },
                children: [new TextRun({ text: line || " ", font: CODE_FONT, size: 18 })],
              }),
            );
          }
          out.push(para("", { spacing: { after: 60 } }));
          break;
        }
        case "quote":
          out.push(
            new Paragraph({
              spacing: { after: 120 },
              indent: { left: 360 },
              border: { left: { style: BorderStyle.SINGLE, size: 12, color: "2FA98C", space: 8 } },
              children: [new TextRun({ text: b.text, font: FONT, size: 21, italics: true, color: "5F7570" })],
            }),
          );
          break;
        case "list":
          for (const item of b.items) {
            for (const [i, line] of item.split("\n").entries()) {
              out.push(para(line, { bullet: i === 0 ? { level: 0 } : undefined, indent: i > 0 ? { left: 720 } : undefined }));
            }
          }
          break;
        case "table": {
          const mkCell = (text: string, head: boolean) =>
            new TableCell({
              width: { size: Math.floor(100 / Math.max(b.header.length, 1)), type: WidthType.PERCENTAGE },
              margins: { top: 60, bottom: 60, left: 100, right: 100 },
              children: [new Paragraph({ children: [new TextRun({ text, font: FONT, size: 19, bold: head })] })],
            });
          out.push(
            new Table({
              width: { size: 100, type: WidthType.PERCENTAGE },
              rows: [
                new TableRow({ tableHeader: true, children: b.header.map((h) => mkCell(h, true)) }),
                ...b.rows.map((r) => new TableRow({ children: r.map((c) => mkCell(c, false)) })),
              ],
            }),
            para("", { spacing: { after: 100 } }),
          );
          break;
        }
        case "divider":
          out.push(new Paragraph({ border: { bottom: { style: BorderStyle.SINGLE, size: 6, color: "CCCCCC", space: 4 } }, spacing: { after: 160 }, children: [] }));
          break;
      }
    }
    return out;
  }

  const children: any[] = [
    new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { after: 60 },
      children: [new TextRun({ text: title || "小凡对话记录", font: FONT, size: 36, bold: true })],
    }),
    new Paragraph({
      alignment: AlignmentType.CENTER,
      spacing: { after: 300 },
      children: [new TextRun({ text: `导出时间：${new Date().toLocaleString("zh-CN")} · 小凡智能体`, font: FONT, size: 18, color: "8A9A95" })],
    }),
  ];

  for (const m of msgs) {
    const who = m.role === "user" ? "我" : "小凡";
    children.push(
      new Paragraph({
        spacing: { before: 200, after: 80 },
        children: [new TextRun({ text: who, font: FONT, size: 22, bold: true, color: m.role === "user" ? "1C6E5C" : "2FA98C" })],
      }),
    );
    if (m.tools?.length) {
      children.push(para(`〔工具调用：${m.tools.map((t) => t.name).join("、")}〕`, { spacing: { after: 60 } }));
    }
    children.push(...blocksToElements(parseMarkdown(m.text)));
  }

  const doc = new Document({
    styles: { default: { document: { run: { font: FONT } } } },
    sections: [{ children }],
  });

  const blob = await Packer.toBlob(doc);
  saveBlob(blob, exportFileName(title, "docx"));
}

/** 生成 docx Blob 不触发下载（供工作台 Word 预览联动使用） */
export async function exportDocxBlob(
  markdownOrText: string,
  title: string,
): Promise<Blob> {
  const { Document, Packer, Paragraph, TextRun, HeadingLevel } = await import("docx");
  const FONT = "Microsoft YaHei";
  const lines = markdownOrText.split(/\r?\n/);
  const children: any[] = [
    new Paragraph({
      spacing: { after: 200 },
      children: [new TextRun({ text: title || "小凡生成的文档", font: FONT, size: 32, bold: true })],
    }),
  ];
  for (const line of lines) {
    const t = line.trim();
    if (!t) continue;
    if (/^###\s/.test(t))
      children.push(new Paragraph({ heading: HeadingLevel.HEADING_3, children: [new TextRun({ text: t.slice(4), font: FONT, size: 24, bold: true })] }));
    else if (/^##\s/.test(t))
      children.push(new Paragraph({ heading: HeadingLevel.HEADING_2, children: [new TextRun({ text: t.slice(3), font: FONT, size: 28, bold: true })] }));
    else if (/^#\s/.test(t))
      children.push(new Paragraph({ heading: HeadingLevel.HEADING_1, children: [new TextRun({ text: t.slice(2), font: FONT, size: 32, bold: true })] }));
    else
      children.push(new Paragraph({ spacing: { after: 120, line: 320 }, children: [new TextRun({ text: t, font: FONT, size: 21 })] }));
  }
  const doc = new Document({
    styles: { default: { document: { run: { font: FONT } } } },
    sections: [{ children }],
  });
  return Packer.toBlob(doc);
}
