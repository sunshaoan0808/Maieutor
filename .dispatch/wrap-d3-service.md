# 任务 WRAP-D3：结课产物服务层与路由（幂等 + force 重生成）

## 前置（都已在磁盘上，先读再动手）

- `backend/app/models/lesson_wrapup.py`（D1 产出，表 `lesson_wrapups`，字段 `diary_md/group_lines/next_hook/model/degraded/created_at/updated_at`）
- `backend/app/services/lesson_wrapup_ai.py`（D2 产出：`build_evidence_block(evidence)`、`generate_wrapup_payload(provider, evidence, language)`、`WrapupPayload`）
- `backend/app/routers/lessons.py`：已有 `_owned_chapter(db, user_id, chapter_id) -> (Chapter, Material)`（做归属校验的现成函数，**复用它，别新写权限**）、`_goal_for_chapter`、`_progress`。路由前缀见文件顶部 `APIRouter(prefix="/api/lessons")`。
- provider 工厂：`from app.ai.factory import AIProviderFactory`，调用范式照 `backend/app/services/chapter_quiz_service.py`（它拿 provider 后交给 `chapter_quiz_ai` 干活，用完记得 `close_provider_safely`，见 `app.ai.base`）。

## 要做的事

### 1) `backend/app/services/lesson_wrapup_service.py`

```python
async def get_wrapup(db, user_id: int, chapter_id: int) -> LessonWrapup | None
async def generate_wrapup(db, user_id: int, chapter_id: int, *, force: bool = False) -> LessonWrapup
```

要求：

- **证据抽取**（全部只读该用户、该章、该材料的数据）：
  - `chapter.lesson_json` 里的 `key_points` / `terms`（LessonPack，见 `app/schemas` 里的定义，先确认字段名）。
  - 该章最近一次 `ChapterQuizAttempt`（`status="completed"`）的 `grade_json["items"]` 里 `verdict != "correct"` 的题（题干 + 参考答案）。
  - 该材料的划线/笔记：用现有 `highlight` / `note` 模型，取最近各 5 条（注意它们是否挂在 material 上还是 chapter 上，先 grep 确认，别猜）。
  - 上一条 `LessonWrapup.next_hook`（若上一章有）。
- **幂等**：`force=False` 且已有行 → 直接返回；`force=True` → 覆盖同一行（`id` 不变，`created_at` 不变，`updated_at` 变）。
- **并发**：走 `from app.utils.mutation_lock import lock_user_mutation`（照 `lessons.py:230` 的用法），避免双击出两行；唯一约束冲突（`IntegrityError`）时回滚 → 重新读取返回已有行。
- **失败不落空行**：provider/解析失败抛 `HTTPException(502, "结课产物生成失败，请重试")`，库里不留半条。
- 每次生成把 `model` 写成真实模型名（provider 返回里有就用，没有就写 `"unknown"`）。
- 语言：`from app.i18n import user_locale`，取用户语言传进 `generate_wrapup_payload`。

### 2) 路由（追加到 `backend/app/routers/lessons.py` 末尾，不动已有路由）

```python
@router.get("/chapters/{chapter_id}/wrapup")     # 200 或 404
@router.post("/chapters/{chapter_id}/wrapup")    # 201，query 参数 force: bool = False
```

- 两条都先 `_owned_chapter(...)` 做归属（他人的章返回 404，与现有行为一致）。
- 返回体 schema 放 `backend/app/schemas/lesson.py`（新加 `LessonWrapupOut`：`chapter_id / diary_md / group_lines / next_hook / degraded / created_at`）。`group_lines` 直接透传 JSONB 列表。
- **不许改** `/complete` 的返回结构（回归面太大）。

### 3) 测试 `backend/tests/test_lesson_wrapup_route.py`

用现有 conftest 的 fixture（先看 `backend/tests/conftest.py` 怎么造 user/material/chapter，照抄）：

- 首次 POST → 201，库里 1 行。
- 再 POST（force 缺省）→ 200/201 但库里仍 1 行且 `id` 不变。
- `force=true` → 内容变化、`id` 不变。
- 非本人 chapter → 404。
- provider 抛异常 → 502 且库里 0 行（用 monkeypatch 替换 `AIProviderFactory` 或 service 内的 `generate_wrapup_payload`）。
- **所有测试必须 stub 掉真实模型调用**，不许打网络。

## 约束

- 只改/新增：`backend/app/services/lesson_wrapup_service.py`、`backend/app/routers/lessons.py`（仅末尾追加）、`backend/app/schemas/lesson.py`（仅追加）、`backend/tests/test_lesson_wrapup_route.py`。
- **禁 docker**、**禁 git commit/push/reset**、禁改前端、禁改 `lesson_wrapup_ai.py` 与模型（如发现它们有 bug，在报告里写清楚，别自己改）。
- 不许为了过测试把断言改弱（例如把「库里 1 行」改成「≥1 行」）。

## 验收（贴真实输出）

1. `cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_wrapup_route.py -v` → 全绿，贴条数。
2. `cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest tests/ -q -x -k "lesson"` → 不比基线多红（先跑基线写进报告）。
3. `grep -n "chapters/{chapter_id}/wrapup" backend/app/routers/lessons.py` → 两条。

## 报告格式

第一段：`_owned_chapter` / 锁 / provider 的实际用法（文件:行）。第二段：改动文件。第三段：验收输出。第四段：发现的上游问题（没有就写「无」）。
