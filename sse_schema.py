# -*- coding: utf-8 -*-
"""小凡智能体 · SSE 事件契约模型（v1 信封 + artifact）—— 第二阶段整改（R3/R4）

参考资料：
- OpenAI Chat Completions streaming chunk 规范（正文/思考流的透传格式）
  https://platform.openai.com/docs/api-reference/chat/streaming
  —— 项目既有 `{"choices":[{"delta":{...}}]}` 事件即此格式，本模块不定义、
     不包装它（信封只作用于项目自有事件，见 envelope()）。
- LangGraph 官方 stream 事件机制：节点内经 sse 回调发项目自有事件；
  事件结构参考 LangGraph `get_stream_writer()` 自定义事件的
  「类型 + 载荷」形态（https://docs.langchain.com/oss/python/langgraph/streaming）。
- Pydantic v2 model_json_schema()：GET /api/schema 下发，
  与前端 workbench/src/types/contract.ts 的 SseEventV1 同源。
  https://docs.pydantic.dev/latest/concepts/json_schema/

【此处为适配层，上游无标准】以下均为本项目自有协议，OpenAI / LangGraph /
MCP 规范中均无对应标准：
  - v1 信封结构 {"v":1,"type":...,"payload":...}（双格式兼容封装）
  - artifact 事件（OpenAI 的 Artifacts/Canvas 是产品功能，未公开 SSE 协议）
  - tool / thinking / approval_request / suggestions 事件的既有扁平格式
    （本模块只把它们收录成 Pydantic 模型以便校验与契约下发，格式保持原样）
"""
import os
import urllib.parse

try:
    from pydantic import BaseModel, Field
except ImportError as e:  # pragma: no cover
    raise ImportError(
        "sse_schema 需要 pydantic v2，请在运行时 Python 里执行：\n"
        "  python -m pip install pydantic\n"
        f"原始错误：{e}")

from typing import Literal, Union

SSE_VERSION = 1

# ----------------------------------------------------------------------
# 项目自有事件的 Pydantic 模型（字段与既有 SSE 扁平格式逐字段一致，
# 只做契约收录与校验，不改变任何线上格式）
# ----------------------------------------------------------------------

class ToolEvent(BaseModel):
    """既有 `{"tool": {...}}` 事件 —— status 取值与 tools_layer/agent_graph
    现有三种状态一致（running/done/denied，agent_graph.py:440/450/460）。"""
    id: str | None = None
    name: str
    args: str = ""
    status: Literal["running", "done", "denied"]
    preview: str = ""


class ThinkingEvent(BaseModel):
    """既有 `{"thinking": {"elapsed": N}}` 心跳事件（agent_graph 6s 无响应起发）。"""
    elapsed: int = 0


class ApprovalRequestEvent(BaseModel):
    """既有 `{"approval_request": {...}}` HITL 事件（agent_graph.py:430-431）。
    第二阶段不接 need_approval 判断，本模型仅契约收录。"""
    id: str
    name: str | None = None
    args: str = ""


class SuggestionsEvent(BaseModel):
    """既有 `{"suggestions": [...]}` 追问事件（finalize 节点）。"""
    items: list[str] = Field(default_factory=list, alias="suggestions")
    model_config = {"populate_by_name": True}


class ErrorEvent(BaseModel):
    """既有 `{"error": "..."}` 兜底事件。"""
    message: str = Field(alias="error")
    model_config = {"populate_by_name": True}


# ----------------------------------------------------------------------
# artifact 事件【此处为适配层，上游无标准】
# ----------------------------------------------------------------------

class ArtifactEvent(BaseModel):
    """工具产出的文件 → 前端用既有 openFile 预览能力打开。

    url 采用项目既有 `/api/file?f=<相对或绝对路径>` 分发方案
    （index.html:1967/2864/5529 等十余处既有引用 + tools_layer.py:1352
    生图返回同一 URL 格式——本契约是对既有约定的收录，不是新发明）。
    artifactKind 与工作台 dockview 七类预览对应（workbench/src/lib/preview.ts）。
    """
    artifactKind: Literal["docx", "pptx", "pdf", "sheet", "image", "text", "diff"]
    title: str
    path: str
    url: str


# 扩展名 → 预览类型（与 workbench/src/lib/preview.ts 的 extOf 判定同源对齐；
# workbench 未入库的类型（如 py/ts 等代码文件）按 text 预览）
_EXT_KIND = {
    ".docx": "docx", ".pptx": "pptx", ".pdf": "pdf",
    ".xlsx": "sheet", ".xls": "sheet", ".csv": "sheet",
    ".png": "image", ".jpg": "image", ".jpeg": "image",
    ".webp": "image", ".gif": "image", ".svg": "image",
    ".diff": "diff", ".patch": "diff",
    # text 兜底：常见文本/代码/数据后缀白名单，防止任意文件都发 text 事件
    ".md": "text", ".txt": "text", ".log": "text", ".json": "text",
    ".py": "text", ".js": "text", ".ts": "text", ".tsx": "text",
    ".css": "text", ".html": "text", ".yml": "text", ".yaml": "text",
    ".toml": "text", ".ini": "text", ".bat": "text", ".ps1": "text",
}

