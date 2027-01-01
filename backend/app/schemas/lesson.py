"""Response schemas for the lesson-page API."""
from __future__ import annotations

from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.highlight import HighlightItem, HighlightList
from app.utils.utc import UtcDateTime


class LessonTerm(BaseModel):
    term: str
    definition: str
    page: Optional[int] = None


class LessonQuickCheck(BaseModel):
    question: str = Field(min_length=1, max_length=500)
    answer: str = Field(min_length=1, max_length=2000)


class LessonPack(BaseModel):
    objective: str
    key_points: list[str] = Field(min_length=3, max_length=3)
    terms: list[LessonTerm] = Field(min_length=3, max_length=5)
    summary: str
    brief: Optional[str] = Field(default=None, max_length=3000)
    generated_at: UtcDateTime
    provider_model: Optional[str] = None
    mental_model: Optional[str] = None
    quick_checks: list[LessonQuickCheck] = Field(default_factory=list, max_length=3)


class LessonChapterRef(BaseModel):
    id: int
    title: str


class LessonChapter(BaseModel):
    id: int
    material_id: Optional[int] = None
    title: str
    order_index: Optional[int] = None
    content: str = ""
    page_count: Optional[int] = None
    # 本章正文在材料全文里的起始字符偏移；前端据此把本课原文的划线换算成
    # 与阅读器共用的一套 locator（高亮 / 批注 / 书签）。
    source_start: Optional[int] = None
    material_length: Optional[int] = None
    page_start: Optional[int] = None
    page_end: Optional[int] = None


class LessonNeighbors(BaseModel):
    prev: Optional[LessonChapterRef] = None
    next: Optional[LessonChapterRef] = None


class LessonProgress(BaseModel):
    done: int
    total: int
    percent: int
    goal_title: str
    # 当前课时在本书里的序号（1 起）。done 表示"已进到第几章"，学期中会领先一格，
    # 页面上的"第 N/M 章"必须用 position，不能用 done。
    position: int = 0


class LessonFigure(BaseModel):
    label: str
    page: int
    caption: str
    url: str


class LessonDetail(BaseModel):
    chapter: LessonChapter
    lesson: Optional[LessonPack] = None
    neighbors: LessonNeighbors
    progress: LessonProgress
    latest_attempt_id: Optional[int] = None
    practice_task_id: Optional[int] = None
    figures: List[LessonFigure] = []
    existing_cards: int = 0


class LessonGenerateResult(BaseModel):
    lesson: LessonPack
    cached: bool


class LessonCompleteResult(BaseModel):
    next_chapter: Optional[LessonChapterRef] = None
    progress: LessonProgress
    completed_task_ids: list[int]


class CardItem(BaseModel):
    id: int
    front: str
    back: str


class LessonCardsResult(BaseModel):
    created: int
    cards: list[CardItem]
    # 本次真正能出几张（已去重、已按 count 上限截断前），前端用它决定要不要禁掉 +
    available: int = 0
    # 因「同一用户已有相同正面」被跳过的候选数
    skipped: int = 0


class LessonWrapupGroupLine(BaseModel):
    speaker: str
    text: str


class LessonWrapupOut(BaseModel):
    """结课三件套：自传 + 同伴群聊 + 下回续接点。"""

    id: int
    chapter_id: int
    diary_md: str
    group_lines: list[LessonWrapupGroupLine] = []
    next_hook: str = ""
    degraded: bool = False
    created_at: UtcDateTime
    updated_at: UtcDateTime


class LessonAnnotationItem(BaseModel):
    """与 GET /api/materials/{material_id}/annotations 的条目字段保持一致。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    quote: str
    start_offset: int
    end_offset: int
    body: str
    color: str
    chapter_title: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    locator: Optional[str] = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class LessonAnnotationList(BaseModel):
    items: list[LessonAnnotationItem] = Field(default_factory=list)


class LessonBookmarkItem(BaseModel):
    """与 GET /api/materials/{material_id}/bookmarks 的条目字段保持一致。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    offset: int
    percent: float
    label: Optional[str] = None
    chapter_title: Optional[str] = None
    quote: Optional[str] = None
    quote_prefix: Optional[str] = None
    quote_suffix: Optional[str] = None
    content_hash: Optional[str] = None
    locator: Optional[str] = None
    created_at: UtcDateTime


class LessonBookmarkList(BaseModel):
    items: list[LessonBookmarkItem] = Field(default_factory=list)


class LessonBundleOut(BaseModel):
    """课时页首屏聚合：单章详情 + 结课 + 当前资料下的全部划线/批注/书签。"""

    lesson: LessonDetail
    wrapup: Optional[LessonWrapupOut] = None
    highlights: HighlightList
    annotations: LessonAnnotationList
    bookmarks: LessonBookmarkList


class ChapterGroupChatLine(BaseModel):
    speaker: str
    text: str
    kind: str = Field("speech", max_length=24)


class ChapterGroupChatOut(BaseModel):
    """按章节读群聊记录：只读 lesson_wrapups，不触发生成。"""

    chapter_id: int
    title: str
    ready: bool
    lines: list[ChapterGroupChatLine] = []
    generated_at: Optional[UtcDateTime] = None


class LessonDiscussionLine(BaseModel):
    speaker: str
    text: str
    kind: str = Field("speech", max_length=24)


class LessonDiscussionCitation(BaseModel):
    kind: str
    title: str
    quote: str
    material_id: Optional[int] = None
    page_no: Optional[int] = None
    url: Optional[str] = None


class LessonDiscussionTurnOut(BaseModel):
    id: int
    question: str
    lines: list[LessonDiscussionLine] = []
    citations: list[LessonDiscussionCitation] = []
    tokens_used: int = 0
    model: str = ""
    created_at: UtcDateTime


class LessonDiscussionOut(BaseModel):
    """讨论课首屏：闲聊开场（来自结课群聊）+ 历史 turns + 今日算力。"""

    chapter_id: int
    title: str
    ready: bool
    lines: list[LessonDiscussionLine] = []
    turns: list[LessonDiscussionTurnOut] = []
    today_tokens: int = 0
    today: str
    generated_at: Optional[UtcDateTime] = None


class LessonDiscussionQuestionIn(BaseModel):
    """POST /discussion 请求体：strip 后 1–500 字，否则 422。"""

    question: str

    @field_validator("question")
    @classmethod
    def _validate_question(cls, value: str) -> str:
        text = str(value or "").strip()
        if len(text) < 1 or len(text) > 500:
            raise ValueError("question must be 1-500 characters after strip")
        return text


class LessonTutorTurnOut(BaseModel):
    id: int
    role: str
    kind: str
    content: str
    verdict: Optional[str] = None
    step: int
    tokens_used: int = 0
    model: str = ""
    created_at: UtcDateTime


class LessonTutorOut(BaseModel):
    """GET /tutor 响应：会话状态 + 历史 turns + 今日算力。"""

    chapter_id: int
    status: str  # idle / awaiting_answer / completed
    step: int  # 1..3
    total_steps: int = 3
    question: Optional[str] = None  # 当前待回答的问题
    turns: list[LessonTutorTurnOut] = Field(default_factory=list)
    today_tokens: int = 0
    today: str


class LessonTutorActionIn(BaseModel):
    """POST /tutor 请求体。"""

    action: Literal["start", "answer", "hint", "explain"]
    answer: Optional[str] = None

    @field_validator("answer")
    @classmethod
    def _validate_answer(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        if len(text) < 1 or len(text) > 500:
            raise ValueError("answer must be 1-500 characters after strip")
        return text
