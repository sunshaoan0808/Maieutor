"""Auditable ownership policy for service-layer transaction commits.

Most domain and projection functions participate in the caller's unit of work
and may only flush. A small number of workflow coordinators and independent
workers intentionally commit durable checkpoints. Every such method is listed
here so adding an implicit commit becomes an architecture-test failure instead
of an invisible behavior change.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class TransactionOwnerKind(str, Enum):
    """The only supported reasons for a service-layer commit."""

    DURABLE_WORKFLOW = "durable_workflow"
    INDEPENDENT_WORKER = "independent_worker"


@dataclass(frozen=True)
class TransactionOwner:
    kind: TransactionOwnerKind
    rationale: str


TRANSACTION_OWNERS: dict[str, TransactionOwner] = {
    "app.services.lesson_wrapup_service.generate_wrapup": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "结课行是一次生成、多处读的产物（刷新、另一标签页、GET 探活）：生成成功即独立提交，失败不落半行。",
    ),
    "app.services.lesson_tutor_service.stream_tutor": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the independent tutor interaction session; commits question/answer/feedback/hint turns after each AI step, with read transaction committed before model I/O and write transaction under user mutation lock.",
    ),
    "app.services.insight_service.capture_turn_insight": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "对话后的旁路补写：在独立会话里提交洞见行，失败只记一条 warning 日志，绝不回滚已经落地的对话轮次。",
    ),
    "app.services.chat_turn_persistence.enrich_streamed_chat_turn": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the independent post-turn session; commits compaction, evidence-backed mistake proposals and learning-event checkpoints separately after the core message is durable.",
    ),
    "app.services.coach_persona_quote_service.execute_persona_quote_tool": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns a short isolated persona-tool session; commits only the authenticated user's bounded quote-bank save before returning its receipt.",
    ),
    "app.services.review_auto_tag_service._run_anki_auto_tag_task": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Background retag of one AnkiCard in its own session; commits only that card's classification columns and never the caller's domain changes.",
    ),
    "app.services.review_auto_tag_service._run_wrong_question_auto_tag_task": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Background retag of one WrongQuestion in its own session; commits only that question's classification columns and never the caller's domain changes.",
    ),
    "app.services.chapter_prep_service.schedule_chapter_prefetch": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits a conversation focus change together with the chapter-prep priority rows it rewrites, so a rebind never lands without its queue entry.",
    ),
    "app.services.chapter_prep_worker.ChapterPrepWorker._claim_one": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the short lease-acquisition transaction for one queue job; commits only the lease claim, never caller domain state.",
    ),
    "app.services.chapter_prep_worker.ChapterPrepWorker._finish": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the terminal write of one prep job (status/attempts/lease release) in its own session.",
    ),
    "app.services.chapter_prep_worker.ChapterPrepWorker._heartbeat": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the lease-extension write for a running job in an isolated session.",
    ),
    "app.services.material_service.MaterialService._ensure_chapter_content_locked": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the freshly prepared chapter body plus its prep-job row under the per-material operation lock so a retry sees the ready chapter.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService._upsert_chapter_chunks_locked": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits chapter-scoped retrieval chunks under the projection lock; isolated from the caller's read path.",
    ),
    "app.services.coach_tools.execute_coach_read_tool": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns an optional isolated web-search cache transaction; commits reusable search results without committing any caller-owned domain changes.",
    ),
    "app.services.model_availability_service.record_model_unavailable_isolated": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns a short independent session for the authenticated user's provider/model availability observation, keeping failures separate from the caller transaction.",
    ),
    "app.services.model_availability_service.record_model_available_isolated": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns a short independent session to upsert the authenticated user's verified available provider/model state and fresh timestamp without touching the caller transaction.",
    ),
    "app.services.model_availability_service.clear_unavailable_model_isolated": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns a short independent recovery update only for that user's previously unavailable provider/model after a successful chat, without a hot-path insert.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService._ingest_locked._flush_progress": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns a separate short progress session during external indexing; commits only the matching indexing source version so stale callbacks cannot change newer projections.",
    ),
    "app.services.study_brief_prep_service.run_study_brief_prep_for_user": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns short per-user preparation sessions for leases, daily budgets and source-revalidated cache settlement; provider calls run outside lock-holding transactions.",
    ),
    "app.services.coach_sleep_model.process_sleep_day": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns a short user-scoped reservation and final journal/memory transaction; it commits the checkpoint before any optional provider request and never holds a database lock across network I/O.",
    ),
    "app.services.coach_sleep_model._finalize_template": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns an independent transaction that turns a failed, unauthorized or over-budget overnight model attempt into a truthful template and settles the earlier reserved usage.",
    ),
    "app.services.coach_sleep_service.recover_stale_sleep_runs": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns isolated recovery commits for expired overnight receipts so interrupted attempts cannot retry paid requests or lose the evidence-only journal.",
    ),
    'app.services.coach_sleep_model.process_sleep_day': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns user-scoped local-day sleep receipts and daily model-budget reservations in short transactions before provider I/O, then commits guarded journal and memory results only after source revalidation.',
    ),
    'app.services.coach_sleep_model._finalize_template': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns an independent failure-settlement transaction for the pre-reserved sleep model attempt, writing only a template journal and never creating new memories after a provider error.',
    ),
    'app.services.coach_sleep_service.recover_stale_sleep_runs': TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        'Owns user-locked recovery of abandoned sleep receipts in a standalone short transaction, settling the original model reservation without issuing another paid call.',
    ),
    'app.services.coach_proactive_judgement.prepare_proactive_judgement': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Reserves the user-scoped proactive AI call and shared daily budgets in a short owned transaction before making any external model request.',
    ),
    'app.services.coach_proactive_judgement._settle': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns a separate short session to settle the already committed model reservation after success, timeout or invalid output, without holding locks across network I/O.',
    ),
    'app.services.coach_persona_import_service.reserve_preview': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Persona preview checkpoint durably reserves both daily budgets before external model I/O so disconnects, failed calls and request rollbacks cannot refund paid attempts.',
    ),
    'app.services.account_deletion.start_deletion': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns an independent session that durably disables an account and records deletion intent before the recoverable cleanup workflow starts.',
    ),
    'app.services.account_deletion.resume_deletion': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Resumes an independently owned deletion workflow and commits verified SQL removal checkpoints before external cleanup or completion.',
    ),
    'app.services.account_export.run_export_job': TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        'Owns independent export job sessions that commit running, completed or failed states around filesystem artifact generation.',
    ),
    'app.services.account_export.cleanup_exports': TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        'Owns a periodic cleanup transaction that persists expired export states after their private artifacts are removed.',
    ),
    'app.services.chapter_quiz_service._provider': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Quiz workflow checkpoint persists any provider credential upgrade before releasing the transaction for external model I/O.',
    ),
    'app.services.chapter_quiz_service._failure': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Quiz workflow failure checkpoint durably records the retryable attempt state after a failed provider call.',
    ),
    'app.services.chapter_quiz_service.start_quiz': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns quiz generation checkpoints: reserves an account-scoped attempt before model I/O and saves validated questions afterward.',
    ),
    'app.services.chapter_quiz_service.submit_quiz': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns grading checkpoints: commits the reserved submission before model I/O and atomically saves feedback and evidence afterward.',
    ),
    'app.services.chapter_challenge_service._provider': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Challenge workflow checkpoint persists any provider credential upgrade before releasing the transaction for external model I/O.',
    ),
    'app.services.chapter_challenge_service._failure': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Challenge workflow failure checkpoint durably records the retryable attempt state after a failed provider call.',
    ),
    'app.services.chapter_challenge_service.start_challenge': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns challenge generation checkpoints: reserves an account-scoped attempt before model I/O and saves validated questions afterward.',
    ),
    'app.services.chapter_challenge_service.answer_challenge': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns deterministic challenge grading checkpoints: stores each answer atomically and finalizes evidence, wrong questions and summary once.',
    ),
    'app.services.chapter_challenge_service.save_challenge_wrong': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns explicit user-requested wrong-question saves: idempotently upserts the account-scoped wrong question and maps it back to the challenge.',
    ),
    'app.services.chapter_challenge_service.save_challenge_reflection': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns explicit post-correct reflection saves: updates the account-scoped completed challenge record and commits the cleaned explanation.',
    ),
    'app.services.chapter_draw_service._failure': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Draw workflow failure checkpoint durably records the retryable draw state after a failed provider call.',
    ),
    'app.services.chapter_draw_service.start_draw': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns draw generation checkpoints: reserves an account-scoped attempt before model I/O and saves validated cards/questions afterward.',
    ),
    'app.services.chapter_draw_service.answer_draw': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns deterministic draw grading checkpoints: stores card ratings and question answers atomically and finalizes summary and wrong questions once.',
    ),
    'app.services.chapter_draw_service.save_draw_wrong': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns explicit user-requested wrong-question saves from draw questions: idempotently upserts the account-scoped wrong question and maps it back.',
    ),
    'app.services.chapter_draw_service.save_draw_reflection': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns explicit post-correct reflection saves: updates the account-scoped completed draw record and commits the cleaned explanation.',
    ),
    'app.services.chapter_draw_service.pregen_draw_cards': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns the nightly card-pool checkpoint: persists each validated batch into the pre-generation pool so partial progress survives provider or worker restarts.',
    ),
    'app.services.chapter_draw_service._generate_remaining_cards': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Owns the background progressive-draw ledger: commits each generated card and its completion or failure marker so polling clients never lose finished cards.',
    ),
    'app.services.chapter_draw_service._fail_remaining_cards': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Durably marks unresolved background cards as failed so clients stop polling and can keep using the cards that already generated.',
    ),
    'app.services.ai_budget_service.update_budget': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Commits the learner-owned monthly token limit and enabled flag as one durable budget setting used by every later model call gate.',
    ),
    'app.services.ai_budget_service.record_usage': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Commits one provider-reported usage increment to the account monthly ledger so the app-wide budget gate sees accurate spend.',
    ),
    'app.services.ai_budget_service.consent_to_overage': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Commits the learner explicit consent for the current budget period, which durably unblocks model calls until the month rolls over or consent is revoked.',
    ),
    'app.services.ai_budget_service.revoke_overage_consent': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Commits revocation of over-budget consent so subsequent AI calls are blocked again for the current period.',
    ),
    'app.services.coach_answer_feedback.execute_coach_practice_tool': TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        'Uses an independent owned session to persist conversation practice feedback and deduplicated learning evidence before returning the tool receipt.',
    ),
    'app.services.study_session_service.expire_inactive_sessions': TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        'Periodic worker locks and rechecks each learner independently, then commits one stale-session closure before processing the next account.',
    ),
    "app.services.coach_remember.remember_direct_statement": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Uses an independent owned conversation session to atomically save an explicitly requested evidence-backed memory and its review audit before returning a tool result.",
    ),
    "app.services.coach_chat_store.persist_tool_receipts": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Uses an independent short session to durably commit completed or interrupted tool receipts after the chat streaming response has released its request transaction.",
    ),
    "app.services.coach_drafts.create_action_draft": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns a separate user-scoped transaction to persist pending tool proposals before emitting draft_created, without modifying any domain learning records.",
    ),
    "app.services.coach_drafts.decide_action_draft": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Explicit authenticated confirmation owns the locked proposal and its domain changes in one atomic transaction, preventing repeated writes on retry.",
    ),
    "app.services.coach_idle_digest_worker.run_idle_digest_iteration": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns an independent PostgreSQL advisory-lock transaction per idle conversation; commits a completed digest cursor and facts together after inference succeeds.",
    ),
    "app.services.agent_memory_learning_service.run_agent_memory_learning_if_due": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns a separate short session for scheduled learning and commits its checkpoint before releasing the per-user lock; never commits the caller session.",
    ),
    "app.services.understanding_runtime.transaction": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns short AgentJob leases, reservations and source-fenced results; external model/graph I/O is outside transactions.",
    ),
    "app.services.chat_progress.save_chat_progress": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns an independent short transaction that commits input and partial replies before SSE delivery.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService._finish_version": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits a version-fenced projection outcome after external indexing, preserving newer pending updates.",
    ),
    "app.agents.manager.AgentManager.trigger": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Persists a complete synchronous Agent job or its terminal failure before returning.",
    ),
    "app.services.material_service.MaterialService.create_material": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits canonical material state before invoking recoverable external vector projection checkpoints.",
    ),
    "app.services.material_service.MaterialService.update_material": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the new canonical material version before rebuilding disposable cross-store projections.",
    ),
    "app.services.material_service.MaterialService.delete_material": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Atomically commits canonical deletion with a durable projection tombstone before external cleanup.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService._ingest_locked": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Persists projection state checkpoints around non-transactional vector-store indexing.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService._forget_locked": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Persists a deletion tombstone and terminal outcome around non-transactional vector cleanup.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService._forget_user_locked": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Finalizes user-scoped SQL projection deletion after external vector cleanup succeeds.",
    ),
    "app.services.retrieval_projection_service.reset_incompatible_vector_collection": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns its session under the exclusive configuration lock and commits rebuild flags after the shared vector reset.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService.mark_configuration_stale": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Persists an explicit rebuild-required checkpoint for incompatible projection configurations.",
    ),
    "app.services.agent_job_recovery_service.AgentJobRecoveryWorker.run_once": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns its short-lived recovery session and commits recovered terminal job states as one batch.",
    ),
    "app.services.agent_runtime_worker.AgentRuntimeWorker._run_user": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns one isolated user-cycle session including scheduling and terminal task state.",
    ),
    "app.services.agent_runtime_worker.AgentRuntimeWorker._record_failure_log": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Uses a fresh session to persist bounded retry state after the failed user transaction was rolled back.",
    ),
    "app.services.projection_outbox_worker.ProjectionOutboxWorker._reconcile_terminal_failures": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns a maintenance session that reconciles durable dead-letter state before the next claim cycle.",
    ),
    "app.services.projection_outbox_worker.ProjectionOutboxWorker._process_one_row": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Processes each claimed outbox row in a dedicated transaction to isolate retries and failures.",
    ),
    "app.services.projection_outbox_worker.ProjectionOutboxWorker._persist_heartbeat": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Persists worker liveness through a dedicated short-lived session independent of projection work.",
    ),
    "app.services.knowledge_extraction_worker.KnowledgeExtractionWorker._claim_one": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits a short extraction lease before any provider call so process crashes remain recoverable.",
    ),
    "app.services.knowledge_extraction_runtime.ExtractionRuntime._transaction": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns short source/lease-fenced Unit checkpoints and call reservations, never provider I/O.",
    ),
    "app.services.knowledge_extraction_worker.KnowledgeExtractionWorker._release_one": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Requeues only the still-owned lease on shutdown while retaining committed Unit checkpoints.",
    ),
    "app.services.knowledge_extraction_worker.KnowledgeExtractionWorker._record_failure": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Uses a fresh transaction to retain bounded retry state after an extraction transaction fails.",
    ),
    "app.services.knowledge_projection_worker.KnowledgeProjectionWorker._claim_one": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits a short knowledge projection lease before touching the disposable vector store.",
    ),
    "app.services.knowledge_projection_worker.KnowledgeProjectionWorker._process_one": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits one knowledge projection outcome in an isolated retryable transaction.",
    ),
    "app.services.coach_idle_digest_worker._reserve_digest": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits a short lease reservation and bounded retry counter before invoking provider I/O.",
    ),
    "app.services.coach_idle_digest_worker.run_digest_job": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits the final digest resolution or classified AI failure state in its own worker session.",
    ),
    "app.services.execution_journal.append_execution_event": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Persists each idempotent chat execution journal event in a short isolated session so SSE replay stays durable.",
    ),
    "app.services.roadmap_skill_tools.prepare_roadmap_changes": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits an isolated draft roadmap canvas revision inside the skill tool session without activating the formal route.",
    ),
    "app.services.parse_queue_service.MaterialParseQueue._finalize": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits the terminal extracted/failed state of one queued parse job in its own worker session, after the parse work left the request path.",
    ),
    "app.services.parse_queue_service.MaterialParseQueue._recover": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits the startup recovery sweep that resets rows stranded in extracting before the worker loop starts.",
    ),
    "app.services.parse_queue_service.MaterialParseQueue.process_inline": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits the extracting lease and the extracted content hash of a synchronously processed upload so the client can poll durable state.",
    ),
    "app.services.parse_queue_service.mark_material_failed": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits the failed status, parse_error and attempt counter of a job that raised outside the worker session boundary.",
    ),
    "app.services.chapter_prep_service.schedule_chapter_prefetch": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Atomically commits chapter focus priority changes and lookahead queue updates under a per-material lock before waking local preparation workers.",
    ),
    "app.services.chapter_prep_worker.ChapterPrepWorker._claim_one": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns a short claim session to recover expired leases, fail exhausted retries, and commit a single leased chapter job before subprocess extraction.",
    ),
    "app.services.chapter_prep_worker.ChapterPrepWorker._heartbeat": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns a standalone short session to extend an active chapter preparation lease token without interfering with extraction sessions.",
    ),
    "app.services.chapter_prep_worker.ChapterPrepWorker._finish": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits token-fenced chapter job completion, preemption requeue, or exponential retry backoff in its own short session.",
    ),
    "app.services.material_service.MaterialService._ensure_chapter_content_locked": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits extracted chapter content, sub-chapter splits, whole-book assembly, and incremental SQL chunks after releasing the read transaction during subprocess parsing.",
    ),
    "app.services.retrieval_projection_service.RetrievalProjectionService._upsert_chapter_chunks_locked": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits chapter-scoped incremental SQL retrieval chunk updates when invoked directly as a standalone workflow checkpoint.",
    ),
    "app.services.pdf_ocr_service.run_ocr_job": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns its own worker session: claims a leased OCR job, commits per-page cache rows and the terminal done/failed state outside the request transaction.",
    ),
    "app.services.pdf_ocr_service.run_ocr_job._process_page": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits each OCR page to the permanent cache as soon as it is recognised, so a later page failure never discards paid recognition work.",
    ),
    "app.services.pdf_ocr_service.start_material_ocr": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the created OCR job and the material's ocr_status before scheduling the background run, so the client can poll durable state.",
    ),
    "app.services.pdf_ocr_service.cancel_ocr_job": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the cancelled job status and cleared material ocr_status so a cancelled run cannot be resurrected by a stale worker lease.",
    ),
    "app.services.pdf_ocr_service.get_ocr_status": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits stale-lease recovery detected while polling, so a dead worker's job is requeued or failed exactly once.",
    ),
    "app.services.pdf_ocr_service._safe_enqueue_material_reindex": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the retrieval re-index request enqueued for a material whose OCR text changed, independently of the caller's request transaction.",
    ),
    "app.services.folder_mindmap_service.update_folder_mindmap": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the user's explicit folder-mindmap node edits as one durable revision before returning the new tree.",
    ),
    "app.services.folder_mindmap_service.reorganize_folder_mindmap_with_ai": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the AI-reorganised mindmap tree as a durable replacement after the model call, so a long generation is not lost with the request.",
    ),
    "app.services.folder_mindmap_service.export_folder_mindmap_to_note": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the exported mindmap note as its own durable artifact even though the export was triggered from another request.",
    ),
    "app.services.distillation_policy_service.execute_distillation_policy_tool": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the coach preference change produced by a distillation tool call so the new policy survives the surrounding chat turn.",
    ),
    "app.services.ai_permission.set_mode": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the user's explicit AI write-permission mode change immediately, because the setting must hold for later turns even if the request dies.",
    ),
    "app.services.ai_permission.gate_tool_call": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the pending write-action record before the model continues, so an approval request is never lost when the chat stream is interrupted.",
    ),
    "app.services.ai_permission.approve_action": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the approved action's terminal status and result independently of the HTTP request, so a partially executed approval cannot be retried silently.",
    ),
    "app.services.ai_permission.reject_action": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the rejected action's terminal status with its resolution timestamp so the pending-action banner stays consistent after the card is dismissed.",
    ),
    "app.services.material_service.maybe_auto_start_scanned_pdf_ocr": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the OCR job queue entry for a freshly uploaded scanned PDF before returning, so background extraction still starts if the upload request is aborted.",
    ),
    "app.services.lesson_discussion_service.stream_discussion": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the discussion SSE workflow: commits the pre-model read transaction before provider I/O, then persists the generated discussion turn under the user mutation lock.",
    ),
    "app.services.nuwa_service.run_nuwa": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the Nuwa edit workflow: commits the pre-model read transaction before provider I/O, then locks the user and commits validated world edits atomically.",
    ),
    "app.services.world_service.ensure_worlds": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits lazily created default worlds and their initial active flag under the user mutation lock so later requests see stable owned world rows.",
    ),
    "app.services.world_service.create_world": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits a newly created user-owned world and its default companions under the user mutation lock before serializing the durable result.",
    ),
    "app.services.world_service.update_world": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits explicit user edits to a world's name, story, or learner profile as one durable update scoped to its owner.",
    ),
    "app.services.world_service.update_companion": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits explicit validated companion field edits for one owned world slot, so the updated companion survives the request.",
    ),
    "app.services.world_service.activate_world": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Deactivates the user's other worlds and activates the selected owned world in one locked transaction so only one active world remains.",
    ),
    "app.services.agora_service.publish_world": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the published world snapshot as a durable market listing under the user mutation lock, decoupled from later edits to the source world.",
    ),
    "app.services.agora_service.delete_listing": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits removal of one owned market listing so a delisted snapshot disappears from the market immediately.",
    ),
    "app.services.agora_service.copy_listing": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the copied world and its companions as one atomic new user-owned world under the user mutation lock, so concurrent copies cannot create two active worlds.",
    ),
    "app.services.learner_profile_service._ensure_default_profile": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the lazily created default learner profile under the user mutation lock so every later request sees a stable owned profile row.",
    ),
    "app.services.learner_profile_service.create_profile": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits a new learner profile under the user mutation lock before returning the refreshed profile state to the caller.",
    ),
    "app.services.learner_profile_service.update_profile": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits explicit validated edits to one owned learner profile as a single durable update.",
    ),
    "app.services.learner_profile_service.activate_profile": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Deactivates the user's other profiles and activates the selected owned profile in one locked transaction so exactly one profile stays active.",
    ),
    "app.services.anchor_case_service.execute_anchor_case_tool": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns an isolated Coach tool session to commit auto-created, initialized, reconfigured, or evolved anchor-case revisions before returning the tool receipt.",
    ),
    "app.services.chapter_challenge_service._run_challenge_generation": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns challenge persistence in an isolated background session: stores generated questions and clears the lease only when the reservation token still matches.",
    ),
    "app.services.chapter_quiz_service._run_quiz_generation": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns quiz persistence in an isolated background session: stores generated questions and clears the lease only when the reservation token still matches.",
    ),
    "app.services.chat_mindmaps.create_coach_mindmap": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns an isolated Coach tool session to persist the interactive mindmap ChatUIBlock, harvested graph edges, and conversation timestamp before returning its receipt.",
    ),
    "app.services.chat_question_sets.create_coach_question_set": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns an isolated Coach tool session to persist the generated in-chat practice question set ChatUIBlock and conversation update before returning its receipt.",
    ),
    "app.services.chat_question_sets.record_question_display": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Persists the execution and exposure receipt together before acknowledging display so subsequent attempts see prior exposure.",
    ),
    "app.services.chat_question_sets.submit_question_set_answers": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits accepted answers and idempotent receipts before model I/O; separately caches feedback without risking loss of submitted answers.",
    ),
    "app.services.chat_titles.generate_and_persist_conversation_title": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Owns the independent post-turn title session and rechecks ownership and the provisional title after model I/O before committing.",
    ),
    "app.services.chat_turn_persistence._checkpoint_turn": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the daily handoff and the learner's explicit next-step edit together so the client can read the checkpoint when streaming ends.",
    ),
    "app.services.chat_turn_persistence._finish_lesson": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Publishes the explicitly closed lesson on its background session after rechecking the final turn and card version.",
    ),
    "app.services.coach_idle_digest_worker.run_idle_settlement_iteration": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Periodic background worker opens an isolated session per idle conversation and commits lossless session settlement checkpoints independently.",
    ),
    "app.services.handoff_refinement.refine_handoff": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns the dedicated handoff lease and budget transaction and a version-checked publication transaction; no model I/O in a domain transaction.",
    ),
    "app.services.handoff_refinement.run_due_handoffs": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns cancellation of expired or no-longer-owned handoff jobs in its isolated worker session.",
    ),
    "app.services.material_workspace_service.auto_prepare_material_workspace": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits deterministic chapters, book mindmap, and active material goal before external AI roadmap synthesis, then commits the finalized dynamic roadmap checkpoint.",
    ),
    "app.services.metacognitive_synthesis_service._run_silent_reflection_for_user": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits memory compaction and observer insight refresh in separate short worker transactions so LLM synthesis never holds open DB locks.",
    ),
    "app.services.note_diagnosis_service.run_nightly_note_diagnosis_cycle": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Scheduled nightly worker opens a dedicated session per recently active user in their local sleep window and commits newly created note diagnosis probes.",
    ),
    "app.services.practice_coaching.enqueue_coaching.run": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Saves the review in an isolated session only for the original, still pending learner response.",
    ),
    "app.services.practice_coaching.review_answer": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Ends the provider-settings transaction after the answer checkpoint and before making the external feedback request.",
    ),
    'app.services.h5p_pregen_worker._record_chapter_failure': TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        'H5P 预生成 worker 的每章失败冷却记账，使用独立会话提交，失败只记 warning 日志，绝不回滚调用方。',
    ),
    "app.services.chat_tool_dispatch.build_coach_tool_dispatcher.dispatch_coach_tool": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the detached coach tool invocation audit before returning, keeping tool execution isolated from the caller's request transaction.",
    ),
    "app.services.coach_extended_tools.execute_start_pomodoro_tool": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits the timer session checkpoint in an isolated tool transaction before returning the receipt to the conversation.",
    ),
    "app.services.coach_idle_digest_worker.CoachIdleDigestWorker._execute_cycle": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Background idle-digest worker commits each user's digest cycle in its own session so failures never affect another user or request.",
    ),
    "app.services.concept_ai_triage_service.triage_pending_concepts_manual": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits explicit manual concept triage decisions in short isolated transactions before external AI review so partial results remain auditable.",
    ),
    "app.services.concept_graph_service.batch_review_concepts": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits review decisions over multiple concept links in isolated user-scoped transactions without holding locks across external calls.",
    ),
    "app.services.material_auto_translation_service.MaterialAutoTranslationWorker._claim_next": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns the short lease-claim transaction for one background material-translation job, independent of all request transactions.",
    ),
    "app.services.material_auto_translation_service.MaterialAutoTranslationWorker._finish_job": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Owns the terminal status and lease-release commit for one background translation job in its own worker session.",
    ),
    "app.services.material_auto_translation_service._translate_and_cache": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Commits reusable translated material units to the shared cache in an isolated session so cache hits survive caller rollback.",
    ),
    "app.services.material_auto_translation_service.backfill_small_english_materials": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Background backfill commits each small English material's translation result independently, one isolated transaction per material.",
    ),
    "app.services.material_sort_service.remap_material_sort_preferences": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits remapped user material sort preferences as one durable migration, restricted to the authenticated owner's rows.",
    ),
    "app.services.material_sort_service.update_material_sort_preference": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits one explicit user material sort-preference update under its ownership check so the new ordering survives the request.",
    ),
    "app.services.mcp_client_service.create_server": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits a user-created MCP server configuration and its credential metadata as one durable owned record before tool discovery.",
    ),
    "app.services.mcp_client_service.delete_server": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits removal of one owned MCP server and its derived tool registrations without changing any other server or caller state.",
    ),
    "app.services.mcp_client_service.sync_server_tools": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits a version-checked MCP tool catalog refresh for one owned server so stale or duplicate tool rows are replaced atomically.",
    ),
    "app.services.mcp_client_service.update_server": TransactionOwner(
        TransactionOwnerKind.DURABLE_WORKFLOW,
        "Commits explicit validated edits to one owned MCP server configuration and invalidates its derived tools as a single durable update.",
    ),
    "app.services.web_material_importer._ingest_markdown_with_localized_images": TransactionOwner(
        TransactionOwnerKind.INDEPENDENT_WORKER,
        "Imports markdown material text and localized image assets in isolated checkpoints so remote fetch failures never roll back saved content.",
    ),
}
