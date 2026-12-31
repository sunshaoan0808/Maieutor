"""概念图谱（决策 D2）测试：归一去重、结构入图、LLM 抽取、错题回填、邻域查询。"""
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.concept import Concept, ConceptLink, ConceptSourceEvidence
from app.models.material import Chapter, Material
from app.models.question import Question, WrongQuestion
from app.models.user import User
from app.services.concept_service import (
    add_edge,
    backfill_wrong_question_concepts,
    extract_chapter_concepts_llm,
    get_concept_graph,
    get_concept_neighborhood,
    ingest_structure_concepts,
    list_concepts,
    normalize_concept_name,
    upsert_concept,
)


class FakeExtractionProvider:
    def __init__(self, reply: str):
        self.reply = reply
        self.messages = None

    async def chat(self, messages=None, system_prompt=None, temperature=None, **kwargs):
        self.messages = messages
        return self.reply


class _ConceptTestBase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        db_path = Path(self.tmpdir.name) / "concepts.sqlite3"
        self.engine = create_async_engine(f"sqlite+aiosqlite:///{db_path}", future=True)
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    async def asyncTearDown(self):
        await self.engine.dispose()
        self.tmpdir.cleanup()

    async def _create_user(self, username: str) -> int:
        async with self.sessionmaker() as session:
            user = User(username=username, email=f"{username}@example.com", hashed_password="hash", is_active=True)
            session.add(user)
            await session.flush()
            user_id = int(user.id)
            await session.commit()
            return user_id

    async def _create_material_with_chapter(self, user_id: int, chapter_title: str) -> tuple[int, int]:
        async with self.sessionmaker() as session:
            material = Material(user_id=user_id, title="概率论", content="教材内容")
            session.add(material)
            await session.flush()
            chapter = Chapter(material_id=material.id, title=chapter_title, content="条件概率与贝叶斯定理详解", order_index=1)
            session.add(chapter)
            await session.flush()
            ids = (int(material.id), int(chapter.id))
            await session.commit()
            return ids


class ConceptUpsertTests(_ConceptTestBase):
    def test_normalize_merges_whitespace_and_case(self):
        self.assertEqual(normalize_concept_name("  Bayes  Theorem "), "bayes theorem")
        self.assertEqual(normalize_concept_name("贝叶斯定理。"), "贝叶斯定理")

    async def test_same_concept_different_form_is_deduped(self):
        user_id = await self._create_user("dedupe_user")
        async with self.sessionmaker() as session:
            first = await upsert_concept(session, user_id, "贝叶斯定理")
            second = await upsert_concept(session, user_id, " 贝叶斯定理。 ")
            await session.commit()
        self.assertEqual(first.id, second.id)

    async def test_concepts_are_isolated_per_user(self):
        user_a = await self._create_user("concept_a")
        user_b = await self._create_user("concept_b")
        async with self.sessionmaker() as session:
            a = await upsert_concept(session, user_a, "条件概率")
            b = await upsert_concept(session, user_b, "条件概率")
            await session.commit()
        self.assertNotEqual(a.id, b.id)

    async def test_blank_or_too_short_name_returns_none(self):
        user_id = await self._create_user("blank_user")
        async with self.sessionmaker() as session:
            self.assertIsNone(await upsert_concept(session, user_id, "  "))
            self.assertIsNone(await upsert_concept(session, user_id, "x"))


