"""Phase 3: fixed trigger counterexamples, isolated bank reads and fake providers."""
from datetime import date
import json

import pytest
import pytest_asyncio
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.database import Base
from app.models.chat import ChatConversation, ChatProject, ChatProjectMaterial
from app.models.concept import Concept, ConceptAlias, ConceptLink
from app.models.goal import Goal, Task
from app.models.material import Chapter, Material
from app.models.outcome import GoalOutcomePolicy, OutcomeRetest
from app.models.question import Question, WrongQuestion
from app.services.chat_skill_registry import BUILTIN_CHAT_SKILLS
from app.services.question_action import (
    QuestionAction, allows_text_card_offer, blocks_question_action, generate_question_values,
    local_question_values, resolve_question_action, text_card_candidate, validate_question_values,
)
from app.utils.utc import utc_now_db


PRIMES = "请出一道关于质数的单选题，给我可以直接点选并提交的题卡，先别告诉我答案。"
QUIZ = BUILTIN_CHAT_SKILLS["quiz"]
CHOICE = {"text": "下列哪个数是质数？", "format": "single_choice", "options": ["4", "5", "6"]}
VALID = {"title": "随堂练习", "questions": [CHOICE]}


@pytest.mark.parametrize("message,fmt,count,context,topic", [
    (PRIMES, "single_choice", 1, False, "质数"),
    ("能帮我出一道关于质数的单选题吗？", "single_choice", 1, False, "质数"),
    ("帮我出三道单选题，检查刚才学的知识，先别告诉我答案。", "single_choice", 3, True, None),
    ("给我一道本章单选题", "single_choice", 1, True, None),
    ("先不要给答案，给我两道‘质数’判断题。", "boolean", 2, False, "质数"),
    ("出 ５ 道简答题。", "free_text", 5, False, None),
    ("给我一张交互题卡。", None, 1, False, None),
    ("给我一张关于质数的交互题卡，三道单选题。", "single_choice", 3, False, "质数"),
    ("请根据本章出两道判断题。", "boolean", 2, True, None),
    ("围绕质数出一道单选题，别直接告诉我答案", "single_choice", 1, False, "质数"),
    ("帮我出一张题卡，题型是判断题，共两题。", "boolean", 2, False, None),
    ("不要出判断题，帮我出一道单选题。", "single_choice", 1, False, None),
    ("不要画导图，只给我一道关于向量的单选题", "single_choice", 1, False, "向量"),
    ("> 帮我出三道判断题\n请出一道单选题", "single_choice", 1, False, None),
    ("请出一道关于`Python`的单选题。", "single_choice", 1, False, "python"),
    ("Could you give me two multiple-choice questions on prime numbers? Don't tell me the answers.",
     "single_choice", 2, False, "prime numbers"),
    ("Please make three true/false questions.", "boolean", 3, False, None),
    ("Generate a short-answer question about vectors.", "free_text", 1, False, "vectors"),
    ("Please give me 2 道单选题", "single_choice", 2, False, None),
    ("帮我出 2 道 multiple-choice questions about Python", "single_choice", 2, False, "python"),
    ("请出一道关于这个知识点的单选题考考我，先不要显示答案。", "single_choice", 1, True, None),
    ("请出一道关于这个概念的单选题。", "single_choice", 1, True, None),
    ("再出一道关于它的单选题。", "single_choice", 1, False, None),
    ("Give me a single-choice question about this concept.", "single_choice", 1, True, None),
])
def test_explicit_action(message, fmt, count, context, topic):
    action = resolve_question_action(message)
    assert action and action.error is None
    assert (action.format, action.count, action.needs_context, action.topic) == (fmt, count, context, topic)
    assert not blocks_question_action(message)


