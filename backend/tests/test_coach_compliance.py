from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from unittest.mock import patch
import httpx
import pytest
from test_coach_personas import world
from app.main import app
from app.auth import create_access_token
from app.models.chat import ChatConversation, ChatMessage
from app.models.coach_notice import CoachNoticeState
from app.models.goal import Goal, Task
from app.models.question import ReviewSchedule
from app.models.progress import OutputEvaluation
from app.services.coach_compliance_service import daily_chat_seconds, dependency_notice_due, acknowledge_dependency_notice
from app.services.account_data_graph import audit_ownership

NOW = datetime(2026,11,11,23)

async def messages(db, uid, start, minutes, *, role="user", status="completed", parallel=False):
    row = ChatConversation(user_id=uid,title="compliance")
    db.add(row); await db.flush()
    db.add_all([ChatMessage(conversation_id=row.id,role=role,status=status,content="x",
        created_at=start+timedelta(minutes=value)) for value in range(0,minutes+1,15)])
    await db.flush()
    if parallel:
        await messages(db,uid,start,minutes)

def test_local_midnight_union_and_idle_gaps():
    utc=timezone.utc; zone=ZoneInfo("Asia/Shanghai")
    start=datetime(2026,11,10,15,50,tzinfo=utc)
    totals=daily_chat_seconds([start,start,start+timedelta(minutes=15),start+timedelta(hours=2)],
        start=start,end=start+timedelta(hours=3),zone=zone)
    assert list(totals.values()) == [600,300]
    assert sum(totals.values()) == 900

def test_dst_day_is_split_at_real_local_midnight():
    zone=ZoneInfo("America/New_York")
    start=datetime(2026,11,1,3,55,tzinfo=timezone.utc)
    totals=daily_chat_seconds([start,start+timedelta(minutes=15)],
        start=start,end=start+timedelta(minutes=15),zone=zone)
    assert list(totals.values()) == [300,600]

@pytest.mark.asyncio
@pytest.mark.parametrize("minutes,expected",[(240,False),(255,True)])
async def test_strict_single_day_threshold_no_parallel_double_count(world,minutes,expected):
    await messages(world.db,world.a.id,NOW-timedelta(hours=6),minutes,parallel=True)
    assert await dependency_notice_due(world.db,world.a.id,now=NOW) is expected

@pytest.mark.asyncio
@pytest.mark.parametrize("minutes,days,expected",[(120,7,False),(135,6,False),(135,7,True)])
async def test_seven_consecutive_local_days(world,minutes,days,expected):
    for offset in range(days):
        await messages(world.db,world.a.id,NOW.replace(hour=8)-timedelta(days=offset),minutes)
    assert await dependency_notice_due(world.db,world.a.id,now=NOW) is expected

@pytest.mark.asyncio
@pytest.mark.parametrize("kind",["task","review","evaluation"])
async def test_new_owned_learning_evidence_suppresses_notice(world,kind):
    uid=world.a.id
    await messages(world.db,uid,NOW-timedelta(hours=6),255)
    assert await dependency_notice_due(world.db,uid,now=NOW)
    if kind=="task":
        goal=Goal(user_id=uid,title="学习");world.db.add(goal);await world.db.flush()
        world.db.add(Task(goal_id=goal.id,title="练习",status="completed",completed_at=NOW-timedelta(hours=1)))
    elif kind=="review":
        world.db.add(ReviewSchedule(user_id=uid,item_type="chapter",item_id=1,last_review_at=NOW-timedelta(hours=1)))
    else:
        world.db.add(OutputEvaluation(user_id=uid,created_at=NOW-timedelta(hours=1),score=50))
    await world.db.flush()
    assert not await dependency_notice_due(world.db,uid,now=NOW)

@pytest.mark.asyncio
async def test_foreign_assistant_failed_messages_and_foreign_evidence_are_excluded(world):
    await messages(world.db,world.b.id,NOW-timedelta(hours=6),255)
    await messages(world.db,world.a.id,NOW-timedelta(hours=6),255,role="assistant")
    await messages(world.db,world.a.id,NOW-timedelta(hours=6),255,status="failed")
    assert not await dependency_notice_due(world.db,world.a.id,now=NOW)
    await messages(world.db,world.a.id,NOW-timedelta(hours=6),255)
    world.db.add(OutputEvaluation(user_id=world.b.id,created_at=NOW,score=100))
    await world.db.flush()
    assert await dependency_notice_due(world.db,world.a.id,now=NOW)

@pytest.mark.asyncio
async def test_previous_heavy_day_next_open_and_user_timezone(world):
    # This is Nov 11 in Shanghai but Nov 10 in UTC.
    now=datetime(2026,11,11,1)
    await messages(world.db,world.a.id,datetime(2026,11,10,17),255)
    assert await dependency_notice_due(world.db,world.a.id,now=now,time_zone="Asia/Shanghai")
    assert await dependency_notice_due(world.db,world.a.id,now=now+timedelta(days=1),time_zone="Asia/Shanghai")

@pytest.mark.asyncio
async def test_readonly_due_ack_once_per_seven_days_and_account_ownership(world):
    uid=world.a.id
    await messages(world.db,uid,NOW-timedelta(hours=6),255)
    for _ in range(2): assert await dependency_notice_due(world.db,uid,now=NOW)
    assert await world.db.get(CoachNoticeState,uid) is None
    assert await acknowledge_dependency_notice(world.db,uid,now=NOW)
    assert not await acknowledge_dependency_notice(world.db,uid,now=NOW)
    assert not await dependency_notice_due(world.db,uid,now=NOW+timedelta(days=6,hours=23))
    later=NOW+timedelta(days=7)
    await messages(world.db,uid,later-timedelta(hours=6),255)
    assert await dependency_notice_due(world.db,uid,now=later)
    assert await acknowledge_dependency_notice(world.db,uid,now=later)
    assert not await acknowledge_dependency_notice(world.db,world.b.id,now=later)
    report=await audit_ownership(world.db,uid)
    assert report["coach_notice_states"]["rows_for_user"] == 1

@pytest.mark.asyncio
async def test_api_readonly_field_and_claim(world):
    headers={"Authorization":"Bearer "+create_access_token({"sub":str(world.a.id)})}
    await messages(world.db,world.a.id,NOW-timedelta(hours=6),255)
    with patch("app.services.coach_compliance_service.utc_now_db",return_value=NOW):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            response=await client.get("/api/coach/preferences",headers=headers)
            assert response.status_code == 200
            assert response.json()["dependency_notice_due"] is True
            assert await world.db.get(CoachNoticeState,world.a.id) is None
            claimed=await client.post("/api/coach/notices/dependency/ack",headers=headers)
            assert claimed.json() == {"show":True}
            assert (await client.post("/api/coach/notices/dependency/ack",headers=headers)).json() == {"show":False}
            assert (await client.get("/api/coach/preferences",headers=headers)).json()["dependency_notice_due"] is False
