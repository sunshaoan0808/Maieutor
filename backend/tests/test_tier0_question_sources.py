"""Tier 0 lossless question source extraction, cross-file answer binding, and versioned sync tests."""
from __future__ import annotations

import json

import pytest
import pytest_asyncio
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import app.models  # noqa: F401
from app.database import Base, _configure_sqlite_connection
from app.models.material import Chapter, Material
from app.models.question_distillation import QuestionAnalysis, QuestionSource
from app.models.user import User
from app.services.question_source_service import (
    compute_item_revision,
    extract_exam_items_lossless,
    extract_structured_json_questions,
    find_sibling_answer_material,
    get_question_source_progress,
    parse_compact_answer_map,
    partition_textbook_content,
    sync_material_question_sources,
)
from app.services.textbook_exercises import parse_exercises, parse_exercises_extended


@pytest_asyncio.fixture
async def db_session(tmp_path):
    """Isolated SQLite database with full schema and FK/UNIQUE enforcement."""
    db_file = tmp_path / "tier0_question_sources.db"
    engine = create_async_engine(f"sqlite+aiosqlite:///{db_file}")
    event.listen(engine.sync_engine, "connect", _configure_sqlite_connection)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    async with session_factory() as session:
        user = User(
            id=1,
            username="tier0_tester",
            email="tier0@example.com",
            hashed_password="x",
        )
        session.add(user)
        await session.flush()
        yield session
        await session.rollback()

    await engine.dispose()