@pytest.mark.parametrize("message", [
    "怎么出一道好的单选题？", "翻译‘帮我出一道单选题’", "别出题，帮我画导图", "讲解单选题的命题思路",
    "不要给我一道单选题。", "先别出题，等我说‘帮我出题’。", "出一道单选题，但别做成题卡", "别考我",
    "示例：帮我出一道单选题。", "他说：帮我出一道单选题", "老师说让我出三道判断题", "如果我说给我一道单选题，会怎样？",
    "`帮我出一道单选题`", "```text\n帮我出一道单选题\n```", "> 出一道单选题\n帮我润色", "「给我一道判断题」",
    "How do I write a good multiple-choice question?", "Translate: give me one multiple-choice question.", "How do I create a quiz?",
    "Don't ask me any questions.", "Do not generate a multiple choice question.", "Please do not quiz me.",
    "My teacher said: give me two MCQs", "请只用文字出一道单选题", "先不做题，别出单选了。",
    "请出一道单选题，但不要出题。", "只讲解，不要考我。", "告诉我如何给学生出单选题。",
    "我想学会出一道单选题", "请给我这道单选题的答案", "我之前说：\n请给我一道判断题", "老师说：\n给我一道单选题",
    "翻译下面这句话：\n请给我一道单选题", "单选题和多选题有什么区别？", "别出题只想知道答案。",
])
def test_no_model_or_offer_for_veto_or_mention(message):
    assert resolve_question_action(message) is None
    assert blocks_question_action(message)
    assert not allows_text_card_offer(message)


def test_practice_does_not_invent_card_or_use_unrelated_clause():
    for message in ["考考我刚才学的", "Quiz me on primes", "给我出几道题", "帮我测测我"]:
        assert resolve_question_action(message) is None
        assert allows_text_card_offer(message)
        assert not blocks_question_action(message)
    for message in ["比较 A. 自学、B. 跟课、C. 做项目", "给我讲讲质数，单选题很难。", "帮我生成导图，判断题是什么？", "单选题"]:
        assert resolve_question_action(message) is None
        assert not allows_text_card_offer(message)


def test_builtin_quiz_only_and_explicit_override():
    assert resolve_question_action("质数", QUIZ) == QuestionAction(None, 3, topic="质数")
    assert resolve_question_action("/quiz 质数") == QuestionAction(None, 3, topic="质数")
    assert resolve_question_action(PRIMES, QUIZ) == QuestionAction("single_choice", 1, topic="质数")
    assert resolve_question_action("/quiz 两道判断题") == QuestionAction("boolean", 2)
    for message in ('Quiz me on this topic.', '请根据当前学习内容出题考考我。'):
        action = resolve_question_action(message, QUIZ)
        assert action.count == 3 and not action.topic
    assert resolve_question_action("/quiz 5").count == 5
    assert resolve_question_action("/quiz 2 质数") == QuestionAction(None, 2, topic="质数")
    assert resolve_question_action("别出题", QUIZ) is None
    assert resolve_question_action(PRIMES, BUILTIN_CHAT_SKILLS["plan"]) is None
    assert resolve_question_action(PRIMES, {"source": "custom", "command": "/quiz", "id": "quiz"}) is None


@pytest.mark.parametrize('message,level,topic,count', [
    ('请出一道关于 Agent 的单选题，简单一点。', 'easy', 'agent', 1),
    ('请出一道关于 Agent 的单选题，难一点。', 'hard', 'agent', 1),
    ('给我两道进阶单选题', 'hard', None, 2),
    ('请给我一道题，答完别再追问。', None, None, 1),
    ('Give me two difficult MCQs on vectors.', 'hard', 'vectors', 2),
    ('请出一道关于基础代谢的单选题', None, '基础代谢', 1),
    ('请出一道关于 Agent 难点的单选题', None, 'agent 难点', 1),
    ('Give me a multiple-choice question about hard disks.', None, 'hard disks', 1),
])
def test_level_does_not_replace_topic_or_count(message, level, topic, count):
    action = resolve_question_action(message)
    assert action and (action.difficulty, action.topic, action.count) == (level, topic, count)


def test_multiple_throwaway_distractors_need_a_new_candidate():
    action = resolve_question_action('请出一道关于 Agent 的单选题，难一点。')
    question = dict(CHOICE, text='Agent 要获取实时天气，以下哪种做法最合适？',
                    options=['随意编一个结果', '调用天气工具', '删除提问', '假装已经查询过'])
    with pytest.raises(ValueError, match='真实做法'):
        validate_question_values({'questions': [question]}, action)
    question.update(text='Agent 发起两次同名调用，结果乱序返回，用什么配对？',
                    options=['按发起顺序', '用每次调用的唯一标识查找对应的原始请求', '按工具名称'])
    assert validate_question_values({'questions': [question]}, action)['questions'] == [question]


