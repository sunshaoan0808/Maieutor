# 今日 / 复习 / 逾期 / 课程完成 / 学习进度数据语义风险审计

- 审计日期：2027-01-01
- 范围：`day_progress`、复习到期计数与汇总、逾期任务、`complete_lesson`、课程进度、阅读统计、滚动学习预算、今日页展示口径。
- 方式：只读代码、历史提交与测试检索；本文只记录风险、证据与建议测试，不修改业务代码。
- 基线：当前工作树仅有既有未跟踪 `.dispatch/2027-01-01-*` 任务单，本次仅新增本审计文档。

## 0. 结论摘要

最危险的五个回归缺口：

1. **“到期复习”仍不是一套口径**：汇总接口与 dashboard 的卡片计数漏掉 `retracted_at` 过滤；`count_due_reviews` 只看排期表，不看目标是否已撤回、是否存在、是否仍可操作；今日页汇总、徽标、列表可能互相对不上。
2. **`review/summary` 把不可执行的排期类型算进 `tasks_due`**：只排除了 `question`，却把 `reflection` 等类型算作任务；复习列表与作答接口只支持 `chapter` / `question`，于是出现“有计数、点不进去”或重复计数。
3. **重复完成最后一课会把进度响应打回 0%**：目标完成后状态变为 `completed`，再次调用完成接口找不到活动目标，`_progress` 返回 `0 / total / 0%`。
4. **完成课时结算任务的范围不可靠**：按 `Task.chapter_id` 精确匹配，不解析 `source_ref` 回退；无活动目标时还会跨所有目标结算同章任务；同资料多目标时只结算其中一个目标，可能留下脏任务或误完成已结束目标的任务。
5. **时区来源不统一**：今日页与阅读统计只认用户偏好并默认 UTC，滚动学习预算在单目标时会改用目标时区；今日页“复盘”入口又硬编码东八区。同一时刻可能出现两个“今天”。

## 1. 历史缺陷回归表

| 编号 | 历史问题（用户痛点） | 来源 | 现有回归 | 残余风险 |
| --- | --- | --- | --- | --- |
| H1 | 合并后 `/api/review/summary` 500，今日页显示批量子请求异常 | `issues.md:271-283`；提交 `ebd5996` | `test_m3_review.py`、`test_20261227_action_review_consistency.py` 覆盖 200 与基本计数 | 只覆盖正常数据；撤回、孤儿、不可执行类型、计数与列表一致性均无断言 |
| H2 | 复习计数存在多套口径，同一错题同时进 `wrong_due` 与 `tasks_due` | `issues.md:684-701`、`issues.md:1630-1631`；提交 `0442333`、`b4753bf`、`df03b4d` | `test_lp3_review_read_only.py` 校验徽标/dashboard/列表同一计数；`test_20261227...` 校验 question 不重复 | `summary` 仍独立查三张表；`total_due` 与徽标 `due_review_count` 未做等价断言 |
| H3 | 今日页双主 CTA，`next-action` 与主行动打架 | `issues.md:113-115`；提交 `710b05e`、`b4753bf`、`df03b4d` | `test_20261227_action_review_consistency.py` 覆盖任务型、复习型与 CTA 一致 | 今日页“复盘”chip 的 CST 口径无跨时区测试 |
| H4 | 完成课时后不落进度、逾期 `in_progress` 任务不清、旧任务截胡主行动 | `issues.md:1636-1641`；提交 `df03b4d` | `test_lessons_api.py` 覆盖逾期任务结算、旧章节不回退、主行动走 frontier | 最后一课重复提交、跨目标、`chapter_id=NULL`、并发提交仍缺 |
| H5 | 试点任务可绕过 80 分验收直接完成 | `issues.md:335-353`、`issues.md:355-372`；测试 `test_pilot_task_gate.py` | 已覆盖普通任务、未验收 409、通过后 200、完成本课不绕过 | 若任务因旧数据无 `chapter_id`，完成课时路径仍可能根本不选中它 |
| H6 | M3 复习闭环缺制卡、错题自动回访与分项到期 | `issues.md:684-701`；提交 `0442333` | `test_m3_review.py` 覆盖制卡去重、错题幂等、三类计数 | 错题 `WrongQuestion` 与 `ReviewSchedule` 双表计数可能再次漂移；撤回错题无覆盖 |
| H7 | EPUB 续读被文本滚动写回 0；两个视图百分比口径打架 | `issues.md:1001-1022`、`issues.md:1149-1161`；提交 `0ce5ee6`、`eea3645` | `test_reading_progress_mode.py`、`EpubReader.test.tsx` 覆盖续读不被清零 | 与“学习进度/统计”相关的跨日归属、时区变更与 streak 截断无覆盖 |
| H8 | 阅读统计上线：心跳续接、按开始日归档、streak 一天宽限 | `issues.md:1370-1380`；提交 `bf71f8d`、`8428168` | `test_reading_stats.py` 覆盖基本聚合、本地日界线、宽限、空窗口、权限 | 120 秒精确边界、跨午夜、缺失时区、时区变更、窗口外 streak 均无覆盖 |
| H9 | 今日页“复盘”只在东八区当天显示 | `issues.md:710-721`；提交 `3d7b31f` | `TodayPage.test.tsx` 覆盖展示与交互 | 非东八区用户跨日显示错误；无时区注入测试 |

