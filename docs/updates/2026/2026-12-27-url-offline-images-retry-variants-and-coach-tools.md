# 网址导入图片本地化转 MD、重试多版本切换与主教练全能工具集扩展方案（2026-12-27）

## 一、背景与产品目标

本次迭代聚焦三个高价值体验闭环，统一按「先文档 → 并行研发 → 联调验证 → 线上发布」推进：

1. **网址导入（`POST /api/materials/import-url`）正文 + 图片全本地化转 Markdown**：
   - **硬性红线**：导入后的 Markdown 中**绝不保留外链公网图片地址**（防原帖删除、防盗链裂图）。所有文章配图均在安全校验后下载保存到该资料专属本地附件目录，并改写为站内本地资源路径 `/api/materials/{material_id}/assets/web_images/...`；个别无法下载的图片自动降级为纯文本占位提示，不残留死链 `<img>`。
2. **ChatGPT / Gemini 式「重试历史版本切换」（`‹ 1 / 2 ›`）**：
   - 点击「重新生成」不再物理删除旧回答及其思维导图/题卡/执行记录，而是以版本组留档；前端在回答底部「重新生成」旁展示极简 `‹ 2 / 2 ›` 切换胶囊，一键对比各版本输出，并持久化当前选中版本作为后续追问上下文。
3. **主教练工具生态全面扩展（打通此前只能手动操作的 5 大高频动作）**：
   - **`import_material`（收入资料库草案）**：没资料时可让教练上网搜文章或整理学习讲义，一键确认收入「资料库」（支持 URL 离线图文剪藏或 Markdown 讲义入库），自动触发 RAG 与后台蒸馏。
   - **`start_pomodoro`（即时启动番茄钟）**：用户说「我想现在开始学习 45 分钟的上下文工程」，直接创建后端番茄钟记录并通过 SSE `pomodoro_started` 实时同步前端 `usePomodoroStore` 立即开始倒计时，无需手动点按钮。
   - **`add_concept_links`（知识星图写入草案）**：将讨论中的核心概念与因果/前置/对比关系整理为确认卡，一键写入「知识星图」。
   - **`complete_task`（今日任务打卡草案）**：学完某个任务后直接请教练帮忙打勾完成，经确认后同步更新目标任务与今日计划。
   - **`create_learning_roadmap`（从零设计学习路线草案）**：补齐现有 `prepare_roadmap_changes` 仅支持修改已有路线的短板，支持用户无路线时由教练从零设计分阶段学习路线并一键落盘到 `/roadmap` 画布。

---

## 二、分模块详细设计

### 模块 A：网址导入图文全本地化转 Markdown

- **涉及文件**：
  - `backend/app/services/safe_web_fetch.py`
  - `backend/app/services/web_material_importer.py`（新建公共导入服务，供 `/api/materials/import-url` 与教练 `import_material` 复用）
  - `backend/app/routers/materials.py`
- **抓取与本地化流水线**：
  1. `_MarkdownClipper` 补齐 `<img>` 标签解析，按优先级读取 `data-src`、`data-original`、`data-actualsrc`、`src`（及 `srcset` 首项），基于最终页面 URL 用 `urljoin` 补全绝对地址并输出标准 Markdown 图片语法；同时兼容无 Key 提取器（Jina/Readability）返回的 Markdown 图片语法。
  2. 新增 `localize_markdown_images(markdown, *, material_id, save_asset_fn, base_url=None)`：
     - 扫描所有公网图片 Markdown 引用（`http://` 与 `https://`）；
     - SSRF 安全校验 `validate_public_web_url` + DNS 固定无代理客户端 `create_public_web_client()`；
     - 并发受控（`Semaphore(4)`）、单篇上限 40 张、单图上限 8 MB、单图超时 15 秒；
     - 校验响应 `Content-Type` 与文件头魔数（支持 `png/jpg/jpeg/webp/gif/svg`，SVG 过滤 `<script>` 与 `on*=` 事件属性）；
     - 落盘至 `web_images/img_001.{ext}`（复用 `_save_material_asset_bytes`），同 URL 去重复用；
     - 将 Markdown 图片地址重写为 `/api/materials/{material_id}/assets/web_images/img_001.{ext}`；
     - **下载失败或被拒的图片**：移除公网图片外链语法，替换为 `> [图片未能离线保存：{alt}]`，确保最终文档 0 公网图片外链。
  3. 回写本地 `.md` 文件与 `Material.content` / `file_hash`，再触发 RAG 与蒸馏；同时 `list_material_images` 可直接发现 `web_images/*` 供主教练看图工具调用。

### 模块 B：重试历史版本留档与 `‹ 1 / 2 ›` 切换

