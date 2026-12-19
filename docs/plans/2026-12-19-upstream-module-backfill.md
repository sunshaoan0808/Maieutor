# 上游缺失模块全量清单（backfill 排期）

- 基线：本地 `feat/focus-learning-flow` @ `aa320ad`（2026-12-19） vs 上游 `origin/main` @ `a7f345c`（2026-12-18）
- 口径：按文件级 set-diff 求上游有、我们没有的文件；不是我们历史上 `git rm` 过（本 fork 为并行基线，merge-base `7f496e2` 就无这些文件）。
- 总计：后端 app **63** 个 py 文件（约 38,031 行）、上游独有 alembic 迁移 **18** 个、前端 src **160** 个文件（landing 截图 75）。
- 判定：很多是上游对同一能力的**并行实现**（如 `chat_delivery`、`prompt_assembler`、`learning_decision_kernel`、`today_primary_action_service`），直接搬运会与我们的实现/路由打架；本清单按「可补充 / 需补依赖 / 不建议搬」标注，分批执行。

## 一、后端 app 缺失文件（63）

标记说明：`可直接搬运` = 无符号级导入缺口；`缺符号(n)` = 依赖我们树里现有模块缺失的名字/字段，需同步补；行数为上游文件行数。

| 文件 | 行数 | 导入缺口 |
|---|---:|---|
| `app/ai/capability_errors.py` | 143 | 无 |
| `app/ai/codecs/gemini.py` | 242 | 1 ['app.ai.tool_compat::Endpoint'] |
| `app/models/anchor_case.py` | 117 | 无 |
| `app/models/coach_session_state.py` | 46 | 3 ['app.services.chat_question_sets::free_practice_prompts', 'app.services.coach_answer_feedback::feedback_matches_verdict', 'app.services.tool_registry::SESSION_STATE_TOOLS'] |
| `app/models/coach_settlement.py` | 51 | 无 |
| `app/models/note_diagnosis.py` | 46 | 无 |
| `app/routers/anchor_cases.py` | 221 | 无 |
| `app/routers/today.py` | 85 | 无 |
| `app/services/agent_action_preview.py` | 129 | 无 |
| `app/services/anchor_case_service.py` | 2097 | 1 ['app.services.learner_model_service::counts_as_ability'] |
| `app/services/card_origin.py` | 41 | 无 |
| `app/services/chapter_continuation_service.py` | 708 | 1 ['app.models.material::ChapterLearningState'] |
| `app/services/chapter_lesson.py` | 571 | 2 ['app.models.material::ChapterLearningState', 'app.services.side_thread_service::_topic_tokens'] |
| `app/services/chapter_mainline.py` | 121 | 2 ['app.models.material::ChapterLearningState', 'app.services.side_thread_service::extract_return_checkpoint'] |
| `app/services/chat_artifact_scope.py` | 35 | 无 |
| `app/services/chat_delivery.py` | 670 | 6 ['app.ai.tool_compat::provider_tools_available', 'app.ai.turn_runtime::request_action_candidate', 'app.services.agent_service::literal_plan_request', 'app.services.agent_service::write_request_kind', 'app.services.pdf_ocr_service::filter_legacy_ocr', 'app.services.search_settings_service::search_settings_for_request'] |
| `app/services/chat_mindmaps.py` | 557 | 3 ['app.services.chapter_mindmap_service::is_non_knowledge_mindmap_label', 'app.services.tool_registry::PresentMindmapArguments', 'app.services.tool_registry::presentation_argument_refinement'] |
| `app/services/chat_replacement.py` | 108 | 2 ['app.services.chat_question_sets::_QSET_SOURCE', 'app.services.chat_question_sets::_QSET_SUBMITTED_EVENT'] |
| `app/services/classroom_interleaving_service.py` | 1168 | 10 ['app.services.adaptive_teaching_service::validated_practice_events', 'app.services.chat_question_sets::QuestionItemBinding', 'app.services.chat_question_sets::QuestionPromptV2', 'app.services.chat_question_sets::_content_revision', 'app.services.chat_question_sets::_owned_question', 'app.services.chat_question_sets::create_submittable_question_set', 'app.services.coach_answer_feedback::COACH_PRACTICE_SOURCES', 'app.services.coach_answer_feedback::build_open_scope_key'] |
| `app/services/classroom_lesson.py` | 115 | 1 ['app.services.study_session_service::evaluate_focus_protection'] |
| `app/services/coach_intervention_service.py` | 314 | 2 ['app.services.learning_friction_service::friction_blocks', 'app.services.study_session_service::evaluate_focus_protection'] |
| `app/services/coach_post_lesson.py` | 466 | 无 |
| `app/services/coach_session_state.py` | 661 | 3 ['app.services.chat_question_sets::free_practice_prompts', 'app.services.coach_answer_feedback::feedback_matches_verdict', 'app.services.tool_registry::SESSION_STATE_TOOLS'] |
| `app/services/coach_tool_review_service.py` | 362 | 无 |
| `app/services/cognitive_evolution_service.py` | 194 | 无 |
| `app/services/cross_domain_transfer_service.py` | 1255 | 1 ['app.models.coach::CoachMetacognitiveInsight'] |
| `app/services/explanation_scope.py` | 73 | 无 |
| `app/services/explicit_coach_action.py` | 176 | 无 |
| `app/services/g7_chat_service.py` | 388 | 3 ['app.services.chat_question_sets::free_practice_prompts', 'app.services.coach_answer_feedback::feedback_matches_verdict', 'app.services.coach_learning_service::build_teaching_feedback_loop_report'] |
| `app/services/g7_evidence_service.py` | 324 | 5 ['app.services.adaptive_teaching_service::validated_practice_events', 'app.services.chat_question_sets::QuestionPromptV2', 'app.services.chat_question_sets::_bank_choice_feedback', 'app.services.chat_question_sets::_content_revision', 'app.services.outcome_question_service::outcome_question_revision'] |
| `app/services/goal_curriculum.py` | 200 | 1 ['app.services.doc_role_service::effective_role'] |
| `app/services/goal_topics.py` | 20 | 无 |
| `app/services/handoff_refinement.py` | 1767 | 14 ['app.schemas.learning_handoff::HandoffNextStep', 'app.services.coach_idle_digest_worker::trigger_idle_digest_wakeup', 'app.services.learning_handoff_service::_active_handoff_goals', 'app.services.learning_handoff_service::_build_heuristic_handoff', 'app.services.learning_handoff_service::_collect_daily_study_evidence', 'app.services.learning_handoff_service::_handoff_conversations', 'app.services.learning_handoff_service::_handoff_material_goal', 'app.services.learning_handoff_service::_synthesize_handoff_with_ai'] |
| `app/services/learning_candidates.py` | 162 | 2 ['app.models.material::ChapterLearningState', 'app.services.chapter_prep_service::resolve_first_lesson_entry'] |
| `app/services/learning_closure.py` | 265 | 无 |
| `app/services/learning_decision_kernel.py` | 2018 | 无 |
| `app/services/learning_directives.py` | 1549 | 无 |
| `app/services/learning_intent.py` | 786 | 无 |
| `app/services/material_workspace_service.py` | 661 | 2 ['app.services.doc_role_service::can_corroborate', 'app.services.doc_role_service::effective_role'] |
| `app/services/memory_compaction_service.py` | 1184 | 1 ['app.models.memory::MemoryCompactionProposal'] |
| `app/services/memory_decision_policy.py` | 210 | 无 |
| `app/services/metacognitive_synthesis_service.py` | 1188 | 2 ['app.models.coach::CoachMetacognitiveInsight', 'app.models.material::ChapterLearningState'] |
| `app/services/mindmap_action.py` | 294 | 2 ['app.services.chapter_mindmap_service::is_non_knowledge_mindmap_label', 'app.services.pdf_ocr_service::filter_legacy_ocr'] |
| `app/services/mindmap_graph_service.py` | 355 | 无 |
| `app/services/note_diagnosis_service.py` | 823 | 1 ['app.services.doc_role_service::can_corroborate'] |
| `app/services/open_learning_evidence.py` | 1667 | 无 |
| `app/services/output_submission.py` | 201 | 2 ['app.routers.goals::_task_item', 'app.services.evaluation_service::output_context'] |
| `app/services/practice_coaching.py` | 360 | 1 ['app.services.adaptive_teaching_service::validated_practice_events'] |
| `app/services/project_folder_service.py` | 478 | 1 ['app.models.chat::ChatProjectFolder'] |
| `app/services/prompt_assembler.py` | 1745 | 无 |
| `app/services/prompt_intent_service.py` | 473 | 无 |
| `app/services/question_action.py` | 944 | 1 ['app.services.outcome_question_service::scoped_question_chapter'] |
| `app/services/review_equivalence.py` | 425 | 1 ['app.services.outcome_service::live_retest_question'] |
| `app/services/review_lineage_service.py` | 801 | 2 ['app.models.material::ChapterLearningState', 'app.services.outcome_question_service::outcome_question_revision'] |
| `app/services/roadmap_action.py` | 375 | 无 |
| `app/services/rolling_study_service.py` | 811 | 3 ['app.services.adaptive_schedule_service::rolling_capacity', 'app.services.hierarchical_plan_service::rolling_period_priorities', 'app.services.hierarchical_plan_service::shared_plan_inputs'] |
| `app/services/session_settlement_service.py` | 1519 | 4 ['app.models.material::ChapterLearningState', 'app.services.conversation_digest_service::post_lesson_enabled', 'app.services.learning_handoff_service::auto_sync_daily_handoff', 'app.services.side_thread_service::_topic_tokens'] |
| `app/services/teaching_demo.py` | 295 | 无 |
| `app/services/teaching_feedback_loop_service.py` | 1842 | 无 |
| `app/services/textbook_exercises.py` | 148 | 1 ['app.services.pdf_ocr_service::filter_legacy_ocr'] |
| `app/services/today_primary_action_service.py` | 502 | 2 ['app.models.material::ChapterLearningState', 'app.services.learning_handoff_service::handoff_material_ids'] |
| `app/services/transfer_verification_service.py` | 2109 | 1 ['app.services.outcome_question_service::extract_question_transfer_metadata'] |
| `app/services/vision_fallback_service.py` | 370 | 1 ['app.ai.recommended_models::DEFAULT_VISION_FALLBACK_MODEL'] |

