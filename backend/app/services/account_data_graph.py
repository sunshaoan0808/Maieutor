"""Fail-closed per-user ownership graph shared by export and account erasure.

Ownership is inferred from registered SQLAlchemy FK metadata; no permanent
inventory of 90+ user tables is maintained. Multi-parent relations must agree.
Unknown tables or unresolved references abort an export or deletion.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.schema import Table

from app.database import Base

NOTE_LINK_PARENT_TABLES = {
    "goal": "goals", "task": "tasks", "session": "study_sessions",
    "material": "materials", "chapter": "chapters",
    "wrong_question": "wrong_questions", "conversation": "chat_conversations",
    "pomodoro": "pomodoros", "review_schedule": "review_schedule",
}

GLOBAL_TABLES = frozenset({
    "ai_model_capabilities", "projection_outbox_retry_policy",
    "projection_outbox_worker_heartbeats", "system_settings", "invite_codes",
})
SPECIAL_TABLES = frozenset({"users", "account_events", "review_schedule_merge_audit"})
# Do not include cryptographic credentials, bearer values or ephemeral secrets.
EXPORT_EXCLUDED_TABLES = frozenset({
    "account_tokens", "revoked_session_tokens", "oauth_tokens",
})
# User-created content may contain text a user pasted. System-controlled
# configuration fields are redacted in addition to sensitive named columns.
EXPORT_DENY_COLUMNS = frozenset({
    "users.hashed_password", "users.token_version",
    "users.failed_login_count", "users.login_failed_window_started_at",
    "users.login_locked_until", "users.invite_code_id", "users.username_key",
    "ai_provider_settings.api_key", "ai_search_settings.tavily_api_key",
    "ai_tool_router_settings.api_key",
    "personal_access_tokens.token_hash", "personal_access_tokens.token_hint",
    "oauth_authorizations.code_hash", "oauth_authorizations.request_hash",
    "oauth_authorizations.binding_hash", "knowledge_extraction_calls.lease_token",
    "knowledge_extraction_runs.lease_token", "agent_jobs.payload",
    "sync_receipts.response_body", "chat_action_drafts.payload",
    "coach_settlement_proposals.claim", "coach_settlement_proposals.payload",
    "coach_session_batches.operations",
    "account_exports.file_path", "chapter_quiz_attempts.lease_token",
    "external_event_inbox.lease_token", "external_event_inbox.payload_ref",
    "obsidian_sync_schedules.vault_ref", "obsidian_sync_schedules.lease_token",
    "external_mcp_servers.encrypted_auth_token",
})
SAFE_SENSITIVE_COLUMNS = frozenset({
    "users.password_changed_at", "agent_jobs.cancel_requested_at",
    "ai_provider_settings.max_context_tokens", "ai_provider_settings.max_output_tokens",
    "ai_model_preferences.max_context_tokens", "ai_model_preferences.max_output_tokens",
    "ai_provider_settings.credential_source", "chat_turns.request_hash",
    "entity_resolution_candidates.identity_hash", "knowledge_embedding_projections.content_hash",
    "knowledge_embedding_projections.configuration_fingerprint",
    "knowledge_extraction_calls.estimated_tokens", "knowledge_extraction_calls.charged_tokens",
    "knowledge_extraction_daily_budgets.charged_tokens",
    "knowledge_extraction_runs.prompt_hash", "knowledge_extraction_runs.input_hash",
    "knowledge_projection_outbox.payload_version", "knowledge_source_revisions.content_hash",
    "knowledge_units.text_hash", "learner_evidence.payload_version",
    "materials.file_hash", "materials.content_hash", "note_quote_usages.excerpt_hash",
    "notes.source_sync_hash", "notes.source_conflict_hash",
    "projection_outbox.payload_version", "retrieval_projection_chunks.chunk_hash",
    "retrieval_projections.content_hash", "retrieval_projections.configuration_fingerprint",
    "web_search_cache.query_hash", "agent_execution_logs.metadata",
    "output_evaluations.request_fingerprint",
    "ai_budget_settings.monthly_token_limit",
    "ai_usage_monthly.input_tokens", "ai_usage_monthly.output_tokens",
    "ai_usage_monthly.total_tokens",
    "lesson_discussion_turns.tokens_used", "lesson_tutor_turns.tokens_used",
})
# Each JSON column is explicitly reviewed. Arbitrary job/config payloads
# are omitted, while educational event payloads remain exportable with
# recursive key-based token redaction.
JSON_REDACT_COLUMNS = frozenset({
    "coach_session_states.focus", "coach_session_states.observations",
    "coach_session_batches.receipt", "coach_session_batches.result",
    "coach_settlement_proposals.receipts",
    "agent_execution_logs.metadata", "agent_jobs.payload",
    "coach_action_attempts.action_payload", "coach_events.payload", "coach_personas.card",
    "concept_audit_events.payload", "knowledge_projection_outbox.payload",
    "learner_evidence.payload", "learning_events.metadata", "learning_handoffs.content",
    "projection_outbox.payload", "understanding_experiences.payload",
    "output_evaluations.source_ref", "output_evaluations.evaluator",
    "output_evaluations.concept_results", "output_evaluations.assessment_meta",
    "chapter_quiz_attempts.questions_json", "chapter_quiz_attempts.answers_json",
    "chapter_quiz_attempts.grade_json", "chapter_quiz_attempts.source_json",
    "chapter_quiz_attempts.wrong_question_ids_json",
    "question_sources.options_json", "question_sources.answer_source_ref",
    "question_sources.page_image_refs", "question_analyses.payload_json",
    "external_mcp_servers.cached_tools_json",
})
_SECRET_TERMS = ("password", "token", "secret", "api_key", "apikey",
                 "credential", "authorization", "cookie", "private_key")


class OwnershipError(RuntimeError):
    """Ownership missing, corrupt, or inconsistent. No destructive fallback."""


@dataclass(frozen=True)
class Classification:
    table: str
    kind: str  # owned | global | special
    ownership_path: tuple[str, ...]


def _managed_foreign_keys(table: Table):
    for fk in sorted(table.foreign_keys, key=lambda x: (x.parent.name, x.column.table.name)):
        parent = fk.column.table
        if parent.name in GLOBAL_TABLES or parent.name in SPECIAL_TABLES or parent is table:
            continue
        # Link to the user root is not a second ownership path: created_by
        # or actor references can legitimately point to administrators.
        if parent.name == "users":
            continue
        if len(parent.primary_key.columns) != 1:
            raise OwnershipError(f"{table.name}: composite parent PK unsupported: {parent.name}")
        yield fk


def classification_map() -> dict[str, Classification]:
    tables = Base.metadata.tables
    result: dict[str, Classification] = {}
    visiting: set[str] = set()

    def visit(table: Table) -> Classification:
        name = table.name
        if name in result:
            return result[name]
        if name in visiting:
            raise OwnershipError(f"FK ownership cycle at {name}")
        if name in GLOBAL_TABLES:
            item = Classification(name, "global", ())
        elif name in SPECIAL_TABLES:
            item = Classification(name, "special", (name,))
        else:
            visiting.add(name)
            paths = [f"user_id"] if "user_id" in table.c else []
            for fk in _managed_foreign_keys(table):
                parent = visit(fk.column.table)
                if parent.kind == "owned":
                    paths.append(f"{fk.parent.name} -> {parent.table}")
            visiting.remove(name)
            if not paths:
                raise OwnershipError(f"Unclassified ownership: {name}")
            item = Classification(name, "owned", tuple(paths))
        result[name] = item
        return item

    for name in sorted(tables):
        visit(tables[name])
    return result


def owner_predicate(table: Table, user_id: int, seen: frozenset[str] = frozenset()):
    """SQL expression selecting all rows attributable to an account.

    FKs are checked against *every* available ownership route, not simply
    the first matching route. Null direct owner is permitted for legacy
    evaluations, where parents may still prove who owns the row.
    """
    if table.name in seen:
        raise OwnershipError(f"FK cycle: {table.name}")
    seen = seen | {table.name}
    if table.name == "users":
        return table.c.id == user_id
    if table.name == "review_schedule_merge_audit":
        return table.c.snapshot["user_id"].as_integer() == int(user_id)
    if table.name in GLOBAL_TABLES or table.name == "account_events":
        raise OwnershipError(f"No per-user selection for {table.name}")
    predicates = []
    if "user_id" in table.c:
        predicates.append(table.c.user_id == int(user_id))
    for fk in _managed_foreign_keys(table):
        parent = fk.column.table
        predicates.append(fk.parent.in_(
            select(fk.column).where(owner_predicate(parent, user_id, seen))
        ))
    if not predicates:
        raise OwnershipError(f"Unclassified ownership: {table.name}")
    return or_(*predicates)


async def ownership_counts(db: AsyncSession, user_id: int) -> dict[str, int]:
    result = {}
    for name, cls in classification_map().items():
        if cls.kind == "global" or name == "account_events":
            continue
        table = Base.metadata.tables[name]
        result[name] = int(await db.scalar(select(func.count()).select_from(table).where(
            owner_predicate(table, user_id))) or 0)
    return result


async def audit_ownership(db: AsyncSession, user_id: int) -> dict[str, dict[str, Any]]:
    """Validate every FK owner path and unresolved legacy records.

    A matching direct owner may not reference somebody else's chapter,
    goal, conversation or any other owned parent. Broken FK references also
    fail rather than being silently omitted. The caller owns the transaction.
    """
    classifications = classification_map()
    report = {}
    for name, info in classifications.items():
        table = Base.metadata.tables[name]
        if info.kind == "global" or name == "account_events":
            report[name] = {"classification": info.kind, "ownership_path": list(info.ownership_path),
                            "rows_for_user": 0, "conflicts": []}
            continue
        pred = owner_predicate(table, user_id)
        count = int(await db.scalar(select(func.count()).select_from(table).where(pred)) or 0)
        conflicts = []
        if "user_id" in table.c:
            crossed_direct = int(await db.scalar(select(func.count()).select_from(table).where(
                pred, table.c.user_id.is_not(None), table.c.user_id != int(user_id)
            )) or 0)
            if crossed_direct:
                conflicts.append(f"direct user_id disagrees with linked owner: {crossed_direct}")
        if name == "review_schedule_merge_audit":
            # An audit snapshot with missing/invalid owner cannot be safely
            # assigned to any account; prevent pretending everything was deleted.
            invalid = await db.scalar(select(func.count()).select_from(table).where(
                table.c.snapshot["user_id"].as_integer().is_(None)))
            if invalid:
                conflicts.append(f"missing snapshot.user_id: {invalid}")
        for fk in _managed_foreign_keys(table):
            parent = fk.column.table
            if classifications[parent.name].kind != "owned":
                continue
            column = fk.parent
            parent_pk = fk.column
            parent_owner = owner_predicate(parent, user_id)
            if parent.name == "coach_personas":
                # A preference may reference a shared preset, never another account\'s private card.
                from app.services.coach_persona_service import PRESETS
                parent_owner = or_(parent_owner, and_(parent.c.user_id.is_(None),
                    parent.c.source == "preset", parent.c.id.in_(PRESETS)))
            parent_ours = select(parent_pk).where(parent_pk == column, parent_owner)
            # A row connected to the target user must not link to an
            # unowned or different-owner parent. This includes dangling FKs.
            crossed = int(await db.scalar(select(func.count()).select_from(table).where(
                pred, column.is_not(None), ~column.in_(parent_ours)
            )) or 0)
            if crossed:
                conflicts.append(f"{column.name}->{parent.name}: {crossed}")
        if name == "note_links":
            # The polymorphic link_id is not a database FK. It is still
            # ownership-sensitive and must never reference a foreign user's
            # linked parent, including legacy study sessions.
            for link_type, parent_name in NOTE_LINK_PARENT_TABLES.items():
                parent = Base.metadata.tables[parent_name]
                foreign = int(await db.scalar(select(func.count()).select_from(table).where(
                    pred, table.c.link_type == link_type,
                    ~table.c.link_id.in_(
                        select(parent.c.id).where(owner_predicate(parent, user_id))
                    ),
                )) or 0)
                if foreign:
                    conflicts.append(f"polymorphic {link_type} link_id: {foreign}")
            unexpected = int(await db.scalar(select(func.count()).select_from(table).where(
                pred, table.c.link_type.notin_(tuple(NOTE_LINK_PARENT_TABLES))
            )) or 0)
            if unexpected:
                conflicts.append(f"unexpected polymorphic link_type: {unexpected}")
        if name == "output_evaluations":
            # Historical rows with both SET NULL relationships detached
            # are not eligible for blind deletion or export.
            unknown = int(await db.scalar(select(func.count()).select_from(table).where(
                table.c.user_id.is_(None),
                table.c.task_id.is_(None), table.c.material_id.is_(None),
            )) or 0)
            if unknown:
                conflicts.append(f"historical evaluations without owner: {unknown}")
        if conflicts:
            raise OwnershipError(f"{name}: " + "; ".join(conflicts))
        report[name] = {"classification": info.kind,
                        "ownership_path": list(info.ownership_path),
                        "rows_for_user": count, "conflicts": conflicts}
    return report


def audit_schema(actual_table_names: set[str] | None = None):
    classified = classification_map()
    metadata_names = set(Base.metadata.tables)
    if set(classified) != metadata_names:
        raise OwnershipError("Metadata classification incomplete")
    if actual_table_names is not None:
        # Migration table is Alembic's internal schema marker.
        missing = set(actual_table_names) - metadata_names - {"alembic_version"}
        if missing:
            raise OwnershipError(f"Unclassified physical tables: {sorted(missing)}")
    return classified


def secret_columns_without_policy() -> list[str]:
    missing = []
    for table in Base.metadata.tables.values():
        if table.name in EXPORT_EXCLUDED_TABLES or table.name in GLOBAL_TABLES:
            continue
        for column in table.c:
            name = f"{table.name}.{column.name}"
            if any(term in column.name.lower() for term in _SECRET_TERMS):
                if name not in EXPORT_DENY_COLUMNS and name not in SAFE_SENSITIVE_COLUMNS:
                    missing.append(name)
    return sorted(missing)


def redact_export_json(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: ("***" if any(secret in str(key).lower() for secret in _SECRET_TERMS)
                  else redact_export_json(v))
            for key, v in value.items()
        }
    if isinstance(value, list):
        return [redact_export_json(item) for item in value]
    return value