class StructureIngestTests(_ConceptTestBase):
    async def test_only_quoted_key_points_become_pending_chapter_candidates(self):
        # Arrange
        user_id = await self._create_user("structure_user")
        _, chapter_id = await self._create_material_with_chapter(user_id, "第三章 贝叶斯")
        structure = [
            {"title": "第三章 贝叶斯", "key_points": ["条件概率", "贝叶斯定理", "全概率公式"]},
            {"title": "不存在的章节", "key_points": ["孤儿概念"]},
        ]

        # Act
        async with self.sessionmaker() as session:
            material_result = await session.execute(select(Material).where(Material.user_id == user_id))
            material_id = int(material_result.scalars().first().id)
            count = await ingest_structure_concepts(session, user_id, material_id, structure)
            await session.commit()

        self.assertEqual(count, 2)
        async with self.sessionmaker() as session:
            concepts = (await session.scalars(select(Concept))).all()
            self.assertEqual({c.name for c in concepts}, {'条件概率', '贝叶斯定理'})
            self.assertTrue(all(c.review_status == 'pending' for c in concepts))
            evidence = (await session.scalars(select(ConceptSourceEvidence))).all()
            self.assertEqual(len(evidence), 2)
            for row in evidence:
                self.assertEqual(row.review_status, 'pending')
                self.assertEqual(row.excerpt, '条件概率与贝叶斯定理详解')
            links = (
                await session.execute(
                    select(ConceptLink).where(
                        ConceptLink.user_id == user_id,
                        ConceptLink.target_type == "chapter",
                        ConceptLink.target_id == chapter_id,
                    )
                )
            ).scalars().all()
            self.assertEqual(len(links), 2)

    async def test_unverified_points_cannot_link_existing_concepts_or_bypass_v2(self):
        user_id = await self._create_user('protected')
        mid, _ = await self._create_material_with_chapter(user_id, 'Source')
        async with self.sessionmaker() as db:
            await upsert_concept(db, user_id, 'Missing', source='manual')
            await upsert_concept(db, user_id, '条件概率', review_status='rejected')
            self.assertEqual(await ingest_structure_concepts(db, user_id, mid, [
                {'title': 'Source', 'key_points': ['Missing', '条件概率']},
                {'title': 'Source', 'source_content_hash': 'wrong', 'key_points': ['贝叶斯定理']},
            ]), 0)
            with patch('app.services.concept_service.settings.KNOWLEDGE_V2_ENABLED', True):
                self.assertEqual(await ingest_structure_concepts(db, user_id, mid, [
                    {'title': 'Source', 'key_points': ['贝叶斯定理']},
                ]), 0)
            self.assertIsNone(await db.scalar(select(ConceptLink)))
            self.assertIsNone(await db.scalar(select(ConceptSourceEvidence)))


class LlmExtractionTests(_ConceptTestBase):
    async def test_extraction_creates_concepts_and_prerequisite_edges(self):
        # Arrange
        user_id = await self._create_user("extract_user")
        _, chapter_id = await self._create_material_with_chapter(user_id, "第三章")
        reply = (
            '{"concepts":[{"name":"条件概率","description":"P(A|B)"},'
            '{"name":"贝叶斯定理","description":"由条件概率推出"}],'
            '"edges":[{"from":"条件概率","to":"贝叶斯定理","type":"prerequisite_of"}]}'
        )
        provider = FakeExtractionProvider(reply)

        # Act
        async with self.sessionmaker() as session:
            chapter = (
                await session.execute(select(Chapter).where(Chapter.id == chapter_id))
            ).scalar_one()
            stats = await extract_chapter_concepts_llm(session, user_id, chapter, provider)
            await session.commit()

        # Assert
        self.assertEqual(stats, {"concepts": 2, "edges": 1})
        # 章节内容进入了不可信上下文包装
        self.assertIn("untrusted_context", provider.messages[0]["content"])

        async with self.sessionmaker() as session:
            neighborhood = await get_concept_neighborhood(
                session,
                user_id,
                (
                    await session.execute(
                        select(Concept).where(Concept.user_id == user_id, Concept.name == "贝叶斯定理")
                    )
                ).scalar_one().id,
            )
        edge = neighborhood["edges"][0]
        self.assertEqual(edge["type"], "prerequisite_of")
        self.assertEqual(edge['review_status'], 'pending')
        self.assertTrue(all(item['review_status'] == 'pending' for item in neighborhood['nodes']))

    async def test_bulk_extraction_rechecks_chapter_after_model_and_reports_no_result(self):
        from app.routers.concepts import extract_material_concepts

        uid = await self._create_user('edited')
        mid, cid = await self._create_material_with_chapter(uid, 'Source')
        async with self.sessionmaker() as db:
            async def generate(**kwargs):
                self.assertFalse(db.in_transaction())
                async with self.sessionmaker.begin() as other:
                    (await other.get(Chapter, cid)).content = 'corrected chapter'
                return '{"concepts":[{"name":"条件概率"}]}'
            provider = SimpleNamespace(chat=AsyncMock(side_effect=generate))
            with patch('app.routers.concepts.AIProviderFactory.create_provider', new=AsyncMock(return_value=provider)):
                result = await extract_material_concepts(mid, db=db, current_user=SimpleNamespace(id=uid))
            self.assertEqual(result['status'], 'failed')
            self.assertEqual(result['failed_chapters'], ['Source'])
            self.assertEqual((await db.get(Chapter, cid)).content, 'corrected chapter')
            self.assertIsNone(await db.scalar(select(Concept)))

    async def test_malformed_llm_output_creates_nothing_and_does_not_raise(self):
        user_id = await self._create_user("bad_output_user")
        _, chapter_id = await self._create_material_with_chapter(user_id, "第四章")
        provider = FakeExtractionProvider("抱歉，我无法完成这个任务")

        async with self.sessionmaker() as session:
            chapter = (
                await session.execute(select(Chapter).where(Chapter.id == chapter_id))
            ).scalar_one()
            stats = await extract_chapter_concepts_llm(session, user_id, chapter, provider)

        self.assertEqual(stats, {"concepts": 0, "edges": 0})

    async def test_model_cannot_write_an_unverified_description_to_confirmed_concept(self):
        uid = await self._create_user('confirmed')
        _, cid = await self._create_material_with_chapter(uid, 'Source')
        async with self.sessionmaker() as db:
            confirmed = await upsert_concept(db, uid, '条件概率', source='manual')
            provider = FakeExtractionProvider('```json\n{"concepts":['
                '{"name":"条件概率","description":"invented description"},'
                '{"name":"不存在的定理"}]}\n```')
            stats = await extract_chapter_concepts_llm(db, uid, await db.get(Chapter, cid), provider)
            self.assertEqual(stats, {'concepts': 1, 'edges': 0})
            self.assertEqual(confirmed.review_status, 'confirmed')
            self.assertIsNone(confirmed.description)
            self.assertEqual((await db.scalars(select(ConceptSourceEvidence))).one().review_status, 'pending')


