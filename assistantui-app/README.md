# 小凡智能体 · assistant-ui 新版前端（v3）

全新从零开发，**不基于旧版 HTML / OpenWebUI**，旧文件保持原样未动。

技术栈：`assistant-ui`（headless runtime）+ `LangGraph`（后端 agent_graph.py，复用现有 server.py）+ `Tauri 2.0`（打包壳，阶段②）

## 目录

```
assistantui-app/
├─ src/
│  ├─ store.ts            # zustand 状态 + SSE 流解析（对接 LangGraph 服务）
│  ├─ runtime.tsx         # ExternalStoreRuntime 桥接 assistant-ui
│  ├─ App.tsx             # 布局：顶栏 / 侧栏 / 聊天区 / 弹窗
│  ├─ components/         # 全部手写 UI（无 shadcn、无成品模板）
│  └─ styles/theme.css    # CSS 变量三皮肤（墨青/瓷白/烬晚）+ 响应式
├─ vite.config.ts         # dev 代理 /api → http://127.0.0.1:8765
└─ package.json
```

## 开发运行（阶段①）

```powershell
# 终端 1：LangGraph 后端（已有 v2.0 服务）
python server.py            # 监听 8765

# 终端 2：前端（需 Node ≥ 18）
cd assistantui-app
npm install
npm run dev                 # http://localhost:5273
```

## 后端接入方式（双模式）

- **服务端托管（默认，推荐）**：前端只发 `POST /v1/chat/completions`（同源 `/api` 代理），
  上游模型配置在服务端 `agent_data/model_config.json`，API Key 不落前端；
  `user`/`sessionId` 字段 = LangGraph Checkpointer 的 thread_id；
  思考流以 `<think>…</think>` 到达，前端自动拆分为独立"思考过程"折叠块。
- **前端直连**：设置里切换，走旧协议 `POST /api/chat`，前端传
  `baseUrl/apiKey/model/tools/perm/sessionId`，并消费工具事件
  （`{"tool":{name,status,preview}}`，渲染成可展开的"工具芯片"）与心跳事件（`{"thinking":{elapsed}}`）。

SSE 事件全部解析：`delta.content`（正文）、`delta.reasoning_content`（思考）、
`tool`（工具调用 running/done）、`thinking`（心跳）、`[DONE]`。

## 功能清单（阶段①已实现）

- [x] assistant-ui ExternalStoreRuntime headless 对接，UI 100% 自写
- [x] 侧边栏：会话列表 / 新建 / 删除 / 切换（localStorage 持久化）
- [x] 流式对话：token 级渲染、思考流折叠、工具调用时间线芯片、心跳状态条
- [x] 停止 / 重新生成
- [x] 自定义弹窗（设置：接入方式 / 后端地址 / Key / 模型 / 温度 / 推理深度 / 工具开关）
- [x] 主题换肤（CSS 变量三皮肤）+ 自定义背景图（可调压暗）
- [x] 响应式：≥720px 桌面双栏；<720px 手机抽屉侧栏 + 安全区适配
- [x] 一套 dist 静态产物（`npm run build`）

## 阶段②：Tauri 2.0 打包 Windows exe

`src-tauri/` 已配好（Tauri 2.0 配置 + 图标），两种出包方式：

**A. GitHub Actions 云端打包（推荐，本机无需 Rust）**
`.github/workflows/build-desktop.yml`：手动触发或推 `v*` tag，
自动 `pnpm install → tauri build`，exe/NSIS 安装包在 Artifacts。

**B. 本机打包**（需先装 Rust：`winget install Rustlang.Rustup` + VS Build Tools）
```powershell
cd assistantui-app
npx @tauri-apps/cli@latest build
# 产物：src-tauri/target/release/bundle/nsis/*.exe
```

要点：
- 架构为**后端外置**：exe 只是壳，启动后连接服务器上的 LangGraph 服务
  （设置里填后端地址，或构建时写死默认值）。
- WebView2：Win10/11 系统自带，缺失时 Tauri 安装器可自动下载，无需用户装浏览器/Python。
- 更新只改后端，App 不用重发包；LangGraph Studio 仅本地开发调试用，不进产物。

## 阶段③：Capacitor 打包安卓 APK（后续）