## 二、归属 alembic 迁移（上游独有 18 个）

- `20261208_88_conversation_chapter_binding.py`
- `20261209_89_phase2_material_chapters_mindmap.py`
- `20261209_90_chat_project_folders.py`
- `20261209_91_phase3_settlement_and_chapter_state.py`
- `20261209_92_phase4_outcome_auto_schedule_default.py`
- `20261209_93_proactive_metacognition_compaction_transfer.py`
- `20261209_94_scanned_pdf_ocr_and_folder_mindmap.py`
- `20261210_96_note_folder_path.py`
- `20261210_97_note_diagnosis_probes.py`
- `20261211_100_period_plans.py`
- `20261211_101_goal_folder_path.py`
- `20261211_102_anchor_cases.py`
- `20261211_98_coach_distillation_policy.py`
- `20261211_99_chapter_prep_queue.py`
- `20261213_103_ai_model_capability_rejections.py`
- `20261217_104_coach_session_state.py`
- `20261217_105_coach_settlement_proposals.py`
- `20261217_106_coach_compaction_summary.py`

注意：两边迁移版本线并行（我们 122 个 / 上游 113 个），文件号相近但不同名；补任何模型前必须逐表比对并按我们 head 串 down_revision，不能整套 copy。

## 三、前端 src 缺失文件（160）

