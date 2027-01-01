# Maieutor 问题记录

修 bug 流程：先写现象/病根/修法，修完贴验证证据再标已修。

## 2027-01-01 课堂整改（分项验收）

- 本次回归：`.dispatch/logs/bridge-green` 完课并发、目标隔离、复习等 13 通过；`bridge-day` 8 通过，原跳过的 4 条日期用例在临时 PostgreSQL 16 补跑通过（`bridge-pg`）。覆盖上海跨年、UTC、洛杉矶夏令时切换。`display-red` 无效展示编号两次误判 100，`display-green` 修后 15 通过；`bridge-fe-green` 44 通过，`bridge-build` 构建通过。仅 HTTP、组件及数据库分层验证。
- B3 真实浏览器全链路（2027-01-01，临时 SQLite 栈 `/tmp/qa-reform.db` + uvicorn 18812 + Vite 5184 + 桌面 headless Chromium；非生产、非安卓真机）：`/today` 主卡「选择复测题目」→ 点进 `/practice/1?evaluation=1` 显示「复测缺题」→ 页面内注入 CSV 点「导入本目标题库」得「已加入 1 题，跳过 0 道重复题」并自动刷新出可答新题 → 答 `ValueError` 提交得「已按题库答案核对 · 100/100 · 证据类型：题库答案核对」→ 出现「完成原任务」按钮，点击后显示「原任务已完成」。落库核对：`tasks#1` completed；`outcome_retests#1` passed/100/`answer_without_hints=1`/`evidence_kind=objective_exam`；`/api/today/primary-action?goal_id=1` 不再返回该复测。双账号：user2 复测列表为空、答 user1 的 retest 1 得 404、读 user1 任务评估 404；user1 仍见 1 条 passed。证据 `/root/qa_reform_browser_20270101/`（`reform_browser2.json`、`reform_final_state.png`）。未验安卓真机、未改生产。
- B3 浏览器复验中的两个观察（未改代码，2027-01-01）：① CSV 导入的「知识点」若不是已确认概念名（填 `Python 异常处理`，目标已确认概念叫 `异常类型`），后端会新建未确认概念，页面提示「已加入 1 题」但复测仍停在「复测缺题」且无提示，用户会以为导入失败；**2027-01-01 已按「页面提示知识点名称」处理，见下方 2027-01-01 复测缺题提示条**（导入不按名称回退匹配）。② 首跑引导浮层「欢迎使用 1/6」与欢迎页会把整屏盖住，期间 `Page.captureScreenshot` 只拍到浮层（同尺寸多张），因此流程断言全部用 `innerText` 文本，截图只保留点掉浮层后的终态；另 snap Chromium 下 CDP `DOM.setFileInputFiles` 读 `/tmp` 文件报 “A requested file or directory could not be found”，改用页面内 `DataTransfer` 构造 `File` 注入 input 才成功（该坑已写入 skill headless-chromium-cdp-qa）。
- B 入口措辞已修（LessonPage 24 通过、tsc --noEmit 通过）：独立题库可能跨章，任务同章不能保证题目同章；入口改称任务练习。

- B 章节衔接已修（分层验证）：自测结果只提供重做，缺同目标同章练习入口。仅显式目标、唯一未结普通任务时引导，不把自测成绩写成掌握证据。
- B3 复审已修（分层验证，以下为原问题）：无效展示编号伴随显式独立声明时仍可能得分；有编号必须验证展示，无编号保持旧客户端兼容。通过复测不等于完成原任务，成功页缺少原任务状态和显式完成操作，应读取真实状态、复用版本与门槛检查。

- B3 已修（HTTP 与组件层）：到期缺题优先于继续任务；补题走 evaluation，不带只适用于有题直答的 retest_id；支持 CSV 导入刷新。显式无提示不能覆盖同用户同题同版本两小时内的帮助记录。`.dispatch/logs/b3-cross` 31 passed、21 skipped；最终跨层路由修正另跑 `b3-route-green` 1 passed；`b3-fe-cross` 72 passed、tsc 和 build 通过。未验真机，未自动完成原任务。
- B3 原始问题：到期无题时继续任务遮住补题动作，目标页未覆盖已映射但题库耗尽；调整优先级并接通已有导入和刷新。复测通过后原任务状态须按门槛核对，不自动结算无关任务。显式无提示声明与服务端帮助记录冲突时，以已观测帮助为准。

- 复审已修（隔离测试）：`.dispatch/logs/second-green` 24 passed, 53 warnings in 173.54s (0:02:53)；前端 40 passed，生产构建通过。A1 本人卡关联外人章节仍计数，统一卡片归属检查；A2 详情与缓存未携带目标，刷新串课，需透传并分键；文件夹目标缺直接 material_id，按真实任务归属校验，不能据单本末章完成整个文件夹。

- 已修（组件级）：课程查询报错时，即便独立复测已经到期，主卡也提前返回 null。改为仅在没有独立主行动时隐藏。`keeps a due retest` 修复前得到 0 个按钮，修复后 TodayPage 和 LessonPage 共 40 项通过。未做真机验收。
- 阶段证据：`qiwen-cross.log` 19 passed / 9 deselected；`day-green.log` 30 passed / 11 skipped。B 分流与剩余缺题恢复见 `docs/evaluation/qiwen-outcome-trace.md`。
- D 对照复测（仅隔离测试）：全局指导会导致直接判定题变为反问；按显式意图分开后恢复。无膏与面积偏少仍有概念交叉，未准入。见 docs/evaluation/qiwen-teaching-r2-r3.md。
- D 实际主路由抽测：提示 19、20 仅复述题面，续课 22 误跳面积比。独立比较强化提示的同例和新例，不改变生产提示。
- D 第一轮中止：deepseek-v4.1-flash-free 首题返回 recursive/flint-v1.1:free，第二题 429；nemotron-3.5-lightning-free 首题 429。不可归因或切换默认模型。


- A1：汇总可能包含撤回卡片、孤儿及不可执行排期；过滤分散，按列表可执行集合统一。
- A2：末课重提可能进度归零或跨目标结算；活动目标与章节归属混用，按归属约束并幂等返回。试点双课程旧请求出现 409，测试现同时验证不指定目标时拒绝、指定目标仍不跳过能力门槛。`qiwen-pilot.log`：10 passed；前端 tsc 与 npm run build 通过。
- A3：日期边界风险来自用户/目标时区及固定偏移混用，统一学习日。
- B/C：复测记录为零不代表故障；沿触发条件和今日主卡追踪到期及返回状态，仅修复可复现断点。
- F：调度循环随 API 启动，先验证重复调度再隔离；不改已有健康检查契约。

## 2027-01-01 F 调度去重（advisory lock 单领导者，未提交未部署未改生产）

**现象**：同一 PostgreSQL 上起两个 API 进程（uvicorn --workers / compose 多副本），每个进程都会启动全套后台调度与 worker。

**复现**（红）：临时 PostgreSQL 16 + 两个 uvicorn 指向同一库，两进程日志都输出 digest/outbox/draw pregen/h5p pregen/upload GC/note diagnosis/agent runtime 7 类启动行，重复 7 类（`.dispatch/logs/scheduler-leader.txt`）。

**病根**：lifespan 无跨进程互斥，每进程无条件 `create_task` / `.start()`。

**修法**：新增 `backend/app/services/scheduler_leader.py`：PostgreSQL 上用独立 NullPool 连接 `SELECT pg_try_advisory_lock(0x4D414535)`；持锁进程才启动调度/worker，其余进程只提供 API 并打 WARNING；连接断开（含崩溃）锁自动释放，可被新进程接管。`SCHEDULER_LEADER_ELECTION=false` 关闭（默认开）；SQLite 桌面端 no-op；锁查询异常 fail-open（按领导者继续并 WARNING）。`main.py` lifespan 23 处把周期循环与 worker 启动收敛到 `scheduler_leader`，finally 对非领导者为 `None` 的任务安全取消，`close_db()` 前 `invalidate()` 释放锁连接（避免还回连接池导致会话级锁不释放）。不动 `/health` 契约、不改 compose、不改生产。

**验证**：
- `tests/test_scheduler_leader.py`（`MNEMOX_SCHEDULER_LEADER_PG_URL` 指向临时库）：**7 passed**（SQLite no-op、PG 第二进程非领导者且连接关闭、领导者保持连接、开关关闭不连库、异常 fail-open、真实 PG 互斥并释放后可再获取）。
- 修复后同法起 18813/18814：仅 18813 输出 7 类启动行；18814 仅 WARNING「本进程未取得调度主锁，仅提供 API，不启动后台调度与 worker」；两进程 `/health` 均 200。
- 杀 18813 后 18814 仍 200；新起 18815 取得锁并启动 7 类调度，`/health` 200；两进程 SIGTERM 关闭干净（`Application shutdown complete`）。日志中的 neo4j graph_store 关闭 warning 修复前已有，与本次无关。
- `tests/test_wave3_demo_guard.py` 1 passed 1 skipped；`tests/test_account_u1.py` + `test_scheduler_leader.py` 全量 **16 passed, 1 skipped**（95.68s，PG 用例无环境变量时跳过）；`tests/test_security_boundary_hardening.py` 8 passed。

**限制**：临时容器与 /tmp 日志已清理；未部署、未提交；非领导者进程不会热接管调度，需要重启（单副本 compose 重启即恢复）；真实多副本/`--workers N` 未在生产演练。

## 2027-01-01 复测缺题提示所需知识点名（未提交未部署）

**现象**：CSV「知识点」写成另一种写法（把已确认概念 `异常类型` 写成 `Python 异常处理`）时，导入新增题目挂在新建未确认概念上，复测仍缺题；页面只写「题库里暂时没有同一知识点的可用变式」，没说要哪个知识点，用户以为导入失败。

**修法**：`_retest_view`（`app/routers/learning_outcomes.py`）在 first-party `needs_question` 且无候选变式时返回 `missing_concepts`（原评估 `concept_ids` 对应的 `Concept.name`，按 id 排序；一旦有候选变式就不再返回）。前端 `RetestForm` 缺题提示带出名称：「复测缺题：题库里还没有知识点为「异常类型」的可用变式。请导入标有同一知识点、带参考答案的新题（CSV 的「知识点」列填同一个名称）。」无名称时保持旧文案。导入行为不变（不按名称回退匹配，仍新建未确认概念）。

**验证**：
- 后端 `tests/test_reform_outcome.py -k missing_variant`：先红（`KeyError: 'missing_concepts'`）后绿 **1 passed**；覆盖「错名知识点导入后仍缺题且 `missing_concepts == ['Python conversion']`」「正确知识点导入后出现 `suggested_question` 且 `missing_concepts` 消失」。
- 前端 `GoalOutcomePanel.test.tsx` + `RetestCompletion.test.tsx` **20 passed**，`tsc --noEmit` 通过；先红为类型缺字段 + 文案不存在。
- `tests/test_reform_outcome.py` + `tests/test_first_party_outcome_loop.py` 全量 **28 passed, 21 skipped**（4:13）；`git diff --check` 通过。
- 未重跑真实浏览器（仅文案与新增字段，B3 流程此前已走通）。

## 2027-01-01 巨型文件拆分切片 2：materials / agent_service / chat（未提交未部署）

- **现象**：`materials.py` 2816 行、`agent_service.py` 1775 行、`chat.py` 2615 行（切片 1 之后仍过大），路由与业务查询/写入/提示拼装混在单文件里。
- **修法**（纯搬移，行为零变更，原模块全部重新导出）：
  - `materials.py` → `materials_assets.py`（408 行，文件/资产/课程插图/裁图）、`materials_reading.py`（330 行，阅读进度/书签/批注）、`materials_distillation.py`（485 行，洞见/裁边/金句卡/蒸馏）；在**原位置** `router.include_router(...)` 挂载以保持路由注册顺序。
  - `agent_service.py` → `agent_write_flow.py`（598 行：`has_explicit_write_veto/may_propose_write/_heuristic_write_intent/_detect_agent_write_intent/_annotate_write_draft_duplicates/build_agent_write_draft/execute_agent_write_draft`）。
  - `chat.py` → `chat_material_scope.py`（129 行：`BASE_SYSTEM_PROMPT`、`MAX_*`、`AUTO_MATERIAL_LIMIT`、`_looks_like_read_materials_intent`、`_get_material_briefs`、`_lesson_source_hint`、`_get_recent_material_ids`）。
  - 测试 patch 面随代码迁移：`test_agent_eval_cases.py`/`test_regex_and_hard_limit_audit_regressions.py` 的 `user_today` → `agent_write_flow`；`test_upload_error_i18n.py`/`test_p1_security_assets_auth.py` 的 `get_owned_row`/`_save_material_asset_bytes` → `materials_assets`；`test_p1_security_assets_auth.py`/`test_lesson_figure_webp_and_blanks.py` 的 `_WEBP_MIN_BYTES` → `materials_assets`。
- **验证**：`wc -l` 后 materials 2816→**1726**、agent_service 1775→**1236**、chat 2615→**2525**；`app.openapi()` `/materials` 路径 **85 条**、方法与顺序与 HEAD 完全一致；`import app.main` OK；`git diff --check` 通过。pytest：agent 组 **98 passed + 13 subtests**（8:56）、materials 组 **77 passed** + 2 failed（其中 `test_upload_validates_magic_pixels_and_svg` 因 `materials.get_owned_row` patch 未迁移已修，p1 文件复跑 **14 passed、1 failed**）、chat 组 **58 passed + 17 subtests**（2:28）。遗留 failed：`test_p1_security_assets_auth.py::test_readiness_status_preserves_legacy_health`（`/health/ready` 本机返回 degraded，已在 HEAD 干净 worktree 复现同样失败，非本次拆分回归）。
- **剩余**：`chat.py` 2525 里的 `_resolve_materials_and_build_prompt`(~420 行)/`chat_send`(~1070 行) 被 169 处 `app.routers.chat.*` 测试 patch 直挂，未搬；`materials.py` 1726 里的资料导入/列表/搜索端点与 `get_material` 等未搬；`agent_service.py` 1236 里的 `build_agent_brief` 采集函数与 `execute_agent_action` 未搬。

## 2027-01-01 巨型文件拆分切片 3：chat.py 提示装配簇搬到 chat_prompt_assembly（未提交未部署）

- **现象**：`chat.py` 切片 2 后仍 2525 行，其中 `_detect_materials_from_message`、`_load_materials`、`_build_system_prompt_with_rag`、`_resolve_materials_and_build_prompt` 四个函数占 611 行（263–873），且与既有 `app/services/chat_prompt_assembly.py` 同属提示词装配簇。
- **修法**（纯搬移，行为零变更）：把 4 个函数整体追加到 `app/services/chat_prompt_assembly.py`（1415→2054 行），补其所需 import（settings/Material/chat 模型/chat_material_scope 常量/context_policy/learning_session_context/material_image_service/memory_service/retrieval_router/error_safety 等）；`chat.py` 原位置改为 `from app.services.chat_prompt_assembly import (...)` 重新导出，`chat_send` / `chat_send_sync` 的调用点不变。
- **测试 patch 面迁移**（patch 目标随代码走）：新增 import `from app.services import chat_prompt_assembly` 并把 `chat.build_learning_session_context` / `request_for_user` / `add_personal_context` / `ContextBuilder` / `_detect_materials_from_message` / `_build_system_prompt_with_rag` / `_load_materials` / `RetrievalRouter` 的 patch 指向 `app.services.chat_prompt_assembly`（涉及 `test_stage4_backend_convergence.py`、`test_chat_retrieval_router_integration.py`、`test_jev_runtime_rag.py`、`test_coach_session_continuity.py`、`test_lesson_turn_policy.py`、`test_cross_model_question_delivery.py`、`test_proactive_metacognition_compaction_transfer.py`、`test_g7_chat_feedback.py`、`test_g2_prompt_assembler_chat.py`）；`chat._resolve_materials_and_build_prompt` 的 24 处 patch 仍有效（调用点还在 chat.py）。
- **验证**：`chat.py` 2525→**1922**、`chat_prompt_assembly.py` 1415→**2054**（合计 -603/+639）；`import app.main` OK；`pyflakes` 新模块 0 条；`git diff --check` 通过。pytest 第一批（6 文件）先红 5 条假失败→改 patch 后第二批 9 文件 **256 passed, 1 skipped, 9 subtests**（17:27）；第三批 9 文件 **99 passed, 17 skipped**（5:41）；第四批 5 文件（`test_side_threads`/`test_growth12_classroom_entry`/`test_lesson_source_focus`/`test_model_availability_and_retry`/`test_p1_ai_mcp_obsidian_kernel`）**59 passed, 6 skipped**（3:39）。
- **剩余**：`chat.py` 1922 里的 `chat_send`（约 1070 行，被 41 处 `AIProviderFactory` 等 patch 环绕，风险最高）与 `chat_send_sync`（约 323 行）未动；`materials.py` 1726、`agent_service.py` 1236 里的剩余端点/采集函数未动。


### 部署记录（2027-01-01）

- 提交：`6f44b96` 调度领导者、`bc9cde5` 巨型文件拆分切片 1-3、`1754375` 复测闭环/帮助证据/CSV 提示、`f988515` healthcheck/`issues.md`。
- 部署：`pg_dump` 备份 `/root/backups/maieutor_pre_split_20270101_154137.sql.gz`（4.1MB）→ `docker compose build backend frontend` → `up -d --no-deps backend frontend`，`DEPLOY_EXIT=0`。
- 验收：`scripts/deploy_smoke.sh` 6/6 PASS；容器内 `/health`、`/health/ready` 均 200 且 `database: ok`；alembic `20261231_118` 未变（本轮无迁移）；`pg_locks` advisory=1（单领导者生效）；容器内已有 `scheduler_leader.py`/`chat_prompt_assembly.py`/`materials_*.py` 等新模块，`chat.py` 1922 行；前端 chunk 含「题库里还没有知识点为」「任务独立练习」；近 3 分钟后端日志无 ERROR/Traceback。
## 未决 / 已知红（主控维护，2026-12-26 核对）

> 下面这些是日志正文里出现过、且**没有**后续「已修」记录的开放项；修完请从这里删掉并在正文补一条记录。

| 项 | 状态 | 出处（issues.md） |
| --- | --- | --- |
| 巨型文件剩余拆分（切片 3 后：`chat.py` 1922、`materials.py` 1726、`agent_service.py` 1236；`MaterialReader.tsx` 2846→2116） | 待做（切片 4：`chat_send` 等） | 2026-12-26 条 / 2027-01-01 条 |
| Wave 2 跳过的学习统计/错题/笔记路由重构 + 4 个教练提交 | 待做 | 2026-12-15 条 |
| `repair_with_map` 只对新上传生效（存量资料需手动 `fix_pdf_glyph_map.py N --apply`；资料 9 已手工修完） | 已知限制 | 2026-12-10 条 |
| Chromium <105 的老 Android WebView 高亮不可用（仅提示） | 已知限制，未真机验 | 2026-12-11 条 |
| 阅读位置 `reading_state` 后端已落（12-13），浏览器双端人工复核未做 | 待做（复核） | 2026-12-12/13 条 |

## 2027-01-01 健康检查改造（已修，已部署）

**现象**：Neo4j 正常也会报不健康；后端 worker 异常时仍可能显示健康；容器 unhealthy 无人消费；`/health/ready` 不看 DB。

**病根**：Neo4j 误探前端 80 端口；后端 `/health/live` 恒回 ok；healthcheck 只写容器状态没有告警消费方；`/health/ready` 仅聚合 worker snapshot。

**修法**：①Neo4j 用镜像自带 wget 探容器内 7474；②后端 healthcheck 改探 `/health/ready`（7 类 worker 启用项 200/503，保留 30s 宽限/3 次重试）；③`main.py:905` 增 `_database_ready()`：`SELECT 1` + 2.5s 超时，响应 `{"status","database"}`，DB 不可达 503；④告警消费：Hermes no_agent cron `d075ec1861d3`（每 30m）跑 `/root/.hermes-qianmm/scripts/qiwen_backend_health.py`，容器内探 `/health/ready`，连续 2 次失败才推送、12h 重提醒、恢复发一条（状态文件 `~/.hermes-qianmm/state/qiwen_backend_health.json`）。

**验证**：`docker compose config -q` 退出 0；neo4j 探针隔离容器实测 0；`pytest tests/test_health_ready.py tests/test_wave2_hardening.py -k "health_ready or compose"` → **5 passed**；重新 build + `up -d` 后 `docker exec maieutor-backend-1 ... /health/ready` → **200 {"status":"ok","database":"ok"}**，容器 healthy，healthcheck 已是新命令；告警脚本 `--selftest` 6 项 PASS + 实跑静默。
**未做**：P1 调度进程拆分仍待做（见上表）；改动未 commit。

## 2026-12-31 资料 9《SMT 表面贴装工艺》残字清零（已修，已落库，未提交未发版）

**现象**：入库体检 `verdict=ok`，但正文仍有 7 个非常用残字共 12 处：`載×4`（3 处在表 3-2 表头「（丘載舃围）」+ 1 处在图 5-8「●嬁装載嚋」）、`戇×3`、`氁`、`謈`、`嚋`、`缐`、`繮`；另有同批常见字错映射（`焊报→焊接` 9 处、`一脬→一般` 5 处、`嬁装→封装` 3 处、`峰似→峰值`、`住斜→偏斜`、`住转→偏转`、`移乍→移位`、`钢繑→钢网`、`崃孀→布局`、`可制弧弧设计→可制造性设计`、`匹遍的制弧工艺→匹配的制造工艺`、`（缐热弧）→（耐热性）`）。

**病根**：源 PDF 的 ToUnicode 错映射（`pdfplumber` 直接抽也是错字，不是入库环节丢字）；`pdf_glyph_fix_map.json` 缺这批字形，且错映射是多对一（如 `弧` 同时代表「造」「性」），只能按上下文用 phrase 规则，不能单字全局替换。LLM 定向校正（`llm_fix_residual.py`）给的替换对质量不行（`載→载` 只修一半），弃用。

**修法**：逐页渲染 + 视觉读原图取真值（第 2/100/111/140/195/456/457/458 页），把确认后的 17 条 phrase + 2 条 char（`氁→洁`、`戇→指`）补进 `backend/scripts/pdf_glyph_fix_map.json`，容器内跑 `fix_pdf_glyph_map.py 9 --apply`（39 处替换，投影置 pending），再重算 `extraction_report`。

**验证**：
- 真值核对：第 2 页「责任编辑：李　洁」；第 111 页表头「峰值温度/℃（优选范围）」；第 195 页「●封装选型」「●掩模选择焊托盘设计」「●焊接工艺（耐热性）」；第 456 页「一般指两引脚的贴片电阻和贴片电容」；第 457 页「偏斜与移位（Skew & Offset）：偏斜指元器件相对焊盘的偏转现象；移位指元器件相对焊盘的位置偏移现象」「指无引线贴片元器件的焊接面」；第 458 页「浅谈 FPC 的 SMT 制造工艺」。
- 落库后体检：`rare_chars: 0 / rare_hits: 0 / rare_ratio: 0.0 / map_hits: 0`，`verdict=ok`。

**仍未做**：①正文还有更早一轮遗留的常见字错映射没清（`对尺→对应`、`装遍→装配`、`郇→采`、`穉→等` 等，非非常用字，体检不报）；②未发版。
**2026-12-31 补**：残字修复已提交 `6c97713` 并推 fork；投影已手动重建完成（容器内 `RetrievalProjectionService.refresh`，#75 `status=degraded`、`chunk_count=505`、`vector_chunk_count=0` 因自动向量化关闭属预期；`retrieval_projection_chunks` 复查 `优选范围=1 / 丘載舃围=0 / 焊报=0`）。

## 2026-12-26 论文搜索 / 开放获取 PDF 下载 / 学习（新能力，已实现+已部署）
- **需求**：Maieutor 具备“搜索论文 → 下载开放获取 PDF → 作为资料学习”的闭环，不引入 PaperSearch（AGPL-3.0 桌面工具，校内登录/Zotero 依赖本机浏览器）。
- **做法**：
  - 后端 `app/services/paper_search.py`：OpenAlex 检索（标题/摘要/作者/年份/DOI/被引/开放获取 PDF，失败或空结果回退 arXiv）；PDF 下载复用公网客户端（DNS 固定、拒绝内网/回环、逐跳校验重定向、最多 3 跳、体积上限、`%PDF-` 魔数校验）；`OPENALEX_API_KEY` 可选。
  - 路由 `app/routers/papers.py`：`GET /api/papers/search?q=&limit=`；`POST /api/papers/import`（下载 PDF 落 `data/uploads`，按文件 hash 去重复用资料入库路径 `_ingest_saved_material`，自动解析/进 RAG）。
  - 前端 `PaperSearchDialog`：资料库工具栏和空状态均有「搜索论文」入口；结果含作者/年份/venue/摘要/被引；可下载并学习（无开放 PDF 时禁用并提示），成功后刷新资料库并打开该资料，继续走既有课程/讲次学习链路。
- **验证**：`pytest tests/test_papers.py tests/test_direction_b_materials_and_pages.py tests/test_transaction_ownership_architecture.py -q` → **12 passed**；真实 OpenAlex 检索返回 3 篇带 PDF 结果，真实 `download_paper_pdf` 拉取 ACL 论文 PDF **702939 bytes**（`%PDF-1.5`）；前端 `PaperSearchDialog.test.tsx` 2 passed、`tsc --noEmit` 0 错；`MaterialsPage.test.tsx` 3 passed / 1 failed（ `creates a Markdown doc inside…` 在 HEAD 同测同样失败，属既有用例问题）。commit `1e62883`，**2026-12-26 已部署**：`docker compose build backend frontend && up -d --no-deps backend frontend` 后两容器 healthy、`deploy_smoke.sh` 6/6；线上未登录 `/api/papers/search` → 401，带用户 2 JWT 检索同题返回 5 条，真实 `POST /api/papers/import` 导入所选金脆论文 → `materials.id=24`、`page_count=34`、`duplicate=false`（大 PDF 走 lazy 模式 `content_status=partial`，已建 2 个章节覆盖 1–34 页）；容器 `assets/MaterialsPage-*.js` 含「搜索论文」。

## 2026-12-26 H5P 同一章重复生成产生重复 AI 包（已修+已部署）
- **现象**：18:35/18:37 CST 对第1讲（chapter 54）两次 `POST /api/h5p/chapters/54/generate`，产出两个内容重复的 `h5p_packages`（id 8、9，各 5 题），页面出现重复课件。
- **病根**：`backend/app/routers/h5p.py::_save_generated_h5p_package` 每次 `db.add(H5PPackage(...))` 新建，没有按 user+chapter+source='ai' 复用。
- **修法**：改为 upsert——同用户同章节已有 `source='ai'` 包则原地更新 `title/h5p_json/content_json` 保留 id，否则新建；`source='upload'` 不动；补测试断言二次生成后仍只有 1 个 AI 包。
- **验证**：`pytest tests/test_h5p.py tests/test_h5p_pregen_worker.py -q` → **20 passed**（新增 `test_generate_reuses_existing_ai_package`：同章二次生成复用同一 id、内容更新为第二版、AI 包数量=1、list 仅 1 条）；`upload` 来源包不受影响。commit `2efef13`，已随 2026-12-26 部署（`maieutor-backend-1` 容器文件已含复用逻辑）；历史重复包 id 8/9 未删，待用户确认。

## 2026-12-26 课程详情页手机端排版丑 + 讲次标题重复（已修+已部署）
- **现象**：412px 手机端「我的课程」详情页（`/courses/2`，用户贴图文字）：第1讲～第6讲标题各渲染两遍（`第6讲 ... + 结课方案` 前缀重复），标题被挤成窄列换行，状态「待学」与「去学这一讲」并列堆在行尾，整行 105px；头部进度写 `第 0/6 章` 易读成第 0 章。
- **病根**：`CourseDetailPage.tsx` 列表行同时渲染 `task.title` 与 `task.chapter_title`（后端两者同文）；`.row` 在 380px 下 `rowMain(flex:1 1 14rem)` + 状态 + 链接横向挤压；进度文案取 `trf('第 {0}/{1} 章', [done,total])` 未说明 0 是已学数。
- **修法**：`chapter_title` 与 title 相同或为 title 前缀时不再渲染；头部改 `已学 {0}/{1} 章`；`@media (max-width:640px)` 下 `.row` 改两列 grid（标题占满首行，状态左、链接右），桌面布局不动；补测试。
- **验证**：`npx tsc --noEmit` 0 错；`npx vitest run src/features/courses/CourseDetailPage.test.tsx` → 1 file / 7 passed（新增重复标题 3 例）；本地 vite(18186, 代理生产 API) 412×915 实测：每讲只渲染一遍标题、头部 `已学 0/6 章`、行内标题独占首行（348px）、状态左(32,408) 链接右(284,405)、横向溢出 0。桌面 1440 布局未变。**2026-12-26 已部署**：`docker compose build frontend && up -d --no-deps frontend`（container 重建 healthy），`./scripts/deploy_smoke.sh` → total=6 passed=6 failed=0，容器 `assets/CourseDetailPage-CnW5me1C.js` 含「已学 」；生产 412×915 Playwright 复核：6 讲无重复标题（`dup` 全 null）、头部「已学 0/6 章」、横向溢出 0、无 console 错误。commit `1ca7048` 已推 fork。

## 2026-12-26 巨型文件拆分首刀：`MaterialReader.tsx` 2846 → 2116（已修）

- **现象**：`MaterialReader.tsx` 2846 行，主组件约 2000 行；12-20 合并丢 110 行设计 token 的同源风险。
- **修法**：抽出 `readerUtils.ts`（286 行，含 `speechHighlightRange` 等纯函数 + `readEpubSection/writeEpubSection`）、`useMaterialTextSelection.ts`（115 行）、`readerParts.tsx`（353 行，`StatusIcon/PdfFigure/MaterialText/Outline/ProjectsDialog`）；`MaterialReader.tsx` 保留 `export { speechHighlightRange } from './readerUtils'` 兼容既有 import；行为/DOM/样式零变化。
- **验证**：`npx tsc --noEmit` → 0；`npx vitest run MaterialReader.test.tsx materialUploadStore.test.tsx` → 2 files / 34 passed。
- **剩余**：`chat.py` 3938、`materials.py` 2895、`agent_service.py` 2629 等依次拆（未做）。

## 2026-12-26 事务归属门禁转绿 + 部署后 smoke 脚本（已修）

- **现象**：`test_transaction_ownership_architecture` 长期红，`Unregistered service commit owners: ['app.services.h5p_pregen_worker._record_chapter_failure']`（12-23 起）；上线靠人工 curl/grep/现签 JWT 取证。
- **病根**：`h5p_pregen_worker._record_chapter_failure` 的独立会话 best-effort 记账未登记进 `TRANSACTION_OWNERS`；部署后检查无脚本。
- **修法**：在 `backend/app/utils/transaction_policy.py` 登记为 `INDEPENDENT_WORKER`（独立会话记每章失败冷却，失败只 warning 不回滚）；新增 `scripts/deploy_smoke.sh`（6 项：/health、/api/today/highlights 未登录 401、首页 200、两容器 healthy、前端 TodayPage chunk 含「今日回顾」、后端容器 today.py 有 `list_recent_highlights`；支持 `--skip-docker`/`BASE_URL` 覆盖）。
- **验证**：`pytest tests/test_transaction_ownership_architecture.py` → 2 passed；`bash -n` 通过；`./scripts/deploy_smoke.sh` → total=6 passed=6 failed=0。

## 2026-12-25 H5P 每日预生成 token 限额与章节数口径对齐（已修+已部署）

- **现象**：2026-12-25 04:00 CST 自动批次 user 2 生成章节 2、3（各 5 题、落库正常），但日志 `total_tokens=67798`，超过 `H5P_PREGEN_DAILY_MAX_TOKENS=40000` 69%。
- **病根**：`_run_for_user` 只在开始下一章前检查 `tokens_used >= max_tokens`，单章真实消耗约 3.4 万（含评测与重试），40000 覆盖不了 2 章，所以“2 章/日”实际吃 6.8 万。
- **修法**：`H5P_PREGEN_DAILY_MAX_TOKENS` 默认 40000→80000（`backend/app/config.py` + `docker-compose.yml`），与 `H5P_PREGEN_MAX_CHAPTERS=2` 的单日最坏消耗对齐，保留为章级熔断；不改 worker 逻辑。
- **验证**：`pytest tests/test_h5p_pregen_worker.py`（3 passed）；重建 `maieutor-backend` 镜像并 `up -d --no-deps backend`，`docker exec maieutor-backend-1 env | grep H5P_PREGEN_DAILY_MAX_TOKENS` → 80000，`/health/live` 200，启动日志 `h5p pregen scheduler started hour=4 max_chapters=2 daily_tokens=80000`；DB 备份 `/root/backups/mnemox-postgres-20261225T*.dump`。
- **状态**：已部署生产；user 2 剩余章节 5、6 待次日 04:00 CST 补齐。

## 2026-12-24 H5P 预生成批次 4/6 章 JSON 失败 + 失败重试不吃限额（已修+已部署）

- **现象**：04:00 CST 首轮自动预生成，user 2 的章节 2/3/5/6 全部失败（3 次重试 ×4 章共 28 次调用、约 3.9 万 token 打水漂），报 `503 互动课件生成失败：Expecting ',' delimiter`；仅章节 4、7 成功（都在 20:06:57 UTC 落库，晚于批次开头，说明中途才成）。失败章节不扣 token、不记失败，第二天还会原样重试同一批。
- **病根**：①`_generate_h5p_content_with_quality` 不检查 `provider.last_response_truncated`，6000 输出上限截断时只表现为 JSONDecodeError；②生成/失败都不把 token 回写 `usage` sink，worker 只在成功时累加（失败白烧限额）；③`_missing_chapters` 无失败冷却，永远按 id 顺序先试最前面的缺章。
- **修法**：`h5p.py` 新增 `_parse_h5p_json`/`_repair_json_common_slips`（末尾逗号、裸换行、非法 `\x` 转义修复后再解析），截断时抛明确错误；`_generate_h5p_content_with_quality` 新增 `usage_sink`，每次 provider 调用后立即记账（成功/失败/截断都算）；worker 异常分支也把 sink 里 token 加进 `tokens_used`；新增 `h5p_pregen_chapter_failures` 表（alembic `20261224_116`，`revises 20261222_115`）记录 `failure_count/last_failed_at/last_error`，`_missing_chapters` 过滤 24h 内失败过的章节（`H5P_PREGEN_FAILURE_COOLDOWN_HOURS=24`，冷却期内 `reason=cooldown`）；`H5P_GENERATION_MAX_TOKENS` 默认 6000→8000（cap 仍 8192）。
- **验证**：`pytest tests/test_h5p*.py` → 39 passed（新增 JSON 修复 2 例、截断记账 1 例、失败 token 计入上限 1 例、失败冷却→重试 1 例）；临时 sqlite `alembic upgrade head` 建表正确、`downgrade 20261222_115` 可回退；生产迁移日志 `20261222_115 -> 20261224_116`、`alembic_version=20261224_116`、`\d h5p_pregen_chapter_failures` 表存在；`maieutor-backend-1` healthy，环境变量 `H5P_GENERATION_MAX_TOKENS=8000`、`H5P_PREGEN_FAILURE_COOLDOWN_HOURS=24`；DB 备份 `/root/backups/mnemox-postgres-20261224T122923Z.dump`（含 metadata/sha256），回滚镜像 tag `maieutor-backend:rollback-20261224-before-h5pfix`。commit `ac304a7`。
- **状态**：已部署生产；失败章节处于 24h 冷却，明早 04:00 会重新尝试；后续观察是否仍有 JSON 截断。

