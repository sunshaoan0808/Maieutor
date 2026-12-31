# M2 执行细则：课时页一条龙（P-1 第二阶段）

> 编码代理唯一任务书。只做 M2。前置：M1 改动已在本工作区（**未提交**），禁止 `git reset/checkout/stash/commit/push`。
> 仓库 `/root/Maieutor`，FastAPI + SQLAlchemy async + React/Vite/TS。蓝图 `docs/plans/2026-12-11-course-first-ia-blueprint.md`。
> Python 环境已备好：`/root/.venvs/maieutor-m1/bin/python`（全依赖 + pytest）。

## 目标一句话
新增 `/lesson/:goalId/:chapterId`：一章一页学完（原文 + 本课目标 + 3 要点 + 术语 + 5 题自测 + 完成→进度推进）。

## 铁律
1. **禁止** `git commit/push/reset/checkout/stash`、`docker build/up/restart`。
2. **禁止**读取 `.env`、任何密钥/token 文件；**禁止**打印密钥。
3. 不新建 `Lesson` 表；课时 = `Chapter` + 新增 `lesson_json`。
4. 不改 M1 已交付接口的既有字段语义（只允许新增字段）。
5. 自测**复用**现有题库接口，不另起一套：
   - `POST /api/quiz/chapters/{chapter_id}/start`
   - `POST /api/quiz/attempts/{attempt_id}/submit`
6. 完成任务**复用** `app/services/task_completion.py::complete_task(db, user_id, task, source=...)`，不要自己写状态流转。
7. 所有金额式/时间字段遵循既有 UTC 约定（`app/utils/utc.py`）。

## 后端

### 1) 数据
- `chapters` 新增列 `lesson_json`（JSON, nullable），模型 `app/models/material.py::Chapter`。
- Alembic 迁移：接在最新一个 revision 之后（先 `ls backend/alembic/versions | sort | tail -3` 看编号风格，例如 `20261211_89_add_chapter_lesson_json.py`）。只加列，可空，无回填。

### 2) Schema `app/schemas/lesson.py`
```
LessonTerm { term: str, definition: str, page: int | None }
LessonPack { objective: str, key_points: list[str] (3 条), terms: list[LessonTerm] (3-5 条),
             summary: str, generated_at: datetime, provider_model: str | None }
LessonDetail { chapter: {...id,title,order_index,content,page_count?},
               lesson: LessonPack | None,
               neighbors: {prev: {id,title}|None, next: {id,title}|None},
               progress: {done,total,percent, goal_title},
               latest_attempt_id: int | None }
LessonCompleteResult { next_chapter: {id,title}|None, progress: {...}, completed_task_ids: list[int] }
```

### 3) Service `app/services/lesson_pack.py`
- `async def generate_lesson_pack(provider, chapter, material, language="zh") -> LessonPack`
  - 单次 LLM 调用；参考 `app/services/chapter_quiz_ai.py` 的 `provider.chat([{"role":"user","content":prompt}], system_prompt=...)` + `parse_json` + pydantic 校验写法。
  - 输入：章标题 + 正文（截断到 6000 字，保留 `[第 N 页]` 标记）。
  - 输出严格 JSON：`{"objective": "...", "key_points": ["...","...","..."], "terms":[{"term","definition","page"}], "summary": "..."}`。
  - 校验失败重试 1 次，仍失败抛 `ValueError("课时包生成失败")` → 路由返回 502。
  - 页码：正文里有 `[第 N 页]` 时，术语尽量给 page；没有则 None。
- provider 获取方式与 `chapter_quiz.py` 路由完全一致（照抄该文件里的依赖/工厂调用，不要新造）。

### 4) 路由 `app/routers/lessons.py`（`prefix="/api/lessons"`），在 `main.py` 注册
- `GET /chapters/{chapter_id}` → `LessonDetail`
  - 鉴权：`chapter.material.user_id == current_user.id`，否则 404（不要 403，避免探测）。
  - `progress` 用与 `courses.py` 相同口径（`goal.plan_current_chapter_id` 在 ordered 列表中的位置 +1）。
  - `page_text` 不做；`content` 原样返回（前端按 `[第 N 页]` 渲染）。
