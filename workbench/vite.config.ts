import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";
import path from "node:path";

// 修复（问题4）：根 index.html（旧聊天页源文件）位于 workbench 项目根之外，
// Vite 不会监听它；此前只在 predev/prebuild 同步一次，开发中改旧页后刷新不生效。
// 这里把根 index.html 挂进 Vite watcher，变更时自动重跑 scripts/sync-legacy.mjs，
// 并带 1s 防抖（编辑器常触发连续多次 change）。
function legacySyncWatcher(): Plugin {
  const root = path.dirname(fileURLToPath(import.meta.url));
  const legacyIndex = path.join(root, "..", "index.html");
  const syncScript = path.join(root, "scripts", "sync-legacy.mjs");
  let timer: ReturnType<typeof setTimeout> | null = null;
  return {
    name: "wb-legacy-sync-watcher",
    apply: "serve",
    configureServer(server) {
      server.watcher.add(legacyIndex);
      server.watcher.on("change", (changed) => {
        if (path.resolve(changed) !== path.resolve(legacyIndex)) return;
        if (timer) clearTimeout(timer);
        timer = setTimeout(() => {
          const child = spawn(process.execPath, [syncScript], { cwd: root, stdio: "inherit" });
          child.on("close", async () => {
            // 生成副本 public/legacy/chat.html 变化后让 Vite 重新读取该静态资源
            const mod = await server.moduleGraph.getModuleByUrl("/legacy/chat.html");
            if (mod) server.moduleGraph.invalidateModule(mod);
            server.ws.send({ type: "full-reload" });
          });
        }, 1000);
      });
    },
  };
}

// 工作台与旧版服务（server.py，8765）同源部署时，/api 会自然代理；
// 开发期由 Vite 代理到本机 8765，方便旧聊天页在 iframe 里直接调用 SSE。
export default defineConfig({
  plugins: [react(), legacySyncWatcher()],
  appType: "mpa",
  server: {
    // 必须显式绑 127.0.0.1：Vite 默认绑 localhost，在 Windows 上只监听 [::1]（IPv6），
    // 浏览器按 IPv4 打开 127.0.0.1:5276 / localhost:5276 会直接 ERR_CONNECTION_REFUSED。
    // 项目其它地方（server.py、vite 代理 target、启动脚本）统一用 127.0.0.1。
    host: "127.0.0.1",
    port: 5276,
    strictPort: true,
    watch: {
      // 某些编辑器/杀软会短暂锁住临时目录，chokidar 在 Windows 上会抛 EBUSY；
      // 忽略这些临时文件，避免开发服务器被无关文件拖崩。
      ignored: ["**/*.tmpdir/**", "**/*.tmp"],
    },
    proxy: {
      "/api": { target: "http://127.0.0.1:8765", changeOrigin: true },
      "/v1": { target: "http://127.0.0.1:8765", changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    chunkSizeWarningLimit: 2000,
  },
  preview: {
    host: "127.0.0.1",
    port: 5276,
    proxy: {
      "/api": { target: "http://127.0.0.1:8765", changeOrigin: true },
      "/v1": { target: "http://127.0.0.1:8765", changeOrigin: true },
    },
  },
});