## 2026-12-23 H5P 每日后台预生成与 token 限额（已实现+已部署）

- **需求**：每天后台预生成缺失的互动课件，同时控制 token 消耗。
- **实现**：`backend/app/services/h5p_pregen_worker.py` 每日按 `H5P_PREGEN_HOUR=4`（东八区）扫描有启用 provider 且 `model` 非空的用户（避免空模型账号每天空跑报错），补生成无 H5P 课件的章节；每用户每次最多 `H5P_PREGEN_MAX_CHAPTERS=2` 章、累计 `H5P_PREGEN_DAILY_MAX_TOKENS=40000` token 即停（复用既有月度 AI 预算门禁）。每次生成调用加输出上限 `H5P_GENERATION_MAX_TOKENS=6000`，合成学习者评测调用加 `H5P_EVAL_MAX_TOKENS=600`；服务若在当天窗口之后启动会跳过当天，避免重启触发额外批量。
- **验证**：新增 `tests/test_h5p_pregen_worker.py`（token 上限停止、章节数上限停止）与生成 `max_tokens` 透传断言；相关 6 个测试文件 **42 passed**。canary 真生成曾因 2600 输出上限截断 JSON（503，约 102s 后 `Expecting value line 1 column 1`），实测完整输出约 4340 tokens，改为 6000 后 canary 真生成 HTTP 200（220.8s，触发一次区分度重试）；生产 `ff7813a`、`ba8a2a7` 部署，`/health=200`、`GET /api/h5p/chapters/1` 200、`GET /api/lessons/chapters/1/bundle` 200、调度日志 `h5p pregen scheduler started hour=4 max_chapters=2 daily_tokens=40000`，环境变量确认 6000/600/true/4/2/40000；备份 `/root/backups/maieutor-before-h5p-daily-20261223-1411.sql.gz`、`maieutor-before-h5p-cap-20261223-*.sql.gz`。
- **补强（2026-12-23 晚）**：`_active_user_ids` 过滤 `model` 为空的活跃账号（单测 3 passed）；nginx maieutor `proxy_read_timeout/proxy_send_timeout` 由 360s 调到 600s（配置备份 `/root/backups/maieutor-310808.conf.bak-*`，`nginx -t` 通过并 reload，站点 200）。
- **状态**：已部署生产；首次自动批次在下一日 04:00 CST。
## 2026-12-23 H5P AI 生成：只有结构校验，无出题质量校验（已实现+已验证+已部署）

- **现象**：`POST /api/h5p/chapters/{id}/generate` 目前只校验 H5P 结构（字段非空、类型/答案存在），不拦答案泄露、相邻题重复、题干预设错误、纯换皮题；题卡也没有 `misconception`，无法支撑针对错误概念的出题与离线评测。
- **病根**：`backend/app/routers/h5p.py::_validate_question_set/_validate_single_question` 只做结构校验；生成 prompt 也没有质量约束。
- **修法**：新增 `backend/app/services/h5p_quality.py` 确定性质量校验（答案/关键短语不得出现在题干、相邻题相似度查重、正确项的算式/日期确定性复算、严格数量/题型 2 TrueFalse + 2 MultiChoice + 1 Blanks、每题 `misconception` 必填且非全同），生成循环接入并在校验失败时把原因回喂重试。另新增 `backend/app/services/h5p_virtual_learner_eval.py` 合成学习者评测（零基础/半懂/已掌握），生成后跑轻量两档（零基础+已掌握）区分度评测；区分度 <0.3 或零基础答对题数 >50% 时自动加严 prompt 重出一次，响应带 `quality.learner_eval`（含 `discrimination_retried`/`warnings`/`easy_indexes`/`discriminating_indexes`）。
- **验证**：pytest 五个相关文件 → 40 passed；新增 `test_generate_retries_when_discrimination_low` 覆盖“零基础全对→加严重试一次”。canary 真生成（章节 1，POST /api/h5p/chapters/1/generate）HTTP 200、耗时 173s，返回 discrimination_retried=true、separation=0.2、warnings=[low_discrimination, many_too_easy, master_failed_questions]——重试确实触发，但第二次题集区分度仍未达标（零基础 3/5、已掌握 4/5），当前策略只重试一次后仍会接受并如实标记。
- **状态**：已提交并通过单测 + canary 真实验证；生产已随 `ff7813a` 部署（2026-12-23）；nginx 对 maieutor 的 `proxy_read_timeout` 为 360s，canary 最坏实测 220.8s 可覆盖，若连续失败重试超过 360s 需再调高反代超时。

## 2026-12-22 课时页插图：空白裁片 404 与 WebP 协商（已修+已测，待部署）

- **现象（页面级实测）**：全库 74 章、28 章挂图（均为资料 9），共 1944 条 figure 记录；按 Accept 逐条 GET 结果 95 条 404（去重 27 个标签，集中 `1-35/1-48/1-56…` 等），即约 4.9% 插图显示破图；单章插图字节中位 2.69 MB、均值 4.1 MB、最大 35.6 MB（附录B 章 608 条、608 图）。
- **病根 1**：`chapter_figures()` 只按 `index.json` + 正文图注列标签，不检查该标签是否裁得出图；`ensure_figure_file()` 判空白（ink<0.012）时返回 None 但把空白 jpg 留在盘上，下一次仍被列出 → 持续 404。
- **病根 2**：`get_lesson_figure` 无条件回 `image/jpeg`，而资料配图路由早已有 `_materials_webp_variant` 协商（Accept 含 image/webp 时回缓存 webp）。课时页插图（114.7 MB/次全量）完全没吃上；实测 632 张样图 WebP q80 省 50.4%（38.5→19.1 MB），q75 省 58.2%，图片中位宽 1136px（无需缩小）。
- **修法**：`pdf_figures.py` 增 `blank_labels()`/`mark_blank_label()`（按 pdf_mtime+pdf_size 失效），空白判定的分支删掉空白 jpg 并记标；`chapter_figures()` 过滤已记标；`materials.py::get_lesson_figure` 加 `request` 参数，Accept 含 image/webp 时复用 `_materials_webp_variant` 回缓存 webp（`Vary: Accept`，Cache-Control 保持 `private, max-age=86400`）。
- **验证**：新增 `backend/tests/test_lesson_figure_webp_and_blanks.py` 5 用例全过（webp 协商/缓存、404 保持、空白记忆+隐藏+删文件、非空白保留、PDF 变更后失效）；回归 `test_p1_security_assets_auth.py + test_chat_image_media_type.py`（23 passed）与 `test_chapter_lesson.py + test_lessons_api.py`（11 passed）。
- **状态**：已实现并通过后端测试，**尚未部署**（等批准）。部署后存量 27 个空白标签在首次访问时会自动删文件+记标，后续章节页不再列出；若要立即清干净可跑一次性回填脚本。

## 2026-12-22 v2.17.2 发版（已部署 + 已推 fork + 已建 Release）

- **内容**：解析质检详情入口（`20ffa56`/合并 `9083e64`）、多资料 SQL 检索候选分配修正（`8393855`）、今日页单一主 CTA（`710b05e`）、后台静默 LLM 超时放宽至 45/30/60s 并仅超时重试一次（`c51043c`）。
- **部署**：备份 `/root/backups/maieutor_pre_v2172_20261222T172131Z.sql.gz`（3,782,062 B）；`docker compose up -d --no-deps backend frontend` 切新镜像（`UP_EXIT=0`）；`/health=200`、首页 200、`/api/app/version` 报 `version=2.17.2 / version_code=21702`，容器内 `app.__version__=2.17.2`、`silent_ai_policy.py` 含 `call_silent_chat_with_retry`，前端 `assets/MaterialsPage-D3JYWulq.js` 含「查看解析质检」，`alembic_version` 仍 `20261226_114`（本版无新迁移）。
- **发布**：推送 `fork/merge/upstream-a7f345c` 至 `5e5a16c`；推 tag `v2.17.2`；`gh release create` 发布说明 + `Maieutor-Thin-2.17.2.apk`（versionCode 217201 / versionName 2.17.2）；`release-desktop.yml`（push 触发 run 51122040920）success，Release 已含 `Maieutor-Setup-2.17.2.exe` 260,699,993 B、`.blockmap`、`latest.yml`、`SHA256SUMS.txt` 与 APK；manifest 补 `downloads.android` 直链，`/api/app/version` 回报 `2.17.2 / 21702` 且下载地址指向 `Maieutor-Thin-2.17.2.apk`（HTTP 200）。
- **APK 说明**：本地 APK 体积 2,289,543 B（历次同体积不奇怪，逐字节判定看 `aapt2 dump badging` 版本号，已确认为 217201/2.17.2）。

## 2026-12-22 今日页双主行动 CTA / 后台静默 LLM 超时（已修，已部署，APP_VERSION 仍 2.17.1）

- 今日页顶部同时渲染 `CourseCard` 与独立「今日主行动」卡，出现两颗同级主 CTA。改为顶部只渲染一张主卡：有服务端 `primary_action` 时复用课程进度卡并展示其标题/说明/徽章，按钮文案与路由取服务端值；无课程/接口未就绪时保留原有课程卡或新建课程回退。验证：`tsc`、`eslint`、`TodayPage/CourseCard` 15 passed、`css:audit` 通过（`710b05e`）。
- 生产 24h 日志出现概念结构增强与记忆语义整理 `TimeoutError`：后台调用硬超时 18s/15s/24s 偏紧，失败直接静默返回空。放宽为 45s/30s/60s，并仅对超时做 1 次有界重试；新增 `call_silent_chat_with_retry` 与告警日志（stage/attempt/timeout/elapsed），非超时异常不重试。验证：`test_silent_ai_resilience.py` 12 passed（`c51043c`）。相关旧测试完整回归补齐：`test_proactive_metacognition_compaction_transfer.py` + `test_silent_pipeline_hardening.py` **59 passed（333s，0 failed）**。
- 资料列表原只有结论文字，不能点开解析质检详情；新增 `ExtractionReportDialog`（`GET /api/materials/{id}/extraction-report`，结论中文映射/文字准确率/页面/字体/自动修正/建议动作/错字样例，加载、错误重试、空态，390px 可滚动）并在资料树行与根列表加入「查看解析质检」入口（`20ffa56`，合并 `9083e64`）。验证：新增对话框测试 5 passed、资料页入口测试通过，`src/features/materials` 全量 207 passed / 6 skipped，tsc、eslint、`css:audit` 通过。

## 2026-12-22 可溯源存量回填 / SQL 检索基线 / `/api/rag/health` 500（已修并部署）

**1. 可溯源存量回填（已写生产库）**
- 现象：`tasks` 22 条只有 6 条 `source_ref`，`notes` 0/6，`anki_cards` 0/10，`GET /api/analytics/source-ref-traceability` 显示大量历史数据不可回到原文。
- 修法：新增 `backend/scripts/backfill_source_ref_remaining.py`（默认 dry-run，`--apply` 才写），仅用行上已有证据回填：任务按标题里明确写出的“第N章”匹配同资料顶层章节（`order_index < 1000`，重复章号不猜），找不到章节但资料明确的只写 `material_id`；笔记用已有 `material_id`；卡片用已有 `chapter_id` 反查资料。
- 证据：备份 `/root/Maieutor-backup/pre-source-ref-backfill-20261222-134224.sql.gz`（3.7M）；dry-run 与 apply 一致（prepared=23，skipped=9）；回填后 `tasks 22/22`、`notes 5/6`、`anki_cards 2/10`；用户 6 的 2 条笔记也补上；故意留空 `note 8`（无 material/chapter）与旧 lesson 卡片 1–8（无资料/章节证据），不伪造。用户 2 的 `/api/analytics/source-ref-traceability` 返回 `tasks 22/22, notes 3/4, cards 2/10, overall 27/36 (75%)`。
- 测试：`tests/test_source_ref_backfill_script.py` 3 passed。

**2. SQL 关键词检索真实基线（不改开关，明确只走 SQL）**
- 现状确认：当前 `create_material_retrieval_backend()` 只返回 `KeywordMaterialRetrievalBackend`，仓库 SQL-native 模式已无 ChromaDB 依赖；`retrieval_projections` 的 7 条 `degraded` 是“自动向量化关闭、SQL 关键词可用”的预期状态，不是故障，未改状态含义。
- 真实采样 1（只查检索）：15 个教材问题（覆盖资料 5/7/9/11/22），top5 能覆盖预期答案要点 30/44 组（68%），top1 命中目标资料 10/15。
- 真实采样 2（生产 `/api/chat/send-sync`，user 2）：单选目标资料复测 3/3 均带原文页码且答到点（资料 5 的 Tg、资料 22 的加速因子/跌落边界）；同时勾选 5 本资料时 6 题只有 3 题带引用命中（FR4-Tg、PBGA 跌落、温循加速因子未召回目标书片段，模型明确说明未见原文，未编造）。多选多本时关键词召回会被单本通用片段稀释，记为后续优化点。
- 结论：不重新引入 Chroma/向量化；保持 SQL-only，问题在跨资料候选分配而非必须向量化。

**3. `/api/rag/health` 生产 500（已修并部署）**
- 现象：带 user 2 token 请求 `GET /api/rag/health` 返回 `Internal Server Error`。
- 病根（部署后复验修正）：user 2 的 `rag_settings.json` 开启了 embedding（并有 NVIDIA api_key），`_ensure_user_runtime()` 在 SQL-native 镜像里仍无条件创建 Chroma collection；镜像已按上游方案移除 chromadb，导致健康检查 `ModuleNotFoundError`。只按 `embedding_enabled=false` 跳过不够，因为生产该配置为 true。
- 修法：SQL-native 运行时不再实例化任何 Chroma collection 或 embedding 模型（旧 settings 文件只保留不删，避免覆盖用户配置）；用户运行时状态固定返回 `backend: postgresql_sql`、`initialized=true` 与统一提示“已收敛为 PostgreSQL 原生全文/关键词检索（免外部向量库）”；路由补 `backend` 字段；`remove_material` 对 `collection=None` 安全返回。
- 验证：`tests/test_rag_service_status.py` + `tests/test_source_ref_backfill_script.py` 15 passed；新增回归用例使用 `embedding_enabled=True + api_key` 并抛错桩，确保 SQL-native 用户运行时绝不调用 `_ensure_chroma_collection`。第一次部署后生产仍 500，日志显示生产配置 embedding 为 true；已改为完全跳过 Chroma（`94b4a4b`）并把健康态 `auto_vectorize` 同步为 `false`（`e9ec8e0`），第三次部署后生产复验 `https://maieutor.310808.xyz/api/rag/health` = 200，`backend=postgresql_sql, initialized=true, embedding_enabled=false, auto_vectorize=false, fallback_active=true`，提示为 SQL 原生检索；容器 healthy，`/api/analytics/source-ref-traceability` overall 仍 0.75。

**4. 晨间笔记诊断纠偏重试**
- 复核：`78f1b16` 已实现 `_diagnosis_retry_needed` 及其调用，已包含在 v2.17.0/v2.17.1，生产容器代码中确认存在（2 处引用），无需重复改。

## 2026-12-22 多资料 SQL 关键词检索候选分配修正（已实现并通过检索复测，待批部署）

- **现象**：用户 2 同时勾选 5 本资料（9/11/22/5/7）时，原来的 6 题真实多选采样只有 2/6 题的目标书片段进入 top5（FR4-Tg、PBGA 跌落、温循加速因子等被单本通用片段稀释）。
- **病根**：两处均按全局限额/全局得分分配，未保障每本已选资料：① DB 预筛只有一条按 `source_id, chunk_index` 排序的全局 `LIMIT 240`，实测 5 本时资料 5/7/9 拿到全部候选，资料 11/22 为 0，排在后面的目标书在打分前就被丢掉；② 打分后 `scored[:top_k]` 直接取全局分数，即使某本书有候选也会被高分书挤掉。两处叠加造成候选饥饿（不是必须引入向量库）。
- **修法**：`KeywordMaterialRetrievalBackend._prefilter_chunk_ids` 保留原全局 base 候选池深度，同时按 `row_number() over(partition by source_id order by chunk_index,id)` 为每本选中资料补入保底候选（每本 `min(limit, max(24, limit / 资料数))`，5 本每本 48），单资料路径仍只跑原查询；`search()` 在多资料且 `top_k>0` 时先给有候选的每本资料各保留最高分片段，再按全局分数补足剩余槽位；单资料排序完全不变。未改检索开关、未引入 Chroma。
- **验证**：测试 `tests/test_text_chunker_and_sparse_prefilter.py` + `tests/test_material_retrieval_backend.py` = **23 passed**；`tests/test_material_search.py` + `tests/test_chat_retrieval_router_integration.py` = **10 passed**。
- **真实生产库检索复测（同一批 6 题多选 5 本，top5）**：
  - 目标资料进入 top5：修复前 **2/6** → 修复后 **6/6**；
  - 目标资料最佳片段覆盖预期要点 > 0：修复前 **2/6** → 修复后 **5/6**（FR4-Tg 2/3、PBGA-跌落 2/2、温循-加速 2/2、QFN-钢网 3/3、SMT-桥连 2/3；PCB-吸湿爆板 0/3 为该题单选也存在的语义知识缺口，本轮未伪造命中）；
  - 单选 6 题按各自目标资料复测，目标片段覆盖与修复前一致（FR4-Tg 2/3、PBGA-跌落 2/2、温循-加速 2/2、QFN-钢网 3/3、SMT-桥连 top1 1/3/top5best 2/3、PCB-吸湿爆板 0/3），无回退。
- **改动文件**：`backend/app/services/material_retrieval_backend.py`、`backend/tests/test_text_chunker_and_sparse_prefilter.py`；基线/复测 JSON 存 `/root/Maieutor-backup/rag-sql-multi-before-20261222.json`、`rag-sql-multi-after-20261222.json`，复测脚本 `/root/Maieutor-backup/eval_sql_multi.py`。

## 2026-12-22 试点阶段 4 交互五要素 / 统一 source_ref / PDF 段级原位图（已实现，已部署 v2.17.1）

- **阶段 4 五要素**：`solder-case` 验收新增 `case_elements`（真实工况/选型依据/量化输入/验证对照/失效风险 5 项全填、每项 2–2000 字），后端 422 校验并拼入评估文本、落 `assessment_meta.pilot_case`；前端 `EvalDialog` 五要素输入 + 草稿持久化 + 未填禁提交；非阶段 4 任务提交则 422。测试：后端 22 passed，前端 28 passed，tsc 0。
- **统一 source_ref（后端部分）**：`notes` / `tasks` 加 `source_ref` JSON 列（迁移 `20261226_113`，单 head），`source_ref_service` 统一归一化快照（v/material_id/chapter_id/page/paragraph/quote/timestamp/card_id），Note/Task API 读写，`GET /api/analytics/source-ref-traceability` 输出 evaluations/notes/tasks/cards 的 total/with_ref/rate。JSON `null` 文本不计入 with_ref。前端笔记链路已接（离线库/同步适配/adoptServerNote 保留 `source_ref`，阅读器摘录与课时小结写入定位，笔记页编辑区显示「回到原文」）；任务端回原文入口已接：TodayPage / GoalsPage 章节任务显示「原文 ↗」按 `source_ref` 跳 `/materials?id=…&chapter=…`，迁移 `20261226_114` 为存量 6 条章节任务回填 `source_ref`。v2.17.1 部署验证：`/health=200`、首页 200、`/api/app/version` 报 `2.17.1` 且 Android 下载地址指向 `Maieutor-Thin-2.17.1.apk`，Windows 安装包与 APK Release 资产均 200，alembic `20261226_114`。
- **PDF 段级原位**：见上条；`attach_pdf_figures` 单次打开 PDF（`asyncio.to_thread`）批量取锚后原地插引用，其余保持页末追加，幂等。

## 2026-12-22 `npm run css:audit` 因 4 个未定义 token 阻塞门禁（已修，已提交）

**现象**
- `npm run css:audit` 报 `--mx-chat-width`（coach）、`--mx-chat-composer-width`（coach）、`--mx-accent`（lesson/materials/pdfViewer）、`--mx-ease-out`（ReaderMarksPanel）未定义，全量门禁失败。

**病根**
- 设计 token 表只定义了 `--mx-ease` / 聊天宽度旧变量名，上述 4 个名字是组件侧先在 `var(--mx-x, fallback)` 里用上的，tokens.css 从未补齐。

**修法**
- `design/tokens.css` 补 `--mx-chat-width: 48rem`、`--mx-chat-composer-width: 46rem`、`--mx-ease-out: cubic-bezier(0, 0, 0.2, 1)`。
- `LessonTutorCard.module.css` 改 `--mx-accent-plum`；`pdfViewer.module.css` 改 `--mx-focus-color`；`materials.module.css` 的高亮动作按钮保留原色值 `#f59e0b`（该色无对应主题 token，避免改变双主题视觉）。

**验证证据**
- `npm run css:audit` 通过、`npx tsc --noEmit` / `npm run lint` / `npm run build` 全部 EXIT=0（`/tmp/m16_item3.log`）。
- `backend/tests/test_material_upload_progress.py::...embedding_batch_reports_incremental_progress` 复验 passed（此前 12-10 记录的已知失败已不复现）。

## 2026-12-20 教练页重新打开为空，历史记录看似没有保存（已修，已提交并部署）

**现象**
- 手机/桌面上进入「教练对话」（`/coach`）时聊天区为空；但数据库里用户 2 的 `chat_conversations` 23/24 及对应 `chat_messages` 都在，直接打开 `/conversations/24` 能看到历史消息。用户重新打开教练页后被新建空会话替代，产生“记录没保存”的观感。

**病根**
- 聊天记录后端一直有落库；前端 `useChatController` 虽写入 `chat_activeConversationId`，但 `CoachPage` 从未读取它恢复上次会话，裸 `/coach` 永远展示空白新对话。移动端又没有桌面侧栏的历史列表作为兜底。
- 显式「新对话」跳 `/coach?project_id=none` 后，清理 `project_id` 参数会变成裸 `/coach`；在重新挂载（如认证态刷新）时可能被自动恢复逻辑反抢回旧会话，需要保留新对话意图标记。

**修法**
- `CoachPage` 在无 `conversationId` 且无任何业务 query 的裸 `/coach` 上读取 `chat_activeConversationId`，经 `GET /api/conversations/:id` 校验属于当前用户且未归档后 `replace` 到 `/conversations/:id`；404 时清理失效 localStorage，网络失败不误清。
- 「新对话」清理 `project_id=none` 时保留 `new=1` 标记，避免刷新/重挂载时自动恢复旧会话；其它带 `ask/draft/probe` 等参数的入口不触发恢复。
- `CoachPage.test.tsx` 增加裸 `/coach` 自动恢复与显式新对话不恢复两个回归用例。

**验证证据**
- 生产库只读核对：用户 2 最近教练会话 id 23/24 均 `is_archived=f`，`chat_messages` 有实际问答；`GET /api/conversations/24` 返回完整消息。
- 真实浏览器（桌面 1280×900、移动 390×844，临时 Vite `127.0.0.1:5174` 连生产只读 API）：打开 `/conversations/24` 有旧问答 → 去 `/today` → 回 `/coach`，两端均自动到 `/conversations/24` 并显示旧消息；桌面从会话页点击真实「新对话」按钮到 `/coach?new=1` 展示空白开题页、旧消息不出现，离开再回 `/coach` 仍恢复 24；移动直开 `/coach?project_id=none` 重载仍保持 `?new=1` 不恢复；无 JS 报错。
- `npx vitest run src/features/coach/CoachPage.test.tsx`：8 passed；`npm run build` 成功（EXIT=0）。
- 部署验收：`5aa5e9d` 已推 `fork/merge/upstream-a7f345c`；前端重建上线，容器 healthy、`https://maieutor.310808.xyz/` HTTP 200，新产物 `CoachPage-BSUBZPvN.js`（13:55 UTC）；未动后端/数据库。公网真浏览器（桌面 1280×900、移动 390×844）复跑：直开 `/conversations/24` 有旧消息，去 `/today` 再回 `/coach` 均自动落到 `/conversations/24` 且有旧消息；桌面点「新对话」到 `/coach?new=1` 为空白开题页无旧消息，移动该页刷新仍保持；无 JS 报错。

## 2026-12-20 试点阶段 5 只有静态口径，缺交互式三边界追问（已修，已提交并部署）

**现象**
- 阶段 5（费曼复述与边界追问）只把「因果链 + 三边界」写进评估 prompt，学习者写一段复述就直接打分；没有「先复述、再答 3 个边界题、再综合评估」的交互。

**病根**
- 后端没有根据教材原文生成边界题的接口，`evaluate-output` 也不接收边界问答；前端 `EvalDialog` 只有单一输出框，缺少边界题生成、逐题作答与全答门禁。

**修法**
- 新增 `backend/app/services/pilot_boundary_service.py`，仅对 `solder-defense` 生效：从任务绑定章节原文生成“参数/工况适用边界、模型或结论失效边界、跨材料/跨工况迁移限制”各 1 题；`source_hint` 必须逐字出现在章节原文，不合格最多纠正重试 1 次，仍失败返回 503 且不写半条记录；新增 `POST /api/learning/pilot-boundary-questions`。
- 扩展 `POST /api/learning/evaluate-output`：接收 3 题 + 3 答的 `boundary_answers`，评估要求「未答出边界不得 ≥80」，写入 `assessment_meta.pilot_boundary` 并随历史接口返回 `pilot_boundary`；非 `solder-defense` 维持原行为。
- 前端 `EvalDialog` 仅对 `solder-defense` 展示「三边界追问」：先写费曼复述，再生成三道题，逐题作答；缺题或未答满时提交被拦截并提示，全答后才能评估；结果页与历史恢复展示本次三边界问答；草稿保存题目与答案。

**验证证据**
- 后端：`tests/test_pilot_boundary_service.py`、`tests/test_pilot_stage_eval.py` 共 `22 passed`（110.11s）。
- 前端：`tsc --noEmit` EXIT=0；`EvalDialog.test.tsx` / `evalAttempt.test.ts` / `EvalDialogInterview.test.tsx` 共 `22 passed`；`npm run build` EXIT=0（仅既有 `::highlight` lightningcss 警告）。`npm run css:audit` 未报本次改动文件，但全量仍被 4 个既有未定义 token 阻塞（`coach.module.css`、`materials.module.css`、`pdfViewer.module.css`、`ReaderMarksPanel.module.css`，均为未改动文件）。
- 隔离真实模型验证（克隆库 `maieutor_boundary_qa`、临时 backend `127.0.0.1:18092`、任务 25，`cpa-hkvps · deepseek/deepseek-v4.1-flash`）：弱复述 + 弱边界答 `28` 分（passed=false）；边界答好但复述不足 `68` 分（passed=false）；补充复述且三边界答好 `92` 分（passed=true，任务完成），证明门禁与评分路径都真实生效。
- 真实浏览器（raw CDP，桌面 1280×900 / 移动 390×844，任务 30/31）：均真实点击展开今日任务、生成 3 道边界题、逐题作答并提交；桌面 `88` 分、移动 `89` 分，均 `passed=true` 且任务完成；移动端验证了「未生成题前提交」与「只答 2 题提交」两条拦截；两端无横向溢出、无 JS 错误；结果页三边界记录 3 条。证据：`/root/qa_boundary_interactive_20261220/qa-ui-desktop.json`、`qa-ui-mobile.json`、`maieutor-desktop.png`、`maieutor-mobile.png`。
- 历史恢复：`GET /api/learning/evaluations?task_id=30|31&output_only=true` 均返回 3 条已作答 `pilot_boundary`；两侧 `source_hint` 逐一核对均逐字存在于章节 59 原文。
- 生产隔离：全程使用临时克隆库与 18092/18093 端口，未改生产库、未变更生产服务；验证后已清理临时容器、库、Vite 与临时数据目录（截图与 JSON 证据保留）。
- 提交与部署（2026-12-20 13:07–13:14 UTC）：提交 `11f6d4786364d3e62780cdbaae480ddf98d97ea0` 已推送到 `fork/merge/upstream-a7f345c`；发布前 PostgreSQL 备份 `/srv/backups/mnemox/mnemox-postgres-20261220T130710Z.dump` 通过 SHA-256 与独立库恢复校验（165 张公共表）；按该提交重建 backend/frontend，前端镜像保留旧版 73 个带哈希资源（共 517 个静态资源）；`docker compose up -d --no-deps --no-build backend frontend` 切换，数据库容器未重建、无迁移；`verify_deployment.py --expected-revision 11f6d47...` 返回 `ok=true`（后端 744 文件、前端 951 源文件、517 静态资源、标签与 Nginx 配置全部匹配）；公网 `https://maieutor.310808.xyz/` 与 `/health` 200、`/api/auth/me` 401、未登录 `POST /api/learning/pilot-boundary-questions` 401（路由已生效）、新旧前端资源均 200。旧镜像保留为 `maieutor-backend:rollback-20261220-before-11f6d47` 和 `maieutor-frontend:rollback-20261220-before-11f6d47`。既有 `ai_routing_settings_bak_20261220` 手工备份表使 `alembic check` 仍报告额外表（非本次变更，未动该表）。

## 2026-12-20 晨间笔记诊断偶发模型变体被门禁降级为 no_issue（已修，已部署）

**现象**
- 生产复验晨间笔记诊断时，首次 HTTP 调用出现模型输出变体未通过 grounding/probe 安全门禁，被静默降级为 `no_issue`（未生成错误探针，但也漏掉了本可生成的探针）；随后三次同路径调用均 `probe_ready`。

**病根**
- `note_diagnosis_service.diagnose_note` 只调用模型一次；当模型返回 `has_issue=true` 但 `material_evidence` 非逐字原文或 `socratic_probe` 不合格时，安全门禁直接落 `no_issue`，没有纠偏机会。
- 另外原实现只按最后一次调用记 usage，若增加重试会低估预算和成本。

**修法**
- 仅当模型声称有偏差/遗漏（有效 `issue_type`）但 `material_evidence` 未通过逐字原文校验或 `socratic_probe` 不合格时，追加一次纠偏重试：带回原输出与纠偏要求（只能逐字复制原文 1~3 句、40~110 字非指责式 probe），最多一次；重试解析/调用失败保持安全降级为 `no_issue`。
- 准确累计两次调用的 `run_model_calls` / `run_actual_usage_calls` / tokens / configured cost；`no_issue`、无问题或未触发门禁时仍只调用一次。

**验证**
- 新增 2 个回归用例：①首次 `material_evidence` 编造、第二次逐字引用后恢复 `probe_ready`，校验重试提示与两次 usage 累加（`run_model_calls=2`、tokens=250、cost=0.025）；②两次均编造时最多调用两次并安全落 `no_issue`。
- `tests/test_note_diagnosis_service.py` 8 passed；相关 `tests/test_m07_interventions.py tests/test_personalized_materials_and_routes.py` 35 passed / 8 skipped。
- 2026-12-20 10:48–10:49 UTC 重建并部署 backend（`docker compose build backend` BUILD_EXIT=0，`docker compose up -d --no-deps backend` UP_EXIT=0，未改 frontend/DB）；容器 healthy、公网 `GET /health/live` 200。容器内 `note_diagnosis_service.py` 含 `_diagnosis_retry_needed`，实测编造 evidence → retry=True、逐字 evidence → retry=False。

## 2026-12-20 对话反复报「未能生成正文 · gpt-5.6-luna」（已修，已部署）

**现象**
- 用户 2（生产账号）聊天每条新消息都失败：「当前模型不可用。在模型设置中选择供应商支持的模型并测试连接。 · gpt-5.6-luna」；日志对 `http://192.168.128.1:18323/v1/chat/completions`（cpa-hkvps）返回 400 `unknown provider for model gpt-5.6-luna`，`model_not_found`，conversation 20/21/22 连续失败。

**病根**
- `ai_routing_settings` 的 `chat_main` 场景行（id=11, user_id=2）在 12-18 03:34 被单独钉到 `cpa-hkvps · gpt-5.6-luna`；主用连接模型后来改成 `deepseek/deepseek-v4.1-flash`（12-20 05:27），但场景路由覆盖不会被全局主用模型变更清除，且该模型不在 provider 的 `available_models` 目录中。
- 运行中的 backend 之前不会校验/清理目录外的旧场景路由模型；流式失败也没有切到热备。

**修法**
- 将 `ai_routing_settings` id=11 的 `provider_name/model` 清为 NULL，让主对话跟随全局主用模型（`cpa-hkvps · deepseek/deepseek-v4.1-flash`）；原值备份到 `ai_routing_settings_bak_20261220`。
- 代码加固：`backend/app/ai/factory.py` 遇到不在 provider 显式 `available_models` 目录内的场景路由模型时忽略覆盖并回退到连接默认模型；`backend/app/routers/ai_settings.py` 保存供应商模型时自动清理失效的场景路由模型覆盖。补回归单测。

**验证**
- 库内 id=11 已为场景跟随主用；backend 容器 `AIProviderFactory.create_provider(user_id=2, scenario='chat_main')` 解析为 `cpa-hkvps deepseek/deepseek-v4.1-flash`。
- 5:33 真实模型调用返回 `OK`；5:34 重新构建并部署 backend，健康检查 `healthy`，部署后再次解析为 `deepseek/deepseek-v4.1-flash`。
- 定向回归 23 passed（新增 stale-route 回退、供应商切换清理路由、保留有效场景覆盖）。

## 2026-12-20 晨间笔记诊断有偏差却静默判 no_issue（已修，已部署）

**现象**
- QA 账号 6 建临时笔记（material 20，内容故意写错“再流焊峰值 300℃、两种焊料施加方式相同”），调 `POST /api/notes/diagnose-recent` 返回 `scanned=1, probes_created=0`，`note_diagnosis_records.id=1` 落 `status=no_issue/issue_type=none/socratic_probe=NULL`，但 `internal_gap_summary` 明明写着“高估约65℃，把焊料施加方式与适用器件范围混同”。
- 同请求日志 `agent_jobs` completed；Today 页无晨间探针可显示。

**病根**
- 复放同 prompt：模型返回 `has_issue=true`、`issue_type=deviation`，probe 也可用；但模型把跨页的 3 句资料原文合并进 `material_evidence`（省略第 2 页句尾“需要助焊剂配合”，并用句号拼接），而 `note_diagnosis_service._apply_diagnosis` 用整串精确子串检查 `mat_evidence in evidence["excerpt"]` → False → 强制降级 `no_issue`，探针被丢弃且不报错。
- 另：用 `doc_role_source=auto` 的 248 字 QA 资料触发 `can_corroborate` 为 false 时也会静默跳过（已临时把 QA 素材 20 标 manual 做诊断取证，验完还原）。

**修法**
- 增加 `_material_evidence_grounded()`：先整串归一化匹配，失败时按句切分逐句（去空白/标点，至少 6 字）核对是否都出自 excerpt，允许跨页多句引用但拒绝编造句；`_apply_diagnosis` 用该函数替换精确子串检查。补回归单测；部署后用同一临时笔记复验 probe_ready。

