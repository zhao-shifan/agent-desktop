// 文件树 UI：展开折叠 + 文件夹/文件图标（lucide）
// 后端目录接口只预留占位，不实现读取服务
import { useMemo, useState } from "react";
import { ChevronRight, File, Folder, FolderOpen } from "lucide-react";
import { cn } from "../lib/utils";

export interface FileNode {
  name: string;
  path: string;
  type: "dir" | "file";
  children?: FileNode[];
}

// ---- 后端目录接口（占位注释，后续接入时替换 MOCK_TREE）----
// async function fetchTree(root: string): Promise<FileNode[]> {
//   const res = await fetch(`${backendBaseUrl}/api/files/tree?root=${encodeURIComponent(root)}`);
//   return res.json(); // 预期返回 FileNode[]
// }

const MOCK_TREE: FileNode[] = [
  {
    name: "agent_data",
    path: "/agent_data",
    type: "dir",
    children: [
      { name: "model_config.json", path: "/agent_data/model_config.json", type: "file" },
      { name: "mcp_servers.json", path: "/agent_data/mcp_servers.json", type: "file" },
    ],
  },
  {
    name: "server",
    path: "/server",
    type: "dir",
    children: [{ name: "libs", path: "/server/libs", type: "dir", children: [] }],
  },
  { name: "agent_graph.py", path: "/agent_graph.py", type: "file" },
  { name: "server.py", path: "/server.py", type: "file" },
  { name: "tools_layer.py", path: "/tools_layer.py", type: "file" },
];

function TreeNode({ node, depth }: { node: FileNode; depth: number }) {
  const [open, setOpen] = useState(depth < 1);
  const isDir = node.type === "dir";
  return (
    <div>
      <button
        className={cn(
          "flex w-full items-center gap-1.5 rounded-lg px-2 py-1.5 text-left text-[13px] text-[#98938a] transition-colors cursor-pointer",
          "hover:bg-[#e2b857]/12 hover:text-[#ece8df]",
        )}
        style={{ paddingLeft: 8 + depth * 14 }}
        onClick={() => isDir && setOpen(!open)}
      >
        {isDir ? (
          <>
            {open ? (
              <FolderOpen className="h-4 w-4 shrink-0 text-[#e2b857]" />
            ) : (
              <Folder className="h-4 w-4 shrink-0 text-[#e2b857]" />
            )}
            {open && <ChevronRight className="h-3 w-3 rotate-90 shrink-0 opacity-60" />}
          </>
        ) : (
          <File className="h-4 w-4 shrink-0 opacity-70" />
        )}
        <span className="truncate">{node.name}</span>
      </button>
      {isDir && open &&
        node.children?.map((c) => (
          <TreeNode key={c.path} node={c} depth={depth + 1} />
        ))}
    </div>
  );
}

export function FileTree({ onClose }: { onClose?: () => void }) {
  // TODO: 接入后端目录接口后，这里改为 useEffect + fetchTree(root)
  const tree = useMemo(() => MOCK_TREE, []);
  return (
    <div className="flex h-full flex-col">
      <div className="flex items-center justify-between border-b border-[var(--wb-border)] px-3 py-2.5">
        <span className="text-xs font-bold text-[#98938a]">项目文件</span>
        <button
          className="wb-icon-btn"
          style={{ padding: "2px 7px", fontSize: 11 }}
          onClick={onClose}
          title="关闭文件树"
        >
          ✕
        </button>
      </div>
      <div className="flex-1 overflow-y-auto p-1.5">
        {tree.map((n) => (
          <TreeNode key={n.path} node={n} depth={0} />
        ))}
      </div>
    </div>
  );
}
