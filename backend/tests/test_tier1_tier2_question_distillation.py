"""Tests for Tier 1/Tier 2 progressive question distillation, dispute protection, and lossless exam distillation."""
from __future__ import annotations

from datetime import datetime
import json
from typing import Any

import pytest
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.ai.model_profile import ModelProfile
from app.database import Base, _configure_sqlite_connection
from app.models.material import Chapter, Material
from app.models.material_distillation import MaterialDistillation
from app.models.question import Question, QuizRecord, WrongQuestion
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.services.exam_distillation_service import (
    run_exam_distillation,
    split_exam_items,
)
from app.services.question_distillation_service import (
    ANALYZER_VERSION,
    determine_model_tier,
    ensure_tier2_deep_analysis,
    plan_question_batches,
    quote_grounded_formula_tolerant,
    report_question_dispute,
    resolve_question_dispute,
    run_tier1_question_scan,
)

NOW = datetime(2026, 12, 27, 12, 0, 0)


def _make_provider(
    *,
    model: str = "gpt-5",
    provider_name: str = "openai",
    base_url: str = "https://api.openai.com/v1",
    context_window: int = 128_000,
    max_output: int = 8_192,
    supports_images: bool | None = None,
    handler=None,
):
    class _StubProvider:
        def __init__(self) -> None:
            self.model = model
            self.provider_name = provider_name
            self.base_url = base_url
            self.max_output_tokens = max_output
            self.model_profile = ModelProfile(
                model=model,
                base_url_hash="test",
                context_window=context_window,
                max_output=max_output,
                supports_images=supports_images,
                sources={"context_window": "user", "max_output": "user"},
            )
            self.calls: list[dict[str, Any]] = []

        async def chat(
            self,
            messages,
            system_prompt=None,
            temperature=None,
            max_tokens=None,
            reasoning_effort=None,
        ):
            payload = messages[0]["content"]
            call_idx = len(self.calls)
            self.calls.append({
                "messages": messages,
                "prompt": payload,
                "system_prompt": system_prompt,
                "max_tokens": max_tokens,
                "reasoning_effort": reasoning_effort,
            })
            if handler is not None:
                res = handler(call_idx, payload)
                return res if isinstance(res, str) else json.dumps(res, ensure_ascii=False)
            return json.dumps({}, ensure_ascii=False)

        async def aclose(self) -> None:
            return None

    return _StubProvider()


async def _make_db(tmp_path, name: str):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / name}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    async with sessions.begin() as db:
        db.add_all([
            User(id=1, username="u1", email="u1@test.invalid", hashed_password="x"),
            User(id=2, username="u2", email="u2@test.invalid", hashed_password="x"),
        ])
    return engine, sessions


def test_determine_model_tier_and_plan_question_batches_cloud_small_and_ollama():
    cloud_flagship = _make_provider(
        model="gpt-5",
        provider_name="openai",
        base_url="https://api.openai.com/v1",
        context_window=128_000,
        max_output=8_192,
    )
    cloud_standard = _make_provider(
        model="gpt-4o-mini",
        provider_name="openai",
        base_url="https://api.openai.com/v1",
        context_window=128_000,
        max_output=8_192,
    )
    small_cloud = _make_provider(
        model="gpt-4o-mini",
        provider_name="openai",
        base_url="https://api.openai.com/v1",
        context_window=4_096,
        max_output=1_024,
    )
    ollama_local = _make_provider(
        model="qwen3:8b",
        provider_name="ollama",
        base_url="http://localhost:11434/v1",
        context_window=32_768,
        max_output=8_192,
    )
    compact_hosted = _make_provider(
        model="qwen2.5-7b-instruct",
        provider_name="openai_compatible",
        base_url="https://api.example.com/v1",
        context_window=32_768,
        max_output=4_096,
    )

    assert determine_model_tier(cloud_flagship) == "cloud_flagship"
    assert determine_model_tier(cloud_standard) == "cloud_standard"
    assert determine_model_tier(ollama_local) == "local_compact"
    assert determine_model_tier(compact_hosted) == "local_compact"

    sources_48 = [
        {
            "id": i,
            "item_no": str(i),
            "stem": f"第 {i} 题：设袋中有 3 个红球和 2 个蓝球，不放回连续抽取两次，求特定条件下的概率（编号 {i}）。",
            "options_json": ["A. 1/2", "B. 3/5", "C. 2/5", "D. 3/10"],
            "answer_origin": "none",
        }
        for i in range(1, 49)
    ]

    # 1) Large-window cloud models (>=64k context, >=8k output) pack all 48 items into 1 single whole-paper batch!
    batches_flagship = plan_question_batches(sources_48, cloud_flagship, tier="tier1_scan")
    assert len(batches_flagship) == 1
    assert len(batches_flagship[0]) == 48
    assert [x["id"] for x in batches_flagship[0]] == list(range(1, 49))

    batches_standard = plan_question_batches(sources_48, cloud_standard, tier="tier1_scan")
    assert len(batches_standard) == 1
    assert len(batches_standard[0]) == 48

    # 2) Small 4k/1k model cleanly splits into multiple batches with zero lost IDs.
    batches_small = plan_question_batches(sources_48, small_cloud, tier="tier1_scan")
    assert len(batches_small) >= 8
    assert all(1 <= len(b) <= 6 for b in batches_small)
    assert [x["id"] for b in batches_small for x in b] == list(range(1, 49))

    # 3) Local compact Ollama safely caps batch size (6-12 items/batch) with full ID coverage.
    batches_ollama = plan_question_batches(sources_48, ollama_local, tier="tier1_scan")
    assert len(batches_ollama) >= 5
    assert all(len(b) <= 12 for b in batches_ollama)
    assert [x["id"] for b in batches_ollama for x in b] == list(range(1, 49))

    # 4) Tier 2 deep uses tight 1-4 item batches.
    batches_t2_flagship = plan_question_batches(sources_48[:8], cloud_flagship, tier="tier2_deep")
    assert all(1 <= len(b) <= 4 for b in batches_t2_flagship)
    batches_t2_ollama = plan_question_batches(sources_48[:4], ollama_local, tier="tier2_deep")
    assert [len(b) for b in batches_t2_ollama] == [1, 1, 1, 1]