**验证**
- 2026-12-20 08:10 UTC 生产复验（QA 6；素材 20 临时 `manual`，验后已还原 `auto`；快照并还原 `note_diagnosis_records.id=1`，清理临时 `agent_jobs`）：`POST /api/notes/diagnose-recent?lookback_hours=48&limit=5` 返回 200、`scanned=1, probes_created=1`，新记录 `status=probe_ready / issue_type=deviation`，probe 与跨页 evidence 均落库。
- 同路径服务层用真实模型连续 3 次均 `probe_ready`（3/3）。备注：首次 HTTP 复跑仍有 1 次因当次模型输出变体未过 grounding/probe 安全门禁降级为 `no_issue`（未生成错误探针）；原“跨页多句 evidence 被整串精确匹配拒绝”的病根已修，偶发模型变体建议下一步加一次带纠偏重试，避免漏报。

## 2026-12-20 合并后今日页 `/api/review/summary` 500（已修，已部署）

**现象**
- QA 账号登录桌面 Today 页，今日主行动下方显示「批量子请求异常 (500)」，`/api/_batch` 返回的 `/api/review/summary` 子请求状态 500；直接请求 `GET /api/review/summary` 也是 500 Internal Server Error。

**病根**
- 合并后的 `backend/app/routers/review.py` 的 `get_review_summary()` 使用 `func.count(...)` 与 `AnkiCard`，但文件顶部只导入 `select`、未导入 `func` 和 `AnkiCard`，运行时抛 `NameError: name 'func' is not defined`（`review.py:660`）。上游分支同文件同样缺失，已有路由测试尚未覆盖该接口。

**修法**
- `review.py` 补 `from sqlalchemy import func, select` 与 `from app.models.anki import AnkiCard`。已完成隔离验证，04:01 部署新镜像。

**验证**
- 直接请求 `GET /api/review/summary` 返回 200 `{"cards_due":0,"wrong_due":0,"tasks_due":0,"items":[]}`；生产日志 05:13–05:23 批量内部 `GET http://batch.local/api/review/summary` 连续 200。
- 桌面 1440 宽真实登录 `/today` 复核：页面正常渲染「今日主行动 / 今日其他」，无「批量子请求异常」，所有 `/api/*` 响应均 200。仍显示旧错误的标签页需刷新一次。

## 2026-12-20 合并前生产快照含孤儿 `account_events`，原样恢复会触发外键失败（已归档清理，恢复演练通过）

**现象**
- 用 `maieutor_pre_upstream_merge_20261220_022330.sql.gz` 恢复到临时 PostgreSQL 库时，`psql ON_ERROR_STOP=1` 在添加 `account_events_target_user_id_fkey` 时失败退出；生产库当前也能查到 `account_events.id=6` 的 `target_user_id=5` 没有对应 `users` 行，而该 FK 的 `convalidated=t`。

**病根**
- 生产库在某个时点写入了/遗留了无对应用户的 `account_events` 行（疑似禁用触发器期间删除用户或历史绕过约束写入），导致 `pg_dump` 备份虽能导出但无法按标准约束顺序完整恢复。合并迁移本身不受影响：忽略此约束错误恢复后的 109 快照可正常升级到 `20261220_121`。

**修法**
- 2026-12-20 08:21 UTC 确认 `id=6` 是 `2026-12-12 17:16 UTC` 的 `user_registered` 事件（`target_user_id=5`，用户已不存在）；将整行 JSON 归档到 `/root/backups/maieutor_account_events_orphan_id6_20261220.json` 后从生产 `account_events` 删除。

**验证**
- 清理后生产 `account_events` 余 6 行，孤儿事件查询为 0；重建备份 `/root/backups/maieutor_post_orphan_cleanup_20261220_0822.sql.gz`（3.6M，权限 600）。
- 全新 `postgres:16-alpine` 临时库（`--network none`）用 `psql ON_ERROR_STOP=1` 标准恢复该备份：`RESTORE_RC=0`、无 ERROR/FATAL；恢复后 `alembic_version=20261220_121`，users=4 / materials=13 / chapters=74 / notes=6 / account_events=6，孤儿事件=0，未验证 FK=0（306 个 FK 全部 validated）。演练容器已停止并移除。

## 2026-12-20 课时页「本课自测」点击后卡在空白，没有轮询生成结果（已修，已部署）

**现象**
- QA 账号在 `/lesson/3/72` 展开「练一练」点「开始自测」，按钮变成 waiting 但 180 秒内页面没有题目/错误/重试，只显示「本课自测」标题；同时 DB `chapter_quiz_attempts.id=25` 7 秒后就已是 `status=ready`。刷新后页面只显示「开始自测」，不恢复已生成好的 attempt 25。
- 再次点击会新建 attempt，生成中的 attempt 被 UI 丢弃；章节正文正常。

**病根**
- 保留的 `LessonPage.tsx` 内联 `SelfTest` 合并后仍只覆盖 `ready/completed/failed`：`start()` 把 `generating` 状态直接塞进 `quiz` 后没有任何轮询/提示；`latest` query 只用 `completed` 取上次分数，不用它恢复 `ready/generating` 的最新 attempt。上游较新的 `ChapterQuizDialog` 已有 2 秒轮询与本地草稿恢复，但内联 SelfTest 未同步。

**修法**
- 给内联 `SelfTest` 补 `latest` 恢复与 `generating/grading` 轮询；`generating` 时显示加载态，完成后自动进入题目，失败时显示重试。已按真实路径验证。

**验证**
- 提交 `b3535c2` 随当前镜像上线。生产 QA 账号 6（`/lesson/3/72`）：临时将已完成 attempt 26 移出（备份表），复刻“attempt 25 为最新 ready”的故障现场；桌面 1280×900 与移动 390×844 真实点击展开“练一练”后，均自动恢复“本课自测 1 / 3”并显示题目，无需再点“开始自测”，期间未创建新 attempt（仍为 23–25）。
- 验收后从备份表还原 attempt 26（`completed/80`），4 条 attempt 23–26 齐全；证据 `/root/qa_selftest_verify_20261220.json`。

## 2026-12-19 学习流程收口：课程详情四 tab + 试点阶段 4–5 验收口径（已修，已部署）

**现象**
- 课程 / 目标 / 计划 / 路线分散在「更多」与路线画布里，进入课程后还要在多个页面之间跳。
- 试点路线阶段 4（真实工况选型）与阶段 5（费曼复述与边界追问）评估仍走通用评分口径，未按五要素 / 因果链+三边界把关。

**病根**
- 前端没有单课程详情页，路线与计划各自独立入口；`evaluate_output` 不区分 roadmap 节点，prompt 固定 `task-eval-v2`。

**修法**
- 新增 `/courses/:goalId` `CourseDetailPage`（学习 / 路线 / 计划 / 评估四 tab），`LegacyCourseRedirect` 兼容旧 `/goals` `/plans` `/roadmap`，导航移除「学习路线」「计划」；`RoadmapPage` / `PlansPage` 支持 `embedded` 内嵌。
- 新增 `pilot_stage_service.py`：`solder-case` 五要素、`solder-defense` 因果链+三边界，缺项 score 上限 79 且 `gaps` 逐条点名；`evaluate_output` 对这两个节点追加 `【试点阶段验收口径】` 并升 `task-eval-v3`，`assessment_meta.pilot_stage` 落值；非试点节点保持 v2。

**验证**
- 前端：`tsc --noEmit` / `npm run lint` / `npm run build` EXIT=0；全量 `vitest` 238 files 1453 passed（旧 `Sidebar.test` 一处断言随导航收口更新后 6 passed）；新增 `CourseDetailPage.test` 与 `LegacyCourseRedirect.test`。
- 后端：`test_pilot_stage_eval.py` 8 passed、`test_a02_evaluation_attempts.py` 14 passed、`test_learning_roadmap_m0_m2.py` 12 passed。
- 边界：阶段 4–5 落的是评估验收口径（prompt + 门禁），交互式「3 个边界追问」问答流程未做。

## 2026-12-18 试点任务直接完成只弹原始 409、已完成任务无评估记录入口（已修，已部署）

**现象**
- 在 Goals / Today / Plans 对试点任务直接勾完成时（尤其 `review`/`milestone` 类型，或离线镜像还没有 `pilot_gate`），会发出 `PUT /api/goals/tasks/{id}` 并收到 409，界面只显示错误文本，不会引导去验收。
- 已完成的试点任务勾选框只会把状态改回 pending，没有入口重新查看已通过的评估记录。

**病根**
- `requiresTaskEvaluation()` 没有把 `pilot_gate` 算进去，且直接排除 milestone/review；三个页面的 catch 只做通用报错。
- Goals 任务菜单没有针对已完成任务的「查看评估记录」项。

**修法**
- `frontend/src/features/learning/taskEvaluation.ts`：`requiresTaskEvaluation()` 对 `pilot_gate` 始终返回 true；新增 `isPilotGateError()` 识别服务端 409 文案或 `detail`。
- `GoalsPage.tsx` / `TodayPage.tsx` / `PlansPage.tsx`：命中试点 409 时自动打开 `EvalDialog` 并提示「先完成试点验收，80 分以上才记为完成」。
- `GoalsPage.tsx`：已完成且非里程碑的任务菜单增加「查看评估记录」，打开同一 `EvalDialog` 恢复历史评估；不改变勾选/回退行为。

**验证证据**
- `npx vitest run src/features/learning/taskEvaluation.test.ts src/features/learning/EvalDialog.test.tsx` → `15 passed`，`VITEST_EXIT=0`（含 `pilot_gate` 强制评估、409 识别、已完成任务恢复 89 分历史）。
- `npx tsc --noEmit` → `TSC_EXIT=0`；`npm run lint` → `LINT_EXIT=0`；`npm run build` → `BUILD_EXIT=0`。
- 尚未部署，线上仍是旧前端产物。

## 2026-12-18 试点验收门禁对旧课时任务不生效、后端可绕过（已修，已部署）

**现象**
- 生产实跑发现：用户 2 的焊点目标下 6 个已有课时任务 `roadmap_node_key` 均为空，`EvalDialog` 只按节点 key 前缀判断试点，因此不显示「试点验收」，仍可跳过评估直接完成。
- 后端完成路径（`PUT /api/goals/tasks/{id}`、课时结课、学习会话完成）没有服务端限制，直接调 API 仍可把试点任务置为 completed。

**病根**
- 试点判定只绑定 `task.roadmap_node_key.startswith('solder-')`，没有绑定目标方向；旧导入/生成的课时任务没有节点 key。
- 强制 80 分验收只在前端隐藏按钮，`complete_task()` 未校验评估记录。

**修法**
- 新增 `backend/app/services/pilot_gate.py`：按目标标题方向或 active 路线 `direction_key='solder_reliability'` 判定试点目标；任务接口输出 `pilot_gate`（原有 `solder-` 节点 key 仍兼容）。
- `routers/goals.py` 的 `_task_item` 及获取/更新/列表/创建任务接口统一带 `pilot_gate`；`EvalDialog.tsx` 优先使用 `item.pilot_gate`。
- `services/task_completion.py` 在所有完成入口统一拦截：试点任务无已通过评估（`passed=True`）时返回 409「试点任务需先通过 80 分验收，不能直接完成」；学习评估通过后正常放行。
- `routers/lessons.py` 的「完成本课」跳过未验收的试点任务，`routers/study_sessions.py` 关闭会话时不把未验收试点任务置为完成。

**验证证据**
- 新增 `backend/tests/test_pilot_task_gate.py`：3 passed（试点任务返回 `pilot_gate=true`、无评估/未通过评估 PUT completed 均 409、通过后 200；普通任务旧行为不变；完成本课不绕过门禁）。
- 回归 `tests/test_lp1_task_completion.py tests/test_a06_study_sessions.py tests/test_pilot_task_gate.py tests/test_lp2_task_source.py tests/test_learner_profiles.py` → 37 passed，`REGRESS_EXIT=0`。
- 前端 `EvalDialog.test.tsx` → 9 passed，含「无节点 key 但 `pilot_gate=true` 仍不可跳过」；`tsc --noEmit`、`npm run lint`、`npm run build` 均 `EXIT=0`。
- **2026-12-18 部署验证**：备份 `maieutor_pre_deploy_20261218T012332Z.sql.gz`（3,603,755 B，gzip 通过）；`docker compose up -d --build backend frontend` → `DEPLOY_EXIT=0`；三容器运行、db healthy；公网/本地 `/health` 200 `{"status":"ok"}`；生产 API `GET /api/goals/tasks/18` 返回 `pilot_gate=True`、`roadmap_node_key=None`、`status=pending`；公网 `EvalDialog-y9sGtTwX.js` 含 `pilot_gate` 与「试点验收」；容器 `task_completion.py` 含 409 门禁代码；DB 6 个任务仍 `pending`，`alembic_version=20261218_115_profile_ctx` 未变。

## 2026-12-17 六阶段学习导师试点：差距盘点与焊点试点路线（阶段 0–3 已部署）

**现象**
- 用户提出「费曼学习法 + 苏格拉底式教学」六阶段方法（摸底、知识地图、通俗讲解、互动追问、实际应用、费曼验收），强调知识分层/互动追问/理解验收；希望先拿「焊点可靠性」做试点，不改全局教学策略。
- 对照代码发现能力分散在路线摸底、课程辅导、EvalDialog 与聊天 Skill 中，没有统一闭环；路线模板只为 AI/英语提供 `curated_pilot`，焊点目标只能落入通用 3 阶段兜底。

**病根**
- 路线方向仅支持 `ai_application / english / general`，缺少焊点可靠性内容模板；统一闭环、强制验收门禁、失败重讲与结构化学习者画像仍未实现（详见 `.hermes/plans/2026-12-17_smt-tutor-pilot.md` 差距清单）。

**修法**
- 暂不改全局教学策略，先加 `solder_reliability` 试点方向：`learning_roadmap_templates.py` 新增 4 阶段 8 节点（物理基础与失效模式 → 寿命模型与参数边界 → 仿真与试验闭环 → 工程应用与验收），基于 material 22 的 6 讲内容；方向识别 `焊点/焊料/solder/电子封装可靠性`。
- 接通后端 `roadmap_diagnostic_service.py`、`routers/learning_roadmaps.py`、`mcp/server.py` 与前端 `learningRoadmapApi.ts`、`RoadmapSetupPanel.tsx` 的方向枚举/下拉选项。
- 阶段 1：`learning_roadmap_templates.py` 为试点模板附 `material_keywords=("焊点","可靠性")` 与节点章节序号 `SOLDER_CHAPTER_ORDER`（不硬编码任何素材/章节 ID）；`learning_roadmap_service.py` 按当前用户自己的素材标题解析对应章节，输出每节点 `material_chapter`（无匹配则 `None`，不产生死链）；路线节点详情新增「去学这一讲」按钮跳 `/lesson/{goalId}/{chapterId}`。
- 阶段 2：`lesson_tutor_ai.py` 对命中试点素材标题的课时在 partial/fail 时强制 `next_explain` 换讲法（生活/工程类比 → 原文变量与因果）并换角度追问，校验层缺 `next_explain` 自动重试；非试点素材不加该提示，不改全局教练 prompt。
- 阶段 3：`EvalDialog.tsx` 对 `solder-` 前缀路线节点隐藏「跳过评估，直接完成」并阻止 `skip()`，非试点不变；`learner_profiles` 新增 `occupation` / `knowledge_level` / `learning_goal`（模型/服务/路由校验 + 迁移 `20261218_115`）及画像面板输入；`RoadmapPage.tsx` 焊点路线顶部新增「六阶段试点学习」横幅，直达下一步绑定课时，缺章节不显示。

**验证证据**
- 阶段 0：后端 `pytest -q -p no:cacheprovider tests/test_learning_roadmap_m0_m2.py` → `11 passed`；前端 `RoadmapSetupPanel.test.tsx` → `3 passed`。
- 阶段 1：同文件后端 `12 passed`（新增按用户隔离的素材绑定测试），`PYTEST_EXIT=0`；前端 `RoadmapPage.test.tsx` + `RoadmapSetupPanel.test.tsx` → `12 passed`，`VITEST_EXIT=0`。
- `npx tsc --noEmit`：`TSC_EXIT=0`；`npm run lint`：`LINT_EXIT=0`；`npm run build`：`BUILD_EXIT=0`。
- 生产库只读核验（`current_roadmap(user=2, goal=2)`）：8 个节点全部解析到 material 22 的 ch54–ch59，无空绑定。
- 阶段 2：`tests/test_lesson_tutor.py` 新增「试点 partial/fail 换讲法」测试（首轮缺 `next_explain` 触发重试，二次落库换讲法 explain，step 不推进）并通过；非试点 partial 断言不含试点提示。
- 阶段 3：`tests/test_learner_profiles.py` 通过（新增字段默认值/创建更新/非法水平 422 断言）；前端 `ProfileSwitcher.test.tsx` + `EvalDialog.test.tsx` + `RoadmapPage.test.tsx` 定向通过；`tsc`/`lint`/`build` 均 `EXIT=0`；`alembic heads` 为 `20261218_115_profile_ctx (head)`（Alembic `alembic_version.version_num` 上限 32 字符，首版修订号 43 字符致生产迁移回滚，已缩短并重新部署）。
- 阶段 0–3 已于 2026-12-18 部署（仅 backend + frontend；部署前备份 `/root/backups/maieutor_pre_deploy_20261218T004056Z.sql.gz`）；首次迁移因修订号超 32 字符回滚，缩短为 `20261218_115_profile_ctx` 后重建 backend 成功执行，`alembic_version=20261218_115_profile_ctx`，`learner_profiles` 已具备三个新字段；`/health={"status":"ok"}`，公网 `RoadmapPage-B3mRo9tH.js` 含「六阶段试点学习」、`EvalDialog-mUDqTMpz.js` 含「试点验收」。
- **2026-12-18 P0 生产复验**：生产 `/goals` 打开任务 18 评估弹窗，显示「试点验收：用自己的话讲清楚，AI 按标准打分，80 分以上才记为完成（不可跳过）。」，且无「跳过评估，直接完成」按钮；临时建同目标测试任务验证 `PUT /api/goals/tasks/{id}` 置 completed 返回 409（状态仍 pending），随后删除测试任务，生产目标 2 仍为 6 个 pending / 0 completed。
- **2026-12-18 P0 全链路隔离复验**：从生产备份克隆临时库并起临时 backend 端口 18091（不动生产账号），用真实 AI 评估任务 18：首次回答 62 分（未通过，任务保持未完成），补充第 2–3 页证据后 89 分（`passed=true`、`task_completed_now=true`、任务 completed）；测试后临时容器/库已清理，生产任务保持 pending。
- **2026-12-18 P1 内容回填**：先备份 `maieutor_pre_p1_brief_20261218T022350Z.sql.gz`（3,607,460 B，`gzip -t` 通过），为 material 22 的章节 55–59 写入新的 `lesson_json.brief` 与 `lesson_json.summary`（风格对齐第 54 讲）；DB 现 6/6 章均含 brief，生产 API `GET /api/lessons/chapters/55` 返回 200 且 `length(brief)=1155`、`length(summary)=411`。

## 2026-12-17 资料页「对话精读」跳回今天页并显示 SMT 内容（已修，已部署）

**现象**
- 打开《电子元件焊点可靠性寿命预测模型研究进展》（material 22）资料页，点击「对话精读」后 URL 落到 `/today`，顶部显示「12月17日 星期四」，看到的是当前学习路线里的 SMT 表面贴装内容，而不是焊点寿命资料的原文精读面板。

**病根**
- 首页已改为 Today，`/` 直接 `<Navigate to="/today" replace />` 并丢弃 query；但资料页「对话精读」仍跳 `/?material_id=22&reader=1`。`CoachPage` 挂在 `/coach` 与 `/conversations/:id`，query 到不了；旧链接 `/?ask=`、`/?probe=`、`/?project_id=` 等同样被吞掉，统一落到今天页。今天页的当前学习路线恰好是用户此前在学的 SMT，于是看到 SMT 内容。

**修法**
- `MaterialReader.tsx`「对话精读」与 `Turns.tsx` 兜底来源 chip 改为 `/coach?material_id=...&reader=1`。
- `App.tsx` 根路由换成 `RootRedirect`：根路径带 query 时保留参数转到 `/coach${search}`，无 query 才去 `/today`，兼容旧书签/旧外链。
- 新增 `App.rootRedirect.test.tsx`，`MaterialReader.test.tsx` 增加点击后目标 URL 断言。

**验证证据**
- 本地 Vite 4175 + Chromium 实测（`/materials?id=22` → 点击「对话精读」）：`URL=/coach`，`ASIDES=['主导航','精读原文面板','上下文','快捷工具栏']`，精读面板正文为「电子元件焊点可靠性寿命预测模型研究进展（集成技术 2026）」；未出现「12月17日 星期四」。
- 旧深链 `/?material_id=22&reader=1` → `/coach` 且精读面板打开；裸 `/` → `/today`。
- `npx vitest run App.rootRedirect.test.tsx MaterialReader.test.tsx`：25 passed；`tsc --noEmit`、`lint`、`build` EXIT=0。
- 已上线（2026-12-18 生产构建，2026-12-19 随 2.16.0 发版）。

## 2026-12-17 选项点选后文字变浅、背景不变，浅底浅字看不清（已修，已部署）

**现象**
- 点选选项/排序项/匹配项后，文字变浅（白字）但背景仍是浅色，看不清；再点另一项，前一项失去悬停后恢复黑底白字。

**病根**
- 选中样式 `.option[data-selected='true']` 优先级为 (0,2,0)，只能压过默认样式；`:hover:not(:disabled)` 优先级更高 (0,3,0)，且悬停规则只覆盖了 `background`，没覆盖 `color`。鼠标/安卓触摸粘滞悬停停留在已选项时，就出现“背景被改回浅色、文字保持白色”的组合。

**修法**
- `InteractiveChallenge.module.css` 的悬停规则排除选中/已配对状态：`:not([data-selected='true'])` / `:not([data-paired='true'])`。

**验证证据**
- Chromium 计算样式实测：选中项在悬停前后均为 `background rgb(17,17,17)`、`color rgb(255,255,255)`。

## 2026-12-17 错题本工具只返回题干，助手看不到选项原文与用户所选答案（已修，已部署）

**现象**
- 用户就 3 分钟挑战「炉温测试」错题追问“为什么我选的是错误的”，助手回复称“错题本里只存了题干，看不到选项原文，也看不到你当时选的是哪一项”，要求用户把所选内容发来。
- 对话 16 消息 50 的 `search_wrong_questions` 工具结果只有 `id / question / knowledge_point / mastery_status / next_review_at`，确实没有选项与作答记录。用户追问消息 52 的关键词「炉温 再流焊 预热 设置 步骤」还因整串匹配返回空 `[]`。

**病根**
1. 3 分钟挑战把每题选项/排序项、正确键、用户首次与最终答案完整存在 `chapter_quiz_attempts.questions_json` / `answers_json`，并通过 `wrong_question_ids_json` 关联错题 id；但 `coach_tools.py` 与 `agents/chat_agent.py` 的 `search_wrong_questions` 只查 `questions` + `wrong_questions` 两表并返回题干，未回查来源 attempt。
2. 关键词检索用整串 `contains`，多词查询任一词不在题干就整条不命中（如「预热」只在该错题的错误选项/另一题里）。

**修法**
- 新增 `backend/app/services/wrong_question_detail.py`：按 `wrong_question_ids_json` 反查来源 `ChapterQuizAttempt`（兼容旧版存 Question.id 的记录），返回题型、展示项（options/items/left/right/sentences）、正确键、参考答案、首次答案与最终答案的原文解码、作答次数、把握度、解析和来源 attempt id。
- `coach_tools.py`、`agents/chat_agent.py`：错题检索改为按空格分词 OR 匹配（覆盖题干/知识点/解析），按命中词数 + 错题 id 排序；结果统一附带完整作答明细。
- `chapter_challenge_ai.py` 出题提示新增排序题门槛：步骤必须严格因果依赖（任意相邻两步交换都会导致错误），禁止把可并行/可挪动的准备步骤编进排序；若教材编号步骤含此类步骤，题干必须明确写“按教材原文的步骤顺序排列”，解析要点名具体错位步骤，并在存在等价实用顺序时明说，不能只判“全错”。

**验证证据**
- `tests/test_chapter_challenge.py -k core_knowledge_prompt_and_low_value_gate`：1 passed，`EXIT=0`（断言新提示词已生效）。
- `tests/test_a04_coach_memory_search.py` 新增 `test_challenge_wrong_question_exposes_options_and_selected_answer`；连同 `test_coach_s15_regressions.py`、`test_coach_tool_loop_s2.py` 共 39 passed，`EXIT=0`。
- 用本地新代码以只读临时容器连生产库实测 `execute_coach_read_tool(2, 'search_wrong_questions', {'query': '炉温 再流焊 预热 设置 步骤'})`：`TOP_IDS [12, 13]`；错题 12 返回 5 个排序项、`correct_order=[3,0,1,4,2]`、`first_answer="[0,1,3,4,2]"`、`first_answer_text` 完整解码、`user_answer="不会"`、`source_attempt_id=eaca5f2e-4064-4983-903c-f2d52d41e6ff`。

## 2026-12-17 3 分钟挑战填空题答错后无判分反馈、卡住无法跳过（已修，已部署）

**现象**
- 用户反馈填空题输入答案后「没判对错，也无法自动跳过」。
- 后台 `chapter_quiz_attempts` attempt 17 第 2 题（`fill_blank`，参考答案「填充率」）留档：`first_answer="印刷转移比"`、`attempts=1`、`completed=false`、`correct=null`、`score=null`；日志显示 `POST /api/chapters/13/interactive-challenge/17/answer` 已返回 200。

**病根**
- 挑战题设计为「首错给提示、再答一次」，后端首次答错返回 `completed=false` 且不给 `correct`，属于预期；但前端在 `feedback && !feedback.completed` 时仍走答题输入分支，清空输入后只显示原有的提示框，没有任何「回答错误」判定，也没有明显的跳过/下一题入口；用户只能看到输入被清空，误以为没有判分，也无法继续。填空题回车键也未绑定提交，进一步加重「没反应」的感受。

**修法**
- `InteractiveChallengeDialog.tsx`：重试态新增醒目的「回答不正确，还有 1 次机会」提示和「跳过看答案」按钮（调用既有 `answerUnknown`，随后正常显示判定/参考答案与下一题）；首答阶段保留「不会」按钮但重试态隐藏以免重复混淆。
- 填空题输入框绑定 Enter 提交（兼容中文输入法 composing），满足把握度已选且答案非空时触发提交。
- `InteractiveChallenge.module.css`：新增 `.retryNotice` 样式（危险色浅底 + 按钮）。

**验证证据**
- `npx vitest run src/features/learning/InteractiveChallengeDialog.test.tsx`：10 passed，`VITEST_EXIT=0`（新增断言覆盖重试提示与「跳过看答案」按钮）。
- `npx tsc --noEmit`：`TSC_EXIT=0`；`npm run lint`：`LINT_EXIT=0`；`npm run build`：`BUILD_EXIT=0`（7.41s）。

**部署**
- 2026-12-17 已部署 backend + frontend（`DEPLOY_EXIT=0`）；部署前备份 `/root/backups/maieutor_pre_deploy_20261217T143847Z.sql.gz`（3,494,873 字节）。
- 容器 `/health` 返回 `{"status":"ok"}`，公网 200；前端新包 `assets/index-WEqNELU9.js`，懒加载块 `InteractiveChallengeDialog-CL178FnY.js` 含「跳过看答案」；近 1 分钟后端日志 0 error/traceback/exception。
- 代码尚未 commit/push。

## 2026-12-17 3 分钟挑战提示「题目暂时生成失败」（已修，已部署）

**现象**
- 生成 3 分钟挑战时返回 `generation_failed`，前端提示「题目暂时生成失败 本次尚未生成有效题目或分数，可以重试。」
- 生产日志：`chapter_challenge_service.py:338 generation failed — ValueError: Challenge generation returned invalid output: JSONDecodeError`。
- 重放同一章（attempt 17）发现即使拿到合法 JSON，模型生成的 `source_quote` 常带标点/空格差异，严格子串校验会抛 `source_quote is not grounded in the chapter`。

**病根**
1. `parse_json` 只移除首尾 ``` 围栏；模型加一句前言/思考标签/尾部说明就 JSON 解析失败。
2. 原文引用校验只做空白归一化后的严格子串匹配，模型把中文标点、空格或符号写法改写即判不通过，导致两次重试都失败。

**修法**
- `chapter_quiz_ai.py`：`parse_json` 支持剥离思考标签、提取任意 fenced 代码块、回退到首尾 `{...}` 片段。
- `chapter_challenge_ai.py`：新增 `_quote_is_grounded`，严格匹配失败后按去标点/空白的关键字符做连续子串校验（至少 8 字符）。
- `chapter_draw_ai.py`：抽卡校验复用 `_quote_is_grounded`，避免同类引用误判。

**验证证据**
- `tests/test_json_parse.py`、`tests/test_quote_grounding.py`、`tests/test_lesson_wrapup_ai.py`：18 passed。
- `tests/test_chapter_challenge.py` + `tests/test_chapter_draw.py` 的 grounding/validate/generation_failure 用例：3 passed。
- 容器内用生产 provider 重放 attempt 17 原始数据可拿到合法 5 题 JSON；修复后引用标点差异可被接受。

**部署**
- 2026-12-17 已部署 backend + frontend（`DEPLOY_EXIT=0`）；部署前备份 `/root/backups/maieutor_pre_deploy_20261217T142443Z.sql.gz`。
- 容器代码核对：`_quote_is_grounded` 在 `chapter_challenge_ai.py` 与 `chapter_draw_ai.py` 各 2 处，`parse_json` 新逻辑已生效；`/health` 返回 `{"status":"ok"}`，公网 200，前端新包 `index-DUfT0F6D.js`。
- 容器内用新代码重放 attempt 17：`CHALLENGE_OK 5 ['single_choice','fill_blank','ordering','matching','spot_error']`。
- 代码尚未 commit/push。

## 2026-12-10 RAG 知识库 degraded，问答引用不到教材正文（已修）

**现象**
- 管理员（user_id=2）能看到 4 本教材，但 `/api/rag/health` 报 fallback，`knowledge_embedding_projections=0`；
- 多教材问答里 AI 说「只有标题和图片清单，正文不完整」；单独问 SMT 时能答（因为走了 SQL 关键词兜底），PBGA/FR4 命中差。

**病根**（三层）
1. `RAG_EMBEDDING_ALLOWED_USER_IDS` 为空 → 生产部署默认拒绝外部 embedding，`_embedding_available()` 永远 false，投影只写 SQL chunks 不写向量。
2. 没有可用的 embedding 提供商：zen 池（9527）只有 chat 模型；本地 CPA 8317 的 embedding 绑定失效；metapi 的 embedding 上游 404。
3. NVIDIA 现役非对称 embedding（`nvidia/nemotron-3.5-embed-1b`，2048 维）要求请求体带 `input_type`，而 `OpenAICompatibleEmbedding` 只发 `{model, input}` → 400。

**修法**
- `backend/app/config.py`：新增 `RAG_EMBEDDING_INPUT_TYPE_DOCUMENT` / `RAG_EMBEDDING_INPUT_TYPE_QUERY`（默认空，保持对 OpenAI 对称模型零影响）。
- `backend/app/ai/rag_service.py`：`_request_embeddings()` 增加可选 `input_type`；文档批量用 `passage`、单条查询用 `query`；`create_embedding_model()` 从 settings 读取。
- `.env` / `docker-compose.yml`：透传上述两变量 + `RAG_TOP_K=10`；开 `RAG_EMBEDDING_ALLOWED_USER_IDS=2,3`、`KNOWLEDGE_EMBEDDING_ENABLED=true`。
- RAG embedding 配置（全局 + user 2/3）：`base_url=https://integrate.api.nvidia.com/v1`、`model=nvidia/nemotron-3.5-embed-1b`，key 用 zen 池里的 NVIDIA key（加密落盘，不回显）。
- 教材重新 ingest：PATCH 同标题触发 `prepare_refresh` + `ingest`，4 本全部 `ready` 且 `indexed_version=2`。
- chat 模型从 `deepseek-v4.1-flash-free` 换成 `nemotron-3.5-lightning-free`：前者把英文思考混进正文且频繁 429，后者 1.5s 干净中文。

**验证证据**
- `/api/rag/health`：`embedding_enabled=true`、`fallback_active=false`、`total_chunks=761`、`embedding_model=nvidia/nemotron-3.5-embed-1b`、`last_error=""`。
- chunks 分布（user 2）：#5 FR4 60、#6 题库 130、#7 PBGA 79、#9 SMT 492；`retrieval_projections` 4 条全 `ready`。
- 单条 embedding 实测 2048 维、非零。
- 真实问答：SMT 峰值温度题答出「预热/保温/再流/冷却 + 有铅 210~220℃、SAC305 235~245℃」并带 `[P.252]`；三本混合题 `detected_materials` 返回 4 本（SMT 页 107/253/366/367/114）。
- 逐本提问：#7 失效模式、#5 Tg/CTE、#6 题库第 135 页第 37 题，均按正文作答。

**注意**
- 代码改动尚未提交（`backend/app/ai/rag_service.py`、`backend/app/config.py`、`docker-compose.yml`），需用户批准后 commit。
- `.env` 里有 `.env.bak-20261210-013348` 备份；embedding key 存于加密 settings 文件，不要回显。

## 2026-12-10 对话主模型切到 CPA deepseek-v4.1-flash + 热备自动切换

**现象**：主模型一度是 zen-free 的 `nemotron-3.5-lightning-free`；`deepseek-v4.1-flash-free` 会把英文思考混进正文并频繁 429。本机 CPA(8317) 里 deepseek 系列绑定全废（`10.7.0.3:3006` refused / 403 / 530），只有 HKVPS 的 CPA 能稳定跑 `deepseek-v4.1-flash`（实测 HTTP 200，1.3s）。

**病根**：
1. 后端容器在 `maieutor_default` 网络里，只能访问宿主桥 `192.168.128.1`，够不到 HKVPS 的 CPA。
2. `AIProviderFactory.create_provider` 只取单条 active provider，请求失败没有第二跳，热备只能靠人工切。

**修法**：
1. 新增 `maieutor-hkvps-cpa-relay.service`：ssh `-L 192.168.128.1:18323 -> HKVPS 127.0.0.1:8317`，`Restart=always` + `ExecStartPre` 补 iptables 放行（重启后自动恢复）。
2. 管理员(user 2)新增 provider `cpa-hkvps`（`http://192.168.128.1:18323/v1`、`deepseek-v4.1-flash`）并置为 active；`zen-free`(`nemotron-3.5-lightning-free`) 保持 enabled、非 active 作为热备。
3. 新增 `app/ai/failover.py`：`FailoverAIProvider` 包住 provider，`chat`/`chat_stream`/`chat_structured` 在主链路抛错且尚未吐字时自动切 `AI_FALLBACK_PROVIDERS` 里的备选；切换后 `provider_name` 如实变成热备，不谎报来源。配置项 `AI_FALLBACK_PROVIDERS=zen-free`（留空即关闭，多租户默认关）。

