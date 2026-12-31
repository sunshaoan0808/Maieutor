# 借鉴 zotero-AI-Butler 的四条落地计划（P0–P3）

**Goal:** 把 zotero-AI-Butler 里真正值钱的四个设计搬进启元（Maieutor）：解析队列化、逐章精读三模式、每章知识海报、AI 写权限三级。

**Architecture:** 全部在现有 FastAPI + SQLAlchemy(async) + React 体系内实现，不引入 Celery/Redis 等新基础设施；队列复用进程内 worker + DB 可恢复状态（`content_status`、`ai_pending_actions`），重启续跑。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy async / PostgreSQL / React + Vite / vitest / pytest

**参照物（只借设计，不借代码）：** zotero-AI-Butler v5.1.1，AGPL-3.0，**禁止复制源码**。

**竞品对标基线：** 端侧壳层与阅读器对标见 `docs/plans/2026-12-11-competitor-baseline.md`（2026-12-11 刷新，Socratopia APK 实测 + Torto 源码）；本文件只保留 zotero-AI-Butler 相关条目，避免双份基线。

---

## 现状勘察结论（本次实测）

- 资料解析**在 HTTP 请求内同步跑**：`app/services/material_service.py:114-172` `create_material()` → `await asyncio.to_thread(extract_text_isolated, ...)`，上限 `MATERIAL_EXTRACT_TIMEOUT_SECONDS=300`，超时即 `content_status="failed"`。39MB 的 SMT 就卡在这条链上。
- 已有可复用的东西，不用造轮子：
  - `app/services/background_runner.py`：`BackgroundTaskRunner`（有并发上限、同 key 串行、观测计数），但**不跨重启**。
  - `app/models/knowledge.py:208 KnowledgeExtractionRun`、`:740 KnowledgeProjectionOutbox` + `pending` 投影，已有「重启后补做」的先例。
  - `app/services/knowledge_extraction_worker.py`、`knowledge_projection_worker.py`：已有 worker 模式可照抄写法。
- 逐章精读**不存在**：只有单轮 `/deepread`（`app/services/chat_skill_registry.py:71-95`）和 `/mindmap`（:36）。教材正文带 `[第 N 页]` 标记，`app/models/material.py:46 Chapter` 有章节表。
- **后端无图像生成能力**：`app/routers/images.py` 只有 upload/upload-batch；`material_image_service.py` 只做裁切/vision 读取。zen 池 38 个模型里**没有图像模型**。→ 海报必须外部出图端点 + 服务器端排版。
- **无 AI 写权限分级**：`users` 只有 `is_admin`/`is_active`；写操作散落在各 router，AI 工具调用无法区分「查询」与「修改」。
- 测试入口：后端 `pytest`（`backend/tests/`，含 `acceptance/`、`e2e/`）；前端 `npm run test`（vitest）、`npm run build`（tsc + vite）、`npm run lint`。

---

## P-1 课程优先 IA 重构（最高优先级 · 当前主线）

**状态：决策已定（2026-12-11，用户拍板「按建议来，写入计划中最高优先级」）。本文档其余任务全部排在其后。**

三条已定决策（不再讨论）：

1. **「课程」复用 `Goal`**（绑资料 + 当前章 + 每课章数 + 周学习日 + 起止），只在展示层改名与聚合，**不新建 Course 表、零迁移**。
2. **课时包自动生成**：解析完按章自动生成「本课目标 + 3 条要点 + 5 道自测」草稿（一次 LLM 调用/章，走 zen 池免费模型）；精读讲解按需点，不全自动。
3. **首屏只放一门主课大卡** + 一个「下一步」按钮；其余课程折进「我的课程」，不做多课书架首页。

完整蓝图：`docs/plans/2026-12-11-course-first-ia-blueprint.md`（三层：资料 L1 / 课件 L2 / 课程 L3；六屏：今天·课程·课时·资料·复习·教练）。