def test_textbook_exercises_lossless_120_items_long_stem_7_options_examples_subquestions():
    long_body_lines = [
        f"第 {i} 行条件说明：系统在时间片轮转调度中维护就绪队列与等待队列的状态转移记录，参数配置为阈值 {i * 10}。"
        for i in range(1, 26)
    ]
    long_tail_condition = "特别注意：本题所有结论仅在非抢占式调度且不发生死锁的条件下成立，求平均周转时间？"
    long_stem_text = "\n".join(long_body_lines + [long_tail_condition])
    assert len(long_stem_text) > 1200

    long_answer_line1 = "第一段解析：" + "详细推导步骤说明" * 65
    long_answer_line2 = "第二段解析：边界条件校验与最终结果=42.5。"
    assert len(long_answer_line1 + long_answer_line2) > 450

    lines = [
        "# 第四章 操作系统调度与概率模型",
        "",
        "[P.18]",
        "例1 设随机变量 X 在 [0, 1] 上均匀分布，求 P(X = 0.5) 与 P(X <= 0.5)。",
        "解：因为连续型随机变量在单点处的概率为 0，故 P(X = 0.5) = 0；",
        "而 P(X <= 0.5) = 0.5。",
        "",
        "正文继续讲解连续型随机变量的分布函数性质，不应当被例题吞并。",
        "",
        "例题 2 已知函数 f(x) = x^2 - 4x + 3：",
        "(1) 求 f(x) 的对称轴；",
        "(2) 求 f(x) 的最小值。",
        "解：(1) x = 2 (2) 最小值为 -1",
        "",
        "Example 1: Prove that the sum of two even integers is even.",
        "Solution: Let a = 2m and b = 2n, then a + b = 2(m + n).",
        "",
        "## 课后习题",
        f"1. {long_stem_text}",
        "A. 选项一第一行",
        "选项一补充第二行",
        "B. 选项二",
        "C. 选项三",
        "D. 选项四",
        "E. 选项五",
        "F. 选项六",
        "G. 选项七（超过旧版 6 选项截断上限）",
        f"答案：{long_answer_line1}",
        long_answer_line2,
        "2. 设矩阵 A 为二阶对称矩阵，满足 tr(A) = 5 且 det(A) = 6：",
        "(1) 求 A 的全部特征值；",
        "(2) 求与 A 相似的对角矩阵。",
        "3. 考虑二叉树遍历算法：",
        "① 写出前序遍历序列；",
        "② 写出中序遍历序列。",
        "4. 下列关于进程与线程的说法中：",
        "① 进程是资源分配的基本单位",
        "② 线程是调度的基本单位",
        "其中正确的是（ ）",
        "A. ①②",
        "B. 仅①",
    ]
    for idx in range(5, 121):
        lines.append(f"{idx}. 第{idx}题：请分析编号 {idx} 对应的边界条件并给出结论？")

    lines.extend([
        "## 参考答案",
        "2. (1) 特征值为 2 和 3 (2) diag(2, 3)",
        "3. ① ABDECF ② DBEAFC",
        "4. A",
        "120. 第120题标准参考答案，绝不能被截断或泄露到题干。",
    ])
    text = "\n".join(lines)

    # Legacy parse_exercises: backward-compatible, zero 80 / 1000 / 16 / 400 caps.
    legacy_items = parse_exercises(text)
    assert len(legacy_items) == 120
    assert long_tail_condition in legacy_items[0].prompt
    assert "G. 选项七（超过旧版 6 选项截断上限）" in legacy_items[0].prompt
    assert "选项一补充第二行" in legacy_items[0].prompt
    assert long_answer_line1 in legacy_items[0].reference
    assert long_answer_line2 in legacy_items[0].reference
    assert "第一段解析" not in legacy_items[0].prompt
    assert "第120题" in legacy_items[-1].prompt
    assert all("第120题标准参考答案" not in it.prompt for it in legacy_items)

    # Extended parser: worked examples, sub-questions, trailing answers, cursor metadata.
    ext_items, meta = parse_exercises_extended(text)
    assert meta["total"] == len(ext_items)
    assert meta["next_offset"] is None
    assert meta["unscanned_ranges"] == []

    examples = [it for it in ext_items if it["is_example"]]
    assert len(examples) == 4  # 例1, 例题 2(1), 例题 2(2), Example 1
    assert examples[0]["item_no"] == "例1"
    assert examples[0]["page_no"] == 18
    assert "正文继续讲解" not in examples[0]["stem"]
    assert "正文继续讲解" not in examples[0]["official_answer"]
    assert "P(X <= 0.5) = 0.5" in examples[0]["official_answer"]
    assert examples[1]["part_path"] == "(1)"
    assert examples[1]["parent_ref"] == examples[2]["parent_ref"]
    assert "x = 2" in examples[1]["official_answer"]
    assert "-1" in examples[2]["official_answer"]
    assert examples[3]["item_no"] == "Example 1"
    assert "2(m + n)" in examples[3]["official_answer"]

    non_examples = [it for it in ext_items if not it["is_example"]]
    # Q1: long stem + 7 options + full multiline inline answer
    q1 = next(it for it in non_examples if it["item_no"] == "1")
    assert len(q1["stem"]) > 1200
    assert long_tail_condition in q1["stem"]
    assert len(q1["options"]) == 7
    assert q1["options"][0].endswith("选项一补充第二行")
    assert q1["options"][6].startswith("G.")
    assert q1["answer_origin"] == "inline_key"
    assert long_answer_line2 in q1["official_answer"]
    assert "第一段解析" not in q1["prompt"]

    # Q2: (1)/(2) sub-questions with parent_ref, part_path, shared_context, and split official_key
    q2_subs = [it for it in non_examples if it["parent_ref"] == "ex:2"]
    assert [s["part_path"] for s in q2_subs] == ["(1)", "(2)"]
    assert all("二阶对称矩阵" in s["shared_context"] for s in q2_subs)
    assert q2_subs[0]["answer_origin"] == "official_key"
    assert "2 和 3" in q2_subs[0]["official_answer"]
    assert "diag(2, 3)" in q2_subs[1]["official_answer"]

    # Q3: ①/② sub-questions
    q3_subs = [it for it in non_examples if it["parent_ref"] == "ex:3"]
    assert [s["part_path"] for s in q3_subs] == ["①", "②"]
    assert "ABDECF" in q3_subs[0]["official_answer"]
    assert "DBEAFC" in q3_subs[1]["official_answer"]

    # Q4: ①/② statements inside multiple-choice question stay unified (NOT split!)
    q4_items = [it for it in non_examples if it["locator"] == "ex:4"]
    assert len(q4_items) == 1
    assert q4_items[0]["part_path"] == ""
    assert len(q4_items[0]["options"]) == 2
    assert q4_items[0]["official_answer"] == "A"
    assert q4_items[0]["answer_origin"] == "official_key"

    # Q120: tail item matched unambiguously without leaking into prompt
    q120 = next(it for it in non_examples if it["item_no"] == "120")
    assert q120["answer_origin"] == "official_key"
    assert "第120题标准参考答案" in q120["official_answer"]
    assert "第120题标准参考答案" not in q120["prompt"]

    # Cursor paging with offset/limit/unscanned_ranges
    page1, meta1 = parse_exercises_extended(text, offset=0, limit=50)
    assert len(page1) == 50
    assert meta1["total"] == len(ext_items)
    assert meta1["next_offset"] == 50
    assert len(meta1["unscanned_ranges"]) == 1
    assert meta1["unscanned_ranges"][0]["start_offset"] == 50
    assert meta1["unscanned_ranges"][0]["end_offset"] == len(ext_items)

    page_rest, meta_rest = parse_exercises_extended(text, offset=50, limit=200)
    assert len(page1) + len(page_rest) == len(ext_items)
    assert meta_rest["next_offset"] is None
    assert meta_rest["unscanned_ranges"] == []


