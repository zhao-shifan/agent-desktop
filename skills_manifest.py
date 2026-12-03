# -*- coding: utf-8 -*-
"""小凡智能体 · 技能清单（Skill Manifest）模型 —— 第一阶段整改（R2）

参考资料（字段对齐来源，禁止凭空发明）：
- MCP 官方规范 Tool 定义：{name, description, inputSchema(JSON Schema)}
  https://spec.modelcontextprotocol.io/specification/ （tools/list 返回结构；
  本项目 tools_layer.py:1584-1587 的 MCP 工具解析已按此实现）
- OpenAI Tool Calling 规范：{"type":"function","function":{name,description,parameters}}
  https://platform.openai.com/docs/guides/function-calling
  （本项目 tools_layer.TOOL_DEFS 即此格式）
- smolagents Tool 数据类字段：name / description / inputs / output_type
  https://github.com/huggingface/smolagents （tool.py Tool 基类）
- Pydantic v2 官方 model_json_schema() 用于前后端契约同源下发
  https://docs.pydantic.dev/latest/concepts/json_schema/

【适配层，上游无标准】以下三个字段在 MCP 规范、OpenAI 规范、smolagents、
composio 中均不存在对应标准：
  - risk_level   ：风险分级（low/medium/high）
  - need_approval：执行前是否需要人工审批
  - workspace_id ：工作区隔离归属（"*" 表示对所有工作区可见）
  - enabled      ：启用/禁用开关（持久化在 agent_data/skills_state.json）
它们是本项目安全扩展，字段命名与取值由本文件定义，为唯一权威来源。

本模块只定义数据模型与序列化，不加载工具、不碰执行链路
（第一阶段铁则：不改对话/工具执行/SSE/HITL 任何现有逻辑）。
"""
import json
import os
from enum import Enum
from typing import Literal

try:
    from pydantic import BaseModel, Field
    # 运行时 Python 已装 pydantic 2.13.4（2026-11-30 实测）。
    # 与 agent_graph.py 的 LangChain 依赖同一运行时，缺失时报错方式对齐其处理。
except ImportError as e:  # pragma: no cover
    raise ImportError(
        "skills_manifest 需要 pydantic v2，请在运行时 Python 里执行：\n"
        "  python -m pip install pydantic\n"
        f"原始错误：{e}")


class RiskLevel(str, Enum):
    """【适配层，上游无标准】技能风险分级。

    分级依据参考 composio 对 actions 的安全标注思想与 OpenAI function calling
    安全指引（destructive=true 的工具应人工确认），但枚举取值本身为本项目定义：
    - low    ：只读类（搜索、读文件、列目录）
    - medium ：写本机文件类（write_file / edit_file / 文档生成）
    - high   ：执行外部进程 / 发送外部消息类（run_command、MCP 写操作）
    """
    low = "low"
    medium = "medium"
    high = "high"