### features/landing（75）
- `features/landing/CourseStory.tsx`
- `features/landing/GeometryLesson.tsx`
- `features/landing/HandsOnLesson.tsx`
- `features/landing/NextLesson.tsx`
- `features/landing/ProductShowcase.tsx`
- `features/landing/StudyRoles.tsx`
- `features/landing/TourSection.tsx`
- `features/landing/courseStory.module.css`
- `features/landing/geometryLesson.module.css`
- `features/landing/nextLesson.module.css`
- `features/landing/screens/correction-en-dark.webp`
- `features/landing/screens/correction-en.webp`
- `features/landing/screens/correction-zh-dark.webp`
- `features/landing/screens/correction-zh.webp`
- `features/landing/screens/handoff-en-dark.webp`
- `features/landing/screens/handoff-en.webp`
- `features/landing/screens/handoff-zh-dark.webp`
- `features/landing/screens/handoff-zh.webp`
- `features/landing/screens/hero-detail-en-dark.webp`
- `features/landing/screens/hero-detail-en.webp`
- `features/landing/screens/hero-detail-zh-dark.webp`
- `features/landing/screens/hero-detail-zh.webp`
- `features/landing/screens/hero-en-dark.webp`
- `features/landing/screens/hero-en.webp`
- `features/landing/screens/hero-zh-dark.webp`
- `features/landing/screens/hero-zh.webp`
- `features/landing/screens/library-detail-en-dark.webp`
- `features/landing/screens/library-detail-en.webp`
- `features/landing/screens/library-detail-zh-dark.webp`
- `features/landing/screens/library-detail-zh.webp`
- `features/landing/screens/library-en-dark.webp`
- `features/landing/screens/library-en.webp`
- `features/landing/screens/library-zh-dark.webp`
- `features/landing/screens/library-zh.webp`
- `features/landing/screens/map-detail-en-dark.webp`
- `features/landing/screens/map-detail-en.webp`
- `features/landing/screens/map-detail-zh-dark.webp`
- `features/landing/screens/map-detail-zh.webp`
- `features/landing/screens/map-en-dark.webp`
- `features/landing/screens/map-en.webp`
- `features/landing/screens/map-zh-dark.webp`
- `features/landing/screens/map-zh.webp`
- `features/landing/screens/next-en-dark.webp`
- `features/landing/screens/next-en.webp`
- `features/landing/screens/next-zh-dark.webp`
- `features/landing/screens/next-zh.webp`
- `features/landing/screens/question-detail-en-dark.webp`
- `features/landing/screens/question-detail-en.webp`
- `features/landing/screens/question-detail-zh-dark.webp`
- `features/landing/screens/question-detail-zh.webp`
- `features/landing/screens/question-en-dark.webp`
- `features/landing/screens/question-en.webp`
- `features/landing/screens/question-zh-dark.webp`
- `features/landing/screens/question-zh.webp`
- `features/landing/screens/remedy-en-dark.webp`
- `features/landing/screens/remedy-en.webp`
- `features/landing/screens/remedy-zh-dark.webp`
- `features/landing/screens/remedy-zh.webp`
- `features/landing/screens/retest-en-dark.webp`
- `features/landing/screens/retest-en.webp`
- `features/landing/screens/retest-zh-dark.webp`
- `features/landing/screens/retest-zh.webp`
- `features/landing/screens/route-detail-en-dark.webp`
- `features/landing/screens/route-detail-en.webp`
- `features/landing/screens/route-detail-zh-dark.webp`
- `features/landing/screens/route-detail-zh.webp`
- `features/landing/screens/route-en-dark.webp`
- `features/landing/screens/route-en.webp`
- `features/landing/screens/route-zh-dark.webp`
- `features/landing/screens/route-zh.webp`
- `features/landing/screens/today-en-dark.webp`
- `features/landing/screens/today-en.webp`
- `features/landing/screens/today-zh-dark.webp`
- `features/landing/screens/today-zh.webp`
- `features/landing/studyRoles.module.css`