## 2. 已确认或高置信度的语义风险

### F1. 到期复习：徽标、汇总、列表、dashboard 不是同一集合

**证据**

- `backend/app/services/review_due_count.py:13-19` 只看排期：用户一致、未归档、`pending`、`scheduled_date <= now`，不检查关联对象是否存在、是否已撤回、是否仍可操作。
- `backend/app/routers/review.py:660-677` 的 `cards_due` 与 `wrong_due` 没有 `retracted_at IS NULL`；`items` 查询 `review.py:694-716` 同样没有。
- `backend/app/routers/learning.py:211-216` 的 `due_card_count` 也没有 `retracted_at IS NULL`。
- 复习列表 `review.py:190-196` 明确排除已撤回错题；`review.py:280-281` 作答时也排除；列表最终只输出找到对象的 `question` / `chapter`（`review.py:214-223`）。
- `summary` 的 `wrong_due` 按 `WrongQuestion.next_review_at` 与 `mastery_status` 计数，不要求存在 `pending` 排期；而徽标按排期计数。两侧可各自多算或少算。

**后果**

- 已撤回但 `due_at` 已到的记忆卡/错题会进入今日汇总和 dashboard 指标，列表却过滤掉。
- 有 `ReviewSchedule` 但目标已被撤回/删除的排期仍进入徽标；空排期则可能只出现在 `summary.wrong_due`。
- 历史修复 H2 只解决“同一错题 question 排期别重复进 tasks”，没有建立单一可执行集合。

**测试缺口**

`test_m3_review.py` 与 `test_20261227_action_review_consistency.py` 只使用有效对象；`test_lp3_review_read_only.py` 只校验排期表一致的正常样本。没有任何用例同时比较“撤回/孤儿/无排期错题”下的 `due-count`、`summary`、dashboard、`review/tasks`。

### F2. `tasks_due` 过滤条件过宽，含不可作答的排期类型

**证据**

- `review.py:679-687` 的标题说明写“仅 chapter 任务”，实际条件是 `item_type != "question"`。
- `memory_service.py:1063-1066` 会创建 `item_type="reflection"` 的排期。
- 复习列表、内容读取、作答分别只接受 `question` / `chapter`：`review.py:153`、`review.py:214-223`、`review.py:252-254`、`review.py:503-504`。
- `summary` 的 items 分支对其他类型直接显示“复习任务 #id”（`review.py:750-761`），但用户点进去没有对应作答能力。

**后果**

- `reflection` 或其他未来类型被计入 `tasks_due` 和 `total_due`，但列表不返回，内容接口返回 400，用户看到无法清零的到期数。
- 若未来为记忆卡建立 `anki_card` 类型排期，会同时被 `cards_due`（按卡 `due_at`）和 `tasks_due`（非 question）计数，形成新的双计。

**测试缺口**

