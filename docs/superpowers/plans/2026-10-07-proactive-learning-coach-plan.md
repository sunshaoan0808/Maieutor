# Mnemox 主动学习教练 V1：实施计划

> 日期：2026-10-07
> 上游需求：[主动学习教练：认知主动性 V1](../specs/2026-10-07-proactive-learning-coach.md)
> 实施原则：优先复用现有 AgentRuntime、Coach、LearningRecommendation、Notification 和反馈闭环；本轮不新增表，不新增 LLM 调用，不改变掌握度算法。

## 1. 当前基线

仓库已经具备本功能的大部分地基：

- `agent_runtime_worker.py`：opt-in、持久调度、免打扰、超时、重试、`SKIP LOCKED`；
- `coach_runtime_service.py`：现有“复习积压”单场景后台周期；
- `coach_policy_engine.py`：用户偏好、每日上限、冷却、近期负反馈和打扰反馈；
- `learning_recommendation_service.py`：基于遗忘风险、目标、先修、错误、紧迫和疲劳的可解释候选；
- `CoachNudge` / `CoachActionAttempt` / `CoachSkillStats`：展示→开始→领域事件或显式确认→反馈闭环；
- `notification_service.py` + NotificationBell：nudge 自动进入通知中心；
- `/review`、`/mastery`：已有行动落点。

因此本轮不是“新建 Proactive Engine”，而是把已经存在的单场景 Runtime 扩成认知主动性纵向切片。

## 2. 实现范围

### P1：认知候选选择器

在 Coach runtime 中调用 `list_learning_recommendations(limit=20)`：

- 允许主动类型：`review_due`、`prerequisite_gap`、`targeted_practice`、`retrieval_practice`；
- 排除 `continue_goal`；
- 最低主动分数：`0.30`；
- 只保留最高分候选；
- 候选不存在时保留现有“复习积压”兜底。

为什么先用 0.30：现有推荐规则中，单纯一个弱信号通常达不到 0.30；真正到期复习会获得 urgency，明显前置阻塞会获得 prerequisite_blockage，多次错误或目标相关会叠加分数。该值是工程初始阈值，不声称已经被真人效果验证。

### P2：新 Coach 事件与 Skill

新增事件：`learning.priority_detected`。

事件 payload 只保存可解释、受控字段：

- task_type / concept_id / concept_name；
- score / score_components；
- reason / suggested_action；
- mastery_estimate / confidence / forgetting_risk；
- goal 与 blocked concept 的最小引用；
- evidence_ids / review_schedule_id；
- recommendation model version。

新增 Skill：`learning_priority`。

根据 task_type 生成：

- 到期复习：标题“该复习 X 了”，CTA `/review`；
- 前置缺口：标题“先补 X”，CTA 对应概念详情；
- 重复错误：标题“修正 X 的易错点”，CTA 概念详情；
- 低置信度：标题“验证 X 是否真的掌握”，CTA 概念详情。

所有正文直接来自已有确定性推荐 reason/action，不额外调用 LLM。

归因闭环已经补齐：`review_due` 继续由真实 `review.*` 事件关闭 attempt；前置缺口、重复错误和低置信度验证进入概念页结构化练习，实际作答 + 三档自评写成 0.60 可靠度的 `practice.explanation` / `practice.application` / `practice.recall` 证据，并携带 `coach_action_attempt_id` 自动关闭匹配 attempt。后端同时校验 task_type、concept_id 和事件类型，避免跨概念误归因。

### P3：AgentRuntime 从单场景升级为学习主动扫描

新增 `run_proactive_learning_cycle`，后台 worker 改为调用它。

AgentJob 元数据从旧的：

- task=`review_debt_rescue`
- scenario=`review_debt_rescue_v1`

升级为：

- task=`proactive_learning`
- scenario=`proactive_learning_v1`

job.result 额外记录：

- candidate_type；
- concept_id；
- candidate_score；
- 最终 skill_id / nudge_id；
- automatic_write=false。

现有 `run_proactive_review_debt_cycle` 保留，作为兼容入口和无概念推荐时的兜底。

### P4：幂等与打扰治理

- 新事件使用按“本地日 + task_type + concept + blocked concept”组成的 dedupe key；
- `evaluate_coach_event` 增加“一个 CoachEvent 最多一条 nudge”的幂等保护；
- 新 Skill 默认走 `agent_panel`；
- score < 0.55 默认普通优先级；达到非常高分时才允许 warning/high；
- 后续仍由 Coach Policy 决定冷却、每日上限和负反馈抑制。

### P5：前端最小改动

不新增页面。复用：

- NotificationBell；
- Agent/Coach nudge 列表；
- `/review`；
- `/mastery?view=concepts&concept=<id>`。

只补齐 `CoachEventType` 类型声明，确保前端接口契约完整。

## 3. 测试

### 后端重点

1. `learning.priority_detected` 能映射到 `learning_priority`；
2. Skill 对四种 task_type 生成正确标题、CTA 和 explainability；
3. 高价值候选创建 1 条 nudge；
4. `continue_goal` / 低分候选不主动触达；
5. 同一 CoachEvent 重复 evaluate 不重复创建 nudge；
6. worker 使用新 task/scenario，并保留失败重试与 automatic_write=false；
7. 旧 review debt 流继续通过；
8. 用户隔离、冷却、每日上限、too_disruptive 抑制不回归。

### 前端重点

无新交互逻辑时只跑：

- TypeScript typecheck；
- NotificationBell 现有 Coach nudge action 测试；
- 受影响的 Agent/Coach 测试。

## 4. 发布边界

本轮不新增数据库迁移；生产仍需使用当前主分支通知迁移后的 schema。

部署前至少完成：

- 受影响 Coach/learning recommendation 单测；
- 后端核心回归；
- 前端 typecheck + NotificationBell 测试；
- PostgreSQL 路径专项；
- 小范围真实账号开启 proactive 后观察 1～3 天，重点看“有价值但过多”和“该提醒却没提醒”两类样本。

## 5. 后续计划

本轮工程通过后再进入：

1. LearningEvent/资料/MCP 同步后的事件驱动重新评估；
2. Claim 冲突候选；
3. Association 高价值联想候选；
4. 真人数据阈值校准与独立 A/B；
5. 必要时再评估 LLM Judge，而不是先引入模型复杂度。