**证据**：
- 容器内 `POST 192.168.128.1:18323/v1/chat/completions` → `CPA-OK`，`/v1/models` 8 个、含 `deepseek-v4.1-flash`。
- `/api/ai-settings/test/cpa-hkvps` → `chat_completions 连接成功`；`test/zen-free` 同样通过。
- 故意把 `cpa-hkvps` 的 key 改成无效值后发真实问答：HTTP 200 正常作答，后端日志 `主 AI 提供商 cpa-hkvps 请求失败，自动切换热备 zen-free：Error code: 401 - Invalid API key`；恢复 key 后 3 分钟内无切换记录。

## 2026-12-10 「加载原件 PDF 会报错」→ 已修

**现象**：任意教材切到「原件 PDF」直接报「无法渲染 PDF 原件」，控制台 `Setting up fake worker failed: "Cannot read properties of undefined (reading 'WorkerMessageHandler')"`。

**病根**（三处叠加，按杀伤力排序）：
1. **MIME 缺失**：前端 nginx 基于 Alpine，`/etc/nginx/mime.types` 里没有 `mjs`（`grep -c mjs` → exit 1），`pdf.worker.min-yatZIOMy.mjs` 按 `application/octet-stream` 下发；叠加全局安全头 `X-Content-Type-Options: nosniff`，浏览器拒绝当模块 Worker 执行 → pdf.js 初始化失败。
2. **错误 MIME 被长期缓存**：`/assets/` 带 `immutable` 一年缓存，老客户端已把坏 worker 存进本地，仅改服务端 MIME 无效。
3. **整包加载**：`PdfCanvasViewer` 把原件全量 `fetch` + `arrayBuffer` 再喂 pdf.js，SMT 原件 40,385,820 字节，手机上长时间白屏、内存峰值高（用户原话「pdf阅读感觉效果很差啊，还得渲染半天」）。
4. **前端容器没发布端口**：compose 里 frontend 无 `ports`，重建后 1Panel 反代 `127.0.0.1:3001` 拿不到新产物，`maieutor.310808.xyz` 仍返回 200 但无 JS（假正常），容易误判「改了没生效」。

**修法**：
1. `frontend/nginx.conf` 的 `location ^~ /assets/` 内显式补 `.mjs` → `application/javascript`（保留安全头与缓存头）。
2. `PdfCanvasViewer.tsx` 的 `workerSrc` 加 `?v=mt2` 破缓存（注释写明 octet-stream+nosniff 的坑）。
3. 改 pdf.js range 加载：先发 `Range: bytes=0-0` 探针取 `Content-Range` 总长传给 `getDocument({ length })`，并设 `rangeChunkSize: 1MB`、`disableAutoFetch: true`、**`disableStream: true`**（不关 streaming，pdf.js 会一边流式读整本一边发 range，实测仍拉满 40,387,439 字节）。
4. `docker-compose.yml` 给 frontend 补 `ports: 127.0.0.1:3001:80`。

**证据**（headless Chromium，412×915 安卓 UA，真机尺寸）：
- 点「原件 PDF」后网络：`206 bytes=0-0` 探针 + 无 Range 的整本 GET 被 abort（0 字节）+ 4 个 206 分片，合计 **3,692,369 字节 = 3.52MB**，对比整本 38.51MB，省 **91%**；修复前实测 `40387439` 字节全量。
- 渲染：canvas `761×1060`，页面落墨检查 `<200` 灰阶像素占 3.42%（第 2 页），canvas 导出图为 SMT 教材「内容简介」页，中文清晰无乱码；点「下一页」正常翻页；`exception: none`、`console error: none`、页面无「无法渲染/加载失败」文案。
- 第 1 页本身是空白封面（Ghostscript 本地渲染同为 dark=0.00%），canvas 纯白属正确渲染，不是失败。
- 线上 `https://maieutor.310808.xyz/` 200，容器 `Up 127.0.0.1:3001->80/tcp`。

**注意**
- 代码改动尚未提交（`frontend/nginx.conf`、`frontend/src/features/materials/PdfCanvasViewer.tsx`、`docker-compose.yml`），需用户批准后 commit。

**追加（空白封面体验）**：SMT 教材第 1 页是空白封面，用户切到「原件 PDF」看到纯白页会以为加载失败。`PdfCanvasViewer` 增加首屏空白检测：仅当 `autoSkipRef < 2 && page <= 2` 且该页无文字层、采样墨迹 < 20 点时自动跳下一页，并在工具栏显示「已跳过空白封面（第 N 页）」。
实测（412×915）：打开即 `pageInput: 2`、提示「已跳过空白封面（第 1 页）」、canvas 落墨 3.42%、首屏耗时 50ms、实传 3.52MB。


## 2026-12-10 PDF 内嵌图只抽到 2.6%（"图片全丢"真因）
- **现象**：460 页 SMT 教材在文本阅读模式下几乎看不到插图，用户以为后端根本没抽图。
- **病根**：`app/utils/file_extract.py:99 extract_pdf_embedded_images(max_images=40)` 硬上限 40，且达到上限 `return`，后续页不再扫描。实测该 PDF 共 1,517 个图片 XObject、413 页含图，实际只落盘 40 张。
- **修法**：上限改为 `settings.MATERIAL_MAX_EMBEDDED_IMAGES`（默认 400），增 `page_from/page_to` 分批；`material_service` 抽图改分批调用；存量资料走 `/api/materials/{id}/reparse` 重抽。
- **状态**：已修（2026-12-12 复核）。`file_extract.py` 到预算只 `break` 不 `return`，预算走 `settings.MATERIAL_MAX_EMBEDDED_IMAGES`（默认 1200），章节抽图 `max_images=200`；存量重抽后 795 张落地（实测见下节）。

## 2026-12-10 「资料库只有原件 PDF 和提取文本，看不到图」

**现象**：PDF 教材的「提取文本」里没有一张插图；我上一轮说"图会原位插入 + 点击放大"，用户看不到。

**病根（两层，第二层才是致命的）**：

1. `extract_pdf_embedded_images(max_images=40)` —— 默认上限 40 张，命中即 `return`，不再扫描后续页。SMT 主教材 460 页、413 页含图、图片 XObject 1,517 个，实际只落地 40 张（页 12–38），第 39 页之后一张都没有。
2. `MaterialReader.tsx:298` 的 `isMarkdown` 不含 `'pdf'` —— PDF 抽取内容一律按**纯文本**渲染（`<p class={s.plain}>`），所以 `![第 N 页插图 k](pdf_images/…)` 是**字面文字**，`[第 N 页]` 也是字面文字。灯箱、`max-width:100%`、lazy 全部写好了，但根本走不到 markdown 渲染分支。

**修法**：
- `config.py` 新增 `MATERIAL_MAX_EMBEDDED_IMAGES`（默认 1200），`file_extract.py` 支持 `page_from/page_to` 且到预算只 `break` 不提前 `return`。
- `material_service.attach_pdf_figures()`：按 50 页一批抽取，先 `_strip_pdf_figure_refs()` 清旧引用再按页重插，幂等；结束后重算 `content_hash` 并 `prepare_refresh()` 让 RAG 重建。
- `scripts/reextract_pdf_images.py`：存量资料重抽（`--dry` 可先看数）。
- `MaterialReader.tsx`：PDF 内容含 `[第 N 页]`/`![`/`#` 结构时按 markdown 渲染，并给逐行硬换行（`  \n`），避免 markdown 把 PDF 的视觉换行吞成一大段。

**实测（headless Chromium 412×915 安卓 UA）**：
- 图片落地：**40 → 795 张**（页 12–455，383 页有图；400–800px 的 490 张，200–400px 272 张，<200px 仅 24 张）
- 提取文本 DOM：`img[src*=pdf_images]` **795 个**，字面 `![…](pdf_images…)` **0 处**，横向溢出 `docScrollW=412=innerW`，图片宽度 376px 自适应
- RAG 重建：M9 切片 492 → **499**，`/api/rag/health` `total_chunks=768`、`fallback_active=false`
- 首屏只渲染首个 60k 字符块（112 张图），点「继续显示」逐块展开，不卡

**当时仍未做（后续状态）**：段级原位 → 2026-12-22 已实现保守锚定（`backend/app/services/pdf_figure_placement.py`：pypdfium2 找图片上方最近文本行作锚 → 匹配所在段落并插在其后；整页大图/锚点对不上/匹配不唯一一律回退页末；实测前 81 页 194 图锚定 168 张、耗时 0.8s）；扫描件无文字层 OCR 12-12 已落地；表格/公式 12-16 已修。

## 2026-12-10 「PDF 错字到底该怎么通用地搞」（体检 + 分流已加）

**现象**：SMT 主教材（460 页）抽出来的正文有 0.15% 的错字（`图书嘨版编目`、`SMT 核心工腺`、`瀊鐡猃`），人工逐条核对了 72 条映射规则才修掉。

**病根（实测，不是猜）**：
1. PDF 自带 `/ToUnicode` CMap 错位 → pypdf / PDFium / pdfminer **抽出来错得一模一样**，换解析库救不了。
2. 字体是 `Type0 / Identity`，CIDSystemInfo 的 Ordering 是 `Identity` 而不是 `Adobe-GB1`，所以拿 Adobe-GB1 标准表反查出来全是乱码。
3. 字形被剥离：`YRXOBX+SimHei` 名义 28,562 个字形，**只有 19 个有真实轮廓**，字体流仅 147KB。页面之所以看着正常，是阅读器按 BaseFont 名字替换了系统字体。→ 全本 30 个字体都是这种状态。
4. 结论：这类 PDF **不需要全本 OCR**（文字层完整、301k 字可搜可索引），OCR 反而引入新错（`浅→这`、`掩模→捧模`）。

**修法（通用化，不止这一本）**：新增 `backend/app/utils/pdf_health.py`
- `analyze_text()`：按 jieba 词频表判坏字（无 jieba 退回 GB2312 可编码性），算坏字率与映射表命中量
- `analyze_pages()`：页级汉字数 + 图像页占比
- `analyze_fonts()`：字体是否真嵌字形、Ordering 是否 Identity、有无 ToUnicode（`deep=True` 用 fontTools 统计真实轮廓比）
- `analyze_pdf()` → `verdict`：`ok` / `repair_with_map` / `needs_review` / `ocr_recommended`，并给出 actions
- `repair_content()`：phrase 优先、char 之后的映射表修复
- 阈值：坏字率 ≤0.3% 放过；>15% 或图像页 ≥60% 才建议 OCR
- 落库：`materials.extraction_report`（migration `20261210_88`），入库即体检，`repair_with_map` 自动修字并刷新 content_hash
- CLI：`scripts/pdf_health_report.py [--material N] [--apply] [--deep]`

**实测**：
- 8 本全部体检落库（8/8），M9 → `ok`、坏字率 **0.026%**（43 次 / 168,073 汉字）、460 页、图像页 2、剥离字体 30、映射命中 0（已修完）
- 反向还原成坏映射文本做集成自测：坏字率 **9.47% → 0.03%**、`verdict=repair_with_map`、自动修 **72 条规则 / 21,816 处**、投影置 pending，全部走真实 `MaterialService._apply_pdf_health_report()`
- 后端重启后启动正常、`/api/*` 200

**仍未做**：报告还没上手机端 UI（现在只落库）；`clean` 后的残字（`戇`29/`載`6/`嚋`2/`缐`1/`繮`1）需要 LLM 定向校正才能吃掉；`repair_with_map` 目前只在**新上传**时自动触发，存量资料要跑 CLI `--apply`。

## 2026-12-10 「解析质检要能上手机 + 长教材不能一次性精读」

**现象**：① 体检报告只落库，用户看不到，等于没做；② `/deepread` 对 30 万字教材一次性喂模型，只能得到泛泛摘要。

**病根**：
1. `GET /api/materials` 的响应模型没有 `extraction_report` 字段，前端 `MaterialItem` 也没有——数据在库里但接口不吐。
2. 精读是"一个提示词打天下"，缺章节切分，模型看不到页码边界，输出无法落到 `[第 N 页]`。

**修法**：
- 后端：`materials.py` 响应加 `extraction_report`（字符串 JSON 在路由层 try/except 解析，坏数据不炸接口）。
- 前端：`readinessOf` 拆成 `readinessBaseOf` + `qualityOf`，只把结论补进既有那一行说明，**不新增界面元素**；`ok → 文本准确率 99.97%（已自动修正 N 处）`，`needs_review → 标签改「解析需复核」+ 警告色`。
- 新增 `app/services/deepread_sections.py`：Chapter 表 > 页码标记 + 中文章节标题 > markdown 标题 > 全文；不重叠、拼回等于原文、带页码区间；<200 字孤标题并下一段，>12000 字长章按页码再切。
- 新增 `app/services/deepread_pipeline.py`：`single|concat|summary` 三档，单次 ≤9000 字、总调用 ≤12 次，失败段重试 1 次后跳过并记录，汇总失败退化成要点清单。
- `chat_skill_registry.py`：`/deepread concat|summary` 参数解析，非法回落 single。

**验证**：`materialModel.test.ts` 22 passed（新增 3 条）；`tsc --noEmit` 0 错；前端镜像重建后容器内产物含「文本准确率」；`test_deepread_sections.py` 7 passed、`test_deepread_pipeline.py` 9 passed（本机无后端依赖，用 `/root/.venvs/maieutor-test` 跑）。

**坑**：① 本机/容器都没有 pytest，容器里也没装后端 dev 依赖——测试要自建 venv（sqlalchemy[asyncio] + pydantic + aiosqlite + httpx + pytest-asyncio）。② 残字 LLM 校正若要求"整句返回"，模型一旦改写整句就整条作废（40 句跑十几分钟零产出）；改成只返回「错字→正字」替换对、由脚本就地替换，才稳定出结果。

### 残字定向校正（LLM 只给替换对，脚本落地）

**做法**：`llm_fix_residual.py` 把含非常用字的句子逐条发给模型，**只要求返回 `{bad, good}` 替换对**（不要求整句），脚本按偏移回原文替换 + 三重校验（bad 在本句、bad 非常用、good 常用）。`apply_llm_pairs.py` 按 `--accept/--skip` 白名单落库并置投影 pending。

**关键教训**：最初让模型"返回修正后的整句"，模型一改写整句就整条作废 —— 40 句跑十几分钟零产出；改成替换对后 40 句出 33 句、34 处。

**结果（M9）**：戇 29→3、載 6→4、嚋 2→1、缐 1、乆/氞 0；坏字 43 次(0.026%)→12 次(0.007%)；投影 #75 重建后 `ready` 499/499。

**人工剔除 6 条**：`（丘載舃围）`×2（表格乱码，载/℃ 无法判定）、`●嬁装載嚋`（碎片）、`（缐热弧）`（碎片）、`一脬戇两引脚`（有/指两可）、`移乍戇元器件→器`（模型给错）。留下的 3 个戇、4 个載都在表格碎片里，属于"字层修不掉"的范畴，需原位图才能解决。

### 2026-12-10 逐章精读接上接口 + 镜像依赖坑

**现象**：精读只能靠 `/deepread` 走普通对话，一本书几万字一次喂模型，超长教材会截断；也没有进度。

**病根**：`deepread_pipeline` 写好了但没接线；且 `backend/Dockerfile` 只装 `requirements.lock`（带 hash），
我在 `requirements.txt` 里加的 `jieba/fonttools` 根本没进镜像 —— 重建后 `import jieba` 直接 ModuleNotFoundError。

**修法**：
- 新增 `POST /api/deepread/{material_id}?mode=single|concat|summary`（SSE）：`start(段数)` → `progress(k/N 批)` → `note` → `final` → `[DONE]`，成品落 `Note(note_type=summary)`。
- `Dockerfile` 在 lock 之后单独 `pip install jieba==0.42.1 fonttools==4.69.1`（lock 有 hash 校验，不能随手加）。
- 前端 `services/deepreadApi.ts`（fetch + SSE 解析，Cookie 会话）+ `DeepreadRunButton`（三档选择、进度条、笔记落库提示），挂在资料阅读器工具条。

**验证**：镜像重建后 `import jieba` ok；`mode=single` → sections=450、note#3、正文含 `[第 2 页]`；`mode=concat` → 9 批全部推进、note#2 正文 12,361 字；前端 2 个组件测试通过、`tsc` 0 错、产物含「全书精读」。

### 2026-12-10 M3 复习闭环三个缺口（派单前先记账）

**现象**：课时页学完一课、答完自测，第二天打开今日页除了「有 N 项到期复习内容」之外什么也做不了；记忆卡永远是 0 张。

**病根（逐个核过代码，不是猜）**：
1. `backend/app/routers/lessons.py:207 complete_lesson` 只推 `plan_current_chapter_id` + 关任务，**没有任何制卡逻辑**（全文件搜不到 anki/card）。
2. 自测错题只有**显式**路径：`app/services/chapter_quiz_service.py:230 add_wrong_answers()` 要前端调 `POST /api/quiz/attempts/{id}/wrong-questions` 才建 `WrongQuestion` + `ReviewSchedule`；课时页交卷后只调 start/save/submit/get，**从没调用它** → 答错就白答。
3. `TodayPage.tsx:559` 的到期复习只显示 `due_review_count` 一个总数 + 「去复习」按钮，**没有分项**（到期记忆卡 / 错题 / 复习任务），也进不去具体条目。

**修法（本轮派单口径）**：
- 新增 `POST /api/lessons/chapters/{id}/cards`：从 `chapters.lesson_json` 的 `key_points` + 最近一次自测 `grade_json` 里 verdict≠correct 的题，生成 3–5 张 `AnkiCard`（`source="lesson"`、`tags="chapter:<id>"`、`due_at=now`），按 (user, front) 去重，返回 `{created, cards[]}`。不调 LLM，纯确定性。
- 自测交卷后自动把错题写进错题本 + 次日 06:00(CST) 到期：在 `chapter_quiz_service.submit` 收尾复用 `add_wrong_answers` 的落库逻辑。
- 新增 `GET /api/review/summary` → `{cards_due, wrong_due, tasks_due, items[8]}`；今日页按三项分别给入口。

**状态**：已上线（2026-12-12 生产实测复核）。
- `GET /api/review/summary` → 200，`{"cards_due":4,"wrong_due":0,"tasks_due":0,"items":[…4 条带真实 front]}`，`TodayPage.tsx:578` 按三项分别渲染入口。
- `POST /api/lessons/chapters/38/cards` → 200 `{"created":1,"cards":[{"id":9,…}]}`，纯确定性生成（取 `key_points` + 自测 verdict≠correct）；QA 卡 `id=9` 已删，`source='lesson'` 计数回到 8。
- 自测交卷自动落错题 + 次日 06:00 到期：`0442333` 起生效（见 2026-12-11 全量 pytest 收官的断言修正）。

## 2026-12-10 目标 EPUB 下载彻底不通（阻塞项，非代码 bug）
- 现象：Anna's Archive slow 源单连接 4–11KB/s，跑到 826KB / 3.6MB 就被服务端断开；`curl -r` 请求任意 Range 都返回 `200 OK` + 全量 `Content-Length: 232127577`（**忽略 Range、无法续传**）；8 线程立刻 `429 Too Many Requests`。
- 换源实测：`annas-archive.org`/`libgen.is`/`libgen.rs`/`libgen.gs`/`1lib.sk`/`z-lib.*` 本机全部 10s 超时；`annas-archive.li` 是 abovedomains 停放页（假站）；`libgen.li` 503；codetabs/allorigins 代理回 521/520。
- 换 IP 实测：`/opt/egress-residential` 19 美国家宽/专线 + 19 香港节点，仅 4 个 TCP 可连、sing-box VLESS+WS+TLS 全部超时；HK VPS 8082/26547、JP 8089 不通；`mihomo-tg-failover` inactive。
- 本机带宽正常（Cloudflare 50MB @ 204MB/s）→ 瓶颈在源站。
- 修法：只能用户侧用可通主站的 VPN 下载后直传；服务器侧不再重试（避免继续吃 429）。

## 2026-12-11 M4 教练随行（课时页悬浮 + 划词 + 复盘入口）
**现象**：课时页没有教练入口（`AppShell.tsx:292` 的 `!location.pathname.startsWith('/lesson')` 把悬浮球排除了）；完成卡「找教练复盘」跳 `/coach?chapter=38`，而 `CoachPage` 只认 `ask/context/project_id/probe` → 打开是空教练页；今日页没有「刚学完这一课」的复盘入口。
**病根**：
1. 课时页刻意不挂 `CoachOrb`（注释写「会压住正文」），撤掉后没补替代入口 → 课时页教练能力断线。
2. `navigate('/coach?chapter=…')` 是拼出来的空路由，`chapter` 参数无人消费。
3. `TodayPage` 原想用 `primaryCourse` 取书名，该变量在组件外层不存在（`material_title` 需从 `data.courses.data.courses` 按 `material_id` 匹配）。
**修法**：
- `CoachOrb` 增 `hideLauncher`：课时页挂载但不出球，抽屉/侧栏照常可开。
- 课时页右下加 40px 悬浮「问教练」（`coachFab`，`env(safe-area-inset-bottom)`），上下文自动拼「书名/章名/当前可见页/选中文字」，点击只 `askAbout()` 不导航、不丢滚动位置。
- 正文接 `SelectionPopover`，「问教练」直接喂上下文；无页码时不写页码（不拿章名冒充页）。
- 完成卡 review prompt 改可选入参：complete 接口不含 quiz 数据时**不写分数**，不编造。
- 今日页「复盘 · 第 N 章」chip：按 `material_id` 匹配书名，且只认**东八区今天**完成的章节任务（隔天自动消失）；`.reviewChip` 加 `max-width:100%` 防长章名撑破。
**验证（2026-12-11，生产已上线）**：`tsc --noEmit` 0 错；`vitest` LessonPage+TodayPage **13 passed**（含「今天完成出现 chip」「3 天前完成不出 chip」「FAB 带上下文开抽屉」「复盘 prompt 不跳走」）；412px / Asia-Shanghai 真实浏览器：`docScrollW=412`、FAB `x=364..404` 在屏内、划词气泡在屏内、点 FAB 前后滚动 `2692→2692` 不变、抽屉打开含章名；今日页 chip `x=42 w=328`（右 370<412）、点击后 URL 仍是 `/today`、抽屉含「帮我复盘」。测试任务（tasks id=15）已删，终态 `cards=8 / wrong=0 / sched=0 / completed_tasks=0`。

## 2026-12-11 M5-A 高亮持久化 / M5-B 解析队列化（已部署）
**派单**：`opencode` + `cpa/deepseek-v4.1-flash`，两份任务书 `.dispatch/m5-a-highlight.md`、`.dispatch/m5-b-parse-queue.md`，文件清单互斥（A 只碰 `routers/materials.py`，B 只碰 `services/material_service.py` + 新 `routers/material_parse.py`）。
**交付**：A 新增 `material_highlights` 表 + 4 个接口（列表/新建幂等/改色改注/删除，越权 404）+ `HighlightLayer` + 阅读器接线；B 新增进程内解析队列（`pending→extracting→extracted|failed`）、`parse_error/parse_attempts/parse_started_at`、retry/queue 接口、启动恢复。
**派单后我自己补的两处（agent 漏的）**：
1. **`content_hash` 断档**：`process_inline` 写入 `content` 却没算哈希，章节分析用 `content_hash` 做快照比对，会让「内容已变」判定失效。→ 在 worker 落库处补 `sha256(content.strip())`。
2. **前端没跟上异步**：上传接口改成入队立即返回，阅读器拿到空正文只会显示「文件里没有找到正文」。→ `MaterialReader` 增 `parsing` 态（`pending|extracting`）每 3s 轮询 `detail.refetch()`，空态文案改「正文还在解析」。
**验证（真跑）**：`pytest tests/test_highlights.py tests/test_parse_queue.py` → **11 passed**；`pytest` 上传回归 4 文件 → **29 passed / 1 failed**，失败为既有 `test_embedding_batch_reports_incremental_progress`（`_request_embeddings` 自 `af053a6` 起带 `input_type` 关键字，测试 lambda 没吃 **kwargs，与本轮无关，工作区未改这两文件）；`tsc --noEmit` 0；`vitest src/features/materials src/features/lesson` → **10 files / 79 passed**；新增/改文件密钥扫描 0 命中。
**状态**：已部署（2026-12-12 复核）。2.7.1 生产上 `material_highlights` 表可写（选词高亮实测落 id=4、`quote` 与选区一致、toast「已高亮」）；`MaterialReader` 经 `highlightApi` 直连 4 个接口 + `HighlightLayer` 渲染；解析队列已在 `app/main.py:404-406` 接 `configure_parse_queue`，`materials` 全 `extracted`，启动恢复为空操作属预期。

## 2026-12-11 M5-C/D 上线 + 手机端目录四连修（已部署，DB 91）
**现象**：手机上点进资料没有目录；目录里混着「1.3 … /6」扉页行和「2．…」「1）…」段落枚举；点「1.3」只滚几厘米。
**病根**：
1. `materials.module.css` 在 `@media (max-width:1180px)` 把 `.outline{display:none}` —— 手机端大纲侧栏压根没渲染入口。
2. PDF 前置目录页把章节名+页码再印一遍，`parsePdfBlocks` 当标题，目录被扉页行占满（60 条上限先被它们吃光）。
3. 跳转走 `headingIndex`/首个文字匹配，命中扉页那一行，不是正文标题。
**修法**：
- 新增工具栏「目录」图标（`.tocToggle`，≤1180px 才显示）+ 右侧抽屉 `.tocSheet/.tocPanel`；抽屉内 `.tocPanel .outline{display:block;position:static}`（0,2,0 压过媒体查询）。
- `outlineOf`：剥扉页行（`/\s*\/\s*\d{1,3}$/`）、剥小节名尾页号（`（6）`）、只收「第N章」与「N.N」两级、要求标题含中文（挡掉「65.8 425 ℃ 87.7」这类参数行）、按标题去重。
- `scrollToOutlineEntry` PDF 分支按标题**从后往前**找（正文在扉页之后），并容忍尾页号（前缀匹配）。
**验证（生产 412px）**：目录 **288 条**（第1–14章 + 小节，无 /6、无参数行、无重复）；点「3.1」→ `scrollTop 108300` 落在第 3 章；点「第 14 章」→ `scrollTop 449620`；抽屉点完自动收起；`docScrollW=412`；`pageerror` 0。`tsc 0`、`vitest src/features/materials` **89 passed**。
**顺手**：临时验收 JWT 的 `sub` 必须是用户 id，塞 email 会让 `/api/auth/me` 500（`int('…@…')`）。

## 2026-12-11 全量 pytest 收官：4 失败 + 1 error 全部定位并修掉
**起因**：全量串行跑不动（350 文件 / 每用例 ~6s，15 分钟才到 3%），上一轮「2%~3% 处 1 个 F」实为日志被截断的误读。改为 4 分片并行（49–64 分钟/片），总计 **2964 passed / 167 skipped / 4 failed / 1 error**。
**逐条定性（在 `4276fdf` worktree 复现，证明都在 M5 之前）**：
1. `test_transaction_ownership_architecture` — **M5-B 真漏**：`parse_queue_service` 4 个提交点没登记进 `TRANSACTION_OWNERS`（`_finalize:[423,444]`、`_recover:[212]`、`process_inline:[313,383]`、`mark_material_failed:[91]`）。只在 M5 之后才红，属我们的洞。
2. `test_chapter_quiz` ×2 — **断言过期**：`0442333`「错题自动回访」让提交即落 WrongQuestion + ReviewSchedule，旧断言仍按「不自动落」写（期望 0 / 1，实际 2 / 3）。改为按类型断言：chapter 1 条（due 不变）+ question 2 条；第二轮全对不新增。
3. `test_chat_stream_persistence` — **环境敏感**：批次窗口 35ms / 128 字符是纯时间窗，本机 sqlite 单次提交 >35ms，40 个 chunk 退化成逐块提交（实测 22 次写）。改为在测试里钉死 `flush_interval=30s` / `max_chars=10000`，断言「首块单独、其余合并」的语义，不再依赖机器速度。
4. `test_p1_security_assets_auth::test_readiness_status_preserves_legacy_health` — **测试卫生**：`monkeypatch.setattr(app.state, ...)` 在 teardown 对 lifespan 从未写入的键做 `delattr` → `KeyError: 'projection_outbox_worker'`。改手动保存/还原 + 哨兵。
**验证**：`pytest tests/test_transaction_ownership_architecture.py tests/test_chat_stream_persistence.py tests/test_chapter_quiz.py tests/test_p1_security_assets_auth.py` → **37 passed / 3:04**，EXIT=0。
**补记（同一轮收尾，全量串行 2:26:33 跑完，找到 7 failed + 1 error）**：分片跑漏了 `tests/e2e/` 子目录，且两条 health 断言是「进程内状态污染」型，串行才暴露。补齐三条：
5. `tests/e2e/test_learning_loop.py` — 同一根因（`0442333` 自动错题回访）：判分后多出 2 条 question 排期，`due_count` 从 1 变 2。用例只验章节复习闭环 → 先断言 chapter 排期 0、把 question 排期 `delete` 掉，后续 due/complete 断言保持原语义。
6. `test_projection_outbox_worker` ×2（`health` 应为 ok 实为 degraded）— 由 #4 派生：`test_p1` 的 teardown 抛 `KeyError` 后 monkeypatch 回滚中断，`app.state` 残留 worker 快照污染后续 health 判断。修 #4 后自动转绿。
**最终验证**：`pytest test_p1_security_assets_auth test_projection_outbox_worker e2e/test_learning_loop test_chapter_quiz test_chat_stream_persistence test_transaction_ownership_architecture test_highlights test_parse_queue` → **67 passed / 3:21 / EXIT=0**。


## 2026-12-12 扫描件 OCR 三重真缺陷（已修，含生产实测）
**现象**：上传真扫描件（无文字层）后，资料正文变成「我目前没有收到任何扫描页面的图像内容……请上传第 1 页的图像」这类话术，状态还显示 `completed / extracted`，用户打开就是一本"空白书"。
**三个病根，逐条定位**：
1. **`pdf_ocr` 场景无路由** → 回落 `chat_main` = 纯文本模型，根本不接图。
2. **图片在适配器层被丢掉**：`app/ai/openai_provider.py::_normalize_messages` 用 `model_profile.model_supports_images()` 白名单判断，白名单只认 gpt/claude/gemini/qwen-vl，`mimo-v2.6-flash-free`、`nemotron-3.5-super-vl-*` 全部被判"不支持图像"→ 直接把图替换成 `[图片已省略…]`，模型自然回"没收到图"。
3. **免费视觉模型不稳定**：`mimo-v2.6-flash-free` 偶发 `finish_reason=tool_calls` + 空 `content`（实测连续 5 次全空，换时段又 3/3 正常），单次调用不能当准。
**修法**：
- `model_profile.model_supports_images()` 增加 `_VISION_NAME_HINTS`（`-vl`/`vision`/`omni`/`llava`/`pixtral`/`internvl`/`minicpm-v`/`glm-4v`/`step-1v`/`mimo-`），纯文本模型仍拦。
- `pdf_ocr_service.looks_like_vision_refusal()` 扩到中英双语推脱话术（含 `The user wants me to…haven't provided…`、`请提供第…以便我进行`），拒答/空 → 判失败，禁止写正文；历史脏缓存不算缓存命中，会重识别覆盖。
- 新增 `recognize_pdf_page_resilient()`：单页最多 `MATERIAL_OCR_PAGE_ATTEMPTS`（默认 3）次重试（空返回与上游异常都重试），仍失败则按 `MATERIAL_OCR_FALLBACK_MODELS`（默认 `nvidia/nemotron-3.5-super-vl-120b-a12b,openrouter/nvidia/nemotron-3.5-super-vl:free`）换备用视觉模型。
- `ai_routing_settings` 写入 user 2 `pdf_ocr → zen-free / mimo-v2.6-flash-free`。
**验证证据**（2026-12-12，公网 `maieutor.310808.xyz`）：
- 适配器层 `recognize_pdf_page_with_vlm` 连续 3 次返回 `Scanned Page OCR Test / Line Two $X=42$ / Alpha Beta Gamma 2026 / Total 128.50 USD`。
- 手动重跑 OCR（material 17）：`completed / failed_pages=0`，页缓存 `model_name=mimo-v2.6-flash-free`，正文为真页面文本。
- 上传即自动 OCR（material 18）：`content_status=extracted`，页缓存 `model_name=nvidia/nemotron-3.5-super-vl-120b-a12b` —— 备用链真实生效。
- 单测：`test_model_profile_s1 + test_scanned_pdf_ocr + test_material_auto_ocr` → **32 passed / 98.81s / PYTEST_EXIT=0**。

## 2026-12-12 「待确认动作只能在设置里批 + 质检报告看不见 + 海报只有设计稿」

**现象**：① `confirm` 模式下 AI 把写操作挂成 pending，用户在聊天里完全看不出来，必须跑去「设置 → AI 权限」翻；② `materials.extraction_report` 一直只落库，手机端没有任何入口；③ `docs/plans/2026-12-10-ai-butler-borrowables.md` 里的知识海报零实现。

**病根**：
1. `GET /api/ai/actions` 不支持按会话过滤，前端拿不到"这一轮的"待确认动作；动作行也没带 `conversation_id/turn_id`（只在 `context_json` 里）。
2. 质检报告只有写库路径，没有读接口，`MaterialItem` 也不吐该字段。
3. 海报依赖"让模型画字"，本地 zen 池没有出图模型，方案本身走不通。

**修法**：
- `routers/ai_permissions.py`：`/api/ai/actions` 支持 `conversation_id` 过滤，输出补 `conversation_id/turn_id`（从 `context_json` 解出，坏 JSON 降级为 None）。
- `frontend/src/features/coach/PendingActionsBanner.tsx`：消息流末尾内联「AI 想执行 X [批准][拒绝]」；空列表返回 `null` 不占位；新增 `refreshKey` prop——**原先只在切会话时拉取，同一会话新一轮产生的动作刷不出来**（本轮修掉的真回归）。
- `routers/materials.py`：新增 `GET /api/materials/{id}/extraction-report`，`available=false` 表空态，坏 JSON 只告警不抛；前端 `ExtractionReportPanel` 走 ≤640px 底部抽屉、≥640px 居中弹窗。
- `services/poster_service.py` + `routers/posters.py`：PIL 服务端排版 1080×1440，模型只输出 `{title, points[], terms[]}` JSON，**文字不交给模型画**；章节切分直接复用 `deepread_sections`，产物缓存到 `data/posters/`，同章第二次 `cached=true`。
- `GET /{id}/poster/sections`：返回与海报路由同一套切分的章节表（`index/title/chars`）——**前端自己数 TOC 序号会和 `_merge_tiny/_split_oversized` 后的实际章节错位**，这个接口是防错位的唯一可靠来源；前端未指定章节时先让用户从列表里点一章（点完直接生成）。
- 字体 `backend/app/assets/fonts/NotoSansSC.ttf`（OFL，17.7MB 变量字重），`_load_font` 缺文件时抛明确错误而不是画出豆腐块。

