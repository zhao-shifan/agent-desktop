# -*- coding: utf-8 -*-
"""小凡智能体 · SSE 回调体系（第五轮整改·改造项 2，XIAOFAN_CALLBACKS=1 启用）

参考资料（标准实现）：
- LangChain 官方 Callbacks 机制：BaseCallbackHandler 子类，按事件名覆写
  on_llm_start / on_llm_new_token / on_llm_end / on_llm_error /
  on_tool_start / on_tool_end / on_tool_error
  https://docs.langchain.com/oss/python/langchain/callbacks
- handler 经 ChatOpenAI(callbacks=[...]) 与 tool.invoke(config={"callbacks":[...]})
  两个官方入口接入；与 LANGSMITH_TRACING 共存（官方 callbacks 体系即
  LangSmith 的追踪通道，兼容性由官方保证）。

【此处为适配层，上游无标准】以下为本项目适配决策：
- LangChain 回调事件 → 本项目 SSE 契约（sse_schema / v1 信封）的映射表：
    on_tool_start  → {"tool": {id,name,args,status:"running"}}   （既有契约）
    on_tool_end    → {"tool": {id,name,status:"done",preview}}   （既有契约）
                     + artifact 识别（sse_schema.detect_artifact）
    on_tool_error  → 不发 SSE：现有协议中工具错误以 done + 错误文案回灌
                     呈现（tools_layer.run_tool 从不抛出），保持不变，仅记日志
    on_llm_start / on_llm_end / on_llm_error → 现有 SSE 契约没有模型生命周期
                     事件（thinking 心跳由节点计时器负责），因此这三个回调
                     只记日志，不发任何 SSE —— 保证"事件名称/payload 完全不变"
- on_llm_new_token 明确不实现推送（约束）：流式 token 仍走 call_model 节点内
  held 缓冲恢复层，回调直推会绕过恢复层导致裸 JSON 泄漏到前端。
- set_context(tc_id, name, args)：每个会话独立 handler 实例（绑定该会话 sse
  通道），节点在调用每个工具前登记当前 tool_call 上下文——LangChain 回调
  不携带本项目 tool_call id/原始参数（官方事件只有序列化 inputs），上下文
  登记是纯适配层补齐。
"""
import threading

try:
    from langchain_core.callbacks import BaseCallbackHandler
except ImportError as e:  # pragma: no cover
    raise ImportError(
        "sse_callbacks 需要 langchain-core，请在运行时 Python 里安装 langchain\n"
        f"原始错误：{e}")


class SSECallbackHandler(BaseCallbackHandler):
    """会话级 SSE 回调：模型/工具生命周期事件 → 既有 SSE 契约。

    每个会话在 run_chat 创建一个实例，绑定该会话的 sse 写出函数；
    输出经 server._sse 的 v1 信封统一包装（与改造前格式完全一致）。
    """

    def __init__(self, sse):
        super().__init__()
        self._sse = sse
        self._lock = threading.Lock()
        self._ctx = {}      # 当前工具调用上下文 {id, name, args}

    # ---- 适配层：节点登记当前 tool_call 上下文（官方回调不带本项目 id/原始参数） ----
    def set_context(self, tc_id, name, args_str):
        with self._lock:
            self._ctx = {"id": tc_id, "name": name, "args": str(args_str or "")}

    # ================= 工具生命周期（发 SSE，既有契约格式） =================
    def on_tool_start(self, serialized, input_str, *, run_id=None,
                      parent_run_id=None, tags=None, metadata=None,
                      inputs=None, **kwargs):
        with self._lock:
            cid, name, args = self._ctx.get("id"), self._ctx.get("name"), self._ctx.get("args")
        if not name:
            return
        self._sse({"tool": {"id": cid, "name": name, "args": args or "",
                            "status": "running"}})

    def on_tool_end(self, output, *, run_id=None, parent_run_id=None,
                    tags=None, run_manager=None, **kwargs):
        with self._lock:
            cid, name, args = self._ctx.get("id"), self._ctx.get("name"), self._ctx.get("args")
        if not name:
            return
        result = str(output)
        # 与节点内旧格式逐字段一致（agent_graph _run_one 原实现）
        self._sse({"tool": {"id": cid, "name": name,
                            "status": "done", "preview": result[:400]}})
        # artifact 识别从本回调采集（改造项 4）：与节点内旧逻辑同一检测函数，
        # 失败静默（纯附加事件）
        try:
            import sse_schema
            art = sse_schema.detect_artifact(name, args or "", result)
            if art is not None:
                self._sse({"artifact": art.model_dump(by_alias=True)})
        except Exception:
            pass

    def on_tool_error(self, error, *, run_id=None, parent_run_id=None,
                      tags=None, run_manager=None, **kwargs):
        # 现有协议：工具错误以 done+错误文案回灌（run_tool 从不抛出），不发新事件
        print(f"[callback] on_tool_error：{error}", flush=True)

    # ================= 模型生命周期（不发 SSE，仅日志；协议不变） =================
    def on_llm_start(self, serialized, prompts, *, run_id=None,
                     parent_run_id=None, tags=None, metadata=None,
                     run_manager=None, **kwargs):
        # 现有 SSE 契约没有模型开始事件；思考心跳由节点计时器负责（不变）
        pass

    def on_llm_end(self, response, *, run_id=None, parent_run_id=None,
                   tags=None, run_manager=None, **kwargs):
        pass

    def on_llm_error(self, error, *, run_id=None, parent_run_id=None,
                     tags=None, run_manager=None, **kwargs):
        # 模型错误由 call_model 既有重试/server 兜底经 choices/error 事件呈现（不变）
        print(f"[callback] on_llm_error：{error}", flush=True)
