// 右侧面板 4 个标签页的内容组件
import { useEffect, useRef } from "react";
import { renderAsync } from "docx-preview";
import { useWorkbench } from "./workbench-store";

/** 网页预览：iframe 沙箱渲染 blob URL（工具联动自动写入） */
export function WebPreview() {
  const url = useWorkbench((s) => s.webBlobUrl);
  if (!url)
    return (
      <div className="grid h-full place-content-center text-sm text-[#98938a]">
        暂无网页预览（工具产出网页后自动打开）
      </div>
    );
  return (
    <iframe
      title="网页预览"
      src={url}
      sandbox="allow-scripts"
      className="h-full w-full border-0 bg-white"
    />
  );
}

/** Word 预览：docx-preview 渲染 docx blob（工具联动自动写入） */
export function WordPreview() {
  const url = useWorkbench((s) => s.docxBlobUrl);
  const hostRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!url || !hostRef.current) return;
    hostRef.current.innerHTML = "";
    fetch(url)
      .then((r) => r.blob())
      .then((blob) =>
        renderAsync(blob, hostRef.current!, undefined, {
          className: "docx-preview",
          inWrapper: true,
          ignoreWidth: false,
        }),
      )
      .catch(() => {});
  }, [url]);

  if (!url)
    return (
      <div className="grid h-full place-content-center text-sm text-[#98938a]">
        暂无 Word 预览（文档产出后自动打开）
      </div>
    );
  return (
    <div
      ref={hostRef}
      className="docx-host h-full overflow-y-auto bg-[#f2efe9] p-4"
    />
  );
}
