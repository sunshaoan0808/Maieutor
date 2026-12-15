import { localeTag, tr } from '../../i18n'
import { apiFetch } from '../../services/apiClient'
import { captureApiSession, invalidateApiSession } from '../../services/sessionScope'

/** 一条下课后群聊消息；action 是舞台动作描写，按斜体渲染。 */
export interface GroupChatLine {
  speaker: string
  text: string
  kind?: 'speech' | 'action'
}

/** GET /api/lessons/chapters/{chapterId}/groupchat 的响应（旧版只读群聊）。 */
export interface ChapterGroupChat {
  chapter_id: number
  title: string
  ready: boolean
  lines: GroupChatLine[]
  generated_at: string | null
}

/** 讨论课回复下挂的参考出处。book 指向用户资料页，web 指向外链。 */
export interface DiscussionCitation {
  kind: 'book' | 'web'
  title: string
  quote?: string | null
  material_id?: number | null
  page_no?: number | null
  url?: string | null
}

/** 一轮「提问 + 同伴回复」。 */
export interface DiscussionTurn {
  id: number
  question: string
  lines: GroupChatLine[]
  citations: DiscussionCitation[]
  tokens_used: number
  created_at?: string | null
}

/** GET /api/lessons/chapters/{chapterId}/discussion 的响应。 */
export interface ChapterDiscussion {
  chapter_id: number
  title: string
  ready: boolean
  lines: GroupChatLine[]
  turns: DiscussionTurn[]
  today_tokens: number
  today: string
  generated_at?: string | null
}

export type DiscussionStage = 'reading_books' | 'searching_web'

export interface AskDiscussionHandlers {
  onStage?: (stage: DiscussionStage) => void
  onResult?: (payload: { turn: DiscussionTurn; today_tokens: number }) => void
  onError?: (message: string) => void
}

const SSE_FRAME_SEPARATOR = /\r?\n\r?\n/

function isAbortError(error: unknown): boolean {
  return Boolean(
    error &&
      typeof error === 'object' &&
      'name' in error &&
      (error as { name?: unknown }).name === 'AbortError',
  )
}

function parseSseBlock(block: string): string | null {
  const data = block
    .split(/\r?\n/)
    .filter(line => line.startsWith('data:'))
    .map(line => line.slice(5).trimStart())
    .join('\n')
    .trim()
  return data || null
}

function toDiscussionTurn(raw: unknown, fallbackQuestion: string): DiscussionTurn | null {
  if (!raw || typeof raw !== 'object') return null
  const value = raw as Record<string, unknown>
  const id = Number(value.id)
  if (!Number.isFinite(id) || id <= 0) return null
  const lines = Array.isArray(value.lines) ? (value.lines as GroupChatLine[]) : []
  const citations = Array.isArray(value.citations) ? (value.citations as DiscussionCitation[]) : []
  const tokensUsed = Number(value.tokens_used)
  return {
    id,
    question:
      typeof value.question === 'string' && value.question.trim()
        ? value.question
        : fallbackQuestion,
    lines,
    citations,
    tokens_used: Number.isFinite(tokensUsed) ? tokensUsed : 0,
    created_at: typeof value.created_at === 'string' ? value.created_at : null,
  }
}

async function readErrorMessage(response: Response): Promise<string> {
  const text = await response.text().catch(() => '')
  if (!text) return ''
  try {
    const parsed = JSON.parse(text) as Record<string, unknown>
    const detail = parsed.detail ?? parsed.message ?? parsed.error
    if (typeof detail === 'string') return detail
    if (Array.isArray(detail)) {
      const first = detail[0]
      if (first && typeof first === 'object' && typeof (first as { msg?: unknown }).msg === 'string') {
        return (first as { msg: string }).msg
      }
      return ''
    }
    if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
      return (detail as { message: string }).message
    }
  } catch {
    if (!/^\s*</.test(text)) return text.slice(0, 200)
  }
  return ''
}

/**
 * 只读拉取某一章的「下课后群聊」。
 * 没有生成过时后端返回 ready=false + 空 lines（不触发生成），前端据此显示空态。
 */
export async function getChapterGroupChat(chapterId: number): Promise<ChapterGroupChat> {
  return await apiFetch<ChapterGroupChat>(`/api/lessons/chapters/${chapterId}/groupchat`)
}

