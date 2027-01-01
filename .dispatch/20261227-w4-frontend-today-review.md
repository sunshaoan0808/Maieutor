# 20261227-w4 前端：今日页/复习页口径与折叠内容修正

工作目录：`/root/wt-maieutor-w4`（git worktree，分支 fix/20261227-w4）
禁止：任何 git 命令、docker 命令、改白名单之外的文件。

## 白名单
- frontend/src/features/today/TodayPage.tsx、TodayPage.test.tsx
- frontend/src/features/today/TodayPrimaryActionCard.tsx（及其测试）
- frontend/src/features/today/LearningHandoff.tsx（及其测试）
- frontend/src/features/today/useTodayData.ts（及其测试）
- frontend/src/features/today/ 下 today 相关 css module
- frontend/src/features/review/ReviewPage.tsx、RecallSessions.test.tsx（及该目录测试）
- frontend/src/services/todayApi.ts / reviewApi.ts 类型补充（仅加字段类型）

## 背景与后端新契约（另一路在改后端，按此假设写前端）
- `/api/learning/dashboard` 将新增 `due_card_count`（到期记忆卡数）。
- `/api/review/summary` 的 `tasks_due` 将只算非错题的章节复习任务，并新增 `total_due`。

## 必须实现
1. **今日页页头**：在"待复习 N 项"旁增加到期记忆卡指标"记忆卡 N 张"（data.dashboard.due_card_count，>0 才显示），点击跳 `/anki`（若路由不是 /anki 查 App.tsx 用真实路由）。两个数字不再互相冒充。
2. **ReviewPage**：明确这是错题复习——按钮/标题出现"错题"字样，例如"开始复习错题 N 项"；如 summary 有 cards_due>0，显示"另有 N 张记忆卡到期"并可跳记忆卡页。同步修改所有旧断言。
3. **今日其他折叠**：`今日其他` 区块默认展开（`<details open>` 或等价），别把任务、复习汇总、草案藏起来。
4. **今日任务文案**：'今天还没有安排任务' 时，如果任务数据里有 planned_date 早于今天且未完成的任务，要显示"N 项逾期任务"及去课程计划的链接/按钮（数据从 Today 已有 tasks/courses 里算，别加新接口）。
5. **任务草案去重（前端防线）**：useTodayData 生成 draftCards 时，若 tasks 里已有 pending/in_progress 任务且归一化标题与草案标题相同，则跳过该草案，避免用户看到已存在任务的"任务草案"重复确认。
6. **交接日期**：LearningHandoff 若交接日期不是今天，标题显示真实日期（如 "学习交接 · 12月20日"），不要冒充今日；字段名按现有数据。
7. **主行动卡**：TodayPrimaryActionCard 里 "有 N 项待复习" 改成说明范围（"当前课程有 N 项待复习"），避免与页头全量数字冲突。
8. **复习汇总区块**：数据有 total_due 时显示总到期；tasks_due=0 时不显示"复习任务 0 条"这类空行；cards_due / wrong_due 文案别重复把同一 9 条算两遍。
9. **测试**：更新/新增 TodayPage.test.tsx、TodayPrimaryActionCard 测试、LearningHandoff 测试、RecallSessions.test.tsx 覆盖以上行为；跑 `cd frontend && npx vitest run <相关测试>` 和 `npx tsc --noEmit`。

## 交付
中文简报：每个点的实现位置、测试真实输出（passed 数）、tsc 结果。不要大段 diff。