同一套 dist：`mobile/` 目录放 Capacitor 壳（`npx cap init` → `www` 指向本 dist），
后端地址指向线上服务器；GitHub Actions 出 APK/AAB，Google Play 开发者账号
（25 美元一次性）仅作上架资质，代码不托管给谷歌。

## 导出功能（纯前端，不依赖任何 Rust/原生插件）

入口：顶栏「⇩ 导出」下拉（自定义 UI）。数据源 = assistant-ui 线程消息
（`useAuiState(s => s.thread.messages)`），markdown 用 `marked.lexer` 解析成结构化块。

| 格式 | 库（协议） | 说明 |
|---|---|---|
| Word `.docx` | dolanmiu/docx（MIT） | 标题/正文/代码块/表格/列表/引用/分隔线，中文字体微软雅黑 |
| Excel `.xlsx` | SheetJS/sheetjs（Apache-2.0） | 收集对话中全部 markdown 表格，每表一个工作表 + 自适应列宽；无表格时禁用 |
| PDF | diegomura/react-pdf（MIT） | 矢量可复制文本（非截图方案），内置思源/Noto 中文字体（`public/fonts/NotoSansSC-Regular.ttf`，TrueType 轮廓，离线可用，逐字断行分页） |
| TXT | 原生 Blob | 无第三方依赖 |

实现要点：
- 全部导出逻辑在 `src/export/`（blocks.ts 解析公共层 + 各格式导出器），按需 `await import()` 动态加载，
  主包不膨胀（导出库只在第一次点击时才下载执行）；
- 下载用标准 `Blob + URL.createObjectURL + <a download>`，Vite dev / Tauri 2 WebView2 / Capacitor 通用；
- PDF 字体注意：@react-pdf 不支持 CFF/OTF，需用 TrueType 轮廓字体，且无中文字体可注册斜体
  （引用块用颜色+左边框区分，不用 italic）。

## 视觉体系（整段搬旧版 index.html 的 CSS，非仿写）

- `src/styles/xiaofan-original.css` = 旧 `index.html` 的 `<style>` **全文原样**（45KB，
  只在外层包了 `@layer base` 以便 Tailwind 工具类优先）。侧栏、气泡、composer、modal、
  field、主题卡、壁纸网格等全部类名与样式都是旧版原文，不再手工摘抄改写。
- `src/styles/xiaofan.css` 只补充旧版没有的件：分支切换器、审批弹窗、顶栏、
  壁纸类 `.wall-grid/.wall-thumb`、滑杆行、虚拟滚动、生成中进度条。
- 默认背景 = 旧版 body 背景（双 radial 光晕 + 极光层），只有用户主动选背景/主题时才覆盖。

## 工作台面板行为

- 顶栏：`⇤/☰` 会话侧栏折叠开关、`📁 打开文件夹`（文件树默认隐藏，打开才出现，带 ✕ 关闭）、
  `展开面板/收起面板`（右侧面板默认折叠）。
- 文件树属于「项目/文件夹」上下文，不再常驻左栏。
- 会话侧栏底部：项目文件 / MCP 工具 / 技能 / 主题外观 / 模型接入设置 + 连接状态
  （未配置显示「未接入模型 · 点上面配置」红点）。

## 模型接入真正生效

- 接入设置弹窗保存时会把 baseUrl/apiKey/model 写进对话引擎的模型档案（前端直连模式），
  并即时 reloadSettings；未填 Key/地址会拒绝保存并提示。
- 未配置上游时，对话不会再产生回复：后端报错会以中文原因显示在消息里
  （连不上会提示检查接入设置或 `agent_data/model_config.json`）。

## 最终架构（runtime 引擎 + 旧 HTML 模板）

严格分层，各自只做自己的事：

