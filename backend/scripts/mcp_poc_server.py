"""Isolated, disposable MCP PoC server for real ChatGPT testing.

This server never opens the normal Mnemox database. It uses its own SQLite file,
a single synthetic user, and synthetic learning data. It intentionally uses the
MCP development identity mode and must not be used as a production deployment.
"""
from __future__ import annotations

import json
import os
from html import escape
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
import app.models  # noqa: F401 - register all tables
from app.mcp.server import mount_mcp, mcp_lifespan
from app.models.chat import ChatConversation, ChatMessage
from app.models.concept import Concept
from app.models.external_chat import ExternalChatSession, ExternalChatTurn
from app.models.learner_model import UserConceptState
from app.models.learning_event import LearningEvent
from app.models.material import Material
from app.models.memory import UserMemory
from app.models.note import Note
from app.models.user import User
from app.utils.utc import utc_now_db

POC_USER_ID = 1
POC_DB = Path(os.environ.get("MCP_POC_DB", "/tmp/mnemox-mcp-poc.sqlite3")).expanduser().resolve()
RESET = os.environ.get("MCP_POC_RESET", "false").lower() in {"1", "true", "yes"}


def _csv_env(name: str, default: list[str]) -> list[str]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return [item.strip() for item in raw.split(",") if item.strip()]


class PocConfig(SimpleNamespace):
    def validate_mcp_settings(self):
        if not self.MCP_ENABLED or not self.MCP_DEV_NO_AUTH or self.MCP_DEV_USER_ID != POC_USER_ID:
            raise ValueError("PoC server requires the isolated development identity")
        return self


config = PocConfig(
    ENVIRONMENT="development",
    MCP_ENABLED=True,
    MCP_DEV_NO_AUTH=True,
    MCP_DEV_USER_ID=POC_USER_ID,
    MCP_ALLOWED_HOSTS=_csv_env(
        "MCP_POC_ALLOWED_HOSTS",
        ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*"],
    ),
    MCP_ALLOWED_ORIGINS=_csv_env(
        "MCP_POC_ALLOWED_ORIGINS",
        [
            "http://127.0.0.1:*",
            "http://localhost:*",
            "https://chatgpt.com",
            "https://chat.openai.com",
        ],
    ),
    MCP_MAX_REQUEST_BYTES=2097152,
)

engine = create_async_engine(f"sqlite+aiosqlite:///{POC_DB.as_posix()}", future=True)
sessions = async_sessionmaker(engine, expire_on_commit=False)


