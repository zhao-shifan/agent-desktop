# -*- coding: utf-8 -*-
"""小凡智能体 · LangGraph 对话图（v2.0 架构升级）

把原 server.py 手写的 function-calling 循环迁移为 LangGraph StateGraph。
图结构：

    START → prepare → call_model ─┬─(有 tool_calls)→ exec_tools → call_model …
                                  ├─(正文漏发工具)→ 恢复层补执行 → call_model
                                  └─(最终回答 / 超轮)→ finalize → END

与旧实现逐项对齐的行为（一项不少）：
- 人设注入在 handle_chat 入口（不变）；本图负责：长期记忆注入、强制预搜索
- 上下文预算裁剪 _trim_history（每次调模型前）
- 思考心跳 SSE（6 秒无响应开始发 thinking.elapsed）
- 429/5xx 指数退避重试（最多 2 次）
- reasoning_content 思考文字实时转发
- 恢复层：模型漏发 tool_call 时从正文解析并补执行（Qwen-Agent 同思路）
- 多 tool_calls 并发执行（线程池，按原顺序回灌）
- 工具结果统一截断 MAX_CHARS，防上下文爆炸
- 超轮收尾：让模型基于已有信息总结（smolagents 同思路）
- trace_event 全链路日志、异步记忆抽取

SSE 事件格式与旧协议完全一致，前端零改动。
执行工具仍统一走 tools_layer.run_tool（保留 perm 权限、MCP、lark_cli 分发）。
"""
import json
import os
import re
import threading
import time
import concurrent.futures

import urllib.error

import tools_layer
from server_helpers import trim_history

# ---- LangChain / LangGraph ----
try:
    from langchain_openai import ChatOpenAI
    from langchain_core.messages import AIMessage, ToolMessage
    from langchain_core.messages.utils import convert_to_openai_messages
    from langchain_core.runnables import RunnableConfig   # 官方：节点第二参数类型
    from langgraph.graph import StateGraph, START, END
    # 第三阶段整改（R1，本阶段接入）：LangGraph 官方 HITL API
    # - interrupt(value, response_schema=...)：节点内挂起并等待人工决策
    #   （langgraph/types.py L906-1012，本机 1.2.24 实证）
    # - Command(resume=...)：恢复挂起的图，节点从头部重放（L843-867、L987-989）
    from langgraph.types import Command, interrupt
    from typing import TypedDict
except ImportError as e:  # pragma: no cover
    raise ImportError(
        "缺少 LangChain/LangGraph 依赖，请在运行时 Python 里执行：\n"
        "  python -m pip install langgraph langchain langchain-openai\n"
        f"原始错误：{e}")

MAX_ROUNDS = tools_layer.MAX_ROUNDS
MAX_CHARS = tools_layer.MAX_CHARS


# ----------------------------------------------------------------------
# MCP 工具（langchain-mcp-adapters 官方适配器）
# 配置沿用 agent_data/mcp_servers.json：
#   stdio 服务器：{"name","command","args"} → transport="stdio"
#   http 服务器： {"name","url"[,"transport"]} → transport="streamable_http"/"sse"
# 与 tools_layer 的零依赖 stdio 客户端并存：那边负责兜底与管理面板数据源，
# 这边把工具以 LangChain StructuredTool 形式并入 bind_tools。
# 加载结果模块级缓存；失败只打日志并降级为仅内置工具，绝不拖垮主对话。
# ----------------------------------------------------------------------
_MCP_LC_TOOLS: list = []            # 缓存的 BaseTool/StructuredTool 列表
_MCP_LC_BY_NAME: dict = {}          # name -> BaseTool（exec_tools 直连执行用）
_MCP_LC_LOADED = {"done": False}
_MCP_LC_LOCK = threading.Lock()     # 预加载与首条消息并发：后者等待前者完成
# 第八阶段整改（MCP 预加载，XIAOFAN_MCP_PRELOAD）：常驻客户端实例。
# 【实证】0.3.2 MultiServerMCPClient 自身不持有长连接（仅存 connections dict，
# 会话在 get_tools/工具调用时按需创建，官方 docstring："A new session will be
# created for each tool call"）——"常驻"的含义是客户端实例与工具清单进程级
# 复用、预加载把建连接+tools/list 移出首条用户请求；invoke 每次新建会话是
# 上游设计，本工单不改（官方另有 load_mcp_tools(session) 长会话路径，需在
# 同步服务里长期持有 asyncio 上下文，侵入性大，不采用）。
_MCP_LC_CLIENT = None


def mcp_lc_reset():
    """销毁常驻客户端 + 失效缓存：/api/mcp 保存配置后调用，下次对话重建。

    【实证】客户端不持有长会话（见上方注释），销毁即丢弃引用即可，
    无需显式 close（0.3.2 无同步 close API）。"""
    global _MCP_LC_CLIENT
    with _MCP_LC_LOCK:   # 预加载进行中时等其完成再销毁，避免半成品状态
        _MCP_LC_TOOLS.clear()
        _MCP_LC_BY_NAME.clear()
        _MCP_LC_LOADED["done"] = False
        _MCP_LC_CLIENT = None


def _mcp_lc_connections():
    """把 mcp_servers.json 翻译成 MultiServerMCPClient 的 connections dict。
    transports 依据 langchain-mcp-adapters 0.3.2 sessions.py：
    StdioConnection{transport:"stdio",command,args} /
    StreamableHttpConnection{transport:"streamable_http",url} /
    SSEConnection{transport:"sse",url}。"""
    cfg = json.loads(open(tools_layer._mcp_config_path(), "rb").read().decode("utf-8"))
    conns = {}
    for s in (cfg.get("servers") or []):
        if not isinstance(s, dict):
            continue
        name = str(s.get("name") or "").strip()
        if not name:
            continue
        if s.get("url"):
            conns[name] = {"url": str(s["url"]),
                           "transport": s.get("transport") or "streamable_http"}
        elif s.get("command"):
            conns[name] = {"command": str(s["command"]),
                           "args": [str(a) for a in (s.get("args") or [])],
                           "transport": "stdio"}
    return conns


def _load_mcp_lc_tools():
    """同步加载（内部转 asyncio.run），带缓存 + 常驻客户端复用。
    任何失败只打日志并返回空列表。预加载开启时服务启动阶段已后台完成，
    这里直接命中缓存，不阻塞首条消息；预加载进行中的并发调用在本函数
    锁上等待完成（done 标志在加载结束后才置位，不会拿到半成品空清单）。"""
    global _MCP_LC_CLIENT
    if _MCP_LC_LOADED["done"]:
        return _MCP_LC_TOOLS
    with _MCP_LC_LOCK:
        if _MCP_LC_LOADED["done"]:      # 双重检查：等锁期间别的线程已加载完
            return _MCP_LC_TOOLS
        try:
            conns = _mcp_lc_connections()
            if not conns:
                _MCP_LC_LOADED["done"] = True
                return _MCP_LC_TOOLS
            from langchain_mcp_adapters.client import MultiServerMCPClient
            if _MCP_LC_CLIENT is None:      # 常驻复用：/api/mcp 重载时才销毁重建
                _MCP_LC_CLIENT = MultiServerMCPClient(conns, tool_name_prefix=True)
            client = _MCP_LC_CLIENT
            import asyncio
            try:
                asyncio.get_running_loop()
                # 已在事件循环内（理论上不会，LangGraph 同步 invoke）：换线程跑
                import concurrent.futures as _cf
                with _cf.ThreadPoolExecutor(1) as ex:
                    tools = ex.submit(asyncio.run, client.get_tools()).result(timeout=120)
            except RuntimeError:
                tools = asyncio.run(client.get_tools())
            builtin_names = {t["function"]["name"] for t in tools_layer.TOOL_DEFS}
            for t in tools:
                n = getattr(t, "name", "")
                if not n or n in builtin_names or n in _MCP_LC_BY_NAME:
                    continue
                _MCP_LC_BY_NAME[n] = t
                _MCP_LC_TOOLS.append(t)
            if _MCP_LC_TOOLS:
                print(f"[MCP-adapters] 已挂载 {len(_MCP_LC_TOOLS)} 个工具："
                      f"{list(_MCP_LC_BY_NAME)}", flush=True)
            _MCP_LC_LOADED["done"] = True   # 加载完成后才置位：并发等待者不会拿到空清单
        except Exception as e:
            print(f"[MCP-adapters] 加载失败，降级为仅内置工具：{e}", flush=True)
            _MCP_LC_TOOLS.clear()
            _MCP_LC_BY_NAME.clear()
            _MCP_LC_CLIENT = None   # 坏配置的客户端一并销毁，重载时重建
            _MCP_LC_LOADED["done"] = True   # 失败也算"已定案"，降级为仅内置工具
    return _MCP_LC_TOOLS


def _invoke_mcp_lc_tool(name, args_json):
    """直连执行 adapter 返回的 BaseTool（每次调用自动开新 MCP 会话）。"""
    tool = _MCP_LC_BY_NAME.get(name)
    if tool is None:
        return "未知 MCP 工具：%s" % name
    try:
        kwargs = json.loads(args_json) if isinstance(args_json, str) and args_json.strip() else {}
        return str(tool.invoke(kwargs))[:MAX_CHARS]
    except Exception as e:
        return "工具执行失败：%s" % e


def _all_bind_tools():
    """内置 OpenAI function 定义 + MCP adapter 工具，供 bind_tools 使用。"""
    return list(tools_layer.TOOL_DEFS) + _load_mcp_lc_tools()