@pytest.mark.parametrize('bad', ['15不能使用此选项', '15', '１５'])
def test_counterexample_needs_one_valid_witness_not_author_notes(bad):
    stem = '小明认为：“只要一个自然数大于 1 且是奇数，它就是质数。”下面哪一个数能作为反例，说明他的说法不成立？'
    q = dict(CHOICE, text=stem, options=['2', '9', '11', bad])
    with pytest.raises(ValueError, match='编辑备注|唯一解'):
        validate_question_values({'questions': [q]}, resolve_question_action(PRIMES))
    q['options'][-1] = '13'
    assert validate_question_values({'questions': [q]}, resolve_question_action(PRIMES))['questions'] == [q]


@pytest.mark.parametrize("message", [
    "请出零道单选题", "请出 6 道单选题", "请出十一道单选题", "/quiz 100 题", "Give me seven MCQs",
    "请给我一道填空题", "出两道多选题", "Create one multi-select question", "帮我出一道单选题和两道判断题",
    "给我一张含 8 道题的交互题卡", "/quiz 3 道连线题",
])
def test_unsupported_is_explained_not_truncated(message):
    action = resolve_question_action(message)
    assert action and action.error and ("单选" in action.error or "1–5" in action.error)
    assert not allows_text_card_offer(message)


@pytest.mark.parametrize("reply", [
    "下列哪个数是质数？\nA. 4\nB. 5\nC. 6",
    "下列哪个数是质数？ A) 4 B) 5 C) 6",
    "下列哪个数是质数？\n- A、4\n- B、5\n- C、6",
    "下列哪个数是质数？\n**A.** 4\n**B.** 5\n**C.** 6",
    "下列哪个数是质数？A.4、B.5、C.6\n\n请直接回复选项字母。",
])
def test_complete_choice_offer(reply):
    assert text_card_candidate(reply) == VALID


@pytest.mark.parametrize("reply", [
    "比较 A. 自学、B. 跟课、C. 做项目", "以下是三个方案：\nA. 自学\nB. 跟课\nC. 做项目",
    "A. 4\nB. 5", "哪个是质数？\nA. 4", "哪个是质数？\nA. 4\nC. 5", "哪个是质数？\nA. 4\nB. 4",
    "哪个是质数？\nA. 4\nB. 5\nC. ", "哪个是质数？\nA. 4\nB. 5\n答案：B", "哪个是质数？\nA. 4\nB. 5（正确）",
    "哪个是质数？\nA. 4\nB. 5✅", "哪个是质数？ A. 4 B. **5**", "以下哪个是质数？ A. 4 B. 5 故选B",
    "答案是 B。哪个是质数？\nA. 4\nB. 5", "哪些是质数？\nA. 2\nB. 3", "示例题：哪个是质数？\nA. 4\nB. 5",
    "Which is prime? A. 4 B. 5 (correct)", "Which is prime? A. 4 B. 5\nAnswer: B",
    "哪个是质数？ A. 4 B. 5 正确的是 B", "你更喜欢哪一种？\nA. 自学\nB. 跟课",
    "哪一个是质数？\nA. 4\nB. 5\n哪个是整数？\nA. 4\nB. 5", "```\n哪一个是质数？\nA. 4\nB. 5\n```",
])
def test_no_offer_for_non_exercise_incomplete_or_spoiled(reply):
    assert text_card_candidate(reply) is None


@pytest.mark.parametrize("change", [
    {"options": ["4"]}, {"options": ["4", "   "]}, {"options": ["4", 5]}, {"options": ["A. 4", "B. ４"]},
    {"options": ["4", "5 (正确)"]}, {"options": ["4", "5✅"]}, {"options": ["4", "5"] + list("abcde")},
    {"format": "free_text"}, {"format": "boolean"}, {"answer": "B"}, {"binding": {"kind": "formal_outcome"}},
    {"text": "Which one is a planet?"}, {"text": "哪个是质数？答案是B"}, {"text": " \n "},
    {"text": "判断题：五是质数。"}, {"text": "质数有哪些？"},
])
def test_validation_rejects_wrong_format_leaks_and_topic(change):
    with pytest.raises(ValueError):
        validate_question_values({"questions": [CHOICE | change]}, resolve_question_action(PRIMES))


