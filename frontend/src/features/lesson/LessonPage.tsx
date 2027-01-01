import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  ArrowRight,
  Bookmark as BookmarkIcon,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  Highlighter,
  Languages,
  ListTree,
  MessageCircle,
  RefreshCw,
  Sparkles,
  StickyNote,
  Trash2,
} from 'lucide-react'
import { Button, Notice, Skeleton, Textarea, toast } from '../../ui'
import { ImageLightbox } from '../../ui/ImageLightbox'
import { SelectionPopover, type SelectionTarget } from '../coach/SelectionPopover'
import { HighlightLayer } from '../materials/HighlightLayer'
import {
  createHighlight,
  deleteHighlight,
  listHighlights,
  type MaterialHighlight,
} from '../../services/highlightApi'
import {
  createAnnotation,
  createBookmark,
  deleteAnnotation,
  deleteBookmark,
  getReadingProgress,
  listAnnotations,
  listBookmarks,
  saveReadingProgress,
  type MaterialAnnotation,
  type MaterialBookmark,
} from '../../services/readerStateApi'
import { blockOffsets, findQuoteRange, nearestBlock, withinChapter } from './chapterMarks'
import { CompleteWaiting } from './CompleteWaiting'
import { GeneratingStages } from './GeneratingStages'
import { LessonWrapup } from './LessonWrapup'
import { LessonTutorCard } from './LessonTutorCard'
import { ChallengeEntryCard } from '../learning/ChallengeEntryCard'
import { LessonQuickChecks } from './LessonQuickChecks'
import { H5PSection } from '../h5p/H5PSection'
import { usePageChrome } from '../../app/shell/shellStore'
import { invalidateToday, qk } from '../../app/queryClient'
import { tr, trf } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import { createNote } from '../../services/noteApi'
import { getChapterWrapup } from '../../services/wrapupApi'
import { useCompanion } from '../companion/companionStore'
import {
  startChapterQuiz,
  saveChapterQuizAnswers,
  submitChapterQuiz,
  getChapterQuiz,
  type ChapterQuiz,
} from '../../services/chapterQuizApi'
import {
  completeLesson,
  generateLesson,
  generateChapterCards,
  getLessonBundle,
  type LessonDetail,
  type LessonFigure,
} from '../../services/lessonApi'
import { attachTranslationsToBlocks } from '../materials/bilingualPages'
import { useMaterialTranslation } from '../materials/useMaterialTranslation'
import { isEnglishDominantText } from '../../services/materialTranslationApi'
import { isPaperAuthorLine, isPaperTitleLine, reflowPdfText } from '../materials/pdfText'
import s from './lesson.module.css'

interface ContentBlock {
  page: number | null
  text: string
  /** 论文首页的题名/作者行：不做首行缩进，题名加大加粗 */
  kind?: 'title' | 'byline'
}

const PAGE_BLOCK = /^######\s*第\s*(\d+)\s*页$/
/** 原件注入的图引用（`![](pdf_images/p70_img2.jpg)`）：课时页统一走插图区，正文里直接抹掉。 */
const PDF_IMAGE_REF = /!\[[^\]]*\]\(\s*pdf_images\/[^)]*\)/g

function contentBlocks(content: string): ContentBlock[] {
  if (!content.trim()) return []
  const blocks: ContentBlock[] = []
  for (const raw of reflowPdfText(content).split(/\n{2,}/)) {
    const text = raw.replace(PDF_IMAGE_REF, '').trim()
    if (!text) continue
    const match = text.match(PAGE_BLOCK)
    if (match) {
      blocks.push({ page: Number(match[1]), text: '' })
    } else {
      blocks.push({ page: null, text })
    }
  }
  // 题名后面紧跟作者行：据此给首页题名/作者行打上版式标记
  for (let i = 0; i < blocks.length; i += 1) {
    const block = blocks[i]
    if (block.page !== null) continue
    if (isPaperAuthorLine(block.text)) {
      block.kind = 'byline'
      continue
    }
    const next = blocks[i + 1]
    if (
      next &&
      next.page === null &&
      isPaperAuthorLine(next.text) &&
      isPaperTitleLine(block.text)
    ) {
      block.kind = 'title'
    }
  }
  return blocks
}

/** 目录用：小节标题形如「1.1 电子封装工程」「第 2 章 …」 */
const OUTLINE_HEADING = /^(第\s*\d+\s*章|\d+(?:\.\d+)*)[\s\u3000]/;
/** 英文论文图注/表注独占一段时也不挂「问教练」：Fig 2. … / Table 3. … */
const CAPTION_LEAD = /^(?:图|表|Figure|Fig\.?|Table|Tab\.?)\s*\d+(?:\s*[-－—–]\s*\d+)?\s*[.:：、]/i;
const HEADING_MAX_LEN = 120;
/** 图注：独占一段的「图 1-1 电子封装工程」 */
const FIGURE_CAPTION = /^图\s*(\d+)\s*[-－—]\s*(\d+)/

interface OutlineItem {
  id: string
  text: string
  level: number
}

function outlineItems(blocks: ContentBlock[]): OutlineItem[] {
  const items: OutlineItem[] = []
  blocks.forEach((block, index) => {
    if (block.page !== null) return
    const text = block.text.replace(/\s+/g, ' ').trim()
    if (!text || text.length > HEADING_MAX_LEN) return
    const match = text.match(OUTLINE_HEADING)
    if (!match) return
    items.push({ id: `blk-${index}`, text, level: (match[1].match(/\./g) || []).length })
  })
  return items
}

function headingText(text: string): boolean {
  const trimmed = text.trim()
  return trimmed.length <= HEADING_MAX_LEN && OUTLINE_HEADING.test(trimmed)
}

function figureLabelOf(text: string): string | null {
  const trimmed = text.trim()
  const match = trimmed.match(FIGURE_CAPTION)
  if (!match) return null
  if (trimmed.length > 46 || /[。，；]/.test(trimmed)) return null
  return `${Number(match[1])}-${Number(match[2])}`
}

function newAttemptId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`
}

/** 划词问教练时选中文本最多带 500 字，反馈摘要最多 300 字。 */
const SELECTION_CLIP = 500
const FEEDBACK_CLIP = 300
/** 段落末尾「问教练」锚点只带本段正文，最多 300 字。 */
const ASK_ANCHOR_CLIP = 300

function clipAskAnchor(text: string): string {
  const trimmed = text.trim()
  return trimmed.length > ASK_ANCHOR_CLIP ? `${trimmed.slice(0, ASK_ANCHOR_CLIP)}…` : trimmed
}

/** 目录行：`3.3 Total Damage.... 40` / `LIST OF TABLES 9` 这类点线+页码行。 */
const TOC_LEADER = /(?:\.{2,}|…{2,}|·{2,})\s*\d{1,3}$/

/** 标题、代码块、表格、图片、目录行等非正文段落不挂锚点。 */
function askAnchorBody(text: string): string | null {
  const trimmed = text.trim()
  if (!trimmed || headingText(trimmed) || figureLabelOf(trimmed)) return null
  if (CAPTION_LEAD.test(trimmed)) return null
  if (TOC_LEADER.test(trimmed)) return null
  // 作者单位/脚注残片（含邮箱、通讯作者或姓名上标）不挂锚点
  if (/Corresponding Author|[\w.+-]+@[\w.-]+\.\w+|\b[A-Z][a-z]+\s+[A-Z][a-z]+\d(?:,\d+)?/.test(trimmed)) return null
  // 无句读的短碎片（页眉残留、作者/单位行）不挂锚点，免得整页都是按钮
  if (!/[。！？.!?；;：:]/.test(trimmed) && trimmed.length < 40) return null
  if (/^(```|~~~)/.test(trimmed)) return null
  if (trimmed.startsWith('|')) return null
  if (/^(!\[|<img\b)/i.test(trimmed)) return null
  return trimmed
}

