# -*- coding: utf-8 -*-
"""小凡智能体 · 技能加载器（Skill Loader）—— 第一阶段整改（R2）

参考资料：
- MCP 规范 tools/list 的工具发现模式（本项目 tools_layer.mcp_init 已实现握手
  与清单拉取，tools_layer.py:1554-1597；本模块只做「读清单→翻译」，
  不重新发明连接/生命周期）。
- smolagents Toolbox 的集中注册思路：多个来源的工具收敛到一个带元数据的
  集合里（https://github.com/huggingface/smolagents）。
- composio 的 app→action manifest 分层：来源标注 + 每项独立开关。

设计铁则（第一阶段）：
- 只读 tools_layer.TOOL_DEFS（内存中的 OpenAI function 格式清单），
  按 MCP 命名约定 mcp_<server>_<tool>（tools_layer.py:1585）区分来源；
  绝不修改、不执行、不过滤任何现有工具 → 对话/执行链路零影响。
- 【适配层，上游无标准】enabled / workspace 过滤逻辑本阶段只提供
  纯函数，不接入 bind_tools（接入属第二阶段 R2 后半）。
"""
import json

import tools_layer
import skills_manifest
from skills_manifest import SkillManifest, apply_state

# 内置工具默认风险分级【适配层，上游无标准】：
# 以工具副作用为准逐个标注（与 tools_layer.py:1057 起的 TOOL_DEFS 对应）。
_BUILTIN_RISK = {
    "web_search": "low", "fetch_url": "low",
    "read_file": "low", "list_dir": "low", "grep": "low", "glob_files": "low",
    "write_file": "medium", "edit_file": "medium",
    # 以下若 TOOL_DEFS 里存在则按 high；不存在的名字自动忽略（防清单变动后报错）
    "run_command": "high", "draw_image": "medium", "generate_docx": "medium",
}


def _builtin_manifest(tool_def: dict) -> SkillManifest | None:
    """tools_layer.TOOL_DEFS 的单项（OpenAI function 格式）→ SkillManifest。
    参考 OpenAI function calling 规范字段名（见 skills_manifest.py 模型注释）。"""
    fn = tool_def.get("function") or {}
    name = fn.get("name")
    if not name:
        return None
    return SkillManifest(
        id="builtin.%s" % name,
        name=name,
        description=fn.get("description") or "",
        inputSchema=fn.get("parameters") or {"type": "object", "properties": {}},
        source="builtin",
        riskLevel=_BUILTIN_RISK.get(name, "medium"),
    )


def _mcp_manifest(tool_def: dict) -> SkillManifest | None:
    """tools_layer 挂载的 MCP 工具（命名 mcp_<server>_<tool>，
    见 tools_layer.py:1585）→ SkillManifest。
    字段对齐 MCP 规范 tools/list：name/description/inputSchema。"""
    fn = tool_def.get("function") or {}
    name = fn.get("name") or ""
    if not name.startswith("mcp_"):
        return None
    # 还原服务器名：description 前缀 "[MCP:<server>]"（tools_layer.py:1586 写入），
    # 仅用于展示；id 直接用完整调用名，与执行分发 mcp_call_tool 的键一致。
    desc = fn.get("description") or ""
    server = desc.split("[MCP:", 1)[1].split("]", 1)[0] if "[MCP:" in desc else ""
    return SkillManifest(
        id="mcp.%s" % name,
        name=name,
        description=desc,
        inputSchema=fn.get("parameters") or {"type": "object", "properties": {}},
        source="mcp",
        riskLevel="high",   # 【适配层】MCP 工具默认按高风险处理，需手动降级
        # 服务器名放进适配层扩展字段没有独立模型位——用 workspace_id 前缀不可行，
        # 这里借用 version 字段存 "mcp:<server>" 供面板分组展示（见 public_dict 调用方）。
        version="mcp:%s" % server if server else "mcp:unknown",
    )


def load_manifests() -> list:
    """读当前内存清单（tools_layer.TOOL_DEFS）→ 合并 skills_state.json 覆盖
    → 返回 SkillManifest 列表。纯读函数，无副作用。

    注意：tools_layer.TOOL_DEFS 在 /api/mcp 保存时会被原地重建
    （server.py:440-442：TOOL_DEFS[:] = base + mcp_tool_defs()），
    所以每次调用都现读，不做缓存——与 MCP 热重载语义保持一致。
    """
    out = []
    for t in tools_layer.TOOL_DEFS:
        m = _mcp_manifest(t) or _builtin_manifest(t)
        if m is not None:
            out.append(apply_state(m))     # 合并持久化的 enabled/审批/风险/工作区
    return out


def visible_manifests(manifests: list, workspace_id: str = "default") -> list:
    """【适配层，上游无标准】按 enabled + workspace_id 过滤（纯函数）。
    第一阶段仅供 /api/skills 预览与自测，不接入 bind_tools。"""
    return [m for m in manifests
            if m.enabled and m.workspace_id in ("*", str(workspace_id))]


# ---------------------------------------------------------------------------
# /api/skills POST 的更新入口
# ---------------------------------------------------------------------------
_ALLOWED_KEYS = {"enabled", "needApproval", "riskLevel", "workspaceId"}


def update_skill(skill_id: str, patch: dict) -> dict:
    """更新一个技能的【适配层】可变配置并持久化到 skills_state.json。

    返回 {"ok": True, "skill": public_dict} 或抛 ValueError（参数不合法）。
    只写覆盖状态；标准字段（name/description/inputSchema）不可改——
    它们归工具定义所有（MCP 归服务器、内置归 tools_layer）。
    热生效：调用方（server.py /api/skills）在保存成功后复用现有 MCP
    热重载路径（mcp_reset→mcp_init→TOOL_DEFS 重建，server.py:436-445），
    本模块不做任何重载动作。
    """
    if not isinstance(patch, dict):
        raise ValueError("patch 必须是对象")
    bad = set(patch) - _ALLOWED_KEYS
    if bad:
        raise ValueError("不允许修改的字段：%s（仅允许 %s）"
                         % (sorted(bad), sorted(_ALLOWED_KEYS)))
    if "riskLevel" in patch and patch["riskLevel"] not in ("low", "medium", "high"):
        raise ValueError("riskLevel 只允许 low/medium/high")
    if "workspaceId" in patch and (not isinstance(patch["workspaceId"], str)
                                   or not patch["workspaceId"].strip()):
        raise ValueError("workspaceId 必须是非空字符串")
    if not any(isinstance(m, SkillManifest) and m.id == skill_id
               for m in load_manifests()):
        raise ValueError("技能不存在：%s" % skill_id)

    state = skills_manifest.load_state()
    entry = state.get(skill_id) or {}
    entry.update({k: v for k, v in patch.items()})
    state[skill_id] = entry
    skills_manifest.save_state(state)
    for m in load_manifests():
        if m.id == skill_id:
            return {"ok": True, "skill": m.public_dict()}
    return {"ok": True, "skill": None}


def manifests_json(manifests: list) -> str:
    """序列化为 /api/skills GET 响应体（驼峰别名 + 统计）。"""
    items = [m.public_dict() for m in manifests]
    return json.dumps({"ok": True, "count": len(items), "skills": items},
                      ensure_ascii=False)
