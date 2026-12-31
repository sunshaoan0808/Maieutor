# 任务：M29 端侧登录交接 + 学习数据单包导出（后端切片）

仓库：`/root/Maieutor`（FastAPI + SQLAlchemy async + Alembic + PostgreSQL，测试跑 SQLite）。
你**只改后端**，不碰 `frontend/`、不碰 `/root/maieutor-thin`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker` 命令；禁止读 `.env`、`.env.bak*`、任何密钥文件。
- 只改下面「允许的文件」，其余一律不动（包括 `issues.md`、`CHANGELOG.md`、版本号文件）。
- 不新增第三方依赖。注释用中文，风格跟现有代码一致。
- 前端与壳由另外的 agent 并行实现，**严格按本文件契约**，不要改前端、不要等他们。

## 允许改的文件
- `backend/app/models/auth_desktop_code.py`（新增）
- `backend/app/models/__init__.py`（只加一行 import + `__all__` 成员）
- `backend/app/schemas/auth.py`（若不存在则在 `backend/app/schemas/` 里找登录相关 schema 文件改）
- `backend/app/routers/auth.py`
- `backend/app/routers/account.py`
- `backend/app/services/account_export_service.py`（找不到就用实际承载导出逻辑的 service 文件）
- `backend/alembic/versions/20261216_101_desktop_login.py`（新增）
- `backend/tests/test_desktop_login.py`（新增）
- `backend/tests/test_account_export_study_vault.py`（新增）

## 事实（已核实，别猜）
- `backend/app/auth.py`：`create_access_token(subject...)` 已存在（约 40–57 行），`is_secure_cookie_environment()` 已存在。
- `backend/app/routers/auth.py`：`_set_auth_cookie(response: Response, token: str)` 在约 126 行，登录 cookie 名 `mnemox_access_token`；`get_current_user` 从 `app.auth` 导入。
- 迁移链当前单头：`20261215_100`（`backend/alembic/versions/20261215_100_reading_mode.py`）。新迁移 `revision="20261216_101"`、`down_revision="20261215_100"`。
- `backend/app/routers/account.py`：`POST /export`(202)、`GET /export`、`GET /export/{export_id}/download`。
- 测试解释器：`/root/.venvs/maieutor-m1/bin/python`；跑测试必须 `env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL`（`conftest.py` 已禁用 dotenv）。

## 要做的 2 件事

### 1. 端侧登录交接：一次性码
新表 `auth_desktop_codes`：
- `id` 主键；`user_id` FK→`users.id`（ondelete CASCADE）；`code_hash` String(64) 唯一（sha256 hex）；`device_id` String(64) 可空；`expires_at` DateTime(timezone=True)；`consumed_at` 可空；`created_at` 默认 now。

端点（挂在现有 auth router 上，路径前缀 `/auth`）：
- `POST /api/auth/desktop/code`（需要 `Depends(get_current_user)`）
  - 请求体 `{"device_id": str|null}`（可选，最长 64）
  - 行为：生成 32 字节 `secrets.token_urlsafe(32)` 明文码（只返回一次），库里只存 sha256；TTL **60 秒**；同一 `user_id + device_id` 下未消费的旧码作废（`consumed_at` 置 now 或删除，选简单一种）。
  - 返回 `{"code": "<明文码>", "expires_in": 60, "deep_link": "maieutor-thin://signin?code=<明文码>"}`，`response_model` 显式声明。
- `POST /api/auth/desktop/exchange`（公开，无登录态）
  - 请求体 `{"code": str, "device_id": str|null}`
  - 校验：存在、`consumed_at is None`、`expires_at > now`、device 匹配（两边都非空且不等 → 拒绝）
  - 通过后 `consumed_at = now()`（**单次消费**，并发下用 `UPDATE ... WHERE consumed_at IS NULL` 影响行数判断），返回与 `/auth/login` 相同的 `TokenResponse`，并调用 `_set_auth_cookie(response, token)` 写 cookie。
  - 任何失败：`401`，`detail="登录码无效或已过期"`。
- 复用 `create_access_token`，不得新造 JWT 逻辑。

### 2. 学习数据单包导出：`kind=study_vault`
- `POST /api/account/export` 新增可选 body `{"kind": "account"|"study_vault"}`，缺省 `account`（保持向后兼容，老调用不变）。
- `kind=study_vault` 时导出包（zip）包含这些 JSON，按 user 过滤：`materials`（含 `content` 截断到 200k 字符/条，字段加 `content_truncated: true` 标记）、`material_highlights`、`notes`、`wrong_questions`、`plans`（若表名不同按实际）、`material_reading_progress`，外加 `manifest.json`：`{"kind":"study_vault","version":1,"generated_at":ISO8601,"counts":{...}}`。
- 上限：单包总条目 ≤ 20000 行/表，超出截断并在 manifest `truncated` 里列明；导出文件名带 `study-vault-<YYYYMMDD-HHmm>`。
- 异步任务机制沿用现有 `account_export` 表与轮询接口，不新建任务框架。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/Maieutor/backend && env -u DB_PASSWORD -u SECRET_KEY -u DATABASE_URL /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_desktop_login.py tests/test_account_export_study_vault.py tests/test_schema_migration.py tests/test_sqlite_alembic_runtime.py
```
新测试必须覆盖：
1. 登录态下拿码 200 且带 `code`；无登录态 401；
2. 同码第二次 exchange → 401；过期（把 `expires_at` 改到过去）→ 401；device_id 不匹配 → 401；
3. exchange 成功后返回 access token 且响应带 `Set-Cookie: mnemox_access_token=...`；
4. `study_vault` 导出 zip 里 `manifest.json` 的 `kind=="study_vault"`、计数与实际行数一致、只含当前 user 的数据（造 2 个 user 验证隔离）。

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 测试真实输出（passed/failed/耗时）
3. 未完成 / 有疑虑的地方（没有就写「无」）
