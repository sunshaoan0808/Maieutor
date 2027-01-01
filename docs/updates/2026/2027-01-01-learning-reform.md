# 启问｜从答错到独立做对 Implementation Plan

> **For Hermes:** Use subagent-driven-development skill to implement this plan task-by-task.

**Goal:** 学员打开今天，能直接解决一个真实薄弱点，隔天换题独立作答，系统能说明凭什么判断学会或仍需练习。

**Architecture:** 沿用现有课程、复习、评估、学习证据与今日主卡。先统一可执行项与归属，再验证教学效果；不另建进度表、推荐引擎或功能中心。

**Tech Stack:** FastAPI、SQLAlchemy、PostgreSQL、React、TypeScript、pytest、Vitest。

---

## 基线与边界

- 2027-01-01，仓库 73c692a，有未提交健康检查改动及审计文件。开工先核对 `git status -sb`、`git diff --stat`，保留现场。执行时先读 `AGENTS.md`；发现可复现问题先记 `issues.md`，复杂变更先补设计，验收后补总账。未获批准不提交、推送、部署或迁移生产数据。
- 上次只读快照：章节尝试 45，能力证据 12（均为 answer），输出评估和结果复测均为 0。统计对象不同，不能相除，不能据此判定丢数。下列风险来自 `docs/plans/2027-01-01-data-semantics-risk-audit.md`，尚须复现。
- 执行顺序：A、B、D 可并行只读取证；A/B 契约稳定后做 C。A–D 过关冻结试点版本，启动 E；F 独立分支推进，不在试点中途换版本。每个代码项先加反例并运行，记录失败原因，最小修复，再跑单测、关联回归、隔离环境实测。若反例已通过，只补覆盖，不重写。逐项审需求和代码质量。

## A · P0 让数字和操作一致（后端）

- [ ] A1 复习：按审计第 1–2 项定位 `review/summary`、`count_due_reviews`、dashboard 和列表。构造到期、撤回、孤儿、重复、未来和不可作答类型，先对比项目 ID 集合再比数字。复用统一过滤和去重，单列不同类型；点开后确能作答，做完各入口同步减少。
- [ ] A2 完课：定位 `complete_lesson` 与 `_progress`。同资料双目标、仅 source_ref、已结束目标、重复与并发提交分别测。仅结算指定用户和目标，归属不明不批量写入；重复完成末课仍显示 100%，无重复奖励或证据。
- [ ] A3 日期：冻结跨日时钟，覆盖上海、UTC 和夏令时地区。今日、复盘、阅读和预算共用用户学习日边界，目标专属日期如需保留须明确标注。到期日期与实际经过小时分开。
- [ ] 扩展 `backend/tests/test_20261227_action_review_consistency.py`，新增 `backend/tests/test_learning_day_contract.py`。交付每个反例修前/修后响应和落库差异。

## B · P0 找到评估与复测为什么没出现（后端＋QA）

- [ ] B1 沿 `backend/app/routers/learning_outcomes.py`、`backend/app/services/outcome_service.py`、`backend/app/services/outcome_attempt_service.py`、`backend/app/services/learner_model_service.py` 画出章节自测、独立输出、补救、复测的触发条件和写入点。区分没进入、按规则跳过、缺题、异常、已完成。禁止把历史答题批量补算成独立掌握。
- [ ] B2 在隔离库用两个账号，从真实界面跑首答通过、未通过后补救再测、无可用变式、使用提示、重复提交。核对用户、目标、任务、评估、题源、复测及概念证据关联，不存在的关联明确标为不适用；验证另一账号不可访问。通过无需补救的路径不强造复测。
- [ ] B3 在隔离测试时钟推进到期日前后，核对今天入口、变式题与原题差异、提交后消失、刷新不重现。无题明确提示和恢复路径；提示后成功不记成无提示成功。扩展 `backend/tests/test_first_party_outcome_loop.py`、`backend/tests/test_phase4_retest_today.py`。交付 `docs/evaluation/qiwen-outcome-trace.md`，逐路径附去标识记录。

## C · P1 让今天只推荐一件事（前端）