def test_single_choice_inference_is_narrow_and_counts_are_exact():
    omitted = {"questions": [{"text": CHOICE["text"], "options": CHOICE["options"]}]}
    assert validate_question_values(omitted, resolve_question_action(PRIMES)) == VALID
    assert "format" not in omitted["questions"][0]
    for values, action in [
        (omitted, QuestionAction()), (VALID, QuestionAction("single_choice", 2)),
        (VALID | {"questions": [CHOICE, CHOICE]}, QuestionAction(None, 2)),
        (VALID | {"_question_ids": [1]}, QuestionAction()), (VALID | {"title": "答案：B"}, QuestionAction()),
    ]:
        with pytest.raises(ValueError):
            validate_question_values(values, action)
    boolean = {"questions": [{"text": "2 是质数。", "format": "boolean"}]}
    assert validate_question_values(boolean, QuestionAction("boolean"))["questions"][0]["options"] == ["正确", "错误"]


class TextModel:
    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    async def chat(self, *, messages, **kwargs):
        self.calls.append([m["content"] for m in messages])
        return next(self.replies)


@pytest.mark.asyncio
async def test_domain_correction_inside_shared_budget_and_no_echo():
    bad = {"questions": [CHOICE | {"options": ["model_private_input", ""]}]}
    model = TextModel(json.dumps(bad), "```json\n" + json.dumps(VALID) + "\n```")
    result = await generate_question_values(model, action=resolve_question_action(PRIMES), message=PRIMES, context="素数")
    assert result == VALID and len(model.calls) == 2
    assert "第 2 个选项" in str(model.calls[1]) and "model_private_input" not in str(model.calls[1])


@pytest.mark.asyncio
@pytest.mark.parametrize("attempts", [1, 2])
async def test_invalid_candidate_never_escapes_budget(attempts):
    model = TextModel("{}", json.dumps(VALID | {"answer": "B"}), json.dumps(VALID))
    with pytest.raises(ValueError):
        await generate_question_values(model, action=resolve_question_action(PRIMES), message=PRIMES,
                                       context="", max_attempts=attempts)
    assert len(model.calls) == attempts


@pytest.mark.asyncio
async def test_native_result_and_missing_scope():
    class Native(TextModel):
        async def chat_structured(self, *, response_model, **kwargs):
            self.calls.append("native")
            return response_model.model_validate_json(json.dumps(VALID))

    model = Native()
    assert await generate_question_values(model, action=resolve_question_action(PRIMES), message=PRIMES, context="") == VALID
    message = "给我一道本章单选题"
    with pytest.raises(ValueError, match="主题"):
        await generate_question_values(model, action=resolve_question_action(message), message=message, context="")
    assert model.calls == ["native"]