def test_textbook_ambiguous_trailing_answers_do_not_misbind():
    text = """## 1.1 练习
1. 第一节第1题：请说明定义？
## 1.2 练习
1. 第二节第1题：请说明性质？
2. 第二节第2题：请举例？
## 参考答案
1. 不确定属于哪一节的第1题答案
2. 唯一确定的第2题答案
"""
    items, _ = parse_exercises_extended(text)
    q1s = [it for it in items if it["item_no"] == "1"]
    q2 = next(it for it in items if it["item_no"] == "2")
    assert len(q1s) == 2
    assert len({it["locator"] for it in q1s}) == 2
    # Item 1 is duplicated across sections -> must NOT guess official_key
    assert all(it["answer_origin"] == "none" and it["official_answer"] == "" for it in q1s)
    # Item 2 is unambiguous -> matched cleanly
    assert q2["answer_origin"] == "official_key"
    assert q2["official_answer"] == "唯一确定的第2题答案"


def test_partition_textbook_content_clean_zones():
    chapter_text = """# 第二章 概率基础
条件概率的定义与乘法公式推导正文内容。
例1 抛掷两枚硬币，求至少出现一次正面的概率。
解：3/4。
## 课后习题
1. 为什么独立事件不一定互斥？
2. 计算条件概率 P(A|B)？
## 参考答案
1. 互斥要求交集为空，独立要求 P(AB)=P(A)P(B)。
2. P(AB)/P(B)。
## 本章小结
总结本章核心公式与边界。
"""
    zones = partition_textbook_content(chapter_text)
    assert "条件概率的定义" in zones["body_text"]
    assert "总结本章核心公式" in zones["body_text"]
    assert "为什么独立事件不一定互斥" not in zones["body_text"]
    assert "互斥要求交集为空" not in zones["body_text"]
    assert "为什么独立事件不一定互斥" in zones["exercise_text"]
    assert "互斥要求交集为空" not in zones["exercise_text"]
    assert "互斥要求交集为空" in zones["answer_text"]


def test_parse_compact_answer_map_ranges_and_multiline():
    long_explanation = "详细解答步骤：" + "根据泰勒展开与拉格朗日中值定理可得结论。" * 25
    assert len(long_explanation) > 400
    raw = f"""参考答案
1-5 ABCDA 6-10 BCDAA
11-15 B C D A A
16~20 TFTFT
21. {long_explanation}
第二行补充证明：当 x -> 0 时余项为 o(x^3)。
第22题：AB
"""
    ans = parse_compact_answer_map(raw)
    assert [ans[str(i)] for i in range(1, 6)] == list("ABCDA")
    assert [ans[str(i)] for i in range(6, 11)] == list("BCDAA")
    assert [ans[str(i)] for i in range(11, 16)] == list("BCDAA")
    assert [ans[str(i)] for i in range(16, 21)] == list("TFTFT")
    assert long_explanation in ans["21"]
    assert "第二行补充证明" in ans["21"]
    assert len(ans["21"]) > 420
    assert ans["22"] == "AB"