现有测试只造 `question` 与 `chapter` 排期；注释也把“非 question”误当成“只有 chapter”。没有 `reflection`、未知类型、`anki_card` 排期的计数与可执行性断言。

### F3. 完成最后一课后重复提交，返回 `0 / total / 0%`

**证据**

- `lessons.py:87-102` 的 `_goal_for_chapter` 只查 `active` / `paused` 目标。
- 最后一章完成时 `lessons.py:319-327` 把目标置为 `completed`。
- 再次请求同一章时，`_goal_for_chapter` 返回 `None`；`_progress` 在 `lessons.py:107-108` 返回 `done=0, percent=0`。

**后果**

- `POST /api/lessons/chapters/{id}/complete` 对已结课课程重复调用会把响应从 100% 打回 0%，前端若用响应刷新进度会闪回未完成。
- 已有测试 `test_lessons_api.py:378-396` 只验证第一次完成最后一章；`test_lessons_api.py:308-314` 的重复提交只测了非最后一章。

### F4. 完成课时结算任务：跨目标、已结束目标与 `chapter_id=NULL`

**证据**

- `lessons.py:329-341` 的任务条件只按 `Task.chapter_id == chapter_id` 和 `pending/in_progress`；只有找到目标时才追加 `Task.goal_id == goal.id`（`lessons.py:334-335`）。
- 当目标已 `completed` 或找不到活动目标时，条件退化为“该用户所有目标下同一章的未完成任务”，没有 `Goal.status` 约束；可能结算暂停/已完成目标里遗留的任务。
- 同资料存在多个活动目标时，`_goal_for_chapter` 只返回“前沿匹配优先，否则最近更新”的一个目标；其他目标的同章任务不会被结算。
- 2026-12-27 生产问题的 16 个任务 `chapter_id` 为空，数据修复回填了字段（`issues.md:1630`）；任务接口用 `_task_chapter_id` 从 `source_ref` 回退（`routers/goals.py:115-123`），但 `complete_lesson` 没有同步回退，测试 `test_20261227_task_hygiene.py:85-123` 只覆盖任务序列化。

**后果**

- 多目标同资料时，完成课时只清一部分任务；旧目标残留任务继续出现在逾期/今日视图。
- 已结束目标的遗留任务可能在用户完成另一门同资料课程时被顺带完成，产生错误历史。
- 未迁移的旧任务即使页面已显示章节链接，完成本课也不会结算它。

### F5. 时区来源不一致：今日页、阅读统计、滚动预算、前端 chip 各认一套

**证据**

- `behavior_evidence_service.py:33-40`：无偏好或非法偏好时统一回退 UTC。
- `day_progress.py:42-43` 与 `reading_stats_service.py:135-138` 使用该解析结果。
- `rolling_study_service.py:133-139` 在 `source != "coach_preference"`、单目标且 `goal.time_zone` 存在时，改用目标时区。因此缺偏好且单目标场景下，“今日预算”的日期可能不是 `day_progress` 的日期。
- `TodayPage.tsx:865-875` 的复盘 chip 固定 `+8h` 计算 CST 当天，不读取用户/服务端时区；后端复盘的“今天”按用户时区。
- `test_rolling_study_service.py:51-52` 同时把偏好与目标可用时区设为 `Asia/Shanghai`，没有暴露来源冲突；`test_reading_stats.py:62` 只测显式偏好；`test_daily_feedback.py` 的缺偏好用例（`:223-228`）只验证提醒开关。

**后果**

- 非东八区用户在本地跨日后，chip 与后端统计日错位。
- 未设置时区但目标带时区的用户，滚动学习用到“当地今天”，今日页/阅读统计仍按 UTC 日界。

### F6. 阅读统计的边界和归属规则缺少测试保护

**证据**

- 规则明确“按会话 `started_at` 的本地日归属，跨午夜算开始日”（`reading_stats_service.py:1-4`、`reading_stats_service.py:131-133`），聚合也使用开始时间（`:60-67`）。
- 心跳续接条件是 `<= 120` 秒（`:108`）。
- streak 只在 `days` 窗口内计算（`:56-57`、`:30-45`），最长被窗口截断。
- 统计用当前用户时区重新解释历史 `started_at` 并查询（`:135-149`）；用户改时区后历史分桶会改变。
- 缺失偏好回退 UTC 来自通用解析器，但无针对阅读统计的测试。

