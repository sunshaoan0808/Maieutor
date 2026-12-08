"""Coach image contracts, owner isolation, RAG and note image references."""
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from PIL import Image
from pydantic import ValidationError

from app.models.material import Material
from app.routers import chat
from app.services.coach_tools import execute_coach_read_tool
from app.services.context_builder import ContextBuilder
from app.services.context_store import _compact_note_text
from app.services.note_context_service import _compact_text
from app.services.tool_registry import COACH_READ_TOOLS
from tests import test_material_archive_and_file as fixtures


class ImageArgumentTests(unittest.TestCase):
    def test_strict_crop_and_contract(self):
        inspect = COACH_READ_TOOLS["inspect_material_image"]
        self.assertEqual(inspect.validate({"material_id": 1, "crop": [0, 0, 1, 1]},
                                         user_id=1)["crop"], [0, 0, 1, 1])
        self.assertEqual(inspect.validate({"material_id": 1}, user_id=1)["asset_path"], "__file__")
        for crop in ([-.1, 0, 1, 1], [1, 0, 1, 1], [0, 0, 0, 1],
                     [0, 0, 1, 2], [0, 0, 1], [float("nan"), 0, 1, 1],
                     [0, 0, float("inf"), 1], [True, 0, 1, 1]):
            with self.subTest(crop=crop), self.assertRaises(ValidationError):
                inspect.validate({"material_id": 1, "crop": crop}, user_id=1)
        for name in ("list_material_images", "inspect_material_image"):
            spec = COACH_READ_TOOLS[name]
            self.assertEqual((spec.kind, spec.risk_level, spec.parallel_safe),
                             ("read", "read_only", True))
            with self.assertRaises(ValidationError):
                spec.validate({"material_id": 1, "user_id": 2}, user_id=1)
        listing = COACH_READ_TOOLS["list_material_images"]
        self.assertEqual(listing.validate({}, user_id=1)["limit"], 15)
        self.assertEqual(listing.validate({"limit": 31}, user_id=1)["limit"], 30)
        for args in ({"limit": 0}, {"material_id": 0}, {"query": "x" * 201}):
            with self.assertRaises(ValidationError):
                listing.validate(args, user_id=1)

    def test_note_images_survive_markdown_cleanup(self):
        image = "![架构图](/api/uploads/images/1/arch_test-v1.png)"
        material = "![原图](/api/materials/1/assets/a.png)"
        for compact in (_compact_note_text, _compact_text):
            text = compact(f"# 标题\n> **重点** {image} {material} `noise` [链接](https://x)\n```py\nhidden\n```")
            self.assertIn(image, text)
            self.assertIn(material, text)
            self.assertIn("标题", text)
            for noise in ("noise", "hidden", "https://x", "#", "**"):
                self.assertNotIn(noise, text)


