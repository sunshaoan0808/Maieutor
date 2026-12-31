# 2026-12-29 主教练原生融合升级：双向 MCP Client、渐隐支架与专注续航融入主教练及核心减负

> 设计基线：保留创始人精心打磨的现有前端暖纸/炭墨视觉样式；**不新增顶层导航入口或割裂页面**，所有能力静默融入主教练、现有设置与现有专注闭环中。

## 1. 背景与核心目标

1. **打通「启问连接外部软件」的双向 MCP 闭环（MCP Client）**：
   - 此前后端仅实现了 MCP Server（`backend/app/mcp/server.py`，供外部 AI 连接启问），主教练尚不能主动调用用户配置的外部 MCP 工具（如 Obsidian、Notion、Anki、GitHub 等）。
   - 目标：基于已安装的官方 `mcp>=2,<3` SDK，新增用户级外部 MCP Server 配置与安全客户端服务，直接复用现有 `设置 → 已连接应用` 面板与主教练工具分发器（`chat_tool_dispatch.py`），并严格执行 SSRF 防护、凭证加密、读写风险分级及“独立复测期禁用工具”防泄题红线。
2. **把「五级渐隐支架」与「主动休息 / 专注续航」无缝融入主教练**：
   - `p1_behavior_coach_service.py` 此前仅挂在题目蒸馏路由下，未接入主教练日常对话。
   - 番茄钟（`Pomodoro` / `DailyStat`）记录着学习者从短时专注成长为长时稳定续航的真实行为进化，以及“精力 90%→80% 主动小憩回血、保持 60% 以上高能区”的节奏管理习惯。
   - 目标：新增 `focus_endurance_service.py` 与 `coach_behavior_bridge.py`，将两类真实行为证据统一收敛为无黑话、防剧透、无样本不乱编的静默教练上下文注入主对话；并在现有专注完成弹窗内加入轻量克制的主动小憩建议（不新增页面）。
3. **主线减负与冗余后台 Worker 收敛**：
   - 将与新蒸馏体系高度重叠的 `Knowledge Lab` 后台双 Worker（`knowledge_extraction_worker`、`knowledge_projection_worker`）设为默认关闭（可通过环境变量显式开启，零破坏兼容），从用户日常导航与命令面板中下线 `Knowledge Lab` 与 `/agent` 内部调试台入口（旧路径平滑重定向，保留 `?dev=1` 开发者回退）。

## 2. 模块与数据设计

- **数据表迁移**：新增 `20261229_115_external_mcp_servers.py`（接续 `20261227_114_question_distillation_tables.py`），建立 `external_mcp_servers` 表，保存 `user_id`、`name`、`slug`、`transport`（`streamable_http | sse`）、`url`、`auth_header_name`、`encrypted_auth_token`、`enabled`、`tool_policy`（`read_only | allow_all`）、`cached_tools_json`、`last_status`、`last_error`、`last_synced_at`。
- **工具命名与安全隔离**：外部 MCP 工具统一映射为 `mcp__<slug>__<tool_name>`；仅在允许工具的普通/教学轮次挂载，`independent_check`、`independent_evidence_check`、`pause` 轮次由 `lesson_tools()` 硬隔离禁挂；所有外发 URL 经 `validate_ai_provider_url` 校验。
- **专注续航与主动休息模型**：基于 `Pomodoro` 历史记录对比前后窗口（近 7 天 vs 更早 14 天），仅在样本充足时输出客观变化事实（单次专注均值、日均高能续航、连续超长硬撑风险提示），绝不臆造激励或人格标签。

## 3. 验收标准

1. 后端新增单元测试全绿：`test_external_mcp_client.py`、`test_coach_behavior_and_focus_bridge.py` 及主对话/工具分发相关回归测试；
2. 前端 `npm run build`、相关 Vitest 用例全绿，零新增顶层侧栏入口，现有暖纸视觉风格零破坏；
3. `git diff --check` 0 尾随空格错误，同步更新 `docs/updates/2026/PROMO_AND_ISSUE_LOG.md`。
