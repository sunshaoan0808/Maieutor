"""内部验收：给活跃用户签只读 token，用于配图接口验证。

只读保证：token 仅含 sub/token_version，无写权限 claim；仅供本地验证，不纳入生产部署。
"""
import asyncio
from datetime import timedelta, datetime, timezone

from sqlalchemy import select

from app.auth import create_access_token
from app.database import async_session_maker
from app.models.user import User

async def main():
    async with async_session_maker() as db:
        res = await db.execute(select(User).where(User.is_active.is_(True)).order_by(User.id).limit(2))
        for u in res.scalars().all():
            tok = create_access_token(
                {"sub": str(u.id), "token_version": int(getattr(u, "token_version", 0) or 0)},
                expires_delta=timedelta(minutes=5),
            )
            exp = datetime.now(timezone.utc) + timedelta(minutes=5)
            print(f"USER {u.id} {getattr(u, 'email', '?')} TOK {tok}")
            print(f"  expires at {exp.isoformat()}")

asyncio.run(main())