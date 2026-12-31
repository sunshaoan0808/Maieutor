# 任务：蓝图 §9 第 4 条——课程详情 tabs 收拢（前端）

仓库：`/root/Maieutor`（React + Vite + TS + CSS Modules + vitest；前端在 `frontend/`）。你**只改前端**，不碰 `backend/`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker` 命令；禁止读取 `.env`、任何密钥文件。
- 只改下面「允许改的文件」；其余一律不动（包括 `issues.md`、`docs/`）。
- 不新增第三方依赖、不新增/不改后端接口（只用现有 API）；注释用中文；深浅色用 CSS 变量（别写死 `#fff/#000`）。
- 宿主机依赖已装好，`cd /root/Maieutor/frontend` 后直接 `npx`。测试真实跑通再报告。

## 背景（先读，别猜）
- 蓝图：`docs/plans/2026-12-11-course-first-ia-blueprint.md` §9 第 4 条：「**课程 = 目标；课程详情内收拢「学习 / 路线 / 计划 / 评估」tabs，`/goals`、`/plans`、`/roadmap` 不再与课程并列。**」
- 路由：`frontend/src/App.tsx`；导航：`frontend/src/app/nav.tsx`（`MORE_NAV` 里有 `roadmap`、`plan`（含 plans/goals 两个 tab））；测试自己找。
- 现有页面：`frontend/src/features/{goals/GoalsPage,plans/PlansPage,roadmap/RoadmapPage}.tsx`（都调 `usePageChrome`、自带外层页面容器/头部）。
- 课程 API：`frontend/src/services/courseApi.ts` 的 `getCourses()`（返回 `{courses, primary_goal_id}`，`CourseItem` 字段见 `courseApi.ts`）；任务：`frontend/src/services/goalApi.ts` 的 `listGoalTasks(goalId)`（`GoalTaskItem` 有 `chapter_id / chapter_title / status / pilot_gate / roadmap_node_key`）；评估历史只有按任务：`GET /api/evaluations?task_id=<id>`（**没有 goal 级聚合**）。
- 课程卡样式与 `courseEntryPath()` 在 `frontend/src/features/courses/CourseCard.tsx`。

## 允许改 / 新增的文件
- 新增 `frontend/src/features/courses/CourseDetailPage.tsx`（可加同目录 `.module.css`）
- 改 `frontend/src/features/courses/CoursesPage.tsx`、`CourseCard.tsx`、`CourseCard.test.tsx`
- 改 `frontend/src/features/roadmap/RoadmapPage.tsx`（只加 `embedded` 支持）
- 改 `frontend/src/features/plans/PlansPage.tsx`（只加 `embedded` 支持）
- 改 `frontend/src/App.tsx`、`frontend/src/app/nav.tsx`
- 新增 `frontend/src/app/LegacyCourseRedirect.tsx`
- 新增 `frontend/src/features/courses/CourseDetailPage.test.tsx`、`frontend/src/app/nav.test.tsx`（若已有 nav 测试就改它）
- 对应已存在测试如需同步断言可改（仅限上述模块的测试）

---

## 要做的 3 件事

### 1. 课程详情页 `/courses/:goalId`（`CourseDetailPage.tsx`）
- 数据：`getCourses()` 里找 `goal_id === Number(:goalId)` 的课程；找不到给空态（Notice/占位 + 返回 `/courses` 链接）。加载态用 `Skeleton`（照 `CoursesPage.tsx`）。`usePageChrome({ title: 课程标题 or '课程' })`。
- 顶部课程头：标题、`第 done/total 章`、进度条（复用现有 `projTrack/projFill` 样式写法）、主按钮「继续学」→ `courseEntryPath(course)`，以及 `<Link to="/courses">` 返回「我的课程」。
- 四个 tab：**学习 / 路线 / 计划 / 评估**。tab 状态放 URL `?tab=learn|roadmap|plan|eval`（默认 `learn`，非法值回退 `learn`；切换用 `useSearchParams` + `replace: true`）。tab 栏用 `role="tablist"` / `role="tab"` + `aria-selected`；手机窄屏横向可滚、不换行。

