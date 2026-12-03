// 工具人工审批弹窗（HITL）：后端 SSE approval_request 驱动，确认后才执行
import { useStore } from "../store";

export function ApprovalModal() {
  const approval = useStore((s) => s.pendingApproval);
  if (!approval) return null;
  const resolve = useStore.getState().resolveApproval;

  return (
    <div className="modal-mask approval-mask">
      <div className="modal approval-modal">
        <header className="modal-head">
          <h2>⚠️ 工具调用审批</h2>
        </header>
        <div className="modal-body">
          <p className="form-label">
            小凡请求调用工具，等你确认后才会执行：
          </p>
          <div className="approval-tool-name">{approval.name}</div>
          {approval.args && (
            <pre className="approval-args">{String(approval.args).slice(0, 600)}</pre>
          )}
        </div>
        <footer className="modal-foot">
          <button className="btn ghost" onClick={() => resolve(false)}>
            拒绝
          </button>
          <button className="btn primary" onClick={() => resolve(true)}>
            允许本次执行
          </button>
        </footer>
      </div>
    </div>
  );
}