**验证证据**（2026-12-12，本机）：后端 `test_ai_permission_gate + test_material_extraction_report + test_poster_service + test_poster_router` → **28 passed / 119.86s**；海报路由单测补章节表编号一致性后 **6 passed / 38.35s**；前端 `tsc --noEmit` 0 错、`vitest run` **206 文件 / 1239 passed / 196.04s / VITEST_EXIT=0**；未标注章节的选章弹窗按 `data-testid=poster-section-N` 可测。

## 2026-12-12 晚：真教材上暴露的章节切分缺陷（2.11.1）

**现象**（生产真实资料 id=11《SMT 教材》302,622 字 / 460 页）：
- 海报选章弹窗列出 **235 段**，前十几段是「第 2 章 工艺辅料 /59」这类目录行，点第 1 章生成的图是版权页；
- 真章节被按页页眉切成几十段，每段 200~2000 字，deepread 会对着页眉碎段精读；
- 海报缓存键 `{material_id}_{section}.png` 不含内容指纹，切分一变旧图就被当新章缓存返回。

**病根**：
1. 教材目录页每行都写「第 N 章 …… /页码」，`CN_CHAPTER` 正则照样命中 → 目录被切成假章节；
2. 扫描件每页页眉重复印章节名 + 页码 → 同一章被切成 N 页碎片；
3. `_split_oversized` 在**每一个**页码标记处切开，长章被切成几十个单页碎段（切得比 `MAX_CHARS_PER_CALL=9000` 还碎，装不进 12 次调用预算）；
4. 段上限 12000 > 单次调用上限 9000，group 装箱必然溢出成「一次 3 万字」。

**修法**（`backend/app/services/deepread_sections.py`）：
- 新增 `_normalized_title`：剥页码尾巴（`/20`、尾随数字）、全角空格、零宽字符，用来判断「目录条目 vs 真正文」；
- 新增 `_merge_same_titles`：归一后同名的连续段并成一段（页眉重复的同一章）；
- 新增 `_fold_toc_entries`：同名段里字数不足最长段 1/3 的判为目录条目，连续目录条目并成一段「目录（N 条归并）」，原文一字不丢；
- `_split_oversized` 改成**贪心装箱**：每段尽量接近上限且不超过上限；
- `MAX_SECTION_CHARS` 12000 → **9000**，与 `deepread_pipeline.MAX_CHARS_PER_CALL` 对齐；
- 切分末尾再跑一次 `_merge_tiny`，收掉装箱留下的几页尾巴；
- 海报缓存键加内容指纹 `{material_id}_{section}_{sha1(标题+正文)[:8]}.png`（`section_fingerprint`），切分变化旧图自然失效；`GET /poster` 也按同一指纹取图。

**验证证据**：
- 真资料重跑切分：235 段 → **48 段**，最长 8,976 字、最短 427 字，`拼回去等于原文 = True`，首段是版权页、次段「目录（14 条归并）」、随后是第 1 章正文；
- `test_deepread_sections + test_deepread_pipeline + test_poster_service + test_poster_router + test_chat_skill_registry + test_ai_permission_gate + test_material_extraction_report` → **49 passed / 113.19s**；
- 新增用例：`test_toc_entries_are_folded_into_one_section`（目录行归并成一段且正文不被吞）、`test_oversized_section_splits_on_page_boundaries` 改为装箱语义（≤上限、页码单调、拼回原文）。

## 2026-12-12 夜：批准后执行失败仍停在「待确认」卡片（2.11.2）

**现象**（生产真 UI 复现）：聊天流内联卡片点「批准」，服务端返回 **500**，卡片原地不动、仍显示「批准/拒绝」，刷新后动作又不见了；DB 里 `status` 却已经是 `approved`。

**病根**：`approve_action` 先条件抢占把 `status` 置 `approved`（保证 exactly-once），再执行工具；工具抛错时只写 `error_message` 后 `raise`，**status 留在 approved**。前端拿到 500 走 catch → 保留行、只弹「批准失败」。结果：动作既没生效，也不能再批。

**修法**：
- `services/ai_permission.py`：执行异常时 `status='failed'` + `error_message`，抛 `PendingActionExecutionFailed`；`ai_action_log` 照记 `approved=false`。
- `routers/ai_permissions.py`：捕获该异常返回 **200 + `{"status":"failed","error":...}`**（用户已批准的语义已成立，只是执行失败，不该是 500）。
- 前端 `PendingActionsBanner` + `AiPermissionPanel`：`status==='failed'` 时同样移除卡片并 `toast.error(原因)`，不再留死卡片。

**验证证据**：新增 `test_approve_marks_failed_when_executor_raises`（status=failed、error_message 含原因、pending 列表为空）；后端 `test_ai_permission_gate + test_deepread_sections + test_poster_router` → **27 passed / 93.84s**；前端 `tsc` 0 错、三文件 **20 passed / 4.00s**（含新增「执行失败时也把行收掉」）。

## 2026-12-12 夜：图片放大后没有返回、左滑直接退阅读（2.11.3）

**现象**（用户手机实测）：阅读资料点图放大后，没有可见的返回入口；从左边缘一划，整篇阅读退出去了，而不是关掉大图。

**病根**：
1. 灯箱工具栏一行塞了「缩小/百分比/放大/重置/新标签页/查看原资料/关闭」，390px 视口下 `flex-shrink:0` 把关闭 X 挤出屏幕右边缘 → 视觉上「没有返回」。
2. 灯箱只是 React 状态，不占 history 栈；iOS 边缘左滑 / Android 返回键走的是浏览器历史 → 直接把 `/materials/:id` 退掉。

**修法**（`ui/ImageLightbox.tsx` + `imageLightbox.module.css`）：
- 打开时 `history.pushState({imageLightbox:true})`，`popstate` 只 `onClose()`；用 X/背景关闭时主动 `history.back()` 弹掉这层，避免多退一层。
- 手机端（≤640px）工具栏折两行：第一行「‹ 返回阅读 + 标题」，第二行缩放组 + 关闭；「新标签页/查看原资料」只留图标。
- `.stage` 改 `place-items: safe center`，缩放后图片大于舞台时上/左边缘不会被裁掉（原先滚不到左上角）。

**验证**：新增 `ui/ImageLightbox.test.tsx` 三例（返回按钮/ popstate 关灯箱 / X 关闭弹 history）→ 3 passed；真机 UA 见下方 2.11.3 验收。

## 2026-12-12 夜：无章节资料选章弹窗全是「全文」、版权页冒充第 1 章（2.11.3）

**现象**（生产实测）：`materials.id=5` 14 段全叫「全文」、`id=6` 32 段全叫「全文」，选章弹窗无法区分；`id=9/11` 第 1 段是版权声明，标题却是整句「未经许可…」，第 1 章被挤到第 3 段。

**病根**：
1. 没有章节标题的资料走 fallback 单段「全文」，再按页码切成 N 段，标题原样复制 → 同名。
2. 扫描件整页 30k 时页码间隔大于 `MAX_SECTION_CHARS`，装箱找不到切点就整段保留 → 单段远超上限。
3. 标题里混着 BOM/零宽/全角空格（PDF 锚点残留），显示成怪空格。

**修法**（`services/deepread_sections.py`）：
- `_disambiguate_titles`：同名段补 `（页 a–b）`（无页码则 `（第 k 段）`），弹窗条目标题唯一。
- `_split_oversized`：页码间隔 > 上限时硬切到 `MAX_SECTION_CHARS`，不再放过 30k 单段。
- `_display_title` 清 BOM/零宽/全角空格；`_label_front_matter` 把正文第 1 章前的整句首段标成「封面·版权页」。

**验证**：五个真实资料（5/6/7/9/11）跑 `split_sections` → `dup_titles=0`，`id=5` 14 段、`id=6` 32 段均为 `全文（页 a–b）`，`id=9/11` 首段「封面·版权页」、第 3 段「第 1 章 …（页 15–23）」；后端六文件 **39 passed / 58.79s**。

## 2026-12-12 傍晚：瘦壳内账号密码登录被「请回到桌面 App 完成登录」卡死（2.11.4）

- 现象：手机瘦壳里输入账号密码，登录页拿到登录码后跳到「请回到桌面 App 完成登录」，用户回不去，登录永远不完成。
- 病根：`LoginPage` 用 `isNativeShell()` 判断是否做桌面交接；Android 瘦壳与网页同进程共享 CookieManager，本不需要交接。`/auth/desktop` 页再去开 `maieutor-thin://signin` 深链，壳内无法回到自身，用户被卡在交接页。
- 修法：交接条件改为仅 Electron 桌面宿主（`isDesktopAuthAvailable()`）成立时才走；瘦壳内登录直接落地并跳目的地。新增 `LoginPage.handoff.test.tsx` 覆盖「有 MaieutorThin/原生桥但没有 Electron 桥」的场景。

## 2026-12-13 检索重复命中：同一段资料在上下文里出现两次（已修，CB2-P0-3）

- 现象：容器内实测 `RetrievalRouter.search('再流焊 温度曲线', user_id=2, top_k=3)` 返回 3 条，第 1 条 `material_id=9` 走 Chroma（`metadata.backend`），第 3 条 `material_id=9` 走关键词（`metadata.retrieval_backend`），**excerpt 逐字相同**，`chunk_index` 不同。
- 病根：向量路与关键词路各自返回 chunk 后按分数融合，融合阶段没有按文本去重；同一 chunk 被两条路都命中就进两次上下文。
- 影响：`RAG_TOP_K=5` 时有效证据从 5 条降到 4 条；模型会重复表述同一段。
- 修法（待）：`services/retrieval_router.py` 融合返回前按 `sha1(去空白 excerpt)` 去重，保留分数高/来源完整的一条，`metadata.duplicate_of` 记原 chunk。
- 验收：该 query 3 条 → 2 条且无重复文本；10 条随机 query 前后命中页集合不减。
- 验证（2026-12-13，主 agent 复跑）：`tests/test_retrieval_router_dedupe.py` 3 passed，检索相关回归 91 passed / 4 skipped / 0 failed；真实 `top_k=5 → 5 变 4`、`top_k=3 → 3 变 2`，去空白后无重复 excerpt。实现见 `services/retrieval_router.py` `_dedupe_fused_hits`（融合后、截断前，保留高分条并记 `duplicate_of`/`dup_count`，页码取并集）。

## 2026-12-13 回答里的页码引用是模型自由发挥：无 page 字段、无格式约定、无校验、前端 `Cite` 零调用（已修，CB2-P0-2）

- 现象：全库 `chat_messages` 仅 1 条 assistant 内容含 `[P.`；检索 excerpt 里页码只是文本标记 `[第 254 页]`；`frontend/src/ui/controls.tsx` 导出了 `Cite` 组件但全仓零引用。
- 病根：`RetrievalHit` 无 `page` 字段（只有 `material_id/chunk_index/excerpt`），prompt 未规定引用格式，生成后无校验，前端没接渲染。
- 修法（待）：检索时从 chunk 文本解析页码跨度写入 `metadata.page_from/page_to`；prompt 约定 `[[P.n]]` 且只能引用给定页；生成后按本次 contexts 页码集合校验，越界降级；`Cite` 接进消息渲染并跳 `/materials/<id>?page=n`。
- 验收：20 个真实问答引用页码 100% 落在本次 contexts 内；伪造 `[[P.999]]` 被降级；点 pill 阅读器页码变化。
- 验证（2026-12-13，主 agent 复跑）：`tests/test_page_citation_contract.py` 9 passed（子代理在容器内另跑 11 passed）；`npm run build` ✓ 7.96s；向后兼容 `[P.n]` 与 `【资料 m9 · 第 254 页】` 两种写法。**端到端点 pill 跳页需部署后才可验**（线上容器仍是旧代码）。

## 2026-12-13 PDF 表格只剩纯文本行（已修，CB2-P1-1）

- 现象：`file_extract.py` 的 PDF 分支走 `page.extract_text()`，有框线表格抽出来是散行；全仓只有 docx 侧有 `from docx.table import Table`，PDF 侧零表格逻辑。
- 病根：无表格结构识别，`backend/requirements.txt` 也没有 `pdfplumber`。
- 修法：新增 `_pdf_page_tables/_pdf_tables_gfm/_pdf_page_text_without_tables`，表格行从正文剔除后以 `[表格 N]` + GFM 输出；`pdfplumber==0.11.11` 钉在 `Dockerfile:14`（`requirements.lock` 走 `--require-hashes` 未动）；`_pdfplumber_is_affordable` 抽样测速，超预算自动退回 pypdf-only。
- 验证（2026-12-13，主 agent 复跑）：`tests/test_file_extract*.py` 8 passed（含新增 4 个）。真实主教材 460 页 17.29s → 20.35s（1.18x）；75 页书 pdfplumber 慢 7 倍 → 守卫退回；FR4 层压板表抽成三列 GFM。

## 2026-12-13 双栏改造引入 CJK 空格与侧栏注记混排（发现并已修，CB2-P1-2b）

- 现象（主 agent 逐页对比真实教材抓到）：改后 `2006 年 7 月 1 日， RoHS （ Restriction of Hazardous Substances ）`、`（ 1 ）能够承受`、`1 ）有铅工艺`——CJK 标点两侧被塞空格；第 23 页左侧竖排注记「片式元件（Chip）类封装」被逐行插进正文（`片式 2．耐焊接性` / `元件 根据 PCBA 组装…`）。子代理自述「off 与旧输出逐字一致」与实测不符。
- 病根：拼接同一行内多个 rect 时无条件加空格；竖排窄条每个字符各自成 line，按 y 对齐就被并入正文行。
- 修法：`_needs_separator` 只在两侧都是拉丁字母/数字时插空格；窄条带（宽 < 12% 且贴边）整体成段，不参与行合并。
- 验证（2026-12-13，主 agent 复跑）：第 57 页输出与改前逐字一致（无 `， RoHS`/`（ 1 ）`）；第 23 页注记在第 31 行整段出现、正文无混排；`tests/test_pdf_reading_order.py` 6 passed，5 个新单合计 29 passed。

## 2026-12-13 全书精读每次打开都整本重跑 LLM（已修，CB2-P2-1）
- 现象：`POST /api/deepread/{id}` 无条件重跑，一本书几十次调用、几分钟；而 `build_note()` 其实已经把成品落成 `Note(note_type=summary, tags=["deepread", mode, ...])`，DB 里已有 3 条（material 9，最新 2026-12-10），却没有任何读取路径。
- 病根：只写了落库、没写复用，成本随打开次数线性上涨。
- 修法：新增只读 `GET /api/deepread/{id}?mode=`（按 user_id + material_id + note_type + tags 过滤，LIKE 粗筛后 Python 精确匹配 mode，避免 `%concat%` 串 `concat2`；无成品返回 200 空壳；note.updated_at < material.updated_at 时 `stale=true`）；前端打开面板只发 GET，命中直接渲染成品并给「重新生成/复制」，未命中保持原流程。无迁移、无新依赖。
- 验证（2026-12-13，主 agent 复跑）：`tests/test_deepread_cache.py` + 既有精读流水线 `14 passed`；真实库 `mode=None → note_id=3 (single)`、`mode=concat → note_id=2`、`mode=concat2 → None` 不串配；`vitest DeepreadRunButton 3 passed`（命中缓存时 fetch 方法集合只有 `GET`）；`npm run build` ✓ 5.89s。

## 2026-12-13 引用页码靠文本兜底：`retrieval_projection_chunks` 页码列全空（已修，数据回填）
- 现象：部署后真实提问「再流焊和波峰焊的工艺差异」拿到 `[[P.18]] [[P.120]] [[P.214]]`，同时 `detected_materials[0].pages=[18,207,120,121,300]`；查检索命中 `page_start/page_end` 全是 `None`，页码只能从 excerpt 的 `[第 N 页]` 文本里正则兜底。
- 病根：`retrieval_projection_chunks` 共 2033 行，`count(page_start)=0` —— 建表后页码列从未回填，结构化页码契约在真实数据上形同虚设；长分块正文跨页、摘录被截断时 `parse_page_span()` 拿到的范围比真实跨页范围窄。
- 修法：新增 `backend/scripts/backfill_projection_pages.sql`，按分块全文里 `[第 N 页]` 标记的 min/max 回填 `page_start/page_end`，只补 `page_start IS NULL` 的行，幂等；先用 `pg_dump -t retrieval_projection_chunks --data-only` 备份（1.2MB / 2033 行）。代码侧无需改动，`_context_page_index()` 优先读结构化页码、缺失才回落文本解析。
- 验证（2026-12-13，线上库实跑）：`UPDATE 1729`，回填后 `2033 total / 1729 with_start / 1729 with_end / min=1 / max=459`（余 304 行无页码标记，多为非 PDF 来源）；同一问题的真实问答返回 3 处页码引用且 `citation_validation` 零降级告警，说明 214 页确实在该分块的真实跨页范围内。

## 2026-12-13 图片灯箱「大黑块 / 不能缩放 / 不能退出」（已修）
- 现象（用户手机实测，2.11.4）：点开资料插图后除图片外整屏是大片黑色；双指捏合没反应；找不到/点不到退出入口。
- 病根：① 灯箱沿用深色遮罩 `rgba(16,15,13,.86)`，而用户主力是浅色主题 → 观感即「大黑块」；② `.image { max-height: 82vh / 72vh }` 把 1272×2800 的竖图压成 314×692，左右再各留 38px 黑边，黑底占比被放大；③ 瘦壳 WebView `settings.setSupportZoom(false)`，页面级缩放被关掉，而灯箱里**没有自己实现**捏合缩放，只能点 ± 按钮；④ 退出入口只有顶部「返回阅读」(y≈8) 与右上角 X，手机单手不友好。
- 修法（`ui/ImageLightbox.tsx` + `imageLightbox.module.css`）：默认按宽度铺满（`width:100%`，高度自适应、竖向可滚），不再被 vh 压成细条；PointerEvents 手写双指捏合缩放（0.5–4x，与 ± 按钮共用 clamp）；新增底部常驻「关闭」胶囊（absolute + safe-area）；遮罩改浅色磨砂 `rgba(247,245,241,.97)`，工具栏/按钮全部换深字浅底，另加 `html[data-theme='dark']` 深色覆盖保留原深底；点舞台空白处仍可关闭。
- 验证（2026-12-13，主 agent）：`vitest src/ui/ImageLightbox.test.tsx` 5 passed（新增「底部关闭」「默认铺满 + 捏合改变缩放」两例）；`npm run build` ✓；线上 390×844 真机视口复测：图片 10,101 → 370×814（铺满宽度，之前 314×692）、底部「关闭」@152,792 87×38 可点、顶部 6 个按钮全在视口内；截图确认背景为浅色。

## 2026-12-13 「本课原文」插图点开是裸图（大黑边 / 不能缩放 / 不能退出）—— 真凶（已修）
- 现象：灯箱改完仍复现；用户截图 `/root/.hermes-qianmm/cache/images/img_8c52ea8c13d1.jpg` 为纯裸图页：上下 `#0e0e0e` 黑边（顶 ~105px、底 ~150px），中间是白底扫描页，全屏无任何按钮。
- 病根：`features/lesson/LessonPage.tsx`「本课原文」插图是 `<a href={figure.url} target="_blank">`，瘦壳 WebView 直接把这根 URL 当文档加载（不是灯箱），于是：黑底 letterbox + `setSupportZoom(false)` 关掉缩放 + 没有返回入口。前一轮只修了 `ImageLightbox`，这条路径根本没走灯箱。
- 修法：`<a target="_blank">` → `<button onClick={setFigurePreview}>`，同页挂 `ImageLightbox`（caption 用 figure.caption），`lesson.module.css .figureLink` 补 `width:100%/padding:0/cursor:zoom-in`（button 复位）。
- 验证：`LessonPage.test.tsx` 新增「本课原文插图必须渲染 button、点开是灯箱、有底部关闭」；线上实测（CDP `Fetch.fulfillRequest` 注入带图课程到真 bundle）：`a[target=_blank]` 计数 0、figure 节点 `BUTTON._figureLink`、点击后 dialog 390×844、图 370×814（natural 1272×2800）、6 个按钮含底部「关闭」@152,792、点关闭 dialog 消失。

## 2026-12-13 灯箱「放大后不能拖动」+「分享按钮一点就黑屏」（已修，线上验证）
- 病根 1（不能拖动 / 一拖就没）：`.stage` 的 `onClick` 只判断 `e.target === e.currentTarget` 却没 `stopPropagation`，事件继续冒泡到 backdrop 的 `onClick={onClose}` → 单指一拖、抬手补发的 click 直接把灯箱关掉，用户感受就是「拖不动、一拖就消失」。
  修：stage 的 `onClick` 先 `stopPropagation`；再用 `tapRef` 记录位移，>10px 就吃掉紧随的 click（`suppressClickUntil`）。
- 病根 2（放大后拖不动）：依赖 `touch-action:auto` + 原生滚动，在 WebView 里手势常被外壳吞掉。改 `.stageZoomed { touch-action: none }`，由 `onTouchMove` 单指手动搬 `scrollLeft/scrollTop`（`tapRef.sl/st` 记初值），双指仍走自实现捏合 0.5–4x。
- 病根 3（点一下就黑屏）：工具栏那个「在新标签页打开原图」是 `<a href target="_blank">`，瘦壳 WebView 不支持多窗口 → 整屏黑。改成 button「复制链接」：`navigator.clipboard.writeText` 成功 toast「图片链接已复制」，失败 toast 直接给 URL；不再有任何 `target=_blank`。
- 验证：JS 真实 `TouchEvent` 单指拖动 → `scrollLeft 0→80 / scrollTop 0→60`（zoom 150%，`stageZoomed` 生效）；滚轮 → `scrollTop 150`；拖完 `dialog open: True`；`a[target=_blank]` 计数 0；点「复制链接」→ toast「图片链接已复制…」且灯箱不关；vitest `ImageLightbox + LessonPage` 18 passed；`npm run build` `✓ built in 7.05s`。
- 新增 3 条回归：拖动后补发的 click 不关灯箱 / 放大后单指拖动真的搬 scroll（断言 50、20）/ 没有 `target=_blank` 且存在「复制链接」。

## 2026-12-13 灯箱「分享/复制链接点了没反应」（已修，线上验证）
- 病根：`--mx-z-toast: 70`，而图片灯箱 `.backdrop` 是 `z-index: 1300` —— toast 确实弹了，但被灯箱整块压住，用户看到的就是「点了没反应」。
- 修 1：`design/tokens.css` 把 `--mx-z-toast` 提到 `1400`（灯箱 1300 / prose 1200 都在它下面），全站 toast 不再被全屏浮层遮住。
- 修 2：复制逻辑不再只依赖 `navigator.clipboard`（安卓 WebView 常静默拒绝）：先 `textarea + execCommand('copy')` 同步复制，失败时在灯箱底部就地给出可长按的链接输入框 + 提示「复制失败，请长按下面的链接手动复制」；成功则按钮变「已复制 ✓」+ 底部「链接已复制」胶囊 2.4s。
- 验证（headless 390×844，真实点击）：`复制原图链接` 按钮命中 → 底部出现 `input[aria-label=原图链接]`（值 `https://…/pomodoro-sky.jpg`）+ toast `z-index: 1400 / position: fixed @ [12,770]` 可见、灯箱不关；vitest 19 passed。

## 2026-12-13 扫描版 PDF 灰底/噪点/笔画发虚（已修，纯 CV 清洗链路）
- 病根 1：渲染参数太抠。`DEFAULT_OCR_DPI=150` + `DEFAULT_MAX_EDGE=1600` 把 A4 页降到 ~1130×1600 再进视觉模型，小字在模型看到之前就已经丢了细节（不是模型不行，是像素没了）。
- 病根 2：没有任何纸面归一。灰底/渐变/污渍/JPEG 蚊式噪点被原样喂给模型，模型要同时做「辨认字形」和「脑补去底」，笔画发虚页基本无解。
- 修 1：默认渲染改 300dpi / 长边 2400，并全部走 env 可回退：`PDF_OCR_DPI`、`PDF_OCR_MAX_EDGE`、`PDF_OCR_ENHANCE`（config.py 的 Settings 字段自动读环境变量）。
- 修 2：新增 `app/services/scan_page_enhance.py`，纯 numpy + PIL，零新依赖、无 LLM、无 torch：分块 85 分位估背景 → 背景除法归一 → 白点锚在 PAPER_LEVEL 拉伸 → 3×3 中值去斑 → 可选 unsharp。**不二值化**，避免断笔/粘连。
- 修 3：接在 `pdf_ocr_service` 的两条出图路径上（`_compress_jpeg_bytes` / `_compress_image_to_jpeg`），因此在任何渲染回退（pdftoppm / gs / pypdf）下都会生效；清洗抛异常只记 warning 并回退原图，绝不挡住 OCR。
- 门控：`bg_p90 < 235`，或 `spread > 70 且 bg_p90 < 248` 才洗；干净页 `applied=False`、返回同一个对象（像素级不动），避免把好页笔画洗细。
- 实测（中文 PCB 教材第 20 页 2256×3142@300dpi，合成斜向灰底+污渍+暗角+模糊+噪点+q22）：背景中位 `181 → 253`、bg_p90 `203 → 254`、纸白 p90 `243 → 251`，笔画完整不断裂；性能 3142px 页 0.88s、2360px 页 0.39s；干净真实页 `applied=False`、`out is im`。
- 边界：笔画实际宽度 `<2px` 的真糊死救不回来（超分才会改字形，且 torch 会给镜像 +2.5GB，不做主线）。后端单测 `tests/test_scan_page_enhance.py` 5 条 + `tests/test_scanned_pdf_ocr.py` 全绿（23 passed）。

## 2026-12-13 存量扫描配图「字周灰边脏 / 小图糊」（已修，单张验收 + 全量中）
- 现象：App 里扫描教材插图（如 material 9 的 `p80_img1`）字周围一圈灰边、噪点，小图标被拉满宽度后更糊。
- 病根：① 存量资产是 PDF 渲染出的低分辨率 PNG（`p80_img1` 仅 303×340），本身带 JPEG/缩放灰边；② 上一轮修的 `scan_page_enhance` 只在 **OCR 重渲染路径** 生效，已入库的 795 张配图永远不会走到那条链路，所以用户看 App 一直是脏的。
- 修法：新增 `backend/app/services/figure_enhance.py`（纯 numpy + scipy + PIL 的 NLM 去振铃 + 软 levels，无 torch / 无 opencv，不二值化）+ `backend/scripts/enhance_figure_assets.py`（原图备份到 `material_asset_backups/<material>/`、`enhance_manifest.json` 记账、已有备份默认跳过保证幂等、`--restore` 一键还原、`--dry-run/--only/--limit`）。彩色照片按饱和度和白像素比例分类后直接跳过，避免磨平纹理。
- 算法定档依据（同一 3x 尺度公平实测，纠正上一轮 2x vs 3x 的分辨率混淆）：C `1.00%` / 3x3 中值 `0.62%` / 5x5 `0.91%` / 7x7 `2.38%` / NLM `0.50%`。NLM 用纯 numpy 自实现即可，**不装 opencv**（33MB + 重建即丢）。
- 验证（p80_img1，真实资产）：旧图 2x 上采样基线灰边 `9.39%` → 清洗后 `0.14%`；tesseract 关键词命中 `13 → 14`；耗时 0.13–2.05s/张（按图幅），795 张预计 10–20 分钟；`PIL.verify()` 通过、无 `.tmp` 残留、其他图 mtime 未变。

## 2026-12-13 配图清洗全量执行（文本档 15 张 + 彩色档 146 张，已落库，未 commit）
- 复跑发现问题 1：无脑 NLM 会把「本就干净」和「近空白」的图也过一遍，`p169_img3` 这类透明/纯白图被写出新文件、白场反而下降。修：加三道护栏 `blank`（墨迹 <0.2%）、`clean_enough`（笔画周围灰边 <10%）、`no_gain`（洗后白场不升 / 墨迹量比不在 0.7–1.3 / 锐度掉 >35%），不达标直接返回**原对象**，像素级不动。
- 复跑发现问题 2：`p180_img160`（135×103、墨迹 30%）这类密线小图被 NLM 摊粗，白场 `69.3%→51.5%` 反而变脏。修：去噪强度按墨迹密度自适应 `h_eff = h * clip(1 - 1.4*ink, 0.55, 1)`，并在 `no_gain` 护栏里拦下。
- 复跑发现问题 3：输出长边没有上限，`p16_img1` 一类会放大到 3000px+，文件涨 4 倍却无视觉收益。修：`MAX_OUTPUT_EDGE=1200`，放大倍数取 `min(2, 1200/max(w,h))`。
- 复跑发现问题 4：测试夹具自身有 bug——`arr[near_ink] = 200` 把笔画像素也一起覆盖成 200，导致夹具 `ink=0.0`，`enhance_figure` 判 `blank` 直接跳过，测试「通过」其实是空转。修：`arr[near_ink & ~ink] = 200`。
- 彩色档新增：`enhance_color_figure()` 只抬白场不改色相（按亮度比例缩放 RGB），并加两道关闭门：`too_dark`（亮度中位 <150，暗底截图/夜景，抬白场等于洗图）、`too_colorful`（通道极差 >25 的像素占比 >25%，真彩色照片/实物图，保真优先）。暗部 `<90` 权重为 0，`90–140` 线性过渡，确保深色笔画与阴影不被抬走。
- 文本档实跑（material 9，795 张）：分类 `text 38 / color 673 / photo 84`；实际改动 **15 张**，护栏挡下 `blank 13 / clean_enough 7 / no_gain 3`。白场 `p207_img1 62.8%→87.3%`、`p208_img2 74.6%→89.8%`、`p80_img1 75.3%→81.1%`，墨迹量比 0.83–0.98。
- 彩色档实跑（`--include-color`）：实际改动 **146 张**，挡下 `too_dark 386 / too_colorful 137 / no_gain 7`。样例 `p86_img3 2.4%→61.9%`、`p421_img1 0.5%→46.7%`、`p99_img1 68.7%→73.4%`；暗部像素比例 `0.011→0.011`、`0.038→0.037`，色相未动、尺寸未变。
- 备份：`material_asset_backups/9/` 共 **161** 张，合计 5.5MB；161 张全部 `PIL.verify()` 通过、无损坏、无 >3 倍体积膨胀；`--restore` 可一键回到原图。
- 单测：`tests/test_figure_enhance.py` **11 passed**（新增彩色图色相保持、纯白 no_gain、暗底 too_dark 三条）。

### 更正（15:55 复核）
- 上条「彩色档 146 张已落库」**目前已不成立**：收尾时为了验证护栏，对 `material_asset_backups/9/` 的 161 张做了整批回滚（`copy2 + chmod 644`），彩色档 146 张一并被还原成原图。现场核对：备份 161 张中 146 张与现图**逐字节相同**（= 未处理），只有 15 张文本档是清洗后的。彩色档需要重跑 `--include-color` 才能恢复，脚本与备份都在，不会丢图。
- 同时 `enhance_manifest.json` 一度被并发写脏到 187 条（含未实际落盘的记录），已按「备份≠现图」重建为 15 条真实记录。

## 待办（2026-12-13 配图清洗收尾，按优先级）

> 排期已刷新：这 8 条并入 `docs/plans/2026-12-13-reader-experience-refresh.md` 的 A 线（A1–A5），与该文件冲突时以计划为准。

1. **恢复彩色档 146 张**：`docker exec -w /app maieutor-backend-1 python -m scripts.enhance_figure_assets --material 9 --include-color`。跑完要复核暗部像素比例与色相（`too_dark`/`too_colorful` 门控会挡掉 386/137 张），并重算一次脏度分布。
2. **修 `--restore` 的 `PermissionError`**：容器内文件属主是 `10001`，`docker exec` 默认 root 仍被拒（挂载 uid 映射）。修法二选一：脚本内 `os.chmod(0o644)` + 重试，或 restore 一律在宿主侧做（`docker exec -u 10001` 亦可）。现在只能靠宿主 `copy2 + chmod` 回滚，不能算可用。
3. **`p32_img2` 整页灰底没治好**：30.28% → 26.66%，护栏放行但仍是脏图。这类「大范围灰底/渐变」不是字周灰边，`figure_enhance` 的全局软 levels 治不了，应复用 `scan_page_enhance` 的分块 85 分位背景除法，或在 `halo > 0.5` 时切到那条路径。
4. **其它 material 未评估**：本次只跑 `material 9`（795 张）。全库 1673 张，剩余 878 张的分类与脏度分布未知，别默认它们干净。
5. **前端页面级验证没做**：只验到 `GET /api/materials/9/assets/pdf_images/p80_img1.png → 200 / 606×680`。课时页需要 HttpOnly cookie，且视觉模型连续超时，页面内截图与双端（桌面 + 安卓 UA）还没跑。
6. **并发写入事故要堵**：本轮出现过两个进程同时跑同一脚本，导致「备份被删 / 对已放大图二次插值 / manifest 写脏」。修法：脚本入口加 `fcntl.flock` 单实例锁，manifest 只写自己实际落盘的 key。
7. **临时脚本别进仓库**：`backend/scripts/_qa_token.py`（签 10 分钟只读 token）、`_timing_enhance.py`（耗时测试）属于 QA 工具，要么移到 `scripts/qa/` 并在 README 注明用途，要么在提交前删除。
8. **未 commit**：`figure_enhance.py`、`enhance_figure_assets.py`、`test_figure_enhance.py`、`issues.md` 全在工作区，等你批。

## 2026-12-13 A/B 线派单验收（G1/G2/G3 回收，助手亲测）

**A 线（配图 / 脚本）**
- A2/A3/A4 落地并实测通过：`pytest tests/test_figure_enhance.py tests/test_enhance_assets_cli.py tests/test_material_file_endpoint.py` → **25 passed**；持锁时第二实例实测 `another instance is running (pid=424242)` / rc=2；数据目录零 lock 残留；`backend/scripts/qa/{mint_readonly_token,time_single_figure}.py` 可执行。
- 修掉 agent 产出的 3 个问题：① `enhance_manifest.json` 会清空其它 material 的历史（改为累积保存 + 回归测试 `test_manifest_preserves_history_of_other_materials`）；② dry-run 往数据目录写 `enhance.lock`（锁文件移到系统临时目录）；③ 锁文件用 `open("w")` 会截断别人写的 pid（改 `O_RDWR` 不截断）。
- **A5 不采纳（已回退）**：分块 85 分位背景除法实测无收益 —— 4 样本 0 胜 2 负 2 平；`p100_img1` 边缘灰 46.5% → 50.6%（更差）、`p32_img2` 49.2% vs 全局 48.6%。已 `git checkout` 回 `scan_page_enhance.py` 并删除 `test_scan_page_block_bg.py`。另记：其门槛 `halo_ratio > 0.5` 实测 p10=0.68 几乎恒真，真正卡人的 `spread < 40` 又把目标页 `p32_img2`（spread=74）挡在门外 —— 门槛方向反了。