/**
 * 拉取某一章的讨论课数据：原有闲聊 lines + 历史 turns + 今日算力。
 */
export async function getChapterDiscussion(chapterId: number): Promise<ChapterDiscussion> {
  return await apiFetch<ChapterDiscussion>(`/api/lessons/chapters/${chapterId}/discussion`)
}

/**
 * 发起一次提问，按 SSE 帧回调阶段/结果/错误。
 * 非 2xx、流中断、帧格式异常会抛错，由页面提示并允许重试。
 */
export async function askDiscussion(
  chapterId: number,
  question: string,
  handlers: AskDiscussionHandlers = {},
  signal?: AbortSignal,
): Promise<void> {
  const session = captureApiSession()
  session.assertActive()

  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
    'Accept-Language': localeTag(),
    'X-Mnemox-Locale': localeTag(),
    'X-Mnemox-Time-Zone': Intl.DateTimeFormat().resolvedOptions().timeZone,
  }
  if (session.userId !== null) headers['X-Mnemox-User-Id'] = String(session.userId)

  const signals: AbortSignal[] = [session.signal]
  if (signal) signals.push(signal)
  const mergedSignal = signals.length === 1 ? signals[0] : AbortSignal.any(signals)

  let response: Response
  try {
    response = await fetch(`/api/lessons/chapters/${chapterId}/discussion`, {
      method: 'POST',
      credentials: 'same-origin',
      headers,
      body: JSON.stringify({ question }),
      signal: mergedSignal,
      redirect: 'follow',
    })
  } catch (error) {
    if (isAbortError(error)) throw error
    throw new Error(tr('暂时连不上服务器，请稍后重试'))
  }
  session.assertActive()

  if (!response.ok) {
    const message = await readErrorMessage(response)
    session.assertActive()
    if (response.status === 401 && session.userId !== null) invalidateApiSession()
    throw new Error(message || `${tr('请求失败')}（${response.status}）`)
  }
  if (!response.body) {
    throw new Error(tr('当前浏览器不支持流式回复，请换一个浏览器再试。'))
  }

  let settled = false

  const processData = (data: string): boolean => {
    if (data === '[DONE]') return false
    let payload: Record<string, unknown>
    try {
      payload = JSON.parse(data) as Record<string, unknown>
    } catch {
      throw new SyntaxError(tr('回复内容格式异常，请再试一次'))
    }
    const event = payload.event
    if (event === 'stage') {
      const stage: DiscussionStage = payload.stage === 'searching_web' ? 'searching_web' : 'reading_books'
      handlers.onStage?.(stage)
      return false
    }
    if (event === 'result') {
      const turn = toDiscussionTurn(payload.turn, question)
      if (!turn) throw new SyntaxError(tr('回复内容格式异常，请再试一次'))
      const todayTokens = Number(payload.today_tokens)
      handlers.onResult?.({
        turn,
        today_tokens: Number.isFinite(todayTokens) ? todayTokens : 0,
      })
      return true
    }
    if (event === 'error') {
      const message =
        typeof payload.message === 'string' && payload.message.trim()
          ? payload.message.trim()
          : tr('同伴们没能答上来，请再试一次')
      handlers.onError?.(message)
      return true
    }
    return false
  }

  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''

  try {
    while (true) {
      const { done, value } = await reader.read()
      session.assertActive()
      buffer += decoder.decode(value || new Uint8Array(), { stream: !done })
      const blocks = buffer.split(SSE_FRAME_SEPARATOR)
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        const data = parseSseBlock(block)
        if (!data) continue
        if (processData(data)) {
          settled = true
          break
        }
      }
      if (settled) break
      if (done) {
        if (buffer) {
          const data = parseSseBlock(buffer)
          buffer = ''
          if (data && processData(data)) settled = true
        }
        break
      }
    }
  } catch (error) {
    await reader.cancel().catch(() => undefined)
    if (isAbortError(error)) throw error
    if (error instanceof SyntaxError) throw new Error(error.message)
    throw new Error(tr('连接在回复完成前中断，请再试一次'))
  }

  await reader.cancel().catch(() => undefined)
  if (!settled) {
    throw new Error(tr('连接在回复完成前中断，请再试一次'))
  }
}
