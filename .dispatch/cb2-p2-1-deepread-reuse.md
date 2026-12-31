# 任务 CB2-P2-1：精读成品复用（现在每次打开都整本重跑 LLM）

## 现状（已核实，别重复调研）
- `backend/app/routers/deepread.py`：`POST /api/deepread/{material_id}?mode=` **无条件重跑** 整本精读（SSE 流），一次几十次模型调用、几分钟。
- 但成品**已经落库了**：`app/services/deepread_pipeline.py:245 build_note()` 写 `Note(note_type="summary", material_id=…, tags=json.dumps(["deepread", mode, "sections:N", "calls:N", "failed:N"]))`。
- 现在**没有任何读取路径**：DB 里真实存在 3 条 `note_type='summary' and tags like '%deepread%'`（最新 2026-12-10），前端 `features/coach/DeepreadRunButton.tsx` 只会调 `streamDeepread`，不会先查。
- 结论：不是"缺存储"，是**缺复用**。不需要 alembic 迁移（Note 表已有全部字段）。

## 要做的（三件事，别扩大）

### 1. 后端加只读查询：`GET /api/deepread/{material_id}?mode=<mode|空>`
放 `app/routers/deepread.py`，契约：
- 权限：只返回 `note.user_id == 当前用户` 的笔记（共用资料时别人的笔记不可见）。
- 过滤：`material_id=…`、`note_type='summary'`、`tags` 含 `"deepread"`；给了 `mode` 就再按 tags 里的 mode 精确匹配（注意 tags 是 JSON 字符串，用 SQL 粗筛 + Python 精确解析，别用 LIKE 拼 `%mode%` 防止 `concat` 误配 `concat2`）。
- 返回最近一条（`created_at desc, id desc`）：
  `{"note_id": int, "title": str, "content": str, "mode": str, "created_at": iso8601, "calls": int|null, "failed": int|null, "stale": bool}`
  没有成品时返回 `{"note_id": null, "content": null, ...}` 并 `200`（不要 404，前端要据此决定是否提示生成）。
- `stale`：笔记 `updated_at` 早于资料 `materials.updated_at` 时为 true（资料改过，成品可能过时），前端展示「资料已更新，建议重新生成」。

### 2. 前端复用：`features/coach/DeepreadRunButton.tsx`
- 打开面板时先 `GET`（新增 `services/deepreadApi.ts` 的 `fetchDeepreadCache`），命中则直接渲染成品正文（markdown），顶部给两个动作：「重新生成」（走原 SSE 流程，成功后刷新面板为新内容）和「复制」。`stale` 为 true 时在正文上方加一行提示。
- 未命中则保持现有行为（选模式 → 生成），不要新增二次确认弹窗。
- 生成成功后要能让下次 GET 命中，**不要**在前端另做 localStorage 缓存。

### 3. 测试 `backend/tests/test_deepread_cache.py`
- 命中：造一条 note 返回 content、mode、calls。
- 无成品：返回 `note_id=None`。
- 他人笔记不可见（换 user_id 查不到）。
- mode 精确匹配（造 `concat` 与 `concat2` 两条别串）。
- stale：note.updated_at < material.updated_at → true。

## 验收（必须贴真实输出）
1. `pytest tests/test_deepread_cache.py -q` 全绿。
2. 真实数据（**只读例外**：允许 `docker exec maieutor-db-1 psql -U postgres -d study_assistant -tAc "SELECT ..."` 与 `docker exec maieutor-backend-1 python - <<'PY' ... PY` 跑只读脚本，其余 docker 命令禁止、禁止写库、禁止重启容器）：用 DB 里已有的 deepread 笔记（`select id,user_id,material_id,left(title,30),tags from notes where note_type='summary' and tags like '%deepread%'`）验证你的 GET 逻辑命中同一条，贴 `note_id / content 前 80 字 / mode / calls`。
3. 前端 `npm run build` 通过，贴耗时。
4. 面板首次打开**不得**触发 SSE 流（用代码路径说明 + 测试断言：命中缓存时不调用 `streamDeepread`）。

## 环境（先看这条，别到处找 python）
- 后端测试/脚本一律用 venv：`/root/.venvs/maieutor-m1/bin/python -m pytest ...`。系统 `python3` **没有** fastapi/sqlalchemy，用它会一片 ImportError，别浪费轮次。
- 前端：`cd /root/Maieutor/frontend && npm run build`。
- 仓库根 `/root/Maieutor`。

## 约束
- 禁 git、禁 docker 写操作、禁重启容器、禁改 `build_note()` 的落库格式（别动 tags 结构，已完成的历史笔记要能直接读）。
- 不加新依赖，不动 alembic。
- 只碰：`backend/app/routers/deepread.py`、`backend/tests/test_deepread_cache.py`、`frontend/src/services/deepreadApi.ts`、`frontend/src/features/coach/DeepreadRunButton.tsx`（必要时 `frontend/src/features/coach/*.module.css`）。
