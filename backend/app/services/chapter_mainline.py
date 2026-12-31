"""Shared, conservative detour policy for chapter chat and temporary questions."""
from __future__ import annotations

import re

from sqlalchemy import select

from app.i18n import user_locale
from app.models.chat import ChatConversation, ChatMessage, ChatTurn
from app.models.material import Chapter, ChapterLearningState, Material
from app.services.material_workspace_service import material_route


_ASIDE = re.compile(r'顺便|题外话|扯远|拓展一下|延伸一下|另外想|好奇一下|先记下|以后再讲|\b(?:btw|by the way|off.topic|tangent|save for later)\b', re.I)
_BROAD = re.compile(r'系统[地性]?(?:学|讲|介绍)|从头到尾|从零开始|全部(?:讲|学)|一并讲|一口气|详细讲|深入讲|展开讲|讲透|讲完|都讲|所有.{0,12}(?:方法|原理|细节)|\b(?:deep dive|in detail|everything about|from scratch)\b', re.I)
_DIRECT = re.compile(r'现在就|现在[要先]?讲|现在深入|一定要|就想先|先不学|先停|切换到|改学|换个话题|直接回答|不要暂存|别暂存|\b(?:right now|switch to|change topic|answer directly)\b', re.I)
_NEEDED = re.compile(r'卡住|看不懂|不理解|没听懂|前置|先修|这一步|为什么这里|必须先|不懂.{0,12}(?:没法|无法)|\b(?:stuck|prerequisite|blocking|this step)\b', re.I)
_LOOKUP = re.compile(r'什么意思|是什么|什么是|缩写|全称|怎么读|翻译|查词|一句话|简单说|区别|\b(?:what is|define|translate|briefly)\b', re.I)
_PREFIX = re.compile(r'^\s*(?:第\s*[一二三四五六七八九十百\d]+\s*[章课节]|chapter\s+\d+|[\d.]+)[:：、.\s-]*', re.I)


# Provider-free replies have a single app-owned diagnostics payload. Keep these
# turns visible without treating them as lesson progress or new sticking points.
PARKED_TURN = '{"chapter_detour":true}'


def teaching_message():
    return ~select(ChatTurn.id).where(ChatTurn.id == ChatMessage.turn_id,
        ChatTurn.conversation_id == ChatMessage.conversation_id,
        ChatTurn.context_diagnostics == PARKED_TURN).correlate(ChatMessage).exists()


def _topic(title):
    return _PREFIX.sub('', title).casefold().strip()


def _mentions(title, question):
    topic = _topic(title)
    if len(topic) >= 3 and topic in question:
        return True
    # A named concept such as “KV Cache” in “KV Cache 友好的上下文”.
    phrases = re.findall(r'[a-z][a-z0-9_-]*(?: +[a-z][a-z0-9_-]*)+|[\u4e00-\u9fff]{4,}', topic)
    return any(phrase in question for phrase in phrases)


async def chapter_detour(db, uid, mid, cid, question):
    """Return a server-bound marker, never infer a tangent just from low token overlap."""
    q = question.strip().casefold()
    broad = _BROAD.search(q)
    aside = _ASIDE.search(q)
    if (not cid or not mid or len(q) > 360 or '\n' in q or not (aside or broad)
            or _DIRECT.search(q) or _NEEDED.search(q) or (_LOOKUP.search(q) and not broad)):
        return None
    material = (await db.execute(select(Material.title, Material.dynamic_roadmap_json).where(
        Material.user_id == uid, Material.id == mid))).first()
    if not material:
        return None
    chapters = (await db.execute(select(Chapter.id, Chapter.title, Chapter.parent_id).where(
        Chapter.material_id == mid).order_by(Chapter.order_index, Chapter.id))).all()
    current = next((ch for ch in chapters if ch.id == cid), None)
    if not current or _mentions(current.title, q):
        return None
    order = [s['chapter_id'] for s in material_route(material, chapters)['steps']]
    if current.parent_id:
        order = [ch.id for ch in chapters if ch.parent_id == current.parent_id]
    if cid not in order:
        return None
    later = set(order[order.index(cid) + 1:])
    matches = [ch for ch in chapters if ch.id in later and _mentions(ch.title, q)]
    target = matches[0] if len(matches) == 1 else None
    if not target and not (aside and broad or re.search(r'题外话|先记下|以后再讲|off.topic|save for later', q)):
        return None
    stop = await db.scalar(select(ChapterLearningState.current_stop_point).where(
        ChapterLearningState.user_id == uid, ChapterLearningState.chapter_id == cid))
    checkpoint = stop or current.title
    # Only echo a plain chapter label; internal handoff prose may contain private diagnostics.
    def label(title):
        return re.sub(r'[`\[\]<>*_#\r\n]', '', title)[:60]
    if (await user_locale(db, uid)).startswith('en'):
        note = f'I saved this for “{label(target.title)}”.' if target else 'I saved this question for later.'
        note += f' Let’s finish “{label(current.title)}” first.'
    else:
        note = f'这个问题我记在「{label(target.title)}」了。' if target else '这个问题我先记下了。'
        note += f'这里先不展开，我们先把「{label(current.title)}」讲透。'
    return dict(material_id=mid, source_chapter_id=cid, target_chapter_id=target.id if target else None,
                target_title=target.title if target else None, checkpoint=checkpoint, note=note)


async def main_detour(db, uid, conversation, body, selected_skill, manual_ids):
    if (not conversation or not conversation.chapter_id or conversation.is_archived or conversation.project_id
            or selected_skill or manual_ids or body.action or body.image_data or body._resume_source_turn_id
            or body.steer_redirect or body.chat_mode not in ('normal', 'coach')):
        return None
    marker = await chapter_detour(db, uid, conversation.material_id, conversation.chapter_id, body.message)
    if marker:
        # A fresh conversation has no active teaching thread to interrupt.
        anchor = (await db.execute(select(ChatMessage.id, ChatMessage.content).where(
            ChatMessage.conversation_id == conversation.id, ChatMessage.role == 'assistant',
            ChatMessage.status == 'completed', teaching_message()).order_by(ChatMessage.id.desc()).limit(1))).first()
        if anchor:
            last = (anchor.content or '').strip().split('\n')[-1].strip()
            if re.fullmatch(r'[^`<>\[\]。？?!！]{4,84}[?？]', last):
                marker['note'] += '\n\n' + last
                marker['checkpoint'] = last
            return {**marker, 'anchor': anchor.id}
    return None


async def side_chapter(db, uid, thread):
    from app.services.side_thread_service import extract_return_checkpoint
    if thread.conversation_id:
        conv = await db.scalar(select(ChatConversation).where(ChatConversation.user_id == uid,
            ChatConversation.id == thread.conversation_id, ChatConversation.is_archived.is_(False),
            ChatConversation.project_id.is_(None)))
        if conv and conv.chapter_id and (not thread.material_id or thread.material_id == conv.material_id):
            return conv.material_id, conv.chapter_id
    elif thread.material_id:
        anchor = str(extract_return_checkpoint(thread).get('main_question_id') or '')
        if re.fullmatch(r'chapter:\d+', anchor):
            return thread.material_id, int(anchor.split(':')[1])
    return None, None