async def _seed() -> None:
    async with sessions() as db:
        existing = await db.get(User, POC_USER_ID)
        if existing is not None:
            return
        now = utc_now_db()
        user = User(
            id=POC_USER_ID,
            username="mcp_poc_user",
            email="mcp-poc@example.invalid",
            hashed_password="poc-only-no-login",
            is_active=True,
        )
        db.add(user)
        await db.flush()

        materials = [
            Material(
                user_id=POC_USER_ID,
                title="小岛经济学：储蓄、资本与生产率",
                file_type="md",
                content_status="extracted",
                content=(
                    "书名：小岛经济学。PoC 验证码：ISLAND5821。这个验证码不属于原书，只用于验证是否真的从 Mnemox 读取。"
                    "核心理解：长期消费能力的提升要先建立在生产率提高之上。"
                    "储蓄并不等于资源闲置，它可以让当前资源从消费转向资本形成，例如工具、设备和生产能力，"
                    "从而提升未来产出。真实储蓄支持的信贷，与单纯扩大货币和信用并不是同一回事。"
                ),
            ),
            Material(
                user_id=POC_USER_ID,
                title="富爸爸穷爸爸：资产、负债与现金流",
                file_type="md",
                content_status="extracted",
                content=(
                    "书名：富爸爸穷爸爸。PoC 验证码：RICH7314。这个验证码不属于原书，只用于验证是否真的从 Mnemox 读取。"
                    "核心理解：判断资产与负债时，重点看它如何影响个人现金流，而不是只看名称或价格。"
                    "财务素养强调读懂收入、支出、资产和负债之间的关系，并逐步积累能产生正向现金流的资产。"
                    "工作不只是为了工资，也可以为了学习销售、会计、投资和经营等能力。"
                ),
            ),
            Material(
                user_id=POC_USER_ID,
                title="小狗钱钱：目标、储蓄与行动系统",
                file_type="md",
                content_status="extracted",
                content=(
                    "书名：小狗钱钱。PoC 验证码：DOG2468。这个验证码不属于原书，只用于验证是否真的从 Mnemox 读取。"
                    "核心理解：把模糊的赚钱愿望转成具体目标，并通过梦想清单、可视化、成功记录和固定储蓄形成行动系统。"
                    "重点不是一次做出完美投资，而是先养成稳定储蓄和管理金钱的习惯，再逐步学习让钱产生收益。"
                ),
            ),
        ]
        db.add_all(materials)

        notes = [
            Note(
                user_id=POC_USER_ID,
                title="三本财商书学习笔记（PoC）",
                content=(
                    "笔记核验标记：NOTE7319；该标记是 Mnemox PoC 人工加入，不属于任何一本书。"
                    "小岛经济学：我已经理解了‘先提高生产率，长期消费才有基础’，但对通胀、政府支出和信用扩张之间的关系还需要继续梳理。"
                    "富爸爸穷爸爸：我基本能用现金流方向区分资产和负债，下一步想把这个框架用于现实购买决策。"
                    "小狗钱钱：我理解了目标可视化、成功日记和固定储蓄的作用，但还没有形成稳定执行习惯。"
                ),
                tags=json.dumps(["财商", "小岛经济学", "富爸爸穷爸爸", "小狗钱钱", "PoC"], ensure_ascii=False),
                note_type="review",
            )
        ]
        db.add_all(notes)

        memories = [
            UserMemory(
                user_id=POC_USER_ID,
                memory_key="finance_books_learning_checkpoint",
                memory_value=(
                    "当前财商阅读进度：富爸爸穷爸爸的资产/负债现金流判断掌握较好；"
                    "小岛经济学对储蓄和资本形成已有基础理解，但宏观部分仍需复习；"
                    "小狗钱钱的行动方法理解了但执行不稳定。记忆核验标记：MEM2046。"
                ),
                category="learning_checkpoint",
                confidence=0.94,
                status="active",
                review_status="confirmed",
                memory_type="semantic",
                source_type="poc_seed",
                source_id="finance-books-v1",
                last_seen_at=now,
            )
        ]
        db.add_all(memories)

        island = Concept(
            user_id=POC_USER_ID,
            name="储蓄与资本形成（小岛经济学）",
            name_normalized="储蓄与资本形成（小岛经济学）",
            description="储蓄把一部分当前资源释放出来，用于资本形成和提高未来生产率。",
            source="manual",
            review_status="confirmed",
        )
        rich = Concept(
            user_id=POC_USER_ID,
            name="资产与负债的现金流判断（富爸爸穷爸爸）",
            name_normalized="资产与负债的现金流判断（富爸爸穷爸爸）",
            description="从个人现金流方向理解资产与负债，而不是只按物品名称分类。",
            source="manual",
            review_status="confirmed",
        )
        dog = Concept(
            user_id=POC_USER_ID,
            name="目标与固定储蓄（小狗钱钱）",
            name_normalized="目标与固定储蓄（小狗钱钱）",
            description="把财富目标具体化，并通过固定储蓄、成功记录和持续行动建立习惯。",
            source="manual",
            review_status="confirmed",
        )
        db.add_all([island, rich, dog])
        await db.flush()

        db.add_all([
            UserConceptState(
                user_id=POC_USER_ID,
                concept_id=island.id,
                mastery_estimate=62.0,
                confidence=0.79,
                forgetting_risk=0.41,
                attempt_count=3,
                correct_count=2,
                hint_count=1,
                mastery_dimensions={"core_idea": 0.78, "macro_application": 0.46},
                common_error_type="容易把消费增长本身当成长期增长的原因，而忽略生产率与资本形成",
                last_evidence_at=now - timedelta(hours=3),
                reliability=0.82,
                model_version="poc-seed-v2",
                explanation_summary={"basis": "synthetic finance-book PoC seed"},
            ),
            UserConceptState(
                user_id=POC_USER_ID,
                concept_id=rich.id,
                mastery_estimate=84.0,
                confidence=0.90,
                forgetting_risk=0.18,
                attempt_count=5,
                correct_count=4,
                hint_count=0,
                mastery_dimensions={"definition": 0.92, "cashflow_application": 0.86},
                common_error_type="偶尔会按物品名称判断资产，而不是先看现金流",
                last_evidence_at=now - timedelta(hours=2),
                reliability=0.91,
                model_version="poc-seed-v2",
                explanation_summary={"basis": "synthetic finance-book PoC seed"},
            ),
            UserConceptState(
                user_id=POC_USER_ID,
                concept_id=dog.id,
                mastery_estimate=51.0,
                confidence=0.71,
                forgetting_risk=0.55,
                attempt_count=2,
                correct_count=1,
                hint_count=1,
                mastery_dimensions={"method_understanding": 0.72, "execution": 0.31},
                common_error_type="理解方法但执行连续性不足",
                last_evidence_at=now - timedelta(hours=1),
                reliability=0.76,
                model_version="poc-seed-v2",
                explanation_summary={"basis": "synthetic finance-book PoC seed"},
            ),
        ])

        db.add_all([
            LearningEvent(
                user_id=POC_USER_ID,
                event_type="chat.learning_checkpoint",
                event_category="interaction",
                source="poc_seed",
                dedupe_key="mcp-poc-finance-books-v2",
                event_data={
                    "topic": "财商阅读",
                    "result": "富爸爸框架掌握较好；小岛经济学宏观部分需复习；小狗钱钱执行习惯需加强",
                },
                timestamp=now - timedelta(minutes=30),
            )
        ])
        await db.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    if RESET and POC_DB.exists():
        POC_DB.unlink()
    POC_DB.parent.mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await _seed()
    async with mcp_lifespan(app, config, sessions):
        yield
    await engine.dispose()