| 里程碑 | 内容 | 预计 | 验收（手机 412px） |
|---|---|---|---|
| M1 | 入口换位 + 课程层：`/`→`/today`、`/coach` 独立路由、导航改「今天/课程/资料/复习」、`GET /api/courses` 聚合、`GET /api/next-action` | 1.5 天 | 登录首屏是课程卡+今日任务，不再是对话；`/coach` 直达可用；无横向溢出 |
| M2 | 课时页 `/lesson/:goalId/:chapterId`：沉浸阅读 + 本课目标 + 5 题自测 + 完成 → 小结存笔记 | 2 天 | 从课程卡一条龙学完一课，回今天进度 +1 |
| M3 | 复习闭环：到期卡 + 错题进今日页、学完一键制卡、错题次日回访 | 1 天 | 制卡→次日 due→答错进错题→再复习 |
| M4 | 教练随行：课时页悬浮「问教练」抽屉（带书/页/选区），划词不跳走，学后复盘入口 | 1 天 | 学习中途呼出可问且不丢位置 |

M1 完成后即先上手机验收，通过再进 M2；M5 增强项（高亮持久化 / 阅读器全文检索 / 解析队列化 / 大纲侧栏）按需穿插，其中解析队列化仍保留原 P0 的完整验收标准（见下文）。

---

## P1 逐章精读三模式（先做：只碰提示词层，零迁移）

**目标：** `/deepread` 支持 `single | concat | summary` 三档，长教材不再一次性总结。

### Task 1.1 章节切分器
- Create: `backend/app/services/deepread_sections.py`
- 逻辑：优先 `Chapter` 表（按 `material_id` 排序）；无章节时按 `^\[第\s*(\d+)\s*页\]` 与 `第[一二三四五六七八九十百]+章|Ch\s*\d+|^#{1,2}\s` 切；每段带 `page_start/page_end/char_range`。
- Test: `backend/tests/test_deepread_sections.py` — 三个 fixture：有章节表、纯页码标记、markdown 标题；断言段数、页码边界、不重叠不丢字。
- 验证：`pytest tests/test_deepread_sections.py -v`

### Task 1.2 精读编排服务
- Create: `backend/app/services/deepread_pipeline.py`
- `run_deepread(db, user_id, material_id, mode, ai)`:
  - `single`：现有行为，整篇一次。
  - `concat`：逐段调用（每段提示词带「本段页码区间 + 已读要点」），产出按段拼接的笔记。
  - `summary`：逐段产出要点 JSON → 第二次调用汇总成一篇结构化笔记。
  - 预算：`DEEPREAD_MAX_SECTIONS`（默认 12）、单段 `max_chars` 上限、失败重试 1 次，跳过失败段但记录。
- 落库：成品写 `Note`（关联 `material_id`），`meta` 里记 `mode/sections/usage/失败段`。
- Test: `backend/tests/test_deepread_pipeline.py` — 假 AI（返回固定文本），断言调用次数 = 段数（+1 for summary）、笔记非空、失败段被记录。

### Task 1.3 注册 skill + 参数
- Modify: `backend/app/services/chat_skill_registry.py:71-95` — `/deepread` 支持 `/deepread concat`、`/deepread summary`，默认 `single` 保持兼容；提示词说明证据要标页码。
- Test: `backend/tests/test_chat_skill_deepread.py` — 三档解析，非法参数回落 single 并提示。

### Task 1.4 进度与前端
- Modify: `frontend/src/features/coach/Composer.tsx`、`CoachPage.tsx` — 命令补全里给三档；运行中显示「精读第 k/N 段」。
- 后端 SSE：在既有流里发 `{type:"progress", stage:"deepread", done:k, total:N}`（复用现有事件通道，不新增接口）。
- Test: `frontend/src/features/coach/*.test.tsx` 断言进度渲染。

**验收：** SMT 选 concat → 8 段各一次调用 → 笔记含每段要点 + `[第 N 页]` 引用 → 前端进度条走到 8/8；中途 kill 后重跑能跳过已完成段（记录在 `Note.meta`）。

---

## P0 资料解析队列化（解决上传卡死/超时）

**目标：** 上传立刻返回，解析进后台，重启续跑，失败可重试。

### Task 0.1 状态取值扩展
- `materials.content_status` 已 `VARCHAR(20)`，新增取值 `queued` / `extracting`，**无需迁移**；在 `backend/app/models/material.py:29` 注释里登记全部取值。
- 只读检查：`docker exec maieutor-db-1 psql -U ... -c "select content_status, count(*) from materials group by 1"` 确认现网只有 pending/extracted/failed/image。

