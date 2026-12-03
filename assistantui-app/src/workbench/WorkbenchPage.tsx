// ============================================================
// AI 智能体工作台（最终形态）
// 引擎层：assistant-ui ExternalStoreRuntime（RuntimeProvider 只包聊天区）
// 渲染层：旧 index.html 的 DOM/类名，经 templates.tsx 插槽注入
// 外壳：shadcn 风格侧栏 + 文件树 + 聊天区 + 右侧折叠面板（react-resizable-panels）
// ============================================================
import { useEffect, useRef, useState, type CSSProperties } from "react";
import {
  Group,
  Panel,
  Separator,
  type PanelImperativeHandle,
} from "react-resizable-panels";
import { Button } from "../components/ui/button";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "../components/ui/tabs";
import { Dialog, DialogContent } from "../components/ui/dialog";
import { RuntimeProvider } from "../runtime";
import { ChatPanel } from "./ChatPanel";
import { ChatSidebar } from "./ChatSidebar";
import { FileTree } from "./FileTree";
import { WebPreview, WordPreview } from "./Previews";
import { XtermTerminal } from "./XtermTerminal";
import { GitDiffPanel } from "./GitDiffPanel";
import { ModelDialog } from "./ModelDialog";
import { ThemeDialog } from "./ThemeDialog";
import { useWorkbench } from "./workbench-store";
import { ensureThread } from "../store";

type MenuKey = "mcp" | "skills" | "theme" | "model" | null;