@pytest.mark.asyncio
async def test_exam_duplicate_sections_shared_passage_and_subquestions_persist(db_session):
    exam_text = """一、选择题
1. 下列关于哈希表冲突处理的说法中，正确的是（ ）
A. 开放定址法不会产生聚集
B. 链地址法装填因子可以大于 1
C. 线性探测一定优于二次探测
D. 哈希函数无需确定性
E. 链地址法不能删除元素
F. 双重散列不需要质数表长
G. 哈希表平均查找长度必为 O(n)

阅读下面材料，回答第2-3题：
某分布式存储系统采用三副本 Raft 共识协议，写操作需多数派节点持久化日志后返回。
2. 当 1 个从节点宕机时，系统是否仍可处理写请求？
A. 可以
B. 不可以
3. 若发生网络分区形成 1 节点与 2 节点两区，哪一侧可继续选举主节点？
A. 1 节点区
B. 2 节点区

二、解答题
1. 已知函数 f(x) = x^3 - 3x，设曲线 y = f(x) 在点 P 处切线斜率为 9：
(1) 求函数 f(x) 的极值；
(2) 求点 P 的坐标。
"""
    mat = Material(
        user_id=1,
        title="数据结构与数学 / 2024综合模拟卷.pdf",
        file_type="pdf",
        doc_role="exam",
        content=exam_text,
    )
    db_session.add(mat)
    await db_session.flush()

    rows = await sync_material_question_sources(db_session, 1, mat)
    assert len(rows) == 5

    locators_and_parts = [(r.locator, r.part_path) for r in rows]
    assert locators_and_parts == [
        ("s1:q1", ""),
        ("s1:q2", ""),
        ("s1:q3", ""),
        ("s2:q1", "(1)"),
        ("s2:q1", "(2)"),
    ]
    # 7 options preserved with zero 6-option cap
    assert len(rows[0].options_json) == 7
    assert rows[0].options_json[6].startswith("G.")

    # Shared passage preserved on Q2 & Q3
    assert "三副本 Raft 共识协议" in (rows[1].shared_context or "")
    assert "三副本 Raft 共识协议" in (rows[2].shared_context or "")
    assert rows[1].parent_ref == "s1:p2-3"
    assert rows[2].parent_ref == "s1:p2-3"

    # Section 2 Q1 (1) & (2) share parent stem and distinct part_path under s2:q1
    assert rows[3].parent_ref == "s2:q1"
    assert rows[4].parent_ref == "s2:q1"
    assert "f(x) = x^3 - 3x" in (rows[3].shared_context or "")
    assert "极值" in rows[3].stem
    assert "坐标" in rows[4].stem

    # Unsectioned duplicate item numbers get q1 / q1#2
    dup_items = extract_exam_items_lossless("1. 第一道无分节题？\n1. 第二道重复编号题？")
    assert [it["locator"] for it in dup_items] == ["q1", "q1#2"]

    # 48-item long exam with >1400-char stem, >260-char option, >450-char trailing answer (zero caps)
    long_exam_stem = "已知随机过程满足以下边界约束条件：" + ("条件条款描述与反例约束说明。" * 110) + "求极限分布？"
    long_opt_a = "A. " + ("超长选项内容完整保留不被截断" * 25)
    long_ans_48 = "第48题完整解析：" + ("分步推导与反例检验结论。" * 45)
    assert len(long_exam_stem) > 1400 and len(long_opt_a) > 260 and len(long_ans_48) > 420
    big_exam_lines = [f"1. {long_exam_stem}", long_opt_a, "B. 短选项"]
    for i in range(2, 49):
        big_exam_lines.append(f"{i}. 第{i}题：求解编号 {i} 的方程？")
    big_exam_lines.extend(["参考答案", f"48. {long_ans_48}"])
    big_items = extract_exam_items_lossless("\n".join(big_exam_lines))
    assert len(big_items) == 48
    assert big_items[0]["stem"] == long_exam_stem
    assert big_items[0]["options"][0] == long_opt_a
    assert big_items[-1]["official_answer"] == long_ans_48
    assert big_items[-1]["answer_origin"] == "official_key"


