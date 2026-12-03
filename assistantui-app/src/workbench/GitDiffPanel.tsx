// Git Diff 面板：diff2html 渲染容器
// 获取 diff 数据逻辑预留占位（后续接 git 后端接口）
import { useEffect, useRef, useState } from "react";
import { Diff2HtmlUI } from "diff2html/lib/ui/js/diff2html-ui-slim.js";
import { ColorSchemeType } from "diff2html/lib/types";
import "diff2html/bundles/css/diff2html.min.css";

export function GitDiffPanel() {
  const hostRef = useRef<HTMLDivElement>(null);
  const [empty, setEmpty] = useState(true);

  useEffect(() => {
    if (!hostRef.current) return;

    // ================= diff 数据获取（预留占位） =================
    // const res = await fetch(`${backendBaseUrl}/api/git/diff?repo=...`);
    // const unifiedDiff = await res.text();
    // ============================================================
    const unifiedDiff = ""; // 占位：拿到真实 diff 前显示空态

    if (!unifiedDiff.trim()) {
      setEmpty(true);
      return;
    }
    setEmpty(false);
    const ui = new Diff2HtmlUI(hostRef.current, unifiedDiff, {
      synchronisedScroll: true,
      highlight: true,
      colorScheme: ColorSchemeType.DARK,
    });
    ui.draw();
  }, []);

  return (
    <div className="h-full overflow-y-auto bg-[#0d0e11] p-3">
      {empty ? (
        <div className="grid h-full place-content-center text-sm text-[#98938a]">
          暂无变更（diff 数据源接入后在此渲染）
        </div>
      ) : (
        <div ref={hostRef} />
      )}
    </div>
  );
}
