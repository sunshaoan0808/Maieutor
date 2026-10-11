"""Read-only, explicitly provisional context for chat and Coach."""
import json
from app.config import settings
from app.models.understanding import UnderstandingPreference
from app.services.experience_service import live_experiences
from app.services.graphiti_episode_service import search_episode_memory
from app.services.hypothesis_context_service import select_hypothesis_context
from app.services.context_policy import request_for_user
from app.utils.prompt_safety import wrap_untrusted_context


async def understanding_context(db, user_id, query='上次学习的卡点、尝试与结果、近期变化', *, request=None):
    pref = await db.get(UnderstandingPreference, user_id)
    if not settings.UNDERSTANDING_ENABLED or not pref or not pref.consume_enabled:
        return {}
    preference_revision = pref.revision
    memory = await search_episode_memory(db, user_id, query)
    pref = await db.get(UnderstandingPreference, user_id, populate_existing=True)
    if not pref or not pref.consume_enabled or pref.revision != preference_revision:
        return {}
    if request is None:
        request = await request_for_user(db, user_id, query)
    live, incomplete = await live_experiences(db, user_id, now=request.now)
    hypotheses, corrections = [], []
    diagnostics = {}
    if pref.analysis_enabled:
        hypotheses, corrections, diagnostics = await select_hypothesis_context(db, user_id, live, request)
    pref = await db.get(UnderstandingPreference, user_id, populate_existing=True)
    if not pref or not pref.consume_enabled or pref.revision != preference_revision:
        return {}
    return {'hypotheses': hypotheses, 'user_corrections': corrections, 'continuous_memory': memory,
        'selection': diagnostics, 'incomplete_sources': sorted(incomplete),
        'instruction': '仅作阶段性估计；引用来源并区分事实、用户自述和猜测。反例、缺失和已尝试结果须保留。reference_only 或未知条件的判断仅供回顾，不能直接用于当前安排。图不可用时说明当前为 SQL 记录回退。不得自动改变任务、确认事实或更新掌握度。'}


async def understanding_prompt(db, user_id, query='上次学习的卡点、尝试与结果、近期变化'):
    context = await understanding_context(db, user_id, query)
    if not context:
        return ''
    return '\n\n' + wrap_untrusted_context('阶段性理解与连续经历（估计，不是永久特性）',
        json.dumps(context, ensure_ascii=False), source='understanding_sql_validated', max_chars=12000)
