# 本机 Agent 派单规范

## 分工（2026-12-15 实测）

| 角色 | 用途 | 入口/模型 |
|---|---|---|
| Hermes（总控） | 拆解、契约、派单、共享文件集成、质量门、真机验收、commit、汇报 | 本会话 |
| pi | 默认实现：有界 UI/API/测试切片 | `pi -p --no-session`，`deepseek-v4.1-flash-free` |
| codex | 难题、跨文件推理、第二意见复核 | `/usr/local/bin/codex exec --sandbox danger-full-access --skip-git-repo-check`，`z-ai/glm-5.3-flash` |
| opencode | pi 拥堵/失败时的备用实现通道 | `opencode run`，`cpa/deepseek-v4.1-flash` |
| goose | 无人值守长流程 / MCP 工具 | `/usr/local/bin/goose run -t ...`，`deepseek-v4.1-flash-free` |
| aider | 单文件小改 | `/usr/local/bin/aider`，`deepseek-v4.1-flash-free`（禁 streaming） |
| openclaw / nanobot | 常驻助理/消息网关，不写代码 | 系统服务 |
| Hermes cron | 周期巡检，异常才报，间隔 >= 30min | 本机 cron |

`aider-grok`（8770）暂不可用，不用。

## 流程

1. **复杂任务先只读勘察**：1–2 路（codex 看架构、pi/opencode 盘现状），结论落文件再决策。
2. **写计划 + 任务包**：本目录 `<batch>-<n>-<name>.md`，按 `_TEMPLATE.md` 写清目标、文件白名单、契约、验收命令、禁止项。
3. **文件隔离并行**：最多 2–3 路，任何两路不能改同一文件；`App.tsx`、`AppShell.tsx`、公共类型、迁移、集成点由总控改。
4. **交叉复核**：实现用 pi/opencode，复核用 codex 或只读 pi；复核只读不改。
5. **超时/崩溃不算失败**：先看 diff + 测试报错（报错就是待办），补完或拆成更小的一单；不要原样重派大任务。
6. **总控独立验收**：`tsc=0`、相关 `eslint=0`、相关 `vitest`、后端 `pytest`（`cd backend && /root/.venvs/maieutor-m1/bin/python -m pytest`）、`vite build`；UI 走真机/CDP 桌面 + 390 手机。
7. **每单一 commit**：`git -c user.name=hermes -c user.email=hermes@local commit -m ...`（沙箱 HOME 无 git 身份）。push / 部署须用户明确批准。

## 守则

- 免费池优先；模型/额度故障自动切通道（pi -> opencode -> codex），不空转。
- 派单与日志中禁止打印 token/key/连接串；读配置先脱敏。
- agent 自述不采信；验收只认总控跑出的证据与数量。
- 不为用而用：小改直接做，固定流程给 goose，调研走浏览器/子代理。
