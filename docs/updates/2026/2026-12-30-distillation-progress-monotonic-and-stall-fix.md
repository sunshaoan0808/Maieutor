# 2026-12-30 知识蒸馏进度倒退（29% → 26%）、队列退回后停滞与新资料误标「升级中」根因修复

## 1. 用户反馈现象

桌面客户端用户在蒸馏一份新导入的 115 页扫描版课件（`时间序列分析_课件`，共 7 节可蒸馏、5 节纯扫描页已跳过）时遇到三重异常：

1. **进度倒退**：`2/7 节` 正在蒸馏时进度条显示 `29%`，随后突然倒退回 `26%`；
2. **退回队列后停滞**：状态从「正在蒸馏『案例 A』…」退回「后台蒸馏排队中（已完成 2/7 节 · 队列 5 节）」，之后长时间没有任何进展，且界面不说明原因、也没有重试入口；
3. **全新资料被误标为「升级中」**：当天刚导入的新资料没有旧版 `v1` 蒸馏记录，顶部胶囊与状态徽标却一直显示「升级中 29%」「升级蒸馏中」「升级排队中」。

## 2. 真实根因拆解

### 2.1 进度条倒退（精确命中 29% → 26%）
- `backend/app/services/material_distillation_service.py` 中 `get_material_distillation_progress()` 在计算多章节 `book_pct` 时：
  - `2/7` 节完成的基础进度为 `round((2 / 7) * 90) = 26`；
  - 只要 `running_count > 0` 就叠加临时虚高加分 `run_bump = 3`（`< 3` 节甚至加 `15`），变成 **`29%`**；总纲 `synth_bonus` 也对 `running (+6) / queued (+2)` 叠加了临时加分；
  - 只要当前运行任务退回 `pending`、或处于两波调度间隙，`running_count` 归 `0`，`run_bump` 消失，进度直接回落到 **`26%`**。
- `_collect_legacy_upgrade_plan()` 中的 `upgrade_percent` 同样存在临时加分 `w_run * 0.45` 与 `4 if w_run > 0 else 2`，一旦 `w_run` 降为 `0` 同样倒退；前端也缺乏活跃周期单调水位保护。

### 2.2 任务退回 `pending` 后长时间停滞（「现在又没动了」）
1. **单次失败被双记并锁死 12 小时退避（核心卡死链路）**：
   - 一次章节失败会同时写入审计行 `task="distill_chapter_run"` 和更新队列行 `task="distill_chapter"` 两条 `agent="chapter_distill", status="failed"` 的 `AgentJob`（试卷与学习 DNA 同理）。
   - `silent_ai_policy.py:is_silent_agent_in_backoff()` 未排除成对队列壳行，导致 **1 次失败就被算作连续失败 2 次**，瞬间触发退避。
   - 且 `is_silent_agent_in_backoff()` 仅按 `window_hours=12` 判定、缺少熔断半开冷却期（`cooldown_minutes`），导致任务每 15 分钟唤醒一次却在 12 小时内被反复推迟，形成实质上的 **12 小时假死**。
2. **长章节 / 多段 Map-Reduce 无租约续期 + 回收不唤醒 + 错峰盲睡 60 秒**：
   - `_distill_text_segments()` 按分段分别计超时（云端 120s/段、本地 420s/段），多段长章节总耗时可能超过固定 `540s` 租约，期间未续租，会被每 30 秒巡检的 `AgentJobRecoveryWorker` 强行把仍在执行的任务重置为 `pending`（立刻触发 `29% → 26%` 倒退并切回排队），而单循环的 `CoachIdleDigestWorker` 仍阻塞在旧调用中导致整个队列卡住。
   - `_execute_claimed` 未包异常兜底，未捕获异常（如 SQLite 锁竞争）会中断 `asyncio.gather` 并留下 9 分钟僵尸 `running` 任务。
   - `AgentJobRecoveryWorker` 回收过期蒸馏任务后未唤醒 `CoachIdleDigestWorker`；`run_due_chapter_distillations()` 仅在入口查询一次 `due_jobs`；错峰延迟导致 `has_due_distillation_jobs()` 返回 `False`，worker 盲睡整整 60 秒。
   - 手动重试 `priority=0` 的被推迟任务时，`queue_chapter_distillation()` 因 `prev_prio == 0` 跳过重置 `scheduled_for`，导致点重试也拉不回队列。
3. **退避 / 限额 / 无模型时前端隐藏真实原因且锁死重试入口**：
   - 所有待执行任务被推迟（`scheduled_for > now` 且 `result.reason in TRANSIENT_SKIP_REASONS`）时，进度接口依然只返回「后台蒸馏排队中」且 `can_trigger = False`。

### 2.3 新资料被误标为「升级蒸馏中 / 升级排队中」
- `_collect_legacy_upgrade_plan()` 把用户当前所有的活跃蒸馏任务（含全新 `v2` 资料的常规蒸馏）都计入了 `queued_or_running_count`，导致 `get_legacy_distillation_upgrade_status()` 返回 `is_upgrading = True`，把普通蒸馏全错标成了升级。

## 3. 解决方案与架构改动