interface LessonCoachInfo {
  materialTitle: string
  chapterTitle: string
  chapterNumber: number
  chapterTotal: number
}

/** 拼给教练的复盘上下文：本章标题 + 本次自测得分与反馈（拿不到就不写，别编）。 */
function buildReviewContext(
  info: LessonCoachInfo,
  result?: { score?: number | null; feedback?: string | null },
): string {
  const feedback = (result?.feedback ?? '').trim().slice(0, FEEDBACK_CLIP)
  const score = typeof result?.score === 'number' ? Math.round(result.score) : null
  return [
    `我刚刚学完这一课，帮我复盘。`,
    `本章：${info.chapterTitle}（${trf('第 {0}/{1} 章', [info.chapterNumber, info.chapterTotal])}，${info.materialTitle}）`,
    score != null ? `本次自测得分：${score} / 100。` : '',
    feedback ? `自测反馈：${feedback}` : '',
  ].filter(Boolean).join('\n')
}

/** 制卡张数选择：本地拼装不花算力，只限制一次落几张，避免卡片过载。 */
function CardCountPicker({
  value,
  onChange,
  disabled,
}: {
  value: number
  onChange: (next: number) => void
  disabled?: boolean
}) {
  return (
    <span className={s.countPicker}>
      <button
        type="button"
        className={s.countBtn}
        aria-label={tr('少一张')}
        disabled={disabled || value <= 1}
        onClick={() => onChange(value - 1)}
      >
        −
      </button>
      <span className={s.countValue}>{trf('{0} 张', [value])}</span>
      <button
        type="button"
        className={s.countBtn}
        aria-label={tr('多一张')}
        disabled={disabled || value >= 5}
        onClick={() => onChange(value + 1)}
      >
        +
      </button>
      <span className={s.countHint}>{tr('最多 5 张，已出过的不会重复')}</span>
    </span>
  )
}

export function LessonPage() {
  const { goalId, chapterId } = useParams()
  const chapter = Number(chapterId)
  const goal = Number(goalId)
  if (!Number.isSafeInteger(chapter) || chapter < 1) {
    return (
      <div className={s.page}>
        <Notice tone="danger" title={tr('课时不存在')}>
          {tr('请从课程页重新进入这一课。')}
        </Notice>
      </div>
    )
  }
  return (
    <LessonView
      key={`${Number.isSafeInteger(goal) ? goal : 0}:${chapter}`}
      goalId={Number.isSafeInteger(goal) ? goal : 0}
      chapterId={chapter}
    />
  )
}

