"""Read the existing practice and objective ledgers, without creating shadow answers."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
import re

from sqlalchemy import or_, select, union_all

from app.models.chat import ChatConversation, ChatMessage
from app.models.chat_ui_block import ChatUIBlock
from app.models.coach import CoachPreference
from app.models.concept import Concept, ConceptLink
from app.models.goal import Goal, Task
from app.models.learner_model import LearnerEvidence
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, Material
from app.models.outcome import GoalOutcomePolicy
from app.models.question import Question
from app.services.outcome_question_service import outcome_question_revision
from app.utils.utc import to_db_utc


REVOKED = {'practice.revoked', 'teaching.evidence.revoked', 'evidence.revoked'}
TEACHING = {'teaching.execution.receipt', 'teaching.strategy.planned', 'teaching.posttest.verified',
            'ai.question.asked', 'classroom.question_set.submitted', 'outcome.objective_assessed'}
META = {'metacognition.calibration.pair', 'metacognition.autonomy.action',
        'metacognition.learner_output.snapshot'}


def event_scope(row: LearningEvent) -> str:
    data = row.event_data or {}
    goal = row.goal_id or data.get('goal_id')
    if goal:
        return f'goal:{goal}'
    if data.get('scope_key'):
        return str(data['scope_key'])
    for kind in ('material', 'chapter', 'conversation'):
        value = getattr(row, f'{kind}_id', None) or data.get(f'{kind}_id')
        if value:
            return f'{kind}:{value}'
    return 'account'


def event_goal(row: LearningEvent) -> int | None:
    """Old event envelopes sometimes carried only a canonical goal scope."""
    scope = event_scope(row)
    if scope.startswith('goal:') and scope[5:].isdigit():
        return int(scope[5:])
    return None


def revoked_ids(rows):
    ids = set()
    for row in rows:
        p = row.event_data or {}
        if row.event_type in REVOKED:
            keys = ('event_id', 'receipt_id', 'subsequent_event_id', 'target_event_id',
                    'attempt_id', 'pair_id', 'action_event_id', 'output_ref')
        elif p.get('revoked') is True or p.get('retracted') is True:
            ids.add(str(row.id))
            keys = ('attempt_id', 'output_ref', 'pair_id', 'action_event_id')
        else:
            continue
        ids.update(str(p[k]) for k in keys if p.get(k) is not None)
    return ids


@dataclass(frozen=True)
class EvidenceWindow:
    rows: list[LearningEvent]
    revoked: set[str]
    objectives: dict[int, dict]
    feedback: dict[int, dict] = field(default_factory=dict)


def _band(difficulty):
    return {1: 'easy', 2: 'easy', 3: 'medium', 4: 'hard', 5: 'hard'}.get(difficulty, 'unknown')


def _bank_method(question, explanation):
    """Only a keyed pair explained on the same criterion counts as contrast.

    Reject mixed/ambiguous text. A model-supplied move label never participates.
    """
    from app.services.outcome_service import objective_answer_matches

    if not re.search(r'因为|所以|条件|只有|因此|由于|意味着|\b(?:because|therefore|requires|only if)\b', explanation, re.I):
        return None
    clauses = [s.strip() for s in re.split(r'[。；;\n]|\.\s+', explanation) if s.strip()]
    matches = []
    for i, option in enumerate(question.options):
        value = re.sub(rf'^{chr(65+i)}[.、:：)）．]\s*', '', option, flags=re.I).strip()
        for j, clause in enumerate(clauses):
            if value and value in clause:
                matches.append((j, value, objective_answer_matches(question, option)))
    terms = re.findall(r'[a-zA-Z][\w.]*|[\u4e00-\u9fff]{2,}', question.content, re.ASCII)
    shared = [word for word in terms if len(word) >= 2 and word.lower() not in (
        'the', 'and', 'is', 'in', 'to', 'or', 'an', 'of', 'which', 'what') and all(word in clause for clause in clauses)]
    if not shared or not clauses:
        return None
    if len(matches) <= 1:
        if len(clauses) == 1 and not re.search(r'正例|反例|对比|对照|相比|相反|而|但是|\b(?:contrast|whereas|versus)\b', explanation, re.I):
            return 'explain_first'
        return None
    if len(matches) != 2 or len(clauses) != 2 or {m[0] for m in matches} != {0, 1}:
        return None
    if {m[2] for m in matches} != {True, False} or matches[0][1] == matches[1][1]:
        return None
    # A shared predicate from the question must actually be applied to both
    # examples, with a different polarity. Merely listing two options is not it.
    negative = [bool(re.search(r'不|未|没有|无法|\b(?:not|never|cannot)\b', re.split('[，,]', clause)[0], re.I))
                for clause in clauses]
    if all(negative[j] != keyed for j, _, keyed in matches):
        return 'contrastive_examples'
    return None


async def _shown_bank_feedback(db, uid, rows, end):
    """Rebuild from owned live sources and the immutable, actually visible feedback block."""
    from app.services.chat_question_sets import QuestionPromptV2, _bank_choice_feedback, _content_revision

    by_id = {r.id: r for r in rows if r.event_type == 'practice.answered' and r.source == 'coach_practice_feedback'
             and r.event_data.get('bank_ref')}
    shown = [r for r in rows if r.event_type == 'classroom.question_set.submitted' and r.source == 'chat_question_sets'
             and r.event_data.get('feedback_shown_at') and r.event_data.get('feedback_delivered') is True
             and (r.event_data.get('receipt') or {}).get('learning_event_id') in by_id]
    if not shown:
        return {}
    blocks = {(b.source_message_id, b.block_id): b for b in await db.scalars(select(ChatUIBlock)
        .join(ChatMessage, ChatMessage.id == ChatUIBlock.source_message_id)
        .join(ChatConversation, ChatConversation.id == ChatUIBlock.conversation_id).where(
            ChatUIBlock.user_id == uid, ChatConversation.user_id == uid, ChatConversation.is_archived.is_(False),
            ChatConversation.project_id.is_(None), ChatMessage.role == 'assistant', ChatMessage.status == 'completed',
            ChatMessage.conversation_id == ChatConversation.id,
            ChatUIBlock.source_message_id.in_({r.event_data['message_id'] for r in shown}), ChatUIBlock.version == 2))
        if b.payload.get('kind') == 'question_set' and b.payload.get('action') == 'submit_inline'}
    bank = {q.id: (q, mid, outcome_question_revision(uid, mid, content_hash, file_hash, q))
            for q, mid, content_hash, file_hash in await db.execute(select(
                Question, Material.id, Material.content_hash, Material.file_hash)
                .join(Chapter, Chapter.id == Question.chapter_id).join(Material, Material.id == Chapter.material_id)
                .where(Question.user_id == uid, Material.user_id == uid,
                       Question.id.in_({r.event_data['bank_ref']['question_id'] for r in by_id.values()})))}
    goals = {tid: (gid, bank_id or goal_mid, chapter_id)
             for tid, gid, goal_mid, chapter_id, bank_id in await db.execute(select(
                 Task.id, Goal.id, Goal.material_id, Task.chapter_id, GoalOutcomePolicy.source_material_id)
                 .select_from(Task).join(Goal, Goal.id == Task.goal_id).outerjoin(GoalOutcomePolicy, (
                     GoalOutcomePolicy.goal_id == Goal.id) & (GoalOutcomePolicy.user_id == uid))
                 .where(Goal.user_id == uid, Task.id.in_({r.event_data['bank_ref']['task_id'] for r in by_id.values()})))}
    links = {}
    for kind, target, cid in await db.execute(select(ConceptLink.target_type, ConceptLink.target_id, Concept.id)
            .join(Concept, Concept.id == ConceptLink.concept_id).where(Concept.user_id == uid,
                Concept.review_status == 'confirmed', ConceptLink.user_id == uid,
                or_((ConceptLink.target_type == 'question') & ConceptLink.target_id.in_(bank.keys()),
                    (ConceptLink.target_type == 'chapter') & ConceptLink.target_id.in_({q.chapter_id for q, _, _ in bank.values()})))):
        links.setdefault((kind, target), set()).add(cid)
    verified = {}
    for row in shown:
        p = row.event_data
        receipt = p['receipt']
        source = by_id[receipt['learning_event_id']]
        data = source.event_data
        ref = data['bank_ref']
        block = blocks.get((p['message_id'], p['block_id']))
        q, mid, revision = bank.get(ref['question_id'], (None, None, None))
        if not block or not q or block.block_id != p['block_id'] or block.conversation_id != p['conversation_id']:
            continue
        concepts = links.get(('question', q.id)) or links.get(('chapter', q.chapter_id))
        gid, bank_id, chapter_id = goals.get(ref['task_id'], (None, None, None))
        if (not source.goal_id or gid != source.goal_id or row.goal_id != source.goal_id
                or (bank_id != mid if bank_id else chapter_id != q.chapter_id)
                or source.material_id != mid or source.chapter_id != q.chapter_id or concepts != {data['concept_id']}
                or data.get('block_id') != block.block_id or data.get('block_question_id') != p.get('question_id')
                or data.get('question_message_id') != block.source_message_id or data.get('conversation_id') != block.conversation_id
                or data.get('attempt_id') != p.get('attempt_id') or receipt.get('attempt_id') != p.get('attempt_id')
                or data.get('hint_exposure') != receipt.get('hint_exposure') or data.get('answer_revealed_before_attempt')
                or revision != ref.get('revision') or q.difficulty != ref.get('difficulty')
                or receipt.get('feedback_status') != 'ready' or not isinstance(receipt.get('feedback_text'), str)):
            continue
        try:
            shown_at = to_db_utc(datetime.fromisoformat(p['feedback_shown_at']))
            prompt = QuestionPromptV2.model_validate(next((item for item in block.payload['questions']
                                                          if item['id'] == p['question_id']), None))
        except (ValueError, TypeError, KeyError):
            continue
        binding = prompt.binding
        if (not binding or binding.kind != 'summary_cited' or binding.question_revision != revision
                or binding.content_revision != _content_revision(q) or binding.question_id != q.id
                or prompt.text != q.content.strip() or prompt.text != data.get('question')
                or not row.timestamp <= shown_at <= to_db_utc(end)):
            continue
        checked = _bank_choice_feedback(q, prompt, data['user_answer'])
        explanation = checked.get('bank_explanation')
        text = receipt['feedback_text']
        if (not explanation or explanation not in text or checked['choice_match'] is not data.get('selection_correct')
                or sha256(text.encode()).hexdigest() != p.get('feedback_digest')
                or sha256(explanation.encode()).hexdigest() != ref.get('explanation_digest')):
            continue
        strategy = _bank_method(q, explanation)
        if strategy:
            verified[row.id] = dict(strategy=strategy, difficulty_band=_band(q.difficulty), task_type='discrimination',
                                    capability_id=data['concept_id'], feedback_shown_at=shown_at,
                                    source_question_id=q.id, material_id=mid)
    return verified


async def load_evidence_window(db, user_id: int, start: datetime, end: datetime, *,
                               types=TEACHING, scope_key=None, limit=None) -> EvidenceWindow:
    # The chat path shares a single bounded slice between both consumers. Filter
    # on the user/type/time index before loading JSON; no all-account history.
    kinds = types | REVOKED
    if types != {'teaching.execution.receipt'}:
        kinds = kinds | {'practice.answered'}
    bounds = (LearningEvent.user_id == user_id, LearningEvent.timestamp.between(start, end))
    newest = (LearningEvent.timestamp.desc(), LearningEvent.id.desc())
    if limit:
        # An IN + global ORDER BY can sort the entire month before applying
        # LIMIT. Take an indexed prefix per type, then select the newest IDs.
        prefixes = []
        for kind in sorted(kinds):
            prefix = select(LearningEvent.id, LearningEvent.timestamp).where(
                *bounds, LearningEvent.event_type == kind,
            ).order_by(*newest).limit(limit).subquery()
            prefixes.append(select(prefix))
        recent = union_all(*prefixes).subquery()
        ids = select(recent.c.id).order_by(recent.c.timestamp.desc(), recent.c.id.desc()).limit(limit)
        query = select(LearningEvent).where(LearningEvent.user_id == user_id, LearningEvent.id.in_(ids))
    else:
        query = select(LearningEvent).where(*bounds, LearningEvent.event_type.in_(kinds))
    # Read authorization at use time, including after a refresh or model switch.
    disabled = select(CoachPreference.user_id).where(CoachPreference.user_id == user_id, or_(
        CoachPreference.enabled.is_(False), CoachPreference.cross_conversation_enabled.is_(False)))
    query = query.where(~disabled.exists()).order_by(*newest).execution_options(populate_existing=True)
    rows = [r for r in reversed((await db.scalars(query)).all()) if isinstance(r.event_data, dict)]
    revoked = revoked_ids(rows)
    if scope_key is not None:
        rows = [r for r in rows if event_scope(r) == scope_key]
    # Before the separate independence flag, a chat model could report
    # 'none' even after giving help. Its old rubric is not a verified pass.
    rows = [r for r in rows if not (r.event_type == 'practice.answered'
            and r.source in ('coach_chat', 'coach_practice_feedback') and r.event_data.get('user_answer')
            and r.event_data.get('durable_diagnostic_allowed') and r.event_data.get('is_independent') is not False)]
    if any(r.event_data.get('assessment_version') == 'coach-practice-v3' for r in rows):
        from app.services.adaptive_teaching_service import validated_practice_events

        valid = await validated_practice_events(db, user_id, rows)
        revoked.update(str(r.id) for r in set(rows) - set(valid))
        rows = valid
    objectives = {r.id: r for r in rows if r.event_type == 'outcome.objective_assessed'
                  and r.source == 'first_party_outcome'}
    verified = {}
    if objectives:
        # The event can be ID-only. The direct projection is produced AFTER
        # ownership, scoring and no-hint validation by project_objective_outcome.
        qid = LearnerEvidence.payload['question_ref']['question_id'].as_integer()
        facts = await db.execute(select(LearnerEvidence, Question, Material.id, Material.content_hash, Material.file_hash)
            .join(Question, (Question.id == qid) & (Question.user_id == user_id))
            .join(Chapter, Chapter.id == Question.chapter_id).join(Material, Material.id == Chapter.material_id)
            .join(Concept, Concept.id == LearnerEvidence.concept_id)
            .where(Material.user_id == user_id, Concept.user_id == user_id, Concept.review_status == 'confirmed',
                LearnerEvidence.user_id == user_id,
                LearnerEvidence.source_event_id.in_(objectives.keys()),
                LearnerEvidence.evidence_category == 'direct', LearnerEvidence.evidence_type == 'answer',
                LearnerEvidence.source_type.in_(('outcome_retest', 'output_evaluation'))))
        for fact, question, mid, content_hash, file_hash in facts:
            data = fact.payload or {}
            row = objectives[fact.source_event_id]
            p = row.event_data
            ref = data.get('question_ref') or {}
            difficulty = (row.extra_metadata or {}).get('question_difficulty')
            if (data.get('independent') is not True or data.get('hint_exposure') != 'none'
                    or p.get('hint_exposure', 'none') != 'none' or p.get('answer_revealed_before_attempt')
                    or ref.get('material_id') != mid or row.material_id != mid or ref.get('chapter_id') != question.chapter_id
                    or ref.get('revision') != outcome_question_revision(user_id, mid, content_hash, file_hash, question)
                    or data.get('hint_used') or data.get('revoked') or fact.score not in (0, 1)
                    or p.get('concept_ids') != [fact.concept_id]
                    or p.get('evaluation_id') != data.get('evaluation_id')
                    or p.get('retest_id') != data.get('retest_id')):
                continue
            verified[row.id] = dict(capability_id=fact.concept_id, passed=fact.score == 1,
                                    difficulty_band=_band(difficulty) if difficulty == question.difficulty else 'unknown',
                                    source_question_id=question.id, material_id=mid,
                                    hint_exposure='none', is_independent=True, verifiable=True,
                                    outcome_type='independent_retest' if p.get('retest_id') else 'objective_answer')
    return EvidenceWindow(rows, revoked, verified, await _shown_bank_feedback(db, user_id, rows, end))


def linked_attempts(window: EvidenceWindow) -> dict[tuple, dict]:
    """Join by persisted item / message identity, never by concept or proximity."""
    by_id = {r.id: r for r in window.rows}
    formal = {(r.event_data.get('evaluation_id'), r.event_data.get('retest_id')): r
              for r in window.rows if r.id in window.objectives}
    retests = {rid: obj for (_, rid), obj in formal.items() if rid is not None}
    attempts = {}
    for row in window.rows:
        p = row.event_data
        if row.event_type != 'classroom.question_set.submitted' or row.source != 'chat_question_sets':
            continue
        receipt = p.get('receipt') or {}
        if (receipt.get('committed') is not True or receipt.get('status') != 'submitted'
                or receipt.get('question_id') != p.get('question_id') or receipt.get('attempt_id') != p.get('attempt_id')):
            continue
        key = (p.get('conversation_id'), p.get('message_id'), p.get('block_id'), p.get('question_id'), p.get('attempt_id'))
        if not all(key) or key in attempts:
            continue
        source = formal.get((receipt.get('evaluation_id'), receipt.get('retest_id')))
        if not source and receipt.get('credited_retest_id'):
            source = retests.get(receipt['credited_retest_id'])
        if not source:
            source = by_id.get(receipt.get('learning_event_id'))
        facts = {}
        if source and event_scope(source) == event_scope(row):
            if source.id in window.objectives:
                facts = window.objectives[source.id]
            elif source.event_type == 'practice.answered' and source.event_data.get('attempt_id') == p.get('attempt_id'):
                facts = window.feedback.get(row.id, {})
        attempts[key] = {**facts, 'attempt_id': p.get('attempt_id'), 'attempted_at': row.timestamp,
                          'attempt_event_id': source.id if source else row.id,
                          'hint_exposure': receipt.get('hint_exposure', 'unknown'),
                          'revoked': (str(row.id) in window.revoked or p.get('revoked') is True
                                      or bool(source and str(source.id) in window.revoked)),
                          'scope_key': event_scope(row), 'goal_id': row.goal_id}
    return attempts