- **数据库迁移**：`backend/alembic/versions/20261227_113_chat_message_variants.py`（`down_revision = "20261226_112"`，兼容 PostgreSQL 与 SQLite）
  - `chat_messages` 新增 3 列：
    - `variant_group_id VARCHAR(36) NULL`（带复合索引 `(conversation_id, variant_group_id)`）
    - `variant_index INTEGER NOT NULL DEFAULT 1`
    - `is_active_variant BOOLEAN NOT NULL DEFAULT TRUE`
- **后端行为**：
  - `chat_replacement.py`：`commit_replacement` 不再物理删除旧的 `assistant` `ChatMessage` 及其 `ChatUIBlock` / `ChatToolCall`，而是：
    - 若旧回答尚无 `variant_group_id`，生成 UUID 赋给旧回答（`variant_index=1`）；
    - 将同组所有旧版本设 `is_active_variant = False`，旧 `ChatTurn` 保持 `superseded` 防延迟写入覆盖；
    - 若本次用户提问文案未变（纯重试），复用原用户消息行并删除临时 staging 用户行，避免同一问题产生重复用户气泡；若用户改了提问文案，则更新原用户消息或保留新提问；
    - 新回答写入 `variant_group_id = group_id`、`variant_index = max_index + 1`、`is_active_variant = True`。
  - `routers/chat.py`：构建模型对话历史与读取末轮消息时严格过滤 `ChatMessage.is_active_variant == True`，防止隐藏旧版本混入上下文。
  - `routers/conversations.py`：
    - `GET /{conversation_id}` 主列表仅返回 `is_active_variant == True` 的消息，同时对存在多个版本的 `assistant` 消息附带 `variants` 列表（按 `variant_index ASC` 排序，含 `id/variant_index/content/ui_blocks/process/timeline/consulted/stop_reason/status/turn_id/created_at`）；
    - 新增 `POST /{conversation_id}/messages/{message_id}/select-variant`（鉴权归属校验 + 同组原子切换 `is_active_variant`）。
- **前端交互**：
  - `Turns.tsx` + `coach.module.css`：在 `CoachTurn` 底部操作栏「重新生成」按钮紧邻处，当 `variants.length > 1` 时渲染 macOS 玻璃态微胶囊 `‹ 2 / 2 ›`；点击立即本地切换并同步调用 `selectMessageVariant` 持久化，切换后完整呈现该版本的正文、思维导图、题卡与执行记录。

### 模块 C：主教练全能工具集扩展

| 工具名 | 类型 | 安全机制 | 核心能力与联动效果 |
|---|---|---|---|
| `import_material` | 草案工具 (`COACH_DRAFT_TOOLS`) | 确认卡确认后入库 | 支持 `url`（走离线图文转 MD）与 `markdown`（教练整理的讲义）两种模式，支持指定文件夹，入库后自动触发 RAG 与后台蒸馏 |
| `start_pomodoro` | 即时工具 (`kind='pomodoro_direct'`) | 仅新建/不覆盖运行中计时器，随时可停 | 直接按用户要求的时长与主题创建 `Pomodoro` 记录并推送 SSE `pomodoro_started`，前端 `usePomodoroStore` 立即同步开始实时倒计时 |
| `add_concept_links` | 草案工具 (`COACH_DRAFT_TOOLS`) | 确认卡确认后入图 | 批量新增/关联「知识星图」概念节点与有向关系边（前置/因果/对比/扩展等） |
| `complete_task` | 草案工具 (`COACH_DRAFT_TOOLS`) | 确认卡确认后打卡 | 勾选完成用户指定的今日/目标任务并同步刷新今日任务与目标进度 |
| `create_learning_roadmap` | 草案工具 (`COACH_DRAFT_TOOLS`) | 确认卡确认后建草案 | 从零设计多阶段学习路线，确认后自动创建目标与路线版本并直达 `/roadmap` 画布 |

- 同步更新 `_CONTEXTUAL_TOOL_HINTS`（按需加载触发词）与 `ActionDraftCards.tsx`（4 类新确认卡展示 + 确认后 React Query 缓存刷新 + 一键跳转对应页面）。

---

## 三、验证与上线计划

1. 后端单元测试：网址离线抓图去公网外链测试、Alembic 113 SQLite/PG 迁移与多版本切换测试、5 大教练新工具契约与执行测试 + 全量既有聊天/持久化回归测试。
2. 前端类型检查与单元测试：`tsc --noEmit` + `TurnsTimeline` 版本切换、`ActionDraftCards` 新卡片、`pomodoroStore` SSE 联动与 `useChatController` 回归测试。
3. 线上执行 `alembic upgrade head`（`20261226_112 -> 20261227_113`），重新构建并上线 `backend` 与 `frontend`，核验健康状态与端到端链路，并更新 `docs/updates/2026/PROMO_AND_ISSUE_LOG.md`。