- `POST /chapters/{chapter_id}/generate?force=false`
  - 已有 `lesson_json` 且 `force=false` → 直接返回缓存（记录 `cached: true`）。
  - 生成后落库 `chapter.lesson_json`，返回 `LessonPack`。
- `POST /chapters/{chapter_id}/complete`
  - 校验归属；把 `goal.plan_current_chapter_id` 推进到该章的下一章（若该 goal 当前指向的就是这一章；否则不动，幂等）。
  - 把「今天、该 chapter、pending」的 Task 用 `complete_task(..., source="lesson")` 标完成，返回 `completed_task_ids`。
  - 重复调用：不重复记录事件（`complete_task` 本身幂等），`next_chapter` 相同则返回 200。
- 全部响应 datetime 必须带时区（`app/utils/utc.py` 现成封装，测试会校验）。

## 前端

### 路由
- `frontend/src/App.tsx`：懒加载 `<Route path="/lesson/:goalId/:chapterId" element={<LessonPage />} />`（放在 AuthGate 内）。
- `frontend/src/services/lessonApi.ts`：`getLesson`, `generateLesson`, `completeLesson`（用 `apiFetch`，参照 `courseApi.ts`）。

### `frontend/src/features/lesson/LessonPage.tsx`
手机优先、全屏沉浸、**不新增白屏**（懒加载复用现有 Suspense fallback）：
1. 顶栏：返回（回 `/courses`）、`第 N/M 章`、细进度条。
2. 正文区：渲染 `chapter.content`，把 `[第 N 页]` 渲染成右侧淡色页标；长文分块但不做 PDF 重排。
3. 「本课目标」+「3 个要点」+「术语」三张轻卡片（术语可点开展开释义）。
4. 无课时包时：一块「生成本课讲解」按钮 → 调 generate（loading 态用既有 Skeleton），失败给 Notice 提示可重试。
5. 「自测 5 题」：点「开始自测」→ `POST /api/quiz/chapters/{id}/start`，逐题单选 → 提交 → 显示得分与错题；已有 `latest_attempt_id` 时显示「上次得分 X，重做」。
6. 底部「完成本课」→ `complete` → 结束页（小结 + 「存为笔记」按钮，调用现有笔记接口或预填 `/notes` 新建 + 「找教练复盘」跳 `/coach?chapter={id}`）。

### 入口改造
- `frontend/src/features/courses/CourseCard.tsx`、`CoursesPage.tsx`、`TodayPage` 主课大卡：有 `next_chapter.id` 时跳 `/lesson/{goal_id}/{next_chapter.id}`，否则保留 `/materials/{material_id}`。
- 课时页返回不丢失课程上下文（返回 `/courses`）。

### 样式
- 复用 `today.module.css` 的卡片/token 体系，禁止硬编码深色底；桌面 + 412px 双端无横向溢出。

## 测试（必须真实跑）
- 新增 `backend/tests/test_lessons_api.py`（仿 `tests/test_courses_api.py` 的 sqlite + ASGITransport 写法）：
  - 跨用户 404；GET 正常返回 progress/neighbors
  - generate：stub provider 返回固定 JSON → 落库；第二次 GET 命中缓存；`force=true` 重新生成
  - complete：推进 `plan_current_chapter_id`、完成今日 task、重复调用幂等
  - 所有响应 datetime 带时区（conftest 已自动校验）
- 新增 `frontend/src/features/lesson/LessonPage.test.tsx`：无包显示生成按钮、有点要点了、完成按钮触发 complete。
- 必跑并贴真实输出：
  - `/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lessons_api.py tests/test_courses_api.py -q`
  - `cd frontend && npx tsc -p tsconfig.json --noEmit`
  - `cd frontend && npx vitest run src/features/lesson src/features/courses --reporter=dot`

## 交付报告要求
改动文件清单、迁移 revision id、真实测试输出（原样粘贴末尾统计行）、未完成项与原因。不要写「应该/大概」。
