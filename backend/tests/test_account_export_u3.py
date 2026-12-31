"""U3 exported archive, ownership boundaries, duration/retention, and URL guard."""
from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.auth import create_access_token
from app.database import Base, get_db
from app.main import app
from app.models.account_export import AccountExport
from app.models.material import Material
from app.models.note import Note, NoteLink
from app.models.goal import Goal
from app.models.user import User
from app.models.memory import UserMemory
from app.models.coach import CoachPreference
from app.models.coach_persona import CoachPersona
from app.models.coach_persona_preview import CoachPersonaPreviewUsage
from app.models.coach_notice import CoachNoticeState
from app.services.coach_persona_service import ensure_preset_personas
from app.models.chat import ChatConversation, ChatTurn
from app.services.account_export import run_export_job, cleanup_exports, safe_upload_path
from app.services.account_data_graph import OwnershipError
from app.utils.utc import utc_now_db


class ExportTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name)
        self.old_dir = os.environ.get("MNEMOX_DATA_DIR")
        os.environ["MNEMOX_DATA_DIR"] = str(self.path / 'data')
        (self.path / 'data/uploads').mkdir(parents=True)
        self.engine = create_async_engine(f'sqlite+aiosqlite:///{self.path}/db.sqlite',
                                          connect_args={"timeout": 25})
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        factory = self.sessions
        async def override():
            async with factory() as db:
                try:
                    yield db
                    await db.commit()
                except Exception:
                    await db.rollback()
                    raise
        app.dependency_overrides[get_db] = override
        self.patcher = patch('app.routers.account.account_export_runner.submit')
        self.mock_submit = self.patcher.start()
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        async with self.sessions.begin() as db:
            u1 = User(username='Alpha_Export', email='alpha-export@example.com', hashed_password='hash')
            u2 = User(username='Beta_Export', email='beta-export@example.com', hashed_password='hash')
            db.add_all([u1,u2])
            await db.flush()
            self.ids = [int(u1.id), int(u2.id)]
            await ensure_preset_personas(db)
            for owner in (u1, u2):
                db.add(CoachNoticeState(user_id=owner.id, dependency_ack_at=utc_now_db()))
                db.add(CoachPersonaPreviewUsage(user_id=owner.id, local_date=utc_now_db().date(), fingerprint="test", calls=1))
            db.add_all([CoachPersona(id=f"voice-{user.id}", user_id=user.id, source="custom",
                name=marker, card={"identity": marker, "api_key": "test-only-credential"})
                for user, marker in ((u1, "owner-voice"), (u2, "foreign-voice"))])
            await db.flush()
            db.add_all([CoachPreference(user_id=u1.id, persona_id=f"voice-{u1.id}"),
                        CoachPreference(user_id=u2.id, persona_id="calm-tutor")])
            for user, marker, count in ((u1, "owner-context", 5), (u2, "foreign-context", 9)):
                conv = ChatConversation(user_id=user.id, title=marker)
                db.add(conv)
                await db.flush()
                db.add(UserMemory(user_id=user.id, memory_key=marker, memory_value=marker,
                    recall_count=count, last_recalled_at=utc_now_db()))
                db.add(ChatTurn(id=marker, user_id=user.id, conversation_id=conv.id,
                    request_hash="x", status="completed", updated_at=utc_now_db(),
                    context_diagnostics=json.dumps({"marker": marker})))
            db.add_all([
                Note(user_id=u1.id, title="A:/?<>", content="secret learning explanation", tags='["AI"]'),
                Note(user_id=u1.id, title="A:/?<>", content="another note", tags='["B"]'),
                Note(user_id=u2.id, title="B Only", content="another user's confidential notes"),
                Material(user_id=u1.id, title="PDF", file_path=str(self.path/'data/uploads/source.pdf')),
                Material(user_id=u2.id, title="B Private file", file_path=None),
            ])
        (self.path/'data/uploads/source.pdf').write_bytes(b'%PDF-test-user-A-source')
        (self.path/'data/uploads/images'/str(self.ids[0])).mkdir(parents=True)
        (self.path/'data/uploads/images'/str(self.ids[0])/'diagram.png').write_bytes(b'user-A-image')

    async def asyncTearDown(self):
        self.patcher.stop()
        await self.client.aclose()
        app.dependency_overrides.pop(get_db, None)
        await self.engine.dispose()
        if self.old_dir is None:
            os.environ.pop('MNEMOX_DATA_DIR', None)
        else:
            os.environ['MNEMOX_DATA_DIR'] = self.old_dir
        self.temp.cleanup()

    def auth(self, user_id):
        token = create_access_token({"sub": str(user_id), "token_version": 0})
        return {"Authorization": "Bearer " + token}

    async def request_and_run(self, user_id):
        response = await self.client.post('/api/account/export', headers=self.auth(user_id))
        self.assertEqual(response.status_code, 202, response.text)
        job_id = int(response.json()['id'])
        await run_export_job(job_id, user_id, factory=self.sessions)
        return job_id

    async def test_archive_full_personal_data_and_notes_and_attached_files(self):
        a,b = self.ids
        job_id = await self.request_and_run(a)
        response = await self.client.get(f'/api/account/export/{job_id}/download', headers=self.auth(a))
        self.assertEqual(response.status_code, 200, response.text[:300] if response.status_code != 200 else 'zip')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertIn('application/zip', response.headers['content-type'])
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            members = archive.namelist()
            self.assertIn('manifest.json', members)
            manifest = json.loads(archive.read('manifest.json'))
            self.assertEqual(manifest['user_id'], a)
            self.assertEqual(manifest['tables']['notes'], 2)
            self.assertEqual(manifest['tables']['users'], 1)
            self.assertEqual(manifest['tables']['coach_personas'], 1)
            for table in ('coach_notice_states', 'coach_persona_preview_usage'):
                self.assertEqual(manifest['tables'][table], 1)
                rows = [json.loads(line) for line in archive.read('data/' + table + '.jsonl').splitlines()]
                self.assertEqual(rows[0]['user_id'], a)
            voices = [json.loads(line) for line in archive.read('data/coach_personas.jsonl').splitlines()]
            self.assertEqual(voices[0]['user_id'], a)
            self.assertEqual(voices[0]['card']['identity'], 'owner-voice')
            self.assertEqual(voices[0]['card']['api_key'], '***')
            self.assertNotIn('foreign-voice', str(voices))
            prefs = json.loads(archive.read('data/coach_preferences.jsonl').splitlines()[0])
            self.assertEqual(prefs['persona_id'], f'voice-{a}')
            self.assertEqual(manifest['files']['materials'], 1)
            self.assertEqual(manifest['files']['images'], 1)
            user_row = json.loads(archive.read('data/users.jsonl').splitlines()[0])
            self.assertEqual(user_row['hashed_password'], '***')
            self.assertEqual(user_row['token_version'], '***')
            memories = [json.loads(line) for line in archive.read('data/user_memories.jsonl').splitlines()]
            self.assertEqual(len(memories), 1)
            self.assertEqual(memories[0]['recall_count'], 5)
            self.assertIsNotNone(memories[0]['last_recalled_at'])
            turns = [json.loads(line) for line in archive.read('data/chat_turns.jsonl').splitlines()]
            self.assertEqual(len(turns), 1)
            self.assertIn('owner-context', turns[0]['context_diagnostics'])
            self.assertNotIn('foreign-context', turns[0]['context_diagnostics'])
            self.assertTrue(any(x.startswith('files/materials/') for x in members))
            self.assertIn('files/images/diagram.png', members)
            markdown_names = [x for x in members if x.startswith('notes/')]
            self.assertEqual(len(markdown_names), 2)
            self.assertNotEqual(markdown_names[0], markdown_names[1])
            self.assertTrue(all('..' not in name and '/' not in name[6:] for name in markdown_names))
            self.assertIn('tags: ["AI"]', archive.read(markdown_names[0]).decode())
            combined = b'\n'.join(archive.read(name) for name in members)
            self.assertNotIn(b"another user's confidential notes", combined)
        other = await self.client.get(f'/api/account/export/{job_id}/download', headers=self.auth(b))
        self.assertEqual(other.status_code, 404, other.text)
        export_list = await self.client.get('/api/account/export', headers=self.auth(a))
        self.assertEqual(export_list.json()[0]['status'], 'ready')
        self.assertNotIn('file_path', str(export_list.json()))

    async def test_only_one_active_export_and_last_three_per_day(self):
        a,_ = self.ids
        first = await self.client.post('/api/account/export', headers=self.auth(a))
        self.assertEqual(first.status_code, 202, first.text)
        second = await self.client.post('/api/account/export', headers=self.auth(a))
        self.assertEqual(second.status_code, 409, second.text)
        await run_export_job(first.json()['id'], a, factory=self.sessions)
        await self.request_and_run(a)
        await self.request_and_run(a)
        fourth = await self.client.post('/api/account/export', headers=self.auth(a))
        self.assertEqual(fourth.status_code, 429, fourth.text)

    async def test_goal_and_conversation_note_links_are_exportable(self):
        owner = self.ids[0]
        async with self.sessions.begin() as db:
            goal = Goal(user_id=owner, title="linked goal")
            db.add(goal)
            await db.flush()
            note = await db.scalar(select(Note).where(Note.user_id == owner).limit(1))
            conversation = await db.scalar(select(ChatConversation).where(ChatConversation.user_id == owner))
            db.add_all([
                NoteLink(note_id=note.id, link_type="goal", link_id=goal.id),
                NoteLink(note_id=note.id, link_type="conversation", link_id=conversation.id),
            ])
        job_id = await self.request_and_run(owner)
        response = await self.client.get(f'/api/account/export/{job_id}/download', headers=self.auth(owner))
        self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "zip")
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            rows = [json.loads(line) for line in archive.read('data/note_links.jsonl').splitlines()]
            self.assertEqual({row['link_type'] for row in rows}, {'goal', 'conversation'})

    async def test_expiry_removes_real_file_and_blocks_download(self):
        a,_ = self.ids
        job_id = await self.request_and_run(a)
        async with self.sessions.begin() as db:
            job = await db.get(AccountExport, job_id)
            file_path = Path(job.file_path)
            self.assertTrue(file_path.is_file())
            job.expires_at = utc_now_db() - timedelta(minutes=1)
        response = await self.client.get(f'/api/account/export/{job_id}/download', headers=self.auth(a))
        self.assertEqual(response.status_code, 404)
        await cleanup_exports(factory=self.sessions)
        self.assertFalse(file_path.exists())
        async with self.sessions() as db:
            self.assertEqual((await db.get(AccountExport, job_id)).status, 'expired')

    async def test_upload_path_must_stay_inside_uploads_and_not_be_symlink(self):
        outside = self.path / 'outside-private.txt'
        outside.write_text('must not leak')
        with self.assertRaisesRegex(OwnershipError, "outside uploads"):
            safe_upload_path(outside)
        linked = self.path / 'data/uploads/linked.pdf'
        linked.symlink_to(outside)
        with self.assertRaises(OwnershipError):
            safe_upload_path(linked)

    async def test_restart_marks_abandoned_job_as_failed(self):
        a,_ = self.ids
        queued = await self.client.post('/api/account/export', headers=self.auth(a))
        self.assertEqual(queued.status_code, 202, queued.text)
        async with self.sessions.begin() as db:
            job = await db.get(AccountExport, queued.json()['id'])
            job.created_at = utc_now_db() - timedelta(hours=1)
        await cleanup_exports(factory=self.sessions, restart_recovery=True)
        async with self.sessions() as db:
            job = await db.get(AccountExport, queued.json()['id'])
            self.assertEqual(job.status, 'failed')
            self.assertEqual(job.error, 'ProcessRestarted')

    async def test_list_exports_reports_expired_immediately_past_expires_at(self):
        a, _ = self.ids
        queued = await self.client.post('/api/account/export', headers=self.auth(a))
        self.assertEqual(queued.status_code, 202, queued.text)
        job_id = queued.json()['id']
        await run_export_job(job_id, a, factory=self.sessions)

        # Freshly completed export is ready and downloadable.
        listed_ready = await self.client.get('/api/account/export', headers=self.auth(a))
        self.assertEqual(listed_ready.status_code, 200)
        self.assertEqual(listed_ready.json()[0]['status'], 'ready')

        # Immediately after expires_at passes (before background cleanup runs), list must report 'expired'
        # and download must return 404.
        async with self.sessions.begin() as db:
            job = await db.get(AccountExport, job_id)
            job.expires_at = utc_now_db() - timedelta(seconds=1)
        listed_expired = await self.client.get('/api/account/export', headers=self.auth(a))
        self.assertEqual(listed_expired.status_code, 200)
        self.assertEqual(listed_expired.json()[0]['status'], 'expired')
        dl = await self.client.get(f'/api/account/export/{job_id}/download', headers=self.auth(a))
        self.assertEqual(dl.status_code, 404)


if __name__ == '__main__':
    unittest.main()
