"""M6 user-owned journal endpoints without any live app or user account."""
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.user import User
from app.models.coach_sleep import CoachJournalEntry
from app.routers.coach import delete_journal_entry, list_journal_entries


@pytest.mark.asyncio
async def test_journal_list_and_delete_never_cross_accounts():
    import app.models  # noqa: F401
    engine = create_async_engine('sqlite+aiosqlite:///:memory:')
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as db:
            own = User(id=701, username='sleep_journal_a', email='sleep_journal_a@example.org', hashed_password='fake')
            other = User(id=702, username='sleep_journal_b', email='sleep_journal_b@example.org', hashed_password='fake')
            db.add_all([own, other])
            db.add_all([
                CoachJournalEntry(user_id=701, local_date=date(2026,11,12), body='Own journal', evidence_refs=[], mode='template'),
                CoachJournalEntry(user_id=702, local_date=date(2026,11,12), body='Other journal', evidence_refs=[], mode='template'),
            ])
            await db.commit()
            mine = await list_journal_entries(limit=30, offset=0, db=db, current_user=own)
            assert mine['total'] == 1
            assert mine['items'][0]['body'] == 'Own journal'
            assert 'Other journal' not in str(mine)
            stranger = await db.scalar(select(CoachJournalEntry).where(CoachJournalEntry.user_id == 702))
            with pytest.raises(HTTPException) as raised:
                await delete_journal_entry(journal_id=stranger.id, db=db, current_user=own)
            assert raised.value.status_code == 404
            assert await db.get(CoachJournalEntry, stranger.id) is not None
            own_row = await db.scalar(select(CoachJournalEntry).where(CoachJournalEntry.user_id == 701))
            assert (await delete_journal_entry(journal_id=own_row.id, db=db, current_user=own))['deleted'] is True
            assert await db.get(CoachJournalEntry, own_row.id) is None
            remaining = await list_journal_entries(limit=30, offset=0, db=db, current_user=other)
            assert remaining['total'] == 1
            assert remaining['items'][0]['body'] == 'Other journal'
    finally:
        await engine.dispose()