function LessonView({ goalId, chapterId }: { goalId: number; chapterId: number }) {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const query = useQuery({
    queryKey: qk.lesson(chapterId, goalId),
    queryFn: async () => {
      const bundle = await getLessonBundle(chapterId, goalId)
      const materialId = bundle.lesson.chapter.material_id
      // 首屏只发 bundle 一个请求：把子组件 / marks 查询要用的缓存一次填好，
      // 它们挂载时直接命中新鲜数据，不会再各发一次列表请求。
      qc.setQueryData(['lesson-wrapup', chapterId], bundle.wrapup)
      if (materialId != null) {
        qc.setQueryData(['lesson-marks', 'highlights', materialId], bundle.highlights)
        qc.setQueryData(['lesson-marks', 'annotations', materialId], bundle.annotations)
        qc.setQueryData(['lesson-marks', 'bookmarks', materialId], bundle.bookmarks)
      }
      return bundle.lesson
    },
    staleTime: 60_000,
  })
  const [noteSaved, setNoteSaved] = useState(false)
  const [savingNote, setSavingNote] = useState(false)

  const generate = useMutation({
    mutationFn: (force: boolean) => generateLesson(chapterId, force),
    onSuccess: result => {
      qc.setQueryData<LessonDetail>(qk.lesson(chapterId, goalId), previous => (
        previous ? { ...previous, lesson: result.lesson } : previous
      ))
    },
  })
  const complete = useMutation({
    mutationFn: () => completeLesson(chapterId, goalId),
    onSuccess: () => {
      void invalidateToday(qc)
      void qc.invalidateQueries({ queryKey: qk.courses })
      void qc.invalidateQueries({ queryKey: ['lesson-wrapup', chapterId] })
    },
  })
  // complete.data 只活在这一次会话里：刷新页面后它没了，用户就再也看不到
  // 已经生成过的自传/群聊/续接点。结课行是"本课已完成"的持久证据，用它兜底。
  const wrapupPeek = useQuery({
    queryKey: ['lesson-wrapup', chapterId],
    queryFn: () => getChapterWrapup(chapterId),
    // bundle 已经预填了这个 key，等主查询成功后再启用，避免首屏多打一次 wrapup。
    enabled: query.isSuccess,
    staleTime: 60_000,
    retry: false,
  })
  const [peekLesson, setPeekLesson] = useState(false)
  const [cardCount, setCardCount] = useState(3)
  const generateCards = useMutation({
    mutationFn: () => generateChapterCards(chapterId, cardCount),
    onSuccess: res => {
      if (res.created > 0) {
        const rest = (res.available ?? 0) - res.created
        if (rest > 0) {
          toast.success(trf('已生成 {0} 张记忆卡，本章还能出 {1} 张', [res.created, rest]))
        } else {
          toast.success(trf('已生成 {0} 张记忆卡', [res.created]))
        }
      } else {
        toast.info(tr('本章该出的卡都已经出过了'))
      }
      qc.setQueryData<LessonDetail>(qk.lesson(chapterId, goalId), previous => {
        if (!previous) return previous
        const count = Math.max(previous.existing_cards ?? 0, res.created)
        return { ...previous, existing_cards: count }
      })
      void qc.invalidateQueries({ queryKey: qk.lesson(chapterId, goalId) })
    },
    onError: err => {
      toast.error(getApiErrorMessage(err, '生成记忆卡失败'))
    },
  })

  const data = query.data
  const lesson = data?.lesson ?? null
  const chapter = data?.chapter
  const blocks = useMemo(() => contentBlocks(chapter?.content ?? ''), [chapter?.content])
  const figures = useMemo(() => data?.figures ?? [], [data?.figures])
  const figureByLabel = useMemo(() => {
    const map = new Map<string, LessonFigure>()
    for (const figure of figures) map.set(figure.label, figure)
    return map
  }, [figures])
  const outline = useMemo(() => outlineItems(blocks), [blocks])
  const [tocOpen, setTocOpen] = useState(false)

  // 正文容器：划词监听 + 可见页码探测。
  const contentRef = useRef<HTMLDivElement | null>(null)
  const [selTarget, setSelTarget] = useState<SelectionTarget | null>(null)
  const [selection, setSelection] = useState('')
  const [visiblePage, setVisiblePage] = useState<number | null>(null)
  // 插图预览：本课原文里的插图走灯箱（可缩放 / 可关），不再 target="_blank" 打开裸图文件
  const [figurePreview, setFigurePreview] = useState<{ url: string; caption: string } | null>(null)

  const askCoach = useCompanion(st => st.askAbout)

  const coachInfo = useMemo<LessonCoachInfo>(() => ({
    materialTitle: data?.progress.goal_title || '',
    chapterTitle: chapter?.title ?? '',
    chapterNumber: (data?.progress.position || 1),
    chapterTotal: data?.progress.total ?? 0,
  }), [data?.progress.goal_title, data?.progress.position, data?.progress.total, chapter?.title])


  // ── 本课原文的标记：高亮 / 批注 / 书签 / 阅读断点 ─────────────────────────
  // 课时页渲染的是「本章正文」，而标记都落在「材料全文偏移」上。后端给的
  // chapter.source_start 就是本章正文在全文里的起点，chapterMarks 负责把章内
  // 引文换算成 source_start + 章内偏移，于是课时页与阅读器共用同一批记录。
  const materialId = chapter?.material_id ?? null
  const chapterBase = chapter?.source_start ?? null
  const chapterText = chapter?.content ?? ''
  const currentChapterId = chapter?.id ?? null
  const hasAnchor = chapterBase != null && chapterText.length > 0
  const translationEligible = materialId != null && isEnglishDominantText(chapterText)
  const translationPageRange = useMemo<[number, number] | null>(
    () =>
      chapter?.page_start != null && chapter?.page_end != null
        ? [chapter.page_start, chapter.page_end]
        : null,
    [chapter?.page_start, chapter?.page_end],
  )
  const marksKey = useCallback(
    (kind: 'highlights' | 'annotations' | 'bookmarks') =>
      ['lesson-marks', kind, materialId] as const,
    [materialId],
  )
  const highlightsQuery = useQuery({
    queryKey: marksKey('highlights'),
    queryFn: () => listHighlights(materialId as number),
    enabled: materialId != null,
    staleTime: 60_000,
  })
  const annotationsQuery = useQuery({
    queryKey: marksKey('annotations'),
    queryFn: () => listAnnotations(materialId as number),
    enabled: materialId != null,
    staleTime: 60_000,
  })
  const bookmarksQuery = useQuery({
    queryKey: marksKey('bookmarks'),
    queryFn: () => listBookmarks(materialId as number),
    enabled: materialId != null,
    staleTime: 60_000,
  })

  const belongsToChapter = useCallback(
    (mark: { chapter_id?: number | null; start_offset?: number | null; locator?: string | null }) => {
      if (currentChapterId != null && mark.chapter_id != null) return mark.chapter_id === currentChapterId
      if (chapterBase != null && typeof mark.start_offset === 'number') {
        return withinChapter(mark.start_offset, chapterBase, chapterText.length)
      }
      if (mark.locator && currentChapterId != null) return mark.locator.includes(`"c":${currentChapterId}`)
      return false
    },
    [chapterBase, currentChapterId, chapterText.length],
  )

  const chapterHighlights = useMemo<MaterialHighlight[]>(
    () => (highlightsQuery.data?.items ?? []).filter(item => belongsToChapter(item)),
    [belongsToChapter, highlightsQuery.data],
  )
  const chapterAnnotations = useMemo<MaterialAnnotation[]>(
    () => (annotationsQuery.data?.items ?? []).filter(item => belongsToChapter(item)),
    [annotationsQuery.data, belongsToChapter],
  )
  const chapterBookmarks = useMemo<MaterialBookmark[]>(
    () => (bookmarksQuery.data?.items ?? []).filter(item => belongsToChapter(item)),
    [belongsToChapter, bookmarksQuery.data],
  )
  const blockOffsetList = useMemo(
    () => blockOffsets(blocks.map(block => (block.page === null ? block.text : '')), chapterText),
    [blocks, chapterText],
  )

  const [marksOpen, setMarksOpen] = useState(false)
  const [translationOpen, setTranslationOpen] = useState(false)
  const translation = useMaterialTranslation(
    materialId,
    translationEligible && translationOpen,
  )
  const inlineTranslations = useMemo(() => {
    if (!translationOpen || !translationEligible || !translation.content) {
      return new Map<number, string[]>()
    }
    return attachTranslationsToBlocks(
      blocks,
      chapterText,
      translation.content,
      translationPageRange,
    )
  }, [translationOpen, translationEligible, translation.content, blocks, chapterText, translationPageRange])
  const [markBusy, setMarkBusy] = useState(false)
  const [draft, setDraft] = useState<{ quote: string; start: number; end: number; body: string } | null>(null)

  const flashBlock = useCallback((index: number) => {
    const el = document.getElementById(`blk-${index}`)
    if (!el) return
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
    el.animate?.(
      [{ backgroundColor: 'rgba(224, 175, 76, 0.35)' }, { backgroundColor: 'transparent' }],
      { duration: 1400 },
    )
  }, [])

  const jumpToLocalOffset = useCallback(
    (local: number) => {
      if (blockOffsetList.length === 0) return
      flashBlock(nearestBlock(blockOffsetList, Math.max(0, local)))
    },
    [blockOffsetList, flashBlock],
  )

  const jumpToQuote = useCallback(
    (quote: string) => {
      const hit = chapterText ? findQuoteRange(chapterText, quote) : null
      if (!hit) return
      jumpToLocalOffset(hit.start)
    },
    [chapterText, jumpToLocalOffset],
  )

  const resolveRange = useCallback(
    (quote: string) => {
      if (!hasAnchor || chapterBase == null) return null
      const hit = findQuoteRange(chapterText, quote)
      if (!hit) return null
      return { start: chapterBase + hit.start, end: chapterBase + hit.end }
    },
    [chapterBase, chapterText, hasAnchor],
  )

  const refreshMarks = useCallback(async () => {
    await qc.invalidateQueries({ queryKey: ['lesson-marks'] })
  }, [qc])

  const handleChapterHighlight = useCallback(
    async (quote: string) => {
      const range = resolveRange(quote)
      if (!range || materialId == null || currentChapterId == null) {
        toast.error(tr('这一段没在原文里定位到，换一段再试'))
        return
      }
      setMarkBusy(true)
      try {
        await createHighlight(materialId, {
          quote,
          start_offset: range.start,
          end_offset: range.end,
          color: 'yellow',
          chapter_id: currentChapterId,
          locator: JSON.stringify({ k: 'text', m: materialId, c: currentChapterId }),
        })
        await refreshMarks()
        toast.success(tr('已高亮'))
      } catch (err) {
        toast.error(getApiErrorMessage(err, tr('高亮没存上')))
      } finally {
        setMarkBusy(false)
      }
    },
    [currentChapterId, materialId, refreshMarks, resolveRange],
  )

  const handleChapterAnnotate = useCallback(
    (quote: string) => {
      const range = resolveRange(quote)
      if (!range || currentChapterId == null) {
        toast.error(tr('这一段没在原文里定位到，换一段再试'))
        return
      }
      setDraft({ quote, start: range.start, end: range.end, body: '' })
    },
    [currentChapterId, resolveRange],
  )

  const saveDraft = useCallback(async () => {
    if (!draft || materialId == null || currentChapterId == null) return
    const body = draft.body.trim()
    if (!body) {
      toast.error(tr('批注还没写内容'))
      return
    }
    setMarkBusy(true)
    try {
      await createAnnotation(materialId, {
        quote: draft.quote,
        body,
        start_offset: draft.start,
        end_offset: draft.end,
        chapter_title: chapter?.title ?? null,
        locator: JSON.stringify({ k: 'text', m: materialId, c: currentChapterId }),
      })
      setDraft(null)
      await refreshMarks()
      toast.success(tr('批注已保存'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('批注没存上')))
    } finally {
      setMarkBusy(false)
    }
  }, [chapter?.title, currentChapterId, draft, materialId, refreshMarks])

  const currentBlockIndex = useCallback(() => {
    for (let index = 0; index < blocks.length; index += 1) {
      const el = document.getElementById(`blk-${index}`)
      if (!el) continue
      if (el.getBoundingClientRect().bottom > 132) return index
    }
    return Math.max(0, blocks.length - 1)
  }, [blocks])

  // 和阅读器同一口径：全文百分比 = 全文偏移 / 材料全文长度。
  // 阅读器按滚动比例算，两处共用一行进度记录，公式不一致就会互相跳数字。
  const chapterPercent = useCallback(
    (index: number) => {
      const length = chapter?.material_length ?? 0
      if (length <= 0 || chapterBase == null) return 0
      const offset = chapterBase + (blockOffsetList[index] ?? 0)
      return Math.min(100, Math.round((offset / length) * 1000) / 10)
    },
    [chapter?.material_length, chapterBase, blockOffsetList],
  )

  const addChapterBookmark = useCallback(async () => {
    if (!hasAnchor || chapterBase == null || materialId == null || currentChapterId == null) {
      toast.error(tr('本章原文还没定位到，先存不了书签'))
      return
    }
    const index = currentBlockIndex()
    const local = blockOffsetList[index] ?? 0
    const quote = blocks[index]?.text?.slice(0, 80) ?? null
    setMarkBusy(true)
    try {
      await createBookmark(materialId, {
        offset: chapterBase + local,
        percent: chapterPercent(index),
        label: quote ?? chapter?.title ?? null,
        chapter_title: chapter?.title ?? null,
        quote,
        locator: JSON.stringify({ k: 'chapter', m: materialId, c: currentChapterId, o: local }),
      })
      await refreshMarks()
      toast.success(tr('已加书签'))
    } catch (err) {
      toast.error(getApiErrorMessage(err, tr('书签没存上')))
    } finally {
      setMarkBusy(false)
    }
  }, [
    blockOffsetList,
    blocks,
    chapter?.title,
    chapterBase,
    currentChapterId,
    chapterPercent,
    currentBlockIndex,
    hasAnchor,
    materialId,
    refreshMarks,
  ])

  const removeHighlightById = useCallback(
    async (highlightId: number) => {
      try {
        await deleteHighlight(highlightId)
        await refreshMarks()
      } catch (err) {
        toast.error(getApiErrorMessage(err, tr('删除失败')))
      }
    },
    [refreshMarks],
  )

  const removeAnnotationById = useCallback(
    async (annotationId: number) => {
      try {
        await deleteAnnotation(annotationId)
        await refreshMarks()
      } catch (err) {
        toast.error(getApiErrorMessage(err, tr('删除失败')))
      }
    },
    [materialId, refreshMarks],
  )

  const removeBookmarkById = useCallback(
    async (bookmarkId: number) => {
      try {
        await deleteBookmark(bookmarkId)
        await refreshMarks()
      } catch (err) {
        toast.error(getApiErrorMessage(err, tr('删除失败')))
      }
    },
    [materialId, refreshMarks],
  )

  // 阅读断点：课上滚到哪儿就存到哪儿（字符偏移），回到这一章时接着上次的位置。
  const savedOffsetRef = useRef<number | null>(null)
  useEffect(() => {
    if (materialId == null || !hasAnchor || blockOffsetList.length === 0) return
    let timer = 0
    const flush = () => {
      const index = currentBlockIndex()
      const local = blockOffsetList[index] ?? 0
      const offset = (chapterBase ?? 0) + local
      if (savedOffsetRef.current === offset) return
      savedOffsetRef.current = offset
      void saveReadingProgress(materialId, {
        offset,
        percent: chapterPercent(index),
        mode: 'text',
        chapter_title: chapter?.title ?? null,
        quote: blocks[index]?.text?.slice(0, 80) ?? null,
        locator: JSON.stringify({ k: 'chapter', m: materialId, c: currentChapterId, o: local }),
      }).catch(() => undefined)
    }
    const onScroll = () => {
      window.clearTimeout(timer)
      timer = window.setTimeout(flush, 900)
    }
    // 壳层把滚动放在内层 div 上（window.scrollY 恒为 0），
    // 所以用捕获阶段监听 document，才能收到内层容器的 scroll。
    document.addEventListener('scroll', onScroll, { capture: true, passive: true })
    return () => {
      window.clearTimeout(timer)
      document.removeEventListener('scroll', onScroll, { capture: true })
    }
  }, [
    blockOffsetList,
    blocks,
    chapter?.title,
    chapterBase,
    currentChapterId,
    chapterPercent,
    currentBlockIndex,
    hasAnchor,
    materialId,
  ])

  const restoredChapterRef = useRef<number | null>(null)
  useEffect(() => {
    if (materialId == null || !hasAnchor || currentChapterId == null) return
    if (blockOffsetList.length === 0) return
    if (restoredChapterRef.current === currentChapterId) return
    restoredChapterRef.current = currentChapterId
    let cancelled = false
    let clearTimers: (() => void) | null = null
    void getReadingProgress(materialId)
      .then(progress => {
        if (cancelled || chapterBase == null) return
        if ((progress.mode ?? 'text') !== 'text') return
        if (!withinChapter(progress.offset, chapterBase, chapterText.length)) return
        const local = progress.offset - chapterBase
        const target = nearestBlock(blockOffsetList, Math.max(0, local))
        const inView = () => {
          const el = document.getElementById(`blk-${target}`)
          if (!el) return false
          const rect = el.getBoundingClientRect()
          return rect.top > 60 && rect.bottom < window.innerHeight - 80
        }
        // 首屏图片和字体撑开高度会把第一次定位顶偏，目标段没进视口就再定一次。
        const timers = [260, 900, 1800].map(delay =>
          window.setTimeout(() => {
            if (!inView()) jumpToLocalOffset(local)
          }, delay),
        )
        clearTimers = () => timers.forEach(window.clearTimeout)
      })
      .catch(() => undefined)
    return () => {
      cancelled = true
      clearTimers?.()
    }
  }, [blockOffsetList.length, chapterBase, currentChapterId, chapterText.length, hasAnchor, jumpToLocalOffset, materialId])

  const markCount = chapterHighlights.length + chapterAnnotations.length + chapterBookmarks.length

  const buildLessonContext = useCallback(() => {
    const lines: string[] = []
    if (coachInfo.materialTitle) lines.push(`书目：${coachInfo.materialTitle}`)
    lines.push(`${coachInfo.chapterTitle}${coachInfo.chapterTotal > 0 ? trf('（第 {0}/{1} 章）', [coachInfo.chapterNumber, coachInfo.chapterTotal]) : ''}`)
    if (visiblePage != null) lines.push(`正在阅读：第 ${visiblePage} 页`)
    if (selection.trim()) lines.push(`选中：${selection.trim().slice(0, 300)}`)
    return lines.join('\n')
  }, [coachInfo, visiblePage, selection])

  const onAskCoachFloating = useCallback(() => {
    askCoach(buildLessonContext(), chapter?.id ?? null)
  }, [askCoach, buildLessonContext])

  // 监听正文选区：≥2 字、在正文容器内才浮出气泡。
  const syncSelection = useCallback(() => {
    const root = contentRef.current
    if (!root) return
    const sel = window.getSelection()
    const text = sel?.toString() ?? ''
    if (!sel || sel.isCollapsed || text.trim().length < 2) {
      setSelTarget(null)
      return
    }
    const anchor = sel.anchorNode
    if (
      !anchor ||
      !root.contains(anchor) ||
      anchor.parentElement?.closest('[data-inline-translation]')
    ) {
      setSelTarget(null)
      return
    }
    const range = sel.getRangeAt(0)
    const rect = range.getBoundingClientRect()
    setSelection(text)
    setSelTarget({
      text: text.slice(0, SELECTION_CLIP),
      term: text.trim().slice(0, 24),
      top: rect.top,
      left: rect.left + rect.width / 2,
      placement: rect.top > 120 ? 'top' : 'bottom',
    })
  }, [])

  useEffect(() => {
    const onSelectionChange = () => {
      if (window.getSelection()?.isCollapsed) setSelTarget(null)
    }
    document.addEventListener('selectionchange', onSelectionChange)
    return () => document.removeEventListener('selectionchange', onSelectionChange)
  }, [])

  // 当前可见页码：距离视口顶部最近且已进入视口的分页标记。
  useEffect(() => {
    if (!contentRef.current || blocks.length === 0) return
    const update = () => {
      const rootEl = contentRef.current
      if (!rootEl) return
      const rootRect = rootEl.getBoundingClientRect()
      const pages: Array<{ page: number; top: number }> = []
      rootEl.querySelectorAll<HTMLElement>(`[data-page-mark]`).forEach(node => {
        const rect = node.getBoundingClientRect()
        if (rect.top > rootRect.bottom || rect.bottom < rootRect.top) return
        if (rect.top < 0) return
        const page = Number(node.dataset.page)
        if (!Number.isFinite(page)) return
        pages.push({ page, top: rect.top })
      })
      pages.sort((a, b) => a.top - b.top)
      setVisiblePage(pages.length > 0 ? pages[0].page : null)
    }
    update()
    window.addEventListener('scroll', update, { passive: true })
    window.addEventListener('resize', update)
    return () => {
      window.removeEventListener('scroll', update)
      window.removeEventListener('resize', update)
    }
  }, [blocks])

  usePageChrome({ title: chapter?.title ?? tr('课时') })

  if (query.isLoading) {
    return (
      <div className={s.page}>
        <Skeleton height={42} radius={12} />
        <div style={{ marginTop: '1rem' }}>
          <Skeleton height={280} radius={18} />
        </div>
      </div>
    )
  }

  if (query.isError || !data || !chapter) {
    return (
      <div className={s.page}>
        <Notice
          tone="danger"
          title={tr('课时暂时没能加载')}
          actions={
            <Button size="sm" icon={<RefreshCw />} onClick={() => void query.refetch()}>
              {tr('重试')}
            </Button>
          }
        >
          {tr('确认后端已启动后再试一次。')}
        </Notice>
      </div>
    )
  }

  // "第 N/M 章"用后端给的 position；progress.done 是"已进到第几章"，
  // 学完第 1 章后会领先一格，显示成第 2 章。
  const chapterNumber = data.progress.position || 1
  const existingCards = data.existing_cards ?? 0

  // complete.data 优先（本次会话刚点完）；否则用已存在的结课行把完成态还原出来。
  const doneResult = complete.data
    ? { nextChapter: complete.data.next_chapter, progress: complete.data.progress }
    : wrapupPeek.data
      ? { nextChapter: data.neighbors.next, progress: data.progress }
      : null

  if (doneResult && !peekLesson) {
    const result = { next_chapter: doneResult.nextChapter, progress: doneResult.progress }
    return (
      <div className={s.page}>
        <div className={s.topBar}>
          <Link to="/courses" className={s.back}>
            <ArrowLeft size={14} aria-hidden />
            {tr('返回课程')}
          </Link>
          <button type="button" className={s.back} onClick={() => setPeekLesson(true)}>
            {tr('重看课文')}
          </button>
        </div>
        <section className={`${s.card} ${s.doneCard}`} aria-label={tr('本课完成')}>
          <p className={s.quizCounter}>{trf('第 {0}/{1} 章', [chapterNumber, data.progress.total])}</p>
          <CheckCircle2 size={30} aria-hidden style={{ color: 'var(--mx-m4)' }} />
          <h1 className={s.doneTitle}>{tr('这一课学完了')}</h1>
          <p className={s.doneText}>
            {lesson?.summary || tr('你已经完成本章的学习，进度已更新。')}
          </p>
          <div className={s.doneActions}>
            {result.next_chapter ? (
              <Button
                variant="primary"
                iconRight={<ArrowRight size={14} />}
                onClick={() => navigate(`/lesson/${goalId}/${result.next_chapter!.id}`)}
              >
                {trf('下一课 · {0}', [result.next_chapter.title])}
              </Button>
            ) : (
              <Button variant="primary" iconRight={<ArrowRight size={14} />} onClick={() => navigate('/courses')}>
                {tr('返回课程')}
              </Button>
            )}
            <Link to="/today" style={{ color: 'var(--mx-text-2)', fontSize: 'var(--mx-type-caption)' }}>
              {tr('回到今天')}
            </Link>
          </div>
          <details className={s.afterClass}>
            <summary className={s.afterClassSummary}>{tr('课后整理：笔记、教练复盘、记忆卡')}</summary>
            <div className={s.doneActions} style={{ marginTop: '0.75rem' }}>
              <Button
                loading={savingNote}
                disabled={!lesson || noteSaved}
                onClick={() => void saveNote()}
              >
                {noteSaved ? tr('已存为笔记') : tr('存为笔记')}
              </Button>
              <Button
                onClick={() => askCoach(buildReviewContext(coachInfo), chapter?.id ?? null)}
              >
                {tr('找教练复盘')}
              </Button>
              <CardCountPicker
                value={cardCount}
                onChange={setCardCount}
                disabled={generateCards.isPending}
              />
              <Button
                variant="editorial"
                loading={generateCards.isPending}
                disabled={generateCards.isPending}
                onClick={() => generateCards.mutate()}
              >
                {generateCards.isPending ? tr('生成中…') : tr('生成记忆卡')}
              </Button>
            </div>
            <LessonWrapup chapterId={chapter.id} />
          </details>
        </section>
      </div>
    )
  }

  async function saveNote() {
    if (!lesson || !chapter || noteSaved) return
    setSavingNote(true)
    try {
      const content = [
        lesson.objective,
        lesson.key_points.map(point => `- ${point}`).join('\n'),
        lesson.summary,
        lesson.terms.map(term => `${term.term}：${term.definition}`).join('\n'),
      ].join('\n\n')
      const saved = await createNote({
        title: `${chapter.title} · ${tr('课时小结')}`,
        content,
        note_type: 'summary',
        chapter_id: chapter.id,
        material_id: chapter.material_id ?? null,
        source_ref: {
          v: 1,
          chapter_id: chapter.id,
          material_id: chapter.material_id ?? undefined,
          timestamp: new Date().toISOString(),
        },
      })
      if (saved) {
        setNoteSaved(true)
        toast.success(tr('已存为笔记'))
      } else {
        toast.error(tr('笔记保存失败，请稍后重试'))
      }
    } finally {
      setSavingNote(false)
    }
  }

  return (
    <div className={s.page}>
      <div className={s.topBar}>
        <Link to="/courses" className={s.back} aria-label={tr('返回课程')}>
          <ArrowLeft size={14} aria-hidden />
          {tr('课程')}
        </Link>
        <div className={s.heading}>
          <h1 className={s.title}>{chapter.title}</h1>
          <p className={s.meta}>
            {trf('第 {0}/{1} 章', [chapterNumber, data.progress.total])}
            {data.progress.goal_title ? ` · ${data.progress.goal_title}` : ''}
          </p>
        </div>
        {doneResult && (
          <button type="button" className={s.back} onClick={() => setPeekLesson(false)}>
            {tr('回到结课回顾')}
          </button>
        )}
      </div>
      <div
        className={s.progressTrack}
        role="progressbar"
        aria-label={tr('课程进度')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={data.progress.percent}
      >
        <div className={s.progressFill} style={{ width: `${data.progress.percent}%` }} />
      </div>

      <div className={s.layout}>
        <div className={s.main}>
          {outline.length > 0 && (
            <section className={s.card} aria-label={tr('目录')}>
              <button
                type="button"
                className={s.tocToggle}
                aria-expanded={tocOpen}
                onClick={() => setTocOpen(open => !open)}
              >
                <ListTree size={15} aria-hidden />
                <span>{trf('目录 · {0} 节', [outline.length])}</span>
                <ChevronDown
                  size={15}
                  aria-hidden
                  className={tocOpen ? s.tocChevronOpen : s.tocChevron}
                />
              </button>
              {tocOpen && (
                <ol className={s.tocList}>
                  {outline.map(item => (
                    <li key={item.id} className={s.tocItem}>
                      <button
                        type="button"
                        className={item.level > 0 ? `${s.tocLink} ${s.tocSub}` : s.tocLink}
                        onClick={() =>
                          document
                            .getElementById(item.id)
                            ?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                        }
                      >
                        {item.text}
                      </button>
                    </li>
                  ))}
                </ol>
              )}
            </section>
          )}
          <section className={s.card} aria-label={tr('本课原文')}>
            <div className={s.cardHead}>
              <h2 className={s.cardTitle}>
                <BookOpen size={15} aria-hidden style={{ verticalAlign: '-2px', marginRight: '0.375rem' }} />
                {tr('本课原文')}
              </h2>
              {(translationEligible || hasAnchor) && (
                <div className={s.markBar}>
                  {translationEligible && (
                    <button
                      type="button"
                      className={s.markBtn}
                      aria-expanded={translationOpen}
                      onClick={() => setTranslationOpen(open => !open)}
                    >
                      <Languages size={14} aria-hidden />
                      {tr('中英对照')}
                    </button>
                  )}
                  {hasAnchor && (
                    <>
                      <button
                        type="button"
                        className={s.markBtn}
                        onClick={() => void addChapterBookmark()}
                        disabled={markBusy}
                      >
                        <BookmarkIcon size={14} aria-hidden />
                        {tr('加书签')}
                      </button>
                      <button
                        type="button"
                        className={s.markBtn}
                        aria-expanded={marksOpen}
                        onClick={() => setMarksOpen(open => !open)}
                      >
                        <StickyNote size={14} aria-hidden />
                        {markCount > 0 ? trf('标记 {0}', [markCount]) : tr('标记')}
                      </button>
                    </>
                  )}
                </div>
              )}
            </div>
            {translationEligible && translationOpen && translation.status !== 'ready' && (
              <p className={s.inlineTranslationHint}>
                {translation.status === 'loading' && tr('正在读取已缓存的翻译…')}
                {translation.status === 'streaming' &&
                  (translation.progress && translation.progress.total > 0
                    ? trf('中英对照 · 第 {0}/{1} 段', [translation.progress.done, translation.progress.total])
                    : tr('正在翻译全文，请稍候…'))}
                {translation.error && <span role="alert">{translation.error}</span>}
                {translation.error && (
                  <button
                    type="button"
                    className={s.inlineTranslationRetry}
                    onClick={() => void translation.retranslate()}
                  >
                    {tr('重试')}
                  </button>
                )}
              </p>
            )}
            {translationEligible && translationOpen && translation.status === 'ready' && translation.stale && (
              <p className={s.inlineTranslationHint}>
                {tr('原文已更新，当前译文可能过期，可点击「重新翻译」。')}
                <button
                  type="button"
                  className={s.inlineTranslationRetry}
                  onClick={() => void translation.retranslate()}
                >
                  {tr('重新翻译')}
                </button>
              </p>
            )}
            {blocks.length === 0 ? (
              <p className={s.cardMuted}>{tr('本章还没有可阅读的原文。')}</p>
            ) : (
          <div
          ref={contentRef}
          className={s.content}
          onMouseUp={syncSelection}
          onTouchEnd={syncSelection}
        >
                {blocks.map((block, index) => {
                  if (block.page !== null) {
                    return (
              <div key={`page-${index}`} className={s.pageMark} data-page-mark data-page={block.page}>
                        {trf('第 {0} 页', [block.page])}
                      </div>
                    )
                  }
                  const label = figureLabelOf(block.text)
                  const figure = label ? figureByLabel.get(label) : undefined
                  const isHeading = headingText(block.text)
                  const askBody = askAnchorBody(block.text)
                  const inlineZh = inlineTranslations.get(index)
                  return (
                    <Fragment key={`text-${index}`}>
                      {figure && (
                        <figure className={s.figure}>
                          <button
                            type="button"
                            className={s.figureLink}
                            onClick={() => setFigurePreview({ url: figure.url, caption: figure.caption })}
                            aria-label={trf('查看插图：{0}', [figure.caption])}
                          >
                            <img
                              className={s.figureImg}
                              src={figure.url}
                              alt={figure.caption}
                              loading="lazy"
                              decoding="async"
                            />
                          </button>
                        </figure>
                      )}
                      <div className={s.paragraphBlock}>
                        <p
                          id={`blk-${index}`}
                          data-material-prose-body="true"
                          className={[
                            s.paragraph,
                            isHeading ? s.paragraphHeading : '',
                            block.kind === 'title' ? s.paragraphTitle : '',
                            block.kind === 'byline' ? s.paragraphByline : '',
                          ]
                            .filter(Boolean)
                            .join(' ')}
                        >
                          {block.text}
                        </p>
                        {inlineZh?.map((zh, zhIndex) => (
                          <p
                            key={`zh-${index}-${zhIndex}`}
                            className={s.inlineTranslation}
                            data-inline-translation
                            data-testid="inline-translation"
                            lang="zh-CN"
                          >
                            {zh}
                          </p>
                        ))}
                        {askBody && block.kind === undefined && (
                          <div className={s.paragraphAskRow}>
                            <button
                              type="button"
                              className={s.paragraphAsk}
                              aria-label={tr('就这一段问教练')}
                              onClick={() => {
                                const where = [coachInfo.materialTitle, coachInfo.chapterTitle]
                                  .filter(Boolean)
                                  .join(' ')
                                askCoach(
                                  `关于这段内容：${clipAskAnchor(askBody)}\n（来源：${where || tr('本课原文')}）`,
                                  chapter?.id ?? null,
                                )
                              }}
                            >
                              <MessageCircle size={12} aria-hidden />
                              <span>{tr('问教练')}</span>
                            </button>
                          </div>
                        )}
                      </div>
                    </Fragment>
                  )
                })}
                <HighlightLayer
                  containerRef={contentRef}
                  highlights={chapterHighlights}
                  onRemove={highlightId => void removeHighlightById(highlightId)}
                />
              </div>
            )}
            {marksOpen && (
              <div className={s.markList}>
                {markCount === 0 ? (
                  <p className={s.cardMuted}>{tr('还没有标记。划词选一段，点「高亮」或「批注」。')}</p>
                ) : (
                  <>
                    {chapterBookmarks.map(bookmark => (
                      <div key={`bookmark-${bookmark.id}`} className={s.markItem}>
                        <button
                          type="button"
                          className={s.markMain}
                          onClick={() => jumpToLocalOffset(bookmark.offset - (chapterBase ?? 0))}
                        >
                          <span className={s.markChip}>{tr('书签')}</span>
                          <span className={s.markText}>{bookmark.quote || bookmark.label || tr('本章开头')}</span>
                        </button>
                        <button
                          type="button"
                          className={s.markDel}
                          aria-label={tr('删除书签')}
                          onClick={() => void removeBookmarkById(bookmark.id)}
                        >
                          <Trash2 size={14} aria-hidden />
                        </button>
                      </div>
                    ))}
                    {chapterAnnotations.map(annotation => (
                      <div key={`annotation-${annotation.id}`} className={s.markItem}>
                        <button type="button" className={s.markMain} onClick={() => jumpToQuote(annotation.quote)}>
                          <span className={s.markChip}>{tr('批注')}</span>
                          <span className={s.markText}>
                            <span className={s.markQuote}>{annotation.quote}</span>
                            <span className={s.markBody}>{annotation.body}</span>
                          </span>
                        </button>
                        <button
                          type="button"
                          className={s.markDel}
                          aria-label={tr('删除批注')}
                          onClick={() => void removeAnnotationById(annotation.id)}
                        >
                          <Trash2 size={14} aria-hidden />
                        </button>
                      </div>
                    ))}
                    {chapterHighlights.map(highlight => (
                      <div key={`highlight-${highlight.id}`} className={s.markItem}>
                        <button type="button" className={s.markMain} onClick={() => jumpToQuote(highlight.quote)}>
                          <span className={s.markChip}>{tr('高亮')}</span>
                          <span className={s.markText}>{highlight.quote}</span>
                        </button>
                        <button
                          type="button"
                          className={s.markDel}
                          aria-label={tr('删除高亮')}
                          onClick={() => void removeHighlightById(highlight.id)}
                        >
                          <Trash2 size={14} aria-hidden />
                        </button>
                      </div>
                    ))}
                  </>
                )}
              </div>
            )}
            {draft && (
              <div className={s.draftCard}>
                <p className={s.draftQuote}>{draft.quote}</p>
                <Textarea
                  value={draft.body}
                  rows={3}
                  placeholder={tr('写点批注…')}
                  onChange={event => setDraft({ ...draft, body: event.target.value })}
                />
                <div className={s.draftActions}>
                  <Button size="sm" onClick={() => void saveDraft()} disabled={markBusy}>
                    {tr('保存批注')}
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => setDraft(null)}>
                    {tr('取消')}
                  </Button>
                </div>
              </div>
            )}
          </section>
          <ImageLightbox
            open={figurePreview !== null}
            src={figurePreview?.url ?? ''}
            alt={figurePreview?.caption ?? ''}
            caption={figurePreview?.caption}
            onClose={() => setFigurePreview(null)}
          />
          <H5PSection chapterId={chapterId} />
          {lesson && (
            <div className={s.cardEntryRow}>
              {existingCards > 0 ? (
                <button
                  type="button"
                  className={s.cardEntry}
                  onClick={() => navigate('/anki')}
                >
                  {trf('查看记忆卡（{0}）', [existingCards])}
                </button>
              ) : (
                <>
                  <CardCountPicker
                    value={cardCount}
                    onChange={setCardCount}
                    disabled={generateCards.isPending}
                  />
                  <button
                    type="button"
                    className={s.cardEntry}
                    disabled={generateCards.isPending}
                    onClick={() => generateCards.mutate()}
                  >
                    {generateCards.isPending ? tr('生成中…') : tr('生成记忆卡')}
                  </button>
                </>
              )}
            </div>
          )}
        </div>

        <aside className={s.side}>
          {lesson ? (
            <>
              {lesson.brief && lesson.brief.trim() && (
                <section className={s.card} aria-label={tr('关键信息速览')}>
                  <h2 className={s.cardTitle}>{tr('关键信息速览')}</h2>
                  <p className={s.briefText}>{lesson.brief}</p>
                </section>
              )}
              <section className={s.card} aria-label={tr('本课目标')}>
                <h2 className={s.cardTitle}>{tr('本课目标')}</h2>
                <p className={s.cardMuted}>{lesson.objective}</p>
              </section>
              {lesson.mental_model && lesson.mental_model.trim() && (
                <section className={s.card} aria-label={tr('一句话心智模型')}>
                  <h2 className={s.cardTitle}>{tr('一句话心智模型')}</h2>
                  <p className={s.cardMuted}>{lesson.mental_model}</p>
                </section>
              )}
              <section className={s.card} aria-label={tr('三个要点')}>
                <h2 className={s.cardTitle}>{tr('3 个要点')}</h2>
                <ul className={s.points}>
                  {lesson.key_points.map((point, index) => (
                    <li key={index}>{point}</li>
                  ))}
                </ul>
              </section>
              {lesson.quick_checks && lesson.quick_checks.length > 0 && (
                <LessonQuickChecks quickChecks={lesson.quick_checks} />
              )}
              <section className={s.card} aria-label={tr('关键术语')}>
                <h2 className={s.cardTitle}>{tr('关键术语')}</h2>
                <div className={s.terms}>
                  {lesson.terms.map((term, index) => (
                    <details key={`${term.term}-${index}`} className={s.term}>
                      <summary>
                        <span>{term.term}</span>
                        {term.page != null && <span className={s.termPage}>{trf('第 {0} 页', [term.page])}</span>}
                      </summary>
                      <p className={s.termBody}>{term.definition}</p>
                    </details>
                  ))}
                </div>
              </section>
            </>
          ) : (
            <section className={s.card} aria-label={tr('生成课时讲解')}>
              <h2 className={s.cardTitle}>
                <Sparkles size={15} aria-hidden style={{ verticalAlign: '-2px', marginRight: '0.375rem' }} />
                {tr('生成课时讲解')}
              </h2>
              <p className={s.cardMuted}>
                {tr('本课还没有讲解包。生成后会得到本课目标、3 个要点和关键术语。')}
              </p>
              {generate.isError && (
                <div className={s.noticeGap} style={{ marginTop: '0.75rem' }}>
                  <Notice tone="danger" title={tr('生成失败')}>
                    {getApiErrorMessage(generate.error, tr('课时包生成失败，请稍后重试。'))}
                  </Notice>
                </div>
              )}
              <div className={s.actionStack}>
                <Button
                  variant="primary"
                  loading={generate.isPending}
                  icon={<Sparkles size={14} />}
                  onClick={() => generate.mutate(false)}
                >
                  {generate.isPending ? tr('正在生成…') : tr('生成本课讲解')}
                </Button>
                {generate.isPending && <GeneratingStages />}
              </div>
            </section>
          )}

          <details className={s.practiceDrawer}>
            <summary className={s.practiceDrawerSummary}>{tr('练一练 · 带学 / 挑战 / 自测')}</summary>
            <div className={s.practiceDrawerBody}>
              <LessonTutorCard chapterId={chapter.id} />
              <ChallengeEntryCard
                chapterId={chapter.id}
                chapterTitle={chapter.title ?? null}
                variant="lesson"
              />
              <SelfTest practiceTaskId={data.practice_task_id} chapterId={chapter.id} latestAttemptId={data.latest_attempt_id ?? null} />
            </div>
          </details>

          <section className={s.card} aria-label={tr('完成本课')}>
            <div className={s.actionStack}>
              <Button
                variant="primary"
                loading={complete.isPending}
                onClick={() => complete.mutate()}
              >
                {complete.isPending ? tr('正在完成…') : tr('完成本课')}
              </Button>
              {complete.isPending && <CompleteWaiting />}
              {lesson && (
                <details className={s.regenDetails}>
                  <summary>{tr('讲解不满意？')}</summary>
                  <Button
                    size="sm"
                    loading={generate.isPending}
                    onClick={() => generate.mutate(true)}
                  >
                    {tr('重新生成本课讲解')}
                  </Button>
                </details>
              )}
            </div>
          </section>
        </aside>
      </div>

      {/* 右下角悬浮「问教练」按钮 */}
      <button
        type="button"
        className={s.coachFab}
        aria-label={tr('问教练')}
        onClick={onAskCoachFloating}
      >
        <MessageCircle size={20} aria-hidden />
      </button>

      {/* 划词气泡 */}
      <SelectionPopover
        target={selTarget}
        actions={[
          {
            key: 'askCoach',
            label: tr('问教练'),
            tone: 'ink',
            icon: <MessageCircle size={14} aria-hidden />,
            onSelect: target => {
              const where = visiblePage != null
                ? `${coachInfo.materialTitle} ${coachInfo.chapterTitle} 第 ${visiblePage} 页`
                : `${coachInfo.materialTitle} ${coachInfo.chapterTitle}`
              askCoach(`关于这段内容：${target.text}\n（来源：${where}）`, chapter?.id ?? null)
              setSelTarget(null)
            },
          },
          {
            key: 'highlight',
            label: tr('高亮'),
            tone: 'evidence',
            icon: <Highlighter size={14} aria-hidden />,
            onSelect: target => {
              setSelTarget(null)
              void handleChapterHighlight(target.text)
            },
          },
          {
            key: 'annotate',
            label: tr('批注'),
            tone: 'live',
            icon: <StickyNote size={14} aria-hidden />,
            onSelect: target => {
              setSelTarget(null)
              handleChapterAnnotate(target.text)
            },
          },
        ]}
        onDismiss={() => setSelTarget(null)}
        ariaLabel={tr('划词快捷操作')}
      />
    </div>
  )
}