**测试缺口**

`test_reading_stats.py:114-142` 只测立即续接和切换资料，不测 120 秒与 121 秒；`:153-180` 只测日内与明确时区，不测跨午夜会话、缺失偏好、时区变更、streak 超过窗口、窗口外的未来/脏会话。

### F7. “今天完成了多少”两套算法：按计划日计数 vs 按完成时间计数

**证据**

- `day_progress.py:22-28` 的 `tasks_done/tasks_total` 只查 `Task.planned_date == day`，按当前 `Task.status` 判断完成，不限制目标状态。
- `day_progress.py:70` 直接使用该结果；`:94-99` 的 `tomorrow_reviews` 只统计 `[明天 00:00, 后天 00:00)` 内到期排期，不包含之前已逾期且仍 `pending` 的积压。
- `learning.py:188-202` 的 dashboard：`today_task_count` 按计划日，`today_completed_count` 却按 `completed_at` 落在今天，不限原计划日。
- `test_daily_feedback.py` 与 `test_lessons_api.py` 未覆盖“昨天计划、今天完成”的任务在两套接口中的差异；`issues.md:1636-1641` 的生产现场恰好存在多天逾期任务。

**后果**

- 完成一项逾期任务后，dashboard 今日完成数 +1，但 `day-progress.tasks_done` 仍不变（它不在今天 `tasks_total` 中）。
- 计划今天的任务若昨天已提前完成，当前状态法会把它算作今天已完成，而完成时间法不算。
- `tomorrow_reviews` 在有逾期积压时只显示“明天新到期”数量，容易被用户理解为“明天只需复习这么多”。

### F8. 课程百分比是指针语义，不是任务完成语义

**证据**

- `courses.py:175-188` 与 `lessons.py:105-123` 都按 `plan_current_chapter_id` 在章节列表中的下标计算已完成章数；只有目标状态为 `completed` 时直接给 100%。
- `completed_chapters` 只在计算 `next_chapter` 回退时使用（`courses.py:145-153`、`:191-198`）。
- 历史问题 `issues.md:1636-1641` 显示目标前沿与任务/进度会因旧任务和脏数据分离；该次用数据修复和主行动 frontier 规避，但接口本身没有“指针与已完成任务谁为准”的契约测试。

**后果**

- 指针领先时百分比虚高；任务已完成但指针未推进时百分比偏低。
- 最后一课重复完成返回 0%（F3）是该语义在结课状态上的直接破口。

## 3. 关键边界用例清单

