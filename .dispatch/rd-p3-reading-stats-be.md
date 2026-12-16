# 任务 RD-P3：阅读统计（后端切片，含新表与迁移）

仓库：`/root/Maieutor`。你**只改后端**（`backend/`），不碰 `frontend/`、不碰 `issues.md`、不碰其他 `.dispatch/*`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止 `docker` 命令；禁止读 `.env*`、密钥文件。
- 只改下面「允许改的文件」，其余一律不动。不新增第三方依赖。
- 注释用中文，风格跟 `backend/app/services/reading_state_service.py`、`backend/app/routers/learner_profiles.py` 一致。
- 服务层只用 `await db.flush()`，**不要 `db.commit()`**（提交由 `get_db` 依赖收尾；有 commit 就必须登记事务所有权，没必要碰）。

## 允许改的文件
- 新增 `backend/app/models/reading_session.py`
- 新增 `backend/alembic/versions/20261225_112_reading_sessions.py`（`revision = "20261225_112_reading_sessions"`，`down_revision = "20261224_111_agora"`；参考同目录 `20261224_111_agora.py` 的方言默认值写法，SQLite/PostgreSQL 都要能升级）
- 新增 `backend/app/services/reading_stats_service.py`
- 新增 `backend/app/routers/reading_stats.py`
- `backend/app/main.py`（只加一行 `include_router`，照附近已有路由的写法，prefix `/api/reading`）
- 新增 `backend/tests/test_reading_stats.py`

## 要做的 3 件事

### 1. 模型 `ReadingSession`（表 `reading_sessions`）
字段（类型、可空、注释都写清，风格参考 `app/models/reading_state.py`）：
- `id`: Integer 主键自增
- `user_id`: Integer, FK `users.id` ondelete CASCADE, nullable=False, `index=True`
- `material_id`: Integer, FK `materials.id` ondelete CASCADE, nullable=False, `index=True`
- `mode`: String(16), nullable=False, server_default `"text"`（text/pdf/epub）
- `started_at`: DateTime nullable=False（UTC，无时区，与 `material_reading_progress.updated_at` 同风格），comment「会话开始（UTC）」
- `ended_at`: DateTime nullable=False（最近一次心跳 UTC）
- `duration_seconds`: Integer nullable=False default 0
- `__table_args__` 加 `Index("ix_reading_sessions_user_started", "user_id", "started_at")`
- 迁移里的索引名必须与模型 `index=True`/显式 `Index` 生成的完全一致（`ix_reading_sessions_user_id`、`ix_reading_sessions_material_id`、`ix_reading_sessions_user_started`），否则 schema 漂移测试会挂。

### 2. 服务 `reading_stats_service.py`
- `async def record_heartbeat(db, *, user_id, material_id, seconds, mode="text") -> ReadingSession`
  - 取 `now = utc_now_db()`（`app.utils.utc`；如需 tz 处理用 `to_db_utc`/`to_utc`，看清返回是否 naive）。
  - 查该用户该 material 最近一条 `ended_at` 的会话：若 `now - ended_at <= 120 秒`（间隔 ≤120s 视为同一段），则 `duration_seconds += seconds`、`ended_at = now`；否则新建一行 `started_at = ended_at = now`, `duration_seconds = seconds`。
  - 只 `flush()`。
- `async def get_reading_stats(db, *, user_id, days=30) -> dict`
  - 用 `resolve_analysis_time_zone(db, user_id)`（`app.services.behavior_evidence_service`）拿 `zone_name`，`ZoneInfo(zone_name)`；`now = to_utc(utc_now_db())`。
  - 日归属：按会话 `started_at` 换算到用户时区后的本地日期（在 docstring 写明这个口径，跨午夜按开始日算）。
  - 窗口：`days` 个本地自然日，含今天；返回结构（字段语义不许改）：
    ```json
    {
      "days": 30,
      "time_zone": "Asia/Shanghai",
      "today_seconds": 0,
      "window_seconds": 0,
      "streak_days": 0,
      "peak_hour": null,
      "hourly": [0, "...共24项按本地 0..23 点"],
      "daily": [{"date": "YYYY-MM-DD", "seconds": 0, "..."}]
    }
    ```
    - `daily`：窗口内每个本地日期升序，**零也补上**，长度恰为 `days`。
    - `hourly`：窗口内按会话开始时刻的本地小时累加秒数，长度 24。
    - `peak_hour`：`hourly` 最大值所在小时；全 0 返回 `null`（并列取最早小时）。
    - `streak_days`：从今天起往前连续有记录（seconds>0）的天数；今天还没读但昨天有，则从昨天起算继续（宽限一天）；都没有则 0。
    - `today_seconds` / `window_seconds` 为整数秒。
- 允许为聚合写辅助纯函数，便于测。

### 3. 路由 `reading_stats.py`（`router = APIRouter(prefix="/api/reading", tags=["阅读统计"])`）
- `POST /api/reading/heartbeat`，body（Pydantic）：`material_id: int`，`seconds: int = Field(..., ge=1, le=180)`，`mode: str | None = Field(None, max_length=16)`。鉴权 `current_user: User = Depends(get_current_user)`；准入照 `backend/app/routers/materials.py` 的 `put_material_progress`：`await get_owned_row(db, Material, material_id, user_id, not_found_detail="资料不存在")`（import 路径看 materials.py 顶部）。返回 `201` 还是 `200` 用 `200`，JSON `{"material_id":..., "duration_seconds":..., "started_at":..., "ended_at":...}`（ISO 字符串）。
- `GET /api/reading/stats?days=30`（`days: int = Query(30, ge=1, le=90)`），返回 `get_reading_stats` 的 dict，加 `response_model` 用 Pydantic 模型（`hourly` 固定 24 项）。
- 未登录走 `get_current_user` 自然 401；别人的 material 404（`get_owned_row` 已处理）。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/Maieutor/backend && /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_reading_stats.py tests/test_reader_state.py tests/test_transaction_ownership_architecture.py tests/test_sqlite_alembic_runtime.py
```
- 新测试必须覆盖：心跳新建/≤120s 续接累加/换 material 新建；`seconds=0` 或 `181` 返回 422；stats 的 `today_seconds`、`daily` 长度、`streak_days`（含今天无记录昨天的宽限）、`peak_hour`、`hourly`、时区日界（用固定 `started_at` 在 UTC 16:30 之类跨 CST 日期构造）；未登录 401；别人的 material 404。
- 测试夹具照 `tests/test_reader_state.py` 里已有的 app/client 建法与造 Material 的方法。

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 测试真实输出（通过数 / 错误数 / 耗时）
3. 未完成 / 有疑虑的地方（没有就写「无」）
