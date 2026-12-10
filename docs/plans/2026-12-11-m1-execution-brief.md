# M1 执行细则：入口换位 + 课程层（P-1 最高优先级）

> 给编码代理（opencode / deepseek-v4.1-flash）的唯一任务书。只做 M1，不做 M2–M5。
> 仓库：`/root/Maieutor`（FastAPI + SQLAlchemy async + React/Vite/TS）。
> 蓝图：`docs/plans/2026-12-11-course-first-ia-blueprint.md`（先读 §0–§4、§5 表）。

---

## 0. 铁律（违反即失败）

1. **不要 `git commit` / `git push` / `docker build` / `docker compose up`**。改代码 + 跑测试即可，部署由主 agent 验收后执行。
2. **不要读取或修改 `.env`、`/root/secrets-backup/*`、任何 key/token 文件**。
3. 不要动 M2+ 范围：不建 `/lesson/*` 页、不改精读、不改 PDF 阅读器内部排版。
4. 不新建 `Course` 表、不做数据库迁移。课程 = 现有 `Goal`（字段已够，见 §2）。
5. 所有新增 UI 文案走 `tr('中文')`（`frontend/src/i18n`），不硬编码。
6. 保留既有路由与深链（`/review`、`/goals`、`/pomodoro`、`/materials` 等）可用，只是导航入口位置变。
7. 手机优先：412×915 视口零横向溢出；不新增抽屉/弹窗/多层嵌套。

---

## 1. 路由与导航（前端）

现状（已核实）：
- `frontend/src/App.tsx`：`<Route path="/" element={<CoachPage />} />`，`/today` 是 TodayPage
- `frontend/src/app/nav.tsx`：`PRIMARY_NAV` = 今天 / 学习路线 / 教练对话(path `/`) / 番茄钟；`HUB_NAV` = 复习 / 资料 / 计划 / 洞察

改成：
1. `App.tsx`
   - `/` → `<Navigate to="/today" replace />`
   - 新增 `/coach`（CoachPage），保留 `/conversations/:id`（原样）
   - `/today` 保持 TodayPage
2. `nav.tsx`
   - `PRIMARY_NAV`（顺序固定）：**今天 `/today`** · **课程 `/courses`** · **资料 `/materials`** · **复习 `/review`**
   - 教练：从 PRIMARY 移除；新增一个不在主 tab 的入口（`MORE_NAV` 内或侧栏底部「教练对话」→ `/coach`）
   - `HUB_NAV` 保留 资料/复习 两个 hub；学习路线、计划、洞察、番茄钟统一放进新的 `MORE_NAV`（侧栏「更多」，不占主 tab）
   - 教练 path 从 `/` 改为 `/coach`，`match: ['/conversations']`
3. 任何指向 `/` 代表「教练」的链接/按钮（如首页空态、Dashboard 快捷入口）改为 `/coach`；`grep -rn "to=\"/\"\|navigate('/')" frontend/src` 逐个核对
4. 新增页面 `frontend/src/features/courses/CoursesPage.tsx`（路由 `/courses`）：
   - 课程列表 = 调 `GET /api/courses`
   - 每张卡：标题、资料名、进度环/条（x/y 章）、当前章、按钮「继续学」（M1 先跳 `/materials/{material_id}` 阅读器，M2 再换成课时页）
   - 空态：一句话 +「去资料库建第一门课」按钮 → `/materials`
   - 复用现有卡片/排版组件与 `today.module.css` 风格，不引入新依赖

---

## 2. 后端：课程聚合 + 下一步

课程实体 = `Goal`（`backend/app/models/goal.py`）：
`material_id`、`title`、`status`、`plan_current_chapter_id`、`plan_per_session`、`plan_total_days`、`plan_weekdays`、`plan_start_date`、`deadline`。
章节 = `Chapter`（`backend/app/models/material.py`，属 `material_id`）。

### 2.1 `GET /api/courses`
新文件 `backend/app/routers/courses.py`，在 `app/main.py` 注册（找现有 `include_router` 段落，同风格）。

响应（Pydantic schema 放 `backend/app/schemas/course.py`）：

```json
{
  "courses": [
    {
      "goal_id": 12,
      "title": "SMT 核心工艺解析",
      "material_id": 9,
      "material_title": "SMT核心工艺解析与案例分析.pdf",
      "status": "active",
      "progress": {"done": 3, "total": 21, "percent": 14},
      "current_chapter": {"id": 101, "title": "第 4 章 印刷工艺", "page_start": 88},
      "next_chapter": {"id": 101, "title": "第 4 章 印刷工艺", "est_minutes": 25},
      "today_task_count": 2,
      "deadline": "2027-01-20"
    }
  ],
  "primary_goal_id": 12
}
```