app = FastAPI(title="Mnemox MCP PoC", lifespan=lifespan)
mount_mcp(app, config, sessions)


@app.get("/health")
async def health():
    return {"ok": True, "mode": "isolated-mcp-poc"}


@app.get("/poc-info")
async def poc_info():
    async with sessions() as db:
        user = await db.get(User, POC_USER_ID)
        count = len((await db.scalars(select(Concept).where(Concept.user_id == POC_USER_ID))).all())
    return {
        "mode": "isolated-mcp-poc",
        "synthetic_user": bool(user),
        "synthetic_concepts": count,
        "mcp_path": "/api/mcp",
        "warning": "Synthetic disposable test data only; do not use as production auth.",
    }

async def _sync_snapshot() -> list[dict]:
    async with sessions() as db:
        mappings = (await db.scalars(
            select(ExternalChatSession)
            .where(ExternalChatSession.user_id == POC_USER_ID)
            .order_by(ExternalChatSession.id.desc())
        )).all()
        payload: list[dict] = []
        for mapping in mappings:
            conversation = None
            messages = []
            turns = []
            if mapping.conversation_id is not None:
                conversation = await db.get(ChatConversation, mapping.conversation_id)
                messages = (await db.scalars(
                    select(ChatMessage)
                    .where(ChatMessage.conversation_id == mapping.conversation_id)
                    .order_by(ChatMessage.id)
                )).all()
                turns = (await db.scalars(
                    select(ExternalChatTurn)
                    .where(ExternalChatTurn.external_session_row_id == mapping.id)
                    .order_by(ExternalChatTurn.sequence_no)
                )).all()
            by_turn: dict[str, dict[str, str]] = {}
            for message in messages:
                key = str(message.turn_id or '')
                by_turn.setdefault(key, {})[str(message.role)] = str(message.content or '')
            payload.append({
                'mapping_id': mapping.id,
                'provider': mapping.provider,
                'external_session_id': mapping.external_session_id,
                'conversation_id': mapping.conversation_id,
                'conversation_title': conversation.title if conversation is not None else None,
                'status': mapping.status,
                'last_synced_at': mapping.last_synced_at.isoformat() if mapping.last_synced_at else None,
                'turn_count': len(turns),
                'message_count': len(messages),
                'turns': [
                    {
                        'sequence_no': turn.sequence_no,
                        'internal_turn_id': turn.internal_turn_id,
                        'fingerprint': turn.turn_fingerprint,
                        'sync_status': turn.sync_status,
                        'user': by_turn.get(turn.internal_turn_id, {}).get('user', ''),
                        'assistant': by_turn.get(turn.internal_turn_id, {}).get('assistant', ''),
                    }
                    for turn in turns
                ],
            })
        return payload


