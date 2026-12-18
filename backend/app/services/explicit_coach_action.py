"""Literal, single-command requests and replies from coach tool receipts.

Recognition is not authorization. The turn selects enabled tools, validates the
owner and dispatches the call; this module neither runs tools nor writes data.
"""
from __future__ import annotations

import re
import unicodedata

from pydantic import ValidationError

from app.i18n import t
from app.services.tool_registry import COACH_DRAFT_TOOLS, COACH_READ_TOOLS
from app.services.web_search import citation_url


_COMMAND = re.compile(
    r'(?:(?:请你?|麻烦你?|请?帮我|你帮我)[ \t]*|please +)?(?:'
    r'(?P<remember>记住|remember)|'
    r'(?P<create_note>(?:记|写|创建)(?:一条|一篇|一个|个)?(?:笔记|灵感)|(?:take|create|make|save|write) a note)|'
    r'(?P<search_notes>在我的笔记[中里]搜索|(?:查|搜索)(?:我的)?笔记|search my notes)|'
    r'(?P<search_materials>在我的资料[中里]搜索|(?:查|搜索)(?:我的)?资料|search my (?:study )?materials)|'
    r'(?P<web_search>联网搜索|上网搜索|search the web|web search)'
    r')[ \t]*(?(create_note)[:：,，]|[:：])[ \t]*', re.I,
)
_PREFERENCE = re.compile(r'(?:我(?:更?喜欢|偏好)|I (?:like|prefer|love) +)[ \t]*', re.I)
# A single plain phrase, with optional final punctuation. In particular, no
# quotes, code, second command separator, question mark or embedded newline.
_PHRASE = re.compile(r'(?:[\w \t+*/#%＝=、·()（）\-]|(?<=[a-zA-Z0-9])\.(?=[a-zA-Z0-9]))+[。.！!]?')
_VETO = re.compile(
    r'(?:不(?:要|用|必|需要|想|许|准|再)?|无需|勿|(?<![区识类特个])别|禁止)(?:再|帮我|给我)?'
    r'(?:记住|记下|记笔记|记|搜|搜索|查|存|保存|写|执行|喜欢|偏好)|'
    r'(?:^|[\s，,；;])不(?:是|喜欢|偏好)|取消|算了|'
    r'如果|假如|假设|比如|例如|可能|也许|或者|还是|是否|能否|能不能|会不会|对不对|有没有|怎么|如何|什么|为何|'
    r'示例|例句|原话|转述|翻译|改写|模拟|(?:只是|仅作|仅供)(?:测试|演示|举例)|'
    r'(?:他|她|有人|老师|用户|我)说|[吗呢嘛吧]\)?$|帮我|请你|顺便|然后|同时|再查|再搜|记住|记下|'
    r'记笔记|写笔记|查资料|查笔记|联网|上网|(?:^|并|且|再)(?:搜索|总结|保存|记录|创建|回答)|'
    r'\b(?:no|not|never|dont|skip|cancel|stop|without|if|suppose|maybe|or|whether|how|what|why|'
    r'can you|could you|would you|please|said|asked|translate|rewrite|pretend|for example|just a test|'
    r'then|also|remember|save|create|take a note|and search)\b', re.I,
)
_REFERENCE = re.compile(
    r'刚才|刚刚|上面|上述|上次|上文|同上|之前的|[这那]一?[段条个种句些]|^它$|'
    r'\b(?:above|previous|this|that|these|those|the same|my notes|my materials)\b|^it$', re.I,
)


def explicit_coach_action(message: str) -> tuple[str, dict] | None:
    """Extract only literal arguments. An uncertain or invalid request falls through."""
    text = message.strip()
    command = _COMMAND.match(text)
    if not command or not command.lastgroup:
        return None
    name = command.lastgroup
    value = text[command.end():]
    if not _PHRASE.fullmatch(value):
        return None
    subject = value.rstrip('。！!.').strip()
    if name == 'remember':
        preference = _PREFERENCE.match(subject)
        if not preference or len(text) > 1000:  # The durable evidence window.
            return None
        subject = subject[preference.end():]
    subject = unicodedata.normalize('NFKC', subject)  # Veto only; never rewrite arguments.
    if not any(c.isalnum() for c in subject) or _REFERENCE.search(subject) or _VETO.search(subject):
        return None

    if name == 'remember':
        # A stable fact key keeps changed preferences behind the conflict and
        # rejection gates. Never create a new key from a hash of the value.
        args = {'key': 'learning_preference', 'category': 'preference', 'value': value}
    elif name == 'create_note':
        args = {'title': value[:120], 'content': value}
    else:
        args = {'query': value}
    spec = COACH_DRAFT_TOOLS.get(name) or COACH_READ_TOOLS[name]
    try:
        spec.arguments.model_validate(args)
    except ValidationError:
        return None
    return name, args


