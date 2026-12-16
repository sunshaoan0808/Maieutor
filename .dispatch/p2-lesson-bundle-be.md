# P2 课时页 bundle 后端切片

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`。只读/改写下面列出的文件；**禁止任何 git 操作、禁止 docker、禁止读取 `.env*` 或密钥文件、禁止跑全量 pytest**（后台已有一个全量回归进程在跑，只能跑本单指定测试）。不要改 `.dispatch/`、`issues.md`、`frontend/`、`backend/app/main.py`。

## 目标

新增一个课时页聚合读接口，把课时页打开时原本要发的 5 个 GET（chapter、wrapup、highlights、annotations、bookmarks）合并成 1 个请求。保持现有单接口不变，前端会逐步切换。

### 新接口

`GET /api/lessons/chapters/{chapter_id}/bundle`

成功返回 HTTP 200，JSON 精确形状：

```json
{
  "lesson": { "...": "与现有 GET /api/lessons/chapters/{chapter_id} 的 LessonDetail 完全一致" },
  "wrapup": null,
  "highlights": { "items": [] },
  "annotations": { "items": [] },
  "bookmarks": { "items": [] }
}
```

- `wrapup`：有结课记录时返回与现有 `GET .../wrapup` 完全一致的对象，没有时返回 `null`（不要返回 404）。
- `highlights` / `annotations` / `bookmarks`：返回该课时所属 `material_id` 下、当前用户全部记录的列表，字段与现有三个 list 接口完全一致；不要按 chapter 过滤（前端会按章节过滤），不要少字段。
- 章节不存在或不属于当前用户：仍返回 404，不泄露存在性。
- 必须保持用户隔离和现有 `LessonDetail` 行为不变；不要触发模型调用、不要写库。

## 实现约束

- 只允许改/建：
  - `backend/app/routers/lessons.py`
  - `backend/app/schemas/lesson.py`
  - `backend/tests/test_lesson_bundle.py`（新）
- 优先复用 `_owned_chapter`、`get_lesson` 的组装逻辑（可抽成内部 helper，避免复制 60 行）、`lesson_wrapup_service.get_wrapup`、`_wrapup_out`，以及现有 marks 查询/序列化逻辑。无法直接复用时，按现有 list 接口的查询条件和排序实现；不要新依赖、不要迁移。
- 只在现有 `lessons.router` 上加路由（prefix 已是 `/api/lessons`）；不要改 `main.py`。
- 返回 schema 建议加在 `app/schemas/lesson.py`；如复用 marks 的 list schema 会形成循环导入，就在 `schemas/lesson.py` 定义等价的 Pydantic list 包装，字段名/序列化必须与现有接口一致。
- 所有 DB 读取用同一个 `AsyncSession`；一次 bundle 不要 N+1，不要额外外部 IO。

## 测试要求

在 `backend/tests/test_lesson_bundle.py` 覆盖至少：

1. 正常 bundle：lesson 与现有单章 GET 关键字段一致，wrapup 为 null，marks 三类 items 都存在且是当前用户该 material 的记录。
2. 已有 wrapup 时 bundle 返回完整 wrapup。
3. 别人的章节 / 不存在章节返回 404（不能返回别人的数据）。
4. 材料下多个章节时 marks 返回该材料全部记录（不是只返回当前章），由前端过滤。

沿用仓库现有 fixtures / 测试风格（参考 `backend/tests/` 里 lessons 相关测试）。命令必须在 `backend/` 下执行：

```bash
/root/.venvs/maieutor-m1/bin/python -m pytest tests/test_lesson_bundle.py -q -p no:cacheprovider
```

只跑这一个测试文件，不要跑全量。最终回答必须列出：改动文件、测试命令与真实通过数量、已知风险；不要声称 git 提交。
