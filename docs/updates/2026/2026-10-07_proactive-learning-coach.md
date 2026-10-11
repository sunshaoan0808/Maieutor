# 2026-10-07 主动学习教练 V1 实现记录

## 目标

把现有只覆盖“复习积压”的后台 AgentRuntime，扩展为低打扰的认知主动性：系统不需要用户先提问，也能从已有学习证据中发现真正值得处理的遗忘、前置缺口、重复错误和低置信度问题，并给出一个可执行下一步。

需求与方案分别见：

- `docs/superpowers/specs/2026-10-07-proactive-learning-coach.md`
- `docs/superpowers/plans/2026-10-07-proactive-learning-coach-plan.md`

## 实现

### 1. Candidate：复用学习推荐事实源

没有新建第二套掌握度或风险算法。后台复用 `learning_recommendation_service` 的解释型推荐，只允许：

- `review_due`
- `prerequisite_gap`
- `targeted_practice`
- `retrieval_practice`

初始主动门槛为 `score >= 0.30`，每轮只取最高分；`continue_goal` 即使分高也不主动打扰。该门槛是工程初值，不等于已通过真人长期效果验证。

### 2. Judge：两层治理

第一层由学习推荐分数判断学习价值；第二层继续走 Coach Policy，统一处理：

- 用户是否显式开启主动检查；
- quiet hours；
- 最小触达间隔；
- 每日上限；
- snooze；
- 近期拒绝/延后；
- `too_disruptive` 反馈学习。

`agent_runtime` 来源事件增加了中央 opt-in 防线，避免绕过 worker 直接触发主动通知。

### 3. Action：新增 `learning_priority` Coach Skill

新增事件 `learning.priority_detected` 和 Skill `learning_priority`。

Skill 按候选类型生成确定性标题、理由和行动：

- 到期/高遗忘 → `/review`
- 前置缺口、重复错误、低置信度 → 对应概念详情页

不新增 LLM 调用。创建的 `CoachNudge` 继续复用现有 NotificationBell、ActionAttempt 和反馈归因链路。

归因闭环已在后续补齐：`review_due` 仍由真实 review 领域事件关闭 attempt；前置补弱/针对性练习/无提示回忆现在进入概念页的结构化小练习。用户必须留下实际文字作答，再做“基本没想起来 / 想起一部分 / 能独立讲清”三档自评；系统以 0.60 可靠度记录 `explanation` / `application` / `recall` LearnerEvidence，并把 `coach_action_attempt_id` 写入对应 `practice.*` LearningEvent。只有服务端 action payload 中的 task_type + concept_id 与事件完全匹配时，attempt 才自动完成；错误概念的练习仍作为真实证据保存，但不会误关原 Coach 建议。

### 4. 幂等与低打扰

- 主动候选使用“本地日 + task_type + concept + blocked concept”去重；
- 主动场景的 CoachEvent 去重窗口显式扩大为 24 小时；
- 同一个 CoachEvent 最多创建一条 nudge；
- `score >= 0.55` 才进入高优先级，否则按普通 Agent 面板建议处理；
- 没有高价值概念候选时，保留原“复习积压 >= 6”兜底，兼容尚未链接 Concept 的复习项。

### 5. AgentRuntime

后台任务从：

- `task=review_debt_rescue`
- `scenario=review_debt_rescue_v1`

升级为：

- `task=proactive_learning`
- `scenario=proactive_learning_v1`

原有 opt-in、逐用户持久计划、时区/免打扰、超时、失败退避、`SKIP LOCKED`、审计日志和 `automatic_write=false` 全部保留。

## 验证

已通过：

```text
cd backend && PYTHONPATH=. venv/bin/python -m pytest -q tests/test_coach_kernel.py
31 passed, 4 subtests passed

cd backend && PYTHONPATH=. venv/bin/python -m pytest -q tests/test_learning_recommendations.py
7 passed, 1 warning

cd backend && PYTHONPATH=. venv/bin/python -m pytest -q tests/test_learner_model_api.py
7 passed

cd backend && PYTHONPATH=. venv/bin/python -m pytest -q tests/test_learner_model_service.py
12 passed

cd backend && PYTHONPATH=. venv/bin/python -m pytest -q tests/test_projection_outbox.py
13 passed

cd backend && PYTHONPATH=. venv/bin/python -m pytest -q \
  tests/test_coach_behavior_user_profiles.py \
  tests/test_coach_experiment_service.py \
  tests/test_schema_migration.py
23 passed, 5 subtests passed

cd frontend && npx tsc --noEmit
passed

git diff --check
passed

# 结构化练习闭环补齐后的组合回归
cd backend && PYTHONPATH=. venv/bin/python -m pytest -q \
  tests/test_coach_kernel.py \
  tests/test_learning_recommendations.py \
  tests/test_learner_model_api.py \
  tests/test_learner_model_service.py \
  tests/test_projection_outbox.py
70 passed, 1 warning, 4 subtests passed

cd frontend && npx tsc --noEmit
passed

cd frontend && npm run lint
passed

cd frontend && npm run i18n:audit
i18n audit ok
```

额外验证结果：

- 全量 backend pytest 在当前远程执行窗口运行到约 50% 时达到 240 秒工具超时；超时前输出未出现失败，因此不能把它记录为“全量通过”。
- PostgreSQL 双 worker 专项在当前环境因无候选 PostgreSQL 测试环境而 `1 skipped`；代码断言已更新到 `proactive_learning_v1`，仍需在远程 PostgreSQL 候选环境运行。
- 前端 `npm run build` 的 TypeScript 阶段通过，但随后 Vite/Rolldown 因宿主机线程资源 `Resource temporarily unavailable` panic；单独 `npx tsc --noEmit` 已通过。NotificationBell Vitest 同样在启动 Rolldown 时因宿主资源中止，未形成新的前端功能失败证据。

## 当前边界

本轮没有数据库迁移，没有新页面，没有自动写计划/记忆/掌握度，也没有部署到生产环境。

尚未进入 V1 的方向：

1. LearningEvent / MCP / 资料变化后的事件驱动重新评估；
2. Claim 冲突主动发现；
3. Association 高价值跨知识联想；
4. 真人样本上的门槛校准与独立 A/B；
5. 在确定性规则不足后再评估是否需要 LLM Judge。