def _text(value: object, limit: int = 120) -> str:
    """Bound an untrusted excerpt to a single, literal Markdown line."""
    if not isinstance(value, str):
        return ''
    text = ' '.join(value.split())
    if len(text) > limit:
        text = text[:limit] + '…'
    return re.sub(r'([\\`*_\[\]<>~|$])', r'\\\1', text)


def _has_id(item: dict) -> bool:
    return type(item.get('id')) is int and item['id'] > 0


_SEARCH_LABELS = {'search_notes': '笔记', 'search_materials': '资料', 'web_search': '网页'}


def _search_reply(name: str, result: dict, locale: str) -> str:
    label = t(_SEARCH_LABELS[name], locale)
    web = name == 'web_search'
    hits = result.get('results' if web else 'items')
    failed = t('{label}检索失败，未收到可核实的结果。', locale, label=label)
    if not isinstance(hits, list) or result.get('status') not in (None, 'ok', 'success', 'completed'):
        return failed
    if not hits:
        return t('本次没有检索到相关{label}。', locale, label=label)
    lines = []
    for item in hits:
        if not isinstance(item, dict) or item.get('error'):
            continue
        title = _text(item.get('title'), 80)
        if web:
            url = citation_url(item.get('url'))
            if not url:
                continue
            cite = f'[{title}](<{url}>)' if title else f'<{url}>'
            excerpt = _text(item.get('snippet'))
        else:
            if item.get('source_type') not in (None, 'note' if name == 'search_notes' else 'material'):
                continue
            source = _text(item.get('source'), 80)
            ref = f'{label} #{item["id"]}' if _has_id(item) else ''
            excerpt = _text(item.get('content_preview') or item.get('excerpt'))
            if not (title or excerpt) or not (ref or source):
                continue
            cite = ' · '.join(filter(None, (ref, title, source)))
        lines.append(f'- {cite}' + (f'：{excerpt}' if excerpt else ''))
        if len(lines) == 5:
            break
    return '\n'.join(lines) if lines else failed


def explicit_action_reply(name: str, result: dict, locale: str = 'zh-CN') -> str:
    """Report the dispatcher's business outcome, never just transport success."""
    if not isinstance(result, dict) or result.get('tool', name) != name:
        return t('无法核实本次操作结果。', locale)
    status = result.get('status')
    if status in ('disabled', 'not_executed', 'skipped') or result.get('error') == 'web_search_disabled':
        return t('本次未执行。', locale)
    if (result.get('error') or result.get('ok') is False or result.get('success') is False
            or status in ('failed', 'error', 'timeout')):
        return t('检索失败，请稍后重试。' if name in _SEARCH_LABELS else '操作失败，无法确认保存结果。', locale)
    if name in _SEARCH_LABELS:
        return _search_reply(name, result, locale)
    if name == 'remember':
        review = result.get('review_status')
        if status == 'already_saved_or_rejected' or review in ('superseded', 'ignored', 'inaccurate'):
            return t('本次未新增记忆。', locale)
        value = _text(result.get('value'))
        if _has_id(result) and value:
            if status == 'auto_remembered' and review == 'confirmed':
                return t('已保存记忆：{value}', locale, value=value)
            if status == 'needs_confirmation' and review == 'staged':
                return t('记忆待确认：{value}', locale, value=value)
    if (name in ('create_goal_tasks', 'add_daily_plan_items') and result.get('intent') == name
            and _has_id(result) and status == 'pending' and result.get('payload')):
        return t('草案已准备好，确认后才会保存。', locale)
    if name == 'create_note' and result.get('intent') == name and _has_id(result):
        payload = result.get('payload')
        if status == 'pending' and isinstance(payload, dict):
            title = _text(payload.get('title'))
            if title:
                return t('笔记草案《{title}》待确认，确认后才会保存。', locale, title=title)
        if status == 'dismissed':
            return t('草案已取消，本次未新增笔记。', locale)
        outcome = result.get('result')
        if status == 'confirmed' and isinstance(outcome, dict) and outcome.get('status') == 'created':
            created = outcome.get('created')
            note = created.get('note') if isinstance(created, dict) else None
            if isinstance(note, dict) and _has_id(note):
                return t('已保存笔记 #{id}：{title}', locale, id=note['id'], title=_text(note.get('title')))
    return t('无法核实本次操作结果。', locale)
