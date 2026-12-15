import {
  useEffect,
  useRef,
  useState,
  type FormEvent,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { tr, trf } from '../../i18n'
import { parseServerTime } from '../../lib/dates'
import { getApiErrorMessage } from '../../services/apiClient'
import {
  askDiscussion,
  getChapterDiscussion,
  type DiscussionCitation,
  type DiscussionStage,
  type DiscussionTurn,
  type GroupChatLine,
} from './groupChatApi'
import s from './GroupChatPage.module.css'

/** 每 150ms 浮现一条，但无论如何 2.5s 内全部出现。 */
const REVEAL_STEP_MS = 150
const REVEAL_CEILING_MS = 2500

/** 问题长度上限；剩余 71 字（即 429 字）起提示。 */
const MAX_QUESTION_LENGTH = 500
const QUESTION_HINT_AT = MAX_QUESTION_LENGTH - 71

const AVATAR_TONES = 6

/** 读 URL query `?chapter=` 作为 props 失效时的兜底（不依赖 Router 上下文）。 */
function resolveChapterId(chapterId: number): number {
  if (Number.isFinite(chapterId) && chapterId > 0) return chapterId
  try {
    const raw = new URLSearchParams(window.location.search).get('chapter')
    const parsed = raw ? Number(raw) : NaN
    if (Number.isFinite(parsed) && parsed > 0) return parsed
  } catch {
    // ignore malformed URL
  }
  return chapterId
}

function prefersReducedMotion(): boolean {
  try {
    return (
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    )
  } catch {
    return false
  }
}

/** 时间只显示 HH:MM；取不到或非法就返回 null（不显示）。 */
function formatTime(value: string | null | undefined): string | null {
  const date = parseServerTime(value)
  if (!date) return null
  const hours = String(date.getHours()).padStart(2, '0')
  const minutes = String(date.getMinutes()).padStart(2, '0')
  return `${hours}:${minutes}`
}

/** 「今日算力」的千分位；0 也显示。 */
function formatTokens(value: number | null | undefined): string {
  const safe = Number.isFinite(value) ? Math.max(0, Math.trunc(value as number)) : 0
  return String(safe).replace(/\B(?=(\d{3})+(?!\d))/g, ',')
}

function avatarTone(speaker: string): number {
  let hash = 0
  for (const char of speaker) {
    hash = (hash * 31 + (char.codePointAt(0) ?? 0)) >>> 0
  }
  return hash % AVATAR_TONES
}

function avatarInitial(name: string): string {
  const first = Array.from(name.trim())[0]
  return first ? first.toUpperCase() : '·'
}

function materialUrl(citation: DiscussionCitation): string | null {
  const materialId = Number(citation.material_id)
  if (!Number.isFinite(materialId) || materialId <= 0) return null
  const pageNo = Number(citation.page_no)
  return Number.isFinite(pageNo) && pageNo > 0
    ? `/materials?page=${pageNo}&id=${materialId}`
    : `/materials?id=${materialId}`
}

function MessageRow({ line }: { line: GroupChatLine }) {
  const speaker = line.speaker.trim() || tr('同伴')
  const action = line.kind === 'action'
  return (
    <li className={s.message}>
      <span className={s.avatar} data-tone={avatarTone(speaker)} aria-hidden="true">
        {avatarInitial(speaker)}
      </span>
      <div className={s.body}>
        <span className={s.name}>{speaker}</span>
        <p className={s.bubble}>
          {action ? (
            <span className={s.action} data-kind="action">
              {line.text}
            </span>
          ) : (
            line.text
          )}
        </p>
      </div>
    </li>
  )
}

function CitationChips({
  citations,
  onOpenBook,
}: {
  citations: DiscussionCitation[]
  onOpenBook: (url: string) => void
}) {
  if (!citations.length) return null
  return (
    <div className={s.citations}>
      {citations.map((citation, index) => {
        if (citation.kind === 'web') {
          if (!citation.url) return null
          return (
            <a
              key={`web-${index}`}
              className={s.citationWeb}
              href={citation.url}
              target="_blank"
              rel="noreferrer"
              title={citation.quote ?? undefined}
            >
              {citation.title}
            </a>
          )
        }
        const label = trf('参考：《{0}》', [citation.title])
        const url = materialUrl(citation)
        if (!url) {
          return (
            <span key={`book-${index}`} className={s.citationBook} title={citation.quote ?? undefined}>
              {label}
            </span>
          )
        }
        return (
          <button
            key={`book-${index}`}
            type="button"
            className={s.citationBook}
            title={citation.quote ?? undefined}
            onClick={() => onOpenBook(url)}
          >
            {label}
          </button>
        )
      })}
    </div>
  )
}

interface Props {
  chapterId: number
}

/**
 * 下课后讨论课页：原有 group_lines 逐条浮现 + 历史提问 turns，
 * 底部可向同伴提问（SSE 阶段反馈、500 字上限、失败可重试）。
 */
export function GroupChatPage({ chapterId }: Props) {
  const navigate = useNavigate()
  const resolvedChapterId = resolveChapterId(chapterId)
  const hasChapter = Number.isFinite(resolvedChapterId) && resolvedChapterId > 0

  const query = useQuery({
    queryKey: ['recess-discussion', resolvedChapterId],
    queryFn: () => getChapterDiscussion(resolvedChapterId),
    enabled: hasChapter,
    staleTime: 60_000,
  })

  const data = hasChapter ? query.data : undefined
  const lines = data?.lines ?? []
  const serverTurns = data?.turns ?? []

  const [localTurns, setLocalTurns] = useState<DiscussionTurn[]>([])
  const [liveTokens, setLiveTokens] = useState<number | null>(null)
  const [draft, setDraft] = useState('')
  const [pending, setPending] = useState(false)
  const [stage, setStage] = useState<DiscussionStage | null>(null)
  const [pendingQuestion, setPendingQuestion] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [lastQuestion, setLastQuestion] = useState('')

  /** 服务端刚返回的 turn 重播浮现；visible 是当前展示条数。 */
  const [replay, setReplay] = useState<{
    id: number
    nonce: number
    visible: number
    total: number
  } | null>(null)
  const replayNonce = useRef(0)
  const pendingRef = useRef(false)

  const turns = [
    ...serverTurns,
    ...localTurns.filter(turn => !serverTurns.some(serverTurn => serverTurn.id === turn.id)),
  ]
  const hasContent = lines.length > 0 || turns.length > 0
  const loading = hasChapter && query.isPending
  const failed = hasChapter && query.isError
  const empty = !loading && !failed && !hasContent && !pending && !pendingQuestion
  const time = formatTime(data?.generated_at)
  const todayTokens = liveTokens ?? data?.today_tokens ?? 0

  const [visible, setVisible] = useState(0)

  // 换章时清空提问相关的本地状态，避免串到另一章。
  useEffect(() => {
    setLocalTurns([])
    setLiveTokens(null)
    setDraft('')
    setPendingQuestion(null)
    setError(null)
    setStage(null)
    setReplay(null)
    setLastQuestion('')
  }, [resolvedChapterId])

  // data 变化（换章/重新生成）时重播浮现；同一份数据不重复动画。
  const linesKey = `${resolvedChapterId}|${data?.generated_at ?? ''}|${data?.ready ? 1 : 0}|${lines.length}`

  useEffect(() => {
    if (!lines.length) {
      setVisible(0)
      return
    }
    if (prefersReducedMotion()) {
      setVisible(lines.length)
      return
    }
    setVisible(1)
    if (lines.length <= 1) return
    // 保证 (n - 1) * step <= 2500ms；条数特别多时最多按 16ms 一条走，再由兜底 timeout 全显。
    const step = Math.max(
      16,
      Math.min(REVEAL_STEP_MS, Math.floor(REVEAL_CEILING_MS / (lines.length - 1))),
    )
    const timer = window.setInterval(() => {
      setVisible(count => Math.min(lines.length, count + 1))
    }, step)
    const finish = window.setTimeout(() => setVisible(lines.length), REVEAL_CEILING_MS)
    return () => {
      window.clearInterval(timer)
      window.clearTimeout(finish)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- lines.length 已编码在 linesKey 里
  }, [linesKey])

  // 新 turn 回来后按同样的节奏重播，兜底 2.5s 全显。
  useEffect(() => {
    if (!replay) return
    if (replay.visible >= replay.total) return
    if (prefersReducedMotion()) {
      setReplay(current => (current ? { ...current, visible: current.total } : current))
      return
    }
    const remaining = replay.total - 1
    const step = Math.max(
      16,
      Math.min(REVEAL_STEP_MS, Math.floor(REVEAL_CEILING_MS / Math.max(1, remaining))),
    )
    const timer = window.setInterval(() => {
      setReplay(current =>
        current && current.id === replay.id
          ? { ...current, visible: Math.min(current.total, current.visible + 1) }
          : current,
      )
    }, step)
    const finish = window.setTimeout(() => {
      setReplay(current =>
        current && current.id === replay.id ? { ...current, visible: current.total } : current,
      )
    }, REVEAL_CEILING_MS)
    return () => {
      window.clearInterval(timer)
      window.clearTimeout(finish)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps -- 只在开始重播时建定时器，visible 只由定时器推进
  }, [replay?.id, replay?.nonce])

  const revealing = lines.length > 0 && visible < lines.length
  const replaying = replay !== null && replay.visible < replay.total
  const showStatus = (loading || revealing || replaying) && !pending

  async function send(rawQuestion?: string) {
    const question = (rawQuestion ?? draft).trim().slice(0, MAX_QUESTION_LENGTH)
    if (!question || pendingRef.current || !hasChapter) return

    pendingRef.current = true
    setPending(true)
    setError(null)
    setStage('reading_books')
    setLastQuestion(question)
    setPendingQuestion(question)
    setDraft('')

    try {
      await askDiscussion(resolvedChapterId, question, {
        onStage: nextStage => setStage(nextStage),
        onResult: ({ turn, today_tokens }) => {
          setPendingQuestion(null)
          setLiveTokens(today_tokens)
          setStage(null)
          setLocalTurns(previous => [
            ...previous.filter(item => item.id !== turn.id),
            turn,
          ])
          replayNonce.current += 1
          setReplay({
            id: turn.id,
            nonce: replayNonce.current,
            visible: prefersReducedMotion() ? turn.lines.length : Math.min(1, turn.lines.length),
            total: turn.lines.length,
          })
        },
        onError: message => {
          setPendingQuestion(null)
          setError(message)
          setDraft(question)
        },
      })
    } catch (caught) {
      const aborted =
        caught instanceof DOMException
          ? caught.name === 'AbortError'
          : caught instanceof Error && caught.name === 'AbortError'
      if (!aborted) {
        setPendingQuestion(null)
        setError(getApiErrorMessage(caught, tr('同伴们没能答上来，请再试一次')))
        setDraft(question)
      }
    } finally {
      pendingRef.current = false
      setPending(false)
      setStage(null)
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement> | ReactKeyboardEvent<HTMLTextAreaElement> | null) {
    event?.preventDefault()
    void send()
  }

  const stageLabel = stage === 'searching_web' ? tr('伙伴们在上网查…') : tr('伙伴们在翻书…')
  const remainingChars = MAX_QUESTION_LENGTH - draft.length
  const showCounter = draft.length >= QUESTION_HINT_AT
  const canSend = hasChapter && !pending && draft.trim().length > 0

  return (
    <div className={s.page}>
      <header className={s.topbar}>
        <h1 className={s.title}>{tr('群聊')}</h1>
        <div className={s.topMeta}>
          <span className={s.tokens} data-testid="today-tokens">
            {`${tr('今日算力')} ${formatTokens(todayTokens)}`}
          </span>
          {time && (
            <time className={s.time} dateTime={data?.generated_at ?? undefined}>
              {time}
            </time>
          )}
        </div>
      </header>

      <div className={s.stream} aria-busy={loading || revealing || replaying || pending || undefined}>
        {showStatus && (
          <p className={s.status} role="status" aria-live="polite">
            {tr('同伴们正在回话…')}
          </p>
        )}

        {empty && (
          <div className={s.emptyWrap}>
            <p className={s.empty}>{tr('这里很安静。同伴们下课后才会来。')}</p>
          </div>
        )}

        {failed && (
          <div className={s.emptyWrap}>
            <p className={s.empty}>
              {getApiErrorMessage(query.error, tr('没能读到群聊，请稍后再试。'))}
            </p>
            <button type="button" className={s.retry} onClick={() => void query.refetch()}>
              {tr('再试一次')}
            </button>
          </div>
        )}

        <div className={s.timeline}>
          {lines.length > 0 && (
            <ol className={s.messages} aria-readonly="true" aria-label={tr('同伴下课后')}>
              {lines.slice(0, visible).map((line, index) => (
                <MessageRow key={`${line.speaker}-${index}`} line={line} />
              ))}
            </ol>
          )}

          {turns.map(turn => {
            const shown =
              replay && replay.id === turn.id
                ? turn.lines.slice(0, Math.min(replay.visible, turn.lines.length))
                : turn.lines
            return (
              <section className={s.turn} key={turn.id} data-turn-id={turn.id}>
                <div className={s.questionRow}>
                  <p className={s.question} data-question="true">
                    {turn.question}
                  </p>
                </div>
                {shown.length > 0 && (
                  <ol className={s.messages} aria-label={tr('同伴的回答')}>
                    {shown.map((line, index) => (
                      <MessageRow key={`${turn.id}-${line.speaker}-${index}`} line={line} />
                    ))}
                  </ol>
                )}
                <CitationChips citations={turn.citations} onOpenBook={url => navigate(url)} />
              </section>
            )
          })}

          {pendingQuestion && (
            <div className={s.pendingBlock}>
              <div className={s.questionRow}>
                <p className={s.question} data-question="true" data-pending-question="true">
                  {pendingQuestion}
                </p>
              </div>
              {pending && (
                <p className={s.stage} role="status" aria-live="polite" data-stage={stage ?? 'reading_books'}>
                  {stageLabel}
                </p>
              )}
            </div>
          )}
        </div>
      </div>

      <form
        className={s.composer}
        aria-busy={pending || undefined}
        onSubmit={event => handleSubmit(event)}
      >
        {error && (
          <div className={s.errorRow} role="alert">
            <span className={s.errorText}>{error}</span>
            <button
              type="button"
              className={s.retry}
              onClick={() => void send(lastQuestion)}
            >
              {tr('再试一次')}
            </button>
          </div>
        )}

        <div className={s.inputRow}>
          <textarea
            className={s.input}
            value={draft}
            rows={2}
            maxLength={MAX_QUESTION_LENGTH}
            placeholder={tr('问同伴一个问题…')}
            aria-label={tr('问同伴一个问题')}
            disabled={pending || !hasChapter}
            onChange={event => {
              const next = event.target.value
              setDraft(next.length > MAX_QUESTION_LENGTH ? next.slice(0, MAX_QUESTION_LENGTH) : next)
            }}
            onKeyDown={event => {
              if (event.key !== 'Enter' || event.shiftKey) return
              if (event.nativeEvent.isComposing) return
              handleSubmit(event)
            }}
          />
          <button type="submit" className={s.send} disabled={!canSend} aria-label={tr('发送')}>
            {tr('发送')}
          </button>
        </div>

        <div className={s.metaRow}>
          {showCounter && (
            <span className={s.counter} data-testid="question-counter" aria-live="polite">
              {remainingChars > 0
                ? trf('还可输入 {0} 字', [remainingChars])
                : tr('已达 500 字上限')}
            </span>
          )}
        </div>
      </form>
    </div>
  )
}

export default GroupChatPage