### 2. 各 tab 内容
- **学习**：`listGoalTasks(goalId)` 拉本课程任务，按状态分组展示（待学/进行中 → 已完成）；每条显示标题、有 `chapter_title` 时显示章节名、状态。**有 `chapter_id` 的条目**给「去学这一讲」链接 → `/lesson/{goalId}/{chapter_id}`；没有 `chapter_id` 的条目不得产生死链（只显示文字）。空态「还没有学习任务」。底部保留「继续学」主按钮。
- **路线**：复用 `RoadmapPage`。给它加可选 prop `embedded?: boolean`（默认 false，行为完全不变）：embedded 时不调 `usePageChrome`、不渲染外层 `<Page>` 容器/多余上边距，**用内部 state 而非 URL 的 `tab` 参数** 管理它自己的 route/materials 切换（避免与外层 `?tab=roadmap` 冲突）；当前 goalId 走 prop（embedded 模式 prop 优先于 URL 的 `goal_id`）。只做最小改动，现有 `RoadmapPage.test.tsx` 必须仍通过。
- **计划**：复用 `PlansPage`。加可选 prop `embedded?: boolean`（默认 false，行为不变）：embedded 时不调 `usePageChrome`、不渲染外层页面容器/重复标题。最小改动。
- **评估**：不改后端。展示 ①课程目标卡（标题、`goal.status`、有 `deadline` / `target_level` 就显示）；②验收概况：本课程已完成任务数、`pilot_gate === true` 的任务数；③最近评估：从 `listGoalTasks` 结果里取 `status === 'completed'` 的任务，**最多取 3 个**（按 id 倒序），各调一次 `GET /api/evaluations?task_id=`（用 services 现有 `apiFetch` 封装；返回 `{evaluations:[{score,passed,verdict,created_at,task_title,...}]}`，字段缺要容错），平铺显示分数/通过未通过/时间；无数据或失败显示「还没有评估记录」；④链接「查看学习报告」→ `/eda`。**严禁 N+1：最多 3 个请求**。

### 3. 课程列表与导航收拢
- `CoursesPage.tsx` + `CourseCard.tsx`：点课程卡不再直跳课时，而是进课程详情 `/courses/{goal_id}`（主行为进详情页；卡片视觉与字段保持现状，只改点击目标语义；`CourseCard.test.tsx` 同步断言）。
- `App.tsx`：加 `<Route path="/courses/:goalId" element={<CourseDetailPage />} />`。旧路径保留兼容（不删旧路由、不删 GoalsPage/PlansPage/RoadmapPage 文件）：`/goals`、`/plans`、`/roadmap` 改用 `LegacyCourseRedirect`（`frontend/src/app/LegacyCourseRedirect.tsx`）：
  - 读 `getCourses()`，目标课程优先：`/goals` 带 `?goal=<id>` 则用该 id，否则 `primary_goal_id` 对应课程，否则第一门课；
  - 存在则 `<Navigate to="/courses/{id}?tab=<learn|plan|roadmap>" replace />`；`tab` 分别：`/goals`→`learn`，`/plans`→`plan`，`/roadmap`→`roadmap`；
  - 无课程/失败 → `/courses`；加载中返回空容器（别闪错误）。
- `nav.tsx`：`MORE_NAV` 去掉 `roadmap` 条目与 `plan` 条目（含 plans/goals 两个 tab）；其余 items（coach / worlds / focus / insight）与 `PRIMARY_NAV` 四个主 tab 不动。全仓搜一下 `MORE_NAV`、`key: 'plan'`、`key: 'roadmap'` 的引用，同步修正避免死引用。页内指向 `/goals`、`/plans`、`/roadmap` 的旧链接不用改（重定向兜底）。

---

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/Maieutor/frontend
npx vitest run src/features/courses src/features/plans src/features/roadmap src/app
npx tsc --noEmit
npm run lint
npm run build
```
- 新测试 `CourseDetailPage.test.tsx` 必须覆盖：①课程头 + 4 个 tab（默认 learn，切换写 URL）②学习 tab：有 `chapter_id` 的任务渲染 `/lesson/{goalId}/{chapter_id}` 链接，无 `chapter_id` 不产生死链 ③评估 tab：只对最多 3 个 completed 任务请求评估接口（mock apiFetch 断言调用次数 ≤3）且渲染分数。mock 风格照 `CourseCard.test.tsx` / `RoadmapPage.test.tsx`。
- nav 测试断言 `MORE_NAV` 不再含 `roadmap` / `plan` 项。
- 报告贴 vitest 通过数 + `tsc`/`lint`/`build` 结果（EXIT 状态）。

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 验证真实输出（vitest 通过数，tsc/lint/build 结果）
3. 未完成 / 有疑虑的地方（没有就写「无」）
