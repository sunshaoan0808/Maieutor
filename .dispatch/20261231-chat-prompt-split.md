# 派单：chat.py 切片 1 — 拆出提示词装配模块（纯搬移，零行为变更）

工作目录：`/root/dispatch/wt-20261231-chat-split`（git worktree，分支 `dispatch/chat-prompt-split`，基线 `6c97713`）。
目标：把 `backend/app/routers/chat.py`（3938 行）里的**提示词装配簇**整体搬到新模块 `backend/app/services/chat_prompt_assembly.py`，`chat.py` 变薄，外部行为/接口/测试零变化。

## 硬规矩
- 只许改/新增：`backend/app/services/chat_prompt_assembly.py`（新增）、`backend/app/routers/chat.py`、可选新增 `backend/tests/test_chat_prompt_assembly_split.py`。
- 禁止改：其它任何文件（包括 `materials.py`、`agent_service.py`、`issues.md`、`pdf_glyph_fix_map.json`、`.env*`）、禁止 `git` 命令、禁止 `docker` 命令、禁止装依赖、禁止 `git checkout/reset/stash`。
- 纯搬移：函数体一字不改（只允许为 import 补必要依赖）；不得重命名、不得重构逻辑、不得改默认值、不得删任何分支。
- 新模块不得 `from app.routers.chat import ...`（避免循环导入）；所需依赖从原来源 import（如 `COACH_SYSTEM_PROMPT` 来自 `app.services.teaching_policy_service`）。

## 要搬走的符号（定义在 chat.py 里）
`_ChatPromptParts`、`_may_interrupt`、`_lesson_turn_policy`、`_controlled_lesson_reply`、`_controlled_diagnostics`、`_infer_turn_teaching_move`、`_compute_system_prompt_token_budget`、`_collect_upstream_session_trims`、`_log_prompt_assembly_diagnostics`、`assemble_chat_prompt_with_budget`、`_assemble_coach_window`、`_finalize_chat_context`、`_lower_chat_context_from_error`、`_stream_chat_with_context_retry`、`_trim_messages_for_context_budget`。
如这些函数依赖以下同区小工具，也一起搬：`_message_text_for_token_budget`、`_estimate_message_tokens`、`_starting_with_user`、`_coach_current_time_line`（只搬实际被引用到的）。
**留在 chat.py**：`_normalize_web_search_mode` 及 `WEB_SEARCH_MODE_*` 常量、`_resolve_materials_and_build_prompt`、`_build_system_prompt_with_rag`、`ChatRequest`、`chat_send`、`chat_send_sync` 及所有路由端点。

## 兼容要求（关键）
`backend/app/routers/chat.py` 里必须继续存在这些名字（测试从 `app.routers.chat` 导入 / monkeypatch）：
- 导入面：`from app.services.chat_prompt_assembly import (...)` 把**所有搬走的符号（含下划线开头的私有名）**重新导出到 chat 模块命名空间。
- chat.py 内部调用点（`_resolve_materials_and_build_prompt`、`chat_send`、`chat_send_sync` 等）继续用原名字调用，不改调用写法。
- `test_g7_chat_feedback.py` 导入 `ChatRequest, _ChatPromptParts, assemble_chat_prompt_with_budget, chat_send, chat_send_sync`；`test_reasoning_effort.py` 导入 `_stream_chat_with_context_retry`——必须仍然 import 成功。

## 自验（必须全部真实执行并把尾部汇总贴进报告）
```bash
cd /root/dispatch/wt-20261231-chat-split/backend
/root/.venvs/maieutor-m1/bin/python -m compileall -q app/routers/chat.py app/services/chat_prompt_assembly.py
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_g7_chat_feedback.py tests/test_reasoning_effort.py tests/test_chat_p0_regressions.py tests/test_chat_stream_persistence.py tests/test_chat_stream_session.py tests/test_prompt_intent_auto_activation.py tests/test_g2_prompt_assembler_chat.py tests/test_explanation_scope.py tests/test_side_threads.py tests/test_chat_skills_stage_c.py tests/test_chat_retrieval_router_integration.py
```
注意：pytest 必须在 `backend/` 目录下跑；必须用 `/root/.venvs/maieutor-m1/bin/python`（系统 python 没有 fastapi）。

## 报告格式（最后输出）
1. `wc -l backend/app/routers/chat.py backend/app/services/chat_prompt_assembly.py` 前后对比数字
2. `git -C /root/dispatch/wt-20261231-chat-split status --porcelain` 原文
3. 上述 compileall + pytest 的退出码与汇总行（passed/failed/error 数量）
4. 搬移时踩到的 import/循环依赖问题与处理（没有就写"无"）