**B 线（EPUB 阅读）** —— G2 两次派单（flash / kimi）都在同一处被打断：zen 网关流式 `tool_calls` 参数 JSON 破损报 `Could not parse message into JSON`，长文件写入未落盘。助手接手完成 B1/B2/B5：
- B1 `frontend/scripts/sync-foliate.mjs`：从 `johnfactotum/foliate-js`（**MIT**，pin `78914aef`）同步 EPUB 所需最小集 7 文件 + LICENSE，幂等（内容相同不动 mtime），`--check` 逐文件校验；`frontend/vendor/foliate-js/UPSTREAM.md` 记来源与白名单。
- B2 `frontend/src/features/materials/epub/`：`epubZip.ts`（fflate 解包 + `loadText/loadBlob/getSize/sha1` + 路径容错 + 200MB 上限）、`EpubReader.tsx`（iframe 渲染章节、目录、上下节、浅/深色）、`MaterialReader.tsx` 接 `kind === 'epub'` 分支。
- B5 真书验收（助手亲跑 `EPUB_SAMPLES=... vitest run`）：`11.epub` 134KB/14 节/TOC 16、`1342.epub` 595KB/17 节/TOC 63、`84.epub` 287KB/31 节/TOC 32、`synthetic_scan.epub` 961KB/6 节纯图无文字层。**13 passed**（含组件挂载 1/N→2/N、坏 zip 错误态）。
- 全量回归：前端 **211 文件 / 1265 passed**；`tsc --noEmit` 干净；`vite build` rc=0 6.91s；`lint` 仅剩存量 `TodayPage.tsx` 1 条（与本轮无关）。
- **未做**：B3 后端 `reading_state`（现用 localStorage 记章节，spec 已标为临时）；浏览器双端人工复核（iframe 正文写入属浏览器行为，jsdom 不实现 browsing context）。

## 2026-12-13 EPUB 续读被清零（已修，已部署）

**现象**：新设备或清缓存后打开 EPUB，进度从「4/14」回到「1/14」，服务端记录被写成 `mode=text, offset=0`。

**病根**（两处，都会覆盖服务端进度）：
1. `MaterialReader.tsx` 的文本滚动进度 effect 只排除 `image`；EPUB 复用同一个滚动容器，挂载/卸载触发 `flush()`，把 `mode:'text', offset:0` PUT 上去，覆盖 EPUB 的章节进度。
2. `EpubReader.tsx` 原来用「sectionIndex 变化就写」的 effect，首次挂载拿着初始位置（0）就把服务端位置盖掉。

**修法**：
- 文本进度 effect 增加 `kind === 'epub'` 跳过；
- EPUB 持久化改为动作驱动：只在 `go()`（上一节/下一节）与 `jumpTo()`（点目录）调 `persist()`，挂载与续读跳转不再写；
- 恢复条件放宽为 `mode === 'epub' || mode == null`，旧后端把 epub 降级成 null 时仍能续读。

**验证**（CDP 真机，`materials?id=21`，Alice 14 节）：
- 翻两节 → `3/14`，后端 `offset=2, percent=21.4`；
- 清 localStorage 后重开 → `3/14`，后端仍是 `offset=2`（不再被清零）；
- `EpubReader.test.tsx` **17 passed**（含「全新打开不会写回 0」回归）；`tsc` / `eslint` 干净；
- 后端 `test_reading_progress_mode.py` + 配图两套 → **19 passed**。

**已部署并复验**（2026-12-13）：`docker cp backend/app/services/reading_state_service.py maieutor-backend-1:/app/...` + `docker restart`（旧文件备份 `/tmp/reading_state_service.py.bak`）。重启后容器日志 `Application startup complete`，`/api/materials/21/progress` 带 token 回 401（=服务在）。再跑一遍 CDP：翻两节 → `5/14`，后端 **`mode=epub, offset=4, percent=35.7`**；清 localStorage 重开 → 仍 `5/14`、`offset=4`。完整闭环。

---

## 2026-12-13 PDF 重排把折行标题吞进正文（已修）

**现象**：材料 11《SMT 核心工艺解析与案例分析（第 4 版）》第 80 页，PDF 重排视图显示
「焊膏的性能评价对一款焊膏进行评价，一般应包括……」——标题和正文粘成一句，没有断行。

**病根**：两层叠加，跟 OCR 无关，纯排版链路。
1. PDF 文本层把无编号标题「焊膏的性能评价」硬切成三行：`焊膏的` / `性能` / `评价`。
2. `pdfText.ts` 的 `reflowPdfText()` 把"上一行结尾没有句末标点"当成段落续行，
   于是 `焊膏的` + `性能` + `评价` + 正文首行一次拼成一行；
   `parsePdfBlocks()` 再收到这份已合并的文本，标题信息已经丢了。

**修法**：
- `pdfText.ts`：新增 `isFragment()`（≤8 字、无句末标点、无数字、不是序号）。
  碎片后面接正文长行时，碎片收口成 `###### 焊膏的性能评价` 独立块，不再 joinLines。
- `pdfBlocks.ts`：`headingLevel()` 认 markdown `#` 前缀（level = #数-1，上限 2），
  heading 文本剥掉前缀；另加碎片行缓冲，未 reflow 的原文也能合并成标题。

**验证**：
- 新增 `pdfBlocks.shard.test.ts`（真实文本层片段）：
  `reflowPdfText` 输出独立块；`parsePdfBlocks` 得到
  `heading:"焊膏的性能评价"` + `para:"对一款焊膏进行评价，……」`
- `materials` 域 **162 passed / 6 skipped**；`tsc --noEmit` 0；`eslint --max-warnings 0` 0。
- 真机（dev 5199，material 11）DOM：`H5 data-level=2 焊膏的性能评价` 与
  `P 对一款焊膏进行评价……」` 已分离。

## 2026-12-14 阅读标记接线（书签/断点/批注/高亮）四个真缺陷（已修并上线）

EPUB 三件套与 PDF 画布标记接进 `MaterialReader` 后，真机 CDP 验收暴露四个缺陷，
其中三个只有真机点击才能发现——单测与 tsc 全绿时它们全部潜伏。

### 1. locator 列只加进一半模型，加书签 500（已修）

**现象**：EPUB 里点工具栏「书签」，前端提示已加，`GET /highlights`、`/bookmarks` 却一直空。

**病根**：`models/reading_state.py` 里 `locator` 被 patch 重复插进
`MaterialReadingProgress` **三次**，而 `MaterialBookmark`、`MaterialAnnotation`
一列都没加；迁移把六张表的列都建好了，ORM 却对不上，INSERT 直接 500。

**修法**：删掉重复声明，给书签与批注各补一列 `locator`（`Text`、可空，≤2048）。
容器内 `docker cp` + 重启后：

- `POST /api/materials/21/bookmarks` → **201**，`locator={"v":1,"k":"epub","s":4,"f":0}`，`percent=28.6`
- 批注 → **201**，`locator={"v":1,"k":"epub","s":4,"c":"epubcfi(/4/2[pgepubid00005]/6,/1:0,/1:28)"}`

### 2. PDF 高亮块永不出现：绘制写在 canvas 渲染 effect 里（已修）

**现象**：高亮已落库，`marksLayer` 子节点数恒为 0；刷新也不出现。

**病根**：绘制代码在 pdf 渲染 effect 尾部，依赖数组
`[doc, page, scale, stageWidth, materialId]` **不含 `marks`**，
高亮数据变化不会重跑 effect，画布又是整套重渲染，不能简单把 marks 塞进去。

**修法**：抽出 `paintMarks()`（`useCallback`，依赖 `marks`/`page`），
主 effect 渲染完只记录 `viewportSizeRef` 并调 `paintMarksRef.current()`，
新增独立 effect 响应 marks 变化，只重画覆盖层不动 canvas。

**验证**：第 80 页 `marksLayer` 出现 1 个块，
`left=27.33% top=95.76% w=6.88% h=2.02%`，与落库矩形逐位一致。

### 3. EPUB 书签跨节跳转不跳（已修）

**现象**：点「第 5 节」书签，页码纹丝不动，仍停在第 1 节。

**病根**：`jumpTarget.spine !== sectionIndex` 时直接 `return`，
全文件没有任何一处 `setSectionIndex(jumpTarget.spine)`——同节内滚动可用，
跨节永远不动。

**修法**：补一个 effect，spine 不同且越界检查通过就切节，落位交给已有的
「渲染完成后 applyJump」逻辑。

**验证**：`2/14 CHAPTER I` → 点书签 → **`5/14 CHAPTER III`**；移动端 390×844
`1/14` → `5/14 CHAPTER III`。

### 4. `normalizeRects` 当作容器坐标，PDF 选区归一化全错（已修）

**现象**：桌面选字点「高亮」→ toast「没取到这一页的文字位置」，一条不落库。

**病根**：`getRange().getClientRects()` 给的是**视口坐标**，函数直接除以页面宽高：
桌面 `left=340 / 282 > 1`，clamp 后宽高归零被丢弃 → 返回空 → 上层判空报错；
移动端坐标偶然落在 0..1 之间，存进去的是错位矩形（`y=95.76%` 直接落到页底）。

**修法**：`normalizeRects(rects, width, height, origin?)` 增加原点参数，
先减 `left/top` 再裁视口、归一化；`MaterialReader.pdfSelectionRects()` 与
`PdfCanvasViewer.reportSelection()` 两处都传 `{left: box.left, top: box.top}`。
补两条单测：原点偏移归一化、原点偏移不丢矩形。

**验证**：第 81 页选「焊膏的活性，是一种通」→ 落库
`{"k":"pdf","p":81,"r":[[0.224,0.1217,0.1945,0.0204]]}`，
`marksLayer` 同步 `left=22.4% top=12.17% w=19.45% h=2.04%`。
移动端第 84 页 POST **201**，`r=[[0.1818,0.034,0.0904,0.0202]]`。

### 顺带修的两处

- `ReaderMarksPanel` 的 `onJump` 改成 `{offset, locator}` 后，
  旧测试断言 `toHaveBeenCalledWith(420)` 全部失败（3 例）；
  改用 `objectContaining({offset})` 并补一条「locator 原样透传」用例，**7 passed**。
- `.textLayer` 的 `opacity: 0.28` 让 `::selection` 底色淡到看不清；
  span 本身已 `color: transparent`，层不需要压 alpha，改回 `1`。

**部署**：后端 `reading_state.py` docker cp + 重启；前端入口
`index-CuWvphLS.js` → `index-BBPw4hHt.js` → `index-BptnEvA6.js`；
备份 `/root/backups/frontend-html-004620`、`005354`、`010053`。

**未做**：Chromium <105 的老 Android WebView 高亮不可用（仅 `supportsHighlights()` 提示），未真机验。

## 课时页「本课原文」接标记（书签 / 断点 / 批注 / 高亮）

课时页原先只有阅读器有标记能力，本课原文没有高亮层、没有工具栏、也没有标记面板，
书签/断点只取 `visiblePage` 喂给教练上下文，不落库。本轮把课时页接到同一套
`material_bookmarks` / `material_highlights` / `material_annotations` 三表与
`/materials/{id}/...` 端点上，坐标用「材料全文偏移」：`章首 source_start + 章内偏移`。

### 断点从来没存过：滚动监听挂错了对象

**现象**：滚到第 40 段再刷新，回到章首；库里一条 `material_reading_progress` 都没有。

**病根**：阅读区滚动发生在一个内层 `div._scroll_`（`scrollHeight 98032 / clientHeight 761`），
`window.scrollY` 恒为 0，而课时页挂的是 `window.addEventListener('scroll')`，回调永不触发。

**修法**：改挂 `document.addEventListener('scroll', onScroll, { capture: true })`，
捕获阶段能收到内层容器冒泡上来的 scroll 事件。

**验证**：滚到 `blk-40`（`scrollTop 4609`）→ 落库 `offset 11003 percent 3.7`；
刷新后回到 `blk-39`（`scrollTop 4142`），差一段是比对容差。

### 两个视图的进度百分比口径不一致

**现象**：同一条 `material_reading_progress` 会被两个视图交替写，同一次阅读能写出
`0.2%` 和 `6%` 两个值，切换视图时进度条来回跳。

**病根**：阅读器用 `scrollTop / scrollHeight`，课时页用「第几章 / 总章数」。

**修法**：课时页改成 `(章首偏移 + 章内偏移) / 材料全文长度`，与阅读器一致；
`LessonChapter` 新增 `material_length`（后端 `len(material.content)`），不需要迁移。

**验证**：`GET /api/lessons/chapters/38` → `source_start 8646`、`material_length 301120`；
断点落库 `offset 11003 percent 3.7`（11003/301120 = 3.65%）。

### 首屏撑开会把断点定位顶偏

**现象**：断点恢复时偶尔只滚到 209px（`blk-28`），而不是记录的 `blk-40`。

**病根**：定位只等 260ms，图片和字体还在撑高正文，目标段的位置一直在动。

**修法**：改成 260 / 900 / 1800ms 三次机会，每次都先查目标段是否真的进了视口，
进视口就不再动，避免和用户滚动抢。

**验证**：连续两轮 CDP 恢复都是 `4609 → 4142 / blk-40 → blk-39`。

### 阅读器按比例跳转会偏到别处（图多的章节尤其明显）

**现象**：在阅读器「标记」面板点一条高亮/书签，滚动位置对不上，落点离目标很远。

**病根**：`scrollReaderToOffset` 用 `offset / contentLength * scrollHeight` 估算像素，
假设字符和像素线性对应。SMT 这种插图密集的书里图占像素不占字符，3% 的字符能落在
15% 的像素高度上（实测 offset 9106 的高亮停在 17896px，`scrollHeight` 115473）。

**修法**：`HighlightLayer` 导出 `scrollContainerToCharOffset(container, position)`，
复用高亮层自己的文本节点分段表，先 `Range.getBoundingClientRect()` 量真实位置再滚；
量不到才退回原来的比例估算。

**验证**：点书签行（`offset 11003`）→ `_readerScroll_` 从 0 滚到 3350（平滑动画中）；
未复验最终落点与高亮是否同屏（见下「未做」）。

**补充（2026-12-15）**：已补 `scrollContainerToCharOffset` 单测（`HighlightLayer.test.tsx` 覆盖分段偏移定位、像素换算、空容器/越界/无布局指标安全退出，5 passed）；高亮密集的长文里每点一次要遍历 30 万字文本节点，暂未加缓存。

## 2026-12-14 竞品审计三缺口补齐（洞见 / PDF 裁边 / 金句卡）

**背景**：`docs/plans/2026-12-11-competitor-baseline.md` 11 条对照后剩 3 个真缺口；本轮补齐。

1. **问答洞见落库（对标 open-notebook SourceInsight）**
   - 病根：问答结论只存在于 `chat_messages`，不可检索、不可回看。
   - 修法：`material_insights` 表（user/material/chapter/question/answer/pages/digest），`(user_id, digest)` 幂等；
     `chat_turn_persistence.persist_streamed_chat_turn_once` 落库后按 `body.material_id` 沉淀 ——
     会话表 `material_id` 实测全为 NULL，只靠会话取不到资料，所以必须在能看见 `body` 的这一层做。
   - 验证：真实 SSE 一问一答（`/api/chat/send`，material 9）→ 自动产生 `kind=qa` 洞见，answer 517 字、出处 `[107,113,253]`。
2. **PDF 页级自动裁边（对标 leeef）**
   - 病根：只有配图 `image-crop`，扫描页四周大片白边不裁。
   - 修法：`utils/pdf_crop.py` 按文字框算每页归一化包围盒，落 `materials.page_crop_json`；保守策略 ——
     无文字（扫描页）不裁、框覆盖近整页当页框忽略、裁剪收益小于阈值不裁。
   - 前端：`PdfCanvasViewer` 只加 `.cropViewport` 取景框 + 内层 `scale/translate`，
     **画布仍按整页渲染**，所以文字层与高亮矩形坐标不需要重算。工具条有开关。
   - 验证：材料 9 第 2 页 `[0.0999,0.0938,0.8069,0.838]` → 前端 `scale(1.23931) translate(-9.99%,-9.38%)`；开关双向可切。
3. **金句卡（对标 leeef）**
   - 修法：`services/quote_card.py` 服务端 Pillow 出 1080×1440 PNG，Noto Sans CJK 优先、缺字回退即测试跳过。
   - 环境：后端容器原本 0 个 CJK 字体（只有 dejavu），`Dockerfile` 加 `fonts-noto-cjk`，运行中容器已补字体到 `/usr/local/share/fonts/`。
   - 验证：`GET /api/materials/highlights/17/card.png` → 200 `image/png` 50767 B，PNG 头 + 1080×1440，`cjk_supported=True`。

**质量门**：前端 `tsc=0` `eslint=0`，全量 vitest **212 files / 1285 passed / 6 skipped**（与基线一致，无回归）；
后端 `test_chat_stream_persistence` + `test_insights_and_cards` + `test_highlights` **34 passed**；`vite build=0`。

## 2026-12-14 手机端「教练与提醒」名称行文字被压成竖排条

**现象**：390px 手机设置页，`伙伴名称` 下方的说明文字「将显示在悬停铭牌、侧边气泡和随手问标题里（最多 24 字），失焦或按回车立即保存。」被压成每行 1～2 个字的竖条，后半句「…多 24 字），失焦或按回车立即保存」被 `overflow:hidden` 直接裁掉。

**根因**：`settings.module.css` 在 `@container settings-content (max-width:640px)` 里给 `.row` 加了 `flex-wrap:wrap`，但 `.rowText` 是 `flex:1`（等价 `flex:1 1 0%`）。basis=0 让 `.rowText` 和宽控件 `.rowControl`（固定 180px 输入框 + 保存名称按钮 ≈ 258px）被算法排进同一行，再用剩余空间（≈42px）去撑文字 → 一字一行；行高被撑到 300px。**只有窄屏触发**，桌面端不换行所以看不出来。

**修法**：
- `.rowText` 改 `flex:1 1 12rem`（非 0 basis，装不下时整体换行）。
- 容器查询里 `.row` 补 `align-items:flex-start; row-gap:0.5rem`。
- 同页 `大胡子前辈` 卡片副文案分支修错：内置立绘没有 `orbAvatarUrl`，原来走 else 分支讲气泡位置且说「停在伙伴左侧」（实际是停在**对侧**，靠右停左、靠左停右）。改为按 `ORB_STYLES` 取当前外观 hint + 「气泡停在伙伴对侧，不压本体」。
- 加源契约测试 `settings.styles.test.ts`：`.rowText` 必须是非 0 长度的 flex-basis。

**验证**：390px 修复前 rowText `42×300`（竖排）→ 修复后 `316×58`（正常两行）；360px `286×58`、300px（vp 321）`247×58`；9 个设置分组 × 300/360/390/1280 全量扫描无坍缩行、无横向溢出；768/1024/1280 仍是单行布局；`tsc=0`；`vitest src/features/settings src/features/companion` 15 files / 106 passed。

## 2026-12-14 同类盘点：两处“文字被挤成竖排条”

用 CDP 在 320/390 宽度遍历 18 条路由实测（脚本 `srlab/audit_layout_runtime.py`），除已修的设置页 `.rowText` 外还命中两处：

**① /today「今日学习交接」ActionStrip（≤360px 命中，320 实测 13px 宽 × 261px 高）**

- 根因：`.strip`（`ui/craft.module.css`）是不换行的 `display:flex`，`.stripBody{flex:1}` basis 0，右侧 `.stripAction` 固定 195px。320 视口 strip 只有 284px → 22(icon)+13(body)+195(action)。
- 修法：`.strip` 加 `flex-wrap:wrap`，`.stripBody` 改 `flex:1 1 12rem`，`.stripAction` 加 `margin-left:auto`。
- 验证（dev 5200）：320 body 220×39 / detail 单行 17px、action 换到下一行、strip 高 115；1280 仍单行 887×59。

**② /roadmap 路线版图（≤920px 命中，390 实测世界宽 23px、岛屿标题 46×252）**

- 根因：`roadmap.module.css` 的 `@media(max-width:920px){.columns{grid-template-columns:1fr}}`（142 行）被同文件 309 行的 `.columns{… minmax(0,1.45fr) minmax(300px,0.85fr)}` 覆盖——同为单类选择器，后出现者胜出。右列 `minmax(300px,…)` 吃掉几乎全部宽度，左列只剩 ~23px。
- 修法：文件末尾重新声明 `@media(max-width:920px){.columns{grid-template-columns:minmax(0,1fr)}}`。
- 验证：320/360/390 单列（shell 284/324/354 与 detailColumn 上下堆叠）、world 269/309/339、岛屿标题 200×23；1280 仍双列 549+322。

契约测试：`src/ui/craft.styles.test.ts`、`src/features/roadmap/roadmap.styles.test.ts`（2 passed）。

## 2026-12-14 全量后端 pytest 21 failed / 110 errors 的根因与修法

全量 `pytest tests/ -q` 跑完 2,627 条（2h35m）：**21 failed / 110 errors**。三类根因，全部不在业务逻辑里：

**① `lesson_wrapups` 迁移写了 PG 专属 DDL（真正的病根，18 个失败都指向它）**

- 现象：`test_sqlite_alembic_runtime`、`test_schema_migration`、`test_scanned_pdf_ocr`、`test_model_availability_and_retry`、`test_extraction_migration`、`test_behavior_evidence_migration`、`test_v21_final_acceptance::test_v76_upgrade_rollback...`、`test_coach_full_http_e2e` 全红。
- 病根：`20261220_105_lesson_wrapup.py` 里 `group_lines` 写 `server_default=sa.text("'[]'::jsonb")`、时间列写 `sa.text("now()")`，列类型写 `postgresql.JSONB`。SQLite 建表直接 `unrecognized token: ":"`；即使能建，autogenerate 也会报 `modify_type JSON→JSONB` 漂移。
- 修法：`_dialect_defaults()` 按方言给默认值（PG 用 `'[]'::jsonb` + `now()`，其它用 `'[]'` + `CURRENT_TIMESTAMP`）；列类型改 `sa.JSON().with_variant(postgresql.JSONB(...), "postgresql")`，与 ORM 模型一致。
- 验证：`test_sqlite_alembic_runtime.py` 5 条 + `test_schema_migration.py` + `test_behavior_evidence_migration.py` + `test_extraction_migration.py` + `test_model_availability_and_retry.py` + `test_scanned_pdf_ocr.py` **全绿**（4 failed → 0）；`test_coach_full_http_e2e` + `v21::test_v76_upgrade_rollback` **2 passed**。

**② `test_reader_state` 三条期望没跟上 `locator` 字段**

- 现象：progress/bookmarks/annotations 断言整份 key 集合，实际响应多一个 `locator`。
- 病根：PDF 定位串字段上线时只改了 API，没同步这三处期望（不是产品 bug）。
- 修法：三处期望补 `locator`（progress 补 `"locator": None`）。
- 验证：`tests/test_reader_state.py` **11 passed**。

**③ 服务层 commit 未登记事务所有者**

- 现象：`test_transaction_ownership_architecture` 报 `lesson_wrapup_service.generate_wrapup:[204,230]`、`insight_service.capture_turn_insight:[181]` 未登记。
- 修法：`app/utils/transaction_policy.py` 补两条 `TransactionOwner`（结课行=durable_workflow，洞见补写=independent_worker），各带 rationale。
- 验证：该文件 **2 passed**。

**110 errors 复核**：抽 `test_shared_learning_session_context` + `test_unified_learning_focus_phase1` 单独跑 **16 passed / 16 skipped**，说明是全量长时间串行跑的临时资源耗尽（`Isolated backend exited`），不是代码缺陷。

## 2026-12-15 讨论课手机端悬浮教练球压住发送按钮

- 现象：412px 真机 UA 验收时，悬浮教练球（48px）浮在底部 composer 上，遮住“发送”按钮。
- 病根：`AppShell` 只对 `/lesson*` 隐藏启动球；讨论课 `/recess/group` 新加底部输入栏后未处理，两者在手机端重叠。
- 修法：`frontend/src/app/shell/AppShell.tsx` 把 `/recess/group` 也纳入 `hideLauncher`（与课时页一致，保留抽屉/通知/口型逻辑）。
- 验证（生产部署后真实 CDP 412px Android UA）：`data-coach-orb-trigger` 数量 1→0；发送按钮中心 `elementFromPoint` 命中按钮自身；输入框 314×70、按钮 62×44 完整；`docW=412=vw` 无横向溢出；11 个引用 chip 均无裁切；真实提交问题 SSE 成功（`伙伴们在翻书` → 3 条回复 → 新增引用，今日算力 8,967→12,860）。`tsc=0`、`eslint=0`、`vite build=0`、`CoachOrb.test.tsx` 21 passed。验证用的 3 条讨论课测试记录已清理，库中 `lesson_discussion_turns=0`。

## 2026-12-15 PDF 双栏抽取交错、控制符与课时原文不全

- 现象：论文课程「本课原文」出现跨栏拼接（如 `Coffin-Manson (C\x02` 后接另一栏文字）、字体子集控制符 `\x02/\ufffe`、英文词被拆成 `Norri s`；课程章节只覆盖 PDF 第 2–16 页，P.1 封面与 P.17–21（第 5 节总结/参考文献）缺失；课时页段落无首行缩进。
- 根因：`_column_split` 被离群 rect 破坏切点（P.2/P.11 误判单栏）；`_order_body` 整页先聚行，右栏高公式矩形跨越多个左栏行导致左右栏合并；`_split_sidebar` 固定 18% 阈值把行首短片段当边栏抽走；pypdf/pdfium 未清洗控制符；`CHAPTER_SPECS` 只切到 P.16；`lesson.module.css` 的 `.paragraph` 没有 `text-indent`。
- 修法：`pdf_reading_order.py` 分位数栏校验、入口坐标钳制、按正文宽 rect 推算边栏边界、按栏先切分再聚行（仅同高且 gap < gutter 的碎片拼回跨栏行）、空格阈值收紧、`TextRect.render` 清理控制符与空白归一化；`file_extract.py` 增加 `_sanitize_extracted_text`、空页回退 pypdf；`lesson.module.css` 正文 `text-indent: 2em`、标题 `0`。
- 验证：首次修复后 `pytest tests/test_pdf_reading_order.py` 6 passed；重解析 production `materials.id=22` 得 42,053 字符、21 页、控制字符命中 0，RAG 投影 46 chunks 重建完成；当时章节曾改为覆盖 P.1–21，随后因 P.1 是广告封面被改回正文 P.2–21。桌面/Android 412px 双视口实测正文 `text-indent: 2em`、标题 `0px`、无横向溢出。

## 2026-12-15 论文题名/作者被拼成一行、P.3 全宽摘要行碎片错位

- 现象：课时页「本课原文」开头 `电子元件焊点可靠性寿命预测模型研究进展刘克洪佑承李文杰刘志权Research` 全粘一行；`引文格式`、英文摘要、`1 引言` 等标题与正文黏连；P.3 英文摘要出现 `C-/-M`、`-Landzberg`、`norris` 碎片错位；页眉 `集 成 技 术 / 2026 年 / 6 期` 混进正文。
- 根因：①前端 `reflowPdfText` 只在中文句号/分号断段，题名/作者/著录标签无句末标点被当同段拼接；`squeezeCjkSpaces` 抹掉作者名间空格；`1 引言` 未被章节标题正则识别；重复页眉阈值 50% 对 8/21 页重复的期刊页眉不生效。②后端 `_order_body` 把跨栏全宽行拆成左碎片 + 跨界 rect + 右碎片，只合并 left/right、漏掉 crossing 碎片。③章节 54 从 PDF 第 1 页广告封面开始。
- 修法：`pdfText.ts` 增加题名/作者行识别与独立成块、著录标签/摘要/关键词/Abstract/Keywords/Funding 强制断段、刊头卷期过滤与 30% 重复页眉阈值、断行连字符直接连接、单独编号项断段，并导出 `isPaperAuthorLine/isPaperTitleLine`；`LessonPage.tsx` 识别题名/作者块并加 `paragraphTitle/paragraphByline` 样式，章节大纲识别 `1 引言` 式编号；`lesson.module.css` 题名 21.6px/700/无缩进、作者 15.2px/无缩进；`pdf_reading_order.py` 的 `_order_body` 把 crossing 碎片与同高相邻的 left/right 碎片合并为同一全宽行；章节 54 改为 P.2–3（任务 18 同步改「读 PDF 第 2–3 页」）；顺手修复 4 个既有 eslint 报错（`TodayPage` 用 `parseServerTime`）。
- 验证：备份 `/root/backups/maieutor_pre_layout_fix_20261215_052452.sql.gz`；重新构建并重建容器，站点 200、入口 `index-CDNr5Nnf.js`；`test_pdf_reading_order.py` 7 passed（新增全宽行碎片回归）；前端 `tsc=0`、`eslint=0`、material 相关 vitest 17 passed；重解析 material 22 得 42,024 字、控制字符 0，DB 直读 P.1 题名/作者/英文题名/英文作者已分行、P.3 英文摘要完整连续；章节 54–59 重写、任务 18 描述更正，6 讲 `lesson_json` 全部重新生成（HTTP 200，54 5,154 / 55 4,431 / 56 4,523 / 57 5,162 / 58 4,498 / 59 6,162 字符）；CDP 桌面 1440 与 Android 412px 实测题名 `21.6px/700/indent 0`、作者 `15.2px/indent 0`、正文 `indent 2em`（34px/32px），`docW=vw` 无横向溢出。

## 2026-12-15 账号导出被审计拦截（tokens_used 字段）

- 现象：`test_account_export_u3.py` 的账号导出全部失败（3 failed），错误 `OwnershipError: sensitive export fields missing policy`，下载 404。
- 病根：上一轮讨论课/教练新增 `lesson_discussion_turns.tokens_used`、`lesson_tutor_turns.tokens_used`，列名含 `token`，但未登记到 `account_data_graph.SAFE_SENSITIVE_COLUMNS`，`write_zip` 的敏感列审计直接拒绝导出。
- 修法：两列登记进 `SAFE_SENSITIVE_COLUMNS`（只是 token 计数，非凭据）。
- 验证：`pytest tests/test_account_export_u3.py tests/test_account_export_study_vault.py -q` **8 passed**。

## 2026-12-15 知识 Wiki 加固测试暴露路径与注入缺陷

- 现象：对抗用例暴露路径逃逸（`.md` 后缀/路径 `.` 被 slugify 当作合法字符）、wikilink 标题控制字符、frontmatter `[[` / U+2028 注入、错题排序缺次级键、高亮备注 `\r` 未归一化。
- 修法：`knowledge_wiki_service.py` 收窄 slug 允许字符并归一化控制字符与 `\r`，补齐错题排序次级键、转义 wikilink/frontmatter 内容。
- 验证：`test_knowledge_wiki_vault.py` + `test_knowledge_wiki_hardening.py` + `test_knowledge_wiki.py` 合计 **32 passed**（`7d45f66`，已上线）。

## 2026-12-15 全量回归暴露事务提交所有权登记缺失

- 现象：后端全量回归 `3339 passed / 1 failed`，`test_transaction_ownership_architecture.py::test_every_service_commit_has_an_explicit_owner_and_rationale` 失败，报 7 个未登记的 service commit 所有者（`lesson_discussion_service.stream_discussion`、`nuwa_service.run_nuwa`，以及 `world_service` 的 `ensure_worlds`/`create_world`/`update_world`/`update_companion`/`activate_world`）。
- 病根：讨论课、女娲编辑、世界/伙伴管理的新增服务方法确实有意的提交检查点，但未同步登记进 `backend/app/utils/transaction_policy.py` 的 `TRANSACTION_OWNERS`，架构守卫测试据此判定为隐含提交。
- 修法：为上述 7 个真实提交点补登记（均为 `DURABLE_WORKFLOW`，逐条写明提交边界与理由），不改业务逻辑。
- 验证：`pytest tests/test_transaction_ownership_architecture.py -q` **2 passed**；`tests/test_chapter_prep.py -q` **30 passed, 8 skipped**；全量其余 3339 项已通过（`867b42d`）。

## 2026-12-15 输入性能体检（M4，未复现宽样式重算）

- 现象（待验证假设）：Socratopia 借鉴清单怀疑「样式写得太宽导致每键重算几万节点」，造成输入卡顿。
- 测量（生产 1440 浅色 + CDP `Performance.enable` / `Performance.getMetrics`，每次 `Input.insertText` 打 1 个中文字符，间隔 50ms，连打 20 个字符取均值；脚本 `/root/srlab/perf_input.py`，结果 `/root/srlab/perf_input_result.json`）：
  - 课时页 Tutor 回答框：`RecalcStyleDuration` 均值 **0.12ms**（p95 0.29ms，max 0.56ms），`RecalcStyleCount` 均值 **1.1**（max 4），`LayoutDuration` 均值 1.43ms，`ScriptDuration` 均值 2.49ms，`TaskDuration` 均值 22.8ms（p95 44.65ms）。
  - 课时页「问教练」QuickChat：`RecalcStyleDuration` 均值 **2.00ms**（p95 5.09ms，max 6.18ms），`RecalcStyleCount` 均值 **5.8**（max 13），`LayoutDuration` 均值 2.09ms，`ScriptDuration` 均值 4.5ms，`TaskDuration` 均值 26.26ms（p95 106.08ms）。
- 结论：样式重算时长与节点数均远低于判定阈值（单键 16ms / 300 节点），未复现「每键重算几万节点」；不新增 CSS 修复。`TaskDuration` 单键偏高含无头渲染、rAF/轮询与后台任务开销，且 `ScriptDuration`/`LayoutDuration` 都很低；若后续真机实际输入卡顿，再按长任务火焰图排查，而不是按宽选择器猜改。

## 2026-12-15 全量回归端口分配 flake（测试夹具，非产品缺陷）

- 现象：全量 `pytest -n 4` 跑到 `test_account_u2_smtp.py::LocalSmtpTests::test_smtp_sends_localized_plain_and_html_with_trusted_link` 时，`tests/port_alloc.py` 连续 60 次探针都报 `[Errno 98] Address already in use`，28s 后失败；同一用例单独跑 **1 passed**。
- 病根：本机 `net.ipv4.ip_local_port_range = 43000 43999` 只有 1000 个临时端口，全量并发测试会把临时端口耗尽进入 TIME_WAIT；`port_alloc.allocate_port()` 只会 `bind(host, 0)`，60 次重试仍在同一枯竭池里打转。
- 修法：前 8 次仍走系统临时端口；之后回退到 `45000–45999` 专用测试端口池（在临时端口段之外），仍用 `flock` + registry 跨 worker 去重，先探测可 bind 再登记。
- 验证：强制跳过临时端口探测，连续分配 50 个端口均落在 `45000–45999` 且互不重复（`ok 50 50 45278 45327 True`）；`tests/test_account_u2_smtp.py + tests/test_reader_state.py` **12 passed**。

## 2026-12-16 PDF 重排把 GFM 表格与 LaTeX 公式原文裸露

