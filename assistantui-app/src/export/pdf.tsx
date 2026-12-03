// markdown 对话 → 矢量可复制 PDF，仓库 diegomura/react-pdf（MIT）
// 中文排版：思源黑体（public/fonts，打包进 dist，离线可用），分页由 react-pdf 自动处理
import type { ExportBlock, ExportMessage } from "./blocks";
import { parseMarkdown, exportFileName, saveBlob } from "./blocks";

// react-pdf 用的是 React 独立入口，不与页面 React 冲突
let fontRegistered = false;

async function registerCjk() {
  if (fontRegistered) return;
  const { Font } = await import("@react-pdf/renderer");
  const base = (import.meta as any).env?.BASE_URL ?? "/";
  Font.register({
    family: "CJK",
    src: `${base}fonts/NotoSansSC-Regular.ttf`, // TrueType 轮廓（@react-pdf 不支持 CFF/OTF）
  });
  Font.registerHyphenationCallback((word) => {
    // 中文无空格分词：逐字断行，避免长句溢出
    return [...word];
  });
  fontRegistered = true;
}

export async function exportPdf(msgs: ExportMessage[], title: string) {
  await registerCjk();
  const React = (await import("@react-pdf/renderer")).default as any;
  const R = await import("@react-pdf/renderer");
  const { Document, Page, Text, View, StyleSheet, pdf } = R as any;

  const styles = StyleSheet.create({
    page: { padding: 48, fontSize: 10.5, fontFamily: "CJK", color: "#1c2b29", lineHeight: 1.7 },
    coverTitle: { fontSize: 20, fontFamily: "CJK", textAlign: "center", marginBottom: 6, fontWeight: 700 },
    coverMeta: { fontSize: 9, textAlign: "center", color: "#5f7570", marginBottom: 26 },
    roleUser: { fontSize: 11, color: "#1c6e5c", marginTop: 14, marginBottom: 4, fontWeight: 700 },
    roleBot: { fontSize: 11, color: "#2fa98c", marginTop: 14, marginBottom: 4, fontWeight: 700 },
    para: { marginBottom: 6 },
    h1: { fontSize: 16, marginTop: 10, marginBottom: 6, fontWeight: 700 },
    h2: { fontSize: 13.5, marginTop: 8, marginBottom: 5, fontWeight: 700 },
    h3: { fontSize: 12, marginTop: 6, marginBottom: 4, fontWeight: 700 },
    code: { fontFamily: "CJK", backgroundColor: "#f2f4f3", fontSize: 8.5, lineHeight: 1.45, padding: 8, borderRadius: 4, marginBottom: 6 },
    quote: { borderLeftWidth: 2, borderLeftColor: "#2fa98c", paddingLeft: 10, color: "#5f7570", marginBottom: 6 },
    toolNote: { fontSize: 9, color: "#8a9a95", marginBottom: 4 },
    reasoning: { fontSize: 9, color: "#8a9a95", marginBottom: 6 },
    tr: { flexDirection: "row", borderBottomWidth: 0.5, borderBottomColor: "#dde5e2" },
    th: { flex: 1, padding: 4, fontSize: 9.5, fontWeight: 700, backgroundColor: "#eef4f2" },
    td: { flex: 1, padding: 4, fontSize: 9.5 },
    hr: { borderBottomWidth: 0.5, borderBottomColor: "#ccd6d2", marginVertical: 8 },
  });

  const Blocks = ({ blocks }: { blocks: ExportBlock[] }) => {
    const out: any[] = [];
    for (const b of blocks) {
      switch (b.kind) {
        case "heading": {
          const s = b.depth === 1 ? styles.h1 : b.depth === 2 ? styles.h2 : styles.h3;
          out.push(<Text key={out.length} style={s}>{b.text}</Text>);
          break;
        }
        case "paragraph":
          out.push(<Text key={out.length} style={styles.para}>{b.text}</Text>);
          break;
        case "code":
          out.push(<Text key={out.length} style={styles.code}>{b.lang ? `【${b.lang}】\n` : ""}{b.text}</Text>);
          break;
        case "quote":
          out.push(<Text key={out.length} style={styles.quote}>{b.text}</Text>);
          break;
        case "list":
          for (const [i, item] of b.items.entries()) {
            out.push(
              <Text key={`${out.length}-${i}`} style={styles.para}>
                {b.ordered ? `${i + 1}. ` : "· "}
                {item.replace(/\n/g, " ")}
              </Text>,
            );
          }
          break;
        case "table": {
          const cols = Math.max(b.header.length, 1);
          out.push(
            <View key={out.length} wrap={false}>
              <View style={styles.tr}>
                {b.header.map((h, i) => (
                  <Text key={i} style={[styles.th, { width: `${100 / cols}%` }]}>{h}</Text>
                ))}
              </View>
              {b.rows.map((r, ri) => (
                <View key={ri} style={styles.tr}>
                  {b.header.map((_, ci) => (
                    <Text key={ci} style={[styles.td, { width: `${100 / cols}%` }]}>
                      {String(r[ci] ?? "")}
                    </Text>
                  ))}
                </View>
              ))}
            </View>,
          );
          break;
        }
        case "divider":
          out.push(<View key={out.length} style={styles.hr} />);
          break;
      }
    }
    return <>{out}</>;
  };

  const Doc = () => (
    <Document title={title || "小凡对话记录"} author="小凡智能体">
      <Page size="A4" style={styles.page}>
        <Text style={styles.coverTitle}>{title || "小凡对话记录"}</Text>
        <Text style={styles.coverMeta}>导出时间：{new Date().toLocaleString("zh-CN")} · 小凡智能体</Text>
        {msgs.map((m, i) => {
          const blocks = parseMarkdown(m.text);
          return (
            <View key={i}>
              <Text style={m.role === "user" ? styles.roleUser : styles.roleBot}>
                {m.role === "user" ? "我" : "小凡"}
              </Text>
              {m.tools?.length ? (
                <Text style={styles.toolNote}>〔工具调用：{m.tools.map((t) => t.name).join("、")}〕</Text>
              ) : null}
              {m.reasoning ? <Text style={styles.reasoning}>〔思考：{m.reasoning.slice(0, 600)}〕</Text> : null}
              <Blocks blocks={blocks} />
            </View>
          );
        })}
      </Page>
    </Document>
  );

  const blob = await pdf(<Doc />).toBlob();
  saveBlob(blob, exportFileName(title, "pdf"));
}
