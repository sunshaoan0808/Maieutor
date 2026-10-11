"""Controlled SQL provenance fixture for selftest-core-loop.mjs; never a quality benchmark."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import timedelta
from pathlib import Path


def check_isolation(run_dir: Path) -> None:
    from sqlalchemy.engine import make_url
    from app.config import settings
    url = make_url(settings.DATABASE_URL)
    database = Path(url.database or '').resolve()
    if (os.environ.get('MNEMOX_CORE_E2E_ALLOW_SYNTHETIC_WRITES') != '1'
            or settings.ENVIRONMENT != 'test' or url.drivername != 'sqlite+aiosqlite'
            or database.parent != run_dir.resolve() or database.name != 'acceptance.db'
            or not run_dir.name.startswith('browser-')):
        raise RuntimeError('Refusing fixture outside an isolated browser acceptance database')


async def seed(username: str, run_dir: Path) -> dict:
    check_isolation(run_dir)
    if not username.startswith('core_e2e_'):
        raise RuntimeError('Only synthetic core_e2e_ accounts may receive this fixture')
    import app.models  # noqa: F401
    from sqlalchemy import select
    from app.database import async_session_maker, engine
    from app.models.user import User
    from app.models.coach import CoachPreference
    from app.models.pomodoro import Pomodoro
    from app.models.understanding import UnderstandingPreference, BehavioralHypothesis
    from app.schemas.understanding import Candidate, CandidateBatch
    from app.services.coach_action_service import create_coach_nudge
    from app.services.coach_skills.base import CoachSkillResult
    from app.services.experience_service import refresh_experiences
    from app.services.hypothesis_service import save_candidates
    from app.utils.utc import utc_now_db
    try:
        async with async_session_maker() as db:
            user = await db.scalar(select(User).where(User.username == username))
            if user is None:
                raise RuntimeError('Create the synthetic account through real HTTP first')
            if await db.get(CoachPreference, user.id) is None:
                db.add(CoachPreference(user_id=user.id, time_zone='UTC'))
            pref = await db.get(UnderstandingPreference, user.id)
            if pref is None:
                pref = UnderstandingPreference(user_id=user.id)
                db.add(pref)
            pref.analysis_enabled, pref.graph_enabled, pref.consume_enabled = True, False, True
            cutoff = utc_now_db() - timedelta(days=2)
            historical_focus = Pomodoro(user_id=user.id, time_basis='utc', record_origin='recorded',
                started_at=cutoff-timedelta(minutes=25), ended_at=cutoff,
                created_at=cutoff-timedelta(minutes=25), duration=25, planned_duration=25,
                actual_duration=25, completed=True, note='验收夹具：先画图再学习矩阵')
            db.add(historical_focus)
            await db.flush()
            live, _ = await refresh_experiences(db, user.id, now=cutoff)
            # The plan flow already created today's task/reflection. They were not
            # known at this deliberately historical discovery cutoff.
            evidence = next(row for row in live if row.source_key == f'pomodoro:{historical_focus.id}')
            candidate = Candidate(statement='验收夹具：画图后可能更容易完成矩阵任务',
                context='受控的矩阵学习情境',
                support=[{'id': evidence.id, 'version': evidence.source_version, 'quote': 'completed'}],
                unknowns=['未记录的情况未知'], next_signal='未来独立学习是否完成',
                prospective_test={'scope': [], 'outcome': {'field': 'outcome', 'op': 'eq', 'value': 'completed'},
                                  'description': '未来完成记录'})
            saved = await save_candidates(db, user.id, CandidateBatch(candidates=[candidate]),
                [evidence], cutoff=cutoff, model='controlled-browser-fixture')
            hypothesis = await db.get(BehavioralHypothesis, saved['accepted'][0])
            nudge = await create_coach_nudge(db, user.id, event_id=None,
                skill_id='restart_after_interruption', policy={},
                result=CoachSkillResult(title='验收夹具：画出一个矩阵例子', body='先试五分钟',
                    route='/pomodoro', suggested_action={'type': 'start_focus'},
                    explainability={'sources': [{'type': 'hypothesis', 'id': hypothesis.id,
                                                 'version': str(hypothesis.version)}]}))
            await db.commit()
            return {'nudge_id': nudge['id'], 'hypothesis_id': hypothesis.id,
                    'version': hypothesis.version, 'title': nudge['title']}
    finally:
        await engine.dispose()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--username', required=True)
    parser.add_argument('--run-dir', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(seed(args.username, args.run_dir)), ensure_ascii=False))
