# 任务：W10 Phase3 结算/章节续接/复习血缘 全链路

你在独立 worktree `/root/dispatch/wt-backfill-w10`（分支 `backfill/w10-settlement`，已包含主仓当前进度快照）工作。上游 ref `origin/main`。**禁止** git commit/push/checkout/reset。

背景：主仓已有上游版领域服务：`session` 之外的 `chapter_continuation_service.py`、`review_lineage_service.py`、`review_equivalence.py`、`metacognitive_synthesis_service.py`、`memory_compaction_service.py`、`project_folder_service.py`、`outcome_*` 等；模型 `ChapterLearningState`、`CoachMetacognitiveInsight`、`MemoryCompactionProposal`、`ChatProjectFolder` 已添加，迁移到 `20261219_119`。现在补齐 Phase3 的会话结算、章节续接、复习血缘的路由/前端/测试闭环。

要做（保持本 fork 本地独有功能，只加不删）：
1. 复制上游 `backend/app/services/session_settlement_service.py`（若主仓没有）；若其依赖的本 fork 旧文件（如 `side_thread_service.py`、`conversation_digest_service.py`、`learning_handoff_service.py`）缺少上游函数，优先从上游补齐缺失函数/分支，**不要整文件覆盖删掉本 fork 已有函数**；整文件替换的前提是先用 `git show origin/main:<path>` 逐函数确认是严格超集（本 fork 有独有函数则不能替换）。
2. 把上游会话结算/章节续接/复习血缘相关路由端点补进现有 router（`conversations.py`、`review.py`、`wrong_questions.py` 等上游有改动的；用 `git diff HEAD origin/main -- <file>` 看 hunk 再合并，不覆盖本地独有端点）。如上游新增 `CoachSettlement`/`AnchorCase` 等模型与表，照上游模型定义追加（保留本地列）并新建迁移 `20261220_120_...` 挂 `down_revision="20261219_119"`（放 `backend/alembic/versions/`，带存在性 guard）。
3. 前端：复制上游 `frontend/src/features/coach/SessionSettlementBar.tsx`、`settlement.module.css`、`Phase3SettlementContinuation.test.tsx`、`SessionSettlementBar.test.tsx`（及它们依赖的 api/hooks/util 文件，按 import 逐级补），在会话页对应的现有组件里挂上结算条（找当前前端会话展示组件；保持浅色主题、按钮自带底色字色）。同样补上游 `frontend/src/features/review/ConceptLineageBar.tsx` 及其在 review 页的挂载（若依赖缺失就补依赖，找不到挂载点就在报告中说明）。
4. 测试：复制上游 `backend/tests/test_phase3_settlement_continuation.py`、`test_chapter_lesson.py`、`test_coach_session_state.py`（若在本快照缺失），`git grep -l 'session_settlement\|review_lineage' origin/main -- backend/tests` 找全部相关测试，挑与上述能力相关的复制进来跑。

验收：
- 后端在 `/root/dispatch/wt-backfill-w10/backend` 用 `/root/.venvs/maieutor-m1/bin/python -m pytest -q -p no:cacheprovider <目标测试>`，贴真实通过/失败数（不要跑全量 tests/）。
- 前端 `npx tsc --noEmit` 0 错误；`npx vitest run <相关前端测试>` 贴结果。
- 结束时报告：文件清单、每个测试的真实结果、剩余缺口。不编造结果。