class WrongQuestionBackfillTests(_ConceptTestBase):
    async def test_knowledge_point_strings_become_concepts_with_tests_links(self):
        # Arrange
        user_id = await self._create_user("backfill_user")
        _, chapter_id = await self._create_material_with_chapter(user_id, "第五章")
        async with self.sessionmaker() as session:
            question = Question(user_id=user_id, chapter_id=chapter_id, content="求条件概率", question_type="short_answer")
            session.add(question)
            await session.flush()
            session.add(
                WrongQuestion(user_id=user_id, question_id=question.id, knowledge_point="条件概率")
            )
            await session.commit()

        # Act
        async with self.sessionmaker() as session:
            stats = await backfill_wrong_question_concepts(session, user_id)
            await session.commit()

        # Assert
        self.assertEqual(stats["updated_wrong_questions"], 1)
        self.assertEqual(stats["created_links"], 1)
        async with self.sessionmaker() as session:
            wrong = (
                await session.execute(select(WrongQuestion).where(WrongQuestion.user_id == user_id))
            ).scalar_one()
            self.assertIsNotNone(wrong.concept_id)

        # 幂等：再跑一次不重复回填
        async with self.sessionmaker() as session:
            second = await backfill_wrong_question_concepts(session, user_id)
        self.assertEqual(second["updated_wrong_questions"], 0)


class NeighborhoodTests(_ConceptTestBase):
    async def test_two_hop_neighborhood_reaches_indirect_prerequisites(self):
        # Arrange: 集合论 -> 条件概率 -> 贝叶斯定理 的先修链
        user_id = await self._create_user("hop_user")
        async with self.sessionmaker() as session:
            set_theory = await upsert_concept(session, user_id, "集合论")
            conditional = await upsert_concept(session, user_id, "条件概率")
            bayes = await upsert_concept(session, user_id, "贝叶斯定理")
            await add_edge(session, user_id, set_theory.id, conditional.id, "prerequisite_of")
            await add_edge(session, user_id, conditional.id, bayes.id, "prerequisite_of")
            await session.commit()
            bayes_id = bayes.id

        # Act
        async with self.sessionmaker() as session:
            one_hop = await get_concept_neighborhood(session, user_id, bayes_id, depth=1)
            two_hop = await get_concept_neighborhood(session, user_id, bayes_id, depth=2)

        # Assert
        one_hop_names = {n["name"] for n in one_hop["nodes"]}
        two_hop_names = {n["name"] for n in two_hop["nodes"]}
        self.assertNotIn("集合论", one_hop_names)
        self.assertIn("集合论", two_hop_names)

    async def test_neighborhood_is_user_scoped(self):
        user_a = await self._create_user("hop_a")
        user_b = await self._create_user("hop_b")
        async with self.sessionmaker() as session:
            concept_a = await upsert_concept(session, user_a, "条件概率")
            await session.commit()
            concept_a_id = concept_a.id

        async with self.sessionmaker() as session:
            self.assertIsNone(await get_concept_neighborhood(session, user_b, concept_a_id))

    async def test_list_concepts_orders_by_link_count(self):
        user_id = await self._create_user("list_user")
        _, chapter_id = await self._create_material_with_chapter(user_id, "第六章")
        async with self.sessionmaker() as session:
            hot = await upsert_concept(session, user_id, "热门概念")
            cold = await upsert_concept(session, user_id, "冷门概念")
            from app.services.concept_service import link_concept

            await link_concept(session, user_id, hot.id, "chapter", chapter_id, link_type="covers")
            await session.commit()

        async with self.sessionmaker() as session:
            concepts = await list_concepts(session, user_id)
        self.assertEqual(concepts[0]["name"], "热门概念")
        self.assertEqual(concepts[0]["link_count"], 1)