### features/coach（19）
- `features/coach/ChapterContinuationBanner.tsx`
- `features/coach/ChapterFocusHero.tsx`
- `features/coach/MindmapBlockCard.tsx`
- `features/coach/Phase3SettlementContinuation.test.tsx`
- `features/coach/QuestionSetCard.test.tsx`
- `features/coach/SceneAlgorithms.tsx`
- `features/coach/SceneCard.tsx`
- `features/coach/SceneGeometry.tsx`
- `features/coach/SessionSettlementBar.test.tsx`
- `features/coach/SessionSettlementBar.tsx`
- `features/coach/TeachingDemoCard.tsx`
- `features/coach/chapterFocus.module.css`
- `features/coach/demoScenes.test.ts`
- `features/coach/demoScenes.ts`
- `features/coach/scene.module.css`
- `features/coach/settlement.module.css`
- `features/coach/teachingDemo.module.css`
- `features/coach/teachingDemo.ts`
- `features/coach/useComposerDraft.ts`

### features/materials（12）
- `features/materials/EmbeddedNoteEditor.test.tsx`
- `features/materials/EmbeddedNoteEditor.tsx`
- `features/materials/FolderProjectDialog.test.tsx`
- `features/materials/FolderProjectDialog.tsx`
- `features/materials/MaterialWorkspacePanel.tsx`
- `features/materials/NoteTreeDialogs.tsx`
- `features/materials/NoteTreeSection.tsx`
- `features/materials/Phase2WorkspaceAndChapter.test.tsx`
- `features/materials/ReadingRuler.tsx`
- `features/materials/ReportAScannedAndOnboarding.test.tsx`
- `features/materials/materialWorkspace.module.css`
- `features/materials/readingRuler.module.css`

