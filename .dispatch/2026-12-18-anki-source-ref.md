# 任务：Anki 卡来源证据链 source_ref（仅后端）

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`。

## 背景
`MaterialHighlight` 保存了资料、章节、原文、字符偏移和跨视图 locator，但把高亮转成记忆卡时这些来源信息会丢失；`AnkiCard` 目前只有 `chapter_id`/`source_conversation_id`/`evidence_message_ids`，没有统一的 `source_ref`，接口 `_to_item` 也没有返回 `chapter_id`。请补上可追溯的第一条切片：**创建 Anki 卡时可附带 `highlight_id`，服务端校验所有权并落库来源快照**。

## 只允许改这些文件
- `backend/app/models/anki.py`
- `backend/app/routers/anki.py`
- `backend/alembic/versions/20261218_116_anki_source_ref.py`（新建；先 `alembic heads` 确认当前 head 是 `20261218_115_profile_ctx`，down_revision 指向它）
- `backend/tests/test_anki_source_ref.py`（新建）

仓库已有 7 个未提交的“深度讲解”改动，严禁改动：
`backend/app/services/lesson_tutor_ai.py`、`backend/app/schemas/lesson.py`、`backend/app/services/lesson_tutor_service.py`、`frontend/src/features/lesson/lessonTutorApi.ts`、`frontend/src/features/lesson/LessonTutorCard.tsx`、`frontend/src/features/lesson/LessonTutorCard.module.css`、`backend/tests/test_lesson_tutor.py`。

禁止修改白名单外任何文件；禁止 git commit/push/reset/checkout/stash/rebase；禁止 docker；禁止读取 `.env*` 或密钥文件；禁止连接或迁移生产数据库；不要调用外部模型。只允许在测试进程内用测试库/SQLite 验证。

## 契约
1. `AnkiCard` 新增可空列：
   `source_ref = Column(JSON, nullable=True, comment="来源证据快照（高亮/资料定位等）")`
   迁移文件 upgrade 添加 `source_ref` JSON 可空列，downgrade 删除；不要改其他表/列。
2. `AnkiCardCreate` 新增可选字段：
   `highlight_id: Optional[int] = None`
   原有 `front`/`back` 等字段保持不变（仍必填）。
3. 创建卡片逻辑（现有 `POST /api/anki/cards`）：
   - 若提供 `highlight_id`：按 id + `user_id == current_user.id` 查询 `MaterialHighlight`（先读 model 字段确认），找不到或不属于当前用户 → 返回 404 `"高亮不存在或无权访问"`，且不得创建卡片。
   - 构造来源快照（只快照不读取正文全文）：
     ```json
     {
       "type": "highlight",
       "highlight_id": 1,
       "material_id": 1,
       "chapter_id": 2,
       "quote": "原文片段",
       "start_offset": 10,
       "end_offset": 42,
       "locator": "...原 locator 值（保持可 JSON 序列化；若原值不是 JSON，则存原字符串）",
       "note": "高亮备注或 null"
     }
     ```
     写入 `card.source_ref`，并把 `card.chapter_id = highlight.chapter_id`（若高亮章节为空则 null）。
   - `source` 仍保持现有值 `"manual"`，不要新增枚举值，避免前端过滤语义变化。
   - 若未提供 `highlight_id`，行为与现在完全一致，`source_ref` 为 null。
   - 保持现有幂等和自动打标流程：查高亮所有权必须在任何写操作之前；`begin_idempotent_operation` 的 body 要包含新字段（直接用 `body.dict()` 即可）。
4. `_to_item(card)` 增加：
   - `"source_ref": card.source_ref`
   - `"chapter_id": card.chapter_id`
   其他响应字段不变。
5. 不要修改更新接口 `AnkiCardUpdate` 的语义（本次只做创建时来源）。

## 测试要求（新建 `backend/tests/test_anki_source_ref.py`）
先看仓库现有测试如何创建 user/material/chapter/highlight 和调用 `/api/anki/cards`（参考 `tests/test_m3_review.py`、`tests/test_highlights.py` 等）。至少覆盖：
1. 正常创建（无 highlight）：成功，`source_ref` 为 null，旧字段不变。
2. 带自己的 highlight 创建：200/201 成功，数据库和响应里的 `source_ref` 包含 `type/highlight_id/material_id/chapter_id/quote/start_offset/end_offset`，`chapter_id` 回填正确。
3. 用别人的 highlight：404，且数据库没有新增卡片。
4. 不存在的 highlight：404，无新增。
5. locator 为 JSON 字符串和 null 两种情况均可序列化且不报错。
6. 迁移链：确认 `alembic heads` 仍是单头；不需对生产库执行迁移（可选：用临时 sqlite 验证 upgrade/downgrade，若现有测试环境支持）。

## 验证并报告
必须实际执行并报告输出/退出码：
```bash
cd /root/Maieutor/backend
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_anki_source_ref.py
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_m3_review.py
/root/.venvs/maieutor-m1/bin/python -m alembic heads
git diff --check
```
最终只报告：改了哪些文件、命令与通过数/退出码、接口与契约偏差（如有）、未完成项。不要提交。