@pytest.mark.asyncio
async def test_sibling_folder_cross_file_answer_pairing_and_compact_table(db_session):
    paper_lines = [f"{i}. 第{i}题：请选择唯一正确选项？\nA. 甲\nB. 乙\nC. 丙\nD. 丁" for i in range(1, 11)]
    exam_mat = Material(
        user_id=1,
        title="考研数学 / 2024数学真题.pdf",
        file_type="pdf",
        doc_role="exam",
        content="\n".join(paper_lines),
    )
    answer_mat = Material(
        user_id=1,
        title="考研数学 / 2024数学真题答案解析.pdf",
        file_type="pdf",
        doc_role="exam",
        content="2024数学真题参考答案\n1-5 ABCDA 6-10 BCDAA\n",
    )
    # Distractors that must NOT be chosen: wrong year, wrong subject, wrong folder
    wrong_year = Material(
        user_id=1,
        title="考研数学 / 2023数学真题答案解析.pdf",
        file_type="pdf",
        doc_role="exam",
        content="1-5 DDDDD 6-10 DDDDD",
    )
    wrong_subject = Material(
        user_id=1,
        title="考研数学 / 2024英语真题答案解析.pdf",
        file_type="pdf",
        doc_role="exam",
        content="1-5 CCCCC 6-10 CCCCC",
    )
    wrong_folder = Material(
        user_id=1,
        title="其他文件夹 / 2024数学真题答案解析.pdf",
        file_type="pdf",
        doc_role="exam",
        content="1-5 BBBBB 6-10 BBBBB",
    )
    db_session.add_all([exam_mat, answer_mat, wrong_year, wrong_subject, wrong_folder])
    await db_session.flush()

    ans_map, source_ref = await find_sibling_answer_material(db_session, 1, exam_mat)
    assert len(ans_map) == 10
    assert source_ref == {
        "material_id": int(answer_mat.id),
        "title": "考研数学 / 2024数学真题答案解析.pdf",
        "match_mode": "sibling_folder",
    }

    rows = await sync_material_question_sources(db_session, 1, exam_mat)
    assert len(rows) == 10
    expected = list("ABCDABCDAA")
    for idx, row in enumerate(rows):
        assert row.official_answer == expected[idx]
        assert row.answer_origin == "cross_file_key"
        assert row.answer_source_ref == source_ref
        assert row.usability_level == "verifiable"

    # Root-level (no folder prefix) sibling pairing also binds cleanly
    root_exam = Material(
        user_id=1,
        title="2024数学真题.pdf",
        file_type="pdf",
        doc_role="exam",
        content="1. 根目录下第1题？\n2. 根目录下第2题？\n",
    )
    root_ans = Material(
        user_id=1,
        title="2024数学真题答案解析.pdf",
        file_type="pdf",
        doc_role="exam",
        content="1-2 AB\n",
    )
    db_session.add_all([root_exam, root_ans])
    await db_session.flush()

    root_rows = await sync_material_question_sources(db_session, 1, root_exam)
    assert [r.official_answer for r in root_rows] == ["A", "B"]
    assert all(r.answer_origin == "cross_file_key" for r in root_rows)
    assert root_rows[0].answer_source_ref["material_id"] == int(root_ans.id)


@pytest.mark.asyncio
async def test_visual_question_sets_needs_visual_and_page_image_refs(db_session):
    exam_text = """[P.3]
1. 计算 3 + 5 的值。
答案：8
[P.4]
2. 如图2所示，电路中电阻 R1 与 R2 并联，求总电流。
答案：2A
[P.5]
3. According to Figure 3 shown below, find the maximum flow.
4. 观察示意图 ![graph](chart.png) 并判断单调性。
"""
    mat = Material(
        user_id=1,
        title="物理真题.pdf",
        file_type="pdf",
        doc_role="exam",
        content=exam_text,
    )
    db_session.add(mat)
    await db_session.flush()

    rows = await sync_material_question_sources(db_session, 1, mat)
    assert len(rows) == 4

    # Q1: pure text + inline key -> verifiable
    assert rows[0].needs_visual is False
    assert rows[0].page_no == 3
    assert rows[0].page_image_refs is None
    assert rows[0].usability_level == "verifiable"

    # Q2: 如图2所示 on [P.4] -> needs_visual=True, page_image_refs with page_no=4, usability_level=needs_check
    assert rows[1].needs_visual is True
    assert rows[1].page_no == 4
    assert rows[1].page_image_refs == [
        {"material_id": int(mat.id), "page_no": 4, "reason": "visual_ref"}
    ]
    assert rows[1].usability_level == "needs_check"

    # Q3 & Q4: English Figure / shown below and Markdown image syntax
    assert rows[2].needs_visual is True
    assert rows[2].page_image_refs == [
        {"material_id": int(mat.id), "page_no": 5, "reason": "visual_ref"}
    ]
    assert rows[3].needs_visual is True
    assert rows[3].page_image_refs == [
        {"material_id": int(mat.id), "page_no": 5, "reason": "visual_ref"}
    ]