# 只在这些"会产出文件"的工具上做 artifact 检测【适配层：工具清单为本项目定义】
# - write_file / edit_file：路径取自工具参数 args.path（参数里有确切路径，零误报）
# - run_command / run_python：结果文本里扒路径 + os.path.isfile 存在性校验（防幻觉）
PRODUCE_TOOLS_WITH_ARG_PATH = ("write_file", "edit_file")
PRODUCE_TOOLS_WITH_RESULT_SCAN = ("run_command", "run_python")

# 失败/拒绝前缀（与 agent_graph trace_event 的 ok 判定一致，agent_graph.py:468）
_FAIL_PREFIX = ("工具执行失败", "被拒绝", "用户拒绝")


def detect_artifact(tool_name: str, tool_args: str, result: str) -> ArtifactEvent | None:
    """工具执行成功后，检测是否产出可预览文件 → 返回 ArtifactEvent 或 None。

    纯函数、零副作用（os.path.isfile 只读检查）；不命中白名单/后缀的一律
    返回 None，保证 artifact 不会乱发（对应第二阶段约束第 6 条）。
    """
    if str(result).startswith(_FAIL_PREFIX):
        return None
    path = ""
    if tool_name in PRODUCE_TOOLS_WITH_ARG_PATH:
        # write_file/edit_file：从参数里取确切路径（tools_layer.py:1213-1218 的参数名）
        try:
            import json as _json
            a = _json.loads(tool_args) if isinstance(tool_args, str) else (tool_args or {})
            path = str(a.get("path") or "")
        except Exception:
            return None
    elif tool_name in PRODUCE_TOOLS_WITH_RESULT_SCAN:
        # run_command/run_python：结果里找带已知后缀的路径，并校验文件真实存在
        import re
        m = re.search(
            r"[A-Za-z]:\\[^\s\"'<>|]{1,300}\.\w{1,8}|/[^\s\"'<>|]{1,300}\.\w{1,8}",
            str(result))
        if not m:
            return None
        path = m.group(0).rstrip(".,;:）)")
    else:
        return None   # 不在白名单的工具一律不发 artifact（约束 6）
    if not path:
        return None
    ext = os.path.splitext(path)[1].lower()
    kind = _EXT_KIND.get(ext)
    if not kind or not os.path.isfile(path):
        return None
    return ArtifactEvent(
        artifactKind=kind,                      # type: ignore[arg-type]
        title=os.path.basename(path),
        path=path,
        url="/api/file?f=" + urllib.parse.quote(path, safe=""),
    )


# ----------------------------------------------------------------------
# v1 信封【此处为适配层，上游无标准】
# ----------------------------------------------------------------------

_EVENT_KEYS = ("tool", "thinking", "approval_request", "artifact",
               "suggestions", "error")

def envelope(obj: dict) -> dict:
    """给项目自有事件附加 v1 信封字段，**原扁平字段原样保留**（向后兼容铁则）。

    - `{"choices": ...}`（OpenAI chunk 透传）与 `{"v": ...}`（已是信封）不动；
    - 输出形如 {"v":1,"type":"tool","payload":{...},"tool":{...}}：
      旧客户端读扁平键不受影响，新客户端读信封（与 contract.ts SseEventV1 对齐）。
    """
    if not isinstance(obj, dict) or "choices" in obj or "v" in obj:
        return obj
    keys = [k for k in _EVENT_KEYS if k in obj]
    if len(keys) != 1:      # 无自有事件 / 多事件混杂时保守不加信封
        return obj
    key = keys[0]
    out = dict(obj)
    out["v"] = SSE_VERSION
    out["type"] = key
    out["payload"] = obj[key]
    return out


def all_schemas() -> dict:
    """全部事件契约（GET /api/schema 用）：
    JSON Schema 由 Pydantic v2 model_json_schema() 官方机制生成。"""
    return {
        "sseVersion": SSE_VERSION,
        "envelope": {
            "type": "object",
            "properties": {
                "v": {"const": SSE_VERSION},
                "type": {"enum": list(_EVENT_KEYS)},
                "payload": {"description": "与 type 同名的扁平事件对象（双格式并存）"},
            },
        },
        "events": {
            "tool": ToolEvent.model_json_schema(),
            "thinking": ThinkingEvent.model_json_schema(),
            "approval_request": ApprovalRequestEvent.model_json_schema(),
            "suggestions": SuggestionsEvent.model_json_schema(by_alias=True),
            "error": ErrorEvent.model_json_schema(by_alias=True),
            "artifact": ArtifactEvent.model_json_schema(),
        },
    }
