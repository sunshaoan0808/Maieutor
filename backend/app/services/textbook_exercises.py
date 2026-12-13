"""Local, versioned reading of exercise sections. Never creates a graded answer key."""
from __future__ import annotations

import asyncio
import hashlib
import re
from collections import OrderedDict
from dataclasses import dataclass
from threading import Lock

from sqlalchemy import select

from app.models.material import Chapter, Material
from app.services.background_runner import material_projection_runner

_HEADING = re.compile(
    r'^(?:第[一二三四五六七八九十\d]+[章节]\s*|[\d.]+\s*)?(?:课后(?:习题|练习|思考题|作业)|'
    r'本章(?:习题|练习)|章末练习|习题|练习题?|自测题|复习题|思考题|巩固练习|'
    r'exercises?|review questions|practice problems|problems)\s*(?:[：:]|[\d.]+)?$', re.I)
_ITEM = re.compile(r'^(?:[（(]\d{1,3}[）)]|(?:第\s*)?\d{1,3}(?:[、.．)）:：]|\s*题[：:]?))\s*(?!\d+\.)')
_ANSWER = re.compile(r'(?:【?(?:参考答案|答案(?:与解析)?|解析|解答|参考解答|答案及解析)】?|answers?|solutions?)\s*[:：]?', re.I)
_STOP = re.compile(r'^(?:#{1,6}\s|第.{1,8}[章节]\s|附录|参考文献|本章小结|chapter\s+\d)', re.I)
_ASK = re.compile(r'[?？]|^(?:请|解释|判断|简述|分析|说明|计算|求|试|证明|写出|举例|比较|列出|用|describe|explain|show|find|prove|calculate)', re.I)


@dataclass(frozen=True)
class Exercise:
    prompt: str
    line: int
    reference: str = ''


def parse_exercises(text: str, title: str = '') -> tuple[Exercise, ...]:
    """Keep source order and multiline options. Stop before separate answer sections."""
    active = bool(_HEADING.fullmatch(title.strip()))
    items: list[Exercise] = []
    parts: list[str] = []
    start = 0
    seen = set()

    def finish(reference=''):
        prompt = '\n'.join(parts).strip()
        if 4 <= len(prompt) <= 1000 and prompt not in seen and _ASK.search(prompt):
            items.append(Exercise(prompt, start, reference[:400]))
            seen.add(prompt)
        parts.clear()

    for line_no, raw in enumerate(text.splitlines(), 1):
        line = raw.strip().strip('*').strip()
        if not line:
            continue
        label = line.lstrip('# ').strip('*').strip()
        if _HEADING.fullmatch(label):
            finish()
            active = True
            continue
        if not active:
            continue
        if _STOP.match(line) and not _ITEM.match(line):
            finish()
            active = False
            continue
        answer = _ANSWER.match(label)
        if answer:
            reference = label[answer.end():].strip()
            separate = not reference or bool(re.match(r'^\d+[.、]', reference))
            finish('' if separate else reference)
            if separate:
                active = False
            continue
        match = _ITEM.match(line)
        if match or ((not parts or parts[-1].endswith(('?', '？'))) and _ASK.search(line)):
            finish()
            if len(items) >= 80:
                break
            start = line_no
            line = line[match.end():].strip() if match else line
        if not parts and not match and not _ASK.search(line):
            continue
        inline = re.search(r'(?:【(?:参考答案|答案|解析)】|(?:参考答案|答案|解析|answer|solution)\s*[:：])', line, re.I)
        if inline:
            parts.append(line[:inline.start()])
            finish(line[inline.end():].lstrip('：: '))
        elif len(parts) < 16:
            parts.append(line)
    finish()
    return tuple(items[:80])


# Bounded, disposable projection: only extracted exercises, not whole book bodies.
_cache: OrderedDict[tuple, tuple[Exercise, ...]] = OrderedDict()
_lock = Lock()


def _extract(uid: int, mid: int, cid: int | None, title: str, text: str):
    key = (uid, mid, cid, title, hashlib.sha256(text.encode()).digest())
    with _lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]
    items = parse_exercises(text, title)
    with _lock:
        _cache[key] = items
        if len(_cache) > 64:
            _cache.popitem(last=False)
    return items


def prepare_exercises(uid, mid, text, *, cid=None, title=''):
    if text:
        material_projection_runner.submit(('exercises', uid, mid, cid),
            lambda: asyncio.to_thread(_extract, uid, mid, cid, title, text))


async def reading_source(db, uid, mid, cid=None):
    """Recheck ownership on every read, including cache hits and lazy PDF chapters."""
    from app.services.chapter_source import chapter_source_text, looks_like_summary
    if cid:
        stmt = (select(Material.id, Chapter.title, Chapter.content).join(Chapter, Chapter.material_id == Material.id)
                .where(Material.user_id == uid, Chapter.id == cid))
        if mid:
            stmt = stmt.where(Material.id == mid)
    elif mid:
        stmt = select(Material.id, Material.title, Material.content).where(Material.user_id == uid, Material.id == mid)
    else:
        return (), ''
    row = (await db.execute(stmt)).first()
    if not row or not row.content:
        return (), ''
    text = row.content
    if cid and (looks_like_summary(text) or text.startswith('[P.')):
        text = await chapter_source_text(db, await db.get(Material, row.id), await db.get(Chapter, cid))
    elif not cid and text.startswith('[P.'):
        from app.services.pdf_ocr_service import filter_legacy_ocr
        text = await filter_legacy_ocr(db, await db.get(Material, row.id), text)
    if not text.strip():
        return (), ''
    items = await asyncio.to_thread(_extract, uid, row.id, cid, row.title, text)
    # The reference for a question without a key must never include subsequent answers.
    introduction = []
    for line in text[:1200].splitlines():
        label = line.strip().lstrip('# ').strip('*').strip()
        if _HEADING.fullmatch(label) or _ANSWER.match(label) or re.search(r'答案[:：]|【答案】', line):
            break
        if label and not line.lstrip().startswith('#'):
            introduction.append(line)
    excerpt = ' '.join(' '.join(introduction).split())[:280]
    return items, excerpt
