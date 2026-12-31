# 任务书 P3-A：AI 写权限三级（后端）

## 目标
给「AI 工具调用」加一道按用户配置的三级写权限门禁，让 AI 在动数据前受控：
- `readonly`（默认）：只读工具照常跑；任何写类工具直接被拒（不执行、不落库）。
- `confirm`：写类工具不直接执行，落一条「待确认动作」，等用户批准。
- `manage`：写类工具直接执行，并写审计日志。

## 仓库与基线（重要）
- 仓库：`/root/Maieutor`，分支 `release/safe-emrank-rag-fallback`，HEAD `b2b3dc8`，工作树应干净（`.dispatch/` 未跟踪是正常的）。
- 版本号**不要改**（`backend/app/__init__.py` 等一律不动）。
- 迁移链当前单头：`20261216_101_desktop_login.py`，你的新迁移必须接在它后面，保持**单头**。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase / clean`；禁止 `docker` 命令；禁止读或改 `.env`。
- 只改本任务列出的文件；不要顺手重构别的模块。
- 不许把测试用 `--ignore` / `skip` 糊过去；失败必须修到绿。
- 跑测试必须用干净环境：`cd /root/Maieutor/backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider <files>`

## 现状勘察（已确认，别再猜）
- 工具有声明式注册表：`backend/app/services/tool_registry.py`
  - `ToolSpec` 已有字段：`permission`、`risk_level`（`read_only|pending_write|bounded_write`）、`requires_confirmation`、`kind`（`read|write_draft|memory_direct|practice_direct|roadmap_draft`）。
  - coach 场景工具集：`COACH_READ_TOOLS`、`COACH_DRAFT_TOOLS`、`COACH_PRACTICE_TOOLS`、`COACH_ROADMAP_TOOLS`。
- 实际执行入口：`backend/app/services/chat_tool_dispatch.py` 里的 `build_coach_tool_dispatcher()` → 内层 `dispatch_coach_tool(name, args, *, call_id)`（约 99–160 行）。
- 现有路由注册位置：`backend/app/main.py`（照现有 `include_router` 风格加）。
- 参考已有配置型模型写法：`backend/app/models/ai_settings.py`、`backend/app/models/search_settings.py`。

## 要做的事

### 1) 数据模型 `backend/app/models/ai_permission.py`（新建）
- `AiPermissionSetting`（表 `ai_permission_settings`）：`user_id` 主键（FK users.id，ondelete CASCADE）、`mode`（字符串，`readonly|confirm|manage`，默认 `readonly`）、`updated_at`。
- `AiPendingAction`（表 `ai_pending_actions`）：`id` 自增、`user_id`（FK+索引）、`tool`（str 120）、`args_json`（JSON/Text）、`summary`（str 300，人话摘要，例如「把「第 3 章」标记为已学完」）、`status`（`pending|approved|rejected|expired`，默认 `pending`）、`created_at`、`decided_at`（可空）、`result_json`（可空 Text）、`error_message`（可空 Text）。
- `AiActionLog`（表 `ai_action_log`）：`id`、`user_id`+索引、`tool`、`args_digest`（sha256 前 32 位够用）、`before_json`/`after_json`（可空）、`approved`（bool）、`created_at`。
- 在 `backend/app/models/__init__.py` 里按现有风格导出（如果该文件集中 import 的话）。
- 迁移：`backend/alembic/versions/20261217_102_ai_permissions.py`，`down_revision = '20261216_101'`（**先确认 101 文件的 revision id 实际字符串再用**），`upgrade` 建三表 + 索引，`downgrade` 反向删除。

### 2) 服务 `backend/app/services/ai_permission.py`（新建）
- `MODE_READONLY/MODE_CONFIRM/MODE_MANAGE` 常量 + `MODES` 元组。
- `async def resolve_mode(db, user_id) -> str`：无记录返回 `readonly`；非法值回落 `readonly`。
- `async def set_mode(db, user_id, mode) -> str`：校验 mode，upsert。
- `def tool_is_write(spec) -> bool`：`spec.risk_level != 'read_only'` 或 `spec.kind != 'read'`。**注意**：`kind == 'memory_direct'` 视为写；`write_draft` 类工具本身不写主数据，仍算写（要门禁）。
- `def summarize_action(name, args, spec) -> str`：优先用 `spec.label`，拼上关键参数（截断到 300 字），中文。
- `async def gate_tool_call(db, user_id, spec, name, args, executor)`：
  - `readonly` → 抛 `AiWriteForbidden`（自定义异常，供上层转 403 文案：`当前是只读模式，AI 不能修改你的数据。到「设置 → AI 权限」切换为“需确认”或“可管理”后再试。`）
  - `confirm` → 插入 pending 行并 `commit`，返回 `{"status": "pending_confirmation", "pending_action_id": id, "summary": summary}`
  - `manage` → 记 `before_json=None`（先不深挖），执行 `executor()`，成功/失败都写 `ai_action_log`（`approved=True`），返回执行结果
- `async def approve_action(db, user_id, action_id, executor_resolver)`：校验归属 + `status == 'pending'`（否则 409/404 语义交给路由），执行后写 `status='approved'`、`result_json`、`decided_at`、审计日志。
- `async def reject_action(db, user_id, action_id)`：`status='rejected'` + `decided_at` + 审计（`approved=False`）。
- 并发安全：approve 用条件更新（`UPDATE ... WHERE id=? AND status='pending'`）抢占，抢不到返回「已被处理」。

### 3) 门禁接线 `backend/app/services/chat_tool_dispatch.py`
- 在 `dispatch_coach_tool` 里，取到 spec 后、真正执行前插入门禁：
  - 读工具（`kind == 'read'`）**完全不受影响**，保持现有行为与性能。
  - 写工具走 `ai_permission.gate_tool_call(...)`，把现有执行体包成 `executor`。
  - 注意 `record_practice_result`（`practice_direct`）也算写，别再默认放行。
- 任何失败都要保持原来异常语义（不要吞异常）。

### 4) 路由 `backend/app/routers/ai_permissions.py`（新建）+ `app/main.py` 注册
- `GET /api/ai/permissions` → `{"mode": "...", "updated_at": "..."}`
- `PUT /api/ai/permissions`，body `{"mode": "readonly|confirm|manage"}` → 同上；非法 422。
- `GET /api/ai/actions?status=pending&limit=20` → 列表（只返回当前 user 的）
- `POST /api/ai/actions/{id}/approve` → `{"status":"approved","result":...}`；不存在/非本人 404；非 pending 409。
- `POST /api/ai/actions/{id}/reject` → `{"status":"rejected"}`
- 鉴权用现有 `Depends(get_current_user)`；所有查询强制带 `user_id`。

### 5) 测试 `backend/tests/test_ai_permission_gate.py`（新建）
照现有测试风格（看 `tests/test_coach_tool_loop_s2.py`、`tests/test_ai_tool_router_errors.py` 的 fixture 用法），至少覆盖：
1. 默认模式是 `readonly`。
2. `readonly` 下写工具被拒（抛 `AiWriteForbidden`，且**没有**新行进 `ai_pending_actions`）。
3. `readonly` 下读工具照常返回数据。
4. `confirm` 下写工具返回 `pending_confirmation` + 落一行 `status=pending`，且**没有执行**（用假 executor 记录调用次数 = 0）。
5. `confirm` 下 `approve_action` → executor 被调用一次、行变 `approved`、`result_json` 有值；重复 approve → 第二次被拒（409 语义）。
6. `reject_action` → `rejected`，executor 未调用。
7. `manage` 下执行直接发生 + `ai_action_log` 有 1 行（`approved=True`）。
8. 跨用户：A 的 pending action 被 B approve → 404 且未执行。
9. `set_mode` 非法值 → 422/ValueError（按你选的层，测到即可）。

## 交付与自检（必须真的跑）
1. `cd /root/Maieutor/backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_ai_permission_gate.py`
2. 回归：`... tests/test_coach_tool_loop_s2.py tests/test_ai_tool_router_errors.py tests/test_tool_call_parsing_and_loop_recovery.py`
3. 迁移单头自检：`cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -c "from alembic.config import Config; from alembic.script import ScriptDirectory; c=Config('alembic.ini'); s=ScriptDirectory.from_config(c); print(list(s.get_heads()))"` → 只有一个 head，且是你的新 revision。
4. `git status --porcelain` 贴出来，确认只改了预期文件、没有动版本号。

## 最终回复格式（中文，简短）
- 改了哪些文件（路径 + 一句话作用）
- 三段测试的真实输出行（passed 数 + 耗时）
- 迁移 head 输出
- 有没有妥协/未做项（老实写）
