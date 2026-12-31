# M5-B 资料解析队列化（MaiEutor · 后端）

你是本仓库的协作工程师。只做下面这一件事，别扩大范围。

## 铁律（违反即任务失败）
- 禁止任何 `git` 写命令（`commit/push/reset/checkout/stash/rebase/add`）
- 禁止任何 `docker` 命令
- 禁止读取或回显 `.env`、`*.env.bak*`、密钥/令牌/连接串
- 只改「允许清单」里的文件；需要改清单外文件就停下来说明
- 不要执行 `alembic upgrade`、不要连生产库跑测试、不要启动服务
- **注意：另一个工程师正在同时改 `backend/app/routers/materials.py`，你绝对不能碰它**

## 现状
`backend/app/services/material_service.py:create_material()` 里，文本提取是**请求内同步**做的：`asyncio.shield(asyncio.to_thread(extract_text_isolated, ...))` 包在 `_get_extract_semaphore()` 里，超时/失败就把 `content_status` 记成 `failed`，用户只能重传。上传大 PDF 时接口要挂很久。

## 目标
把提取改成**后台队列 + 状态机 + 重试**：
- 上传接口立刻返回（`content_status='pending'`，`material.content` 为空）
- 后台 worker 依队列串行/限并发处理：`pending → extracting → extracted | failed`
- 失败记录 `parse_error`（截断 500 字符，不含路径以外的敏感信息）与 `parse_attempts`
- 新接口：`POST /api/materials/parse/{material_id}/retry`（重置为 pending 并入队）、`GET /api/materials/parse/queue`（当前用户的队列概览：pending/extracting/failed 计数 + 最近 10 条）
- 进程重启后不能卡死：启动时把残留 `extracting` 的置回 `pending`

## 允许清单
新增：
- `backend/app/services/parse_queue_service.py`
- `backend/app/routers/material_parse.py`
- `backend/tests/test_parse_queue.py`
- `backend/alembic/versions/20261211_91_material_parse_state.py`（给 `materials` 加 `parse_error Text NULL`、`parse_attempts Integer NOT NULL DEFAULT 0`、`parse_started_at TIMESTAMP NULL`）
修改：
- `backend/app/services/material_service.py`（把 `create_material` 里的同步提取改成入队；**保留** PDF 图注 `attach_pdf_figures` 与 `_apply_pdf_health_report` 的降级 try/except 行为，挪到 worker 里跑）
- `backend/app/main.py`（只加一行 `include_router`，不动其它）
- `backend/app/models/material.py`（加两三个字段映射，跟迁移保持一致）

## 实现要求
- 队列用 `asyncio.Queue` + 单 worker task，在 `main.py` 的 startup 里起、shutdown 里优雅停；**不要引入 celery/rq/redis 等新依赖**
- 并发上限读 `settings.MATERIAL_EXTRACT_CONCURRENCY`，没有该配置就用默认 1
- 幂等：同一 material 已在队列里不重复入队
- 状态变更先 `flush` 再 `commit`，失败要回滚并记 `failed` + `parse_error`
- 日志用 `logger.info/warning`，**不要打印文件内容或密钥**
- 多用户隔离：所有接口按 `user_id` 过滤，越权返回 404

## 自测（必须真跑，把命令与结果贴进报告）
```
cd backend && python -m compileall app/services/parse_queue_service.py app/routers/material_parse.py app/models/material.py app/services/material_service.py app/main.py
cd backend && python -m pytest tests/test_parse_queue.py -q
cd backend && python -m pytest tests/test_materials_api.py -q   # 回归：不能把既有上传测试搞挂
```
测试用仓库既有 fixture（sqlite/内存），不要连生产库。

## 报告格式
1. 改了哪些文件（带 +/- 行数）
2. 三条命令的真实输出结尾
3. 状态机与启动恢复的实现要点（≤10 行）
4. 有没有触碰允许清单之外的文件（应当为「无」）
