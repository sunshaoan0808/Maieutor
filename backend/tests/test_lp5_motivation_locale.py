"""LP5: shared Today and Focus quote endpoint must honor browser locale."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import httpx
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.motivation import MotivationQuote, MotivationSettings
from app.models.user import User


class MotivationLocaleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.engine=create_async_engine(f"sqlite+aiosqlite:///{Path(self.temp.name)/'lp5.db'}")
        async with self.engine.begin() as db:
            await db.run_sync(Base.metadata.create_all)
        self.factory=async_sessionmaker(self.engine,expire_on_commit=False)
        factory=self.factory

        async def override():
            async with factory() as db:
                yield db
                await db.commit()
        app.dependency_overrides[get_db]=override
        async with self.factory.begin() as db:
            a=User(username="lang_a",email="lang_a@example.test",hashed_password="hash",locale="zh-CN")
            b=User(username="lang_b",email="lang_b@example.test",hashed_password="hash",locale="en-US")
            db.add_all([a,b]); await db.flush()
            self.aid,self.bid=int(a.id),int(b.id)
            db.add_all([
                MotivationQuote(user_id=self.aid,content="你比想象中更接近答案。",
                                source_type="preset",author="佚名"),
                MotivationQuote(user_id=self.aid,content="Focus on progress, not perfection.",
                                source_type="preset",author="Anonymous"),
                MotivationQuote(user_id=self.bid,content="Another user's private quote",
                                source_type="custom",author="Private"),
            ])
        self.client=httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test")

    async def asyncTearDown(self):
        await self.client.aclose()
        app.dependency_overrides.pop(get_db,None)
        await self.engine.dispose()
        self.temp.cleanup()

    def headers(self,user_id,locale=None):
        value={"Authorization":"Bearer "+create_access_token({
            "sub":str(user_id),"token_version":0
        })}
        if locale: value["X-Mnemox-Locale"]=locale
        return value

    async def test_locale_header_filters_legacy_mixed_presets_per_user(self):
        zh=await self.client.get('/api/motivation/current',
                                 headers=self.headers(self.aid,"zh-CN"))
        en=await self.client.get('/api/motivation/current',
                                 headers=self.headers(self.aid,"en-US"))
        self.assertEqual(zh.status_code,200,zh.text)
        self.assertEqual(en.status_code,200,en.text)
        self.assertEqual(zh.json()["content"],"你比想象中更接近答案。")
        self.assertEqual(en.json()["content"],"Focus on progress, not perfection.")
        self.assertNotIn("Another user's private quote",zh.text+en.text)

    async def test_older_one_language_account_receives_safe_preset_fallback(self):
        async with self.factory.begin() as db:
            user=await db.get(User,self.aid)
            # No matching English preset after removing legacy English row.
            # The request must never expose a different user's quote.
            from sqlalchemy import delete
            await db.execute(delete(MotivationQuote).where(
                MotivationQuote.user_id==self.aid,
                MotivationQuote.content=="Focus on progress, not perfection."
            ))
        response=await self.client.get('/api/motivation/current',
                                       headers=self.headers(self.aid,"en-US"))
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()["id"],0)
        self.assertFalse(any("\u4e00"<=c<="\u9fff" for c in response.json()["content"]))

    async def test_manual_custom_quote_is_never_translated_or_removed(self):
        async with self.factory.begin() as db:
            custom=MotivationQuote(
                user_id=self.aid,content="User wrote this in English",source_type="custom")
            db.add(custom); await db.flush()
            db.add(MotivationSettings(user_id=self.aid,display_mode="manual",
                                      selected_quote_id=custom.id))
        response=await self.client.get('/api/motivation/current',
                                       headers=self.headers(self.aid,"zh-CN"))
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()["content"],"User wrote this in English")


if __name__=="__main__":
    unittest.main()
