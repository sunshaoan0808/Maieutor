# 任务：P1-A 章节生成 runner 重启恢复 + 夜间抽卡预生成启动补跑

工作目录：`/root/Maieutor`（只改 backend 相关代码与测试）。禁止 git commit/push/reset/checkout/stash/rebase，禁止 docker，禁止读取 `.env*` 或任何密钥文件。

## 背景
- `backend/app/services/background_runner.py` 的 `chapter_generation_runner` 是进程内后台执行器；服务重启会丢失正在运行/排队的任务。重启后章节卡/挑战/抽卡尝试若停在 `generating` 状态，只能等 180s lease 过期由用户下次请求触发，体验差。
- `backend/app/services/draw_pregen_worker.py` 夜间预生成需要明确的**启动补跑**策略：重启后既不能漏掉处于预生成时间窗之后的补跑，也不能重复生成当日卡；需要可重复、幂等的启动 catch-up，同时保留现有按 IANA 时区和本地日界线的调度行为。
- 相关：`backend/app/main.py` lifespan 启动/关闭逻辑，`chapter_quiz_service.py`、`chapter_draw_service.py`、`chapter_challenge_service.py` 中 `generating`/lease/runner.submit 的用法，`draw_pregen_worker.py` 中用户/日去重与持久化记录。

## 要做什么
1. 先读代码确认现有 lease/claim/status 字段与提交入口，设计**进程启动恢复**：
   - startup 时扫描被遗弃的 `generating` 章节生成尝试（没有本进程活跃任务），按现有幂等/租约机制安全重新提交。
   - 必须避免与活跃 worker/重复请求竞争：使用现有 lease 或条件更新，不能重复生成覆盖已完成结果，不能跨用户越权；保留失败重试/观测日志。
   - 若代码已有 lease 过期机制，则启动恢复应能立即接管而不是等 180s；如无持久任务表，不要新建重型框架，复用现有表字段与 runner。
2. 明确并实现夜间预生成**启动补跑**：
   - 服务在预生成时间窗之后启动/重启时立即补跑（当日未生成才跑）；在时间窗之前启动仍按原调度等待；若持久记录显示当日已生成则跳过，不重复。
   - 覆盖本地日界线、时区、多实例/幂等边界（至少不要产生重复卡片/重复任务）。
3. 新增/更新后端单测，至少覆盖：重启后恢复一个被遗弃 generating 尝试；已完成尝试不被覆盖；并发/重复启动恢复不重复生成；预生成启动补跑在窗口后触发、已生成不重复、窗口前不触发。测试不得访问真实 LLM 或外网。
4. 运行针对性测试（`/root/.venvs/maieutor-m1/bin/python -m pytest -q ...`），报告改动文件、关键设计、实际测试计数与退出码。若发现必须改大量无关模块，停下并在报告中说明，不要大范围重构。

## 交付
简洁中文报告：改动文件列表、恢复/补跑策略要点、测试命令与真实结果（通过/失败数）。不要声称全量回归已绿，除非实际跑过。
