# 任务：可携带教学包 v1（后端导出/导入）

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`。

## 背景
现有 `chat_skills` 只有 CRUD，`learning_roadmaps` 只能从文本/画布导入，缺少“路线提纲 + 提示词技能”的可携带教学包。请实现后端 v1，方便把一套教学配置导出成 JSON 再导入到自己的另一个目标。

## 只允许改这些文件
- `backend/app/schemas/teaching_pack.py`（新建）
- `backend/app/services/teaching_pack_service.py`（新建）
- `backend/app/routers/teaching_packs.py`（新建）
- `backend/tests/test_teaching_packs.py`（新建）
- `backend/app/main.py`（只允许加一行 import 和一行 `include_router`，prefix 用 `/api/teaching-packs`）

仓库已有 7 个未提交的“深度讲解”改动，严禁改动：
`backend/app/services/lesson_tutor_ai.py`、`backend/app/schemas/lesson.py`、`backend/app/services/lesson_tutor_service.py`、`frontend/src/features/lesson/lessonTutorApi.ts`、`frontend/src/features/lesson/LessonTutorCard.tsx`、`frontend/src/features/lesson/LessonTutorCard.module.css`、`backend/tests/test_lesson_tutor.py`。

禁止修改白名单外任何文件；禁止 git commit/push/reset/checkout/stash/rebase；禁止 docker；禁止读取 `.env*` 或密钥文件；禁止访问生产数据库或调用外部模型。可以只读 `git status/diff`。

## API 契约
全部要求 `get_current_user` 鉴权，严格按 `user_id` 做所有权隔离。

### 1. `GET /api/teaching-packs/export?goal_id=<int>`
校验 goal 属于当前用户，否则 404（不要泄露他人目标是否存在）。
返回 JSON：
```json
{
  "format": "maieutor.teaching_pack.v1",
  "exported_at": "ISO UTC 时间",
  "title": "目标标题",
  "roadmap_outline": "可被现有 parse_outline 解析的阶段/节点文本，或 null",
  "skills": [
    {"slug": "...", "name": "...", "description": "...", "instructions": "...", "enabled": true}
  ]
}
```
要求：
- `roadmap_outline` 来自该目标当前 active 的路线版本 snapshot（`stages_nodes_snapshot`）；先读 `roadmap_canvas_service.parse_outline` / `save_canvas` 等确认可用文本格式，导出文本必须能被现有导入解析。无 active 路线时返回 `null`。
- `skills` 只导出当前用户自己的 `chat_skill_definitions`，最多 50 条，不导出 `user_id` 等内部字段。
- 不输出任何密钥、邮箱、token。

### 2. `POST /api/teaching-packs/import?goal_id=<int>&dry_run=false`
请求体就是上述教学包 JSON（Pydantic schema，`extra="forbid"` 可选但需明确）。
校验：
- `format` 必须等于 `maieutor.teaching_pack.v1`。
- `roadmap_outline` 最长 20000 字符；`skills` 最多 30 条。
- skill：`slug` 1–32 字符，只允许小写字母/数字/连字符；`name` 1–100；`description` ≤500；`instructions` 1–4000；`enabled` 默认 true。
- `dry_run=true`：不写 DB，返回预览摘要，例如：
  `{"valid": true, "title": "...", "skill_count": 2, "roadmap_char_count": 123, "existing_skill_slugs": ["..."], "warnings": []}`。
- 真正导入：
  - goal 所有权校验同 export；不存在的 goal → 404。
  - 若有 `roadmap_outline`，复用现有 `import_canvas(db, user_id, goal_id, outline, direction_key="auto", use_ai_parse=False)` 创建路线草稿（不要自行重写解析器），返回 draft 的 `id`/`revision` 等可序列化字段。
  - 技能逐个插入 `chat_skill_definitions`；**绝不覆盖已有 skill**。slug 冲突时自动重命名为 `slug-2`、`slug-3`…（总长仍 ≤32；若截断后冲突继续递增），在响应中返回 `skills_renamed` 记录 `{from, to}`；成功插入的返回 `skills_created`。
  - 如果既没有 roadmap_outline 也没有有效技能，返回 422。
  - 任一输入非法返回 422，不产生部分写入（复用/自行保证事务；不要吞异常后继续写）。
返回：
```json
{
  "valid": true,
  "goal_id": 1,
  "roadmap_draft": {"id": 5, "revision": 1},
  "skills_created": ["slug"],
  "skills_renamed": [{"from": "x", "to": "x-2"}],
  "warnings": []
}
```
如果 `import_canvas` 已提交事务，至少保证校验发生在写入前、技能冲突不产生覆盖；不要调用 AI。

### 3. 路由注册
`backend/app/main.py` 里照现有风格注册，`prefix="/api/teaching-packs"`，中文 tags。

## 测试要求（新建 `backend/tests/test_teaching_packs.py`）
照着仓库现有 router 测试的 fixture / 测试客户端写法（先读 `tests/test_chat_skills_stage_c.py`、`tests/test_roadmap_skill_stage_d.py`），至少覆盖：
1. 导出：有 active roadmap + 2 个 skill，字段/格式正确；无 roadmap 时为 null。
2. 越权导出/导入别人的 goal → 404。
3. dry_run 返回摘要且数据库无新增。
4. 真正导入：创建 roadmap draft，合法技能入库，slug 冲突自动改名不覆盖。
5. 空包/超长 outline/非法 skill → 422，且没有部分写入。
6. 导出不含 `user_id` 或任何敏感字段。

## 验证并报告
必须实际执行并把输出/退出码写进最终回复：
```bash
cd /root/Maieutor/backend
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_teaching_packs.py
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_chat_skills_stage_c.py tests/test_roadmap_skill_stage_d.py
git diff --check
```
最终只报告：改了哪些文件、运行的命令与通过数/退出码、接口与契约的偏差（如有）、未完成项。不要提交。
