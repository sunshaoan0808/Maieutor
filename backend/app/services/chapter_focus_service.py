"""Phase 2 T2.3 single-chapter focused context builder for Coach conversations.

Guarantees:
  1. Strict context isolation: ONLY loads the active chapter (or sub-chapter) content,
     lazily extracting its PDF page range on demand (< 3s) without loading the whole book.
  2. Global orientation anchor: prepends a <= 350-char whole-book positioning anchor
     (book title, chapter index, previous/next chapter names, AI route rationale).
  3. Separate chapter evidence from optional study-mode defaults and lesson notes.
"""
from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.chat import ChatConversation, ChatMessage
from app.models.concept import Concept, ConceptEdge, ConceptLink
from app.models.learning_event import LearningEvent
from app.models.material import Chapter, ChapterLearningState, Material
from app.services.chapter_source import chapter_passage, chapter_source_text
from app.services.learning_intent import is_resume_utterance
from app.services.material_service import MaterialService
from app.services.material_workspace_service import material_route, next_route_chapter
from app.utils.error_safety import safe_exception_summary
from app.utils.prompt_safety import wrap_untrusted_context

logger = logging.getLogger(__name__)

_MAX_CHAPTER_CONTEXT_CHARS = 18_000


async def _chapter_connection(db, uid, chapter_id, concept_id, excerpt, query):
    """One confirmed relationship in this passage, not an inference about mastery."""
    if not isinstance(concept_id, int) or not excerpt:
        return ''
    prior = aliased(Concept)
    rows = await db.execute(select(Concept.name, prior.name, ConceptEdge.edge_type)
        .select_from(Concept).join(ConceptLink, ConceptLink.concept_id == Concept.id)
        .join(ConceptEdge, ConceptEdge.to_concept_id == Concept.id)
        .join(prior, prior.id == ConceptEdge.from_concept_id)
        .where(Concept.id == concept_id, Concept.user_id == uid, Concept.review_status == 'confirmed',
               ConceptLink.user_id == uid, ConceptLink.target_type == 'chapter', ConceptLink.target_id == chapter_id,
               ConceptEdge.user_id == uid, ConceptEdge.review_status == 'confirmed',
               ConceptEdge.edge_type.in_(('prerequisite_of', 'related_to')),
               prior.user_id == uid, prior.review_status == 'confirmed', prior.id != concept_id)
        .order_by(ConceptEdge.edge_type, ConceptEdge.confidence.desc(), ConceptEdge.id).limit(8))
    candidates = [(target, name, kind) for target, name, kind in rows
                  if target in excerpt and name in excerpt and len(name) <= 48 and len(target) <= 48]
    if not candidates:
        return ''
    target, name, kind = next((r for r in candidates if r[1] in query), candidates[0])
    relation = '是以下概念的前提' if kind == 'prerequisite_of' else '与以下概念相关'
    return f'{name} {relation}：{target}'


async def _answered_point(db, uid, chapter, text, move):
    """Carry one grounded distinction into teaching, never a missing solution or raw answer."""
    if (not isinstance(move, dict) or move.get('evidence_tier') != 'L1'
            or not isinstance(move.get('basis_event_id'), int) or move.get('needs_clarification')):
        return None
    disputed = move.get('target_contradicted_points') or []
    if move.get('move') == 'fade_support' and move.get('target_uncovered_points'):
        status = 'covered'
    elif move.get('move') in ('contrastive_examples', 'prerequisite_probe') and disputed:
        status = 'contradicted'
    else:
        return None
    from app.services.chapter_lesson import lesson_personalization_enabled
    if not await lesson_personalization_enabled(db, uid):
        return None
    event = await db.scalar(select(LearningEvent.event_data).where(
        LearningEvent.user_id == uid, LearningEvent.id == move['basis_event_id'],
        LearningEvent.source == 'coach_chat', LearningEvent.event_type == 'practice.answered',
        LearningEvent.chapter_id == chapter.id, LearningEvent.material_id == chapter.material_id))
    if (not isinstance(event, dict) or event.get('revoked') or event.get('retracted')
            or not event.get('durable_diagnostic_allowed')
            or event.get('concept_id') != move.get('concept_id')
            or not all(isinstance(event.get(k), int) for k in ('user_message_id', 'conversation_id'))
            or not all(isinstance(event.get(k), str) and event[k] for k in ('user_answer', 'reference_quote'))
            or event['reference_quote'] not in text):
        return None
    original = await db.scalar(select(ChatMessage.content).join(ChatConversation).where(
        ChatMessage.id == event['user_message_id'], ChatMessage.role == 'user', ChatMessage.status == 'completed',
        ChatConversation.id == event['conversation_id'], ChatConversation.user_id == uid,
        ChatConversation.is_archived.is_(False), ChatConversation.project_id.is_(None),
        ChatConversation.chapter_id == chapter.id, ChatConversation.material_id == chapter.material_id))
    if not original or event['user_answer'] not in ' '.join(original.split()):
        return None
    for point in event.get('rubric_points') or ():
        if not isinstance(point, dict) or point.get('status') != status or point.get('downgraded_reason'):
            continue
        if status == 'contradicted' and point.get('point_id') not in disputed:
            continue
        label = point.get('label')
        if isinstance(label, str) and 2 <= len(label) <= 100 and label in event['reference_quote']:
            return status, label
    return None


