# Tutor 二期：partial/fail 自动生成复习卡

日期：2026-12-15
状态：已实现（w-6，2026-12-15；单测 22 passed；全量回归后台进行中）

## 目标

课时内苏格拉底教练（Tutor v1，`947f301` 已上线）在回答判定为 `partial` / `fail` 时，除留在当前 step 追问外，自动把这道薄弱题记成一张复习卡，用户之后可在复习/Anki 界面直接回顾；不额外调用 AI，不新增表。

## 契约

- 触发：`action="answer"` 的评测 verdict 为 `partial` 或 `fail`；`pass` 不触发。
- 卡片数据：复用 `AnkiCard`；`user_id` 为当前用户；`front` = 当前待回答问题（strip、截断 500 字符，空则 `第{step}步复习：{核心点}` 兜底）；`back` = 评测 feedback，并能取到当前 step 的 LessonPack key point 时追加「核心点：…」，总长截断 2000 字符。
- 分类：`source="lesson"`、`tags=f"chapter:{chapter_id},lesson_tutor"`、`tags_source="auto"`、`chapter_id`、`due_at=utc_now_db()`、`interval_days=1`、`ease_factor=250`、`repetitions=0`（以模型实际字段为准）。
- 去重：同用户已有相同 `front` 的卡片则跳过，不覆盖用户修改，也不重复创建。
- 事务：在 `lock_user_mutation` 之后、原提交之前写卡；失败走原回滚/错误路径，不造成半提交。
- 隔离：任何查询/写入都带当前 `user_id`。

## 非目标

- 不改前端，不改 Tutor 对话状态机/step 规则，不新增数据库迁移，不新建“错题”表。
- 不做群聊式教练，不自动发送答案，不为了制卡额外调模型。

## 验收

- `backend/tests/test_lesson_tutor.py` 新增用例：partial 创建卡、fail 创建卡、重复回答不重复创建、pass 不创建、跨用户隔离；真实 pytest 全绿。
- `tests/test_anki.py` 不回归；全量后端 pytest 另跑回归。
- 改动仅 `backend/app/services/lesson_tutor_service.py`、`backend/tests/test_lesson_tutor.py`。