# ----------------------------------------------------------------------
# MCP 预加载（第八阶段整改，XIAOFAN_MCP_PRELOAD，默认 1）
# 【此处为适配层，上游无标准】服务启动阶段后台线程预跑 _load_mcp_lc_tools：
# 建连接 + tools/list 的开销移出首条用户消息；失败只打日志、工具清单留空
# （降级为仅内置工具），绝不阻塞/拖垮主对话。=0 维持原懒加载行为（一键回滚）。
# 两条引擎共用：旧图与 agent_engine_official 的 MCP 工具都取自本模块注册表。
# ----------------------------------------------------------------------
def mcp_preload():
    """后台预初始化常驻 MCP 客户端与工具清单（幂等：命中缓存即秒回）。"""
    try:
        tools = _load_mcp_lc_tools()
        print(f"[MCP-preload] 预加载完成：{len(tools)} 个 LC MCP 工具就绪", flush=True)
    except Exception as e:
        print(f"[MCP-preload] 预加载失败（不影响主对话）：{e}", flush=True)


def _kick_mcp_preload():
    if os.environ.get("XIAOFAN_MCP_PRELOAD", "1") != "0":
        threading.Thread(target=mcp_preload, daemon=True,
                         name="mcp-preload").start()


# ----------------------------------------------------------------------
# Graph 预编译缓存（第三阶段整改 R6）
# 【标准实现】参考 LangGraph 官方：
# - StateGraph.compile() 产物可复用，官方示例均在启动时编译一次、
#   多次 invoke（https://langchain-ai.github.io/langgraph/；
#   本机 langgraph 1.2.24 Pregel 实现为线程安全 invoke）
# - 节点函数第二个参数 config: RunnableConfig 由框架注入，请求级参数经
#   config["configurable"] 传入（LangGraph 官方 runtime/config 机制；
#   langgraph.config.get_config 为同源的运行时读取器，config.py 本机实证）
# - 模型实例属请求级数据（base/key/model 每请求可变），在节点内按请求构造，
#   不进图闭包——与官方"运行时配置经 configurable 传递"的用法一致
# 【此处为适配层，上游无标准】灰度开关 XIAOFAN_PRECOMPILE（默认开），
# 设 0 回退到旧的每请求 build_graph 路径（约束 6 的回滚要求）。
# ----------------------------------------------------------------------
_COMPILED: dict = {}   # 引擎名 -> 编译好的图（结构固定，checkpointer 进程内共享）


def _make_llm(cfg):
    """按请求级配置构造绑定了工具的 ChatOpenAI（原 build_graph 闭包版上提，
    参数逐项一致：base/key/model/temperature/topP/maxTokens/reasoning）。

    【标准实现·改造项 1】XIAOFAN_RETRY_NATIVE=1 时传官方 max_retries=2：
    ChatOpenAI 的重试由底层 OpenAI SDK 承担，默认只对 408/409/429/5xx 与
    连接异常重试（官方默认 retry_if_exception_types 语义），流式场景下
    重试发生在单个 HTTP 请求内部，不会重复下发已流出的 token——这是官方
    对流式重试的推荐姿势（对比 Runnable.with_retry 会整体重跑、重复吐 token，
    见上一轮方案评审结论）。
    【标准实现·改造项 2】XIAOFAN_CALLBACKS=1 时挂会话级 SSECallbackHandler
    （官方 callbacks 入口：ChatOpenAI(callbacks=[...])；与 LANGSMITH_TRACING
    共存，官方同一套回调机制）。
    """
    extra = {}
    reasoning = cfg.get("reasoning") or "auto"
    if "bigmodel" in (cfg.get("base") or ""):
        if reasoning in ("off", "low", "medium", "high"):
            extra["thinking"] = {"type": "disabled" if reasoning == "off" else "enabled"}
    else:
        # DeepSeek 官方契约（2026-12-03 核对 api-docs.deepseek.com）：thinking 与
        # reasoning_effort 都缺省时 thinking 默认 enabled——"off" 必须显式下发
        # thinking disabled，否则"关深度思考"形同虚设。
        # 适用范围：除 OpenAI 官方（对未知 body 字段直接 400）外的所有端点。
        # 2026-12-03 trace 实证：用户走火山方舟 ark.cn-beijing.volces.com 的
        # DeepSeek-V4.1-Flash，base 不含 "deepseek" 字样，按端点名门控会漏。
        if reasoning == "off" and "api.openai.com" not in (cfg.get("base") or ""):
            extra["thinking"] = {"type": "disabled"}
        elif reasoning not in ("auto", "off"):
            extra["reasoning_effort"] = reasoning
    kwargs = dict(
        base_url=cfg.get("base"),
        api_key=cfg.get("key") or "EMPTY",
        model=cfg.get("model"),
        temperature=cfg.get("temperature"),
        top_p=cfg.get("topP"),
        max_tokens=cfg.get("maxTokens"),
        timeout=300,
        extra_body=extra,
    )
    if os.environ.get("XIAOFAN_RETRY_NATIVE", "0") == "1":
        kwargs["max_retries"] = 2     # 官方参数：SDK 内部按请求重试，流式安全
    print(f"[LLM] base={cfg.get('base')} model={cfg.get('model')} "
          f"reasoning={reasoning} extra={extra}", flush=True)
    cb = cfg.get("wb_callbacks")
    if cb is not None:
        kwargs["callbacks"] = [cb]    # 官方回调入口（会话级实例，见 run_chat）
    return ChatOpenAI(**kwargs).bind_tools(_all_bind_tools())


def _get_compiled_graph():
    """进程级缓存：整图只编译一次（第三阶段整改核心目标）。
    第六阶段：按 XIAOFAN_HITL_SPLIT 分变体缓存（legacy/split 各一张图），
    图结构与 checkpointer 均一致；请求级差异全部
    经 invoke(config={"configurable": ...}) 传入，不进图结构。
    拓扑属编译产物：切换开关需重启进程生效。"""
    variant = "split" if os.environ.get("XIAOFAN_HITL_SPLIT", "0") == "1" else "legacy"
    if variant not in _COMPILED:
        _COMPILED[variant] = build_graph()
        print(f"[Graph] 预编译完成（{variant} 拓扑，进程内复用，"
              f"XIAOFAN_PRECOMPILE=0 可回退）", flush=True)
    return _COMPILED[variant]


