import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  ChevronDown,
  ListTree,
  MessageCircle,
  RefreshCw,
  Sparkles,
} from 'lucide-react'
import { Button, Notice, Skeleton, Textarea, toast } from '../../ui'
import { ImageLightbox } from '../../ui/ImageLightbox'
import { SelectionPopover, type SelectionTarget } from '../coach/SelectionPopover'
import { usePageChrome } from '../../app/shell/shellStore'
import { invalidateToday, qk } from '../../app/queryClient'
import { tr, trf } from '../../i18n'
import { getApiErrorMessage } from '../../services/apiClient'
import { createNote } from '../../services/noteApi'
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
  getLesson,
  type LessonDetail,
  type LessonFigure,
} from '../../services/lessonApi'
import { reflowPdfText } from '../materials/pdfText'
import s from './lesson.module.css'

interface ContentBlock {
  page: number | null
  text: string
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
  return blocks
}

/** 目录用：小节标题形如「1.1 电子封装工程」「第 2 章 …」 */
const OUTLINE_HEADING = /^(第\s*\d+\s*章|\d+(?:\.\d+){1,2})[\s\u3000]/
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
    if (!text || text.length > 40) return
    const match = text.match(OUTLINE_HEADING)
    if (!match) return
    items.push({ id: `blk-${index}`, text, level: (match[1].match(/\./g) || []).length })
  })
  return items
}

