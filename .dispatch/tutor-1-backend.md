# tutor-1 后端：课时内交互式苏格拉底教练

先读 `/root/Maieutor/docs/plans/2026-12-15-lesson-tutor-plan.md` 的「后端契约」「AI 契约」「验收」三节，严格按契约实现，不要自行扩大功能。

## 目标

给 Maieutor 后端加课时内交互式教练：
- 新表 `lesson_tutor_turns` + 迁移 `20261223_108_lesson_tutor`
- `GET /api/lessons/chapters/{chapter_id}/tutor` → `LessonTutorOut`
- `POST /api/lessons/chapters/{chapter_id}/tutor` → SSE（`start` / `answer` / `hint`）
- AI 出题 + 评估，3 步对应 `LessonPack.key_points` 的 3 条；答对才推进，partial/fail 留在当前步骤追问；每步先 explain（1–2 句只讲一个机制）再 question。
- 完整 pytest（mock AI，不真实联网）。

## 文件白名单（只准改这些）

- `backend/app/models/lesson_tutor.py`（新增）
- `backend/app/models/__init__.py`
- `backend/alembic/versions/20261223_108_lesson_tutor.py`（新增）
- `backend/app/services/lesson_tutor_ai.py`（新增）
- `backend/app/services/lesson_tutor_service.py`（新增）
- `backend/app/routers/lessons.py`
- `backend/app/schemas/lesson.py`
- `backend/app/utils/transaction_policy.py`（仅当架构测试要求登记 commit owner）
- `backend/tests/test_lesson_tutor.py`（新增）

**不许动前端、不许改其他文件**；需要改白名单外文件就停下在报告里说明。

## 必须遵守

- **禁止任何 git 命令；禁止打印任何 token/key/连接串；禁止删库/写生产库/禁 docker；只改 `/root/Maieutor` 目录。**
- 不改已有 `/discussion`、`/wrapup`、章末自测、`/groupchat` 行为。
- 写库只写 `lesson_tutor_turns`；不动学习进度/报告/卡片表。
- 复用现有基础设施：`_owned_chapter` 语义、`AIProviderFactory.create_provider(db=db, scenario="review", user_id=user_id)`、`user_locale`、`language_instruction`、`lock_user_mutation`、`close_provider_safely`、discussion 的 SSE 格式与 AI JSON 解析重试范式；不要复制一套新的 provider 工厂。
- AI 调用外部耗时前 `await db.commit()` 结束读事务；AI 失败/解析失败不得落半行。
- 先读 `backend/app/services/lesson_discussion_service.py`、`lesson_discussion_ai.py`、`routers/lessons.py`、`schemas/lesson.py`、`models/lesson_discussion.py` 与迁移 107，按同风格实现。
- 测试用现有 conftest 模式（参考 `backend/tests/test_lesson_discussion.py`），mock AI provider，不真实调外部网络。

## 验收（先跑基线，再在报告贴真实命令尾部输出）

```bash
cd /root/Maieutor/backend
# 改动前先跑并记录：
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_transaction_ownership_architecture.py -q
# 实现后：
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_tutor.py -q
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_tutor.py tests/test_transaction_ownership_architecture.py tests/test_lesson_discussion.py -q
/root/.venvs/maieutor-m1/bin/python -m alembic heads
```

`test_lesson_tutor.py` 至少覆盖：
- GET 空态：`status=idle`、`step=1`、`total_steps=3`、turns 为空
- start：落 explain + question、state `awaiting_answer`、question 非空、step=1；重复 start 幂等不调 AI 不新增行
- answer pass（step<3）：落 user answer + feedback（verdict=pass）+ 下一 explain/question，step+1
- answer partial / fail：落 feedback + 同 step 追问，step 不变
- hint：落 hint，step/status 不变；无待答问题时 error 且不落库
- 第 3 步 pass：state completed、question=null、只落 feedback 不落 question
- 越权章节 GET/POST 404
- answer 空/超 500 校验 422；AI 非法 JSON 重试 1 次仍失败 → error 事件且不落库
- `today_tokens` 只统计该用户今日（UTC+8）tutor turns 的 tokens

## 报告格式

1. 改动文件列表与接口/表/Schema 实际签名；
2. 基线数字与改动后 pytest 真实输出尾巴；
3. 偏离本说明的地方（没有写「无」）；未做/不确定项。