class GlobalGraphTests(_ConceptTestBase):
    async def test_graph_returns_nodes_edges_and_material_membership(self):
        user_id = await self._create_user("graph_user")
        material_id, chapter_id = await self._create_material_with_chapter(user_id, "第七章")
        async with self.sessionmaker() as session:
            from app.services.concept_service import link_concept

            conditional = await upsert_concept(session, user_id, "条件概率")
            bayes = await upsert_concept(session, user_id, "贝叶斯定理")
            await upsert_concept(session, user_id, "孤立概念")
            await add_edge(session, user_id, conditional.id, bayes.id, "prerequisite_of", review_status="pending")
            await link_concept(session, user_id, bayes.id, "chapter", chapter_id, link_type="covers")
            await link_concept(session, user_id, bayes.id, "note", 42, link_type="explains")
            await session.commit()
            conditional_id, bayes_id = conditional.id, bayes.id

        async with self.sessionmaker() as session:
            graph = await get_concept_graph(session, user_id)

        nodes = {n["id"]: n for n in graph["nodes"]}
        self.assertEqual(len(nodes), 3)
        self.assertEqual(graph["total_concepts"], 3)
        self.assertFalse(graph["truncated"])
        self.assertEqual(nodes[bayes_id]["link_counts"], {"chapter": 1, "note": 1})
        self.assertEqual(nodes[bayes_id]["degree"], 1)
        self.assertEqual(nodes[bayes_id]["material_ids"], [material_id])
        self.assertEqual(nodes[conditional_id]["material_ids"], [])
        self.assertEqual(graph["materials"], [{"id": material_id, "title": "概率论", "concept_count": 1}])
        (edge,) = graph["edges"]
        self.assertEqual((edge["from"], edge["to"], edge["type"]), (conditional_id, bayes_id, "prerequisite_of"))
        self.assertEqual(edge["review_status"], "pending")
        self.assertIsInstance(edge["id"], int)

    async def test_graph_hides_rejected_and_keeps_most_connected_when_truncated(self):
        user_id = await self._create_user("graph_trunc_user")
        async with self.sessionmaker() as session:
            hub = await upsert_concept(session, user_id, "中心概念")
            leaf = await upsert_concept(session, user_id, "叶子概念")
            await upsert_concept(session, user_id, "边缘概念")
            await upsert_concept(session, user_id, "被否决概念", review_status="rejected")
            await add_edge(session, user_id, hub.id, leaf.id, "related_to")
            await session.commit()
            hub_id, leaf_id = hub.id, leaf.id

        async with self.sessionmaker() as session:
            full = await get_concept_graph(session, user_id)
            with_rejected = await get_concept_graph(session, user_id, include_rejected=True)
            top = await get_concept_graph(session, user_id, limit=2)

        self.assertNotIn("被否决概念", {n["name"] for n in full["nodes"]})
        self.assertIn("被否决概念", {n["name"] for n in with_rejected["nodes"]})
        self.assertEqual({n["id"] for n in top["nodes"]}, {hub_id, leaf_id})
        self.assertTrue(top["truncated"])
        self.assertEqual(len(top["edges"]), 1)

    async def test_local_graph_expands_both_directions_by_depth_and_always_keeps_focus(self):
        # 集合论 -> 条件概率 -> 贝叶斯定理 -> 朴素贝叶斯，另有一个不相连的“线性代数”
        user_id = await self._create_user("graph_local_user")
        async with self.sessionmaker() as session:
            names = ["集合论", "条件概率", "贝叶斯定理", "朴素贝叶斯", "线性代数"]
            concepts = [await upsert_concept(session, user_id, name) for name in names]
            ids = {name: int(c.id) for name, c in zip(names, concepts)}
            for first, second in [("集合论", "条件概率"), ("条件概率", "贝叶斯定理"), ("贝叶斯定理", "朴素贝叶斯")]:
                await add_edge(session, user_id, ids[first], ids[second], "prerequisite_of")
            await session.commit()

        async with self.sessionmaker() as session:
            one = await get_concept_graph(session, user_id, focus_id=ids["贝叶斯定理"], depth=1)
            two = await get_concept_graph(session, user_id, focus_id=ids["贝叶斯定理"], depth=2)
            tiny = await get_concept_graph(session, user_id, focus_id=ids["朴素贝叶斯"], depth=3, limit=1)
            with self.assertRaises(LookupError):
                await get_concept_graph(session, user_id, focus_id=999_999)

        hops_one = {n["name"]: n["hops"] for n in one["nodes"]}
        self.assertEqual(hops_one, {"贝叶斯定理": 0, "条件概率": 1, "朴素贝叶斯": 1})
        self.assertEqual(len(one["edges"]), 2)
        self.assertEqual((one["focus_id"], one["depth"]), (ids["贝叶斯定理"], 1))
        self.assertEqual({n["name"] for n in two["nodes"]}, {"集合论", "条件概率", "贝叶斯定理", "朴素贝叶斯"})
        # degree 反映整张图的连接数，不随局部视图变化
        self.assertEqual({n["name"]: n["degree"] for n in one["nodes"]}["条件概率"], 2)
        self.assertEqual([n["id"] for n in tiny["nodes"]], [ids["朴素贝叶斯"]])
        self.assertTrue(tiny["truncated"])
        self.assertEqual(tiny["total_concepts"], 4)

    async def test_material_filter_scopes_nodes_and_rejects_foreign_material(self):
        user_id = await self._create_user("graph_material_user")
        other_id = await self._create_user("graph_material_other")
        material_id, chapter_id = await self._create_material_with_chapter(user_id, "第八章")
        foreign_material_id, _ = await self._create_material_with_chapter(other_id, "别人的章节")
        async with self.sessionmaker() as session:
            from app.services.concept_service import link_concept

            inside = await upsert_concept(session, user_id, "资料内概念")
            direct = await upsert_concept(session, user_id, "直接挂资料的概念")
            outside = await upsert_concept(session, user_id, "资料外概念")
            await link_concept(session, user_id, inside.id, "chapter", chapter_id, link_type="covers")
            await link_concept(session, user_id, direct.id, "material", material_id)
            await add_edge(session, user_id, inside.id, outside.id, "related_to")
            await session.commit()
            inside_id, outside_id = int(inside.id), int(outside.id)

        async with self.sessionmaker() as session:
            scoped = await get_concept_graph(session, user_id, material_id=material_id)
            with self.assertRaises(LookupError):
                await get_concept_graph(session, user_id, material_id=foreign_material_id)
            with self.assertRaises(LookupError):
                await get_concept_graph(session, user_id, material_id=material_id, focus_id=outside_id)

        self.assertEqual({n["name"] for n in scoped["nodes"]}, {"资料内概念", "直接挂资料的概念"})
        self.assertEqual(scoped["edges"], [])
        self.assertEqual(scoped["material_id"], material_id)
        self.assertEqual({n["id"]: n["degree"] for n in scoped["nodes"]}[inside_id], 1)

    async def test_long_descriptions_are_clipped(self):
        user_id = await self._create_user("graph_clip_user")
        async with self.sessionmaker() as session:
            await upsert_concept(session, user_id, "长描述概念", description="很长的解释" * 100)
            await upsert_concept(session, user_id, "短描述概念", description="一句话")
            await session.commit()

        async with self.sessionmaker() as session:
            graph = await get_concept_graph(session, user_id)

        descriptions = {n["name"]: n["description"] for n in graph["nodes"]}
        self.assertEqual(len(descriptions["长描述概念"]), 160)
        self.assertTrue(descriptions["长描述概念"].endswith("…"))
        self.assertEqual(descriptions["短描述概念"], "一句话")

    async def test_graph_is_user_scoped(self):
        owner = await self._create_user("graph_owner")
        other = await self._create_user("graph_other")
        async with self.sessionmaker() as session:
            await upsert_concept(session, owner, "私有概念")
            await session.commit()

        async with self.sessionmaker() as session:
            graph = await get_concept_graph(session, other)
        self.assertEqual(graph["nodes"], [])
        self.assertEqual(graph["edges"], [])


if __name__ == "__main__":
    unittest.main()