| 层 | 文件 | 职责 |
|---|---|---|
| runtime 引擎层 | `src/runtime.tsx`、`src/store.ts` | `ExternalStoreRuntime`：消息存储、SSE 流式增量合并、分支树（`ExportedMessageRepository`）、编辑/重试/停止、附件 adapter、suggestions 透出；zustand 作为外部存储源 |
| 原语接线层 | `src/components/Message.tsx`、`Composer.tsx` | 只用 `ThreadPrimitive.Messages`、`ComposerPrimitive.*`、`BranchPickerPrimitive` 的事件/数据绑定，不写样式 |
| UI 模板层（插槽） | `src/workbench/templates.tsx` | 旧 index.html 的 DOM 结构/类名（`.msg.user/.msg.ai/.bubble/.content/.msg-actions/.composer/.composer-bar`），样式来自 `xiaofan-original.css`（旧 CSS 全文原样） |
| 预览渲染层 | `src/workbench/Previews.tsx`、`XtermTerminal.tsx`、`GitDiffPanel.tsx` | iframe / docx-preview / xterm / diff2html |
| 联动胶水 | `src/workbench/workbench-store.ts` | 工具回调 → 网页 artifact / docx blob → 自动展开右面板并切 tab；面板开关状态 |
| 导出业务 | `src/export/*` | 原有导出逻辑（docx / sheetjs / @react-pdf / Blob），runtime 只抛消息数据，不接管导出 |
| 外壳 | `src/workbench/WorkbenchPage.tsx` | 四栏拖拽：侧栏 → 文件树 → 聊天区（仅此栏挂 RuntimeProvider）→ 右侧折叠面板 |

后端不变：`server.py` + `agent_graph.py`（LangGraph），前端走 `/api/chat` SSE。

## v2 能力清单（assistant-ui 官方原生能力 + 自定义 UI）

- **消息分支**：同一提问多版回答。存储为消息树（parentId），`ExternalStoreRuntime`
  的 `messageRepository`（`ExportedMessageRepository.fromBranchableArray` + headId）承载，
  `setMessages` 只切换可见分支不丢树；分支切换器用官方 `BranchPickerPrimitive` + 自定义样式。
  重新生成 = 以最后一条用户消息为父开新分支；编辑用户消息 = 同层兄弟分支重跑。
- **工具人工审批（HITL）**：设置里开启后，后端在执行工具前经 SSE 下发
  `{"approval_request":{id,name,args}}` 并阻塞等待；前端自写审批弹窗确认/拒绝，
  决策 POST `/api/approval`；拒绝时工具结果回填"用户拒绝执行"，工具卡片显示"已拒绝"，
  超时 120s 默认拒绝（流不会挂死）。
- **文件附件**：`ComposerPrimitive.AddAttachment` + `AttachmentDropzone`（拖拽/粘贴），
  官方 `AttachmentAdapter`（`adapters.attachments`）实现：前端校验类型与 ≤10MB 大小，
  图片转 dataURL 以 `image_url` 发给后端（视觉模型直读、纯文本模型由服务端降级），
  文本类文件读为文本注入。
- **追问建议**：后端回答结束后 SSE 下发 `{"suggestions":[{title,label,prompt}]}`，
  经 runtime 的官方 `suggestions` 字段透出，自写 chips 点击即发送。
- **长会话虚拟滚动**：设置开关，开启时消息行使用 `content-visibility:auto`
  （浏览器原生跳过屏外渲染），无 JS 虚拟列表依赖。
- **模型切换**：发送按钮旁手写下拉，模型档案（label/baseUrl/apiKey/model/temperature/
  topP/reasoning）存 zustand，切换即生效；baseUrl 空 = 服务端托管。
  systemPrompt、topP 随请求下发，由 LangGraph 后端校验与执行。
- **MCP 管理**：侧栏「🔌 MCP 服务」面板（新增/启用/删除，stdio 与 http/sse），
  配置 POST `/api/mcp` 保存到服务端 `agent_data/mcp_servers.json` 并热重载；
  后端经官方 `langchain-mcp-adapters`（MultiServerMCPClient）自动发现工具并入
  LangGraph bind_tools，加载失败自动降级为仅内置工具；前端不参与连接与调度。
- **导出交互**：AI 消息悬浮浮现单条导出（Word/PDF/TXT）；侧栏会话项悬浮导出整个
  会话；默认隐藏，沿用旧版交互习惯。数据源：单条取消息 parts，整会话取可见分支
  全部消息（assistant-ui 线程数据）。

## 已知边界

- 会话历史目前存 localStorage（每端独立）；多端同步待后端加会话存储接口。
- 图片上传 / 附件 / 语音：runtime 已预留能力位（assistant-ui adapters），尚未接。