def test_quote_grounded_formula_tolerant_handles_latex_and_blocks_fabrications():
    source_prob = (
        "设事件 A, B 满足 P ( A | B ) = P(AB) / P(B)，且函数在闭区间［ａ，ｂ］上\n"
        "连续满足 \\left( x + 1 \\right)^{2} ≥ 0，不放回连续抽取两次。"
    )
    # Must accept LaTeX/whitespace/width/linebreak variants of real source text.
    assert quote_grounded_formula_tolerant(source_prob, "$P(A|B)$") is True
    assert quote_grounded_formula_tolerant(source_prob, r"\$P(A \mid B) = \frac{P(AB)}{P(B)}\$") is True
    assert quote_grounded_formula_tolerant(source_prob, "(x+1)^2 >= 0") is True
    assert quote_grounded_formula_tolerant(source_prob, "在闭区间[a,b]上连续") is True
    assert quote_grounded_formula_tolerant(source_prob, "不放回") is True

    # Must strictly reject fabricated conditions and mutated mathematical operators.
    assert quote_grounded_formula_tolerant(source_prob, "$P(A+B)$") is False
    assert quote_grounded_formula_tolerant(source_prob, "$P(B|A)$") is False
    assert quote_grounded_formula_tolerant(source_prob, "每次抽取后放回袋中") is False
    assert quote_grounded_formula_tolerant(source_prob, "函数在整个实数轴上单调递增") is False
    assert quote_grounded_formula_tolerant(source_prob, "a") is False


