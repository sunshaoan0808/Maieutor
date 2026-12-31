# w-6 后端：Tutor 二期 — partial/fail 自动生成复习卡

只改本目录（/root/Maieutor），禁止 git 命令，禁止打印/读取凭据，禁止删库、禁止改其他文件。Python 用 `/root/.venvs/maieutor-m1/bin/python`（不要找其他 venv）。

## 文件范围（只允许改这些）
- `backend/app/services/lesson_tutor_service.py`
- `backend/tests/test_lesson_tutor.py`

## 目标契约
在苏格拉底教练 `answer` 分支中，当评测 verdict 为 `partial` 或 `fail` 时，把这道薄弱题落成一张复习卡（复用现有 `AnkiCard` 模型，不新增表、不调用额外模型）：
- 在 `lock_user_mutation(db, user_id)` 之后、`await db.commit()` 之前创建。
- `front` = 当前待回答问题 `current_q`（strip 后截断到 500 字符）；如果为空则用 `f"第{step}步复习：{key_point[:80]}"` 兜底。
- `back` = `eval_payload.feedback.strip()`；若能取到当前 step 对应的核心要点（来自本章 LessonPack 的 key_points，检查 `base_context` 现有字段），追加 `\n\n核心点：...`；总长截断到 2000 字符。
- `user_id=user_id`，`source="lesson"`，`tags=f"chapter:{chapter_id},lesson_tutor"`，`tags_source="auto"`，`chapter_id=chapter_id`，`due_at=utc_now_db()`，`interval_days=1`，`ease_factor=250`，`repetitions=0`。（若模型没有 `chapter_id` 字段，先确认 `backend/app/models/anki.py` 再按实际字段处理，不要臆造。）
- 去重：同 user 下存在相同 `front` 的未删除卡片则跳过、不重复创建（不覆盖用户改过的内容）；不因重复回答生成第二张。
- 仅 partial/fail 创建；`pass` 不创建。跨用户隔离：只能查/建当前 user 的卡。
- 失败不应破坏原有对话落库/SSE 流程（写卡在事务内，异常按原逻辑回滚并返回错误即可，不要吞错导致半提交）。

## 测试与验收（必须真跑）
在 `backend/tests/test_lesson_tutor.py` 增加测试（复用现有 fake provider / fixture）至少覆盖：
1. partial 回答会创建 1 张 AnkiCard，front/back/source/chapter_id/tags 正确且 back 含反馈/核心点。
2. fail 同样创建；同一问题再次 partial/fail 不重复创建（数量仍 1）。
3. pass 不创建卡片。
4. 用户隔离：另一用户无此卡/不会复用他人卡。
运行并贴出结果：
```
cd /root/Maieutor/backend
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_tutor.py -q
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_anki.py -q
```
限时 10 分钟；若全量命令慢，先保证 `test_lesson_tutor.py` 通过并如实报告。最后回复：改动文件、契约实现要点、测试输出摘要、遗留问题。不要自述“应该通过”，必须附真实命令输出。