1. **后端进度严格单调化（只按已完成里程碑计百分比）**：
   - 移除多章节 `book_pct` 中的临时 `run_bump` 与未完成 `synth_bonus`（仅在 `book_synth == "ready"` 时加 10%）；
   - 移除 `upgrade_percent` 中的临时 `w_run * 0.45` 与 `4/2` 跳变，统一按已完成任务数 + 稳定底座计算。
2. **修复退避双记与 12 小时熔断死锁**：
   - `is_silent_agent_in_backoff()` 排除已有独立 `*_run` 审计行的成对队列任务（`distill_chapter` / `distill_exam` / `distill`），消除 1 次失败算 2 次的双记；
   - 增加半开探测冷却期 `cooldown_minutes=15`，连续失败满阈值后仅冷却 15 分钟即自动允许 1 次半开探测，模型恢复后自动闭环；
   - 用户显式点击手动重试（`force_retry=True`）时支持 `bypass_backoff=True` 并立即将 `scheduled_for` 拉回当前时间，且手动触发整篇不再人工 `stagger_seconds=10` 错峰等待。
3. **租约心跳续期、异常兜底与精准唤醒**：
   - `agent_job_recovery_service.py` 新增 `renew_distillation_job_lease()`，`_execute_claimed` 在模型调用期间定时续租并在 `try/except` 中安全落盘失败态，避免长章节被误回收或异常留下僵尸 `running`；
   - `AgentJobRecoveryWorker` 回收过期蒸馏任务后立刻调用 `trigger_idle_digest_wakeup("distill_stale_recovered")`；桌面单进程 SQLite 启动时调用 `recover_stale_distillation_jobs(recover_all_running=True)` 立刻回收上次关闭残留的孤儿 `running` 任务（告别重启后干等 9 分钟租约过期）；
   - `run_due_chapter_distillations()` 每波重新查询当前已到期任务；`CoachIdleDigestWorker` 根据 `next_pending_distillation_delay_seconds()` 动态计算下次唤醒等待时间（且在零产出退避态不触发 2 秒空转轮询），消除错峰盲睡 60 秒。
4. **精准区分「旧版升级」与「常规新蒸馏」**：
   - `_collect_legacy_upgrade_plan()` 仅将匹配旧版待升级条目或携带 `upgrade_from_legacy` / `force + preserve_human_confirmed` 的任务计入升级波次，全新 `v2` 资料不再误显「升级中」。
5. **诚实展示暂停冷却原因 + 前端单调水位兜底**：
   - `get_material_distillation_progress()` 识别被退避/限额/无模型推迟的队列，返回真实中文提示、`deferred_reason`、`next_retry_at` 及 `can_trigger = True`（前端显示「立即重试」）；
   - `DistillationProgressBar.tsx` 为活跃进度增加单调高水位保护 Hook，避免并发轮询抖动导致进度数字回退。

## 4. 并发加速与蒸馏中可拖拽 1–10 并发调节条

针对用户反馈的“蒸馏偏慢”及并发控制需求，同步打通全链路速度瓶颈：

1. **桌面端与云端默认并发统一提升至 `5`（可调范围 `1–10`）**：
   - `SILENT_DISTILLATION_MAX_CONCURRENCY` 默认值由 `3` 提升至 `5`（上限 `10`），取消桌面端 SQLite 的 `min(2, ...)` 人为降频（模型 I/O 零数据库锁）；
   - 本地 Ollama 自动模式仍默认 `1`（防爆显存），但支持用户按需手动拖高至 `10`；
   - `DistillationConcurrencyUpdate`、政策存储与「设置 → AI 模型配置」同步升级为 `1–10`。
2. **消除后台人工错峰、解锁 10 并发上限与波次热更新**：
   - `queue_book_background_chapters` 默认 `initial_delay_seconds=3, stagger_seconds=0`（原 `60s / 15s`），上传/打开/文件夹批量入队同步取消 `12–15s` 逐节错峰，让多节立即满并发并行；
   - `run_due_chapter_distillations` 每波刷新 `user_conc_map[uid]`（拖完滑块下一波立刻生效），解锁 `global_cap` 与 `CoachIdleDigestWorker` 的 `ch_batch_limit`（原硬上限 `6` → 动态匹配到 `20`），确保设置 `10` 并发真实跑满 10 路。
3. **超长章节 / 单篇 Map-Reduce 多分段并行 + 真实分段进度回写**：
   - `_distill_text_segments()` 改为按 `segment_concurrency` 使用 `asyncio.Semaphore` 并行调用各分段，保持原顺序无损归并，并将实时 `segments_done / segments_total` 写回 `AgentJob.result`，前端实时展示分段进展。
4. **蒸馏进行中弹出可拖拽 1–10 并发条形框**：
   - 在 `BookDistillationBar`（活跃蒸馏期间自动展开，可点顶栏「并发 N」胶囊收起/展开）及 `DistillationUpgradeBanner` 浮层中新增液态玻璃滑块条，支持流畅拖拽选择 `1–10` 并发（默认 `5`），与「设置 → AI 模型配置」共享同一后端配置接口与查询缓存。