规则：
- 只返回当前用户 `status in ('active','paused')` 的 Goal，`active` 在前，`deadline` 升序，其次 `updated_at` 降序
- `total` = 该 material 的 Chapter 总数（分母为 0 时 percent=0）；`done` = 章序号 ≤ 当前章序号的章数（用 `Chapter.id` 在本 material 内的排序位置算，别假设 id 连续）
- `next_chapter` = 当前章（`plan_current_chapter_id`）或第一个未完成的章
- `est_minutes` = `clamp(章字数 / 220, 10, 45)` 取整；拿不到字数给 25
- `today_task_count` = 该 goal 今日未完成 task 数（复用 `goals` 里 `tasks/daily` 的取数逻辑，抽函数不要复制 SQL）
- `primary_goal_id` = 最近有学习活动的 active goal（`StudySession`/`LearningEvent` 最近一条；没有则取列表第一个；无课程为 null）
- 用户隔离：一律 `user_id == current_user.id`，越权 404 不是 403

### 2.2 `GET /api/next-action`
同文件。按蓝图 §4 五级优先级返回**唯一**动作：

```json
{"kind": "lesson|task|review|done|create_course",
 "title": "继续第 4 章 印刷工艺",
 "subtitle": "预计 25 分钟 · 进度 3/21",
 "target": "/materials/9",
 "reason": "上次学到一半"}
```

优先级：
1. 有进行中课时（当前章已读但未完成 → 用 `StudySession`/`ChapterQuizAttempt`/`LearningEvent` 判定；M1 允许简化：`plan_current_chapter_id` 存在且该章无完成记录） → `lesson`
2. 今日任务有未完成「读/练」 → `task`，`target=/today`
3. `review/due-count` > 8 → `review`，`target=/review`
4. 今日任务全清 → `done`，`target=/coach`（课后复盘入口，M4 再完善）
5. 无课程 → `create_course`，`target=/materials`

### 2.3 测试（必须真跑）
- `backend/tests/test_courses_api.py`：至少 4 例
  - 正常返回进度/下一章/primary
  - 忽略其他用户 goal（构造两个用户）
  - 无章节时 percent=0 不崩
  - `next-action` 五个分支各一例（可参数化）
- 用现有 fixture 风格（参考 `backend/tests/` 里已通过的文件）；`pytest -q` 必须全绿，不新增依赖

---

## 3. 今日页改造（`frontend/src/features/today/TodayPage.tsx`）

保留现有能力（热力图、计划、任务勾选、CoachSuggestion、日报反馈），只重组首屏顺序：

1. **顶部：主课大卡**（新组件 `CourseCard.tsx`，data 来自 `GET /api/courses` 的 primary）
   - 课程名 + 资料名 + 进度「第 3/21 章」+ 进度条
   - **一个主按钮**「继续学 · 第 4 章 印刷工艺（25 分钟）」→ `next-action.target`
   - 次要文字链「我的课程」→ `/courses`
2. **今日任务**（现有 plan/tasks 区块上移，保持勾选逻辑不动）
3. **到期复习**（现有 review 数据；无到期则整块不渲染，不留空壳）
4. 其余（热力图/洞察/手写记录）保持在下方，不删功能
5. `useTodayData.ts` 增加 courses / next-action 查询（react-query，`staleTime` 与现有查询一致），失败不阻塞首屏（降级为只显示今日任务）

新前端测试：
- `CourseCard.test.tsx`：渲染进度与按钮文案、点击回调
- `nextAction` 纯函数（若有映射逻辑）或组件快照 1 例
- 现有 `TodayPage.test.tsx`、`buildToday.test.ts` 必须继续通过（如断言改了就同步更新断言）

---

## 4. 验收（交付时逐条贴真实输出）

1. `cd frontend && npx tsc -p ./tsconfig.json --noEmit` → 0 错
2. `cd frontend && npx vitest run` → 全绿（贴 passed 数）
3. `cd /root/Maieutor && /root/.venvs/maieutor-test/bin/python -m pytest tests/test_courses_api.py -q` → 全绿
4. `grep -rn "\"/\"\|'/' " frontend/src/App.tsx` 确认 `/` 是重定向，教练在 `/coach`
5. 说明改了哪些文件（`git status --porcelain` 输出原样贴），不提交

## 5. 边界提醒

- 后端现有 `goals.py` 很大（900+ 行），**只读它、抽函数复用**，不要复制粘贴 SQL/ORM 查询
- `tasks/daily` 返回结构先读再复用，不要猜字段名
- 时间口径东八区：日期比较用 `date.today()` 的既有封装（搜 `CST`/`timezone` 现有用法），不要写死 UTC
- 中文注释可以，但代码标识符用英文
