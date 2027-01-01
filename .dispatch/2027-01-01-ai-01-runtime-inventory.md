# AI-01 AI 运行层现状盘点（只读调研）

## 目标
产出一份可直接决定 `AIRuntime` 薄封装设计的盘点，写入 `docs/plans/2027-01-01-ai-runtime-inventory.md`。不改任何业务代码。

## 调研范围（必须逐一核对源码，给文件路径 + 行号/函数名）
1. Provider 客户端创建与调用入口：`backend/app/services` 中 AI provider/LLM 客户端、`chat.py`/`coach*`/章节生成/资料蒸馏/embedding 等调用链路，列明哪些地方直接实例化或发 HTTP 请求。
2. 策略与预算：`ai_budget_service.py`、`agent_budget_service.py`、`silent_ai_policy.py`、`context_policy.py`、`extraction_budget_service.py`、`distillation_policy_service.py`、`memory_io_budget.py`、`ai_issue_service.py`。
3. 路由与失败处理：model/provider 选择、fallback、retry、timeout、429/限流、错误归一化、streaming 取消。
4. 并发与后台任务：`background_runner.py`、各 `*_worker.py`、`asyncio.create_task`、`Semaphore`、进程内限流/滑窗、任务恢复（`agent_job_recovery_service.py`）。
5. 可观测性：现有日志、`ai_issues` 写入点、request_id/trace、token 用量记录。

## 输出文档必须包含
- **调用链路清单**：按业务场景（聊天/教练、章节生成、资料解析蒸馏、embedding/RAG、图片视觉、后台 worker）列入口文件:行 → 经过的策略/预算/限流 → 最终 provider 方法。
- **横切能力矩阵**：路由/fallback、预算预扣结算、限流并发、超时重试、错误归一、日志追踪，逐项标出“有/无/仅某路径有”。
- **重复与耦合热点**：最值得先收口的 5 个点，带代码证据与风险。
- **AIRuntime 薄封装接口草案**：方法签名、职责边界、依赖注入方式、如何灰度一条链路、兼容旧调用。
- **迁移分阶段**：先包装哪一条链路、哪些保持原样、多 worker 前必须迁出哪些进程内状态。
- **测试缺口**：现有测试文件与未覆盖的失败模式。

## 文件白名单（只准新建/修改这些）
- `docs/plans/2027-01-01-ai-runtime-inventory.md`

## 禁止
- 禁止任何 git 命令（add/commit/push/checkout/reset 都不行）
- 禁止改代码、测试、配置、数据库
- 禁止打印或写入 token/API key/连接串
- 禁止修改白名单外的文件

## 验收
- 文档中每个结论带源码路径和行号
- `git status --short` 仅白名单文件变动（只查看）
- 输出实际检索命令/searched symbols 摘要与文档字数

## 输出格式
- 文档路径
- 最重要的 5 个耦合/风险点（带证据路径）
- 建议首个落地链路
- 不确定/未覆盖项（直说）