class CoachImageExecutionTests(unittest.IsolatedAsyncioTestCase):
    asyncSetUp = fixtures.MaterialArchiveAndFileTests.asyncSetUp
    asyncTearDown = fixtures.MaterialArchiveAndFileTests.asyncTearDown

    async def tool(self, name, args, user_id=1):
        with patch("app.database.async_session_maker", self.factory):
            return await execute_coach_read_tool(user_id, name, args)

    async def create_material(self, **kwargs):
        async with self.factory.begin() as db:
            row = Material(user_id=1, **kwargs)
            db.add(row)
            await db.flush()
            return row.id

    def raster(self):
        out = io.BytesIO()
        Image.new("RGB", (100, 80), "red").save(out, "PNG")
        return out.getvalue()

    async def standalone(self):
        response = await self.client.post("/api/materials/upload",
            files={"file": ("figure.png", self.raster(), "image/png")},
            data={"title": "Architecture", "sync_to_rag": "false"})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["id"]

    async def test_standalone_crop_search_and_ownership(self):
        mid = await self.standalone()
        listed = await self.tool("list_material_images", {"material_id": mid})
        self.assertEqual(listed["count"], 1)
        self.assertEqual(listed["items"][0]["url"], f"/api/materials/{mid}/file")
        searched = await self.tool("list_material_images", {"query": "Architecture", "limit": 1})
        self.assertEqual(searched["count"], 1)
        self.assertEqual((await self.tool("list_material_images", {"query": "absent"}))["count"], 0)
        result = await self.tool("inspect_material_image", {"material_id": mid, "crop": [.5, 0, .5, 1]})
        self.assertEqual((result["rendered_width"], result["rendered_height"]), (50, 80))
        self.assertNotIn("data_url", result)
        self.assertEqual(result["_vision_attachments"][0]["detail"], "high")
        self.assertTrue(result["_vision_attachments"][0]["data_url"].startswith("data:image/"))
        from app.ai.turn_runtime import _vision_attachments
        self.assertEqual(len(_vision_attachments(result["_vision_attachments"])), 1)
        full = await self.tool("inspect_material_image", {"material_id": mid, "crop": [0, 0, 1, 1]})
        self.assertEqual(full["rendered_width"], 100)
        read = await self.tool("read_material", {"material_id": mid})
        self.assertEqual(read["content"], "")
        self.assertIn("inspect_material_image", read["hint"])
        self.assertEqual(len(read["images"]), 1)
        for args in ({"material_id": mid, "crop": [0, 0, 0, 1]},
                     {"material_id": mid, "asset_path": "../escape.png"}):
            self.assertIn("error", await self.tool("inspect_material_image", args))
        self.assertIn("error", await self.tool("inspect_material_image", {"material_id": mid}, user_id=2))
        self.assertIn("error", await self.tool("read_material", {"material_id": mid}, user_id=2))
        self.assertEqual((await self.tool("list_material_images", {"material_id": mid}, user_id=2))["count"], 0)
        self.assertEqual((await self.tool("list_material_images", {}, user_id=2))["count"], 0)
        async with self.factory() as db:
            self.assertIn(mid, await chat._get_recent_material_ids(db, user_id=1))
            self.assertNotIn(mid, await chat._get_recent_material_ids(db, user_id=2))
            prompt = await chat._build_system_prompt_with_rag("解释", [mid], db, 1)
        self.assertIn(f"/api/materials/{mid}/file", prompt)
        self.assertIn("类型：图片资料", prompt)

    async def test_companion_read_rewrites_and_svg(self):
        mid = await self.create_material(title="Notes", file_type="md",
            content="![fig](images/a.png)\n![[b.png]]\n![vector](flow.svg)")
        from app.services.material_service import material_assets_path
        base = material_assets_path(mid)
        (base / "images").mkdir(parents=True)
        (base / "images/a.png").write_bytes(self.raster())
        (base / "b.png").write_bytes(self.raster())
        (base / "extra.png").write_bytes(self.raster())
        (base / "flow.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg"><text>Input</text></svg>')
        read = await self.tool("read_material", {"material_id": mid})
        for path in ("images/a.png", "b.png"):
            self.assertIn(f"/api/materials/{mid}/assets/{path}", read["content"])
        self.assertEqual(len(read["images"]), 4)
        filtered = await self.tool("list_material_images", {"material_id": mid, "query": "vector", "limit": 1})
        self.assertEqual(filtered["count"], 1)
        self.assertEqual((await self.tool("list_material_images",
            {"material_id": mid, "query": "nonexistent"}))["count"], 0)
        svg = await self.tool("inspect_material_image", {"material_id": mid, "asset_path": "flow.svg"})
        self.assertEqual(svg["kind"], "svg")
        self.assertIn("<text>Input</text>", svg["svg_text"])
        self.assertNotIn("_vision_attachments", svg)
        raster = await self.tool("inspect_material_image", {"material_id": mid, "asset_path": "images/a.png"})
        self.assertEqual(raster["_vision_attachments"][0]["detail"], "auto")
        self.assertIn("error", await self.tool("inspect_material_image",
            {"material_id": mid, "asset_path": "flow.svg", "crop": [0, 0, 1, 1]}))
        async with self.factory() as db:
            prompt = await chat._build_system_prompt_with_rag("解释", [mid], db, 1)
        self.assertIn(f"/api/materials/{mid}/assets/images/a.png", prompt)
        self.assertIn("可用原图清单", prompt)
        self.assertIn(f"/api/materials/{mid}/assets/extra.png", prompt)
        self.assert_image_reference_rule(prompt)
        async with self.factory() as db:
            builder_prompt = await chat._build_system_prompt_with_rag(
                "解释", [mid], db, 1, context_builder=ContextBuilder())
        self.assert_image_reference_rule(builder_prompt)

    def assert_image_reference_rule(self, prompt):
        for text in (
            "绝不能只报图号", "![图注](/api/materials/...)",
            "[图 2-3](/api/materials/...)", "悬停预览", "追问下一步",
            "先调用 list_material_images", "确实没有该图文件",
            "关键结构/例子描述清楚", "不得凭空编造链接", "figure-explain",
        ):
            self.assertIn(text, prompt)

    async def test_retrieved_chunks_and_fallback_rewrite(self):
        mid = await self.create_material(title="Long", file_type="md",
            content="![fig](images/a.png)\n" + "text " * 100)
        chunk = {"material_id": mid, "text": "![[b.png]]", "chunk_index": 0}
        hit = SimpleNamespace(to_material_chunk=lambda: chunk)
        with patch.object(chat.settings, "SMALL_MATERIAL_THRESHOLD", 20), \
             patch.object(chat.settings, "RAG_ENABLED", True), \
             patch.object(chat.RetrievalRouter, "search", AsyncMock(return_value=[hit])):
            async with self.factory() as db:
                builder = ContextBuilder()
                await chat._build_system_prompt_with_rag("解释", [mid], db, 1, context_builder=builder)
            self.assertIn(f"/api/materials/{mid}/assets/b.png", builder.build().render())
        with patch.object(chat.settings, "SMALL_MATERIAL_THRESHOLD", 20), \
             patch.object(chat.settings, "RAG_ENABLED", False):
            async with self.factory() as db:
                prompt = await chat._build_system_prompt_with_rag("解释", [mid], db, 1)
            self.assertIn(f"/api/materials/{mid}/assets/images/a.png", prompt)

    async def test_dispatch_routes_image_tools_including_resume(self):
        from app.services.chat_tool_dispatch import build_coach_tool_dispatcher, resolve_turn_tool_capabilities
        from app.ai.codecs.chat_completions import ChatCompletionsCodec
        provider = SimpleNamespace(codec=ChatCompletionsCodec(), supports_tool_calling=lambda: True,
                                   api_protocol="chat_completions", base_url="", model="gpt-4o")
        for resume in (None, "saved-turn"):
            capabilities = resolve_turn_tool_capabilities(provider=provider, selected_skill=None,
                search_settings={}, request_web_search_enabled=False, resume_source_turn_id=resume,
                resume_context_prompt=None, system_prompt="base")
            self.assert_image_reference_rule(capabilities.system_prompt)
            self.assertIn("inspect_material_image", capabilities.system_prompt)
            self.assertIn("crop=[x,y,w,h]", capabilities.system_prompt)
            for name in ("list_material_images", "inspect_material_image"):
                self.assertIn(name, capabilities.enabled_tools)
            with patch("app.services.coach_tools.execute_coach_read_tool", AsyncMock(return_value={"ok": True})) as execute:
                # Dispatcher closes over the function at construction time.
                dispatcher = build_coach_tool_dispatcher(user_id=1, conversation_id=None, turn_id="turn",
                    selected_skill=None, search_settings={}, search_allowed=False)
                await dispatcher("inspect_material_image", {"material_id": 1})
                self.assertEqual(execute.call_args.args[:2], (1, "inspect_material_image"))
