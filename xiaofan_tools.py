# -*- coding: utf-8 -*-
"""小凡智能体 · BaseTool 统一工具链（第五轮整改·改造项 4，XIAOFAN_BASETOOL=1 启用）

参考资料（标准实现）：
- LangChain 官方 BaseTool / StructuredTool：工具=BaseTool 实例，
  调用统一走 tool.invoke(args, config)（Runnable.invoke 官方第二参数 config，
  透传 callbacks 等）
  https://docs.langchain.com/oss/python/langchain/tools
- MCP 工具：langchain-mcp-adapters 返回的本来就是 BaseTool 子类，直接并入
  tool map（不做二次包装）。
- LangSmith 追踪：BaseTool.invoke 携带 callbacks 即自动被追踪（官方保证）。

【此处为适配层，上游无标准】
- JSON Schema → Pydantic args_schema 的动态转换（create_model）：
  LangChain 官方建议手写 args_schema 类，但本项目工具 schema 来自
  tools_layer.TOOL_DEFS（OpenAI function 格式）动态生成，官方无动态转换
  的标准实现，本模块的 _schema_to_pydantic 为适配层。
- 权限/workspace 校验搬进 _run：校验规则复制自 tools_layer.run_tool 的既有
  分支（allowCommand / workDir），行为保持一致。
- enabled 过滤：manifest.enabled=False 的工具不注册（接入第一阶段
  skills_manifest 的遗留缺口）。
"""
import json
from typing import Any, Type

try:
    from langchain_core.tools import BaseTool, StructuredTool
    from pydantic import BaseModel, Field, create_model
except ImportError as e:  # pragma: no cover
    raise ImportError(
        "xiaofan_tools 需要 langchain-core + pydantic v2\n"
        f"原始错误：{e}")

import tools_layer

# ---------------------------------------------------------------------------
# JSON Schema → Pydantic 模型（适配层，官方无动态转换标准实现）
# ---------------------------------------------------------------------------
_JSON_TYPES = {
    "string": str, "integer": int, "number": float,
    "boolean": bool, "array": list, "object": dict,
}


def _schema_to_pydantic(schema: dict, name: str) -> Type[BaseModel]:
    """把 OpenAI function parameters（JSON Schema）转成 Pydantic 模型。
    只覆盖六种基础类型；未知类型降级为 Any。字段 description 透传。"""
    fields = {}
    required = set(schema.get("required") or [])
    for pname, p in ((schema.get("properties") or {}).items()):
        py_t = _JSON_TYPES.get(str((p or {}).get("type")), Any)
        desc = str((p or {}).get("description") or "")
        if pname in required:
            fields[pname] = (py_t, Field(description=desc))
        else:
            fields[pname] = (py_t, Field(default=None, description=desc))
    return create_model("Args_%s" % name.replace(".", "_"), **fields)


# ---------------------------------------------------------------------------
# 内置工具的执行分发（校验规则复制自 tools_layer.run_tool 既有分支，
# 逐条对齐：tools_layer.py:1200-1254）
# ---------------------------------------------------------------------------
def _dispatch(name: str, args: dict, perm: dict) -> str:
    """单一分发点：权限校验在调用底层函数之前（与 run_tool 顺序一致）。
    workDir 即 workspace 隔离边界（与 run_tool 的 work_dir 同源）。"""
    work_dir = perm.get("workDir") or ""
    try:
        if name == "web_search":
            return tools_layer.web_search(args.get("query", ""),
                                          args.get("max_results", 5),
                                          perm.get("searchKey") or "",
                                          count=args.get("count"))
        if name == "fetch_url":
            return tools_layer.fetch_url(args.get("url", ""))
        if name == "read_file":
            return tools_layer.read_file(args.get("path", ""), work_dir,
                                         args.get("start", 0), args.get("lines", 400))
        if name == "list_dir":
            return tools_layer.list_dir(args.get("path", "."), work_dir)
        if name == "write_file":
            return tools_layer.write_file(args.get("path", ""),
                                          args.get("content", ""), work_dir)
        if name == "edit_file":
            return tools_layer.edit_file(args.get("path", ""),
                                         args.get("old_string", ""),
                                         args.get("new_string", ""), work_dir,
                                         bool(args.get("replace_all")))
        if name == "grep":
            return tools_layer.grep(args.get("pattern", ""), args.get("path", "."),
                                    work_dir, args.get("max_results", 30))
        if name == "glob_files":
            return tools_layer.glob_files(args.get("pattern", ""),
                                          args.get("path", "."), work_dir)
        if name == "run_command":
            if not perm.get("allowCommand"):
                return "被拒绝：用户没有开启命令执行权限，请让用户到设置里打开「允许执行命令」。"
            return tools_layer.run_command(args.get("command", ""), work_dir)
        if name == "run_python":
            if not perm.get("allowCommand"):
                return "被拒绝：用户没有开启命令执行权限，请让用户到设置里打开「允许执行命令」。"
            return tools_layer.run_python(args.get("code", ""), work_dir)
        if name == "list_checkpoints":
            return tools_layer.list_checkpoints(args.get("limit", 15))
        if name == "restore_checkpoint":
            return tools_layer.restore_checkpoint(args.get("backup", ""))
        if name == "get_time":
            return tools_layer.get_time()
        if name == "calculator":
            return tools_layer.calculator(args.get("expression", ""))
        if name == "wikipedia_search":
            return tools_layer.wikipedia_search(args.get("query", ""),
                                                args.get("lang", "zh"))
        if name == "save_note":
            return tools_layer.save_note(args.get("title", ""), args.get("content", ""))
        if name == "search_notes":
            return tools_layer.search_notes(args.get("query", ""))
        if name == "get_location":
            return tools_layer.get_location()
        if name == "get_weather":
            return tools_layer.get_weather(args.get("city", ""), args.get("days", 3),
                                           lat=args.get("lat"), lon=args.get("lon"))
        if name == "lark_cli":
            return tools_layer.lark_cli(args.get("args", ""), perm)
        return "未知工具：%s" % name
    except PermissionError as e:
        return "被拒绝：%s" % e
    except Exception as e:
        return "工具执行失败：%s" % e