### Task 0.2 解析 worker
- Create: `backend/app/services/material_extract_worker.py`
- 循环：`SELECT ... WHERE content_status='queued' AND file_path IS NOT NULL ORDER BY id FOR UPDATE SKIP LOCKED LIMIT 1` → 置 `extracting` → `extract_text_isolated`（沿用 300s 上限）→ 成功置 `extracted` 并执行现有「PDF 内嵌图抽取 + 按页插图」段（从 `material_service.py:183-215` 抽成 `_attach_pdf_embedded_images()` 共用）→ 失败置 `failed` 并写 `logger` 摘要（不写库的敏感串）。
- 并发：`MATERIAL_EXTRACT_CONCURRENCY`（默认 2），沿用现有 `_get_extract_semaphore()` 语义。
- Test: `backend/tests/test_material_extract_worker.py` — 假文件 + monkeypatch 提取函数，断言状态机 queued→extracting→extracted；抛错→failed；两个 worker 不抢同一条（SKIP LOCKED 语义用一个 fake 查询断言）。

### Task 0.3 启动钩子
- Modify: `backend/app/main.py` lifespan — 启动时 `asyncio.create_task(worker_loop())`，shutdown 时 cancel + await；同时把启动时残留的 `extracting` 重置为 `queued`（进程被杀留下的悬空态）。
- Test: `backend/tests/test_startup_recovery_materials.py` — 造一条 `extracting`，调 lifespan 启动函数，断言变 `queued` 且被消费。

### Task 0.4 上传路径分流
- Modify: `backend/app/services/material_service.py:114-172` — 文本类（`TEXT_LIKE_EXTENSIONS`）保持同步；其余（pdf/docx/pptx/epub）且 `size > MATERIAL_SYNC_EXTRACT_MAX_MB`（默认 8MB）只登记 `queued`，立即返回。
- Modify: `backend/app/routers/materials.py:895-1010` — 响应体带 `content_status`；新增 `POST /api/materials/{id}/reparse` 便于失败重试（限 owner）。
- Test: `backend/tests/test_material_upload_queued.py` — 20MB 假 pdf → 200 且 `content_status='queued'`，提取函数未被调用；小 txt 仍同步 `extracted`。

### Task 0.5 前端徽标与轮询
- Modify: `frontend/src/features/coach/SourceReaderPanel.tsx:28-40` — 徽标加「解析中」；`frontend/src/features/materials/MaterialsPage.tsx` — 仅当列表含 `queued|extracting` 时 5s 轮询（用现有 query 机制，不新起 timer）。
- Test: vitest 断言徽标文案与轮询开关条件。

**验收：** 传 39MB SMT → 接口 <2s 返回 `queued` → 徽标「解析中」→ 3 分钟内转 `extracted` → 章节/字数与今日一致（268,902 字）；`docker restart maieutor-backend-1` 后未完成任务自动续跑；故意传损坏 pdf → `failed` + `/reparse` 可重试。

---

## P2 每章知识海报（关键决策：文字不交给模型画）

**目标：** 每章生成一张 1080×1440 可保存海报，文字 100% 可读。

### Task 2.1 出图端点探测（先实测再定方案）
- 候选：① 本机/HKVPS 的 grok2api `imagine`；② 本地 ComfyUI；③ 直接不用 AI 图，纯排版 + 教材原图切片。
- 产出：`docs/notes/poster-endpoint-probe.md` 记录：端点、模型名、单张耗时、中文字渲染质量、成本。
- 硬约束：**中文标题/要点绝不由图像模型生成**，模型最多出无文字插图/构图；文字一律服务器端绘制。

### Task 2.2 排版服务
- Create: `backend/app/services/poster_service.py`
- 方案：Pillow 直接绘制（服务器已有 PIL，见 `material_image_service.py:184`），中文字体用系统 `Noto Sans CJK`；版式 = 标题 + 3–5 条要点（来自 P1 的章节要点）+ 页码角标 + 可选 AI 插图占位。
- Test: `backend/tests/test_poster_service.py` — 生成后断言尺寸 1080×1440、文件 <1.5MB、像素采样证明有文字墨迹（复用之前 canvas 的 dark-ratio 思路）。

### Task 2.3 接口与存储
- Create: `backend/app/routers/posters.py`（或并入 `materials.py`）— `POST /api/materials/{id}/poster?section=N`；成品落 `material_assets`，返回 URL；`GET` 幂等返回已有。
- Test: 200 + URL 可 `GET` 回原图；非 owner 403。

### Task 2.4 前端
- Modify: `frontend/src/features/materials/MaterialReader.tsx` — 章节菜单加「生成知识海报」；长按/下载保存；移动端浅色主题下按钮自带底色（遵循既有 UI 约束）。