async def build_chapter_focus_context(
    db: AsyncSession,
    *,
    user_id: int,
    chapter_id: int,
    study_mode: Optional[str] = None,
    is_opening_turn: bool = False,
    focus_query: str = '',
    session_focus_query: str = '',
    include_teaching: bool = True,
    teaching_move: dict | None = None,
    explanation_scope: str = '',
) -> Optional[dict[str, Any]]:
    """Load strictly focused context for one chapter bound to a conversation."""
    owned = (select(Chapter, Material)
             .join(Material, Chapter.material_id == Material.id)
             .where(Chapter.id == int(chapter_id), Material.user_id == int(user_id)))
    row = (await db.execute(owned)).first()
    if row is None:
        return None

    chapter, material = row
    sibling_query = (
        select(Chapter.id, Chapter.title, Chapter.parent_id)
        .where(
            Chapter.material_id == int(material.id),
            Chapter.parent_id == chapter.parent_id,
        )
        .order_by(Chapter.order_index.asc(), Chapter.id.asc())
    )
    siblings = list((await db.execute(sibling_query)).all())
    pos_idx = next((i for i, ch in enumerate(siblings) if int(ch.id) == int(chapter.id)), 0)
    prev_title = siblings[pos_idx - 1].title if pos_idx > 0 else "无（本书起始章）"
    next_title = siblings[pos_idx + 1].title if pos_idx + 1 < len(siblings) else "无（本书末章）"

    # Persist the new foreground target before extraction. A scheduler failure
    # must not prevent the foreground request from loading its chapter.
    try:
        from app.services.chapter_prep_service import schedule_chapter_prefetch
        await schedule_chapter_prefetch(db, int(material.id), int(chapter.id), user_id=int(user_id))
    except Exception as exc:
        await db.rollback()
        logger.warning("章节预取调度失败: %s", safe_exception_summary(exc))
        await db.refresh(material)
        await db.refresh(chapter)

    # Lazily extract ONLY this chapter's PDF pages / slice on demand.
    subchapters: list[dict[str, Any]] = []
    is_scanned = False
    try:
        extracted = await MaterialService(db).ensure_chapter_content(
            int(material.id), int(chapter.id), user_id=int(user_id)
        )
        subchapters = list(extracted.get("subchapters") or [])
        is_scanned = bool(extracted.get("is_scanned"))
    except Exception as exc:
        logger.warning("章节聚焦懒提取降级 chapter=%s: %s", chapter_id, safe_exception_summary(exc))

    # Extraction releases its read transaction before PDF work, expiring both
    # entities even for a cache hit. Recheck ownership before rendering them.
    current = (await db.execute(owned.execution_options(populate_existing=True))).first()
    if current is None:
        return None
    chapter, material = current
    # Even on extraction failure, never fall back to a raw legacy summary.
    chapter_text = await chapter_source_text(db, material, chapter)
    is_scanned = is_scanned or chapter.content_status == "scanned"
    is_ocr = (material.file_type or "").lower().lstrip(".") == "pdf" and chapter_text.startswith("[P.")
    ocr_status = None
    if is_ocr:
        from app.services.pdf_ocr_service import ocr_projection_status
        ocr_status = ocr_projection_status(
            chapter_text, page_start=chapter.page_start or 1,
            page_end=chapter.page_end or chapter.page_start,
        )

    # 1. Whole-book positioning anchor (strictly <= 350 chars).
    page_span = (
        f"（第 {chapter.page_start}–{chapter.page_end} 页）"
        if chapter.page_start and chapter.page_end
        else ""
    )
    anchor_lines = [
        f"所属资料：《{material.title}》（第 {pos_idx + 1}/{max(1, len(siblings))} 节）",
        f"当前聚焦章节：{chapter.title}{page_span}",
        f"原书目录（非学习记录）上一章：{prev_title} ｜ 下一章：{next_title}",
    ]
    if chapter.parent_id is None:
        route = material_route(material, siblings)
        successor = next_route_chapter(material, siblings, chapter.id, route=route)
        anchor_lines.append(f'学习路线下一主干：{successor.title if successor else "无"}')
        if route['generated_by'] == 'ai':
            reason = next((s['reason'] for s in route['steps'] if s['chapter_id'] == chapter.id), '')
            if reason:
                anchor_lines.append(f'路线定位：{reason[:120]}')
    book_anchor = "\n".join(anchor_lines)[:350]

    # Defaults never spend a second question or imply a completed assessment.
    mode = (study_mode or "free").strip().lower()
    if not chapter_text.strip() or not include_teaching:
        mode_instruction = ''
    elif mode == "guided":
        mode_instruction = (
            "【当前模式：从头带我学（零基础）】\n"
            + (
                "用大白话讲清眼前的关系；只有需要看整体结构时才用导图，不因开场而展示。"
                if is_opening_turn
                else "从当前节点继续，一次用大白话讲透一个关系。"
            )
        )
    elif mode == "diagnostic":
        mode_instruction = (
            "【当前模式：我学过，直接测漏】\n"
            + (
                "如需测漏，可就本章一个关键区别出一道题，等学员作答再讲评。"
                if is_opening_turn
                else "先回应实际作答，跳过已经说清的步骤，针对有依据的缺口作对比讲解。"
            )
        )
    else:
        mode_instruction = (
            "【当前模式：单章聚焦精读】\n"
            "- 严格围绕当前章节内容答疑与精讲；如需解释与其他章节的联系，仅用全书定位锚点点到为止，不要展开无关章节。\n"
        )

    # 3. Assemble strict single-chapter body.
    sections: list[str] = [
        "[单章聚焦学习上下文]",
        "[全书定位锚点]",
        book_anchor,
        "[/全书定位锚点]",
    ]
    if not chapter_text.strip():
        sections.append('[本章没有可读正文] 不要按章节标题、摘要或导图推测原文或出题。')
    fallback = session_focus_query
    if not fallback and len(chapter_text) > 2000 and is_resume_utterance(focus_query):
        from app.services.chapter_lesson import lesson_personalization_enabled
        if await lesson_personalization_enabled(db, user_id):
            state = ChapterLearningState
            active_source = select(ChatConversation.id).where(
                ChatConversation.id == state.last_conversation_id, ChatConversation.user_id == user_id,
                ChatConversation.chapter_id == chapter.id, ChatConversation.material_id == material.id,
                ChatConversation.project_id.is_(None), ChatConversation.is_archived.is_(False)).exists()
            stop = await db.scalar(select(state.current_stop_point).where(
                state.user_id == user_id, state.chapter_id == chapter.id,
                state.last_conversation_id.is_(None) | active_source))
            if stop:
                fallback = stop[:300]
    excerpt = await chapter_passage(db, user_id, chapter.id, chapter_text, focus_query,
                                    fallback_queries=(fallback,))
    cue = None
    notes: list[str] = []
    if chapter_text.strip() and include_teaching:
        # Put the evidence before optional maps and lesson notes: the chapter
        # fragment may be clipped from the end under a small system budget.
        notes.append(
            '课堂主线：从最近停点接续，一次讲透一个关系。学员正常作答、查词和阻塞理解的前置问题要当场回应。'
            '非必要且跨度大的追问，说明为什么可以稍后再讲，点明与后续内容的关系，带回刚才这一步；'
            '没有真实标记不要声称已记录。用户明确要转向或现在深入时尊重选择。'
            '临时小窗不代表主课换题。教案只是建议，最新断点、时间限制、暂停、直接回答和复测约束优先。'
        )
        try:
            from app.services.chapter_lesson import lesson_context
            from app.services.side_thread_service import parked_for_chapter
            async with db.begin_nested():
                cue = await _answered_point(db, user_id, chapter, chapter_text, teaching_move)
                lesson = await lesson_context(db, user_id, material, chapter, chapter_text,
                                              current_message=focus_query, passage=excerpt)
                parked = await parked_for_chapter(db, user_id, chapter) if is_opening_turn else ''
            if lesson:
                notes.extend([
                    '只选仍适用的一步，用教材核对。可省略预备问题和图解，不重复出图或把预设检验当成绩。', lesson,
                ])
            if parked:
                notes.extend(['下面是以前暂缓的问题，讲到对应概念时用作例子，自然接回，不另加任务。', parked])
            try:
                from app.services.material_distillation_service import (
                    content_hash as _focus_distill_hash,
                    format_chapter_distillation_for_prompt,
                    get_verified_book_distillation,
                    get_verified_chapter_distillation,
                    queue_book_background_chapters,
                    queue_chapter_distillation,
                )
                async with db.begin_nested():
                    is_indep_focus = teaching_move in ('independent_check', 'independent_evidence_check')
                    ch_hash = _focus_distill_hash(chapter_text) if len(chapter_text) >= 40 else None
                    book_distill = await get_verified_book_distillation(db, user_id, int(material.id))
                    if book_distill and book_distill.get('summary_index'):
                        book_lines = [
                            "[全书认知骨架参考（望远镜视野，细则以本章原文为准）]",
                            str(book_distill['summary_index'])[:450],
                        ]
                        bpayload = book_distill.get('payload') or {}
                        mm_names = [
                            f"{m.get('name', '')}（{m.get('when_to_use', '')[:64]}）"
                            for m in (bpayload.get('mental_models') or [])[:12]
                            if isinstance(m, dict) and m.get('name')
                        ]
                        if mm_names:
                            book_lines.append("核心心智模型：" + "；".join(mm_names))
                        chains = [str(x).strip() for x in (bpayload.get('concept_chain') or [])[:16] if str(x).strip()]
                        if chains:
                            book_lines.append("跨章因果主链：\n- " + "\n- ".join(chains))
                        notes.append("\n".join(book_lines))
                    ch_distill = await get_verified_chapter_distillation(
                        db, user_id, int(chapter.id), expected_source_hash=ch_hash
                    )
                    if ch_distill:
                        formatted_ch = format_chapter_distillation_for_prompt(
                            ch_distill, independent=is_indep_focus, max_chars=6000,
                        )
                        if formatted_ch:
                            notes.append(
                                "[本章已核验知识边界卡片（显微镜视野，严守前提与不可推出边界）]\n"
                                + formatted_ch
                            )
                    if not is_indep_focus:
                        from app.services.exam_distillation_service import retrieve_relevant_exam_context
                        exam_ctx = await retrieve_relevant_exam_context(
                            db, user_id, int(material.id),
                            query_text=f"{chapter.title} {chapter_text[:600]}",
                            max_chars=750, max_files=2,
                        )
                        if exam_ctx and any(src.get("distilled") for src in (exam_ctx.get("sources") or [])):
                            notes.append(
                                "[同目录真题命题套路与陷阱参考（仅作讲授提醒，不代替正文）]\n"
                                + str(exam_ctx.get("excerpt") or "")[:750]
                            )
                    if len(chapter_text) >= 40:
                        await queue_chapter_distillation(
                            db, user_id, int(material.id), int(chapter.id),
                            source_hash_val=ch_hash or "",
                            priority=0,
                        )
                        await queue_book_background_chapters(
                            db, user_id, int(material.id),
                            exclude_chapter_ids=(int(chapter.id),),
                        )
            except Exception:
                pass
        except Exception as exc:
            logger.warning('Chapter teaching notes unavailable: %s', type(exc).__name__)
    if include_teaching and chapter.mindmap_source and chapter.mindmap_source.strip():
        notes.append(
            "[本章已有细粒度思维导图]\n"
            + wrap_untrusted_context(
                "本章导图源码", chapter.mindmap_source[:3000], source=f"chapter:{chapter.id}:mindmap"
            )
            + "\n[/本章已有细粒度思维导图]"
        )
    if include_teaching and subchapters:
        sub_list = "\n".join(
            f"- {sub['title']}" + (f" (P.{sub['page_start']}-{sub['page_end']})" if sub.get("page_start") else "")
            for sub in subchapters[:12]
        )
        notes.append(f"[本章已自动拆分的子小节]\n{sub_list}\n[/本章已自动拆分的子小节]")

    if is_scanned and not chapter_text.strip():
        sections.append(
            "[扫描版 PDF 提示] 当前章节页码未检测到可选文字层（纯图片扫描版）。"
            "请提醒学习者可直接截图粘贴当前学习页到对话中（或上传带文字层 PDF / Markdown），你再结合图片内容逐节精讲。"
        )
    elif chapter_text.strip():
        label = "本章 OCR 转写（未经核对）" if is_ocr else "本章精读原文"
        if is_ocr and (ocr_status == "partial" or chapter.content_status == "partial"
                       or chapter_text != chapter.content):
            sections.append("[仅部分页面识别成功] 限于所列页码讲解，不要推断缺页内容；可重试识别缺页。")
        if '\n…\n' in excerpt and excerpt not in chapter_text:
            sections.append('未能唯一定位。以下仅为分隔的首尾概览，不可跨省略处引用或猜测指定段落、页码。')
        elif excerpt != chapter_text:
            sections.append('以下为本章局部摘录，不能据此推断未包含的内容。原文没有对应依据时说明缺失，不推断页码。')
        annotations = []
        if (isinstance(teaching_move, dict) and teaching_move.get('concept_id')
                and explanation_scope in ('connect', 'repair', 'deep')
                and teaching_move.get('move') not in ('independent_check', 'pause', 'spaced_transfer')):
            link = ''
            try:
                async with db.begin_nested():
                    link = await _chapter_connection(db, user_id, chapter.id, teaching_move['concept_id'], excerpt, focus_query)
            except Exception as exc:
                logger.warning('Chapter connection unavailable: %s', type(exc).__name__)
            if link:
                sections.append('下列关联仅供选用。若能解释当前疑问，说明前后两步怎样相连；不能据此推断学员不会。')
                annotations.append(f'知识关联（非原文）：{link}')
        if cue and cue[1] in excerpt:
            if cue[0] == 'covered':
                sections.append('先前回答已涉及所标要点，避免重复索取；未提及不代表不会。以本轮纠正为准。')
                marker = '已涉及的教材要点'
            else:
                sections.append('先前回答与所标要点可能有分歧。只对照这一处，若本轮已说清则跳过，不当作成绩。')
                marker = '待辨别的教材要点'
            annotations.append(f'{marker}：{cue[1]}')
        if annotations:
            excerpt = '\n'.join([*annotations, '原文：', excerpt])
        sections.append(
            f"[{label}]\n"
            + wrap_untrusted_context(
                f"{label}：{chapter.title}",
                excerpt,
                source=f"material:{material.id}#chapter:{chapter.id}",
                max_chars=_MAX_CHAPTER_CONTEXT_CHARS,
            )
            + f"\n[/{label}]"
        )
    else:
        sections.append("[缺少可读章节原文] 请提示补充本章正文，勿把导图或摘要当作原文引用或出题。")
    source_block = '\n'.join([*sections, '[/单章聚焦学习上下文]'])
    # Standalone callers retain the combined block. Chat budgets each part
    # separately and only names tools actually enabled on that provider.
    default_mode = mode_instruction.strip()
    if default_mode and is_opening_turn and mode in ('guided', 'diagnostic'):
        tool = 'present_mindmap' if mode == 'guided' else 'present_question_set'
        default_mode += f'工具可用时可调用 `{tool}`。'

    return {
        "material_id": int(material.id),
        "material_title": material.title,
        "chapter_id": int(chapter.id),
        "chapter_title": chapter.title,
        "page_start": chapter.page_start,
        "page_end": chapter.page_end,
        "is_scanned": is_scanned,
        "source_block": source_block,
        "mode_block": mode_instruction.strip(),
        "lesson_block": "\n".join(notes),
        "prompt_block": "\n".join(filter(None, [source_block, default_mode, *notes])),
        "detected_material": {
            "id": int(material.id),
            "title": material.title,
            "chapter_id": int(chapter.id),
            "chapter_title": chapter.title,
            "pages": (
                list(range(int(chapter.page_start), min(int(chapter.page_end or chapter.page_start) + 1, int(chapter.page_start) + 6)))
                if chapter.page_start
                else []
            ),
        },
    }
