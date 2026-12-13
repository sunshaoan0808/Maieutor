#!/usr/bin/env bash
# Local, synthetic data only. Run the live-provider comparison separately.
set -euo pipefail
repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo"
case "${1:-core}" in
    core)
        bash scripts/qa_cross_model.sh backend
        bash scripts/qa_cross_model.sh frontend
        ;;
    backend)
        bash scripts/qa_v21_database.sh sqlite \
            cross_model_question_delivery cross_model_migration evaluate_cross_model question_action \
            structured_compat scoped_model_rejections model_capability_store_s1 gemini_native_tools \
            chat_skill_registry coach_presentation_contract explicit_coach_action \
            coach_tool_loop_s2 tool_call_parsing_and_loop_recovery agent_event_journal_v2 \
            chat_stream_persistence chat_p0_regressions chat_stream_session \
            g5_classroom_submit_interleave transaction_ownership_architecture \
            task_output_submissions anki_ai_generate chapter_quiz settlement_memory_evidence \
            agent_action_preview hierarchical_plans d5_review_evidence goal_outcomes_v1 \
            mindmap_action roadmap_action roadmap_tool_loop_stage_d roadmap_canvas_ai_suggestion \
            retrieval_router context_store search_settings ai_auto_web_search scanned_pdf_ocr api_contract_boundary \
            account_ownership_u3 a02_evaluation_attempts a06_study_sessions lp1_task_completion \
            chapter_prep learning_reliability learning_handoffs coach_copy_i18n coach_sleep_pipeline_stage5 \
            folder_mindmap_and_doc_role concept_graph learner_model_service lp4_learning_entrypoints \
            phase1_foundation phase2_materials_workspace prompt_assembler_and_l15 text_chunker_and_sparse_prefilter \
            growth12_classroom_entry vision_fallback_and_mindmap_tool openai_provider_web_search messages_fourth_round_contract
        ;;
    frontend)
        cd frontend
        npm run lint
        npm run i18n:audit
        npm test -- --maxWorkers=3 --reporter=dot \
            features/cards features/coach/useChatController features/coach/QuestionSetCard \
            features/coach/CoachPage features/coach/ComposerSkills features/coach/SessionSettlementBar \
            features/coach/SourceReaderPanel features/companion/QuickChat \
            features/learning/Eval features/learning/evalAttempt features/learning/OutcomeRemediationActions \
            features/agent/AgentPage features/today/TodayPage features/today/dailyFeedbackViews features/plans features/review/RecallSessions \
            features/roadmap/GoalOutcomePanel features/roadmap/RoadmapCanvas features/materials/PdfOcrAndCapture \
            features/materials/Phase2WorkspaceAndChapter features/materials/MaterialReader features/materials/FolderMindmapView \
            services/chatApi services/reviewAttempt i18n/learningFeedback
        build_dir=$(mktemp -d)
        trap 'rm -rf -- "$build_dir"' EXIT
        npm run build -- --outDir "$build_dir/dist" --logLevel warn
        ;;
    postgresql)
        bash scripts/qa_v21_database.sh postgresql cross_model_migration v21_final_acceptance \
            chapter_prep learning_handoffs growth12_classroom_entry text_chunker_and_sparse_prefilter
        ;;
    browser) bash scripts/qa_v21_isolated_browser.sh cross-model ;;
    *) echo 'Usage: bash scripts/qa_cross_model.sh [core|backend|frontend|postgresql|browser]' >&2; exit 2 ;;
esac