**验收：** SMT 第 3 章 → 出一张海报 → 手机可存 → 文字在 412px 缩略下仍可读；同一章重复调用不重复生成。

---

## P3 AI 写权限三级（AI 真能改数据前的护栏）

**目标：** `readonly | confirm | manage` 三档，默认只读；子 agent 不可提权；全量审计。

### Task 3.1 数据模型
- Create: `backend/app/models/ai_permission.py` — `ai_permission_settings(user_id PK, mode, updated_at)`、`ai_pending_actions(id, user_id, tool, args_json, status, created_at, decided_at, result_json)`、`ai_action_log(id, user_id, tool, args_digest, before_json, after_json, approved, created_at)`。
- 迁移：`alembic revision -m "ai permission levels"` + `run_migrations.py`。
- Test: `backend/tests/test_ai_permission_models.py` 建表/唯一约束。

### Task 3.2 守卫与装饰器
- Create: `backend/app/services/ai_permission.py` — `resolve_mode(db,user_id)`（默认 readonly）、`@requires_ai_permission("write")`：readonly → 抛 `PermissionError` 转 403 文案；confirm → 写 `ai_pending_actions` + 返回「待确认」；manage → 直接执行并写 `ai_action_log`。
- 写操作清单：资料删除/重命名、笔记创建修改、闪卡生成、课程排期调整（逐个套装饰器，先做资料与闪卡）。
- Test: 三档 × 允许/拒绝矩阵，断言 pending 行与审计行数量。

### Task 3.3 确认流
- Modify: 既有 SSE 通道 — 推 `{type:"pending_action", id, tool, summary}`；新接口 `POST /api/ai/actions/{id}/approve|reject`。
- 子 agent：`agent_service.py` 内一律强制 `readonly`（不可提权），仅主会话可 confirm/manage。
- Test: 批准后执行且 `ai_action_log.approved=true`；拒绝则不执行；过期 24h 自动 expired。

### Task 3.4 前端
- Modify: `frontend/src/features/settings/sections/` 新增「AI 权限」三档单选 + 说明；`CoachPage` 渲染待确认卡片（允许/拒绝）。
- 重启回落：lifespan 里把 `confirm` 保持、`manage` 回落 `confirm`（可选，先不做，记录在 issues）。

**验收：** readonly 下让 AI「删掉这本资料」→ 明确拒绝且不改库；confirm 下弹卡片，点允许才执行，审计有 before/after；重启后模式仍为设置值但子 agent 仍只读。

---

## 执行顺序与工作量

| 阶段 | 内容 | 预计 | 前置 |
|---|---|---|---|
| **0** | **P-1 课程优先 IA（M1–M4）** | **5.5 天** | **无（当前主线，决策已定）** |
| 1 | P1 逐章精读 | ✅ 已完成（2026-12-10 上线） | — |
| 2 | P0 解析队列 | 1 天 | 无（与 M1–M4 无冲突，可并行穿插） |
| 3 | P2 海报 | 1 天 | P1 的章节要点（已具备） |
| 4 | P3 权限 | 1.5 天 | P0/P1 的写操作点已定型 |

**理由：** P-1 决定「用户第一眼看到什么」，是产品结构问题，必须先于所有功能增强；P1 已完成不再占位；P0 动上传链路，需要完整回归（上传/解析/内嵌图/RAG ingest），可在 M1 验收后并行；P2 依赖章节要点（已具备）；P3 面最广、牵涉所有写操作，放最后避免反复改。

## 护栏

- 每步先 `git status` 快照，只 add 本次涉及文件；未提交的 PDF/RAG 改动保持不动。
- 每个 Task 完成后跑对应 `pytest` / `vitest`，贴真实输出；不通过不进入下一步。
- 后端重建：`cd /root/Maieutor && docker compose build backend && docker compose up -d --no-deps backend`（后台跑，勿前台超时）。
- 手机验收用 412×915 安卓 UA + headless Chromium（既有 `mt-*.cjs` 脚本）。
- commit/push/部署等用户批准。


---

# 增补：原件 PDF 阅读器（对照外部建议逐条核过）

外部建议里的方案，对照本仓库现状逐条核对结果（2026-12-10 实测）：