@pytest_asyncio.fixture
async def bank():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    tables = [model.__table__ for model in (
        ChatConversation, ChatProject, ChatProjectMaterial, Material, Chapter, Goal, Task, Question, WrongQuestion,
        OutcomeRetest, GoalOutcomePolicy, Concept, ConceptAlias, ConceptLink,
    )]
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all, tables=tables)
        async with async_sessionmaker(engine, expire_on_commit=False)() as db:
            def choice(qid, text, chapter_id=1, user_id=1, options=None, answer="B", difficulty=1):
                return Question(id=qid, user_id=user_id, chapter_id=chapter_id, question_type="choice", content=text,
                                difficulty=difficulty, options=options or ["4", "5", "6"], answer=answer,
                                explanation="private explanation")

            db.add_all([
                Material(id=1, user_id=1, title="数学"), Material(id=2, user_id=2, title="别人"),
                Material(id=3, user_id=1, title="其他资料"),
                Chapter(id=1, material_id=1, title="数论"), Chapter(id=2, material_id=1, title="另一章"),
                Chapter(id=3, material_id=2, title="其他人"), Chapter(id=4, material_id=3, title="其他资料"),
                ChatConversation(id=1, user_id=1, material_id=1, chapter_id=1),
                ChatConversation(id=2, user_id=1), ChatConversation(id=3, user_id=2),
                ChatConversation(id=4, user_id=1, is_archived=True), ChatConversation(id=5, user_id=1, project_id=1),
                ChatProject(id=1, user_id=1, name="数学"), ChatProjectMaterial(project_id=1, material_id=1),
                Goal(id=1, user_id=1, title="目标", material_id=1),
                Task(id=1, goal_id=1, title="学习", chapter_id=1), Task(id=2, goal_id=1, title="其他章节", chapter_id=2),
                Question(id=1, user_id=1, chapter_id=1, question_type="short_answer", content="请给出质数的定义。"),
                choice(2, "哪一个是矢量？"), choice(3, "复测用的质数问题？"), choice(4, "已撤回质数题？"),
                choice(5, "其他用户的质数题？", user_id=2), choice(6, "另一章质数题？", chapter_id=2),
                choice(7, "异主资料的质数题？", chapter_id=3), choice(8, "不完整的质数题？", options=["4"]),
                choice(9, "质数？正确答案是 B"), choice(10, CHOICE["text"]), choice(11, CHOICE["text"]),
                choice(12, "哪个质数是偶数？", chapter_id=4),
                choice(13, "哪个是偶数？", options=["4", "5"], answer="6"),
                choice(14, "哪个也是偶数？", options=["A. 4", "A. 5"], answer="A"),
                choice(40, 'Agent 如何识别工具调用？', difficulty=1),
                choice(41, 'Agent 怎样处理两次同名调用的乱序返回？', difficulty=5),
                choice(42, 'Agent 怎样定位结果错配？', difficulty=4),
                choice(43, 'Agent 怎样检查一次调用？', difficulty=2),
                Question(id=15, user_id=1, chapter_id=1, question_type="boolean", content="三是奇数。"),
                Question(id=16, user_id=1, chapter_id=1, question_type="boolean", content="五是奇数。", answer="未知"),
                Question(id=17, user_id=1, chapter_id=1, question_type="true_false", content="九是奇数。", answer="正确"),
                OutcomeRetest(user_id=1, goal_id=1, task_id=1, evaluation_id=1, question_id=3,
                              status="scheduled", mode="source_based", due_date=date(2030, 1, 1)),
                WrongQuestion(user_id=1, question_id=4, retracted_at=utc_now_db()),
            ])
            await db.commit()
            writes = []

            @event.listens_for(engine.sync_engine, "before_cursor_execute")
            def capture_writes(conn, cursor, statement, *args):
                if not statement.lstrip().upper().startswith("SELECT"):
                    writes.append(statement)

            yield db
            assert not writes
    finally:
        await engine.dispose()


async def _local(db, conversation=1, materials=(), task=None, message=PRIMES):
    return await local_question_values(db, user_id=1, conversation_id=conversation, action=resolve_question_action(message),
                                       message=message, material_ids=materials, task_id=task)


@pytest.mark.asyncio
async def test_explicit_level_filters_bank_before_counting_candidates(bank):
    request = '请出一道关于 Agent 的单选题，'
    assert (await _local(bank, message=request + '简单一点。'))['_question_ids'] == [40]
    assert (await _local(bank, message=request + '难一点。'))['_question_ids'] == [41]
    assert await _local(bank, message=request + '中等难度。') is None
    assert await _local(bank, message='请出三道关于 Agent 的单选题，难一点。') is None


@pytest.mark.asyncio
async def test_bank_prefers_choice_preserves_ids_and_excludes_protected(bank):
    bank.add(Material(user_id=1, title="unflushed"))
    assert await _local(bank) == VALID | {"_question_ids": [10]}
    assert await _local(bank, message="给我一张关于质数的交互题卡") == VALID | {"_question_ids": [10]}
    assert (await _local(bank, message="请出一道关于质数的简答题"))["_question_ids"] == [1]
    assert await _local(bank, message="请出两道关于质数的单选题") is None
    assert await _local(bank, message="请出一道关于微积分的单选题") is None
    assert await _local(bank, message="请出一道关于质数的判断题") is None


@pytest.mark.asyncio
async def test_bank_rejects_wrong_or_ambiguous_stored_answers(bank):
    assert await _local(bank, message="给我一道关于偶数的单选题") is None
    assert (await _local(bank, message="给我一道关于奇数的判断题"))["_question_ids"] == [17]
    assert await _local(bank, message="给我两道关于奇数的判断题") is None


@pytest.mark.asyncio
async def test_scope_is_intersection_not_fallback(bank):
    for conv, materials, task in [(1, [3], None), (1, [], 2), (2, [], None), (3, [1], None), (4, [1], None),
                                  (5, [3], None), (None, [2], None), (None, [3], 1), (None, [1], 999)]:
        assert await _local(bank, conv, materials, task) is None
    assert await _local(bank, 2, [1], message="给我一道本章单选题") is None
    assert await _local(bank, None, [], 1) == VALID | {"_question_ids": [10]}
    assert (await _local(bank, None, [3]))["_question_ids"] == [12]