def _execute_tool_call(tc, cfg, perm, executed_results, skip_legacy_approval=False):
    """单工具执行（第六阶段从 exec_tools._run_one 原样提取为模块级函数，
    legacy exec_tools 与拆分拓扑的 run_tool 节点共用同一实现，防止双份漂移）。

    返回 (tc, name, result)。包含：executed_results 缓存短路、BaseTool/
    回调上下文/事件门控、MCP 直连、tools_layer 兜底、artifact（节点内路径）、
    trace。skip_legacy_approval=True 时跳过旧全局 approveTools Event 桥
    （拆分拓扑的审批在上游 review/human 节点完成）。
    """
    fn = tc.get("function") or {}
    t0 = time.time()
    # ---- executed_results 缓存命中：重放时直接返回既有结果，
    #      不重复执行、不重发 running/done/artifact 事件 ----
    tid0 = str(tc.get("id") or "")
    if tid0 in executed_results:
        return tc, fn.get("name"), executed_results[tid0]
    # ---- 请求级工具预算（2026-12-03）：单次用户提问内 web_search≤6 次、
    #      fetch_url≤4 次。trace 实证提示词预算拦不住总轮数（一轮 2 条守规，
    #      但整题跑了 8 条搜索 16~18 轮），总时长被模型思考轮数放大，硬预算
    #      直接在执行层拦截；超预算返回引导语，模型基于已有信息作答。
    #      计数挂在 cfg（请求级 dict，prepare 每请求新建）上，跨轮累计。 ----
    name0 = fn.get("name")
    if name0 in ("web_search", "fetch_url"):
        budget = cfg.setdefault("_tool_budget", {"web_search": 0, "fetch_url": 0})
        caps = {"web_search": 6, "fetch_url": 4}
        if budget.get(name0, 0) >= caps[name0]:
            print(f"[预算] {name0} 超出单题上限 {caps[name0]} 次，拒绝执行", flush=True)
            sse0 = cfg.get("sse")
            if sse0:
                sse0({"tool": {"id": tc.get("id"), "name": name0,
                               "args": str(fn.get("arguments") or ""),
                               "status": "budget_exceeded"}})
            return (tc, name0,
                    f"（{name0} 调用次数已达本次提问上限 {caps[name0]} 次。"
                    f"禁止再调用任何搜索/抓取工具，请立即基于上面已获取的信息给出最佳回答；"
                    f"确实缺失的关键信息如实说明即可。）")
        budget[name0] = budget.get(name0, 0) + 1
    # ---- 改造项 2/4：回调上下文登记 + BaseTool 分发开关 ----
    cb = cfg.get("wb_callbacks")     # SSECallbackHandler 或 None
    base_tool = None
    if os.environ.get("XIAOFAN_BASETOOL", "0") == "1":
        try:
            import xiaofan_tools
            base_tool = xiaofan_tools.get_tool_map(perm).get(fn.get("name"))
        except Exception as e:
            print(f"[BaseTool] 工具表构建失败，降级 run_tool：{e}", flush=True)
    # 工具回调只在 BaseTool 路径生效（on_tool_start/end 随 tool.invoke
    # 触发；legacy run_tool 不经过 LangChain 工具回调，若回调开启而
    # BaseTool 未启用，手动事件照发，避免工具事件丢失）
    cb_active = cb if (cb is not None and base_tool is not None) else None
    if cb_active is not None:
        # 官方回调不携带本项目 tool_call id/原始参数（适配层：上下文登记）
        cb.set_context(tid0, fn.get("name"), str(fn.get("arguments") or ""))
    args_json = str(fn.get("arguments") or "")
    sse = cfg.get("sse")
    # ---- 人工审批（HITL，旧全局逻辑）：approveTools 开启时执行前先请示。
    #      XIAOFAN_HITL=1（节点内 Phase A）或 XIAOFAN_HITL_SPLIT=1（独立
    #      审批节点）时跳过本 Event 桥，避免双重审批 ----
    hitl_on = os.environ.get("XIAOFAN_HITL", "0") == "1"
    if (not hitl_on) and (not skip_legacy_approval) \
            and cfg.get("approveTools") and callable(cfg.get("waitApproval")):
        aid = str(tc.get("id") or "") or ("apr-%d" % int(time.time() * 1000))
        sse({"approval_request": {"id": aid, "name": fn.get("name"),
                                  "args": str(fn.get("arguments") or "")}})
        approved = bool(cfg["waitApproval"](aid, 120))
        if not approved:
            print(f"[审批] 用户拒绝/超时：{fn.get('name')}", flush=True)
            try:
                tools_layer.trace_event("approval", {"name": fn.get("name"),
                                                     "approved": False})
            except Exception:
                pass
            sse({"tool": {"id": tc.get("id"), "name": fn.get("name"),
                          "args": str(fn.get("arguments") or ""),
                          "status": "denied"}})
            return tc, fn.get("name"), "用户拒绝执行该工具。"
        try:
            tools_layer.trace_event("approval", {"name": fn.get("name"),
                                                 "approved": True})
        except Exception:
            pass
    # 开始事件：回调开启时由 on_tool_start 发（约束"删除节点内零散手动
    # 调用"）；关闭时保持节点内手动发出（对齐 LangGraph ToolNode 的
    # on_tool_start 语义，原逻辑不变）
    if cb_active is None:
        sse({"tool": {"id": tc.get("id"), "name": fn.get("name"),
                      "args": str(fn.get("arguments") or ""), "status": "running"}})
    # ---- 执行：XIAOFAN_BASETOOL=1 走 BaseTool.invoke；否则 MCP adapter
    #      工具直连 / 其余走 tools_layer（原路径不变） ----
    try:
        if base_tool is not None:
            # 【标准实现】官方 Runnable.invoke(input, config)——config
            # 第二参数透传 callbacks（LangSmith 同链路）
            try:
                args_obj = json.loads(args_json) if args_json.strip() else {}
            except Exception:
                args_obj = {}
            result = str(base_tool.invoke(
                args_obj, config={"callbacks": [cb] if cb else []}))
            result = result[:MAX_CHARS]
        elif fn.get("name") in _MCP_LC_BY_NAME:
            result = _invoke_mcp_lc_tool(fn.get("name"), fn.get("arguments") or "")
        else:
            result = tools_layer.run_tool(tc, perm)
    except Exception as e:      # 错误回填：不中断循环，让模型自行纠正
        result = f"工具执行失败：{e}"
    if cb_active is None:
        sse({"tool": {"id": tc.get("id"), "name": fn.get("name"),
                      "status": "done", "preview": str(result)[:400]}})
        # artifact 检测（节点内旧路径）；回调开启时由 on_tool_end 采集
        # （sse_callbacks.py），此处跳过防重复
        try:
            import sse_schema
            art = sse_schema.detect_artifact(
                fn.get("name") or "", str(fn.get("arguments") or ""),
                str(result))
            if art is not None:
                sse({"artifact": art.model_dump(by_alias=True)})
        except Exception:
            pass    # artifact 是纯附加事件，任何异常不影响工具循环
    try:
        brief = str(fn.get("arguments") or "")[:80]
        print(f"[工具] {fn.get('name')}({brief}) 耗时 {time.time() - t0:.1f}s", flush=True)
        tools_layer.trace_event("tool", {
            "name": fn.get("name"), "args": brief,
            "elapsed": round(time.time() - t0, 1),
            "ok": not str(result).startswith(("工具执行失败", "被拒绝"))})
    except Exception:
        pass
    return tc, fn.get("name"), result


def _skill_approval_map(tool_names) -> dict:
    """【此处为适配层，上游无标准】技能粒度审批判定表（第五阶段整改 R1 接入）。

    读取 skill_loader.load_manifests()（第一阶段产物：内置 + MCP 工具统一
    manifest，need_approval/risk_level 字段本身无上游标准，权威定义在
    skills_manifest.py），返回 {工具调用名: 是否需审批}。
    只读、无副作用；加载失败返回空表（=全部放行，与 MCP 加载的降级策略
    一致：绝不因技能模块拖垮主对话）。
    """
    try:
        import skill_loader
        by_name = {m.name: m for m in skill_loader.load_manifests()}
        return {n: bool(by_name[n].need_approval)
                for n in tool_names if n in by_name}
    except Exception as e:
        print(f"[HITL] 技能清单读取失败，本轮全部放行：{e}", flush=True)
        return {}


# ----------------------------------------------------------------------
# State 定义
# ----------------------------------------------------------------------
class ChatState(TypedDict, total=False):
    messages: list          # OpenAI dict 格式消息列表（人设已注入）
    rounds: int             # 已进行的调模型轮数
    final_text: str         # 最终回答
    pending_tools: list     # 本轮待执行 tool_calls（AIMessage 上的）
    utext: str              # 最近一条用户输入（记忆抽取用）
    streamed: bool          # token 是否已实时流出（True 则 finalize 不再补切片）
    # 【此处为适配层，上游无标准】tool_call_id -> 工具结果字符串。
    # LangGraph 官方语义：interrupt 恢复后节点从头部重放（types.py L928 官方
    # docstring："The graph resumes from the start of the node, re-executing
    # all logic"）——官方要求副作用幂等或先查缓存再执行；本字段即官方重放
    # 语义的配套缓存：随 state 一起进 checkpointer（interrupt 挂起恢复后
    # 依然生效），节点重放时命中即跳过执行，防工具重复跑。
    executed_results: dict
    # ---- 第六阶段整改（节点拆分拓扑，XIAOFAN_HITL_SPLIT=1 启用）----
    # 【此处为适配层，上游无标准】两个字段为本项目审批簿记约定：
    # pending_approvals: {approval_id: {tool_call_id,name,args}} 待审批清单
    # approved_ids:      {approval_id: bool} 审批结论（True 放行/False 拒绝）
    # 均随 state 进 checkpointer，interrupt 恢复后依然生效；
    # 老会话（无这两个键）经 total=False TypedDict 天然兼容。
    pending_approvals: dict
    approved_ids: dict