@pytest.mark.asyncio
async def test_structured_json_question_bank_import(db_session):
    assert extract_structured_json_questions("not json at all") == []
    assert extract_structured_json_questions('{"hello": "world"}') == []

    list_items = extract_structured_json_questions(json.dumps([
        {"stem": "TCP 三次握手的作用是什么？", "answer": "同步双方初始序列号并确认双工收发能力"},
    ], ensure_ascii=False))
    assert len(list_items) == 1
    assert list_items[0]["locator"] == "json:0"
    assert list_items[0]["answer_origin"] == "official_key"

    wrapped_items = extract_structured_json_questions(json.dumps({
        "items": [{"question": "UDP 是否面向连接？", "answer": "否"}]
    }, ensure_ascii=False))
    assert len(wrapped_items) == 1
    assert wrapped_items[0]["stem"] == "UDP 是否面向连接？"
    assert wrapped_items[0]["official_answer"] == "否"

    bank_payload = {
        "questions": [
            {
                "id": "Q101",
                "stem": "下列哪种数据结构支持 O(1) 均摊尾部追加？",
                "options": ["A. 动态数组", "B. 单链表（无尾指针）"],
                "official_answer": "A",
            },
            {
                "id": "Q102",
                "stem": "请手写快速排序的分区思想（无标准答案练习题）。",
            },
            {
                "id": "Q103",
                "stem": "如图1所示，求该有向无环图的拓扑序。",
                "page_no": 7,
                "official_answer": "A->B->C",
            },
        ]
    }
    mat = Material(
        user_id=1,
        title="408题库 / questions.json",
        file_type="json",
        doc_role="reference",
        content=json.dumps(bank_payload, ensure_ascii=False),
    )
    db_session.add(mat)
    await db_session.flush()

    rows = await sync_material_question_sources(db_session, 1, mat)
    assert len(rows) == 3
    assert [r.source_kind for r in rows] == ["structured_json"] * 3
    assert [r.locator for r in rows] == ["json:0", "json:1", "json:2"]
    assert rows[0].usability_level == "verifiable"
    assert rows[0].answer_origin == "official_key"
    assert rows[1].usability_level == "practice"
    assert rows[1].answer_origin == "none"
    assert rows[2].needs_visual is True
    assert rows[2].usability_level == "needs_check"
    assert rows[2].page_image_refs == [
        {"material_id": int(mat.id), "page_no": 7, "reason": "visual_ref"}
    ]


