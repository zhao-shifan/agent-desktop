import { useEffect, useState } from "react";

/**
 * 调试信息面板（只读）：展示后端引擎模式与灰度开关当前值。
 * - 数据来自 GET /api/runtime_info（server.py 只读端点）；
 * - 全部为启动期环境变量，运行期不可切换，变更需重启后端（与 DeerFlow 等
 *   开源 Agent 工作台做法一致，避免 checkpoint 状态错乱）；
 * - 普通用户默认不可见：仅从顶栏「调试」按钮打开。
 */

interface RuntimeInfo {
  ok: boolean;
  engine: "legacy" | "official";
  hitl_split: boolean;
  hitl: boolean;
  memory_user_isolate: boolean;
  mcp_preload: boolean;
  checkpointer: string;
  precompile: boolean;
}

function Flag({ label, on }: { label: string; on: boolean }) {
  return (
    <div className="wb-debug-row">
      <code className="wb-debug-key">{label}</code>
      <span className={`wb-debug-val ${on ? "is-on" : "is-off"}`}>{on ? "开启" : "关闭"}</span>
    </div>
  );
}

export function DebugDialog({ onClose }: { onClose: () => void }) {
  const [info, setInfo] = useState<RuntimeInfo | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    fetch("/api/runtime_info")
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((data: RuntimeInfo) => {
        if (alive) setInfo(data);
      })
      .catch((e: Error) => {
        if (alive) setError(e.message || "请求失败");
      });
    return () => {
      alive = false;
    };
  }, []);

  return (
    <div className="wb-debug-mask" onClick={onClose} role="presentation">
      <div className="wb-debug-dialog" onClick={(event) => event.stopPropagation()}>
        <div className="wb-debug-head">
          <strong>调试信息</strong>
          <button type="button" className="wb-debug-close" onClick={onClose} aria-label="关闭">
            ✕
          </button>
        </div>
        <p className="wb-debug-hint">
          只读展示。以下为后端启动期环境变量，变更需重启后端生效；不做会话内动态开关，防止
          checkpoint 状态错乱。
        </p>
        {error ? (
          <p className="wb-debug-error">读取失败：{error}（后端未运行或接口不可用）</p>
        ) : null}
        {!info && !error ? <p className="wb-debug-hint">读取中…</p> : null}
        {info ? (
          <div className="wb-debug-body">
            <div className="wb-debug-row">
              <code className="wb-debug-key">XIAOFAN_ENGINE</code>
              <span className={`wb-debug-val ${info.engine === "official" ? "is-on" : "is-off"}`}>
                {info.engine === "official" ? "official 官方引擎" : "legacy 旧图"}
              </span>
            </div>
            <Flag label="XIAOFAN_HITL_SPLIT" on={info.hitl_split} />
            <Flag label="XIAOFAN_HITL" on={info.hitl} />
            <Flag label="XIAOFAN_MEMORY_USER_ISOLATE" on={info.memory_user_isolate} />
            <Flag label="XIAOFAN_MCP_PRELOAD" on={info.mcp_preload} />
            <Flag label="XIAOFAN_PRECOMPILE" on={info.precompile} />
            <div className="wb-debug-row">
              <code className="wb-debug-key">XIAOFAN_CHECKPOINTER</code>
              <span className="wb-debug-val">{info.checkpointer}</span>
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