function SelfTest({ chapterId, latestAttemptId, practiceTaskId }: {
  practiceTaskId?: number | null
  chapterId: number
  latestAttemptId: number | null
}) {
  const qc = useQueryClient()
  const [quiz, setQuiz] = useState<ChapterQuiz | null>(null)
  const [answers, setAnswers] = useState<Record<string, string>>({})
  const [index, setIndex] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const latest = useQuery({
    queryKey: qk.latestQuiz(chapterId),
    queryFn: () => getChapterQuiz(latestAttemptId as number),
    enabled: latestAttemptId != null,
    staleTime: 60_000,
  })

  async function start() {
    setBusy(true)
    setError('')
    setQuiz(null)
    setAnswers({})
    setIndex(0)
    try {
      const value = await startChapterQuiz(chapterId, newAttemptId())
      setQuiz(value)
      setAnswers(value.answers ?? {})
    } catch (cause) {
      setError(getApiErrorMessage(cause, tr('自测暂时无法开始，请稍后重试。')))
    } finally {
      setBusy(false)
    }
  }

  async function saveAndAdvance() {
    if (!quiz) return
    setBusy(true)
    setError('')
    try {
      const value = await saveChapterQuizAnswers(quiz.id, answers)
      setQuiz(value)
      setIndex(current => Math.min(current + 1, value.questions.length - 1))
    } catch (cause) {
      setError(getApiErrorMessage(cause, tr('答案保存失败，请重试。')))
    } finally {
      setBusy(false)
    }
  }

  async function submit() {
    if (!quiz) return
    setBusy(true)
    setError('')
    try {
      const value = await submitChapterQuiz(quiz.id, answers)
      setQuiz(value)
      if (value.status === 'completed') void invalidateToday(qc)
    } catch (cause) {
      setError(getApiErrorMessage(cause, tr('提交失败，请重试。')))
    } finally {
      setBusy(false)
    }
  }

  async function retry() {
    if (!quiz) {
      await start()
      return
    }
    setBusy(true)
    setError('')
    try {
      const value = quiz.status === 'grading_failed'
        ? await submitChapterQuiz(quiz.id, quiz.answers)
        : await startChapterQuiz(chapterId, quiz.attempt_id, quiz.study_session_id)
      setQuiz(value)
      setAnswers(value.answers ?? {})
    } catch (cause) {
      setError(getApiErrorMessage(cause, tr('重试失败，请稍后再试。')))
    } finally {
      setBusy(false)
    }
  }

  const result = quiz?.result
  const question = quiz?.questions[index]
  const failed = quiz?.status === 'generation_failed' || quiz?.status === 'grading_failed'
  const pending = quiz?.status === 'generating' || quiz?.status === 'grading'
  const previousScore = latest.data?.status === 'completed' ? latest.data.score : null

  useEffect(() => {
    const value = latest.data
    if (!quiz && value && ['ready', 'grading', 'generating'].includes(value.status)) {
      setQuiz(value)
      setAnswers(value.answers ?? {})
      const first = value.questions.findIndex(item => !value.answers?.[String(item.index)]?.trim())
      setIndex(first < 0 ? 0 : first)
    }
  }, [latest.data, quiz])

  useEffect(() => {
    if (!quiz || !['generating', 'grading'].includes(quiz.status)) return
    let cancelled = false
    const timer = window.setInterval(() => {
      void getChapterQuiz(quiz.id).then(value => {
        if (cancelled || ['generating', 'grading'].includes(value.status)) return
        setQuiz(value)
        setAnswers(value.answers ?? {})
        const first = value.questions.findIndex(item => !value.answers?.[String(item.index)]?.trim())
        setIndex(first < 0 ? 0 : first)
      }).catch(() => { /* 保留 durable attempt，等待下一轮或重试 */ })
    }, 2000)
    return () => { cancelled = true; window.clearInterval(timer) }
  }, [quiz?.id, quiz?.status])

  return (
    <section className={s.card} aria-label={tr('本课自测')}>
      <h2 className={s.cardTitle}>{tr('本课自测')}</h2>
      {error && (
        <div className={s.noticeGap}>
          <Notice
            tone="danger"
            title={tr('请重试')}
            actions={<Button size="sm" disabled={busy} onClick={() => void retry()}>{tr('重试')}</Button>}
          >
            {error}
          </Notice>
        </div>
      )}
      {failed && (
        <Notice
          tone="warning"
          title={tr('自测暂时不可用')}
          actions={<Button size="sm" disabled={busy} onClick={() => void retry()}>{tr('重试本次自测')}</Button>}
        >
          {tr('没有生成有效题目或分数，可以重试这次自测。')}
        </Notice>
      )}
      {pending && (
        <p className={s.cardMuted}>{tr('正在准备…')}</p>
      )}
      {((!quiz && previousScore != null) || (quiz?.status === 'completed' && result)) && (
        <p className={s.cardMuted}>
          {tr('自测成绩不计入独立练习。')}
          {practiceTaskId != null && (
            <Link to={`/practice/${practiceTaskId}`}>{tr('去做任务独立练习')}</Link>
          )}
        </p>
      )}
      {!quiz && !failed && (
        <>
          {previousScore != null && (
            <p className={s.cardMuted} style={{ marginBottom: '0.75rem' }}>
              {trf('上次得分 {0}，重做', [Math.round(previousScore)])}
            </p>
          )}
          <Button variant="primary" loading={busy} onClick={() => void start()}>
            {busy ? tr('正在准备…') : previousScore != null ? tr('重做自测') : tr('开始自测')}
          </Button>
        </>
      )}
      {quiz?.status === 'ready' && question && (
        <>
          <p className={s.quizCounter}>{index + 1} / {quiz.questions.length}</p>
          <p className={s.quizQuestion}>{question.question}</p>
          <Textarea
            autoGrow
            maxHeight={220}
            maxLength={500}
            disabled={busy}
            value={answers[String(index)] ?? ''}
            aria-label={tr('你的回答')}
            placeholder={tr('用自己的话回答')}
            onChange={event => {
              const value = event.target.value
              setAnswers(current => ({ ...current, [String(index)]: value }))
            }}
          />
          <div className={s.actions}>
            <Button disabled={busy || index === 0} onClick={() => setIndex(current => current - 1)}>
              {tr('上一题')}
            </Button>
            {index < quiz.questions.length - 1 ? (
              <Button
                variant="primary"
                loading={busy}
                disabled={!answers[String(index)]?.trim()}
                onClick={() => void saveAndAdvance()}
              >
                {tr('保存并继续')}
              </Button>
            ) : (
              <Button
                variant="primary"
                loading={busy}
                disabled={!quiz.questions.every(item => answers[String(item.index)]?.trim())}
                onClick={() => void submit()}
              >
                {tr('提交自测')}
              </Button>
            )}
          </div>
        </>
      )}
      {result && quiz && (
        <>
          <p className={s.quizResultScore}>{Math.round(result.score)} / 100</p>
          <p className={s.cardMuted}>{result.feedback}</p>
          {result.items.filter(item => item.verdict !== 'correct').map(item => (
            <article key={item.index} className={s.quizItem}>
              <h4>{item.index + 1}. {item.question}</h4>
              <p><strong>{tr('你的回答')}：</strong>{item.user_answer}</p>
              <p><strong>{tr('参考要点')}：</strong>{item.reference_answer}</p>
              <p>{item.explanation}</p>
            </article>
          ))}
          <div className={s.actions}>
            <Button loading={busy} onClick={() => void start()}>{tr('再做一次')}</Button>
          </div>
        </>
      )}
    </section>
  )
}