| 类别 | 边界用例 | 当前覆盖 | 风险 |
| --- | --- | --- | --- |
| 复习到期 | `scheduled_date == now`、`next_review_at == now`、`due_at == now` 必须算到期 | 测试均用过去或未来，无精确等于 | 中 |
| 复习到期 | 已撤回卡片/错题不进 summary、dashboard、due-count、列表 | 无 | 高 |
| 复习到期 | 排期存在但错题/章节已删除或不属于当前用户 | 无 | 高 |
| 复习到期 | `reflection` / 未知类型 / `anki_card` 排期如何计数与展示 | 无 | 高 |
| 复习到期 | 无 `ReviewSchedule` 的到期错题是否应出现在 badge 与 summary | 无 | 高 |
| 复习汇总 | `summary.total_due` 与 `/review/due-count` 的关系 | 无跨接口相等断言 | 高 |
| 复习活动 | 午夜前 1 微秒、午夜整点、DST 23/25 小时日 | `test_daily_feedback.py:65-111`、`test_a03_review_activity.py:50-71` 已覆盖 | 低 |
| 复习活动 | `days=7` 为当前自然周，`days=1` 为当天 | `test_a03_review_activity.py:73-96` 已覆盖 | 低 |
| 今日任务 | 昨天计划、今天完成（逾期完成） | 无跨 `day-progress`/dashboard 对照 | 高 |
| 今日任务 | 今天计划、昨天提前完成，今天查看 | 无 | 中 |
| 今日任务 | 暂停/已完成目标下的今日任务与逾期任务 | 无显式目标状态用例 | 高 |
| 今日任务 | `tomorrow_reviews` 同时有历史逾期与明天新到期 | `e2e/test_learning_loop.py` 只测单条明天到期 | 中 |
| 今日任务 | `tasks_done + tasks_total` 在重复完成/撤销/撤销事件后保持当前状态 | `test_daily_feedback.py:113-165` 覆盖完成事件幂等与并发 | 低 |
| 课程完成 | 最后一课首次完成、重复完成、并发完成 | 只测首次 | 高 |
| 课程完成 | 多活动目标同资料，只完成选中目标的同章任务 | 无 | 高 |
| 课程完成 | 目标已完成后再次完成同一章，不得跨目标结算 | 无 | 高 |
| 课程完成 | `chapter_id=NULL`、仅有 `source_ref.chapter_id` 的旧任务 | 仅任务序列化有测试 | 高 |
| 课程完成 | 未验收试点任务在重复完成/并发完成下仍被拦截 | 单次路径有 `test_pilot_task_gate.py` | 中 |
| 课程进度 | 指针领先/落后于已完成任务时的百分比与下一课 | 仅正常数据 | 中 |
| 阅读统计 | 心跳间隔恰好 120 秒与 120.001 秒 | 无 | 中 |
| 阅读统计 | 跨午夜开始、持续到次日的会话归属开始日 | 只有注释和实现，无测试 | 中 |
| 阅读统计 | 缺失/非法时区回退 UTC | 无 | 中 |
| 阅读统计 | 用户修改时区后历史会话重新分桶 | 无 | 中 |
| 阅读统计 | streak 大于 `days` 窗口时是否截断 | 无 | 中 |
| 阅读统计 | 窗口内 `started_at` 位于未来或 `ended_at < started_at` 的脏数据 | 无 | 低 |
| 时区/前端 | 非东八区用户在本地午夜前后打开今日页复盘 chip | 无 | 中 |
| 时区/预算 | 无偏好、单目标带时区时 `day_progress` 与滚动预算同日 | 无 | 高 |

## 4. 覆盖缺口矩阵

| 领域 | 相关测试文件 | 已覆盖较强 | 主要缺口 | 优先级 |
| --- | --- | --- | --- | --- |
| 到期复习统一计数 | `test_lp3_review_read_only.py`、`test_m3_review.py`、`test_20261227_action_review_consistency.py` | 正常排期的徽标/dashboard/列表一致；question 不双计；summary 基本三类 | 撤回、孤儿、无排期错题、非 chapter/question 类型、summary 与 due-count 等价 | P0 |
| 今日任务与完成事件 | `test_daily_feedback.py`、`e2e/test_learning_loop.py` | 半开区间、DST、完成事件幂等、并发完成 | 逾期完成跨接口、目标状态过滤、今日当前状态与完成时间语义 | P1 |
| 课时完成 | `test_lessons_api.py`、`test_pilot_task_gate.py`、`test_20261227_task_hygiene.py` | 首次完成推进、逾期任务结算、旧章不回退、试点门禁、任务 `source_ref` 展示 | 最后一课重复、多目标、完成目标残留、`chapter_id=NULL` 结算、并发 | P0 |
| 课程进度 | `test_courses_api.py` | 正常进度、下一课、主行动、权限 | 指针与任务不一致、结课重复、空章/重排后指针失效 | P1 |
| 阅读统计 | `test_reading_stats.py` | 基本心跳、时区聚合、streak 宽限、空值、权限 | 120 秒边界、跨午夜、缺时区、改时区、streak 截断、脏会话 | P1 |
| 滚动学习预算 | `test_rolling_study_service.py` | 锁定主行动、重复扣费、失败回退、并发 prep | 时区来源冲突、跨午夜窗口边界 | P1 |
| 复习活动统计 | `test_a03_review_activity.py` | 半开区间、当前周、事件不可变、幂等、跨用户 | 到期等号边界、归档排期是否应进活动统计（目前按事件历史设计） | P2 |
| 今日页前端 | `TodayPage.test.tsx`、`TodayPage` 其他测试 | 主 CTA、汇总展示、逾期提示、复盘交互 | 非 CST 的本地日界线、summary 失败回退分配、无时区注入 | P1 |