# ---------------------------------------------------------------------------
# 工具构建
# ---------------------------------------------------------------------------
def build_tool_map(perm: dict | None = None) -> dict:
    """构建 {工具调用名: BaseTool}。perm（含 workDir workspace 边界）在构建时
    闭包捕获——StructuredTool 的 func 官方上收不到 invoke 的 config 第二参数
    （config 只流向 callbacks），所以 perm 走闭包而不是 config 透传【适配层】。

    - 内置：TOOL_DEFS（OpenAI function 格式）→ StructuredTool（_run 内
      权限/workspace 校验 + 分发）
    - MCP：langchain-mcp-adapters 的 BaseTool 直接并入（已是官方形态）
    - enabled：manifest.enabled=False 不注册（接入 skills 遗留缺口）
    """
    perm = perm or {}
    import skill_loader
    manifests = {m.name: m for m in skill_loader.load_manifests()}
    out = {}
    for t in tools_layer.TOOL_DEFS:
        fn = t.get("function") or {}
        name = fn.get("name") or ""
        if not name or name.startswith("mcp_"):
            continue    # MCP 工具走 adapter 的 BaseTool，不在内置分支构建
        m = manifests.get(name)
        if m is not None and not m.enabled:
            continue    # manifest 禁用 → 不注册（enabled 缺口收口）
        schema = fn.get("parameters") or {"type": "object", "properties": {}}

        def _make(name=name, schema=schema, desc=fn.get("description") or "",
                  _perm=perm):
            model = _schema_to_pydantic(schema, name)

            def _impl(**kwargs):
                # 权限校验 + workspace(workDir) 隔离在 _run 分发内部（约束 4）
                return _dispatch(name, kwargs, _perm)

            return StructuredTool.from_function(
                func=_impl, name=name, description=desc,
                args_schema=model, handle_tool_error=True)

        out[name] = _make()
    # MCP adapter 工具（官方 BaseTool，仅做 enabled 过滤）
    import agent_graph
    for n, tool in agent_graph._MCP_LC_BY_NAME.items():
        m = manifests.get(n)
        if m is not None and not m.enabled:
            continue
        out[n] = tool
    return out


_TOOL_CACHE = {"key": None, "map": None}


def get_tool_map(perm: dict | None = None) -> dict:
    """节点内入口：按 perm 缓存（perm 变化即失效重建；60 秒 TTL 兜底，
    兼容 /api/mcp 保存后 TOOL_DEFS 原地重建与 manifest 热更新）。"""
    import json as _json
    import time
    key = _json.dumps(perm or {}, ensure_ascii=False, sort_keys=True, default=str)
    if _TOOL_CACHE.get("key") == key and \
            time.time() - _TOOL_CACHE.get("ts", 0) < 60:
        return _TOOL_CACHE["map"]
    m = build_tool_map(perm)
    _TOOL_CACHE.update({"key": key, "map": m, "ts": time.time()})
    return m
