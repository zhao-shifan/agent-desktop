// xterm.js 终端壳子：只做前端渲染壳
// WebSocket（node-pty 后端）连接位置已注释预留，不写后端服务
import { useEffect, useRef } from "react";
import { Terminal } from "@xterm/xterm";
import { FitAddon } from "@xterm/addon-fit";
import "@xterm/xterm/css/xterm.css";

export function XtermTerminal() {
  const hostRef = useRef<HTMLDivElement>(null);
  const termRef = useRef<Terminal | null>(null);

  useEffect(() => {
    if (!hostRef.current || termRef.current) return;
    const term = new Terminal({
      theme: {
        background: "#0d0e11",
        foreground: "#ece8df",
        cursor: "#e2b857",
        selectionBackground: "#e2b85744",
      },
      fontFamily: "Consolas, monospace",
      fontSize: 13,
      convertEol: true,
    });
    const fit = new FitAddon();
    term.loadAddon(fit);
    term.open(hostRef.current);
    fit.fit();
    term.writeln("\x1b[36m小凡终端（壳子）\x1b[0m — 后端接入后此处将显示真实 Shell");
    term.write("\r\n$ ");
    term.onData((d) => {
      // 本地回显占位：接入 WebSocket 后改为把按键发往后端
      if (d === "\r") term.write("\r\n（未连接后端）$ ");
      else term.write(d);
    });
    termRef.current = term;

    // ================= WebSocket 连接（预留） =================
    // const ws = new WebSocket(`${wsBaseUrl}/api/terminal?sessionId=...`);
    // ws.onmessage = (ev) => term.write(ev.data);        // pty 输出 → 终端
    // term.onData((d) => ws.send(d));                    // 按键 → pty
    // 组件卸载时：ws.close(); term.dispose();
    // ==========================================================

    const onResize = () => fit.fit();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      term.dispose();
      termRef.current = null;
    };
  }, []);

  return <div ref={hostRef} className="h-full w-full overflow-hidden p-2" />;
}
