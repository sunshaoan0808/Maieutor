"""Consume the checked roadmap manifest through the original OAuth MCP tools."""
import json
import os
from pathlib import Path
import unittest

from sqlalchemy import select
from test_mcp_oauth import OAuthCase

from app.models.goal import Goal
from app.models.learning_roadmap import LearningRoadmapVersion

MANIFEST_ENV = "MNEMOX_QA_SKILL_MANIFEST"


@unittest.skipUnless(os.environ.get(MANIFEST_ENV), "Run scripts/qa_v21_skill_roadmap.sh")
class SkillRoadmapHandoffTests(OAuthCase):
    async def test_sdk_skill_read_to_oauth_owned_draft(self):
        manifest = json.loads(Path(os.environ[MANIFEST_ENV]).read_text(encoding="utf-8"))
        self.assertEqual((manifest["version"], manifest["revision"], manifest["slug"]), (1, "1", "roadmap"))
        read_state, read_roadmaps, import_draft = manifest["tools"]
        self.assertEqual((read_state, read_roadmaps, import_draft),
                         ("get_learning_state", "get_learning_roadmaps", "import_learning_roadmap"))
        async with self.sessions.begin() as db:
            db.add(Goal(id=10, user_id=1, title="Synthetic verified learning goal", status="active"))

        async with self.http() as http:
            reader = (await self.link(http, scope="mnemox.read"))["access_token"]
            result, _ = await self.tool(http, reader, read_state, {})
            self.assertFalse(result["isError"])
            result, owned = await self.tool(http, reader, read_roadmaps, {})
            self.assertFalse(result["isError"])
            goal_id = owned["goals"][0]["id"]
            self.assertEqual(goal_id, 10)

            args = {"goal_id": goal_id, "direction_key": "general", "outline": json.dumps({
                "stages": [{"title": "Practice domain", "nodes": [
                    {"title": "Independent response", "assessment_criteria": "Explain and apply one new example"}
                ]}]
            })}
            result, _ = await self.tool(http, reader, import_draft, args)
            self.assertTrue(result["isError"])
            writer = (await self.link(http, scope="mnemox.read mnemox.write"))["access_token"]
            http.headers["x-mnemox-read-only"] = "1"
            result, _ = await self.tool(http, writer, import_draft, args)
            self.assertTrue(result["isError"])
            del http.headers["x-mnemox-read-only"]

            result, draft = await self.tool(http, writer, import_draft, args)
            self.assertFalse(result["isError"], draft)
            self.assertEqual(draft["status"], "draft_created")
            self.assertIs(draft["requires_confirmation"], True)
            result, retry = await self.tool(http, writer, import_draft, args)
            self.assertFalse(result["isError"], retry)
            self.assertEqual(retry["status"], "already_imported")

        async with self.sessions() as db:
            versions = (await db.scalars(select(LearningRoadmapVersion))).all()
            self.assertEqual(len(versions), 1)
            self.assertEqual(versions[0].status, "draft")