function headingText(text: string): boolean {
  const trimmed = text.trim()
  return trimmed.length <= 40 && OUTLINE_HEADING.test(trimmed)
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
    queryKey: qk.lesson(chapterId),
    queryFn: () => getLesson(chapterId),
    staleTime: 30_000,
  })
  const [noteSaved, setNoteSaved] = useState(false)
  const [savingNote, setSavingNote] = useState(false)

  const generate = useMutation({
    mutationFn: (force: boolean) => generateLesson(chapterId, force),
    onSuccess: result => {
      qc.setQueryData<LessonDetail>(qk.lesson(chapterId), previous => (
        previous ? { ...previous, lesson: result.lesson } : previous
      ))
    },
  })
  const complete = useMutation({
    mutationFn: () => completeLesson(chapterId),
    onSuccess: () => {
      void invalidateToday(qc)
      void qc.invalidateQueries({ queryKey: qk.courses })
    },
  })
  const generateCards = useMutation({
    mutationFn: () => generateChapterCards(chapterId),
    onSuccess: res => {
      if (res.created > 0) {
        toast.success(trf('已生成 {0} 张记忆卡', [res.created]))
      } else {
        toast.info(tr('这些卡片已经生成过了'))
      }
      qc.setQueryData<LessonDetail>(qk.lesson(chapterId), previous => {
        if (!previous) return previous
        const count = Math.max(previous.existing_cards ?? 0, res.created)
        return { ...previous, existing_cards: count }
      })
      void qc.invalidateQueries({ queryKey: qk.lesson(chapterId) })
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

  const buildLessonContext = useCallback(() => {
    const lines: string[] = []
    if (coachInfo.materialTitle) lines.push(`书目：${coachInfo.materialTitle}`)
    lines.push(`${coachInfo.chapterTitle}${coachInfo.chapterTotal > 0 ? trf('（第 {0}/{1} 章）', [coachInfo.chapterNumber, coachInfo.chapterTotal]) : ''}`)
    if (visiblePage != null) lines.push(`正在阅读：第 ${visiblePage} 页`)
    if (selection.trim()) lines.push(`选中：${selection.trim().slice(0, 300)}`)
    return lines.join('\n')
  }, [coachInfo, visiblePage, selection])

  const onAskCoachFloating = useCallback(() => {
    askCoach(buildLessonContext())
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
    if (!anchor || !root.contains(anchor)) {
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

  if (complete.data) {
    const result = complete.data
    return (
      <div className={s.page}>
        <div className={s.topBar}>
          <Link to="/courses" className={s.back}>
            <ArrowLeft size={14} aria-hidden />
            {tr('返回课程')}
          </Link>
        </div>
        <section className={`${s.card} ${s.doneCard}`} aria-label={tr('本课完成')}>
          <p className={s.quizCounter}>{trf('第 {0}/{1} 章', [chapterNumber, data.progress.total])}</p>
          <CheckCircle2 size={30} aria-hidden style={{ color: 'var(--mx-m4)' }} />
          <h1 className={s.doneTitle}>{tr('这一课学完了')}</h1>
          <p className={s.doneText}>
            {lesson?.summary || tr('你已经完成本章的学习，进度已更新。')}
          </p>
          <div className={s.doneActions}>
            <Button
              loading={savingNote}
              disabled={!lesson || noteSaved}
              onClick={() => void saveNote()}
            >
              {noteSaved ? tr('已存为笔记') : tr('存为笔记')}
            </Button>
            <Button
              variant="primary"
              onClick={() => askCoach(buildReviewContext(coachInfo))}
            >
              {tr('找教练复盘')}
            </Button>
            {result.next_chapter ? (
              <Button
                iconRight={<ArrowRight size={14} />}
                onClick={() => navigate(`/lesson/${goalId}/${result.next_chapter!.id}`)}
              >
                {trf('下一课 · {0}', [result.next_chapter.title])}
              </Button>
            ) : (
              <Link to="/courses">
                <Button>{tr('返回课程')}</Button>
              </Link>
            )}
          </div>
          <div className={s.doneActions} style={{ marginTop: '1rem' }}>
            <Button
              variant="editorial"
              loading={generateCards.isPending}
              disabled={generateCards.isPending}
              onClick={() => generateCards.mutate()}
            >
              {generateCards.isPending ? tr('生成中…') : tr('生成记忆卡')}
            </Button>
            <Link to="/today" style={{ color: 'var(--mx-text-2)', fontSize: 'var(--mx-type-caption)' }}>
              {tr('回到今天')}
            </Link>
          </div>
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
            <h2 className={s.cardTitle}>
              <BookOpen size={15} aria-hidden style={{ verticalAlign: '-2px', marginRight: '0.375rem' }} />
              {tr('本课原文')}
            </h2>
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
                      <p
                        id={`blk-${index}`}
                        className={headingText(block.text) ? `${s.paragraph} ${s.paragraphHeading}` : s.paragraph}
                      >
                        {block.text}
                      </p>
                    </Fragment>
                  )
                })}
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
                <button
                  type="button"
                  className={s.cardEntry}
                  disabled={generateCards.isPending}
                  onClick={() => generateCards.mutate()}
                >
                  {generateCards.isPending ? tr('生成中…') : tr('生成记忆卡')}
                </button>
              )}
            </div>
          )}
        </div>

        <aside className={s.side}>
          {lesson ? (
            <>
              <section className={s.card} aria-label={tr('本课目标')}>
                <h2 className={s.cardTitle}>{tr('本课目标')}</h2>
                <p className={s.cardMuted}>{lesson.objective}</p>
              </section>
              <section className={s.card} aria-label={tr('三个要点')}>
                <h2 className={s.cardTitle}>{tr('3 个要点')}</h2>
                <ul className={s.points}>
                  {lesson.key_points.map((point, index) => (
                    <li key={index}>{point}</li>
                  ))}
                </ul>
              </section>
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
              </div>
            </section>
          )}

          <SelfTest chapterId={chapter.id} latestAttemptId={data.latest_attempt_id ?? null} />

          {lesson && (
            <section className={s.card} aria-label={tr('完成本课')}>
              <div className={s.actionStack}>
                <Button
                  variant="primary"
                  loading={complete.isPending}
                  onClick={() => complete.mutate()}
                >
                  {complete.isPending ? tr('正在完成…') : tr('完成本课')}
                </Button>
                <Button
                  size="sm"
                  loading={generate.isPending}
                  onClick={() => generate.mutate(true)}
                >
                  {tr('重新生成本课讲解')}
                </Button>
              </div>
            </section>
          )}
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
        onAskCoach={(_term, text) => {
          const where = visiblePage != null
            ? `${coachInfo.materialTitle} ${coachInfo.chapterTitle} 第 ${visiblePage} 页`
            : `${coachInfo.materialTitle} ${coachInfo.chapterTitle}`
          askCoach(`关于这段内容：${text}\n（来源：${where}）`)
          setSelTarget(null)
        }}
        onDismiss={() => setSelTarget(null)}
        ariaLabel={tr('划词快捷操作')}
      />
    </div>
  )
}

function SelfTest({ chapterId, latestAttemptId }: {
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
  const previousScore = latest.data?.status === 'completed' ? latest.data.score : null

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
