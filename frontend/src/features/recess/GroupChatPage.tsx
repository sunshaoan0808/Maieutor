import { useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { tr } from '../../i18n'
import { parseServerTime } from '../../lib/dates'
import { getApiErrorMessage } from '../../services/apiClient'
import { getChapterGroupChat, type GroupChatLine } from './groupChatApi'
import s from './GroupChatPage.module.css'

/** 每 150ms 浮现一条，但无论如何 2.5s 内全部出现。 */
const REVEAL_STEP_MS = 150
const REVEAL_CEILING_MS = 2500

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

interface Props {
  chapterId: number
}

/**
 * 独立「下课后群聊」页。只读：没有输入框、没有回复入口，
 * 只是把结课回顾里那几条同伴闲聊按时间线放出来。
 */
export function GroupChatPage({ chapterId }: Props) {
  const resolvedChapterId = resolveChapterId(chapterId)
  const hasChapter = Number.isFinite(resolvedChapterId) && resolvedChapterId > 0

  const query = useQuery({
    queryKey: ['recess-groupchat', resolvedChapterId],
    queryFn: () => getChapterGroupChat(resolvedChapterId),
    enabled: hasChapter,
    staleTime: 60_000,
  })

  const data = hasChapter ? query.data : undefined
  const lines = data?.ready ? data.lines ?? [] : []
  const hasLines = lines.length > 0
  const loading = hasChapter && query.isPending
  const failed = hasChapter && query.isError
  const empty = !loading && !failed && !hasLines
  const time = formatTime(data?.generated_at)

  const [visible, setVisible] = useState(0)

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

  const revealing = hasLines && visible < lines.length
  const showStatus = loading || revealing

  return (
    <div className={s.page}>
      <header className={s.topbar}>
        <h1 className={s.title}>{tr('群聊')}</h1>
        {time && (
          <time className={s.time} dateTime={data?.generated_at ?? undefined}>
            {time}
          </time>
        )}
      </header>

      <div className={s.stream} aria-busy={loading || revealing || undefined}>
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

        {hasLines && (
          <ol className={s.messages} aria-readonly="true" aria-label={tr('同伴下课后')}>
            {lines.slice(0, visible).map((line, index) => (
              <MessageRow key={`${line.speaker}-${index}`} line={line} />
            ))}
          </ol>
        )}
      </div>
    </div>
  )
}

export default GroupChatPage
