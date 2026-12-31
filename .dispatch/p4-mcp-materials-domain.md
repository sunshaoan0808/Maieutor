# P4 MCP 教材域工具（实现 + 单测）

仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`（当前 HEAD 已含 Obsidian/发版改动）。只读/改写下面列出的文件，禁止任何 git 操作、禁止 docker 命令、禁止读取 `.env*` 或任何密钥文件。

## 目标

在 `backend/app/mcp/server.py` 的现有 MCP bridge（已有 learning/handoff/anki/roadmap 等工具，复用 OAuth scope `SCOPE_READ`/`SCOPE_WRITE`、`_AuditedTool` 审计、`current_user_id`/`missing_scope`/`external_session_id`/`get_sync_state` 模式）里新增 **5 个教材域工具**，并全部写单测：

1. `list_materials`（READ）：列出当前用户自己的资料（id、title、kind/type、created/updated 等精简字段），支持可选 `limit`（1..100，默认 20）。
2. `search_materials`（READ）：按 query 做教材检索。复用 `RetrievalRouter(db).search_with_diagnostics(query, user_id=user_id, source_types=["material"], top_k=...)`（与 `search_context` 同样的 DB 调用方式）；返回精简 hits（每条含 material_id、title/来源定位、excerpt 截断 ~2000 字），并处理无结果。
3. `get_material_excerpts`（READ）：读取指定 `material_id` 的摘录/批注（现有 `reading_state_service.list_annotations(db, user_id, material_id)`；返回 id、quote、body、color、chapter_title、created_at 等）；必须先验证资料属于当前用户（参考 `get_owned_row` / `MaterialService` 的 ownership 模式），不存在或别人的 → `ToolError("material not found")`，不要泄露存在性。支持可选 `limit`（默认 50，最大 200）。
4. `create_excerpt`（WRITE）：给指定 `material_id` 新建一条摘录/批注，参数 `material_id`, `quote`（≥1，最多 2000 字，超长截断）, `body`（可选，默认空字符串？注意模型 `body` NOT NULL 且服务层可能要求 ≥1；若 `body` 为空用空字符串或给出明确默认，测试断言实际落库值）, `color`（可选）, `chapter_title`（可选）。复用 `reading_state_service.create_annotation(...)`，ownership 校验同上，返回创建的 annotation 精简字段。不修改资料本身。
5. `get_reading_state`（READ）：读取当前用户的阅读状态。可选 `material_id`：给了就返回该资料的 `MaterialReadingProgress`（reading_state_service.get_progress，ownership 校验）；没给就返回该用户所有进度摘要（最多 20 条，按 updated_at 倒序）＋今日阅读统计（复用 `reading_stats_service` 里已有查询函数，返回 today_seconds 等，注意别引入迁移）。字段保持 JSON 可序列化（日期/时间为 ISO 字符串或已有 service 输出）。

## 实现约束

- 优先把业务查询放进新文件 `backend/app/mcp/materials_domain.py`（或类似），`server.py` 只加 5 个 async 工具函数并追加到 `registrations` 的 tuple 列表（每项 `(fn, description, read_only, scope)`；读工具 `True/SCOPE_READ`，写工具 `False/SCOPE_WRITE`）。**不要**改动已有工具的行为/签名/描述。
- 每个工具必须先做 `missing_scope` 检查（返回 denied），再 `current_user_id(ctx)`；读类/写类都按现有工具返回 `{"conversation_sync": sync, ...}` 吗——按现有惯例：新工具同样可取 `get_sync_state` 并把它放进返回（写工具用 `async with session_factory.begin() as db:`；只读用 `async with session_factory() as db:`），保持一致。
- 参数用 Pydantic 注解 + `Annotated[..., Field(...)]`/`StringConstraints`，确保 SDK 生成的 input schema 严格（未知键 forbid）；不要用裸 dict。
- 所有查询必须按 `user_id` 隔离（`Material.user_id == user_id` / service 的 user_id 参数）；不存在一律 `ToolError`，不抛 HTTPException。
- 复用现有 helper，不新增 DB 迁移，不引入新依赖；注意 server.py 的 tool description 简洁说明用途且不编造数据（学习资料是用户数据）。
- 只允许改/建：
  - `backend/app/mcp/server.py`
  - `backend/app/mcp/materials_domain.py`（新）
  - `backend/tests/test_mcp_materials_domain.py`（新）
  - 如确需新 schema/小工具，可在 `backend/app/mcp/` 下新建文件。
- 不要改 `backend/app/models/`、`backend/app/routers/`、alembic、`.dispatch/`、`issues.md`、`docker-compose.yml`、前端。

## 测试要求

在 `backend/tests/test_mcp_materials_domain.py` 用仓库现有 MCP bridge 测试风格（参考 `backend/tests/test_mcp_bridge.py` / `test_mcp_today_brief.py`）覆盖：
- 认证/scope 缺失时返回 denied（无副作用）；
- list_materials 只返回本人资料（造两个用户隔离）；
- search_materials 正常命中 + 无命中；
- get_material_excerpts 本人资料有/无批注，别人的 material_id 返回 ToolError；
- create_excerpt 落库成功（再次 get_material_excerpts 能读到），超过 2000 字截断；
- get_reading_state 有进度/无进度 + 今日统计字段可序列化。

## 自验命令（必须跑，贴真实输出）

```bash
cd /root/Maieutor
/root/.venvs/maieutor-m1/bin/python -m pytest -q -n 4 -p no:cacheprovider backend/tests/test_mcp_materials_domain.py backend/tests/test_mcp_bridge.py backend/tests/test_mcp_today_brief.py
```

完成时报告：改动文件清单、新增工具名与 scope、测试真实结果（passed/failed）、任何未做的点。不要 git commit/push。