### features/today（6）
- `features/today/LearningHandoff.test.tsx`
- `features/today/NoteMorningProbeCard.interaction.test.tsx`
- `features/today/NoteMorningProbeCard.module.css`
- `features/today/NoteMorningProbeCard.test.tsx`
- `features/today/NoteMorningProbeCard.tsx`
- `features/today/TodayPrimaryActionCard.tsx`

### features/focus（5）
- `features/focus/FocusPieChart.test.tsx`
- `features/focus/FocusPieChart.tsx`
- `features/focus/QuietToasts.test.tsx`
- `features/focus/focusPieChart.module.css`
- `features/focus/focusTodoSets.ts`

### features/notes（5）
- `features/notes/NotesPage.test.tsx`
- `features/notes/SplitNotesPanel.tsx`
- `features/notes/splitNoteEvents.ts`
- `features/notes/splitNotes.module.css`
- `features/notes/useSplitNoteDraft.ts`

### features/learning（4）
- `features/learning/MethodPractice.tsx`
- `features/learning/TaskArtifacts.tsx`
- `features/learning/TaskPracticePage.test.tsx`
- `features/learning/useQuestionDisplay.ts`

### features/memory（4）
- `features/memory/CoachInsightsPanel.tsx`
- `features/memory/MemoryCompactionInsights.test.tsx`
- `features/memory/MemoryCompactionPanel.tsx`
- `features/memory/MemoryPage.test.tsx`

### features/roadmap（4）
- `features/roadmap/AnchorCaseCard.test.tsx`
- `features/roadmap/AnchorCaseCard.tsx`
- `features/roadmap/MaterialMasteryPanel.test.tsx`
- `features/roadmap/anchorCase.module.css`

### app/shell（3）
- `app/shell/SplitNotesWorkspace.tsx`
- `app/shell/shortcutKey.ts`
- `app/shell/useScrollRestoration.ts`