# ----------------------------------------------------------------------
# 图构建
# ----------------------------------------------------------------------
def build_graph(cfg=None):
    """编译 StateGraph（第三阶段起图结构固定、可预编译复用）。

    节点运行时参数（sse/perm/模型配置/_stop/ping 等）不再走本函数闭包，
    统一经 invoke(config={"configurable": cfg}) 由框架注入节点第二参数
    （【标准实现】LangGraph 官方 RunnableConfig 注入机制，见模块头说明）。
    cfg 参数保留仅为兼容旧调用签名（server.py 异常兜底路径无直接调用）。
    """

    # ---------------- 节点：prepare ----------------
    def prepare(state: ChatState, config: RunnableConfig = None) -> dict:
        """长期记忆注入 + 强制预搜索（DeepSeek/数据注入同思路）。

        【标准实现】config 由 LangGraph 框架注入；节点内用
        config["configurable"]（请求级参数通道）遮蔽闭包，函数体逻辑与
        改造前逐行一致。"""
        cfg = dict((config or {}).get("configurable") or {})
        perm = cfg.get("perm") or {}
        msgs = list(state["messages"])
        utext = next((m.get("content") for m in reversed(msgs)
                      if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        try:
            tools_layer.trace_event("user", {"q": str(utext)[:120]})
        except Exception:
            pass
        # mem0 式记忆注入：检索相关历史事实（后台异步抽取写入，这里只读）
        # 第九阶段：XIAOFAN_MEMORY_USER_ISOLATE=1（默认）按 user_id 隔离记忆，
        # user_id 取 configurable 顶层（user_id/userId），前端未接入时可用
        # perm.userId 透传；全部缺失/非法 → default（存量全局记忆）。
        try:
            _uid = (cfg.get("user_id") or cfg.get("userId")
                    or (cfg.get("perm") or {}).get("userId"))
            mem_facts = tools_layer.retrieve_memory(utext, user_id=_uid)
            if mem_facts:
                msgs.append({"role": "system", "content":
                    "【长期记忆·关于用户的已知事实】来自过去对话的自动记忆，相关时自然使用，"
                    "与本次问题无关时忽略，不要主动逐条复述：\n- " + "\n- ".join(mem_facts)})
        except Exception:
            pass
        # 强制预搜索：事实/时效类问题先搜后答，结果注入上下文
        try:
            if utext and re.search(r"(最新|近日|热点|新闻|多少钱|价格|哪一年|哪年|是谁|搜一?下|查一?下)", utext):
                q = re.sub(r"^(你知道|请问|帮我|麻烦|给我|帮我查?一?下|查一下|搜一下|告诉我|你知道.*吗)+",
                           "", utext.strip())
                q = re.sub(r"(吗|呢|吧|呀|啊|么样|怎么样|咋样|？|\?)+$", "", q).strip() or utext.strip()
                q = q[:40]
                print(f"[预搜索] 改写后关键词：{q}", flush=True)
                pres = tools_layer.web_search(q, key=perm.get("searchKey") or "")
                msgs.append({"role": "system", "content":
                    "以下是系统自动预取的搜索结果（JSON 数组，每项含 title/url/snippet，按数组顺序编号 1/2/3…）。回答规则：\n"
                    "1) 必须基于这些内容回答，不许使用搜索结果之外的\"记忆\"；\n"
                    "2) 引用到某条结果时，在句子后面标注编号，如 [1]、[2]，并附该条 url；\n"
                    "3) 回答最后单独一行列出用到的来源：[1] 标题 - 链接；\n"
                    "4) 数组为空代表搜索失败，如实告知用户联网搜索暂时不可用；\n"
                    "5) 不要重复调用 web_search。\n搜索结果：\n" + str(pres)[:4000]})
        except Exception:
            pass
        # ---- 改造项 3：官方 trim_messages 裁剪（XIAOFAN_TRIM_OFFICIAL=1）----
        # mem0 记忆注入逻辑保持不变（上方代码未动）；开关开启时在送入
        # call_model 之前于 prepare 末尾裁剪；关闭时走原 call_model 内
        # trim_history 手写路径（灰度隔离）
        if os.environ.get("XIAOFAN_TRIM_OFFICIAL", "0") == "1":
            msgs = _official_trim(msgs)
        return {"messages": msgs, "rounds": 0, "final_text": "", "utext": utext}

    # ---------------- 节点：call_model（token 级流式） ----------------
    def call_model(state: ChatState, config: RunnableConfig = None) -> dict:
        """流式调一次模型：token 到一个转发一个（打字机效果）；
        带心跳、限流重试、reasoning 转发、恢复层、工具调用判定。
        【标准实现】请求级参数经 RunnableConfig 注入（见 prepare 注释）。"""
        cfg = dict((config or {}).get("configurable") or {})
        sse = cfg.get("sse")
        # ---- 改造项 1：原生重试开关（XIAOFAN_RETRY_NATIVE=1）----
        # 开启时手写退避重试分支跳过（异常直接抛出，由 ChatOpenAI max_retries
        # 的 SDK 内部重试承担，且只对限流/5xx/连接异常生效）；_stop 短路逻辑
        # 与 held 恢复层缓冲完全不动
        native_retry = os.environ.get("XIAOFAN_RETRY_NATIVE", "0") == "1"
        # ---- 改造项 3：官方裁剪开启时，prepare 已裁剪，跳过手写 trim_history ----
        official_trim = os.environ.get("XIAOFAN_TRIM_OFFICIAL", "0") == "1"
        rounds = state.get("rounds", 0)
        msgs = list(state["messages"])
        # 客户端已断开（前端点了停止）：不再发起新一轮上游请求，直接收尾退出
        if (cfg.get("_stop") or {}).get("on"):
            print("[断开] 客户端已停止，跳过本轮模型调用", flush=True)
            return {"messages": msgs, "rounds": rounds,
                    "final_text": "", "pending_tools": [], "streamed": True}
        # 轮数上限：不再带工具调模型，直接进入 finalize 的超轮收尾
        if rounds >= MAX_ROUNDS:
            return {"messages": msgs, "rounds": rounds,
                    "final_text": "", "pending_tools": []}
        llm = _make_llm(cfg)

        def _beat_flag():
            beat = {"on": True}
            def _heartbeat():
                start = time.time()
                while beat["on"]:
                    if time.time() - start >= 6:
                        sse({"thinking": {"elapsed": round(time.time() - start)}})
                    time.sleep(2)
            t = threading.Thread(target=_heartbeat, daemon=True)
            t.start()
            return beat

        # 恢复层保护缓冲：正文“疑似工具调用 JSON”时先扣住不转发，确认不是再放行。
        # 判定收窄为工具调用签名（```json{ / {"name"… 等），正常代码块与正文立即放行，
        # 保住打字机效果（对齐 Qwen-Agent：结构化 tool_calls 为主，正文解析仅兜底）。
        held = {"buf": "", "locked": False}

        def _held_maybe_tooljson(buf: str) -> bool:
            """held 缓冲是否仍“可能是工具调用 JSON”。True=继续扣住，False=立即放行。"""
            s = buf.lstrip()
            if s.startswith("```"):
                s = s[3:].lstrip()
                if s.startswith("json"):
                    s = s[4:].lstrip()
                elif "json".startswith(s):      # "j"/"js"/"jso" 仍可能是 ```json
                    return True
                elif not s.startswith("{"):
                    return False                # ```python / ```js 等正常代码块
            if not s:
                return True
            if not s.startswith("{"):
                return False
            rest = s[1:].lstrip()
            if not rest:
                return True
            if not rest.startswith('"'):
                return False
            key = rest[1:]
            return any(k.startswith(key) or key.startswith(k)
                       for k in ("name", "tool", "function", "arguments"))

        def _flush(force=False):
            if force or held["locked"] or not _held_maybe_tooljson(held["buf"]):
                held["locked"] = True
                if held["buf"]:
                    sse({"choices": [{"delta": {"content": held["buf"]}}]})
                    held["buf"] = ""

        assembled = None
        for attempt in range(3):     # 0,1,2 → 最多 2 次重试
            beat = _beat_flag()
            t0 = time.time()
            try:
                print(f"[第{rounds + 1}轮] 流式请求模型中（LangGraph）…", flush=True)
                # 改造项 3：官方裁剪开启时 prepare 已裁剪，不再过手写 trim_history
                stream_msgs = msgs if official_trim else trim_history(msgs)
                for chunk in llm.stream(stream_msgs):
                    # 客户端已断开（前端点了停止）：立刻停止拉取上游，不再白跑完
                    if (cfg.get("_stop") or {}).get("on"):
                        print("[断开] 客户端已停止，中断本轮生成", flush=True)
                        _flush(force=True)
                        return {"messages": msgs, "rounds": rounds,
                                "final_text": "", "pending_tools": [], "streamed": True}
                    # thinking 文字实时转发（glm/deepseek 推理模型）
                    try:
                        rc = (chunk.additional_kwargs or {}).get("reasoning_content") or ""
                    except Exception:
                        rc = ""
                    if rc and rc.strip():
                        sse({"choices": [{"delta": {"reasoning_content": rc}}]})
                    # 正文 token 实时转发（打字机）
                    c = chunk.content
                    if isinstance(c, list):     # 多模态块只取文本
                        c = "".join(p.get("text", "") for p in c if isinstance(p, dict))
                    if c:
                        held["buf"] += c
                        _flush()
                    assembled = chunk if assembled is None else assembled + chunk
                print(f"[第{rounds + 1}轮] 模型响应耗时 {time.time() - t0:.1f}s", flush=True)
                break
            except urllib.error.HTTPError as e:
                if e.code in (429, 500, 502, 503, 504) and attempt < 2 and not native_retry:
                    # 旧手写退避路径（XIAOFAN_RETRY_NATIVE=0 时保留）
                    wait = (2 ** attempt) * 3
                    sse({"choices": [{"delta": {"content":
                        f"（接口限流/波动，{wait}s 后自动重试 {attempt + 1}/2…）"}}]})
                    time.sleep(wait)
                    assembled = None
                    continue
                # 原生重试开启：SDK 已按官方策略（限流/5xx/连接异常）重试过，
                # 这里直接抛出，不内部静默吞掉（约束 1）——由 server 兜底经
                # choices 错误文案呈现，与旧行为一致
                raise
            finally:
                beat["on"] = False

        if assembled is None:
            raise RuntimeError("模型无响应")

        # thinking 文字兜底（非流式场景）
        rc = ""
        try:
            rc = (assembled.additional_kwargs or {}).get("reasoning_content") or ""
        except Exception:
            pass

        try:
            tools_layer.trace_event("llm", {"round": rounds + 1,
                                            "elapsed": round(time.time() - t0, 1),
                                            "tool_calls": len(assembled.tool_calls or [])})
        except Exception:
            pass

        oai = convert_to_openai_messages([assembled])[0]

        # ---- 无 tool_calls：先过恢复层，再判定是否最终回答 ----
        if not (assembled.tool_calls or []):
            final_text = oai.get("content") or ""
            if not str(final_text).strip() and rc:
                final_text = rc
            # 恢复层：模型把工具参数写成正文 → 框架层补执行并回灌
            try:
                from server import _recover_tool_call   # 复用主服务里的恢复层实现
                rec = _recover_tool_call(final_text,
                                         {t["function"]["name"] for t in tools_layer.TOOL_DEFS})
            except Exception:
                rec = None
            if rec:
                held["buf"] = ""   # 确认是工具 JSON：丢弃原文，绝不让前端看到裸 JSON
                rname, rargs, rclean = rec
                tc = {"id": "rec-%d" % int(time.time() * 1000), "type": "function",
                      "function": {"name": rname, "arguments": json.dumps(rargs, ensure_ascii=False)}}
                print(f"[恢复层] 模型漏发 tool_call，框架补执行：{rname}({json.dumps(rargs)[:80]})", flush=True)
                # 交给 exec_tools 执行（事件由 _run_one 统一发 running/done），执行后
                # 自动回到 call_model，让模型基于工具结果继续作答（对齐 Qwen-Agent 循环）。
                return {"messages": msgs + [
                            {"role": "assistant", "content": str(rclean).strip(), "tool_calls": [tc]},
                        ],
                        "rounds": rounds + 1, "final_text": "", "pending_tools": [tc]}
            # 正常最终回答：先放行被扣住的缓冲（确认不是工具 JSON），token 已实时流出
            _flush(force=True)
            return {"messages": msgs + [oai], "rounds": rounds + 1,
                    "final_text": str(final_text), "pending_tools": [], "streamed": True}

        # ---- 有 tool_calls：正文已实时流出，暂存工具调用交给 exec_tools ----
        _flush(force=True)   # 工具调用前的序言文字照常放行
        return {"messages": msgs + [oai], "rounds": rounds + 1,
                "pending_tools": oai.get("tool_calls") or [], "streamed": True}

    # ---------------- 条件路由 ----------------
    # 第六阶段：拆分拓扑开关在编译期读取（图结构属编译产物，切换需重启进程）
    split_topology = os.environ.get("XIAOFAN_HITL_SPLIT", "0") == "1"

    def route(state: ChatState, config: RunnableConfig = None) -> str:
        """【标准实现】条件边函数同样支持 RunnableConfig 第二参数
        （LangGraph 官方签名约定）；本路由只读 state，不取运行时参数。"""
        if state.get("pending_tools"):
            # 拆分拓扑 → review_tool_calls（审批策略判定）；legacy → exec_tools
            return "review_tool_calls" if split_topology else "exec_tools"
        if str(state.get("final_text") or "").strip():
            return "finalize"
        # 理论到不了这里（要么有工具要么有文本），兜底收尾
        return "finalize"

    # ---------------- 拆分拓扑专用节点（XIAOFAN_HITL_SPLIT=1）----------------
    # 【标准实现】节点拆分对齐 LangGraph 官方 human-in-the-loop 参考架构
    # （docs: human-in-the-loop —— 审批决策与工具执行分离为独立节点；
    # interrupt 官方语义：恢复时仅重跑 interrupt 所在节点，types.py L928）。
    # 核心收益：resume 只重放 human_approval，review_tool_calls 不再重跑，
    # approval_request 天然只发一次（老拓扑需要 executed_results 短路缓解）。
    # 【此处为适配层，上游无标准】approval_policy 取值（auto/require_approval）、
    # pending_approvals/approved_ids 簿记结构为本项目约定。

    def review_tool_calls(state: ChatState, config: RunnableConfig = None) -> dict:
        """审批策略判定：遍历 tool_call，生成 approval_id，写审批簿记。
        approval_request SSE 只在本节点发（每次进入只执行一次：本节点不含
        interrupt，resume 不会重放它）。"""
        cfg = dict((config or {}).get("configurable") or {})
        sse = cfg.get("sse")
        tool_calls = state.get("pending_tools") or []
        policy = str(cfg.get("approval_policy") or "").strip().lower()
        approved = dict(state.get("approved_ids") or {})
        pending = dict(state.get("pending_approvals") or {})
        # 策略解析：approval_policy 显式配置优先（约束 4）；
        # 未配置时回落 manifest 粒度（XIAOFAN_HITL=1 同款语义）
        if policy == "auto":
            need_map = {}
        elif policy == "require_approval":
            need_map = None
        else:
            need_map = _skill_approval_map(
                [(tc.get("function") or {}).get("name") for tc in tool_calls])
        for tc in tool_calls:
            fn0 = tc.get("function") or {}
            tname0 = fn0.get("name")
            tid0 = str(tc.get("id") or "")
            aid = "apr-%s" % (tid0 or ("t%d" % int(time.time() * 1000)))
            if policy == "auto":
                need = False
            elif policy == "require_approval":
                need = True
            else:
                need = bool(need_map.get(tname0))
            if need:
                # 只在首次见到该审批时发事件（幂等：重入已登记的跳过）
                if aid not in pending and aid not in approved:
                    sse({"approval_request": {"id": aid, "name": tname0,
                                              "args": str(fn0.get("arguments") or "")}})
                    pending[aid] = {"tool_call_id": tid0, "name": tname0,
                                    "args": str(fn0.get("arguments") or "")}
            else:
                approved.setdefault(aid, True)   # auto 放行
        return {"approved_ids": approved, "pending_approvals": pending}

    def route_review(state: ChatState, config: RunnableConfig = None) -> str:
        """有待审批 → human_approval（interrupt）；全部 auto 放行 → run_tool。"""
        if state.get("pending_approvals"):
            return "human_approval"
        return "run_tool"

    def human_approval(state: ChatState, config: RunnableConfig = None) -> dict:
        """【标准实现】纯 interrupt 节点：不产审批、不执行工具。
        resume 恢复 → 官方语义只重放本节点（types.py L928）→
        review_tool_calls 不重跑 → approval_request 不重复推送（核心收益）。
        同节点多个 interrupt 按调用顺序与 resume 值配对（types.py L930-933）：
        顺序 for 循环逐个挂起，run_chat 的恢复循环逐个 Command(resume=)。"""
        pending = dict(state.get("pending_approvals") or {})
        approved = dict(state.get("approved_ids") or {})
        for aid, meta in pending.items():
            if aid in approved:
                continue    # 重放：前序已答复的不再 interrupt
            approved[aid] = bool(interrupt(
                {"approval_id": aid, "tool": meta.get("name"),
                 "args": str(meta.get("args") or "")[:2000]},
                response_schema=bool))   # 官方签名：types.py L906
        return {"approved_ids": approved, "pending_approvals": {}}

    def run_tool(state: ChatState, config: RunnableConfig = None) -> dict:
        """承接审批通过/放行的 tool_call 执行（原 exec_tools 的工具执行与
        缓存判断迁移至此；审批相关代码全部移出）。"""
        cfg = dict((config or {}).get("configurable") or {})
        perm = cfg.get("perm") or {}
        tool_calls = state.get("pending_tools") or []
        executed_results = dict(state.get("executed_results") or {})
        if len(executed_results) > 100:
            executed_results = dict(list(executed_results.items())[-100:])
        approved_ids = dict(state.get("approved_ids") or {})
        msgs = list(state["messages"])
        # 拒绝案转结果：审批结论 False 的工具不执行，回灌拒绝文案（与 legacy
        # denied 行为一致：模型可据此向用户解释）
        for tc in tool_calls:
            fn0 = tc.get("function") or {}
            tid0 = str(tc.get("id") or "")
            aid = "apr-%s" % (tid0 or "")
            if approved_ids.get(aid) is False and tid0 not in executed_results:
                executed_results[tid0] = "用户拒绝执行该工具。"
                if callable(cfg.get("sse")):
                    cfg["sse"]({"tool": {"id": tc.get("id"), "name": fn0.get("name"),
                                         "args": str(fn0.get("arguments") or ""),
                                         "status": "denied"}})
        # 并发执行（与 legacy 相同的线程池 + 保序逻辑）
        ping_on = {"v": True}
        def _pinger():
            while ping_on["v"]:
                time.sleep(15)
                if not ping_on["v"]:
                    break
                try:
                    ping = cfg.get("ping")
                    if callable(ping):
                        ping()
                except Exception:
                    pass
        threading.Thread(target=_pinger, daemon=True).start()
        def _run_one(tc):
            # 拆分拓扑：审批已在上游节点完成 → 跳过 legacy Event 桥
            return _execute_tool_call(tc, cfg, perm, executed_results,
                                      skip_legacy_approval=True)
        if len(tool_calls) > 1:
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(4, len(tool_calls))) as ex:
                futures = [ex.submit(_run_one, tc) for tc in tool_calls]
                pairs = [f.result() for f in concurrent.futures.as_completed(futures)]
            order = {id(tc): i for i, tc in enumerate(tool_calls)}
            pairs.sort(key=lambda p: order[id(p[0])])
        elif tool_calls:
            pairs = [_run_one(tool_calls[0])]
        else:
            pairs = []
        ping_on["v"] = False
        for tc, name, result in pairs:
            msgs.append({"role": "tool", "tool_call_id": tc.get("id"),
                         "content": str(result)[:MAX_CHARS]})
        return {"messages": msgs, "pending_tools": [],
                "executed_results": executed_results,
                "approved_ids": approved_ids, "pending_approvals": {}}

    def route_run_tool(state: ChatState, config: RunnableConfig = None) -> str:
        """执行完 → 回 call_model（官方 ReAct 循环语义：工具结果回灌后由模型
        决定继续调工具或给出最终回答；call_model 内的 rounds 守卫会在超轮时
        不再调模型、路由到 finalize 超轮收尾）。
        注：run_tool 自身清空 pending_tools，若按"还有 pending 才回
        call_model"的字面条件会永远 finalize（模型失去作答机会）——已实测
        发现并修正为无条件回 call_model。"""
        return "call_model"

    # ---------------- 节点：exec_tools ----------------
    def exec_tools(state: ChatState, config: RunnableConfig = None) -> dict:
        """并发执行本轮全部 tool_calls（线程池），结果按原顺序回灌。
        【标准实现】请求级参数（sse/perm/approveTools/ping/_stop）经
        RunnableConfig 注入；cfg 遮蔽后函数体与改造前逐行一致。"""
        cfg = dict((config or {}).get("configurable") or {})
        sse = cfg.get("sse")
        perm = cfg.get("perm") or {}
        tool_calls = state["pending_tools"]
        # ---- executed_results 缓存（第五阶段整改 R1 接入）----
        # 【此处为适配层，上游无标准】缓存结构（tool_call_id -> 结果串）为本项目
        # 定义；"节点重放时先查缓存"对应 LangGraph 官方重放语义要求的幂等处理
        # （types.py L928："resumes from the start of the node, re-executing
        # all logic"）。随 state 进 checkpointer，挂起恢复后依然生效。
        # 上限 100 条（超出裁剪最旧）：防止长会话缓存无限增长（自定约定）。
        executed_results = dict(state.get("executed_results") or {})
        if len(executed_results) > 100:
            executed_results = dict(list(executed_results.items())[-100:])

        # ---- Phase A：审批循环（第五阶段整改，interrupt HITL）----
        # 【标准实现】LangGraph 官方 dynamic breakpoints：interrupt() 在节点
        # 内挂起、经 Command(resume=) 恢复后节点从头部重放、interrupt 按
        # 调用顺序匹配恢复值（types.py L906-1012 / L930-933 官方 docstring）。
        # 官方约束：interrupt 必须在节点主执行上下文调用（进线程池会丢失
        # 运行时上下文），所以审批循环在主线程串行执行；且挂起前不执行任何
        # 工具（副作用放到 Phase B），保证重放无重复副作用——这是官方
        # human-in-the-loop 文档的推荐布局（副作用置于 interrupt 决策之后）。
        #
        # 灰度开关 XIAOFAN_HITL：默认 0 = 完全沿用旧全局 approveTools 逻辑
        # （见 _run_one 内原 Event 桥代码，一字未动）；=1 才走本技能粒度审批。
        # 【此处为适配层，上游无标准】灰度开关与审批消息结构
        # （{"approval_request": {id,name,args}}）沿用阶段 1 之前的既有 SSE
        # 契约，前端零改动。
        hitl_on = os.environ.get("XIAOFAN_HITL", "0") == "1"
        if hitl_on:
            need_map = _skill_approval_map(
                [(tc.get("function") or {}).get("name") for tc in tool_calls])
            for tc in tool_calls:
                fn0 = tc.get("function") or {}
                tname0 = fn0.get("name")
                tid0 = str(tc.get("id") or "")
                # 重放恢复：已定案的（拒绝入缓存/已执行）不再走审批
                if tid0 in executed_results:
                    continue
                if not need_map.get(tname0):
                    continue    # 无需审批的工具直接放行（约束：不误伤）
                aid = "apr-%s" % (tid0 or str(int(time.time() * 1000)))
                sse({"approval_request": {"id": aid, "name": tname0,
                                          "args": str(fn0.get("arguments") or "")}})
                approved = interrupt(
                    {"approval_id": aid, "tool": tname0,
                     "args": str(fn0.get("arguments") or "")[:2000]},
                    response_schema=bool)   # 官方签名：types.py L906
                if not approved:
                    # 拒绝也入缓存：重放时不再重复拒绝事件/不再请求审批
                    executed_results[tid0] = "用户拒绝执行该工具。"
                    sse({"tool": {"id": tc.get("id"), "name": tname0,
                                  "args": str(fn0.get("arguments") or ""),
                                  "status": "denied"}})
                    try:
                        tools_layer.trace_event("approval", {"name": tname0,
                                                             "approved": False})
                    except Exception:
                        pass
                else:
                    try:
                        tools_layer.trace_event("approval", {"name": tname0,
                                                             "approved": True})
                    except Exception:
                        pass
        msgs = list(state["messages"])
        # 工具执行期间可能几十秒没有任何 data 事件 → 定期发 SSE 注释心跳保活
        # （防代理网关/手机 WebView 判定空闲断流；注释行前端解析器直接跳过）
        ping_on = {"v": True}

        def _pinger():
            while ping_on["v"]:
                time.sleep(15)
                if not ping_on["v"]:
                    break
                try:
                    ping = cfg.get("ping")
                    if callable(ping):
                        ping()
                except Exception:
                    pass

        ping_thread = threading.Thread(target=_pinger, daemon=True)
        ping_thread.start()

        def _run_one(tc):
            # 第六阶段整改：执行体提取为模块级 _execute_tool_call（与拆分拓扑
            # 的 run_tool 节点共用）；本闭包只保留 legacy 审批前置逻辑
            #（XIAOFAN_HITL=1 的 Phase A 在上方主线程，Event 桥在 helper 内
            # 由 skip_legacy_approval=False 门控，行为与改造前一致）
            return _execute_tool_call(tc, cfg, perm, executed_results,
                                      skip_legacy_approval=hitl_on)

        if len(tool_calls) > 1:
            with concurrent.futures.ThreadPoolExecutor(
                    max_workers=min(4, len(tool_calls))) as ex:
                futures = [ex.submit(_run_one, tc) for tc in tool_calls]
                pairs = [f.result() for f in concurrent.futures.as_completed(futures)]
            order = {id(tc): i for i, tc in enumerate(tool_calls)}
            pairs.sort(key=lambda p: order[id(p[0])])
        else:
            pairs = [_run_one(tool_calls[0])]
        ping_on["v"] = False   # 工具全部执行完，停掉心跳线程

        # 工具事件已由 _run_one 在执行前后发出（对齐 LangGraph ToolNode 的
        # on_tool_start 语义），这里只回灌结果，避免重复/滞后事件
        for tc, name, result in pairs:
            msgs.append({"role": "tool", "tool_call_id": tc.get("id"),
                         "content": str(result)[:MAX_CHARS]})
        # executed_results 随 state 返回 → 经 checkpointer 持久化，
        # interrupt 挂起恢复后的节点重放仍可命中缓存
        return {"messages": msgs, "pending_tools": [], "executed_results": executed_results}

    # ---------------- 节点：finalize ----------------
    def finalize(state: ChatState, config: RunnableConfig = None) -> dict:
        """最终回答切片流式吐给前端 + 超轮收尾 + 异步记忆抽取。
        【标准实现】请求级参数经 RunnableConfig 注入（见 prepare 注释）。"""
        cfg = dict((config or {}).get("configurable") or {})
        sse = cfg.get("sse")
        final_text = str(state.get("final_text") or "")
        msgs = list(state["messages"])
        rounds = state.get("rounds", 0)

        # 超轮收尾：让模型基于已有信息直接总结（smolagents provide_final_answer 同思路）
        if not final_text.strip() and rounds >= MAX_ROUNDS:
            msgs.append({"role": "user", "content":
                "工具调用轮数已达上限，不能再调用任何工具。请立即基于上面已经拿到的信息给出你能给出的最佳回答；"
                "如果关键信息确实缺失，明确指出缺什么、让用户补充。"})
            try:
                ai = _make_llm(cfg).invoke(trim_history(msgs))
                oai = convert_to_openai_messages([ai])[0]
                final_text = oai.get("content") or final_text or "（工具调用轮数达到上限，请补充信息后重试）"
            except Exception:
                final_text = final_text or "（工具调用轮数达到上限，请补充信息后重试）"

        # token 已由 call_model 实时流出时不再重复切片；只有恢复层清洗文字、
        # 超轮收尾总结这类"事后才知道的文本"才在这里补流
        if not state.get("streamed"):
            for i in range(0, len(final_text), 24):
                sse({"choices": [{"delta": {"content": final_text[i:i + 24]}}]})
        # Follow-up 追问建议：可选开启，用同一模型（不带工具、temperature 0.8）
        # 生成 3 条追问；解析失败静默跳过，绝不影响主回答。
        if cfg.get("followups") and final_text.strip():
            _gen_followups(cfg, final_text)
        try:
            tools_layer.trace_event("final", {"rounds": len(msgs), "answer_len": len(final_text)})
        except Exception:
            pass
        # mem0 式记忆抽取：答案完整后后台异步跑，不阻塞响应
        try:
            utext = state.get("utext") or ""
            if utext and len(utext) >= 6 and len(final_text) >= 10 \
                    and not re.match(r"^(你好|您好|hi|hello|嗨|哈喽|在吗|谢谢|再见|晚安|早安)[\s！!～~。.]*$",
                                     utext.strip()):
                _extract_memory_async(cfg, utext, final_text)
        except Exception:
            pass
        return {"final_text": final_text}

    # ---------------- 组图（第六阶段：双拓扑按编译期开关二选一） ----------------
    g = StateGraph(ChatState)
    g.add_node("prepare", prepare)
    g.add_node("call_model", call_model)
    g.add_node("finalize", finalize)
    g.add_edge(START, "prepare")
    g.add_edge("prepare", "call_model")
    if split_topology:
        # 新拓扑：START → prepare → call_model → review_tool_calls
        #         → (human_approval)? → run_tool → (call_model | finalize) → END
        g.add_node("review_tool_calls", review_tool_calls)
        g.add_node("human_approval", human_approval)
        g.add_node("run_tool", run_tool)
        g.add_conditional_edges("call_model", route,
                                {"review_tool_calls": "review_tool_calls",
                                 "finalize": "finalize"})
        g.add_conditional_edges("review_tool_calls", route_review,
                                {"human_approval": "human_approval",
                                 "run_tool": "run_tool"})
        g.add_edge("human_approval", "run_tool")
        g.add_conditional_edges("run_tool", route_run_tool,
                                {"call_model": "call_model", "finalize": "finalize"})
    else:
        # 老拓扑（默认，一键回滚）：call_model ⇄ exec_tools → finalize
        g.add_node("exec_tools", exec_tools)
        g.add_conditional_edges("call_model", route,
                                {"exec_tools": "exec_tools", "finalize": "finalize"})
        g.add_edge("exec_tools", "call_model")
    g.add_edge("finalize", END)
    # Checkpointer：按 thread_id 保存每步状态快照，支持断点恢复/时间旅行。
    # 实例经模块级 _CHECKPOINTER 注入：XIAOFAN_CHECKPOINTER=memory（默认，
    # BoundedMemorySaver）/ redis / postgres，见文件尾工厂函数说明。
    return g.compile(checkpointer=_CHECKPOINTER)


# 进程内共享的检查点器（开发版）。持久化版经环境变量 XIAOFAN_CHECKPOINTER 切换：
#   XIAOFAN_CHECKPOINTER=memory    （默认）BoundedMemorySaver，行为与历史版本完全一致
#   XIAOFAN_CHECKPOINTER=redis     官方 RedisSaver（pip install langgraph-checkpoint-redis）
#   XIAOFAN_CHECKPOINTER=postgres  官方 PostgresSaver（pip install langgraph-checkpoint-postgres）
# 配套变量：REDIS_URL / REDIS_KEY_PREFIX、POSTGRES_DSN / POSTGRES_TABLE_NAME（见下）
# 依赖缺失、连接失败、setup() 失败一律自动降级回 BoundedMemorySaver，绝不炸服务。
from langgraph.checkpoint.memory import MemorySaver


class BoundedMemorySaver(MemorySaver):
    """带 thread 数量上限的 MemorySaver：LRU 淘汰最久未写入的会话。

    背景：MemorySaver 的 storage/writes/blobs 是三个只增不减的容器
    （见 langgraph/checkpoint/memory/__init__.py），长驻 8765 服务每聊一次
    就多一份完整快照，内存会一直涨。官方提供了 delete_thread(thread_id)
    一次性清理 storage/writes/blobs 三处（同文件 L514-530），这里在每次
    put 后按 LRU 调它释放，语义与 RedisSaver/PostgresSaver 的过期淘汰一致。
    """

    def __init__(self, max_threads: int = 50):
        super().__init__()
        self._max_threads = max(1, int(max_threads))
        self._touched: dict = {}      # thread_id -> 最近写入时间
        self._evict_lock = threading.Lock()

    def _touch_and_evict(self, thread_id: str) -> None:
        with self._evict_lock:
            self._touched[thread_id] = time.time()
            if len(self._touched) <= self._max_threads:
                return
            stale = sorted(self._touched.items(), key=lambda kv: kv[1])
            for tid, _ in stale[:len(self._touched) - self._max_threads]:
                self._touched.pop(tid, None)
                try:
                    self.delete_thread(tid)
                except Exception:
                    pass

    def put(self, config, checkpoint, metadata, new_versions):
        try:
            tid = config["configurable"]["thread_id"]
            self._touch_and_evict(str(tid))
        except Exception:
            pass
        return super().put(config, checkpoint, metadata, new_versions)

    def put_writes(self, config, writes, task_id, task_path=""):
        """【标准实现】对齐 LangGraph BaseCheckpointSaver.put_writes 官方签名
        （langgraph/checkpoint/base/__init__.py：
        put_writes(config, writes, task_id, task_path="") -> None；
        本机 langgraph 1.2.24 实证），委托 super()（MemorySaver 官方实现）
        完成实际写入，本方法只补淘汰计数。

        背景（第三阶段整改 R5 遗留项）：interrupt/挂起恢复、待执行写入等
        场景 LangGraph 只调 put_writes 不调 put（见官方基类 docstring：
        "Store intermediate writes linked to a checkpoint"）；若只在 put 里
        touch/淘汰，这些线程的 LRU 时间戳不更新、也不会触发容量淘汰。

        【此处为适配层，上游无标准】LRU 淘汰策略本身（_touch_and_evict、
        max_threads=50、按写入时间戳淘汰最旧会话）是本项目为内存上限做的
        扩展，LangGraph 官方无对应标准；官方语义仅要求实现方自行管理容量
        （官方 Redis/Postgres Saver 用 TTL 过期，本项目进程内版用 LRU）。

        与 put 的既有处理一致：淘汰计数 fail-open，任何异常不阻断写入。
        """
        try:
            tid = config["configurable"]["thread_id"]
            self._touch_and_evict(str(tid))
        except Exception:
            pass
        return super().put_writes(config, writes, task_id, task_path)


# ----------------------------------------------------------------------
# Checkpointer 工厂（第七阶段整改：配置化持久化，XIAOFAN_CHECKPOINTER）
#
# 【标准实现】官方 saver 构造范式（官方文档/仓库实证，2026-11-30）：
# - RedisSaver.from_conn_string(redis_url, *, checkpoint_prefix=...) /
#   RedisSaver(redis_url, checkpoint_prefix=...)（构造签名：
#   redis-developer.github.io/langgraph-redis api/checkpoint_saver.html）
# - PostgresSaver.from_conn_string(dsn)（github.com/langchain-ai/langgraph
#   libs/checkpoint-postgres README 官方示例）
# - 首次使用必须调 .setup()（官方 README："call .setup() method ... to
#   create required tables"）——本项目用它兼任连通性探针：连接失败时
#   setup 抛异常 → 触发降级，满足约束 4。
# - 手建 psycopg 连接必须 autocommit=True + row_factory=dict_row
#   （官方 README 明确：缺前者 setup 建表不落盘，缺后者读取时 TypeError）。
#
# 【此处为适配层，上游无标准】降级策略（依赖缺失/连接失败 → BoundedMemorySaver
# + 日志提示）与进程级单例构造（不走 from_conn_string 的 with 上下文管理器，
# 因为服务进程需要长期持有连接，不能出 with 就 close）为本项目约定。
#
# 已查证的限制（禁止编造，如实标注）：官方 PostgresSaver 的表名固定为
# checkpoints / checkpoint_writes / checkpoint_blobs / checkpoint_migrations，
# 不提供自定义表名参数（官方构造函数无 table_name/prefix 形参，README 实证）。
# 因此 POSTGRES_TABLE_NAME 本阶段只读取并打印提示，不透传、不生效；
# 若未来官方提供该参数再接入。REDIS_KEY_PREFIX 可生效（对应官方
# checkpoint_prefix 形参）。
# ----------------------------------------------------------------------
def _build_checkpointer():
    """按 XIAOFAN_CHECKPOINTER 构造进程级单例 checkpointer。

    memory（默认）→ BoundedMemorySaver（原行为，LRU 50 会话）；
    redis/postgres → 官方 saver + setup()；任何失败（ImportError、缺 URL/DSN、
    连接异常、setup 失败）→ 自动降级 BoundedMemorySaver 并打日志（约束 2/4）。
    """
    kind = (os.environ.get("XIAOFAN_CHECKPOINTER") or "memory").strip().lower()
    if kind == "memory":
        return BoundedMemorySaver(max_threads=50)
    try:
        if kind == "redis":
            url = (os.environ.get("REDIS_URL") or "").strip()
            if not url:
                raise ValueError("XIAOFAN_CHECKPOINTER=redis 但未配置 REDIS_URL")
            from langgraph.checkpoint.redis import RedisSaver
            prefix = (os.environ.get("REDIS_KEY_PREFIX") or "").strip()
            # 官方构造形参 checkpoint_prefix（不传用官方默认 'checkpoint'）
            if prefix:
                saver = RedisSaver(url, checkpoint_prefix=prefix)
            else:
                saver = RedisSaver(url)
            saver.setup()   # 官方要求：建索引；兼作连通性探针（失败即降级）
            print(f"[Checkpointer] RedisSaver 已启用（prefix={prefix or 'checkpoint'}）",
                  flush=True)
            return saver
        if kind == "postgres":
            dsn = (os.environ.get("POSTGRES_DSN") or "").strip()
            if not dsn:
                raise ValueError("XIAOFAN_CHECKPOINTER=postgres 但未配置 POSTGRES_DSN")
            table_name = (os.environ.get("POSTGRES_TABLE_NAME") or "").strip()
            if table_name:
                print("[Checkpointer] 提示：官方 PostgresSaver 表名固定"
                      "（checkpoints/checkpoint_writes/checkpoint_blobs/"
                      "checkpoint_migrations），POSTGRES_TABLE_NAME 不生效"
                      f"（收到：{table_name}）", flush=True)
            import psycopg
            from psycopg.rows import dict_row
            from langgraph.checkpoint.postgres import PostgresSaver
            # 官方要求：autocommit=True（setup 建表落盘）+ dict_row（按列名访问）
            conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
            saver = PostgresSaver(conn)
            saver.setup()   # 官方要求：建表；兼作连通性探针（失败即降级）
            print("[Checkpointer] PostgresSaver 已启用", flush=True)
            return saver
        raise ValueError(f"未知 XIAOFAN_CHECKPOINTER 值：{kind}（可选 memory/redis/postgres）")
    except Exception as e:
        print(f"[Checkpointer] {kind} 初始化失败，自动降级为内存版"
              f"（BoundedMemorySaver）：{type(e).__name__}: {e}", flush=True)
        return BoundedMemorySaver(max_threads=50)


# 进程级单例：两条引擎（agent_graph 旧图 / agent_engine_official 经
# _get_checkpointer 复用本属性）共享同一实例；thread_id 沿用既有会话 id，
# 持久化 saver 下历史会话快照与挂起 interrupt 状态可跨进程重启恢复。
_CHECKPOINTER = _build_checkpointer()

# MCP 预加载（XIAOFAN_MCP_PRELOAD=1 默认开）：模块导入即后台预跑，
# 服务启动（server.py main）与两条引擎首次 import 本模块时都会触发。
_kick_mcp_preload()


def _official_trim(msgs):
    """【标准实现+适配层混合·改造项 3】官方 trim_messages 上下文裁剪。

    - 标准实现：langchain_core.messages.trim_messages（官方签名本机实证：
      messages/max_tokens/token_counter/strategy/allow_partial/start_on/
      include_system）——strategy="first" 从旧到新保留、include_system=True
      优先保留系统消息（约束 3）。
    - token_counter：优先模型 token 计数器（tiktoken.encoding_for_model）；
      GLM/智谱等非 OpenAI 模型 tiktoken 不认识会抛错 → 兜底用既有
      server_helpers._est_len 字符估算近似（chars/4）——约束 3 的
      "兼容 GLM 类模型 token 计数近似问题"。
    - 【此处为适配层，上游无标准】孤儿 tool 消息修复：trim 可能产生头部
      无前导 assistant(tool_calls) 的 tool 消息，多数上游 API 会拒绝该
      结构，这里补一个占位 assistant 消息维持合法配对（自定约定）。
    预算沿用既有 trim_history 的 120000 字符 ≈ 30000 token 量级。
    """
    from langchain_core.messages import trim_messages
    import server_helpers
    max_tokens = 30000

    def _counter(ms):
        # 官方 trim_messages 会把 dict 消息转成 BaseMessage 再调 counter
        # （utils.py 内部转换实证），counter 必须双形态兼容
        def _content(m):
            if isinstance(m, dict):
                return str(m.get("content") or "")
            return str(getattr(m, "content", "") or "")
        try:
            import tiktoken
            enc = tiktoken.encoding_for_model(os.environ.get(
                "XIAOFAN_TRIM_MODEL", "gpt-4o"))
            if isinstance(ms, list):
                return sum(len(enc.encode(_content(m))) for m in ms)
            return len(enc.encode(_content(ms)))
        except Exception:
            # GLM 等模型 token 计数近似兜底：字符估算 /4（与 trim_history 同源逻辑）
            msgs_list = ms if isinstance(ms, list) else [ms]
            return max(1, server_helpers._est_len(
                [m if isinstance(m, dict) else
                 {"role": getattr(m, "type", ""), "content": _content(m)}
                 for m in msgs_list]) // 4)

    try:
        # 【标准实现】strategy='last' + include_system=True 是官方配对参数
        # （utils.py L1457/L1460 实证：include_system 仅允许 last）：
        # 从最新往回保留至预算、并保留 system——与既有 trim_history 的
        # "近几轮逐字保留"语义一致（若用 first，超预算时最新消息会整体
        # 丢失，实测只剩 system，故弃用）
        trimmed = trim_messages(
            msgs, max_tokens=max_tokens, token_counter=_counter,
            strategy="last", include_system=True, allow_partial=False)
        # 注：start_on/end_on 实测会让 last 策略的保留序列异常收缩
        # （本机 langchain_core 实证：仅剩注入的 system），故使用官方默认
        # 序列规则——行为：保 system + 最近消息至预算，裁掉最旧超预算消息
    except Exception:
        return msgs   # 官方裁剪失败 → 原样返回，兜底交给 call_model 的 trim_history
    # 官方 trim_messages 返回 BaseMessage 对象 → 转回 OpenAI dict（state 既有格式；
    # convert_to_openai_messages 为 langchain_core 官方工具，本模块已在使用）
    from langchain_core.messages.utils import convert_to_openai_messages as _c2oai
    trimmed = _c2oai(list(trimmed))
    # 【适配层】孤儿 tool 消息修复（见 docstring）
    if trimmed and trimmed[0].get("role") == "tool":
        trimmed.insert(0, {"role": "assistant", "content":
                           "（历史工具调用上下文因上下文预算被裁剪）"})
    return trimmed


def _extract_memory_async(cfg, user_text, answer):
    """异步记忆抽取（mem0 同思路）：后台跑，失败静默。实际实现复用 server.py 的。
    第九阶段：隔离开启时按 user_id 落对应记忆目录（None=default 存量文件）。"""
    try:
        from server import _extract_memory_async as _impl
        _uid = (cfg.get("user_id") or cfg.get("userId")
                or (cfg.get("perm") or {}).get("userId"))
        _impl(cfg["base"], cfg["key"], cfg["model"], user_text, answer,
              user_id=_uid)
    except Exception:
        pass


def _gen_followups(cfg, final_text):
    """基于最终回答生成 3 条追问建议。失败静默。"""
    try:
        llm = ChatOpenAI(
            base_url=cfg["base"], api_key=cfg["key"] or "EMPTY",
            model=cfg["model"], temperature=0.8, timeout=60)
        resp = llm.invoke([
            {"role": "system", "content":
                "基于刚才的回答，给用户推荐 3 条简短的追问，输出 JSON 数组，"
                "每项 {\"title\",\"label\",\"prompt\"}，title≤10字，"
                "prompt 为完整追问句子，只输出 JSON，不要输出任何其他文字。"},
            {"role": "user", "content": str(final_text)[:4000]},
        ])
        text = resp.content if isinstance(resp.content, str) else str(resp.content)
        m = re.search(r"\[[\s\S]*\]", text)
        if not m:
            return
        data = json.loads(m.group(0))
        if not isinstance(data, list):
            return
        out = [{"title": str(it.get("title") or "")[:12],
                "label": str(it.get("label") or it.get("title") or "")[:20],
                "prompt": str(it.get("prompt") or "")}
               for it in data[:3] if isinstance(it, dict) and it.get("prompt")]
        if out:
            cfg["sse"]({"suggestions": out})
    except Exception as e:
        print(f"[followups] 生成失败，已跳过：{e}", flush=True)


def run_chat(cfg, messages):
    """入口：编译图并执行。SSE 已由节点内回调发出；本函数阻塞到对话结束。

    LangSmith 全链路追踪：设置环境变量即自动生效（langchain 原生支持，零代码）：
        LANGSMITH_TRACING=true
        LANGSMITH_API_KEY=lsv2_...      # smith.langchain.com 免费注册
        LANGSMITH_PROJECT=xiaofan-agent # 可选，默认 project
    """
    # 第三阶段整改（R6）：优先走预编译缓存（整图只编译一次）；
    # 【此处为适配层，上游无标准】灰度开关 XIAOFAN_PRECOMPILE=0 回退到
    # 旧的每请求 build_graph 路径（约束 6 的回滚要求，两者图结构一致）。
    if os.environ.get("XIAOFAN_PRECOMPILE", "1") != "0":
        graph = _get_compiled_graph()
    else:
        graph = build_graph(cfg)
    # ---- 改造项 2：会话级 SSECallbackHandler（XIAOFAN_CALLBACKS=1）----
    # 【标准实现】官方回调要求按会话绑定独立实例（每个会话一个 sse 通道）；
    # 【此处为适配层，上游无标准】事件→SSE 契约映射见 sse_callbacks.py。
    # 工具事件的"删除节点内零散手动 sse 调用"开关在 exec_tools._run_one 内
    # （callbacks 开启时手动 tool:running/done 跳过，由回调接管）。
    if os.environ.get("XIAOFAN_CALLBACKS", "0") == "1" and callable(cfg.get("sse")):
        try:
            import sse_callbacks
            if cfg.get("wb_callbacks") is None:
                cfg["wb_callbacks"] = sse_callbacks.SSECallbackHandler(cfg["sse"])
        except Exception as e:
            print(f"[callback] SSECallbackHandler 初始化失败，降级为节点内手动事件：{e}",
                  flush=True)
    thread_id = str(cfg.get("threadId") or "default")
    # 显式重置全部回合级字段：checkpointer 会把同 thread_id 上一轮的 state 带进来，
    # 若只传 messages，rounds/streamed/final_text 会从旧快照继承（rounds 越滚越大，
    # 几轮之后新请求一起步就撞 MAX_ROUNDS 上限）。历史仍由本次 messages 全量覆盖。
    #
    # 【标准实现】请求级参数（sse/perm/模型配置/_stop/ping/approveTools 等）
    # 全量并入 configurable —— LangGraph 官方的 invoke 请求级传参通道
    # （RunnableConfig 机制，见模块头说明）。sse_guarded 持有的是 stop 字典
    # 的同一对象引用，经 configurable 传入节点后，server 侧置 stop["on"]
    # 仍能被节点内 cfg.get("_stop") 实时读到，中断行为与改造前一致。
    # thread_id 与 cfg 的键不冲突（cfg 用的是 camelCase "threadId"）。
    final = graph.invoke(
        {"messages": list(messages), "rounds": 0, "final_text": "",
         "pending_tools": [], "utext": "", "streamed": False,
         "executed_results": {},          # 回合级字段显式重置（同 rounds 理由，见下）
         "pending_approvals": {}, "approved_ids": {}},   # 第六阶段：审批簿记重置
        config={
            "configurable": {"thread_id": thread_id,   # 断点续跑/恢复的会话标识
                             **cfg},                   # 请求级参数（见上注释）
            "recursion_limit": (MAX_ROUNDS + 4) * 4,    # 防死循环兜底
        })
    # ---- interrupt 恢复循环（第五阶段整改 R1 接入）----
    # 【标准实现】invoke 返回值含 __interrupt__（官方 Interrupt 对象列表，
    # types.py L594）；恢复用官方 Command(resume=...)（L987-989 官方示例：
    # graph.invoke(Command(resume="..."), config)）。同节点多个 interrupt
    # 按顺序逐个恢复：每次 resume 后节点重放，前序 interrupt 直接返回
    # 缓存值，下一个 interrupt 再次挂起（官方 scratchpad 语义 L1032-1045）。
    # 【此处为适配层，上游无标准】"__interrupt__ ↔ 既有 /api/approval 接口"
    # 的桥接是本项目适配：复用 server 传入的 cfg["waitApproval"]（Event 桥，
    # 前端审批消息结构与旧契约一致，零前端改动）；waitApproval 不可用时
    # fail-safe 自动拒绝（绝不无限挂起阻塞服务线程）。
    _resume_tries = 0
    while isinstance(final, dict) and final.get("__interrupt__") \
            and _resume_tries < MAX_ROUNDS * 4:
        _resume_tries += 1
        intr = final["__interrupt__"][-1]
        val = getattr(intr, "value", None) or {}
        aid = str(val.get("approval_id") or "")
        _wait = cfg.get("waitApproval")
        if callable(_wait):
            print(f"[HITL] interrupt 挂起，等待人工审批：{val.get('tool')}", flush=True)
            approved = bool(_wait(aid, 120))
        else:
            # fail-safe：无审批应答通道时自动拒绝（不无限阻塞）
            print(f"[HITL] 无 waitApproval 通道，自动拒绝：{val.get('tool')}", flush=True)
            approved = False
        # resume 的 invoke 同样必须带全量 configurable：官方语义是节点从头部
        # 重放（types.py L928），重放期间节点仍经 RunnableConfig 读 sse/perm 等
        final = graph.invoke(Command(resume=approved),
                             config={"configurable": {"thread_id": thread_id, **cfg},
                                     "recursion_limit": (MAX_ROUNDS + 4) * 4})
    return final.get("final_text", "")