| 建议 | 现状 | 结论 |
|---|---|---|
| HTTP Range 分片加载 | **已做**：`PdfCanvasViewer.tsx` 探针 + `rangeChunkSize:1MB` + `disableAutoFetch` + `disableStream:true`；实测 3.52MB / 38.51MB（省 91%），4 个 206 分片 | 已完成 |
| 默认「适应宽度」 | **已做**：进入阅读自动 100% 贴合容器；412px 下 `stageScrollW=412`、零横向溢出 | 已完成 |
| 全屏沉浸 | **已做**：`data-immersive`，铺满 412×915，底部悬浮胶囊 `298×46` | 已完成 |
| 用 PDF.js 官方 `viewer.html` 整体替换 | **不建议**：会丢掉 AI 划词胶囊、关联资料、笔记回流、沉浸模式，等于把产品护城河换成一个通用控件 | 不采纳（只借「大纲/缩略图/内查找」三个功能） |
| EmbedPDF（PDFium WASM） | 实测 `@embedpdf/core@3.6.0`、Apache-2.0、2026-12-04 更新、核心包 1.4MB 未压缩；能力确实强，但需重写全部集成，且 WASM 在安卓 WebView 上内存/兼容性未知 | 不迁移；留作 canary 实验，不动生产 |
| react-pdf-highlighter | 实测 npm 最新 `8.0.0-rc.0`、**2024-09 之后无稳定版**（2 年停滞）、MIT | 不引入；**抄它的坐标思路**（下述 C） |

## 真正还缺的四件事

### A. 阅读器内全文检索 + 命中跳页（1 天）
- 现状：`/api/materials/search` 是**跨资料的语义检索**（`RetrievalRouter`），阅读器内没有 Ctrl+F 式检索。
- 做法：`PdfCanvasViewer` 内对已加载页 `getTextContent()` 缓存 + 逐页 `indexOf` 匹配，命中列表给「第 N 页 · 前后文 40 字」，点击跳页并在 textLayer 上叠 `<mark>`。
- 大文件策略：先搜已 fetch 的页，再按需后台逐页索引，命中数实时增长（不阻塞交互）。
- Test: `PdfCanvasViewer.test.tsx` 断言搜索命中的页码、`<mark>` 数量、空结果文案。

### B. 划词高亮持久化（1.5 天，学习核心）
- 现状：划词只弹「解释 / 追问」，**不留痕、不入库、换设备就没了**。
- 后端：新表 `material_highlights(id, user_id, material_id, page, color, rects_json, text, note_id NULL, created_at)`；`POST/GET/DELETE /api/materials/{id}/highlights`。
- 前端：`range.getClientRects()` → 除以页面 canvas 尺寸 → 归一化 `[x,y,w,h]` 数组（跨设备/缩放稳定）；渲染层按 `page` 绝对定位半透明色块；点色块可「写笔记 / 问 AI / 删除」。
- 与 P1 联动：高亮区间可直接作为 `/deepread` 的输入段。
- Test: 后端 owner 隔离 + 越权 403；前端「切页再回来色块仍在」+ 缩放 100%/150% 位置不漂。

### C. 线性化预处理（0.5 天，收益有限，别夸大）
- 现状：本机**无 qpdf/mutool/pdftk**，需 `apt install qpdf`（aarch64 有包）。
- 真实收益：range 已生效的前提下，线性化主要省「xref 与第 1 页对象在文件尾部」导致的 1–2 个额外往返，按 200ms RTT 估算 **约 0.2–0.6s**，不是网络文章说的「彻底消灭白屏」。
- 做法：上传后异步跑 `qpdf --linearize 原件 缓存/{id}.linear.pdf`，阅读器优先读缓存件，原件保留不动（不改 `file_hash`、不动 RAG 源）；失败回落原件。
- Test: 生成件页数与原件一致、首屏耗时对比记录。

### D. 大纲侧栏（0.5 天）
- 用法：`doc.getOutline()` → 折叠树，点击跳页；无 outline 的教材回落到 `chapters` 表生成的「章 → 页码」。
- Test: 有/无 outline 两条路径渲染。

## 优先级
B（高亮持久化）→ A（全文检索）→ D（大纲）→ C（线性化）。
理由：B 是学习软件留存核心且与现有划词胶囊天然衔接；A 是 460 页教材的硬需求；D 依赖现成 `chapters`；C 收益最小、要装系统包，放最后。


---

# 增补二：图文混排现状核对（2026-12-10 实测）