@pytest.mark.asyncio
async def test_resync_deactivates_old_revision_and_progress_counts_are_exact(db_session):
    v1_text = """1. 第一题：求 1+1？
答案：2
2. 第二题：求 2+2？
答案：4
3. 第三题：求 3+3？
答案：6
4. 第四题：如图1所示求面积？
5. 第五题：请简述中心极限定理的直观含义？
"""
    mat = Material(
        user_id=1,
        title="微积分真题.pdf",
        file_type="pdf",
        doc_role="exam",
        content=v1_text,
    )
    db_session.add(mat)
    await db_session.flush()

    v1_rows = await sync_material_question_sources(db_session, 1, mat)
    assert len(v1_rows) == 5
    v1_ids = [r.id for r in v1_rows]
    v1_rev = v1_rows[0].source_revision

    # Idempotent re-sync on unchanged content keeps exact same rows and active set
    v1_again = await sync_material_question_sources(db_session, 1, mat)
    assert [r.id for r in v1_again] == v1_ids

    # Deterministic compute_item_revision sensitivity check
    rev_a = compute_item_revision({"stem": "A", "options": ["A. 1"], "official_answer": "A", "answer_origin": "official_key"})
    rev_b = compute_item_revision({"stem": "A", "options": ["A. 1"], "official_answer": "B", "answer_origin": "official_key"})
    assert rev_a != rev_b
    assert rev_a == compute_item_revision({"answer_origin": "official_key", "official_answer": "A", "options": ["A. 1"], "stem": "A"})

    # Mutate content -> new source_revision inserted, old rows deactivated (not deleted!)
    mat.content = v1_text + "6. 第六题：新增题目，求 4+4？\n答案：8\n"
    await db_session.flush()

    v2_rows = await sync_material_question_sources(db_session, 1, mat)
    assert len(v2_rows) == 6
    assert all(r.source_revision != v1_rev and r.is_active is True for r in v2_rows)

    all_rows = list(
        (
            await db_session.scalars(
                select(QuestionSource).where(
                    QuestionSource.user_id == 1,
                    QuestionSource.source_id == mat.id,
                )
            )
        ).all()
    )
    assert len(all_rows) == 11
    old_rows = [r for r in all_rows if r.source_revision == v1_rev]
    assert len(old_rows) == 5
    assert all(r.is_active is False for r in old_rows)

    # Progress counts on v2_rows (6 active items: Q1..Q3 verifiable, Q4 visual/needs_check, Q5 practice, Q6 verifiable)
    # Attach:
    # - Q1: tier1_scan ready
    # - Q2: tier1_scan ready + tier2_deep ready (must count ONLY in tier2_deep!)
    # - Q3: dispute_state="disputed" (plus tier1_scan ready -> must count ONLY in disputed!)
    # - Q4: visual needs_check (no analysis yet -> needs_check)
    # - Q5: stale item_revision tier1_scan + superseded tier1_scan -> must still be pending_scan!
    # - Q6: no analysis -> pending_scan
    v2_rows[2].dispute_state = "disputed"
    db_session.add_all([
        QuestionAnalysis(
            user_id=1,
            question_source_id=v2_rows[0].id,
            item_revision=v2_rows[0].item_revision,
            tier="tier1_scan",
            status="ready",
            usability_level="verifiable",
            payload_json={},
        ),
        QuestionAnalysis(
            user_id=1,
            question_source_id=v2_rows[1].id,
            item_revision=v2_rows[1].item_revision,
            tier="tier1_scan",
            status="ready",
            usability_level="verifiable",
            payload_json={},
        ),
        QuestionAnalysis(
            user_id=1,
            question_source_id=v2_rows[1].id,
            item_revision=v2_rows[1].item_revision,
            tier="tier2_deep",
            status="ready",
            usability_level="verifiable",
            payload_json={},
        ),
        QuestionAnalysis(
            user_id=1,
            question_source_id=v2_rows[2].id,
            item_revision=v2_rows[2].item_revision,
            tier="tier1_scan",
            status="ready",
            usability_level="verifiable",
            payload_json={},
        ),
        QuestionAnalysis(
            user_id=1,
            question_source_id=v2_rows[4].id,
            item_revision="stale_old_rev",
            tier="tier1_scan",
            status="ready",
            usability_level="practice",
            payload_json={},
        ),
        QuestionAnalysis(
            user_id=1,
            question_source_id=v2_rows[4].id,
            item_revision=v2_rows[4].item_revision,
            tier="tier1_scan",
            status="superseded",
            usability_level="practice",
            payload_json={},
        ),
    ])
    await db_session.flush()

    progress = await get_question_source_progress(db_session, 1, mat.id)
    assert progress == {
        "total_indexed": 6,
        "tier1_scanned": 1,
        "tier2_deep": 1,
        "needs_check": 1,
        "disputed": 1,
        "pending_scan": 2,
    }
    assert (
        progress["tier1_scanned"]
        + progress["tier2_deep"]
        + progress["needs_check"]
        + progress["disputed"]
        + progress["pending_scan"]
    ) == progress["total_indexed"]

    # Chapter-scoped sync and progress filtering
    chapter = Chapter(
        material_id=mat.id,
        title="第一章 习题",
        content="## 课后习题\n1. 什么是极限？\n答案：无穷逼近过程。\n",
        order_index=1,
    )
    db_session.add(chapter)
    await db_session.flush()

    ch_rows = await sync_material_question_sources(db_session, 1, mat, chapter=chapter)
    assert len(ch_rows) == 1
    assert ch_rows[0].source_kind == "chapter"
    assert ch_rows[0].chapter_id == chapter.id
    assert ch_rows[0].usability_level == "verifiable"

    ch_progress = await get_question_source_progress(db_session, 1, mat.id, chapter_id=chapter.id)
    assert ch_progress == {
        "total_indexed": 1,
        "tier1_scanned": 0,
        "tier2_deep": 0,
        "needs_check": 0,
        "disputed": 0,
        "pending_scan": 1,
    }


