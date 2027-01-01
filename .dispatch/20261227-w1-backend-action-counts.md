# 20261227-w1 后端：今日主行动与复习口径统一

工作目录：`/root/wt-maieutor-w1`（git worktree，分支 fix/20261227-w1）
禁止：任何 git 命令、docker 命令、改生产数据库、改白名单之外的文件。

## 白名单
- backend/app/routers/courses.py
- backend/app/routers/review.py
- backend/app/routers/learning.py
- backend/app/services/today_primary_action_service.py
- backend/tests/test_20261227_action_review_consistency.py（新建）
- 如需给 review summary 加字段，可在 review.py 内联 Pydantic 或 backend/app/schemas/ 下对应 review schema（若必须，报告里列明）

## 背景缺陷（已实测）
1. `GET /api/next-action` 与 `GET /api/today/primary-action` 口径打架：前者返回 review（复习 9 项），后者返回 continue_task 并落到 `/conversations/14`。
2. 任务型主行动被强制改道到旧教练会话：today_primary_action_service.py 约 449-472 行把所有 continue_task 且无 practice route 的动作改成 Coach 会话。
3. `/api/review/summary` 重复计数：同一个 9 条 WrongQuestion 的 ReviewSchedule（item_type='question'）既进 wrong_due=9 又进 tasks_due=9，items 列表也会重复出现；今日页显示"错题 9 道 · 复习任务 9 条"。
4. 今日页页头只显示 ReviewSchedule 的 due_review_count=9，看不到 10 张到期记忆卡（AnkiCard）。

## 必须实现
1. **主行动改道**（today_primary_action_service.py）：
   - 路由优先级：`chapter_id 存在` → `/lesson/{goal_id}/{chapter_id}`；无 chapter 但有 practice route → 保留 practice route；两者都没有才允许落到 Coach 会话。
   - chapter_id 来源：decision.primary 的 chapter_id，回退查 Task.chapter_id。route 改成 lesson 后保留 meta.practice_route 可访问。
   - 不要破坏非任务分支（review / create_course / 等）。
2. **/api/next-action 统一**（courses.py）：改为调用 `resolve_today_primary_action`，把主行动映射回 NextActionResponse：
   - route `/review` → kind="review"；`/lesson/` → kind="lesson"；其它 task/practice/coach → kind="task"。
   - title 用主行动 title，target 用主行动 route，subtitle 用主行动里可用的说明（estimated_minutes 等），reason 给 "今日主行动"。
   - 无主行动时回退现有逻辑。返回结构字段名保持兼容，前端 CourseCard / 测试不能炸。
3. **复习汇总去重**（review.py summary）：
   - `tasks_due` 只统计 item_type != 'question' 的到期 ReviewSchedule（chapter 任务），避免与 wrong_due 重复。
   - items 列表跳过 item_type='question' 的 ReviewSchedule 项（错题已单独生成条目），保留 chapter 任务项，仍限制总条数。
   - 响应新增 `total_due = cards_due + wrong_due + tasks_due`（不改已有字段名）。
4. **dashboard 暴露到期记忆卡**（learning.py）：响应新增 `due_card_count`（AnkiCard due_at <= now 的数量），保留原有字段。若该接口有 response schema，同步加字段。
5. **测试**：新建 `backend/tests/test_20261227_action_review_consistency.py`，覆盖：
   - next-action 与 primary-action 在同一状态下 target/kind 一致（至少覆盖 review 或 task 分支之一，按现有测试 fixture 习惯写）；
   - review summary 不重复（构造 1 条 question ReviewSchedule + 1 条 WrongQuestion 到期时 wrong_due=1, tasks_due=0, total_due 不含重复）；
   - dashboard 返回 due_card_count。
   跑：`cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest -q tests/test_20261227_action_review_consistency.py -p no:cacheprovider`，再跑现有相关旧测试（如 tests 中搜索 next-action/review summary 的用例）确认不回归。

## 交付
最后用中文报告：改了哪些文件/关键函数、测试真实输出（用例数与 passed/failed）、未完成或风险点。不要粘贴大段 diff。