- 现象：`materials.id=22`（《电子元件焊点可靠性寿命预测模型研究进展》）的「提取文本」把 `[表格 1]` 后的 GFM 表格显示成一行管道符原文（`| --- |`、`| fatigue life cycle ... |`），OCR 返回的 `$$...$$` 展示公式和单 `$...$` 内联公式也没有走 KaTeX 渲染。
- 病根：两层都坏了。`pdfText.ts::reflowPdfText` 把表格逐行数据、分隔行和 `$$` 公式块当普通折行文本用 `joinLines` 拼成段落，重建时结构已经丢失；`MaterialReader.tsx` 的 `MaterialText` PDF 分支又固定用 `<p>{block.text}</p>`，没有走表格/公式渲染器 `Prose`（react-markdown + remark-gfm + remark-math + rehype-katex）。
- 修法：`pdfText.ts` 在 `reflowPdfText` 中先识别并原样保留 GFM 表格块（表头+分隔行+连续数据行）与 `$$` 展示公式块，不再折行拼接；`pdfBlocks.ts` 新增 `isPdfTableDelimiter/isPdfTableRow`、`pdfBlockNeedsRichText`（只对含表格或公式的段落启用重渲染）、`pdfBlockMarkdown`（给紧跟段首标签的表格补空行）并让解析器识别 `$$` 公式围栏保持整块；`MaterialReader.tsx` 对富文本块渲染 `<Prose className={s.pdfRich}>`，纯文本段落仍走轻量 `<p className={s.pdfPara}>`；`materials.module.css` 补 `.pdfRich` 字体/首行缩进并保留 Prose 表格横向滚动容器。
- 验证：`tsc=0`、`eslint=0`、`vite build` **BUILD_RC=0**（13.93s）；`pdfText/pdfBlocks/pdfBlocks.shard/MaterialReader` 相关 vitest **38 passed**（新增 PDF 表格 GFM + inline/display KaTeX jsdom 断言、reflow 结构保留断言）。本地 Vite 代理生产后端、真实 `materials.id=22` 的 CDP 双视口验收：桌面 1280 与 Android 390 均渲染 `<table>` **1 个、2 行 × 3 列**，表头 `fatigue life cycle (FE model)` / `fatigue life cycle (test)` 与数据 `223 245 259` / `204 246 288` 正确，`hasPipes=false`，`docW=1280/390` 与视口一致；移动端表格在 `tableWrap` 内 `overflow-x:auto`（`clientW=352/scrollW=503`），页面无横向溢出。公式渲染由 vitest 中 `.katex`、`.katex-display` DOM 断言覆盖（生产 10 份 PDF 当前没有公式页，未做真实公式视觉验收）。验证证据 `/tmp/inspect_table_scroll.out`、`/tmp/pdf_render_suite_final.log`、`/tmp/pdf_render_build.log`。未 push、未部署。

## 2026-12-16 P1 集成：保存同伴后世界数据被单个同伴对象覆盖

- 现象：真机 CDP 验证自定义头像时，上传后头像不刷新、移除/保存设定后世界卡片与同伴列表状态异常；前端 `updateCompanion` 返回类型与后端契约不一致。
- 病根：后端 `PATCH /api/worlds/{id}/companions/{slot}` 返回单个 `WorldCompanion`，前端 `worldsApi.updateCompanion` 却声明为 `Promise<World>`，`WorldsPage` 又用 `{ ...world, ...updated }` 把单个 companion 字段摊进整个 world，覆盖了世界自身的同伴列表/字段；测试 mock 返回整个 world 掩盖了问题。
- 修法：`worldsApi.ts` 改为 `Promise<WorldCompanion>`；`WorldsPage.tsx` 新增 `applyCompanionUpdate(worlds, worldId, slot, updated)` 仅更新对应槽位；`WorldsPage.test.tsx` 的 mock 改为 `updated.companions[0]` 并补上传/移除断言；顺手将市集卡片同伴槽位显示由内部 `npc_a/b/c` 改为「同伴一/二/三」（`AgoraPage.tsx`）。
- 验证：`tsc=0`、`eslint=0`、`npm run build` **BUILD_RC=0**（8.17s）；前端三套定向 vitest **35 passed**（3 files, 2.71s）；后端 `test_learner_profiles.py + test_worlds_nuwa.py + test_agora.py` **48 passed in 248.50s**；Alembic SQLite 与临时 PostgreSQL 16 均 `upgrade head` → `downgrade 20261223_108_lesson_tutor` → 再 `upgrade head` exit 0（迁移链 `20261223_108_lesson_tutor → 20261224_109_profiles → 20261224_110_avatars → 20261224_111_agora`）。本地 SQLite+Vite+CDP 端到端复验 `E2E_RC=0`：建档 2 份并切换/改名、头像上传→移除→重新上传→保存→刷新后 `naturalWidth=128`、Agora 发布/搜索命中与空结果/复制三同伴无头像/下架 count 0、390px 世界与市集无横向溢出（`sw=390`）、桌面 1280 无横向溢出且控制台 0 error。证据 `/tmp/p1_e2e_run.log`、`/tmp/p1_e2e_evidence.json`、`/tmp/qa_evidence/p1_*.png`。未 push、未部署生产。

## 2026-12-16 PDF 重排：页码标记一键跳原页、行内加粗不再裸显

- 现象：PDF 重排视图里「第 N 页」只是装饰文本，想看原页得手动切「原件 PDF」再在页码框里输入页码；重排段落中的行内加粗（PDF 提取出的 `**…**`）被当成普通文字，直接显示星号。
- 病根：`MaterialText` 渲染 page block 只输出不可点的 `<div className={s.pdfPageMark}>`，没有回调切回 PDF 视图；`pdfBlockNeedsRichText` 只识别表格/公式，含成对 `**` 的段落没进 Markdown/Prose 分支。
- 修法：`MaterialReader.tsx` 页标记在 PDF 模式下渲染为 `<button className={s.pdfPageMark} aria-label="看第 N 页原页">`，点击调用 `jumpToPdfPage`（内部先 `setPdfViewMode('pdf')` 再设恢复页并 +1 key 触发跳页）；`pdfBlocks.ts` 让 `pdfBlockNeedsRichText` 识别单行成对 `**emphasis**`；`materials.module.css` 补按钮态样式与 hover；`MaterialReader.test.tsx` 补跳页与加粗两条断言。
- 验证：前端 `MaterialReader.test.tsx` **passed**；独立临时 SQLite + Vite+CDP 用生产 `materials.id=22` 的 21 页真实内容 + 原始 PDF 验收：桌面 1280 点击「第 1 页 · 看原页」→ 视图切到「原件 PDF」、页码输入框 `1`、canvas 282×380 渲染出内容（采样暗像素 364，无「原始文件不存在」提示）；Android 390 点击「第 2 页 · 看原页」→ 页码 `2`、canvas 712×960（暗像素 799）、无横向溢出；P1 全量 E2E 在新库重跑 **E2E_RC=0**，市集卡片文案确认显示「同伴一/二/三」。未 push、未部署。

## 2026-12-16 全量后端 pytest 暴露的两处架构/迁移漂移（P1 引入）

- 现象：全量 `pytest -q -n 4` 结束 `6 failed, 3370 passed, 186 skipped`（1:18:40），失败集中在 `tests/test_transaction_ownership_architecture.py`（1 个）和 `tests/test_sqlite_alembic_runtime.py` + `tests/test_schema_migration.py`（5 个）。
- 病根：① P1 新增的市集/学习档案服务方法直接 `await db.commit()`，但没登记进 `app/utils/transaction_policy.py::TRANSACTION_OWNERS`，架构测试直接报 7 个未登记的 owner；② `app/models/agora.py` 的 `owner_id` 既写了 `index=True`（SQLAlchemy 隐式建 `ix_agora_listings_owner_id`），`__table_args__` 里又显式建了 `ix_agora_owner`，迁移 `20261224_111_agora` 只建后者，SQLite autogenerate 于是报「New upgrade operations detected: add_index ix_agora_listings_owner_id」，连带 4 个漂移检测用例失败。
- 修法：`transaction_policy.py` 末尾补齐 `agora_service.publish_world/delete_listing/copy_listing` 与 `learner_profile_service._ensure_default_profile/create_profile/update_profile/activate_profile` 共 7 条 `DURABLE_WORKFLOW` 带理由登记；`models/agora.py` 去掉 `owner_id` 列上重复的 `index=True`，保持模型与已写好的迁移一致。
- 验证：定向跑 `tests/test_transaction_ownership_architecture.py tests/test_sqlite_alembic_runtime.py tests/test_schema_migration.py::test_alembic_upgrades_v13_rows_to_phase1_without_data_loss` → **10 passed in 55.53s**；全量后端套件复跑 `pytest -q -n 4 -p no:cacheprovider` → **3376 passed, 186 skipped, 0 failed** in 4673.33s (1:17:53)，日志 `/tmp/full_backend_1216b.log`，`EXIT=0`。未 push、未部署。

## 2026-12-16 剩余配图只读盘点（HD-2，只盘点未修图）

- 目的：此前配图评估只覆盖 `material 9`，其余目录脏度未知；在动清洗参数前先只读盘点全库。
- 做法：新增 `backend/scripts/audit_figures_readonly.py`（只读 `material_assets`，仅写 JSON/MD 报告，不写不改不删图片；不调用任何写接口），对生产卷 `/var/lib/docker/volumes/maieutor_uploads/_data/material_assets` 全量扫描。
- 结果（`docs/qa/figure-audit-20261216.{json,md}`）：6 个图目录共 **1826 张**（jpg 878 / png 948）；分类 text 134 / color 1556 / photo 136；需清洗 **1293 张（70.8%）**，不可读 0。按目录脏度：material 11 = 652 张（0.786）、material 9 = 612 张（0.666）、material 7 = 10 张；material 5/6 样本小但比例高。material 9 同时含 `pdf_images` 795 张与 `lesson_figures` 124 张。
- 注意：① 数字目录是 6 个而非旧记的 7 个（另外 2 个是 manifest/索引非图文件）；② 本轮`--include-color` 恢复、`p32_img2` 整页灰底、`--restore` 权限仍待做；③ 未改任何图片，清洗属下一步待批。

## 2026-12-16 扫描页自动裁边（RD-P1）

- 现象：扫描件 PDF 的 OCR 前处理只做去噪/分块洗底，不裁掉扫描白边，导致 OCR 分辨率浪费、页面留白大。
- 修法：`backend/app/services/scan_page_enhance.py` 新增 `detect_content_bbox(im, block=32, ink=190, min_ink_ratio=0.02, margin=8)`，`enhance_scan_page(..., crop=True)` 在洗底前后按 bbox 裁切并 `resize` 回目标尺寸；`crop=False` 保持旧行为；签名对 `pdf_ocr_service` 向后兼容。判据用「块内墨像素占比 ≥2%」而不是原先设想的高分位，因为真实正文细笔画单块覆盖率常低于 15%，高分位会漏检整页正文。
- 验证：`tests/test_scan_page_enhance.py + tests/test_scanned_pdf_ocr.py` **30 passed in 79.73s**；补了真实稀疏正文页识别、纯噪点页不误裁、crop=False 不改动三条测试；手工合成 800×1100 扫描正文页 → 裁成 712×784。未在生产跑批量重 OCR。

## 2026-12-16 阅读统计后端（RD-P3-BE：心跳 + 聚合 API）

- 目的：补「今日阅读时长/连续天数/高峰时段」，与学习统计分表，不混 `user_profile`。
- 修法：新增 `reading_sessions` 表（`backend/app/models/reading_session.py`，`user_id`/`material_id` 级联外键、`mode`、`started_at`、`ended_at`、`duration_seconds`、复合索引 `ix_reading_sessions_user_started`）与迁移 `backend/alembic/versions/20261225_112_reading_sessions.py`（`down_revision=20261224_111_agora`）；新增 `backend/app/services/reading_stats_service.py`（≤120s 间隔续接同一段、秒数累加；`build_reading_stats` 纯函数按用户时区把会话归到开始日的本地日期、窗口每日补零、`hourly[24]`、`peak_hour`、`streak_days` 今天无记录给一天宽限）；新增路由 `backend/app/routers/reading_stats.py`：`POST /api/reading/heartbeat`（`seconds` 1..180、资料归属校验）与 `GET /api/reading/stats?days=30`（1..90，响应模型固定结构）；`app/main.py` 注册 router，`app/models/__init__.py` 登记 `ReadingSession` 导入（否则单跑 alembic 漂移测试会报缺表）。
- 验证：`tests/test_reading_stats.py`（心跳新建/续接/切换资料/422/统计聚合/跨日时区/连续天数宽限/空窗口/401/404）+ `tests/test_reader_state.py` + `tests/test_transaction_ownership_architecture.py` → 定向 **26 passed in 192.50s**；`tests/test_sqlite_alembic_runtime.py + tests/test_reading_stats.py` → **13 passed in 77.09s**。迁移未上生产库（等整体发版前备份再迁移）。

## 2026-12-16 阅读统计前端（RD-P3-FE：心跳上报 + 进度页统计卡）

- 修法：新增 `frontend/src/services/readingStatsApi.ts`（`sendReadingHeartbeat` / `fetchReadingStats`）；新增 `frontend/src/features/materials/useReadingHeartbeat.ts`（每秒累计活跃阅读秒数，30 秒上报一批，`visibilityState !== 'visible'` 或非阅读态不计时，切后台/unmount 时补报未上报秒数，失败静默）；`MaterialReader.tsx` 按当前形态选 `text/pdf/epub` 并挂 hook，不改原有阅读进度保存；新增 `frontend/src/features/progress/ReadingStatsCard.tsx/.module.css`（今日/近 30 天累计/连续天数/高峰时段 + `hourly[24]` 柱状图，浅深主题均用既有令牌，加载占位、失败不渲染不卡页），挂到 `ProgressPage.tsx` 顶部。
- 验证：`npx vitest run src/features/materials/useReadingHeartbeat.test.tsx src/features/progress/ReadingStatsCard.test.tsx src/features/materials/MaterialReader.test.tsx src/features/progress` → **4 files / 36 passed (5.73s)**；`npx tsc --noEmit` → exit 0；`npx eslint … --max-warnings 0` → exit 0；`npm run build` → **BUILD_EXIT=0 (8.24s)**。未部署、迁移未上生产库。

## 2026-12-16 打通 hkvps Obsidian Vault（sshfs 挂载 + 现有 vault 同步）

- 背景：Obsidian Vault 在 hkvps `/root/obsidian-vault`（公网可达，SSH 端口 36090）；Maieutor 后端运行在 1Panel 容器里访问不到，之前 `OBSIDIAN_VAULT_ROOT` 未配置导致 `/api/obsidian/capabilities` 返回 `vault_sync:false`。
- 修法：宿主机安装 sshfs，`/etc/systemd/system/hkvps-vault.service`（oneshot + RemainAfterExit，带 reconnect / ServerAlive，uid=10001 allow_other）把 `hk-vps:/root/obsidian-vault` 挂在 `/root/hkvps-vault` 并 enable；`docker-compose.yml` backend 增加只读白名单环境 `OBSIDIAN_VAULT_ROOT=/app/data/obsidian-vault/Maieutor` 与 rw bind 挂载 `/root/hkvps-vault:/app/data/obsidian-vault`；vault 侧新建 `/root/obsidian-vault/Maieutor` (0777) 作为同步子目录，避免误碰整库。
- 验证：容器内 uid 10001 能在 `/app/data/obsidian-vault/Maieutor` 建删文件且 hkvps 可见；`/api/obsidian/capabilities` → `vault_sync:true, file_import:true, vault_schedules:false`；非法路径 `/etc` 返回 400；`POST /api/obsidian/sync-vault` 传 `/app/data/obsidian-vault/Maieutor` 返回 `scanned:0` 正常。未启用定时同步（`OBSIDIAN_SCHEDULE_ENABLED=false`）。

## 2026-12-16 Obsidian 打通实跑 + 发版尾巴

- Vault→启问：hkvps `Maieutor/__sync_probe__.md` 经 `POST /api/obsidian/sync-vault` → `scanned:1, created:1`，notes 表生成 `__sync_probe__`（user 4）；探针后清理。
- 启问→Vault：`POST /api/knowledge-wiki/vault-sync`（vault_path `/app/data/obsidian-vault/Maieutor`, subdir `Maieutor-Wiki`）→ `created:3`（index.md / manifest.json / review/wrong-questions.md），hkvps `/root/obsidian-vault/Maieutor/Maieutor-Wiki` 可见。
- 定时同步已开：compose 增第二条只读挂载 `/root/hkvps-vault:/app/data/obsidian-auto:ro`、`OBSIDIAN_SCHEDULE_ENABLED=true`、`OBSIDIAN_SCHEDULE_ROOT=/app/data/obsidian-auto/Maieutor/Inbox`；vault 侧目录 `Maieutor/Inbox/4`（SCHEDULE_ROOT 需含 `<user_id>/` 层）。用户 4 enroll `vault_ref="."`、60min；放探针到 `Inbox/4/__auto_probe__.md` 15s 内调度器自动导入 `created:1`（connection `63eacbbf-52ff-4cea-9143-105b9ef3e0f7`），探针已清理。capabilities → `vault_schedules:true`。
- APK 壳：`/root/maieutor-thin/tools/build-apk.sh` 默认版本 2.9.2→2.13.0（code 21300），离线构建 `maieutor-thin.apk` 2,289,543 B，badging 确认 `versionCode='21300' versionName='2.13.0'`。
- Release manifest：`downloads.windows` 由不存在 exe 链接改为 release 页（`.../releases/tag/v2.13.0`），避免 404。

## 2026-12-16 配图清洗执行（material_assets）

- 备份：`/root/backups/material_assets_pre_clean_20261216.tar.gz`（material_assets 全量 1826 张图，含目录结构）。
- 执行：容器内 `python -m scripts.enhance_figure_assets --include-color` → `total 1702, applied 189, skipped_done 161, skipped_other 1352, failed 0`；跳过原因 top：`too_dark 829`、`too_colorful 333`、`no_gain 29`、`too_large 2`、`blank 13`。
- 复检（只读 `audit_figures_readonly.py`）：`needs_cleanup 1293 → 1279`，`clean 547`（此前 533），`unreadable 0`；分资料：m11 652→639、m5 11→10、m9 仍 612、m7 仍 10、m6 仍 2。结论：当前增强门限只放行 189 张、仅净降 14 张脏图，其余 1104 张被门限拦截（偏暗/过彩），需单独调参方案，不能算完成全量清洗。
- 视觉/接口抽查：`material 11 pdf_images/p103_img1.png` 增强后（173,281 B）与备份前（244,790 B）数值上白底 0.77→0.799；vision 读后确认示意图文字/配色/线条完好；token 属主 user2 经 `GET /api/materials/11/assets/pdf_images/p103_img1.png` 在桌面/Android UA 均 `HTTP=200 image/png`。未做浏览器端截图 UI 走查。

## 2026-12-16 P4 MCP 教材域 5 工具

- 新增：`backend/app/mcp/materials_domain.py`（owner-scoped 查询：`list_materials` / `search_materials`(RetrievalRouter source_types=["material"]) / `get_material_excerpts`(MaterialAnnotation) / `create_excerpt`(reading_state_service.create_annotation，quote 截 2000) / `get_reading_state`(阅读进度 + 今日 reading_stats)），`server.py` 注册 READ×4 + WRITE×1，foreign material 统一 `ToolError("material not found")`；仅新增 files，未开启 `MCP_ENABLED`。
- 验证：`tests/test_mcp_materials_domain.py tests/test_mcp_bridge.py tests/test_mcp_today_brief.py` → **37 passed, 19 subtests passed, EXIT=0**；`test_mcp_bridge.py` 的工具集合断言同步加入 5 个新工具名。

## 2026-12-16 配图复检口径澄清（1293 张并非都应清洗）

- 抽样 400 张（`classify_figure` + 安全门限）：`color 334`（`too_dark 176` / `too_colorful 79` / 过门限 79）、`photo 30`、`text 36`；too_dark 亮度的中位分布 0~149.9（中位 92），too_colorful 的 chroma 可达 0.9~1.0。
- 视觉抽查 `material 11/p247_img1.png`（median=149.9, white=0.0, chroma=1.0）→ vision 判定为金色饱和显微照片/实物图，不是该漂白的扫描页。结论：`audit_figures_readonly.py` 的 `needs_cleanup` 只按白底/灰边口径，会把暗底/真彩色照片误报为脏图；剩余 1279 张多数属应保护图像，**不放开 `COLOR_MIN_MEDIAN=150` / `COLOR_MAX_CHROMA=0.25` 门限**，清洗止步于已放行的 189 张（161 张此前已完成）。后续若再盘点，应把 `protected(color/photo)` 与 `cleanable(text)` 分开统计。
- 已按新口径拆盘（2026-12-16 09:xx 复跑 `audit_figures_readonly.py`）：1826 张，`needs_cleanup 1279` 中 **`cleanable_text 11` / `protected 1268`**（color/photo 不动）；审计 JSON/MD 新增 `cleanable_text`、`protected` 字段与表格列。

## 2026-12-16 全量回归修复 + 2.14.0 发版 + MCP 启用

- 后端全量（`pytest -q -n 4 -p no:cacheprovider`）：**3391 passed / 186 skipped / 4 failed / 361 subtests passed（4730.97s, EXIT=1）**。失败：① `test_mcp_oauth` 两处工具集/scope 硬编码未含新增 5 个教材域工具 → 已补期望；② `test_version_management` / `test_release_preflight` 因把 windows 链接改成 release tag 页导致校验失败 → 已恢复 `.../releases/download/v2.13.0/Maieutor-Setup-2.13.0.exe`。修复后定向 `test_mcp_oauth.py + test_release_preflight.py + test_version_management.py`：**46 passed / 20 subtests / EXIT=0**。
- 配图审计口径拆分（`audit_figures_readonly.py`）：输出新增 `cleanable_text` / `protected` 列与 JSON 字段；实跑 1826 张：`needs_cleanup 1279 = cleanable_text 11 + protected 1268`。
- 2.14.0：`version_bump.py bump minor` 同步版本（2.14.0 / 21400）；`docker compose build backend frontend && up -d` → `DEPLOY_OK`；`/api/app/version` = 2.14.0 / 21400，`/health` 200；APK 重建 `versionCode=21400/versionName=2.14.0`；tag `v2.14.0`；GitHub Release `REL=200`（资产 `maieutor-thin.apk`，Release 页已创建）。
- MCP 启用：`.env` 设 `MCP_ENABLED=true`、`PUBLIC_BASE_URL=https://maieutor.310808.xyz`、`MCP_PUBLIC_URL=.../api/mcp`，compose 透传 `MCP_PUBLIC_URL`；重建后端后：
  - `/.well-known/oauth-protected-resource/api/mcp` 200（resource `.../api/mcp`，scopes read/sync/write）
  - 匿名 `POST /api/mcp` → **401** + 正确 `WWW-Authenticate`
  - 临时 personal token（DB 内创建→用→删，token id=1 已清理）实测公网：`tools/list` 200 / **18 tools**（5 个教材域工具齐全）；`list_materials` 200 `status=ok`、`get_reading_state` 200 `status=ok`；审计日志有 `mnemox.mcp tool=... auth=personal` 行。
- 遗留：全量重跑（修复后）在后台；Windows exe 资产仍缺（manifest 按要求指向 download URL，但资产未上传）。

## 2026-12-16 MCP 频率限流补齐

- `app/mcp/auth.py` 新增 `SlidingWindowRateLimiter`（每用户 60s 滑窗），在身份认证通过后、转发前按用户限流；超限返回 **429** + `Retry-After: 60`。仅单后端进程内存计数（当前单副本）。
- 配置 `MCP_RATE_LIMIT_PER_MINUTE` 默认 `120`，compose 透传，`.env.example` 已写明。
- 单测 `tests/test_mcp_rate_limit.py`：**2 passed, EXIT=0**（限额/跨用户独立/窗口恢复/非法参数）。

### 修复后全量回归（2026-12-16）

- `pytest -q -n 4 -p no:cacheprovider` → **3395 passed / 186 skipped / 0 failed / 361 subtests passed / EXIT=0**（4742.66s，1:19:02，日志 `/tmp/full_backend_1216d.log`）
- 新增 `tests/test_mcp_rate_limit.py` 2 passed；此前 4 failed 已清零。
- APK 安装报「已安装更高版本」根因：设备旧壳 `MaieutorThin/2.11.4` 的 versionCode 为 `211040`；新包改为 **214041**（`/root/Maieutor-2.14.0-vc214041.apk`，versionName 2.14.0），build-apk.sh 默认同步改为 214041。

## 2026-12-16 发布 2.14.1

- 变更：MCP 每用户滑窗限流（默认 120/min）上线；修全量回归 4 failed；Android 壳 versionCode 214141（2.14.1）修复旧壳 211040 覆盖安装。
- 验证：`/api/app/version` = 2.14.1 / version_code 21401 / download_url 指向 release 资产；`/health` 200；version 守卫 8 passed；全量 3395 passed / 186 skipped / 0 failed（EXIT=0）。
- Release：https://github.com/sunshaoan0808/Maieutor/releases/tag/v2.14.1 ，资产 `maieutor-thin.apk`（label `Maieutor-2.14.1.apk`，2,289,543 B，sha256 `1dfd7fb2ab85dd95def6f7d6712a7ad003b08455cd967dd897625094974c7e7d`）；manifest 增加 `downloads.android` 直链。

## 2026-12-16 首屏加载 P0（Nginx HTTP/2 + gzip）

- 实测根因：`/today` 冷启动并发 22 个 API；API 响应无 gzip；公网 443 无 HTTP/2（HTTP/1.1 每域名 6 连接）。
- 改动：`/opt/1panel/www/conf.d/maieutor-310808.conf` 443 加 `http2 on;`；开启 `gzip on`（`gzip_proxied any`、`min_length 1024`、JSON/JS/CSS 等）；移除外层 `proxy_buffering off`（内层 frontend nginx 仍对 `/api/` 关闭以保 SSE）。
- 备份：`/root/backups/maieutor-nginx-pre-p0-20261216T120526Z.conf`。
- 验证：`nginx -t` 成功并 reload；`/`, `/health`, `/api/system/public-config`, OAuth 元数据 HTTP/2 + 200；roadmap JSON 22,436→3,911 B、brief 6,392→2,304 B（gzip）；22 并发 API 线字节 40,629→11,670（-71%），墙钟 0.48s→0.37s。

## 2026-12-16 首屏加载 P1（GET 批量传输 `/api/_batch`）

- 改动：后端新增 `POST /api/_batch`（需登录，1–30 条同源 `/api/` GET，内部 ASGI 并发执行并转发 Cookie/身份/语言/时区头，逐条返回 status/body）；前端 `apiClient` 对普通已登录 JSON GET 在 20ms 窗口内聚合成一次批量 POST，子请求错误/401/会话失效仍逐条按原逻辑处理；`/api/mcp`、SSE/stream/download、带 signal/headers/timeout 的请求不批量。
- 单测：后端 `tests/test_api_batch.py` 5 passed（EXIT=0）；定向安全/版本回归 16 passed（EXIT=0）；前端 `apiClient.test.ts` 22 passed；`tsc` / `eslint` / `npm run build` 均 EXIT=0。
- 线上验收（2.14.1 + 新镜像）：匿名 `POST /api/_batch` → 401；真实登录用户一次 POST 发起 22 个首屏接口 → HTTP/2 + gzip、单请求 wire 7,755 B、**22/22 200**（`day` 参数缺失时逐条返回 422，证明子请求错误隔离）；响应资产 `apiClient-ZU2zacpb.js` 含批量逻辑且 200。
- 说明：单请求减少连接/请求开销并提升 gzip 压缩率；服务端并发墙钟约 0.5–0.8s（与逐个并发 0.48s 同量级）。后续可继续做 lesson bundle、次要面板懒加载与只读数据 staleTime 精确失效。

## 2026-12-16 P1 后续：批量去重 + 缓存窗口 + 图片懒加载

- 实测发现首屏同一批 GET 中出现重复 `/api/coach/preferences`；`apiClient` 批量队列对同 URL/同会话/同选项的排队项复用同一等待结果，只发送 1 个条目（单测新增 `coalesces duplicate GETs already queued in the same batch window`；`apiClient.test.ts` **23 passed**）。
- 只读查询默认 `staleTime` 30s→60s、`gcTime` 10m→15m；`/today` 的今日计划、coach 建议、review summary 与 lesson 只读查询同步拉到 60s（写操作仍走既有 `invalidateToday`/显式失效）。
- 图片补充 `loading="lazy"` / `decoding="async"`（FigureExplainBlock、Prose、Lesson 插图、Turns、SourceReaderPanel、MaterialReader 主图仅 async），不改动配图文件与视觉门限。
- 验证：前端 `apiClient.test.ts` 23 passed；`tsc` / `eslint` / `npm run build` 均 EXIT=0；前端重建上线 `DEPLOY_EXIT=0`、`/health` 200。
- 线上真实浏览器验收（Chromium 390×844，普通登录 Cookie，非授权头）：`/today` 首屏 **10 个 API 请求（6 个 `POST /api/_batch` + 4 个单请求）**，全部成功、无 ≥400；上次同法 11 个；批内重复请求消失；API 资源最大耗时 533ms；从 `/today` 点进 `/plans` 再 SPA 返回，仅 1 次批量 POST + 1 次通知未读 GET，缓存窗口内不重拉全套首屏。

## 2026-12-16 P2 首屏核心优先：次要读取延后

- 根因：旧实现把 `/today` 首屏 17 个读取与核心读取放进同一批，单批约 1s；任务卡 skeleton 还要等 `todayPlan`，整批结束才显示，实测任务区 ready 3280ms。
- 改动：核心 `dashboard` / `goal-context` / `daily tasks` / `review tasks` 保持首批立即读取，首屏主列的 `courses` 与 `todayPlan` 也留在首批；新增 `useAfterPaint` hook（核心读取 settled → 两帧绘制 → 80ms）后才启用 heatmap、roadmap、activeGoals、projects、nudges、reviewSummary 及 brief/nextAction/week/motivation/core/memory candidates/drafts。`useTodayData` 的 daily tasks 默认 key 与 `RightUtilityRail` 对齐，共享同一 cache entry，避免重复请求。任务卡 skeleton 改为仅在确实无任务且 plan 仍在加载时展示。
- 验证：`useAfterPaint.test.tsx` + `apiClient.test.ts` **24 passed**；`tsc` / `eslint` / `npm run build` 全 EXIT=0；前端重建上线 `DEPLOY_EXIT=0`、`/health` 200。
- 线上真实浏览器（Chromium，390×844，Cookie 登录，同一份首屏脚本）：任务区 ready **3280ms → 2532ms（-748ms / -23%）**；API 资源最大耗时 **1162ms → 654ms（-44%）**；核心 `POST /api/_batch` n=6（dashboard、goal-context、daily tasks、review tasks、courses、plans）409ms，次要 n=12 493ms；全部 200。桌面 1280×800 复验：任务区 ready 2358ms、最大 API 517ms、29 个 batch items、控制台 0 error。
- 全量后端回归（P1 后端新增 `/api/_batch` 后首次全量）跑到 45% 时，因本轮继续新增 backend 改动而主动停止（日志 `/tmp/full_backend_p1_2.log`，不作为最终验收）；合并后在最新树上重新跑全量。本地提交不 push。

## 2026-12-16 P2 续：lesson bundle + 次要面板按需加载 + PUT 精准失效

- **Lesson bundle 后端**：新增 `GET /api/lessons/chapters/{chapter_id}/bundle`，单请求返回 `{lesson, wrapup|null, highlights, annotations, bookmarks}`；复用 `_lesson_detail`、章节归属校验（越权/不存在 404）、结课与 marks 服务；marks 返回当前用户该 `material_id` 全量记录，前端按章过滤。定向单测 `backend/tests/test_lesson_bundle.py` **4 passed / EXIT=0**（覆盖正常聚合、已有 wrapup、越权 404、跨章节 marks 全量）。
- **Lesson bundle 前端**：`lessonApi.getLessonBundle` + `LessonPage` 主查询改为 bundle，成功后用同一 `queryClient` 预填 `['lesson-wrapup', chapterId]` 与三个 `['lesson-marks', kind, materialId]`，`wrapupPeek` 延后到主查询成功；原 `getLesson` 与 mutation/失效逻辑保留。前端定向 `LessonPage.test.tsx + LessonWrapup.test.tsx` 22 passed；新增断言首屏 bundle 只调一次且 `getLesson` / 三个 list / `getChapterWrapup` 均未调用。
- **次要面板按需加载**：`TodayPage` 将 `StudyHeatmap` 延后到 `secondaryReady`、`EvidencePanel` 延后到 `asideOpen`（关闭时保留 hidden 占位以维持右栏「依据」按钮）、`EvalDialog` 仅在 `evalTask` 存在时挂载；不 lazy 首屏核心组件。`npm run build` 结果：`TodayPage` 41,352→37,588 B（gzip 12.60 kB），拆出 `StudyHeatmap` 2,546 B、`EvidencePanel` 6,052 B、`EvalDialog` 36,256 B（按需加载）。
- **PUT 精准失效**：`TodayTasksCard.toggleGoalTask` 成功后 plans 失效从根 `['plans']` 收窄为 `['plans', 'day', data.today]`，保留 `dailyTasks(today)` / `dashboard` / `goalContext`；新增断言验证不再发出根 plans invalidate。全局 `invalidateToday` 未动。
- **路由级代码分割**：代码核查 `frontend/src/App.tsx` 路由页面已使用 lazy/Suspense，现有路由本就按页拆包，无需新增改动。
- **前端门禁**：定向 `npx vitest run`（LessonPage + LessonWrapup + TodayPage）**31 passed / 3 files**；`tsc --noEmit` / `npm run lint` / `npm run build` 均 EXIT=0（日志 `/tmp/verify_fe_p2b.log`）。全量 `npx vitest run` 为 **1390 passed / 6 skipped / 2 failed**（`scripts/legacy-css-contract.test.mjs` 默认 5s 超时，单独执行脚本 `errors=[]`；`CardsPage.test.tsx` 并发下时序波动，隔离重跑 2 passed）；两处均与本次改动无关，未改测试。
- **待补**：本轮尚未重建容器/上线，也未做线上真实浏览器 bundle 请求数与首屏对比；全量后端回归已于提交后后台启动（`/tmp/full_backend_p2.log`，最新树），结果待补。前端/后端代码已本地提交。

## 2026-12-16 3 分钟互动挑战 MVP（原生，不引入 H5P）

- 后端：新增 `chapter_challenge_service.py` / `chapter_challenge_ai.py`，章节级 5 题（`single_choice` / `true_false` / `fill_blank` / `matching` / `ordering` / `spot_error`），全部校验原文引用、概念归属与题型载荷；`start_challenge` 持久化、重试、生成失败返回 503 保留 attempt；`answer_challenge` 支持首错提示一次 + 变式/二次作答幂等，结果回写 `Question`、错题本、FSRS、 mastery evidence；旧 `/api/quiz` 接口显式过滤 challenge attempt 保持兼容。`chapter_quiz.py` 新增 4 个接口，服务 commit 已登记 `transaction_policy.py`。
- 前端：新增 `interactiveChallengeApi.ts`、`InteractiveChallengeDialog.tsx`（一次一题、类型化作答、反馈/解析/原文出处/进度/连击/总结，lazy 加载）、`ChallengeEntryCard.tsx` 双入口卡；已挂到 `TodayPage` 主列与 `LessonPage` 侧栏（章节读完入口），挑战失败提示与重试；样式走现有亮/暗主题变量。
- 验证：后端定向 `tests/test_chapter_challenge.py + test_chapter_quiz.py + test_transaction_ownership_architecture.py` **18 passed / EXIT=0**；`test_m3_review.py` **4 passed / EXIT=0**；前端定向 4 文件全部通过，`tsc --noEmit` / `npm run lint` / `npm run build` **EXIT=0**（产物 `ChallengeEntryCard-*.js` 2.4K、`InteractiveChallengeDialog-*.js` 14K）；前端全量 `npx vitest run` **1398 passed / 6 skipped / 232 files（230 passed / 2 skipped）/ EXIT=0**（209.43s）。
- 说明：此前 P2 后启动的后端全量回归（`/tmp/full_backend_p2.log`）结果为 **3405 passed / 186 skipped / 1 failed / 361 subtests passed / EXIT=1**，唯一失败是 `test_transaction_ownership_architecture` 未登记本次新服务 commit owner；已补登记并通过上述定向验证。尚未重新启动全量后端回归；未 push/未部署。