class SkillManifest(BaseModel):
    """统一技能清单：内置工具与 MCP 工具共用同一模型。

    字段映射关系（前端 workbench/src/types/contract.ts 的 SkillManifest
    与本模型逐字段同源，任何一端改动必须同步另一端）：

        本模型字段            MCP 规范           OpenAI function    smolagents Tool
        ------------------------------------------------------------------
        name                ↔ tools[].name      ↔ function.name    ↔ .name
        description         ↔ tools[].description ↔ function.description ↔ .description
        input_schema        ↔ tools[].inputSchema ↔ function.parameters ↔ .inputs
        output_type         ↔ -                 ↔ -                ↔ .output_type

        source / id        ：本项目路由字段（id 决定 skills_state.json 的键）
        risk_level 等四个  ：【适配层，上游无标准】见文件头说明
    """
    id: str = Field(
        description="全局唯一键：builtin.<name> / mcp.<server>_<name>。"
                    "skills_state.json 以此 id 为键持久化覆盖配置。")
    name: str = Field(
        description="对齐 MCP spec name / OpenAI function.name；"
                    "即模型 bind_tools 时实际使用的调用名。")
    description: str = Field(
        description="对齐 MCP spec description / OpenAI function.description。")
    # alias="inputSchema"：对外 JSON 用 MCP 规范的驼峰拼法，
    # Pydantic dump 时 by_alias=True 即可产出与 MCP tools/list 同构的字段名。
    input_schema: dict = Field(
        default_factory=lambda: {"type": "object", "properties": {}},
        alias="inputSchema",
        description="对齐 MCP spec inputSchema（JSON Schema）/ OpenAI function.parameters。")
    source: Literal["builtin", "mcp"] = Field(
        description="工具来源：builtin=tools_layer 内置；mcp=MCP 服务器挂载。")
    version: str = Field(default="0.0.0",
                         description="对齐 MCP 规范 tools[].version（2025-06-18 版新增字段）；"
                                     "内置工具暂无版本概念，默认 0.0.0。")
    # 【适配层，上游无标准】smolagents Tool 有 output_type 字段（"string"/"image"...），
    # 本项目沿用其取值词汇，但语义仅作展示，不参与执行。
    output_type: Literal["string", "image", "any"] = Field(
        default="string", alias="outputType",
        description="对齐 smolagents Tool.output_type 取值词汇。")
    risk_level: RiskLevel = Field(default=RiskLevel.low, alias="riskLevel",
                                  description="【适配层，上游无标准】见 RiskLevel。")
    need_approval: bool = Field(default=False, alias="needApproval",
                                description="【适配层，上游无标准】"
                                            "True=执行前需人工审批（第一阶段只存配置，不改变执行）。")
    enabled: bool = Field(default=True,
                          description="【适配层，上游无标准】禁用后第二阶段不再 bind 给模型。")
    workspace_id: str = Field(default="*", alias="workspaceId",
                              description="【适配层，上游无标准】'*'=全工作区可见，"
                                          "否则仅指定工作区可见。")

    model_config = {
        "populate_by_name": True,   # 允许蛇形/驼峰双写法构造
    }

    def to_openai_tool(self) -> dict:
        """转 OpenAI Tool Calling 规范格式（官方 function calling schema）。

        参考 https://platform.openai.com/docs/guides/function-calling ；
        第二阶段把它作为 bind_tools 的唯一出口，本阶段仅供 /api/skills
        预览与自测使用，不接入任何执行路径。
        """
        return {"type": "function", "function": {
            "name": self.name,
            "description": self.description,
            "parameters": self.input_schema}}

    def public_dict(self) -> dict:
        """API 输出：驼峰别名（与前端 contract.ts 同源）。"""
        return self.model_dump(by_alias=True)


# ---------------------------------------------------------------------------
# 持久化（skills_state.json）
# 只持久化【适配层】四个可变字段，标准字段（name/description/inputSchema）
# 以工具实际定义为准、不落盘，避免工具升级后被旧配置钉死。
# 存储位置沿用项目既有约定：agent_data/ 目录（gitignore 的本地数据目录，
# 与 mcp_servers.json / model_config.json 同级同规则）。
# ---------------------------------------------------------------------------
STATE_FILENAME = "skills_state.json"


def state_path() -> str:
    """与 tools_layer._mcp_config_path()（tools_layer.py:1497-1498）同目录规则。"""
    import tools_layer
    return os.path.join(tools_layer.APP_ROOT, "agent_data", STATE_FILENAME)


def load_state() -> dict:
    """读覆盖配置：{skill_id: {enabled?, needApproval?, riskLevel?, workspaceId?}}。
    文件缺失/损坏时返回空 dict 并静默——与 mcp_servers.json 的容错规则一致
    （tools_layer.mcp_init tools_layer.py:1556-1560 同款处理）。"""
    try:
        with open(state_path(), "rb") as f:
            data = json.loads(f.read().decode("utf-8"))
        return data.get("skills") if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(skills: dict) -> None:
    """写覆盖配置（原子性：先写临时文件再替换，防写一半断电损坏）。
    结构带 schemaVersion 字段，便于未来升级迁移（自定约定，属适配层）。"""
    path = state_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"schemaVersion": 1, "skills": skills}, f,
                  ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def apply_state(manifest: "SkillManifest") -> "SkillManifest":
    """把持久化覆盖合并到单个 manifest 上，返回新实例（不可变风格）。
    只覆盖【适配层】四个可变字段，标准字段永不覆盖。"""
    over = load_state().get(manifest.id)
    if not isinstance(over, dict):
        return manifest
    patch = {}
    if "enabled" in over:
        patch["enabled"] = bool(over["enabled"])
    if "needApproval" in over:
        patch["need_approval"] = bool(over["needApproval"])
    if "riskLevel" in over and over["riskLevel"] in RiskLevel._value2member_map_:
        # 显式转枚举：Pydantic v2 对 str 塞枚举字段会报序列化警告
        patch["risk_level"] = RiskLevel(over["riskLevel"])
    if "workspaceId" in over and isinstance(over["workspaceId"], str):
        patch["workspace_id"] = over["workspaceId"]
    return manifest.model_copy(update=patch) if patch else manifest