## 5. 建议新增测试文件与最小断言

### 5.1 `backend/tests/test_20270101_review_due_consistency.py`

- 建一张 `retracted_at` 非空的到期 `AnkiCard`、一条已撤回到期 `WrongQuestion`、一条对应 `Question` 排期：期望 `due-count`、dashboard、`summary`、`review/tasks` 的有效可执行数量一致，均不把已撤回对象算入。
- 建 `item_type="reflection"`、未知类型、`item_type="anki_card"` 的到期排期：断言 `tasks_due` 不把它们当章节任务；若产品决定支持，必须同时能从列表返回并可作答，不能只计数。
- 建仅 `WrongQuestion.next_review_at <= now` 而无 `ReviewSchedule` 的错题：断言其是否应进入 badge 与 summary 的口径固定，不出现两接口一增一减。
- 对卡片、错题、排期分别构造 `due_at/scheduled_date == now`：断言等号属于到期（`<=`）。
- 构造其他用户/已删除目标的排期：断言不出现在任何用户计数与列表中。

### 5.2 `backend/tests/test_20270101_lesson_completion_semantics.py`

- 单章目标首次完成返回 `done=1,total=1,percent=100`；再次 POST 仍返回 100%，`completed_task_ids=[]`，目标仍 `completed`。
- 同资料两个活动目标：完成一章只结算目标目标下的任务，另一目标同章任务保持原状态；响应进度使用当前选择目标。
- 目标已完成后存在遗留 `pending` 任务：再次完成同章不得把该目标或其他已完成/暂停目标的遗留任务结算为完成。
- 只有 `source_ref={"chapter_id": chapter_id}`、`chapter_id=None` 的旧任务：按产品确认的兼容策略断言“完成本课应结算”或“必须迁移后结算”，不能静默留在 `pending`。
- 两个并发 POST 同一最后一章：只产生一条 `task.completed` 事件/一条目标推进结果，两个响应进度一致。

### 5.3 `backend/tests/test_20270101_day_progress_semantics.py`

- 无 `CoachPreference` 的用户：`day-progress.day`、dashboard `today`、滚动预算 `time_zone` 均为同一默认时区（建议显式断言 UTC 或产品确认后的值）。
- 单目标 `goal.time_zone="Asia/Shanghai"` 且无用户偏好：断言今日页与滚动预算是否应一致，防止同一请求链出现两个日期。
- 昨天计划、今天完成的任务：固定产品口径，断言 dashboard 与 `day-progress.tasks_done/tasks_total` 的预期对应关系。
- 暂停/已完成目标下有今天任务：断言是否计入 `tasks_total`，不允许两接口各自解释。
- 创建“历史逾期 pending + 明天新到期”排期：断言 `tomorrow_reviews` 的口径是“明天新到期”还是“截至明天仍未完成”，并在字段文案/测试中固定。

### 5.4 `backend/tests/test_20270101_reading_stats_boundaries.py`

- 心跳间隔恰好 120 秒：同一会话续接；120 秒加 1 秒：新会话。
- 会话在本地 23:59 开始、跨到次日：`today/window/daily` 均计入开始日；不要同时出现在次日。
- 无偏好/非法时区：断言 `/api/reading/stats` 使用 UTC 并返回 `time_zone="UTC"`。
- 用户从 `Asia/Shanghai` 改为 `America/New_York`：断言历史会话是重新分桶还是冻结原日，用测试固定产品决策。
- 连续阅读天数超过 `days`：断言 streak 是窗口上限还是完整连续天数，并按确认口径固定。
- 构造 `started_at` 晚于当前时刻但仍在明天零点前的会话：断言是否计入今日，防止脏数据污染。

### 5.5 `frontend/src/features/today/TodayPage.timezone.test.tsx`

