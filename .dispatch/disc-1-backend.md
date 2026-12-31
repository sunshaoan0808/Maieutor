# disc-1 后端：讨论课（翻书/联网/引用/今日算力）

先读 `/root/Maieutor/docs/plans/2026-12-15-discussion-class.md` 的「数据 / 接口 / 生成」三节，严格按契约实现。

## 目标
给 Maieutor 后端加讨论课：`GET /api/lessons/chapters/{id}/discussion` 和 SSE `POST .../discussion`，新表 `lesson_discussion_turns` + 迁移 `20261222_107_lesson_discussion`，翻书检索/联网/引用校验/今日算力，全部有 pytest。

## 文件白名单（只准改这些）
- `backend/app/models/lesson_discussion.py`（新增）
- `backend/app/models/__init__.py`
- `backend/alembic/versions/20261222_107_lesson_discussion.py`（新增）
- `backend/app/services/lesson_discussion_ai.py`（新增）
- `backend/app/services/lesson_discussion_service.py`（新增）
- `backend/app/routers/lessons.py`
- `backend/app/schemas/lesson.py`
- `backend/app/ai/failover.py`
- `backend/tests/test_lesson_discussion.py`（新增）

**不许动前端、不许动其他文件**；需要改白名单外文件就停下报告。

## 必须遵守
- 禁止任何 git 命令；禁止打印任何 token/key/连接串；禁止删库/写生产库；只改本目录（`/root/Maieutor`）。
- 不要改已有 `/groupchat` 接口行为；新逻辑走 `/discussion`。
- 别让群聊写学习进度/报告表：只写 `lesson_discussion_turns`。
- 测试用现有 conftest 模式（参考 `backend/tests/test_worlds_nuwa.py`、`test_lesson_wrapup_route.py`），mock AI provider 和检索/联网，不真实调外部网络。

## 验收（真实跑并贴尾部输出）
```bash
cd /root/Maieutor/backend
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_discussion.py tests/test_worlds_nuwa.py tests/test_lesson_wrapup_route.py -q
```
至少覆盖：GET 空态/有 turns、400 越权章节、422 空问题/超 500、SSE 翻书→结果并落库、tokens 累加与 UTC+8 零点后今日算力归零、联网分支、非法模型输出重试后 error 且不落库、引用只来自真实命中。

## 输出格式
- 改动文件列表
- 表/迁移/接口/Schema 实际签名
- pytest 命令与真实尾部输出
- 未做/不确定/被阻塞项