@pytest.mark.asyncio
async def test_run_tier1_question_scan_reconciles_missing_unknown_duplicate_and_caches(tmp_path):
    engine, sessions = await _make_db(tmp_path, "tier1_scan.db")
    try:
        async with sessions.begin() as db:
            sources = []
            for i in range(1, 49):
                src = QuestionSource(
                    user_id=1,
                    source_kind="exam",
                    source_id=101,
                    source_revision="rev_v1",
                    locator=f"item:{i}",
                    part_path="",
                    item_no=str(i),
                    item_revision=f"itemrev_{i}",
                    stem=f"第 {i} 题：不放回抽取两次，判断第 {i} 种信息条件下的红球概率。",
                    options_json=["A. 1/2", "B. 3/5"],
                    official_answer="B" if i <= 47 else None,
                    answer_origin="official_key" if i <= 47 else "none",
                    needs_visual=(i == 47),
                    page_image_refs=["/uploads/page_4.png"] if i == 47 else None,
                    usability_level="verifiable" if i <= 47 else "practice",
                )
                db.add(src)
                sources.append(src)
            await db.flush()
            source_ids = [int(s.id) for s in sources]
            missing_target_id = str(source_ids[-1])
            first_id = str(source_ids[0])

        def _handler(call_idx: int, prompt_str: str):
            req = json.loads(prompt_str)
            req_items = req["items"]
            if call_idx == 0:
                # Omit the last item, add an unknown fabricated ID, and add a duplicate for item #1!
                out_items = [
                    {
                        "item_id": it["item_id"],
                        "capability_tag": "条件概率" if it["item_id"] != first_id else "首次保留标签",
                        "structural_signature": f"不放回条件结构-{it['item_no']}",
                        "key_condition": "不放回抽取",
                        "novel_vs_sibling": it["item_no"] in ("1", "9", "48"),
                        "difficulty_signals": ["条件容易遗漏"],
                        "needs_review_reason": "",
                    }
                    for it in req_items
                    if it["item_id"] != missing_target_id
                ]
                out_items.append({
                    "item_id": "999999",
                    "capability_tag": "伪造ID",
                    "structural_signature": "应被丢弃",
                    "key_condition": "fake",
                    "novel_vs_sibling": True,
                })
                out_items.append({
                    "item_id": first_id,
                    "capability_tag": "重复覆盖标签应被忽略",
                    "structural_signature": "duplicate",
                    "key_condition": "dup",
                    "novel_vs_sibling": False,
                })
                return {"summary_index": "本卷聚焦不放回条件概率辨析", "items": out_items}

            # Targeted retry call MUST receive ONLY the 1 missing item!
            return {
                "summary_index": "补扫第48题",
                "items": [
                    {
                        "item_id": it["item_id"],
                        "capability_tag": "全概率与对称性",
                        "structural_signature": "未观测首球颜色的边际概率",
                        "key_condition": "第一次不看颜色",
                        "novel_vs_sibling": True,
                        "difficulty_signals": ["直觉混淆不放回与信息更新"],
                        "needs_review_reason": "",
                    }
                    for it in req_items
                ],
            }

        # Text-only large-window cloud provider (vision disabled -> item 47 marked needs_check)
        provider = _make_provider(
            model="gpt-4o-mini",
            context_window=128_000,
            max_output=8_192,
            supports_images=False,
            handler=_handler,
        )

        res = await run_tier1_question_scan(sessions, 1, sources, provider_override=provider)
        assert res["status"] == "completed"
        assert res["batches"] == 1
        assert res["scanned"] == 48
        assert res["skipped"] == 0
        assert res["missing"] == []
        assert len(res["analyses"]) == 48

        # Exactly 2 LLM calls: 1 full 48-item batch + 1 targeted retry containing ONLY the 1 missing item.
        assert len(provider.calls) == 2
        first_req = json.loads(provider.calls[0]["prompt"])
        retry_req = json.loads(provider.calls[1]["prompt"])
        assert len(first_req["items"]) == 48
        assert len(retry_req["items"]) == 1
        assert retry_req["items"][0]["item_id"] == missing_target_id

        async with sessions() as db:
            persisted = list((await db.scalars(
                select(QuestionAnalysis).where(
                    QuestionAnalysis.user_id == 1,
                    QuestionAnalysis.tier == "tier1_scan",
                    QuestionAnalysis.analyzer_version == ANALYZER_VERSION,
                )
            )).all())
            assert len(persisted) == 48
            by_sid = {int(r.question_source_id): r for r in persisted}
            assert 999999 not in by_sid
            assert by_sid[int(first_id)].capability_tag == "首次保留标签"
            assert by_sid[int(missing_target_id)].capability_tag == "全概率与对称性"
            # Item 47 needs visual on text-only model -> server enforces needs_check
            item_47_row = by_sid[source_ids[46]]
            assert item_47_row.usability_level == "needs_check"
            assert item_47_row.status == "needs_check"
            assert item_47_row.payload_json["needs_review_reason"] == "needs_visual_model"

        # Second scan without force skips all 48 cached rows with 0 extra LLM calls!
        res_cached = await run_tier1_question_scan(sessions, 1, sources, provider_override=provider)
        assert res_cached["status"] == "completed"
        assert res_cached["scanned"] == 0
        assert res_cached["skipped"] == 48
        assert res_cached["batches"] == 0
        assert len(provider.calls) == 2

        # Cross-user isolation: user 2 cannot scan user 1's sources.
        res_other = await run_tier1_question_scan(sessions, 2, sources, provider_override=provider)
        assert res_other["scanned"] == 0
        assert res_other["analyses"] == []
        assert len(provider.calls) == 2
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_ensure_tier2_deep_analysis_caches_grounds_formulas_and_enforces_provenance(tmp_path):
    engine, sessions = await _make_db(tmp_path, "tier2_deep.db")
    try:
        async with sessions.begin() as db:
            blank_src = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=201,
                source_revision="rev_blank",
                locator="item:1",
                part_path="",
                item_no="1",
                item_revision="rev_q1_v1",
                shared_context="袋中有 3 个红球和 2 个蓝球，不放回连续抽取两次。",
                stem="已知条件概率满足 P ( A | B ) = 1/2，求第一次不看颜色时第二次为红球的概率并说明理由。",
                options_json=None,
                official_answer=None,
                answer_origin="none",
                needs_visual=False,
                usability_level="practice",
            )
            keyed_src = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=202,
                source_revision="rev_keyed",
                locator="item:2",
                part_path="",
                item_no="2",
                item_revision="rev_q2_v1",
                stem="在 TCP 拥塞控制中，若仅发生三次冗余 ACK 而未发生超时重传，拥塞窗口如何调整？",
                options_json=None,
                official_answer="进入快恢复，ssthresh 减半，cwnd 设为 ssthresh（或加 3 MSS），不降回 1 MSS。",
                answer_origin="official_key",
                needs_visual=False,
                usability_level="verifiable",
            )
            db.add_all([blank_src, keyed_src])
            await db.flush()
            blank_id, keyed_id = int(blank_src.id), int(keyed_src.id)

        def _t2_handler(_idx: int, prompt_str: str):
            req = json.loads(prompt_str)
            if req["item_id"] == str(blank_id):
                return {
                    "capability_tag": "条件概率与信息更新",
                    "structural_signature": "不放回未观测首球求二次红球概率",
                    "direct_target": "区分物理不放回与观察者信息更新对边际概率的影响",
                    "inferred_targets": ["全概率公式加权"],
                    "extension_targets": ["贝叶斯后验逆推"],
                    "target_origin": "chapter_anchor",
                    "cues": [
                        {"quote": "$P(A|B)$", "role": "公式格式不同但应容错命中原文"},
                        {"quote": "不放回连续抽取两次", "role": "来自 shared_context 的关键条件"},
                        {"quote": "题目假定每次抽后立即放回", "role": "伪造条件应被拦截"},
                    ],
                    "key_steps": ["分第一次为红/蓝两种情况", "按全概率加权或对称性得 3/5"],
                    "alternatives": ["对称性直接论证：任一位置抽到红球概率均为 3/5"],
                    "counterfactual_directions": [
                        {
                            "changed_condition": "改为已知第一次颜色为红",
                            "expected_shift": "样本空间条件更新为 2 红 2 蓝，概率由 3/5 变为 1/2",
                        }
                    ],
                    "rubric": "必须说明理由，仅写数值 3/5 不能判定理解信息更新边界。",
                    # Model tries to cheat and escalate provenance & usability!
                    "answer_origin": "official_key",
                    "usability_level": "reserved",
                }
            return {
                "capability_tag": "TCP 拥塞控制",
                "structural_signature": "三次冗余 ACK 与超时重传的窗口回退边界",
                "direct_target": "区分快恢复与慢启动回退的触发条件",
                "inferred_targets": ["ssthresh 更新规则"],
                "extension_targets": ["BBR 拥塞控制比较"],
                "target_origin": "question_text",
                "cues": [
                    {"quote": "三次冗余 ACK 而未发生超时重传", "role": "决定进入快恢复而非重置为 1 MSS"}
                ],
                "key_steps": ["识别非超时丢包信号", "执行快重传与快恢复"],
                "alternatives": ["区分 Tahoe 与 Reno 的差异回答"],
                "counterfactual_directions": [
                    {
                        "changed_condition": "改为发生超时重传（RTO 超时）",
                        "expected_shift": "cwnd 必须立即回退到 1 MSS 并重新进入慢启动",
                    }
                ],
                "rubric": "答出 ssthresh 减半且 cwnd 不归 1 即可。",
                # Model tries to self-escalate verifiable -> reserved!
                "usability_level": "reserved",
            }

        provider = _make_provider(model="gpt-5", handler=_t2_handler)

        # 1) Blank source Tier 2 JIT run
        res1 = await ensure_tier2_deep_analysis(
            sessions,
            1,
            blank_id,
            chapter_distillation_text="核心边界：未观测首球结果时不改变边际概率。",
            provider_override=provider,
        )
        assert res1["cached"] is False
        assert res1["status"] == "ready"
        assert len(provider.calls) == 1
        # Formula cue & shared_context cue verified; fabricated cue isolated in ungrounded_cues!
        verified_quotes = [c["quote"] for c in res1["cues"]]
        ungrounded_quotes = [c["quote"] for c in res1["ungrounded_cues"]]
        assert "$P(A|B)$" in verified_quotes
        assert "不放回连续抽取两次" in verified_quotes
        assert "题目假定每次抽后立即放回" not in verified_quotes
        assert "题目假定每次抽后立即放回" in ungrounded_quotes
        # Server strictly rejects model self-claimed official_key / reserved!
        assert res1["answer_origin"] == "none"
        assert res1["usability_level"] == "practice"

        # 2) Second call hits cache with 0 extra LLM calls!
        res1_cached = await ensure_tier2_deep_analysis(
            sessions, 1, blank_id, provider_override=provider,
        )
        assert res1_cached["cached"] is True
        assert res1_cached["analysis_id"] == res1["analysis_id"]
        assert len(provider.calls) == 1

        # 3) Non-math CS/408 keyed source: server caps model's "reserved" claim at "verifiable".
        res2 = await ensure_tier2_deep_analysis(
            sessions, 1, keyed_id, provider_override=provider,
        )
        assert res2["cached"] is False
        assert res2["answer_origin"] == "official_key"
        assert res2["usability_level"] == "verifiable"
        assert len(res2["counterfactual_directions"]) == 1
        assert len(provider.calls) == 2

        # 4) Visual question marked needs_check at Tier 0 resolves cleanly on a vision model with page images,
        #    while staying needs_check on a text-only model.
        async with sessions.begin() as db:
            vis_src = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=203,
                source_revision="rev_vis",
                locator="item:3",
                part_path="",
                item_no="3",
                item_revision="rev_q3_v1",
                stem="如图所示电路中，开关 S 闭合瞬间电感电流 i_L(0+) 为多少？",
                official_answer="0 A",
                answer_origin="official_key",
                needs_visual=True,
                page_image_refs=["/uploads/circuit_p2.png"],
                usability_level="needs_check",
            )
            db.add(vis_src)
            await db.flush()
            vis_id = int(vis_src.id)

        vis_reply = lambda _i, _p: {
            "capability_tag": "换路定则",
            "structural_signature": "含图一阶 RL 电路换路瞬间电流连续性",
            "direct_target": "识别电感电流不能跃变",
            "cues": [{"quote": "电感电流 i_L(0+)", "role": "换路定则核心约束"}],
            "key_steps": ["先求稳态 i_L(0-)", "利用换路定则得 i_L(0+)=i_L(0-)"],
            "alternatives": [],
            "counterfactual_directions": [{"changed_condition": "把电感换成电容", "expected_shift": "改为电容电压连续"}],
            "rubric": "答出 0 A 与电感电流连续理由",
            "usability_level": "verifiable",
        }
        text_only = _make_provider(model="deepseek-chat", supports_images=False, handler=vis_reply)
        res_vis_text = await ensure_tier2_deep_analysis(sessions, 1, vis_id, provider_override=text_only)
        assert res_vis_text["usability_level"] == "needs_check"
        assert res_vis_text["status"] == "needs_check"

        vision_model = _make_provider(model="gpt-5", supports_images=True, handler=vis_reply)
        res_vis_ok = await ensure_tier2_deep_analysis(sessions, 1, vis_id, provider_override=vision_model, force=True)
        assert res_vis_ok["usability_level"] == "verifiable"
        assert res_vis_ok["status"] == "ready"
        assert json.loads(vision_model.calls[0]["prompt"])["page_image_refs"] == ["/uploads/circuit_p2.png"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_question_dispute_suspends_retracts_wrong_question_and_invalidates_on_correction(tmp_path):
    engine, sessions = await _make_db(tmp_path, "dispute.db")
    try:
        async with sessions.begin() as db:
            mat = Material(id=1, user_id=1, title="概率真题.md", file_type="md", content="raw")
            db.add(mat)
            await db.flush()
            ch = Chapter(id=1, material_id=1, title="第1章", order_index=1, content="raw")
            db.add(ch)
            await db.flush()
            q = Question(
                id=10,
                user_id=1,
                chapter_id=1,
                question_type="short_answer",
                content="不放回抽两次，第一次不看颜色，第二次为红的概率是多少？",
                answer="1/2",
            )
            db.add(q)
            await db.flush()
            qr = QuizRecord(question_id=10, user_answer="3/5", is_correct=False, time_spent=45)
            wq = WrongQuestion(user_id=1, question_id=10, wrong_count=1, retracted_at=None)
            db.add_all([qr, wq])
            await db.flush()
            qr_id, wq_id = int(qr.id), int(wq.id)

            src = QuestionSource(
                user_id=1,
                source_kind="exam",
                source_id=1,
                source_revision="rev1",
                locator="item:1",
                part_path="",
                item_no="1",
                item_revision="rev_orig_v1",
                stem=q.content,
                official_answer="1/2",
                answer_origin="official_key",
                question_id=10,
                usability_level="verifiable",
            )
            db.add(src)
            await db.flush()
            src_id = int(src.id)

            a_t1 = QuestionAnalysis(
                user_id=1,
                question_source_id=src_id,
                item_revision="rev_orig_v1",
                tier="tier1_scan",
                analyzer_version=ANALYZER_VERSION,
                status="ready",
                usability_level="verifiable",
                capability_tag="条件概率",
                structural_signature="原签名",
                payload_json={"key_condition": "不放回"},
            )
            a_t2 = QuestionAnalysis(
                user_id=1,
                question_source_id=src_id,
                item_revision="rev_orig_v1",
                tier="tier2_deep",
                analyzer_version=ANALYZER_VERSION,
                status="ready",
                usability_level="verifiable",
                capability_tag="条件概率",
                structural_signature="原精析",
                payload_json={"direct_target": "边际概率", "alternatives": []},
            )
            db.add_all([a_t1, a_t2])
            await db.flush()

        # 1) Cross-user dispute attempt rejected safely.
        async with sessions.begin() as db:
            denied = await report_question_dispute(
                db, 2, src_id, reason_code="wrong_answer", note="other user",
            )
            assert denied["status"] == "not_found"

        # 2) Owner reports dispute -> suspends source & analyses, retracts WrongQuestion, preserves QuizRecord!
        async with sessions.begin() as db:
            rep = await report_question_dispute(
                db,
                1,
                src_id,
                reason_code="wrong_answer",
                note="标准答案把未观测错当成已知红球",
                alternative_solution="对称性直接推出 3/5",
            )
            assert rep["status"] == "ok"
            assert rep["dispute_state"] == "disputed"
            assert rep["affected_analyses"] == 2
            assert rep["retracted_wrong_question_id"] == wq_id

        async with sessions() as db:
            live_src = await db.get(QuestionSource, src_id)
            assert live_src.dispute_state == "disputed"
            assert "wrong_answer" in (live_src.dispute_note or "")
            assert live_src.usability_level == "needs_check"

            live_wq = await db.get(WrongQuestion, wq_id)
            assert live_wq is not None and live_wq.retracted_at is not None
            live_qr = await db.get(QuizRecord, qr_id)
            assert live_qr is not None and live_qr.user_answer == "3/5"  # Original attempt NEVER deleted!

            rows = list((await db.scalars(
                select(QuestionAnalysis).where(QuestionAnalysis.question_source_id == src_id)
            )).all())
            assert all(r.status == "disputed" for r in rows)
            assert any("对称性直接推出 3/5" in (r.payload_json or {}).get("alternatives", []) for r in rows)

        # 3) Confirm valid restores source & analyses to ready.
        async with sessions.begin() as db:
            conf = await resolve_question_dispute(
                db, 1, src_id, action="confirm_valid", note="暂恢复复核",
            )
            assert conf["status"] == "ok"
            assert conf["dispute_state"] == "resolved_valid"
            assert conf["updated_analyses"] == 2

        async with sessions() as db:
            rows = list((await db.scalars(
                select(QuestionAnalysis).where(QuestionAnalysis.question_source_id == src_id)
            )).all())
            assert all(r.status == "ready" for r in rows)

        # 4) Apply user correction -> updates answer, answer_origin, item_revision, supersedes old analyses.
        async with sessions.begin() as db:
            corr = await resolve_question_dispute(
                db, 1, src_id, action="apply_correction", corrected_answer="3/5", note="核对教材勘误",
            )
            assert corr["status"] == "ok"
            assert corr["dispute_state"] == "resolved_updated"
            assert corr["answer_origin"] == "user_corrected"
            assert corr["official_answer"] == "3/5"
            assert corr["item_revision"] != "rev_orig_v1"
            new_rev = corr["item_revision"]

        async with sessions() as db:
            old_rows = list((await db.scalars(
                select(QuestionAnalysis).where(
                    QuestionAnalysis.question_source_id == src_id,
                    QuestionAnalysis.item_revision == "rev_orig_v1",
                )
            )).all())
            assert len(old_rows) == 2
            assert all(r.status == "superseded" for r in old_rows)

        # 5) Next JIT Tier 2 run re-analyzes cleanly for the new item_revision!
        provider = _make_provider(
            model="gpt-5",
            handler=lambda _i, _p: {
                "capability_tag": "边际概率",
                "structural_signature": "未观测首球颜色保持边际概率",
                "direct_target": "正确区分不放回与信息更新",
                "cues": [{"quote": "第一次不看颜色", "role": "核心前提"}],
                "key_steps": ["由对称性得 3/5"],
                "alternatives": [],
                "counterfactual_directions": [{"changed_condition": "已知首次为红", "expected_shift": "变为 1/2"}],
                "rubric": "答出 3/5 及理由",
            },
        )
        fresh = await ensure_tier2_deep_analysis(sessions, 1, src_id, provider_override=provider)
        assert fresh["cached"] is False
        assert fresh["item_revision"] == new_rev
        assert fresh["answer_origin"] == "user_corrected"
        assert fresh["usability_level"] == "verifiable"
        assert len(provider.calls) == 1
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_exam_distillation_lossless_36_and_48_items_with_tail_conditions_and_compact_keys(tmp_path):
    engine, sessions = await _make_db(tmp_path, "exam_lossless.db")
    try:
        # 1) Verify split_exam_items preserves >1200 char stems, 7 options (A-G), and compact answer tables.
        long_stem_prefix = "背景条件说明：" + ("假设系统满足稳定性与边界可测性约束。" * 70)
        tail_negation = "特别注意：本题明确要求在非满射且不得假定函数单调递增的前提下作答。"
        assert len(long_stem_prefix) > 1200
        sample_exam = (
            f"1. {long_stem_prefix}{tail_negation}\n"
            "A. 选项一\nB. 选项二\nC. 选项三\nD. 选项四\nE. 选项五\nF. 选项六\nG. 以上均不成立\n"
            "2. 第二题题干内容足够长用于校验紧凑答案表映射。\n"
            "3. 第三题题干内容足够长用于校验紧凑答案表映射。\n"
            "4. 第四题题干内容足够长用于校验紧凑答案表映射。\n"
            "5. 第五题题干内容足够长用于校验紧凑答案表映射。\n"
            "参考答案\n"
            "1-5 GBCDA\n"
        )
        split_sample = split_exam_items(sample_exam)
        assert len(split_sample) == 5
        assert tail_negation in split_sample[0].stem
        assert len(split_sample[0].options) == 7
        assert split_sample[0].options[-1].startswith("G.")
        assert [it.official_answer for it in split_sample] == ["G", "B", "C", "D", "A"]
        assert all(it.answer_origin == "official_key" for it in split_sample)

        # 2) Build a 36-item exam and a 48-item long exam (>14k chars, exceeding old 30-item & 12k caps!)
        tail_cond_7 = (
            "第7条极长前提条件："
            + ("在讨论非齐次线性微分方程解空间结构与边界奇点约束时必须逐项核验系数连续性与区间端点收敛性，" * 3)
            + "且严禁忽略末尾否定词：不得默认初始条件为零！"
        )
        assert len(tail_cond_7) > 160

        def _build_long_exam(n: int) -> str:
            lines = []
            for i in range(1, n + 1):
                pad = "本题综合考查函数连续性、导数边界、积分换元以及条件约束判定逻辑。" * 8
                extra = f" 尾题关键否定条件：{tail_cond_7}" if i == n else ""
                lines.append(f"{i}. 第 {i} 题：{pad}{extra}")
            return "\n".join(lines)

        exam_36_text = _build_long_exam(36)
        exam_48_text = _build_long_exam(48)
        assert len(exam_48_text) > 12_000

        async with sessions.begin() as db:
            db.add_all([
                Material(id=36, user_id=1, title="数学/36题模拟卷.md", content=exam_36_text, doc_role="exam", doc_role_source="manual"),
                Material(id=48, user_id=1, title="数学/48题长卷.md", content=exam_48_text, doc_role="exam", doc_role_source="manual"),
            ])
            await db.flush()

        def _exam_echo_handler(_idx: int, prompt_str: str):
            # Must NEVER be sliced mid-JSON!
            req = json.loads(prompt_str)
            batch_items = req["items"]
            analyses = []
            for it in batch_items:
                no = it["item_no"]
                given_list = [f"条件{k}" for k in range(1, 7)] + [tail_cond_7] if no in ("36", "48") else ["基础条件"]
                analyses.append({
                    "item_no": no,
                    "target_concept": f"考点-{no}",
                    "given": given_list,
                    "missing": [f"缺失边界-{no}"],
                    "trap": f"陷阱-{no}",
                })
            return {
                "summary_index": f"覆盖批次 {batch_items[0]['item_no']}-{batch_items[-1]['item_no']}",
                "high_freq_topics": [{"topic": "综合边界判定", "item_nos": [it["item_no"] for it in batch_items]}],
                "if_then_heuristics": [{"trigger": "出现长条件否定句", "strategy": "先标记末尾否定词", "boundary": "不可截断"}],
                "examiner_traps": ["忽略末尾否定词"],
                "counterfactual_variants": ["去掉否定词后结论反转"],
                "item_analyses": analyses,
            }

        # Large-window cloud model: all 36 items in 1 pass, and all 48 items in 1 pass!
        big_provider_36 = _make_provider(model="gpt-5", context_window=128_000, max_output=8_192, handler=_exam_echo_handler)
        r36 = await run_exam_distillation(sessions, 1, 36, now=NOW, provider_override=big_provider_36, force=True)
        assert r36["status"] == "completed"
        assert r36["split_items"] == 36
        assert len(big_provider_36.calls) == 1
        sent_36 = json.loads(big_provider_36.calls[0]["prompt"])["items"]
        assert [it["item_no"] for it in sent_36] == [str(i) for i in range(1, 37)]

        big_provider_48 = _make_provider(model="gpt-5", context_window=128_000, max_output=8_192, handler=_exam_echo_handler)
        r48 = await run_exam_distillation(sessions, 1, 48, now=NOW, provider_override=big_provider_48, force=True)
        assert r48["status"] == "completed"
        assert r48["split_items"] == 48
        assert len(big_provider_48.calls) == 1
        sent_48 = json.loads(big_provider_48.calls[0]["prompt"])["items"]
        assert [it["item_no"] for it in sent_48] == [str(i) for i in range(1, 49)]

        async with sessions() as db:
            d48 = await db.scalar(
                select(MaterialDistillation).where(
                    MaterialDistillation.user_id == 1,
                    MaterialDistillation.material_id == 48,
                    MaterialDistillation.scope_key == "exam",
                )
            )
            assert d48 is not None
            item_analyses = d48.payload_json["item_analyses"]
            assert len(item_analyses) == 48  # Old 40-item cap is GONE!
            last_analysis = item_analyses[-1]
            assert last_analysis["item_no"] == "48"
            assert len(last_analysis["given"]) == 7  # Old 6-condition cap is GONE!
            assert "不得默认初始条件为零" in last_analysis["given"][6]  # Old 160-char cap is GONE!

            # Tier 0 QuestionSource rows were also synced losslessly for all 48 items!
            synced_q_sources = list((await db.scalars(
                select(QuestionSource).where(
                    QuestionSource.user_id == 1,
                    QuestionSource.source_id == 48,
                    QuestionSource.is_active.is_(True),
                )
            )).all())
            assert len(synced_q_sources) == 48

        # Small 4k/1k model: cleanly splits 48 items across multiple valid-JSON batches & merges all 48!
        small_provider_48 = _make_provider(
            model="gpt-4o-mini",
            context_window=4_096,
            max_output=1_024,
            handler=_exam_echo_handler,
        )
        r48_small = await run_exam_distillation(sessions, 1, 48, now=NOW, provider_override=small_provider_48, force=True)
        assert r48_small["status"] == "completed"
        assert r48_small["batches"] >= 2
        assert len(small_provider_48.calls) == r48_small["batches"]
        seen_nos: list[str] = []
        for call in small_provider_48.calls:
            # Every single batch prompt is complete valid JSON (zero slicing!)
            req = json.loads(call["prompt"])
            seen_nos.extend(it["item_no"] for it in req["items"])
        assert seen_nos == [str(i) for i in range(1, 49)]

        async with sessions() as db:
            d48_small = await db.scalar(
                select(MaterialDistillation).where(
                    MaterialDistillation.user_id == 1,
                    MaterialDistillation.material_id == 48,
                    MaterialDistillation.scope_key == "exam",
                )
            )
            assert len(d48_small.payload_json["item_analyses"]) == 48
            assert d48_small.payload_json["item_analyses"][-1]["item_no"] == "48"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_silent_tier1_question_scan_auto_enqueues_discovers_and_handles_failure(tmp_path):
    """Tier-1 question indexing runs silently in background without manual user clicks:
    1) Pre-existing unindexed QuestionSource rows are auto-discovered and scanned;
    2) Already-indexed sources are not re-scanned;
    3) Provider timeout cleanly marks AgentJob failed with string fingerprint (no stuck running).
    """
    from app.models.agent import AgentJob
    from app.services.question_distillation_service import (
        QUESTION_TIER1_AGENT,
        QUESTION_TIER1_TASK,
        TIER1_SCAN,
        enqueue_tier1_question_scan,
        run_due_tier1_question_scans,
    )

    engine, sessions = await _make_db(tmp_path, "silent_tier1.db")
    try:
        async with sessions.begin() as db:
            db.add(Material(
                id=77,
                user_id=1,
                title="2024考研数学真题.pdf",
                file_type="pdf",
                content="1. 求极限 lim_{x->0} (sin x)/x。\n参考答案：1",
                content_status="extracted",
            ))
            db.add(Material(
                id=78,
                user_id=1,
                title="2025考研数学真题.pdf",
                file_type="pdf",
                content="1. 求积分 int_0^1 x dx。\n参考答案：1/2",
                content_status="extracted",
            ))
            await db.flush()
            db.add(QuestionSource(
                id=701,
                user_id=1,
                source_kind="exam",
                source_id=77,
                source_revision="rev1",
                locator="q1",
                part_path="",
                item_no="1",
                stem="求极限 lim_{x->0} (sin x)/x",
                official_answer="1",
                answer_origin="official_key",
                usability_level="verifiable",
                item_revision="irev1",
                is_active=True,
                dispute_state="none",
            ))
            db.add(QuestionSource(
                id=702,
                user_id=1,
                source_kind="exam",
                source_id=78,
                source_revision="rev1",
                locator="q1",
                part_path="",
                item_no="1",
                stem="求积分 int_0^1 x dx",
                official_answer="1/2",
                answer_origin="official_key",
                usability_level="verifiable",
                item_revision="irev2",
                is_active=True,
                dispute_state="none",
            ))

        def _ok_handler(_idx: int, prompt: str) -> str:
            req = json.loads(prompt)
            return json.dumps({
                "summary_index": "微积分基础题索引",
                "items": [
                    {
                        "item_id": str(it["item_id"]),
                        "capability_tag": "基础微积分计算",
                        "structural_signature": "基础极限与定积分求解",
                        "novel_vs_sibling": True,
                        "needs_review_reason": "",
                    }
                    for it in req["items"]
                ],
            }, ensure_ascii=False)

        ok_provider = _make_provider(model="gpt-5", handler=_ok_handler)

        # Auto-discovery finds unindexed material 77 without any manual enqueue or UI click
        processed = await run_due_tier1_question_scans(
            sessions, limit=1, now=NOW, provider_override=ok_provider,
        )
        assert processed == 1

        async with sessions() as db:
            ana = await db.scalar(
                select(QuestionAnalysis).where(
                    QuestionAnalysis.user_id == 1,
                    QuestionAnalysis.question_source_id == 701,
                    QuestionAnalysis.tier == TIER1_SCAN,
                )
            )
            assert ana is not None
            assert ana.status == "ready"
            assert ana.capability_tag == "基础微积分计算"
            # Re-enqueueing already-indexed material 77 is a no-op
            requeued = await enqueue_tier1_question_scan(db, 1, 77, delay_seconds=0, now=NOW)
            assert requeued is False

        # Provider timeout on material 78 marks job failed cleanly (never stuck in running)
        def _timeout_handler(_idx: int, _prompt: str) -> str:
            raise TimeoutError("simulated timeout")

        fail_provider = _make_provider(model="gpt-5", handler=_timeout_handler)
        processed_fail = await run_due_tier1_question_scans(
            sessions, limit=1, now=NOW, provider_override=fail_provider,
        )
        assert processed_fail == 1

        async with sessions() as db:
            fail_job = await db.scalar(
                select(AgentJob).where(
                    AgentJob.user_id == 1,
                    AgentJob.agent == QUESTION_TIER1_AGENT,
                    AgentJob.task == QUESTION_TIER1_TASK,
                    AgentJob.run_key.like("qtier1:1:78:%"),
                )
            )
            assert fail_job is not None
            assert fail_job.status == "failed"
            assert fail_job.finished_at is not None
            assert isinstance(fail_job.result, dict)
            assert isinstance(fail_job.result.get("provider_fingerprint"), str)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_exam_distillation_projects_zero_token_tier1_index_and_avoids_double_llm_scan(tmp_path):
    """Unified base regression:
    1) Running exam distillation projects item_analyses directly into QuestionAnalysis(tier='tier1_scan')
       with 0 extra LLM calls and does NOT enqueue a duplicate Tier-1 scan;
    2) Duplicate section numbering (s1:q1 vs s2:q1) & sub-questions (15(1)) project accurately;
    3) Disputed / user-corrected / reserved QuestionSource rows are preserved across re-syncs;
    4) Pre-existing distilled exams backfill Tier-1 with 0 LLM tokens when run_due_tier1_question_scans runs.
    """
    from app.models.agent import AgentJob
    from app.models.material_distillation import MaterialDistillation
    from app.services.exam_distillation_service import run_exam_distillation
    from app.services.question_distillation_service import (
        ANALYZER_VERSION,
        QUESTION_TIER1_AGENT,
        QUESTION_TIER1_TASK,
        TIER1_SCAN,
        enqueue_tier1_question_scan,
        run_due_tier1_question_scans,
    )
    from app.services.question_source_service import sync_material_question_sources

    engine, sessions = await _make_db(tmp_path, "exam_zero_token_proj.db")
    try:
        exam_content = (
            "一、选择题\n"
            "1. 若函数 f(x) 在 x=0 处可导且 f(0)=0，则 lim_{x->0} f(x)/x 等于（ ）。\n"
            "A. f'(0)\nB. 0\nC. 1\nD. 不存在\n"
            "二、解答题\n"
            "1. 已知矩阵 A 对称正定，试证明 A 的全部特征值均为正数，并求其逆矩阵特征值。\n"
            "参考答案：\n"
            "1. A\n"
        )
        async with sessions.begin() as db:
            db.add(Material(
                id=88,
                user_id=1,
                title="2024高等数学真题.pdf",
                file_type="pdf",
                doc_role="exam",
                content=exam_content,
                content_status="extracted",
            ))

        def _exam_handler(_idx: int, prompt: str) -> str:
            req = json.loads(prompt)
            analyses = []
            for it in req["items"]:
                no = str(it["item_no"])
                if "可导" in it["stem"]:
                    analyses.append({
                        "item_no": no,
                        "target_concept": "导数定义与极限",
                        "structural_signature": "利用导数定义求商式极限",
                        "key_condition": "f(x) 在 x=0 处可导且 f(0)=0",
                        "novel_vs_sibling": True,
                        "given": ["f(x) 在 x=0 可导", "f(0)=0"],
                        "missing": ["隐含增量形式"],
                        "trap": "忽略 f(0)=0 条件",
                    })
                else:
                    analyses.append({
                        "item_no": no,
                        "target_concept": "对称正定矩阵特征值",
                        "given": ["A 对称正定"],
                        "missing": ["x^T A x > 0 对任意非零向量成立"],
                        "trap": "漏写非零向量前提",
                    })
            return json.dumps({
                "summary_index": "覆盖导数定义与对称正定矩阵特征值两大高频考点",
                "high_freq_topics": [{"topic": "微积分与线代基础", "item_nos": [it["item_no"] for it in req["items"]]}],
                "if_then_heuristics": [{"trigger": "见对称正定", "strategy": "用二次型正定性证特征值>0", "boundary": "需非零向量"}],
                "examiner_traps": ["漏写非零向量前提"],
                "counterfactual_variants": ["将正定改为半正定则特征值可为 0"],
                "item_analyses": analyses,
            }, ensure_ascii=False)

        exam_provider = _make_provider(model="gpt-5", handler=_exam_handler)
        res = await run_exam_distillation(sessions, 1, 88, now=NOW, provider_override=exam_provider, force=True)
        assert res["status"] == "completed"
        assert res["tier1_projected"] == 2
        assert len(exam_provider.calls) == 1

        async with sessions() as db:
            q_sources = list((await db.scalars(
                select(QuestionSource)
                .where(QuestionSource.user_id == 1, QuestionSource.source_id == 88, QuestionSource.is_active.is_(True))
                .order_by(QuestionSource.id.asc())
            )).all())
            assert len(q_sources) == 2

            t1_rows = list((await db.scalars(
                select(QuestionAnalysis)
                .where(
                    QuestionAnalysis.user_id == 1,
                    QuestionAnalysis.question_source_id.in_([int(s.id) for s in q_sources]),
                    QuestionAnalysis.tier == TIER1_SCAN,
                    QuestionAnalysis.analyzer_version == ANALYZER_VERSION,
                )
                .order_by(QuestionAnalysis.question_source_id.asc())
            )).all())
            assert len(t1_rows) == 2
            tags_by_sid = {int(a.question_source_id): a for a in t1_rows}
            for src in q_sources:
                ana = tags_by_sid[int(src.id)]
                assert ana.status == "ready"
                assert ana.item_revision == src.item_revision
                assert ana.payload_json.get("projected_from") == "exam_distillation"
                if "可导" in src.stem:
                    assert ana.capability_tag == "导数定义与极限"
                    assert ana.payload_json.get("key_condition") == "f(x) 在 x=0 处可导且 f(0)=0"
                else:
                    assert ana.capability_tag == "对称正定矩阵特征值"
                    assert "非零向量" in (ana.payload_json.get("key_condition") or "")

            # No duplicate Tier-1 LLM job was enqueued!
            qt1_job = await db.scalar(
                select(AgentJob).where(
                    AgentJob.user_id == 1,
                    AgentJob.agent == QUESTION_TIER1_AGENT,
                    AgentJob.task == QUESTION_TIER1_TASK,
                )
            )
            assert qt1_job is None

        # Running idle Tier-1 worker with an exploding provider MUST do 0 LLM calls on already-projected exam 88
        def _boom_handler(_idx: int, _prompt: str) -> str:
            raise AssertionError("Should never invoke LLM when exam distillation already projected Tier-1!")

        boom_provider = _make_provider(model="gpt-5", handler=_boom_handler)
        assert await run_due_tier1_question_scans(sessions, limit=2, now=NOW, provider_override=boom_provider) == 0

        # Protect user-corrected answers & reserved locks when re-syncing QuestionSource
        async with sessions.begin() as db:
            mat = await db.get(Material, 88)
            first_src = (await db.scalars(
                select(QuestionSource).where(QuestionSource.user_id == 1, QuestionSource.source_id == 88).order_by(QuestionSource.id.asc())
            )).first()
            assert first_src is not None
            first_src.answer_origin = "user_corrected"
            first_src.official_answer = "B"
            first_src.usability_level = "reserved"
            saved_rev = first_src.item_revision
            await db.flush()
            await sync_material_question_sources(db, 1, mat, source_kind="exam")
            await db.flush()
            reloaded = await db.get(QuestionSource, first_src.id)
            assert reloaded is not None
            assert reloaded.answer_origin == "user_corrected"
            assert reloaded.official_answer == "B"
            assert reloaded.usability_level == "reserved"
            assert reloaded.item_revision == saved_rev

        # Pre-existing legacy exam distillation (no Tier-1 rows yet) backfills with 0 LLM tokens!
        async with sessions.begin() as db:
            mat_old = Material(
                id=89,
                user_id=1,
                title="2023真题老卷.pdf",
                file_type="pdf",
                doc_role="exam",
                content="1. 求方程 x^2 - 1 = 0 的全部实数解。\n参考答案：1. x=1 或 x=-1",
                content_status="extracted",
            )
            db.add(mat_old)
            await db.flush()
            old_srcs = await sync_material_question_sources(db, 1, mat_old, source_kind="exam")
            assert len(old_srcs) == 1
            from app.services.material_distillation_service import content_hash as _ch
            db.add(MaterialDistillation(
                user_id=1,
                material_id=89,
                chapter_id=None,
                scope="exam",
                scope_key="exam",
                source_hash=_ch(mat_old.content),
                extractor_version="v2",
                status="auto_verified",
                summary_index="一元二次方程求解",
                payload_json={
                    "summary_index": "一元二次方程求解",
                    "item_analyses": [{
                        "item_no": "1",
                        "target_concept": "一元二次方程求根",
                        "given": ["x^2 - 1 = 0"],
                        "missing": ["注意正负两根"],
                        "trap": "漏掉负根",
                    }],
                },
                model_name="legacy-exam-model",
                created_at=NOW,
                updated_at=NOW,
            ))
            await db.flush()
            assert await enqueue_tier1_question_scan(db, 1, 89, delay_seconds=0, now=NOW) is True

        # Worker completes the queued job via 0-token projection without calling boom_provider!
        done_n = await run_due_tier1_question_scans(sessions, limit=2, now=NOW, provider_override=boom_provider)
        assert done_n == 1
        assert len(boom_provider.calls) == 0

        async with sessions() as db:
            old_t1 = await db.scalar(
                select(QuestionAnalysis).where(
                    QuestionAnalysis.user_id == 1,
                    QuestionAnalysis.question_source_id == old_srcs[0].id,
                    QuestionAnalysis.tier == TIER1_SCAN,
                )
            )
            assert old_t1 is not None
            assert old_t1.status == "ready"
            assert old_t1.capability_tag == "一元二次方程求根"
    finally:
        await engine.dispose()
