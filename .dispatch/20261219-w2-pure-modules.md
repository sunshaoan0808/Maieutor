# 任务：W2 纯逻辑模块补齐到启问 fork

你在独立 worktree `/root/dispatch/wt-backfill-w2`（分支 `backfill/w2-pure`，基线 `feat/focus-learning-flow` @ aa320ad）里工作。上游 ref 是 `origin/main`。**禁止** git commit/push/checkout 其他分支、**禁止** docker、**禁止** `.env`、**禁止**改白名单外文件。

## 目标
把上游这些「逻辑自包含、不新增表/不依赖上游教练大改」的后端模块整文件搬进来，并带上对应单测跑绿（或明确列出适配点）。全部用 `git show origin/main:<path> > <path>` 复制，抄完检查 import 与本地模块的符号兼容；如某文件依赖我们没有的符号/字段，优先在**白名单内**做最小适配，实在不行就跳过并在报告说明。

## 必须搬的模块（新增文件）
- `backend/app/services/learning_closure.py`
- `backend/app/services/learning_intent.py`
- `backend/app/services/learning_directives.py`
- `backend/app/services/memory_decision_policy.py`
- `backend/app/services/explicit_coach_action.py`
- `backend/app/services/chat_artifact_scope.py`
- `backend/app/services/card_origin.py`
- `backend/app/services/goal_topics.py`
- `backend/app/services/agent_action_preview.py`
- `backend/app/services/learning_decision_kernel.py`
- `backend/app/services/explanation_scope.py`（上游版本可能引用我们没有的字段，缺啥补啥、最小改动）
- `backend/app/services/prompt_assembler.py`

## 测试（从上游按需复制并适配）
对应上游测试：`backend/tests/test_learning_decision_kernel.py`、`test_learning_directives_d02_d04.py`、`test_explicit_coach_action.py`、`test_explanation_scope.py`、`test_agent_action_preview.py`；能跑绿就保留，依赖上游独有模块/表导致跑不了的用例可删该用例并在报告列出（不要伪造通过）。把它们的文件名核对后再 copy。

## 禁止改
`backend/app/routers/`、`backend/app/models/`、`backend/app/ai/`、`backend/app/main.py`、`frontend/` 全部不动；已有文件一个都别改（新增测试文件如果与现有同名则先看能否合并，必要时跳过并在报告说明）。

## 验证
```bash
cd /root/dispatch/wt-backfill-w2/backend
/root/.venvs/maieutor-m1/bin/python -c "import app.main"
/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider tests/test_learning_decision_kernel.py tests/test_learning_directives_d02_d04.py tests/test_explicit_coach_action.py tests/test_explanation_scope.py tests/test_agent_action_preview.py
```
（如个别测试文件不在/不适合，报告里写清实际跑了哪些文件与结果。）

## 报告
改/新增文件清单（`git diff --stat` + `git status --short`）、每个文件一句话、pytest 实际输出、跳过项原因。