外部建议「后端只做了纯文本提取、图片全丢」在**本仓库不成立**，但存在一个更隐蔽的真缺陷。

**更正（同日实测）**：上面这些"已经做了"的代码确实存在，但 PDF 内容一律走纯文本分支（`MaterialReader.tsx` 的 `isMarkdown` 不含 `'pdf'`），所以插图 refs 只以字面文字出现，等于没生效。已修：PDF 含结构化标记时按 markdown 渲染 + 逐行硬换行；图片上限 40→1200 且支持分页批抽。M9 实测 40→795 张，页 12–455，DOM 里字面 `![...](pdf_images...)` 归零。

## 已经做了的（不要重做）

- **图片抽取**：`backend/app/utils/file_extract.py:99 extract_pdf_embedded_images()` 用 pypdf 遍历每页 `page.images`，存到 `material_assets/{id}/pdf_images/p{页}_img{n}.{jpg|png}`，带 sha256 去重、`min_dimension=80` 过滤、`MAX_IMAGE_PIXELS` 保护、防符号链接。
- **原位插入（页级）**：`material_service.create_material()` 解析后按 `[第 N 页]` 切块，把该页图片以 `![第 N 页插图 k](pdf_images/pN_imgK.png)` 追加到该页文本块末尾。
- **URL 重写**：`material_image_service.rewrite_material_image_links()` → `/api/materials/{id}/assets/...`，前端可直接加载。
- **前端自适应 + 灯箱**：`ui/prose.module.css:191 .prose img{max-width:100%;height:auto;display:block;margin:.75rem auto}`；`ui/Prose.tsx:375` 图片 `loading="lazy"` + `cursor:zoom-in` + 点击开 `ui/ImageLightbox`。
- **EPUB**：`file_extract.py:233 _extract_epub()` 已支持，无需 pandoc 绕路。

## 真缺陷（实测数据）

`extract_pdf_embedded_images(..., max_images: int = 40)` 有**硬上限 40 张，且达到上限直接 return，不再扫后面的页**。

实测 SMT 主教材（material 9）：

| 指标 | 实测值 |
|---|---|
| 页数 | 460 |
| 含图页数 | 413 |
| PDF 内图片 XObject 总数 | **1,517** |
| 已抽取 | **40**（2.6%，且只覆盖前几十页） |
| 其余三本 | material 5:14、6:3、7:32 |

→ 用户体感「图全没了」的真实原因：**460 页的书只有前 40 张图被抽出来，第 100 页之后一张都没有**。

## 修复动作

### F1. 解除 40 张上限，按页分批抽（P0，0.5 天）
- Modify: `backend/app/utils/file_extract.py:99` — `max_images` 默认改 400（或 `settings.MATERIAL_MAX_EMBEDDED_IMAGES`），并加 `page_from/page_to` 分页参数；`seen` 去重保留；每张继续 `min_dimension` 过滤（PDF 里大量 1×1 蒙版/装饰位图会被滤掉）。
- Modify: `backend/app/services/material_service.py:183-215` — 抽图改为分批（每 50 页一次），插入逻辑不变。
- 重跑存量 4 本：`POST /api/materials/{id}/reparse`（P0 任务里新增的接口）或一次性脚本。
- 验证：material 9 → `ls pdf_images | wc -l` 应达到数百张；`GET /api/materials/9/assets/pdf_images/p200_img1.*` 能取图；前端翻到第 200 页附近能看到图。

### F2. 段级原位（可选，2 天）
- 只有换 PyMuPDF 才能拿到 `page.get_image_rects()` 与文本块坐标，才能把图插到**段落之后**而不是整页末尾。
- 成本：新增 `pymupdf` 依赖（约 20MB wheel，aarch64 有构造好的包）；重写图片抽取 + 注入位置计算；RAG 的 `content_hash` 会变 → 需重 ingest。
- 收益：双栏教材的图与段落对得上。**建议等 F1 生效后再看用户反馈决定**。

### F3. 表格与公式（不做）
pymupdf4llm / Docling 对拍平的表格确实更好，但会把 `content` 全量重写、RAG 全部重跑，收益只在个别页。记入 issues，暂不排期。

### 不采纳
- **pandoc/docx→epub 路线**：没有 docx 原件，且 EPUB 已原生支持。
- **换 View 层**：`max-width:100%` + 灯箱 + lazy 已具备，无需引入 Viewer.js/PhotoSwipe。