@pytest.mark.asyncio
async def test_textbook_material_tier0_sync_persists_examples_and_subquestions(db_session):
    textbook_content = """# 第三章 线性变换
例1 设线性变换 T(x, y) = (2x, x + y)，求 T 在标准基下的矩阵。
解：矩阵为 [[2, 0], [1, 1]]。

## 课后习题
1. 已知线性变换 A 满足 A^2 = A：
(1) 证明 A 的特征值只能为 0 或 1；
(2) 判断 A 是否一定可对角化。
## 参考答案
1. (1) 设 Av = λv，则 λ^2 v = λv，故 λ ∈ {0, 1} (2) 是，因为最小多项式无重根
"""
    tb = Material(
        user_id=1,
        title="线性代数教材.md",
        file_type="md",
        doc_role="textbook",
        content=textbook_content,
    )
    db_session.add(tb)
    await db_session.flush()

    rows = await sync_material_question_sources(db_session, 1, tb)
    assert len(rows) == 3
    assert all(r.source_kind == "textbook" and r.usability_level == "verifiable" for r in rows)
    assert rows[0].locator == "example:1"
    assert rows[0].answer_origin == "inline_key"
    assert [(rows[1].locator, rows[1].part_path), (rows[2].locator, rows[2].part_path)] == [
        ("ex:1", "(1)"),
        ("ex:1", "(2)"),
    ]
    assert rows[1].parent_ref == "ex:1" and rows[2].parent_ref == "ex:1"
    assert rows[1].answer_origin == "official_key" and "λ ∈ {0, 1}" in (rows[1].official_answer or "")
    assert rows[2].answer_origin == "official_key" and "最小多项式无重根" in (rows[2].official_answer or "")


def test_extract_exam_items_strips_pdf_running_headers_footers_without_harming_math():
    ocr_text = """[P.1]
张宇 1000 题 · 6. 一元函数微分学的中值、微分不等式应用
1. 设 $x>0$，证明：
$$
\\frac{x}{1+x} < \\ln(1+x) < x
$$
第 42 页，共162页

[P.2]
张宇 1000 题 · 6. 一元函数微分学的中值、微分不等式应用
2. 设 $f(x)$ 在 $[a, b]$ 上连续，证明：
$$
f(b) - f(a) = f'(\\xi)(b-a)
$$
公众号：考研数学资料分享
第 43 页，共162页

[P.3]
张宇 1000 题 · 6. 一元函数微分学的中值、微分不等式应用
3. 求方程 $x^3 - 3x + 1 = 0$ 的实根个数。
第 44 页，共162页
"""
    items = extract_exam_items_lossless(ocr_text, title="张宇1000题")
    assert len(items) == 3
    for it in items:
        assert "第 42 页" not in it["stem"]
        assert "第 43 页" not in it["stem"]
        assert "第 44 页" not in it["stem"]
        assert "张宇 1000 题" not in it["stem"]
        assert "公众号" not in it["stem"]
    # Ensure display math $$ blocks were NOT stripped by repeated-line detection
    assert "$$" in items[0]["stem"]
    assert "\\ln(1+x)" in items[0]["stem"]
    assert "$$" in items[1]["stem"]
    assert "f'(\\xi)" in items[1]["stem"]