### features/review（2）
- `features/review/ConceptLineageBar.tsx`
- `features/review/Phase4LineageReview.test.tsx`

### app/appNavigation.ts（1）
- `app/appNavigation.ts`

### features/cards（1）
- `features/cards/CardDialogs.test.tsx`

### features/plans（1）
- `features/plans/useDayChecklist.ts`

### features/settings（1）
- `features/settings/useSettingsDirty.ts`

### lib/chatBlockDrag.test.ts（1）
- `lib/chatBlockDrag.test.ts`

### lib/chatBlockDrag.ts（1）
- `lib/chatBlockDrag.ts`

### lib/markdownVisuals.ts（1）
- `lib/markdownVisuals.ts`

### services/anchorCaseApi.ts（1）
- `services/anchorCaseApi.ts`

### services/todayApi.ts（1）
- `services/todayApi.ts`

### sync/adoptServerNote.test.ts（1）
- `sync/adoptServerNote.test.ts`

### sync/adoptServerNote.ts（1）
- `sync/adoptServerNote.ts`

### ui/DiagramControls.tsx（1）
- `ui/DiagramControls.tsx`

### ui/DocumentOutline.tsx（1）
- `ui/DocumentOutline.tsx`

### ui/ReadingPrefsPopover.tsx（1）
- `ui/ReadingPrefsPopover.tsx`

### ui/diagramZoom.ts（1）
- `ui/diagramZoom.ts`

### ui/masteryDelta.module.css（1）
- `ui/masteryDelta.module.css`

### ui/mindmapTree.ts（1）
- `ui/mindmapTree.ts`

### ui/mindmapVisualEdit.test.tsx（1）
- `ui/mindmapVisualEdit.test.tsx`

### ui/obsidianLivePlugin.tsx（1）
- `ui/obsidianLivePlugin.tsx`

### ui/readingChrome.module.css（1）
- `ui/readingChrome.module.css`

### ui/useReadingPrefs.ts（1）
- `ui/useReadingPrefs.ts`

## 四、执行分批（优先真缺口）

- **W1 识图兜底**（本批做）：`vision_fallback_service.py` + `recommended_models.DEFAULT_VISION_FALLBACK_MODEL` + `ai_settings.ROUTING_SCENARIOS['vision_fallback']` + `ai/factory.py` pdf_ocr 统一视觉规则 + `routers/chat.py` 纯文本主模型图片转写/如实提示 + `AISection.tsx` 说明 + 单测。
- **W2 纯逻辑小件**：`learning_closure` / `learning_intent` / `learning_directives` / `memory_decision_policy` / `explicit_coach_action` / `chat_artifact_scope` / `card_origin` / `goal_topics` 等无 schema 依赖模块，先补文件+单测，不动路由。
- **W3 笔记晨间诊断**：`models/note_diagnosis.py` + 迁移（对照上游 97）+ `note_diagnosis_service.py`（需补 `doc_role_service.can_corroborate`）+ 调度挂载 + 前端 `NoteMorningProbeCard` 接入今日页。
- **W4 复习谱系 / 练习反馈 / 会话结算**：`review_lineage_service` / `practice_coaching` / `session_settlement_service`，缺 `ChapterLearningState`、`CoachSettlement` 等模型/列，需先移植 model+migration，属大改，逐模块开 worktree。
- **W5 不建议整卡搬/仅作对照**：`chat_delivery`、`today_primary_action_service`、`handoff_refinement`、`teaching_feedback_loop_service`、`transfer_verification_service` 等 500–2100 行，依赖上游整套教练/G 系运行时，且我们已有各自简化版实现；要补需按能力定向升级，不是整文件复制。`prompt_assembler`、`learning_decision_kernel` 已在 W2 作为纯逻辑模块搬入（kernel 单测 52 通过），此条为旧标注已更正；`features/landing` 75 个营销页素材（截图 webp 64 个）不搬。

