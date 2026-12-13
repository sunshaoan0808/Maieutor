# 任务：启元 M3 复习闭环（后端）

仓库：`/root/Maieutor`（FastAPI + async SQLAlchemy 2 + PostgreSQL）。你只改后端，不碰 `frontend/`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker` 命令；禁止读取 `.env`、`.env.bak*`、任何密钥文件。
- 只改下面「允许的文件」，其余一律不动。
- 不调 LLM、不新增第三方依赖、不新增数据库迁移（表已存在，字段够用）。
- 注释用中文，风格跟现有代码一致。

## 允许改的文件
- `backend/app/routers/lessons.py`
- `backend/app/services/chapter_quiz_service.py`
- `backend/app/routers/review.py`
- `backend/app/schemas/lesson.py`
- 新增 `backend/tests/test_m3_review.py`

## 要做的三件事

### 1. `POST /api/lessons/chapters/{chapter_id}/cards`
学完一课一键制卡。

- 权限沿用同文件里的 `_owned_chapter(db, user_id, chapter_id)`，未登录用 `get_current_user`。
- 卡片来源（不调 AI，纯确定性）。`chapter.lesson_json` 的结构已确认是 `LessonPack`：`{objective, key_points[3], terms[{term,definition,page}], summary}`。
  a. **主来源 `terms`**：每张卡 front=`term`、back=`definition`（3–5 张，天然 Q/A）。
  b. **次来源错题**：该章最近一次自测（`ChapterQuizAttempt`，按 `chapter_id` + `user_id` 取 status=completed 的最新一条）的 `grade_json["items"]` 里 `verdict != "correct"`：front=`question`、back=`reference_answer`。
  c. **兜底 key_points**：仅当 `terms` 与错题合计不足 3 张时，用 `key_points` 补，front=要点、back=`summary`（截断 200 字）。严禁编造定义。
- 总卡片数 3–5 张；超出按 terms → 错题 → key_points 的顺序截断。
- 去重：同一 user 下 `front` 已存在于 `AnkiCard` 的跳过。
- 落库字段：`user_id`、`front`、`back`、`source="lesson"`、`tags=f"chapter:{chapter_id}"`、`due_at=utc_now_db()`（立即可复习）。
- 返回 `{"created": int, "cards": [{"id": int, "front": str, "back": str}]}`，在 `schemas/lesson.py` 里加 response_model。

### 2. 自测交卷自动落错题
`chapter_quiz_service.py` 里交卷函数（`submit` 那条链路，收尾处已 `commit`）之后，自动把 verdict≠correct 的题写成 `WrongQuestion` + `ReviewSchedule`：
- 复用现有 `add_wrong_answers(db, uid, row_id, indexes)` 的落库逻辑（可以抽出内部函数复用，不要复制粘贴两份）。
- 到期时间 = **次日 06:00（东八区）**，用仓库现成的时区工具（搜 `utc_now_db` 同目录的 CST/时区辅助）换算成 naive UTC 存库；找不到现成工具就用 `ZoneInfo("Asia/Shanghai")`。
- 幂等：同一次 attempt 重复提交/重复调用不能产生第二条 `WrongQuestion`（现有实现有 `row.wrong_question_ids_json` 映射，复用它）。
- 现有 `POST /api/quiz/attempts/{id}/wrong-questions` 的对外行为保持不变（仍可手动补加）。

### 3. `GET /api/review/summary`
今日页分项到期。
返回：
```json
{"cards_due": 0, "wrong_due": 0, "tasks_due": 0,
 "items": [{"kind": "card|wrong|task", "id": 1, "title": "…", "due_at": "ISO 或 null"}]}
```
- `cards_due`：`AnkiCard.due_at <= now` 的条数（当前用户）。
- `wrong_due`：`WrongQuestion.next_review_at <= now` 且 `mastery_status != "mastered"` 的条数。
- `tasks_due`：沿用现有的 `count_due_reviews(db, user_id, now)`（`app/services/review_due_count.py`）。
- `items`：三类合并按 due 升序取前 8 条；`title` 用卡片 front / 错题对应 `Question.content` / 复习任务的题目或章节标题，截断 60 字。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/Maieutor/backend
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lessons_api.py tests/test_m3_review.py -q
```
- 新测试覆盖：制卡去重、交卷自动落错题且幂等、`/api/review/summary` 三类计数。
- 测试用仓库现有的 async 测试基座（看 `tests/test_lessons_api.py` 怎么建库/建用户）。

## 报告格式（最后一条消息）
1. 改动文件清单（含每个文件做了什么）
2. pytest 真实输出（通过数 + 耗时）
3. 未完成/有疑虑的地方（没有就写「无」）