export function WorkbenchPage() {
  // 面板状态（zustand：右侧展开态 / 激活 tab / 文件树）
  const rightOpen = useWorkbench((s) => s.rightOpen);
  const setRight = useWorkbench((s) => s.setRight);
  const activeTab = useWorkbench((s) => s.activeTab);
  const openTab = useWorkbench((s) => s.openTab);
  const sidebarOpen = useWorkbench((s) => s.sidebarOpen);
  const setSidebar = useWorkbench((s) => s.setSidebar);
  const filesOpen = useWorkbench((s) => s.filesOpen);
  const setFiles = useWorkbench((s) => s.setFiles);

  const [menu, setMenu] = useState<MenuKey>(null);
  const sideRef = useRef<PanelImperativeHandle>(null);
  const filesRef = useRef<PanelImperativeHandle>(null);
  const rightRef = useRef<PanelImperativeHandle>(null);

  useEffect(() => {
    ensureThread();
  }, []);

  // 面板开合 → 命令式折叠/展开（右侧默认 defaultCollapsed）
  useEffect(() => {
    if (sidebarOpen) sideRef.current?.expand();
    else sideRef.current?.collapse();
  }, [sidebarOpen]);
  useEffect(() => {
    if (filesOpen) filesRef.current?.expand();
    else filesRef.current?.collapse();
  }, [filesOpen]);
  useEffect(() => {
    if (rightOpen) rightRef.current?.expand();
    else rightRef.current?.collapse();
  }, [rightOpen]);

  return (
    <div className="relative flex h-full flex-col" style={{ background: "var(--bg)" }}>
      {/* 顶栏：右侧面板开关 + 文件树开关（shadcn Button） */}
      <header className="wb-topbar">
        <button
          className="wb-icon-btn"
          onClick={() => setSidebar(!sidebarOpen)}
          title={sidebarOpen ? "折叠侧栏" : "展开侧栏"}
        >
          {sidebarOpen ? "⇤" : "☰"}
        </button>
        <span className="wb-title">小凡 · 工作台</span>
        <span className="wb-spacer" />
        <button
          className="wb-icon-btn"
          onClick={() => setFiles(!filesOpen)}
          title="打开 / 关闭文件树"
        >
          📁 文件树
        </button>
        <Button variant="outline" size="sm" onClick={() => setRight(!rightOpen)}>
          {rightOpen ? "收起面板" : "展开面板"}
        </Button>
      </header>

      <Group orientation="horizontal" className="min-h-0 flex-1">
        {/* ① 侧栏（shadcn 骨架 + 旧版视觉） */}
        <Panel
          panelRef={sideRef}
          defaultSize="280px"
          minSize="220px"
          maxSize="380px"
          collapsible
          collapsedSize="0px"
          className="min-w-0"
        >
          {sidebarOpen ? (
            <ChatSidebar
              onCollapse={() => setSidebar(false)}
              onMenu={(k) => setMenu(k)}
            />
          ) : null}
        </Panel>

        <Separator
          className="w-1 bg-transparent transition-colors hover:bg-[#e2b857]/40"
          style={{ opacity: sidebarOpen ? 1 : 0 }}
        />

        {/* ② 文件树 */}
        <Panel
          panelRef={filesRef}
          defaultSize="260px"
          minSize="200px"
          maxSize="420px"
          collapsible
          collapsedSize="0px"
          className="min-w-0"
        >
          <div className="wb-panel">
            {filesOpen ? <FileTree onClose={() => setFiles(false)} /> : null}
          </div>
        </Panel>

        <Separator
          className="w-1 bg-transparent transition-colors hover:bg-[#e2b857]/40"
          style={{ opacity: filesOpen ? 1 : 0 }}
        />

        {/* ③ 聊天区：assistant-ui 运行时只挂在这一栏 */}
        <Panel defaultSize="100%" minSize="420px" className="min-w-0">
          <RuntimeProvider>
            <ChatPanel />
          </RuntimeProvider>
        </Panel>

        <Separator
          className="w-1 bg-transparent transition-colors hover:bg-[#e2b857]/40"
          style={{ opacity: rightOpen ? 1 : 0 }}
        />

        {/* ④ 右侧面板：默认折叠，展开后可拖拽调宽 */}
        <Panel
          panelRef={rightRef}
          defaultSize="460px"
          minSize={rightOpen ? "320px" : "0px"}
          maxSize="680px"
          collapsible
          collapsedSize="0px"
          className="min-w-0"
        >
          <div className="wb-panel flex h-full flex-col">
            <Tabs
              value={activeTab}
              onValueChange={(v) => openTab(v as any)}
              className="flex h-full flex-col gap-0 p-2"
            >
              <TabsList className="mx-auto">
                <TabsTrigger value="web">网页预览</TabsTrigger>
                <TabsTrigger value="docx">Word预览</TabsTrigger>
                <TabsTrigger value="terminal">终端</TabsTrigger>
                <TabsTrigger value="gitdiff">Git Diff</TabsTrigger>
              </TabsList>
              <TabsContent value="web"><WebPreview /></TabsContent>
              <TabsContent value="docx"><WordPreview /></TabsContent>
              <TabsContent value="terminal"><XtermTerminal /></TabsContent>
              <TabsContent value="gitdiff"><GitDiffPanel /></TabsContent>
            </Tabs>
          </div>
        </Panel>
      </Group>

      {/* 弹窗：shadcn Dialog 只做容器，内部 DOM/样式照旧版 */}
      <ModelDialog open={menu === "model"} onOpenChange={(v) => !v && setMenu(null)} />
      <ThemeDialog open={menu === "theme"} onOpenChange={(v) => !v && setMenu(null)} />
      <Dialog open={menu === "mcp" || menu === "skills"} onOpenChange={(v) => !v && setMenu(null)}>
        <DialogContent
          className="max-w-[400px]"
          style={{ background: "transparent", border: 0, boxShadow: "none", padding: 0 }}
        >
          <div className="modal" style={{ width: "100%" }}>
            <div className="modal-head">
              <h3>{menu === "mcp" ? "MCP 工具" : "技能"}</h3>
              <button className="x-close" onClick={() => setMenu(null)}>✕</button>
            </div>
            <p className="sub">面板结构预留，逻辑后续补充。</p>
            <div
              style={{
                textAlign: "center",
                padding: "34px 16px",
                color: "var(--faint)",
                border: "1px dashed var(--line)",
                borderRadius: 14,
                fontSize: 13,
              }}
            >
              敬请期待…
            </div>
          </div>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export type { CSSProperties };
