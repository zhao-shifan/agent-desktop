/**
 * 小凡工作台 · 前后端契约类型（第一阶段整改 R2）
 *
 * 同源对应关系：本文件与后端 skills_manifest.py 的 SkillManifest（Pydantic v2）
 * 逐字段对应，任何一端改动必须同步另一端；运行时以下发 JSON Schema 为准：
 *   GET /api/skills → { schema: SkillManifest.model_json_schema() }
 * （Pydantic v2 官方 model_json_schema()，见 server.py skills_manifest_schema）
 *
 * 参考来源（字段定义依据，见 skills_manifest.py 文件头详细说明）：
 * - MCP 规范 Tool：{name, description, inputSchema(JSON Schema)}
 * - OpenAI Tool Calling：{"type":"function","function":{name,description,parameters}}
 * - smolagents Tool：name/description/inputs/output_type
 * - riskLevel / needApproval / workspaceId / enabled：
 *   【适配层，上游无标准】本项目安全扩展，权威定义在 skills_manifest.py
 *
 * 本文件只含类型与常量：不写组件、不写样式、不 import 任何 UI 依赖。
 */

/** 【适配层，上游无标准】风险分级 —— [py: skills_manifest.RiskLevel] */
export type RiskLevel = "low" | "medium" | "high";

/**
 * 统一技能清单（内置工具 + MCP 工具共用）—— [py: skills_manifest.SkillManifest]
 * 字段映射：inputSchema↔MCP inputSchema↔OpenAI function.parameters↔smolagents inputs；
 * outputType 词汇表对齐 smolagents Tool.output_type。
 */
export interface SkillManifest {
  /** 全局唯一键：builtin.<name> / mcp.<server>_<name> —— [py: id] */
  id: string;
  /** MCP spec name / OpenAI function.name —— [py: name] */
  name: string;
  /** MCP spec description / OpenAI function.description —— [py: description] */
  description: string;
  /** MCP spec inputSchema（JSON Schema）—— [py: input_schema, alias=inputSchema] */
  inputSchema: Record<string, unknown>;
  /** 工具来源 —— [py: source] */
  source: "builtin" | "mcp";
  /** MCP 2025-06-18 规范 version 字段；mcp 来源时为 "mcp:<server>" 供分组 —— [py: version] */
  version: string;
  /** smolagents Tool.output_type 词汇 —— [py: output_type, alias=outputType] */
  outputType: "string" | "image" | "any";
  /** 【适配层】风险分级 —— [py: risk_level, alias=riskLevel] */
  riskLevel: RiskLevel;
  /** 【适配层】执行前是否需人工审批 —— [py: need_approval, alias=needApproval] */
  needApproval: boolean;
  /** 【适配层】启用/禁用 —— [py: enabled] */
  enabled: boolean;
  /** 【适配层】"*"=全工作区可见 —— [py: workspace_id, alias=workspaceId] */
  workspaceId: string;
}

/** GET /api/skills 响应 —— [py: server.handle_skills_get 的 _send_json 结构] */
export interface SkillsResponse {
  ok: boolean;
  /** 查询参数 workspace 原样回显 */
  workspace: string;
  /** 清单总数（含禁用） */
  total: number;
  /** 当前工作区可见数（enabled 且 workspaceId 为 "*" 或等于 workspace） */
  visible: number;
  skills: SkillManifest[];
  /** Pydantic model_json_schema() 输出；pydantic 缺失时为 null */
  schema: Record<string, unknown> | null;
}

/**
 * POST /api/skills 请求体 —— [py: server.handle_skills_post 读取的字段]
 * 仅允许四个【适配层】可变字段（白名单校验在 skill_loader.update_skill）；
 * apply=true 时后端复用 /api/mcp 的既有热重载路径刷新 TOOL_DEFS。
 */
export interface SkillUpdateRequest {
  id: string;
  enabled?: boolean;
  needApproval?: boolean;
  riskLevel?: RiskLevel;
  workspaceId?: string;
  apply?: boolean;
}

/** POST /api/skills 响应 —— [py: skill_loader.update_skill 返回 + handle_skills_post 附加] */
export interface SkillUpdateResponse {
  ok: boolean;
  skill: SkillManifest | null;
  /** 仅 apply=true 时存在 */
  applied?: boolean;
}

/* =======================================================================
 * SSE 事件契约（第二阶段整改 R4/R5）—— [py: sse_schema.py 逐模型同源]
 * 运行时契约以 GET /api/schema 下发的 JSON Schema 为准
 * （Pydantic model_json_schema()，server.handle_schema）。
 * 双格式兼容【适配层，上游无标准】：每个项目自有事件同时带旧扁平键
 * （tool/thinking/...）与 v1 信封（v/type/payload）；旧客户端读扁平键，
 * 新客户端读信封。choices 事件为 OpenAI Chat Completions streaming chunk
 * 透传（https://platform.openai.com/docs/api-reference/chat/streaming），
 * 不加信封。
 * ===================================================================== */

/** [py: sse_schema.ToolEvent] */
export interface SseToolEvent {
  id?: string | null;
  name: string;
  args: string;
  status: "running" | "done" | "denied";
  preview: string;
}

/** [py: sse_schema.ThinkingEvent] */
export interface SseThinkingEvent {
  elapsed: number;
}

/** [py: sse_schema.ApprovalRequestEvent] */
export interface SseApprovalRequestEvent {
  id: string;
  name?: string | null;
  args: string;
}

/** artifact 事件【适配层，上游无标准】[py: sse_schema.ArtifactEvent]；
 * artifactKind 与工作台 lib/preview.ts 的 extOf 七类预览判定同源。 */
export interface SseArtifactEvent {
  artifactKind: "docx" | "pptx" | "pdf" | "sheet" | "image" | "text" | "diff";
  title: string;
  path: string;
  url: string;
}

/** v1 信封【适配层，上游无标准】[py: sse_schema.envelope 输出结构 +
 * sse_schema.all_schemas().envelope] */
export type SseEnvelope =
  | { v: 1; type: "tool"; payload: SseToolEvent }
  | { v: 1; type: "thinking"; payload: SseThinkingEvent }
  | { v: 1; type: "approval_request"; payload: SseApprovalRequestEvent }
  | { v: 1; type: "artifact"; payload: SseArtifactEvent }
  | { v: 1; type: "suggestions"; payload: { suggestions: string[] } }
  | { v: 1; type: "error"; payload: { error: string } };

/** GET /api/schema 响应 —— [py: sse_schema.all_schemas] */
export interface SseSchemaResponse {
  sseVersion: number;
  envelope: Record<string, unknown>;
  events: Record<string, unknown>;
}
