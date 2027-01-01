# 任务：后台静默 LLM 调用的超时/重试加固（后端）

仓库：`/root/dispatch/wt-20261222-s5b-silent-timeouts`（Maieutor：Python FastAPI 后端）。你**只改后端**，不碰 `frontend/`。

## 铁律
- 禁止 `git commit / push / reset / checkout / stash / rebase`；禁止任何 `docker` 命令；禁止读取 `.env`、`.env.bak*` 或任何密钥文件。
- 只改「允许改的文件」，其余一律不动（包括 `issues.md`）。
- 不新增第三方依赖；注释用中文；不得改变提示词要求与输出 JSON 契约。
- Python 用 `/root/.venvs/maieutor-m1/bin/python`。

## 已核实的代码事实
- 生产 24h 日志出现 `Concept structure LLM enrichment skipped: TimeoutError` 与 `Semantic memory compaction LLM pass skipped: TimeoutError`：后台静默学习增强被硬超时打断后直接返回 `{}` / `[]`，无用户提示，能力静默退化。
- `backend/app/services/cross_domain_transfer_service.py`：
  - `_LLM_EXTRACT_TIMEOUT_SECONDS = 18.0`（概念结构增强 `_fetch_llm_concept_enrichments`）
  - `_LLM_BRIDGE_TIMEOUT_SECONDS = 15.0`（跨域桥接）
  - 两处都用 `_call_provider_chat(..., timeout=...) → call_silent_chat(...)`，`except Exception` 仅打一行 warning 后返回空。
- `backend/app/services/memory_compaction_service.py`：
  - `_LLM_COMPACTION_TIMEOUT_SECONDS = 24.0`，语义整理走 `call_silent_chat(..., reasoning_max_tokens=2400, timeout=constants)`；`except Exception` 打 warning 后返回 `[]`。
- 两个提示词都要求模型输出结构化 JSON、且推理模型 token 预算 2400，18s/24s 在慢推理上过紧。

## 允许改的文件
- `backend/app/services/silent_ai_policy.py`（可加通用超时重试辅助函数，保持向后兼容）
- `backend/app/services/cross_domain_transfer_service.py`
- `backend/app/services/memory_compaction_service.py`
- 新增 `backend/tests/test_silent_ai_resilience.py`（或同目录合理的测试文件）

## 要做的
1. **放宽后台静默调用的硬超时**（只针对这些后台增强，不要动前台聊天默认）：
   - 概念结构增强 `18s → 45s`；跨域桥接 `15s → 30s`（或 45s，取你认为合理的值）；语义记忆整理 `24s → 60s`。
   - 保持常量命名，方便测试 monkeypatch。
2. **仅对超时做一次有界重试**：
   - 新增一个小而通用的辅助（例如 `call_silent_chat_with_retry`，放在 `silent_ai_policy.py`），默认最多 2 次尝试（1 次重试），只在 `TimeoutError` / `asyncio.TimeoutError` 时重试一次，短暂等待（≤1s）后重试；其他异常不重试。
   - 每次失败打 warning，包含 stage 名称、第几次尝试、timeout 值、耗时（如 `elapsed=45.0s`）；不要打印 prompt / API key / provider 密钥等敏感内容。
   - 重试耗尽后仍保持原行为：概念增强返回 `{}`，压缩返回 `[]`，抛出异常不得打断请求/事务流程。
   - 确认 timeout 后 provider 的 `max_output_tokens` 已恢复（`call_silent_chat` 已有 finally，不要破坏）。
3. **不要**改输出解析逻辑、提示词、候选筛选规则、后台触发时机；不新增后台任务。
4. **测试**（不依赖真实网络，用 fake async provider）：
   - 第一次 `chat` 抛 `asyncio.TimeoutError`，第二次返回合法 JSON → 断言总调用 2 次且成功拿到结果（最好两条业务路径各覆盖一次：概念增强 + 压缩）。
   - 连续超时 → 断言共 2 次尝试后吞掉异常、返回 `{}` / `[]`，且有一次 warning（caplog）。
   - 非超时异常（如 RuntimeError）→ 断言只尝试 1 次，不重试。
   - 若修改了 `silent_ai_policy` 辅助函数，补一条直接单测。
   - 不修改现有测试期望；如现有测试因常量/调用方式变化需改，在报告里说明理由。

## 交付前必须自己跑（把真实输出贴进报告）
```bash
cd /root/dispatch/wt-20261222-s5b-silent-timeouts/backend && timeout 180 /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_silent_ai_resilience.py 2>&1 | tail -20
cd /root/dispatch/wt-20261222-s5b-silent-timeouts/backend && timeout 300 /root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_proactive_metacognition_compaction_transfer.py tests/test_silent_pipeline_hardening.py 2>&1 | tail -20
```
（若这些现有测试因你改的常量/调用方式需要调整，只在确属你的改动导致时做最小更新，并在报告说明；不要为了过测删除断言。）

## 报告格式（最后一条消息）
1. 改动文件清单（每个文件做了什么）
2. 测试真实输出（通过数 / 错误数 / 耗时）
3. 未完成 / 有疑虑的地方（没有就写「无」）
