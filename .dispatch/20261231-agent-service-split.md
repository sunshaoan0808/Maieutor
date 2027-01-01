# 派单：agent_service.py 切片 1 — 拆出无状态助手簇（纯搬移，零行为变更）

工作目录：`/root/dispatch/wt-20261231-agent-split`（git worktree，分支 `dispatch/agent-service-split`，基线 `6c97713`）。
目标：`backend/app/services/agent_service.py` 有 2785 行、72 个 def/async def；把它拆薄一刀：先把**只做纯计算、不碰 DB/网络/commit 的模块级辅助函数簇**（如文本解析、上下文/决策辅助、归一化等）整体搬到新模块 `backend/app/services/agent_service_helpers.py`，`agent_service.py` 通过 import 继续暴露同名符号。

## 硬规矩
- 只许改/新增：`backend/app/services/agent_service_helpers.py`（新增）、`backend/app/services/agent_service.py`、可选新增 `backend/tests/test_agent_service_split.py`。
- 禁止改其它任何文件、禁止 `git` 命令、禁止 `docker` 命令、禁止装依赖、禁止 `git checkout/reset/stash`。
- 纯搬移：函数体一字不改（只允许为 import 补依赖），不重命名、不重构逻辑、不改默认值/约束。
- 新模块不得 `from app.services.agent_service import ...`（避免循环导入）。
- 不要搬 `@router` 端点、不要搬任何 `async def` 里含 `db.`/`commit`/`await db` 的、不要搬测试里被 monkeypatch 的名字（先 `grep -rn "agent_service\." backend/tests | head -40` 看 patch 目标，凡被 `patch('app.services.agent_service.X')` 的直接留在原文件）。
- 至少要搬走 400 行且 `agent_service.py` 减少 ≥350 行；如果纯函数簇不够 400 行，可把「被 async 函数局部 import 的纯工具」也算，但不要动语义敏感的事务归属（`db.commit()` 相关）。

## 兼容要求
- `agent_service.py` 内原有调用点保持原名字；外部 `from app.services.agent_service import X` 仍可用（`from app.services.agent_service_helpers import (...)` 重导出）。
- 原 `from app.services.agent_service import ...` 的所有 app 内调用方（先 grep）不需要改动。

## 自验（必须真实执行并把尾部汇总贴进报告）
```bash
cd /root/dispatch/wt-20261231-agent-split/backend
/root/.venvs/maieutor-m1/bin/python -m compileall -q app/services/agent_service.py app/services/agent_service_helpers.py
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_agent_kernel.py tests/test_agent_resume_v2.py tests/test_agent_write_flow.py tests/test_agent_execution_stage_e.py tests/test_agent_short_memory_service.py tests/test_agent_event_journal_v2.py tests/test_agent_long_memory_service.py tests/test_agent_memory_learning_service.py tests/test_agent_reason_behavior.py tests/test_agent_action_preview.py
```
如上述套件有慢测试超时，改为先跑 compileall + 至少 5 个文件，并在报告里写明跑了哪些、哪些没跑完（不许写"应该通过"）。
pytest 必须在 `backend/` 目录下跑，必须用 `/root/.venvs/maieutor-m1/bin/python`。

## 报告格式（最后输出）
1. `wc -l` 前后对比（agent_service.py / agent_service_helpers.py），列出搬走的函数名清单
2. `git -C /root/dispatch/wt-20261231-agent-split status --porcelain` 原文
3. compileall + pytest 退出码与 passed/failed/error 汇总
4. 你确认「没搬」的被 patch 名字（防回归）与其它保留项