@app.get('/poc-sync.json')
async def poc_sync_json():
    return {
        'mode': 'isolated-mcp-poc',
        'synthetic_user': 'mcp_poc_user',
        'sessions': await _sync_snapshot(),
    }


@app.get('/poc-sync', response_class=HTMLResponse)
async def poc_sync_page():
    rows = await _sync_snapshot()
    sections: list[str] = []
    for item in rows:
        turns_html: list[str] = []
        for turn in item['turns']:
            turns_html.append(
                '<div class="turn">'
                + '<div class="turn-head">Turn %s · %s · %s</div>' % (turn['sequence_no'], escape(turn['sync_status']), escape(turn['internal_turn_id']))
                + '<div><b>USER</b><pre>%s</pre></div>' % escape(turn['user'])
                + '<div><b>ASSISTANT</b><pre>%s</pre></div>' % escape(turn['assistant'])
                + '</div>'
            )
        sections.append(
            '<section>'
            + '<h2>Conversation %s</h2>' % (item['conversation_id'] or '-')
            + '<div class="meta"><b>OpenAI session:</b> <code>%s</code></div>' % escape(item['external_session_id'])
            + '<div class="meta"><b>Title:</b> %s</div>' % escape(str(item['conversation_title'] or '-'))
            + '<div class="meta"><b>Status:</b> %s · <b>Turns:</b> %s · <b>Messages:</b> %s</div>' % (
                escape(item['status']), item['turn_count'], item['message_count'])
            + '<div class="meta"><b>Last sync:</b> %s</div>' % escape(str(item['last_synced_at'] or '-'))
            + ''.join(turns_html)
            + '</section>'
        )
    body = ''.join(sections) if sections else '<div class="empty">还没有同步到任何 ChatGPT 会话。先在 ChatGPT 中 @Mnemox 发一条消息，Mnemox 会调用 sync_conversation 补齐聊天记录。</div>'
    html = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Mnemox MCP PoC Sync Inspector</title>
<style>
body{font-family:system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;max-width:980px;margin:32px auto;padding:0 18px;background:#f7f7f8;color:#1f2328}
h1{margin-bottom:6px}.hint{color:#666;margin-bottom:24px}section{background:#fff;border:1px solid #ddd;border-radius:14px;padding:18px;margin:18px 0}
.meta{margin:6px 0;color:#444}code{word-break:break-all}.turn{border-top:1px solid #eee;margin-top:16px;padding-top:16px}.turn-head{font-size:13px;color:#777;margin-bottom:10px}
pre{white-space:pre-wrap;word-break:break-word;margin:6px 0 14px;background:#f6f8fa;border-radius:8px;padding:12px}b{font-size:12px;color:#666}.empty{background:#fff;border:1px dashed #bbb;border-radius:12px;padding:24px;color:#666}
</style></head><body>
<h1>Mnemox MCP PoC 同步查看</h1>
<div class="hint">这里只展示隔离 PoC 的合成测试用户数据，不连接正式 Mnemox 数据库。刷新页面即可看最新同步结果。</div>
__BODY__
</body></html>"""
    return HTMLResponse(html.replace('__BODY__', body))