- 用户时区为 `America/Los_Angeles`，任务 `completed_at` 处于 UTC 日界附近但 CST 已换日：断言复盘 chip 按用户本地日显示，而不是硬编码 CST。
- 同一任务在用户本地次日打开今日页：chip 消失。
- `/api/review/summary` 失败但 `due_review_count=3` 时：断言回退只落到一个明确入口，不把卡片/错题重复归入任务。

### 5.6 `backend/tests/test_20270101_timezone_consistency.py`

- 对同一用户、同一 `now`，并行调用 `get_day_progress`、`get_reading_stats`、`compute_lesson_budget`、`resolve_today_primary_action`，断言返回的 `day/time_zone` 完全一致。
- 覆盖四种偏好：显式用户偏好、无偏好、非法偏好、无偏好且单目标带 `goal.time_zone`。

## 6. 待确认产品口径问题

1. **复习“到期数”定义为可执行条目还是排期账本？** 若是可执行条目，已撤回、孤儿、未挂排期的错题、不可作答的 `reflection` 都不应进入徽标和今日汇总；若是排期账本，则列表应能展示或解释不可作答项。
2. **卡片是否叠加在复习排期之外？** `summary.total_due = cards + wrong + tasks`，但徽标只数 `ReviewSchedule`。需要明确卡片是否也要有统一排期，或明确今日页显示的是“卡片 + 排期”的叠加值。
3. **“今日完成”按计划日还是完成时刻？** 逾期任务今天补完应计入今日成果还是原计划日？提前完成的任务在计划日当天是否还显示为已完成？
4. **`tomorrow_reviews` 是“明天新到期”还是“截至明天仍欠的复习”？** 当前实现排除历史逾期，文案需要避免用户误判。
5. **时区优先级是什么？** 用户明确偏好 > 单目标时区 > 默认 UTC，还是缺少偏好时一律 UTC？用户修改时区后，历史学习/阅读统计应重新分桶还是保持原归属？
6. **阅读会话跨午夜归属开始日、整段时长算开始小时，是否接受？** 当前文档与实现一致，但用户可能预期按自然日拆分。
7. **课程百分比以指针还是任务为准？** 两者冲突时，主行动、进度条、完成按钮应以哪套状态为唯一事实源？
8. **旧任务 `chapter_id=NULL` 的兼容策略？** 是完成课时按 `source_ref` 回退结算，还是要求迁移清洗、接口只认 `chapter_id`？
9. **复盘 chip 的“今天”按谁的时区？** 应改为用户本地日，还是直接使用服务端返回的 `day`？
10. **历史复习统计是否包含后来归档/撤回的条目？** `review_stats` 明确按不可变事件计数，这是产品决定，应写入契约并补一条“撤回后历史仍计入”的断言固定。

## 7. 只读扫描摘要

- 检索关键词：`due_reviews_where`、`count_due_reviews`、`get_review_summary`、`cards_due`、`wrong_due`、`tasks_due`、`complete_lesson`、`day_task_counts`、`tomorrow_reviews`、`resolve_analysis_time_zone`、`retracted_at`、`HEARTBEAT_GAP_SECONDS`、`compute_streak`、`cstDay`、`plan_current_chapter_id`。
- 命中范围：`backend/app` 62 个文件，`backend/tests` 31 个文件，`frontend/src/features/today` 4 个文件，合计 310 条命中行。
- 核心带读文件：`day_progress.py`、`review_due_count.py`、`review_stats.py`、`reading_stats_service.py`、`rolling_study_service.py`、`behavior_evidence_service.py`、`review.py`、`lessons.py`、`courses.py`、`learning.py`、`TodayPage.tsx`。
- 测试抽查：上述 10 个复习/课时/今日测试文件，另有 `test_20261227_task_hygiene.py`、`test_pilot_task_gate.py`、`e2e/test_learning_loop.py` 与前端 `TodayPage`。
- 历史来源：`issues.md` 相关 9 组条目，关联提交 `710b05e`、`b4753bf`、`df03b4d`、`0442333`、`ebd5996`、`0ce5ee6`、`eea3645`、`bf71f8d`、`8428168`、`3d7b31f`。