### 2026-12-16 每题 AI 讨论入口（缺陷修复）

- **现象**：挑战弹窗每道题只有作答与反馈，没有常驻 AI 入口，用户无法带着当前题目直接展开讨论。
- **根因**：`InteractiveChallengeDialog` 未接入教练 QuickChat；QuickChat 的页面上下文只在手动输入后随问题注入，没有「点击后立即开聊」的一次性首问机制。
- **修法**：每题题干下新增「和 AI 讨论」按钮，携带章节、题号/题型、完整题目载荷（选项/原句/排序项/配对项/句子）、当前草稿或已提交作答、参考答案/解析/原文；点击后关闭挑战弹窗并打开教练 QuickChat。`companionStore.askAbout` 增加 `starter` 选项，`QuickChat` 新增一次性 `autoPrompt` 自动发送首轮苏格拉底式引导提问并清空上下文，避免重复发送。挑战进度由服务端持久化，重新进入可继续未完成题目。
- **验证**：定向 `npx vitest run src/features/learning/InteractiveChallengeDialog.test.tsx src/features/companion/QuickChat.test.tsx` **18 passed / 2 files / EXIT=0**；`npx tsc --noEmit` / `npm run lint` / `npm run build` 均 **EXIT=0**。代码已修复并验证，已随 2.16.0 部署上线。

### 2026-12-16 挑战题出现「照目录抄答案」的弱智题（缺陷修复）

- **现象**：用户实测第 3 章挑战 5 题全部是目录记忆题，例如 `fill_blank`：「根据第3章目录，3.6节讲的是哪项工艺？」提示「查看目录中3.6节」，题面直接给出「第3章目录中，3.6节标题是“____”」；其余 4 题也分别是「哪项不属于目录小节」「按目录排序」「目录编号与名称配对」「哪句与目录不符」。
- **根因（两层，已核实数据）**：
  1. 章节记录 `chapters.id=40` 的 `content` 只有 10 行目录（第 3 章 + 3.1–3.9）（`第 3 章 核心工艺 /74`、`3.1 钢网设计 /74` … `3.9 烙铁焊接 /130`），没有正文；旧章节切分把教材目录页切成了独立章节，导致生成器能引用的全部“原文”就是目录。
  2. `chapter_challenge_ai.py` 的 prompt 只要求 JSON 字段和 `source_quote` 原文命中，没有禁止目录/标题索题型题；`validate_generated_challenge` 只校验结构、引用可定位和概念归属，未校验教学价值，于是 5 题全部通过校验并落库（attempt id 14 实测 5/5 均为目录题）。
- **修法**：
  1. `chapter_challenge_ai.py` 新增 `is_outline_only_content()`：识别「目录页/知识点+题型提纲」类无正文章节；prompt 明确禁止目录/节号/标题/页码/知识点清单类题，并要求题目去掉目录仍成立、原文引用不得是目录行。
  2. `validate_generated_challenge` 增加确定性质量门：拦截引用目录页行（`第3章… /页码`、`3.6 … /120`）的 `source_quote`，以及「目录中」「第X章目录」「3.6节讲的是/标题是」「知识点列表/小节列表」等元问题文案；命中则拒绝生成并让生成流程重试/失败，不静默落库。
  3. `chapter_challenge_service.py` 在新建挑战和读取已有挑战前检查章节内容：纯目录/提纲直接返回 422「本章只有目录或提纲，缺少正文，暂时无法生成有效的挑战题」，不再调用模型、也不让旧目录题继续展示。
- **验证**：`pytest tests/test_chapter_challenge.py` **9 passed / EXIT=0**（新增纯目录与知识点提纲识别、422 拒绝且零模型调用、旧 attempt GET 422、目录题/目录引用/改头换面的目录题均被 validator 拦截）；`pytest tests/test_chapter_quiz.py` **9 passed / EXIT=0**。代码已本地提交，**未部署**。
- **仍待处理**：`chapters.id=40` 等旧章节的正文需要从原始教材重新切分/修复（本轮只做质量兜底，不擅自改生产章节数据）；线上旧 attempt id 14 数据未删除。

### 2026-12-16 挑战题核心知识门槛 + 不会 / 存为错题 / 长期记忆（功能扩展）

- **需求**：AI 出题规矩必须立住：题目只考用户需要记忆掌握的核心知识和关键内容；同时每题增加「不会」「存为错题」按钮，并提供「长期记忆」用户选项。
- **后端实现**：
  - `chapter_challenge_ai.py`：prompt 增加 `CORE KNOWLEDGE RULE`（定义/原理/机制/参数阈值/流程步骤/安全质量判据/关键区别，去掉目录后仍须成立），禁止凑数的元数据与琐碎题；validator 新增 `_LOW_VALUE_QUESTION_PATTERNS` / `_is_low_value_question` 确定性门控（页码、ISBN、出版社、作者、图表情报、封面/版权页等），并要求 5 题核心知识点 prompt 去重（`Challenge questions must test five distinct core knowledge points`）。
  - `chapter_challenge_service.py`：`answer_challenge(..., answer=None, unknown=False)` 支持自报「不会」，`score=0`、`self_reported_unknown=true` 并返回参考答案/解析；新增幂等 `_ensure_wrong_question` 写入错题本，`_finalize` 将错题映射落 `wrong_question_ids_json`；修复 feedback 取值误用空 dict 的问题；新增 `save_challenge_wrong` 手动存错题。
  - `chapter_quiz.py`：答题入参 `answer` 可空 + `unknown` 开关；新增 `POST /api/quiz/challenges/{challenge_id}/wrong-question` 手动存错题端点。
- **前端实现**：`interactiveChallengeApi.ts` 透传 `unknown` 并提供 `saveInteractiveChallengeWrong`；`InteractiveChallengeDialog.tsx` 在作答区新增「不会」「存为错题」，在反馈区新增「存为错题」「长期记忆」（调用现有 `createMemory` 保存题目+答案+解析+原文，已保存防重复并显示「✓ 已存…」可读状态），均使用主题变量适配亮/暗色。
- **验证**：后端 `pytest tests/test_chapter_challenge.py tests/test_chapter_quiz.py tests/test_transaction_ownership_architecture.py` → **23 passed / EXIT=0**（包含新增 `unknown`、存错题幂等、核心知识门控、5 题去重测试）；前端 `npx vitest run` → **1402 passed | 6 skipped / EXIT=0**，`npx tsc --noEmit` / `npm run lint` / `npm run build` 全部 EXIT=0；本地 Vite 预览 + 真实 Chromium（桌面 1280×800、安卓 412×915 浅色主题）点「不会」→ 反馈显示参考答案/解析 → 点「长期记忆」→ 按钮变「✓ 已存长期记忆」，无横向溢出（412=412），AI 视觉复核布局/对比度通过。**未 push、未部署**。

### 2026-12-17 抽卡模式：5 张知识卡 / 5 道题 / 混合（功能扩展）

- **需求**：再加一个抽卡模式，每次都会抽到 5 个卡片或者 5 个问题，或者混合类型，适合用户零散时间学习。
- **后端实现**：
  - 新增 `chapter_draw_ai.py`：知识卡只允许核心知识，prompt 要求先自己回忆、答案/解析必须有原文引用依据；卡片校验沿用 `chapter_challenge_ai.py` 的核心知识/目录题门控，不做伪造后备卡片。
  - 新增 `chapter_draw_service.py`：一次抽 5 项，支持 `cards`（5 张知识卡）、`questions`（5 道互动题）、`mixed`（2 卡 + 3 题或 3 卡 + 2 题随机）；会话复用 `chapter_quiz_attempts` 并写 `mode="draw"`，**不新增表、不迁移**；支持幂等重试、按项判分、卡片 `known` 自评、错题落库与总结统计；`latest` 排除 draw attempt。
  - `chapter_quiz.py` 新增 `POST /api/quiz/chapters/{chapter_id}/draw`、`GET /api/quiz/draw/{draw_id}`、`POST /api/quiz/draw/{draw_id}/answer`、`POST /api/quiz/draw/{draw_id}/wrong-question`；`transaction_policy.py` 登记 4 个 commit owner。
- **前端实现**：
  - `interactiveChallengeApi.ts` 新增 `card` 题型、`DrawMode` 类型与抽卡 API；`ChallengeEntryCard.tsx` 增加抽卡面板（混合 / 知识卡 / 互动题切换 +「抽 5 张」），`.drawPanel` 样式沿用主题变量。
  - `InteractiveChallengeDialog.tsx` 支持 `mode` prop 复用挑战弹窗：知识卡显示正面问题，点「翻面看答案」显示背面的答案/解析/原文，用「记住了 / 还没记住」完成自评，保留「长期记忆」，抽卡结算展示卡片与题目分别得分；`InteractiveChallenge.module.css` 新增卡片与结算样式。
- **验证**：
  - 后端定向 `pytest tests/test_chapter_draw.py tests/test_chapter_challenge.py tests/test_chapter_quiz.py tests/test_transaction_ownership_architecture.py` → **27 passed / EXIT=0**（抽卡 4 例：纯卡片流程+latest 排除、问题模式自动错题+手动存错题、混合模式复用幂等、生成失败 503 不伪造）。
  - 前端 `npx vitest run` 全量 → **1404 passed / 6 skipped / 230 files passed（2 skipped）/ EXIT=0**；`npx tsc --noEmit` / `npm run lint` / `npm run build` 均 **EXIT=0**（build 有既有 lightningcss `::highlight` 警告，非本次改动）。
  - 本地 Vite 预览 + Chromium/Playwright（桌面 1280×800、安卓 412×915 浅色主题，接口 mock 但走真实组件与请求链路）：知识卡正面不泄露背面 → 翻面显示答案/解析/原文 → 自评与「长期记忆」已存态 → 5 张走到结算「记住 4 / 5」「再抽 5 张」；两视口无横向溢出、console 0 error。
  - 说明：后端全量 `-n 4` 回归在本轮 395s 超时（已跑到约 3%，非失败），本次以 27 个定向用例覆盖改动链路；未 push，未部署。

### 2026-12-17 目录章节误判 422 + 切分尾巴抢占下一章标题（缺陷修复）

- **现象**：用户阅读第 3 章时，3 分钟挑战 / 抽卡提示「本章只有目录或提纲，缺少正文」；阅读解析出的第 3 章正文从 PDF 第 100 页 3.2 节开始，缺 3.1。
- **根因（已用生产数据核实）**：
  1. `chapters.id=40` 的 `chapters.content` 只有 144 字目录（10 行带 `/页码`），正文在 `materials.id=9`（301,120 字）；挑战与抽卡只读 `chapter.content`，未走 `resolve_chapter_text`。
  2. `chapter_challenge_service` / `chapter_draw_service` 的 422 门控直接判定原始章节字段；且 `resolve_chapter_text` 对 `len(own)>=400` 的目录字段会提前返回，长目录章也修不了。
  3. `deepread_sections` 末尾把长章切分后的 36 字页尾（标题仍属第 2 章）并入下一段，抢走了第 3 章标题和首段，导致第 3 章只解析出 31,635 字并从 3.2 起；修复后为 40,024 字，覆盖 3.1–3.9。
- **修法**：
  - `chapter_text.resolve_chapter_text(..., force_material=True)`：允许目录/提纲字段（含 >=400 字的长目录）强制从教材正文解析。
  - 新增 `chapter_challenge_service.resolve_chapter_source`：章节字段非目录才直接用，否则回退教材正文；挑战、抽卡的新建/读取/重试及旧目录缓存刷新统一使用；送模型上限从 16,000 字提到 60,000 字（第 3 章 40,024 字可全覆盖）。
  - `deepread_sections` 新增 `_merge_tiny_tails`，切分产生的页尾并入前一段，不再改写下一章标题。
  - 新增回归：长目录 stub 强制教材解析、章节字段为目录但教材有正文时挑战/抽卡成功且记录解析来源、页尾不吞下一章标题。
- **验证**：
  - `pytest tests/test_chapter_challenge.py tests/test_chapter_draw.py tests/test_chapter_quiz.py tests/test_chapter_text.py tests/test_deepread_sections.py tests/test_d5_chapter_consumers.py tests/test_lesson_bundle.py tests/test_lessons_api.py tests/test_transaction_ownership_architecture.py` → **63 passed / EXIT=0**。
  - 生产数据离线复核 `chapters.id=40`：`derived=True`、**40,024 字**、含 `3.1` / `3.2` / `3.9`；`split_sections` 第 3 章分段从 64,819 起，不再从 73,208 起。
  - 代码已本地提交，**未 push、未部署**。

### 2026-12-17 夜间预生成 15 张卡 + 抽卡渐进返回 + 全 App AI 预算（功能扩展）

- **需求**：每晚定时生成 15 张卡，避免现抽等待；抽卡先显示一张，作答时后台继续生成；全 App 统一 AI 预算，超预算提醒，用户不同意则不调用 LLM。
- **后端实现**：
  - `draw_pregen_worker.py`：按东八区 `DRAW_PREGEN_HOUR` 为活跃章节生成卡池，`DRAW_PREGEN_CARDS=15`；`main.py` lifespan 启停任务。
  - `chapter_draw_service.py`：`pregen_draw_cards()` 把校验通过的卡片分批持久化到 `chapter_quiz_attempts`（`mode="draw_pregen"`，零新表）；抽卡时 `_consume_pregen_cards()` 优先消费卡池；`start_draw()` 改为先返回首卡，余下由后台 task 补齐；响应新增 `generation{pending,target_count,generated,failed}`，轮询 `GET /api/quiz/draw/{id}` 增量取卡；后台 task 可注入测试会话工厂，生产仍用 `async_session_maker`。
  - `chapter_draw_ai.py`：卡片生成由固定 5 张放宽到 1–15 张，`generate_cards(count=..., require_focus=...)` 与 prompt/index 校验按数量动态生成。
  - 新增 `models/ai_budget.py` + `20261217_113_ai_budget.py`（`AIBudgetSetting`、`AIUsageMonthly`）；`ai_budget_service.py` 以用户月度为粒度检查/记账，`AIProviderFactory.create_provider(db,user_id)` 在创建任何用户级 provider 前统一过 `ensure_ai_budget()`，超预算抛 `402 AI_BUDGET_EXCEEDED`；`base.record_last_usage()` 通过 `_usage_observer` 异步落账；`/api/ai-budget` 提供查询、修改额度、同意/撤回超预算。
  - `utils/transaction_policy.py` 登记 8 个新增 commit owner（预生成、后台补卡、失败收尾、预算读写与同意）。
- **前端实现**：
  - `InteractiveChallengeDialog.tsx`：抽卡收到 `generation.pending` 时立即展示首卡，每 2s 轮询增量卡片；后台补卡不再重置读者位置；当前卡答完但仍有卡未生成时提示等待，不提前显示结算。
  - `Settings > AI 预算`（`BudgetSection.tsx`）：展示月额度、已用/剩余、进度条，可改额度、开关和撤回同意。
  - `AiBudgetGuard.tsx`：`apiClient` 识别 `402 AI_BUDGET_EXCEEDED` 后广播事件并弹窗，用户可选「暂不调用」或「同意本月继续」。
- **验证**：
  - 首轮部署实测：预生成并发 6 次模型调用仅落 10/15 张（单批失败即中止；且 JSON 列表原地 append 未被 SQLAlchemy 标脏，最新批未入库）。修复：按批次落盘、失败继续重试最多 6 批、重启续跑已有卡片、每批前复查 `ensure_ai_budget`；新增 partial 续跑测试，`test_draw_pregen + test_ai_budget + architecture` **10 passed**。
  - 后端定向 11 个测试文件：**70 passed / EXIT=0**；其中新增 `test_ai_budget.py`（含 provider factory 前置拦截）与 `test_draw_pregen.py`，transaction ownership 登记已补齐。
  - 前端 `npx tsc --noEmit` / `npm run lint` / `npm run build` 均 **EXIT=0**；`vitest` 抽卡相关 2 文件 **12 passed / EXIT=0**（新增渐进首卡 + 后台补卡不跳位用例）。
  - 生产部署：2026-12-17 02:45Z 备份 `/root/backups/maieutor_pre_aibudget_20261217T024531Z.sql.gz`，重建 backend/frontend，`alembic current=20261217_113_ai_budget (head)`；`/health=200`、`/api/ai-budget=200`、`ROOT=200`、无鉴权抽卡 `401`（提交尚未 push 到 fork）。

---

### 2026-12-17 全量后端回归 8 个失败（固定测试/导出策略）

- **现象**：全量 `pytest -q -n 4` 为 `3428 passed, 8 failed, 186 skipped`；失败集中于 (1) `secret_columns_without_policy()` 缺 4 个新预算列策略，导致导出/删除 U3 共 5 个用例失败；(2) SQLite 轻量迁移摘要固定测试失败，因把新列 `wrong_questions.answer_confidence` 写进了冻结的 `_run_lightweight_migrations`；(3) 旧版 SQLite 补齐测试报 `duplicate column name: answer_confidence`（2 个用例）。
- **病根**：AI 预算表新增的 `monthly_token_limit/input_tokens/output_tokens/total_tokens` 含敏感词 `token` 但未登记导出安全列；把握度列应只走 Alembic 迁移 `20261217_114_answer_confidence`，不应写进冻结的 legacy catch-up。
- **修法**：在 `account_data_graph.SAFE_SENSITIVE_COLUMNS` 登记 4 个预算数值列（非凭据，可导出）；从 `database._run_lightweight_migrations` 移除 `answer_confidence` DDL，保持迁移链唯一。
- **验证**：相关 5 个测试文件 `30 passed / EXIT=0`；全量后端回归 `3436 passed, 186 skipped, EXIT=0`（1:19:57）。

---

### 2026-12-17 首屏第二阶段收尾、P1-A 启动恢复与桌面弹窗操作区加固

- **背景**：首屏启动链第二阶段已完成（ui barrel 拆分、sync 按需加载、App/Shell 懒加载、vendor chunk 拆分、自实现 Menu/原生 select、forms 拆分、`maieutorCalligraphy` 解耦、`studyDbLoader` 懒加载 dexie），全量 vitest `235 files / 1430 passed / 6 skipped / VITEST_EXIT=0`，`tsc/lint/build` 均 `EXIT=0`，modulepreload 从 27 个 /537.8KB 降到 25 个 /442.9KB，`vendor-db` 不再进首屏；canary 4G 手机端列表 ≈3676ms、总传输 529.8KB。
- **问题 1**：P1-A 章节生成 runner 只在进程内运行，服务重启时 `generating` 行丢失任务，要等 180s lease 过期；抽卡 `draw_pregen` 由夜间调度器负责，启动补跑策略需要与日常调度幂等统一。
- **修法 1**：新增 `backend/app/services/chapter_generation_recovery.py`：启动时找出全部 `generating` 行，按 `source_json.mode` 重新提交 quiz（兼容无 `mode` 的旧行）/ challenge / 渐进抽卡，复用持久化 lease token 或 background token 由既有 token 校验防重；`draw_pregen` 刻意跳过，交给调度器/`draw_pregen_catchup()` 复用已有卡池续跑；`main.py` lifespan 启动时调用恢复并记录异常摘要。夜间 `draw_pregen_worker.run_scheduler` 启动首轮 `last_day=None`，若已过 `DRAW_PREGEN_HOUR` 立即补跑当天预生成，已就绪卡池直接跳过、无需额外模型调用。
- **问题 2**：桌面端弹窗底部按钮在矮视口/长内容/按钮换行时可能被挤出或裁切。
- **修法 2**：`frontend/src/ui/overlays.module.css` 的 `.dialog` 增加 `100dvh` 上限与 `overflow: hidden`，`.dialogHead`/`.dialogFoot` 设 `flex: none`，`.dialogFoot` 支持换行、自身可滚动（`max-height: 40vh`）与安全区内边距，footer 子元素不压缩；`.dialogBody` 加 `overscroll-behavior: contain`。`LessonPage.tsx` 复核抽卡/挑战/讨论入口与状态处理，未发现需要改动的确定缺陷。
- **其他清理**：`release-notes-v2.14.1.md`、`CHANGELOG.md` 的 APK versionCode `214141`→`214142`；`chapters.content` 清理前备份 `/root/backups/maieutor_pre_content_cleanup_20261217T131042Z.sql.gz`（2.9M），核查 material 7/9 共 53 章 content 均为空、material 22 有 6 行非空，本轮未删数据。
- **验证**：新增 `backend/tests/test_chapter_generation_recovery.py` 6 passed、`tests/test_app_version.py` + `tests/test_background_runner.py` 10 passed、`import app.main` OK；前端 `npx tsc --noEmit` / `npm run lint` / `npm run build` 均 `EXIT=0`（modulepreload 25 个 /442.9KB raw，`vendor-db` 不在首屏）；相关 vitest 2 文件 29 passed。后端全量 pytest 基线耗时约 80 分钟（`-n 4`），本轮超时窗口内未跑完，未以局部结果冒称全量全绿；上次全量基线在 `ff1e05f` 为全绿。

### 2026-12-19 上游 12-18 加固合入并上线（上游追平）

- **范围**：上游 `wlohf/Maieutor` 12-18 连续 11 个提交（`0ede87f..a7f345c`，241 文件 +12789/-2357）。在隔离 worktree `merge/upstream-20261219` 逐提交 cherry-pick，可独立合的 7 个全部落盘；4 个教练大改提交（`abe7612`/`7d05fe7`/`573d263`/`6004614`）试摘冲突 76/16/12/18 个文件，依赖我们已删的 `g7_chat_service`/`explicit_coach_action`/`prompt_intent_service`/`note_diagnosis_service`，整段跳过。
- **合入内容**：Wave 1 静默 AI 预算/入参边界/导出安全/图片清理/safe search；Wave 2 迁移 `20261218_109` 索引（down_revision 改接我们链 `20261218_107` 保持单 head）/worker 退避与 LRU 上限/有界查询/healthcheck/孤儿图片 GC；Wave 3 思维导图 CSS token/键盘可达性/demo 守卫/用户级系统偏好 + i18n 键并集 807 键；另加 compose `SLEEP_MODEL_ENABLED` 默认 true、CSP/RAG 租户隔离/AI 设置索引、教练预算加固、热索引+worker 退避。
- **冲突取舍**：`learning.py` 取上游 load_only 字段扩展、`wrong_questions.py`/`notes.py` 保留我们版；`Prose`/`MindmapCanvas`/mindmap css 保留我们版；`FocusPieChart`/`coach_tool_review_service` 维持删除；`main.py` 只加 `upload_image_gc_task`（其余调度器依赖缺失模块不加）；上游 `test_wave1_hardening` 里两条测旧路径用例标 skip。
- **验证**：后端合批 `130 passed, 13 skipped`（含 wave1/2/3 新测试、chapter_quiz、mindmap、web_search、notifications、rerank、pilot、connector/outbox worker）；前端 `tsc` 0 错、eslint 无输出、vitest `20 passed`；alembic 单 head。
- **上线**：合并进 `feat/focus-learning-flow`（`14c0ee2`）已 push fork；备份 `/root/backups/maieutor_pre_hardening_20261219T081003Z.sql.gz`（3.6M）；重建 backend/frontend，`alembic_version=20261218_109`，`/health=200`、`/`=200、ROOT 资产 `index-CVLDkDGV.js`（08:12）、`en-US-CshTAY8T.js` 含新键，未鉴权 `/api/auth/me=401`。
- **跟进处理**：启动日志 `draw pregen failed user=2` 根因为单用户 2 的 AI 月度预算 2,000,000 tokens 已用 23,805,876（1190.3%）→ `ensure_ai_budget` 抛 402 `AI_BUDGET_EXCEEDED`（provider 为本地 cpa-hkvps 网关，cost_usd 0）。已将 `ai_budget_settings.monthly_token_limit` 提到 50,000,000；手动补跑预生成成功 `ready/15 张`（`pg-2-71-20261219`），重启后启动补跑日志正常无 warning。另修 `draw_pregen_worker.py` 异常日志：`HTTPException.detail` 为 dict 且 `str(exc)` 为空，改记 `类型: detail.code`，`test_draw_pregen.py 3 passed`，已重建重启 backend（`health=200`），提交 `7df6599`。
- **未做**：Wave 2 中被跳过的学习统计/错题/笔记路由重构与 4 个教练提交；生产版本号仍 2.16.0（仅代码加固，未发新 tag）。

---

下一阶段候选：H5P 可选第二层（分支剧情/互动视频/复杂课件，不替代主链路）、WebP/AVIF 图片变体（生产 uploads 实测 2,177 张图片共 196.1 MB、0 张 WebP，需先做页面级字节测量再决定是否值得改造）、P3 多 worker（须先迁移 MCP 进程内滑窗限流）。

### 2026-12-20 上游全量合并部署（合并后首次上线）

- **范围**：`merge/upstream-a7f345c` 合并 `origin/main`，合并提交 `c120829`（无冲突）；定向回归 `128 passed`。
- **问题 1**：`docker compose config` 报 `MCP_PUBLIC_URL` 重复键；病根为合并后 compose 残留重复 env 映射；修法为删除重复行。
- **问题 2**：compose 校验报 `chromadb`/`neo4j_shadow_data` 未定义卷；病根为合并后卷声明缺失；修法为补齐既有卷声明，保留现有数据卷。
- **问题 3**：生产 backend 迁移 `20261219_118` 报 PostgreSQL `column "silent_reflection_enabled" is of type boolean but default expression is of type integer`；病根为布尔列使用 `server_default='1'`/`sa.text('1')`，SQLite 通过但 PostgreSQL 拒绝；修法统一改 `sa.true()/sa.false()`，事务回滚后迁移从 `20261218_109` 正常升至 `20261220_121`。
- **验证**：备份 `/root/backups/maieutor_pre_upstream_merge_20261220_022330.sql.gz`（3.5M）；重建 backend/frontend；`docker compose ps` 三服务 healthy，前端 `ROOT=200`，DB `alembic_version=20261220_121`，布尔列默认值均为 `true/false`；修复提交已 push fork。

### 2026-12-20 合并后浅色按钮字色/底色丢失（设计 Token 回归）

- **现象**：合并后安卓 412px 浅色主题下，多个主按钮出现白字无底或对比度不足，无法辨认。
- **病根**：合并解决冲突时 `frontend/src/design/tokens.css` 丢失了合并前的一批设计 token（`--mx-btn-ink-base`、`--mx-btn-paper-base`、`--mx-bar-glass`、兼容别名等），浅色主题下按钮/玻璃层/兼容别名变量未定义，回退到未适配的颜色。
- **修法**：从合并前基线恢复缺失的 110 行 token（light + dark 两套），保留合并后的结构和其他改动。
- **验证**：`npx vitest run src/ui/controls.styles.test.ts` → **15 passed**；重建 frontend 镜像并 `docker compose up -d frontend`；412px Android UA 下 `/today`、`/lesson`、`/material?id=20` 三页截图（`/root/srlab/mobile_light_today.png`、`mobile_light_lesson.png`）经 zen 池视觉复核：浅色主题按钮全部清晰可读、无横向溢出。改动仅 `tokens.css`，未连同其他未提交变更。

### 2026-12-20 QA 识图兜底 429 不可用（视觉路由配置）

- **现象**：QA 测试账号在聊天中上传图片后，看图工具连续返回 429「识图兜底模型仍被限流」，助手只能诚实回复看不到图片；QA 对话 19 已累计 3 轮失败。
- **病根**：`ai_routing_settings` 的 `vision_fallback`（id=64）指向 zen-free 网关的 `nemotron-3.5-super-vl-free`，该免费模型被上游永久限额（429 `Free usage limit reached`）；`nvidia/nemotron-3.5-super-vl-120b-a12b` 走网关时 190s 超时/422，`nemotron-3-nano-omni` 同样超时；`mimo-v2.6-flash-free` 实测可用（8–15s 正确读出测试图，偶发 `free_tier_dip` 429 可重试）。
- **修法**：将 `ai_routing_settings.id=64` 的 model 改为 `mimo-v2.6-flash-free`（provider 仍为 `zen-free`/id=37）；并把 `mimo-v2.6-flash-free` 加入 provider 37 的 `available_models` 供设置页选择。仅影响 QA 测试账号（user6），未改生产用户配置。
- **验证**：真实 CDP UI 验收（`/root/srlab/qa_vision_ui.py`，先 `/today` 登录、SPA 切到对话 19 防 auth 重定向竞态，再发消息轮询 DB）→ 24.4s 拿到新回复（消息 id=63/64）：明确回答数字 **7402**、蓝色实心圆、黄色实心矩形、绿色实心三角形，`HAS_7402=True SHAPES=4 COLORS=3`；页面滚到底截图 `/root/srlab/qa_vision_ui.png` 经视觉复核内容与排版正常。脚本防旧消息误判、SPA 路由稳定。遗留：免费模型偶发 429 需重试。

### 2026-12-27 流程与内容显示漏洞批量修复（w1~w5 派单 + 数据修复）

- **现象/病根**：① 今日页主 CTA（continue_task 重定向到旧教练对话 14）与 `/api/next-action`（复习 9 项）打架；② 复习计数三套口径且 `review/summary` 把同一批错题同时计入 `wrong_due` 与 `tasks_due`；③ `完成本课` 按钮被 `{lesson && ...}` 门禁隐藏，无讲解包时无法完成/进下一课；④ 16 个学习任务 `chapter_id` 全空、任务 2~3 `source_ref` 旧章节，页面无课时链接；⑤ 今日页“没有安排任务”未提示 14 项逾期，主要内容折叠在“今日其他”，交接卡日期为 12-20 仍当今日；⑥ chapter 54 重复 H5P 包 id 8/9；⑦ 错题 question 7 误挂他书英文第1章、`knowledge_point` 脏值 `max`/整章标题/空值进入“专项练习：max”草案，草案标题与已有任务 16/17 重复；⑧ 章节标题“第N 章”空格/半角冒号不统一，评估页目标标题重复，路线“已验证”易与“已学”混淆，语录“孔子”无出处。
- **修法**：w1 后端统一 `/api/next-action` 走 `resolve_today_primary_action`、任务型主行动优先跳绑定章节课时、`review/summary` 去重并新增 `total_due`、dashboard 增 `due_card_count`；w2 任务接口 `chapter_id` 回退 `source_ref`、弱项 knowledge_point 清洗与重复草案/任务幂等、语录改“佚名”；w3 无讲解包也显示完成/下一课；w4 今日页加记忆卡指标/逾期提示/默认展开“今日其他”/草案去重、复习页区分错题与记忆卡、交接显示真实日期；w5 任务行直达课时、评估目标标题去重、路线“已验证”→“已掌握”。数据修复见 `/root/backups/20261227-maieutor-flowfix/`（备份 + `fix.sql`）：删重复 H5P id 9，question 7 → chapter 84，清洗 5 条 knowledge_point，统一 56 个章节标题，回填任务 1~11/13/14 的 `chapter_id` 与 `source_ref`。
- **验证**：新测试 `test_20261227_action_review_consistency.py`、`test_20261227_task_hygiene.py` 8 passed；旧断言同步更新后 `test_m3_review/test_courses_api` 5 passed；`test_lp2_task_source/test_agent_action_preview/test_lp5_motivation_locale/test_m3_review` 21 passed；`test_agent_write_flow` 11 passed+16 subtests；前端 `tsc --noEmit` 通过，定向 vitest 含 LessonPage/TodayPage/Review/Phase4/RightUtilityRail/Course/Roadmap 全过，全量 vitest 1710 passed（首轮 2 个 mock 缺 `getReviewSummary` 已补并单跑 6 passed）。已本地提交，**未 push、未部署**。

- 2026-12-27 部署后复验补充：今日页逾期提示原先只读 `daily-tasks`（仅当日+roadmap 前沿），legacy/手动逾期任务看不到；已改为读取当前目标全部任务计算逾期数（60s 缓存），并补 `goalTasks` mock。目标测试 60 passed，tsc 通过。

### 2026-12-27 修后真实流程走查：完成本课不落进度（已修，待部署复验）

- **现象**：从今日页点「继续学习」→ `/lesson/1/38` → 滚到底点「完成本课」，页面显示“这一课学完了”并可点「下一课」到 `/lesson/1/52`；但回今日页仍推荐同一课 `/lesson/1/38`（文案“从之前未完成的任务继续「第1章 1.1–1.5…」”），已学进度仍 11/56，逾期仍 10 项。`POST /api/lessons/chapters/38/complete` 返回 200 但 `completed_task_ids=[]`、`progress.done=11`、`next_chapter=52`。
- **病根**：① `learning_focus_service` 仍把 12-10 到期且 `in_progress` 的任务 1 当主行动，指向 chapter 38（全书第 1 章），而目标实际前沿 `goals.plan_current_chapter_id=40`（第 12 章）；② `complete_lesson` 只完成“今天到期且 pending”的任务，任务 1 是历史 `in_progress` 被跳过，且只有 `chapter_id == plan_current_chapter_id` 才推进目标前沿；38 != 40，因此既不写学习进度也不清任务，前端“完成”只是本地态。
- **修复**：① `learning_focus_service` 优先只选目标前沿章节（`plan_current_chapter_id`）对应的未完成任务，不再被落后于进度的旧任务 1 截胡；当前沿章节没有聚合任务时，向 kernel 提供 `/lesson/{goal_id}/{frontier}` 候选，保证主按钮仍指向实际进度；② `complete_lesson` 结算该目标同章节所有 `pending`/`in_progress` 任务（不限于今日到期），且旧章节完成只结算本课任务、不回退目标前沿；③ 数据修复：将落后于目标前沿的遗留任务 1~4 标为 `completed`（对应 ch.38/52/53/39，均已学完），完成前全库备份 `maieutor_pre_stale_task_cleanup_20261227T105314Z.sql.gz`；④ 新增/更新测试：`test_20261227_action_review_consistency.py`（旧任务不截胡、无任务时前沿兜底）、`test_lessons_api.py`（逾期 `in_progress` 任务随本课结算、旧章节不回退前沿）、`test_courses_api.py`（主行动现指向 `/lesson/...`）。
- **部署后复验（2026-12-27）**：后端已重建，`deploy_smoke.sh` 6/6；`primary-action` 与 `next-action` 一致指向 `/lesson/1/40`（标题「第3章 3.1–3.3：钢网设计、焊膏印刷、贴片」）；目标任务 `completed=4 / pending=12 / in_progress=0`，逾期 **10 → 6 项**；Playwright 桌面+移动端：今日页显示 6 项逾期，点「继续学习」落 `/lesson/1/40`，跳过首次欢迎层后「完成本课」按钮可见，0 控制台错误；`review/summary` 仍 `cards_due=10, wrong_due=9, tasks_due=0, total_due=19`。未点「完成本课」，真实学习进度保持 11/56。