- [ ] C1 先测现有 `frontend/src/features/today/TodayPrimaryActionCard.tsx`、`useTodayData.ts`、`TodayPage.tsx` 和 `frontend/src/services/studyEntry.ts`，不再造主卡。无课程给起步；有到期补救复测优先推荐；否则续学、普通复习或开始新课；全部完成可休息。允许暂缓、手选课程，加载失败不能显示全部完成。
- [ ] C2 主卡只讲原因、下一步、一个主按钮。无依据不编用时或薄弱点。示例：上次判断桥连时看过提示，今天换张图再试一次。完成后给出本次表现和下次安排；没有下一次安排时不虚构。
- [ ] C3 扩展同目录 `TodayPrimaryActionCard.test.tsx`、`TodayPage.test.tsx`。桌面和安卓浅色真机各跑首次、续学、到期、完成、失败重试；深色检查对比度。首屏主动作唯一，一次点击到对应任务，返回和重启不跳错章。保存截图、点击路径和请求；模拟视口不能替代真机。

## D · P0 教学质量准入（教学评测）

- [ ] D1 以 `docs/evaluation/2026-12-14-lesson-live-acceptance.md` 为历史种子，新增 `docs/evaluation/qiwen-teaching-cases.md`。六类各 5 例：事实与原文、单选唯一性、误区诊断、提示不泄题、暂停续课、陌生案例迁移。每例先写标准答案、来源页、必答点、禁答点和人工评分规则。
- [ ] D2 隔离环境用实际配置的主力与候选模型跑同题，固定教材、上下文、配置和提示版本。保留首轮、重试、超时、耗时与用量；成本无价格时只报用量。人工复核全部答案，争议题二审；题库本身有错则修订并重跑对应组。
- [ ] D3 建议门槛：每个候选配置首轮至少 27/30 合格，超时计失败；关键事实错、单选多解、无提示测试泄题必须为零。未过不切换默认模型，修完跑原例及同类新例。该门槛只证明样本内表现。

## E · P0 真人试点（课程负责人＋学员）

- [ ] E1 选 SMT 焊接缺陷识别一个单元，先核教材页图、答案与引用。至少一名自愿学员，独立试点账号。预先锁定 10 个评分点、等难平行题和未见案例，首测前不展示答案。记录版本和模型，单人结果只作个案。
- [ ] E2 D0 无提示前测、教学、即时独立测；从本轮教学结束计时，约 48 小时和第 7 天分别用不同题复测，记录实际间隔、额外练习与提示。产品排期按补救日期加策略天数，不等同精确 48 小时；研究测验独立安排，不改生产时钟。每轮先锁定首次回答再给反馈。
- [ ] E3 每次报告无提示首答正确数/有效作答数、有效作答数/计划数、提示后成功、陌生案例得分、耗时和用量。缺测不当答错也不当通过。比较同一学员同一评分点；按错误分题目、讲解、记忆、迁移、操作阻塞。交付 `docs/evaluation/qiwen-smt-pilot.md`。
- [ ] E4 判定：缺关键轮次则补测并标真实间隔；第 7 天不高于前测或迁移未改善，先复盘错例再扩科；起点满分改用更难任务。不把个案增长归因于平台。真人未参与或时间未到，状态只能是待验证。

## F · 工程保障（独立推进）

- [ ] P1 `backend/app/main.py`、`docker-compose.yml`：先验证双 API 实例是否重复执行同一到期任务；若复现，隔离调度职责并加业务幂等。双实例、重启、故障接管测试中每项业务结果仅一次且不漏跑。保留现有 readiness 检查；扩容前必须过关。
- [ ] P2 `backend/app/routers/chat.py`、`backend/app/routers/materials.py` 每次仅抽一个可独测职责，先固定响应、权限、事务及异常行为，不按行数验收。沿用 `docs/upstream-sync-audit.md` 检查上游同步，重点回放完课、复测、PDF 和手机入口。

## 验收命令与退出条件

仅在隔离测试库和项目依赖环境执行；新增测试文件须先创建。下面是计划命令，未运行：

```bash
(cd backend && python3 -m pytest -q tests/test_20261227_action_review_consistency.py tests/test_learning_day_contract.py tests/test_m3_review.py)
(cd backend && python3 -m pytest -q tests/test_chapter_quiz.py tests/test_first_party_outcome_loop.py tests/test_phase4_retest_today.py tests/test_goal_outcomes_v1.py tests/test_learner_model_service.py)
(cd frontend && npx vitest run src/features/today && npm run build)
git diff --check
```

预期：相关测试和构建通过，无新增空白错误；保存命令、版本、失败及跳过清单。测试通过不替代双端验收、模型首轮记录或真人随访。每批独立保留可撤回补丁；失败先停止推广，恢复原入口或原配置，保留原始学习证据。最终按工程可用、教学质量、真人效果分别判定，不合并打分。
