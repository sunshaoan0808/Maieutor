import { apiFetch, scopedApiFetch } from '../../services/apiClient'
import { captureApiSession, invalidateApiSession } from '../../services/sessionScope'
import { localeTag } from '../../i18n'
import { tr } from '../../i18n'

/** 后端返回的教练会话状态类型。 */
export type LessonTutorStatus = 'idle' | 'awaiting_answer' | 'completed'

/** 单条对话轮次。 */
export interface LessonTutorTurn {
  id: number
  role: 'assistant' | 'user'
  kind: 'explain' | 'question' | 'answer' | 'feedback' | 'hint' | 'deep_explain'
  content: string
  verdict: 'pass' | 'partial' | 'fail' | null
  step: number
  created_at: string
}

/** GET /api/lessons/chapters/{chapterId}/tutor 响应。 */
export interface LessonTutorState {
  chapter_id: number
  status: LessonTutorStatus
  step: number
  total_steps: number
  question: string | null
  turns: LessonTutorTurn[]
  today_tokens: number
}

/** POST body：start / answer / hint / explain（展开讲解）。 */
export interface LessonTutorActionIn {
  action: 'start' | 'answer' | 'hint' | 'explain'
  answer?: string
}

/** SSE 阶段事件。 */
export interface LessonTutorStageEvent {
  event: 'stage'
  stage: 'thinking'
}

/** SSE 结果事件。 */
export interface LessonTutorResultEvent {
  event: 'result'
  state: LessonTutorState
}

/** SSE 错误事件。 */
export interface LessonTutorErrorEvent {
  event: 'error'
  message: string
}

export type LessonTutorSseEvent = LessonTutorStageEvent | LessonTutorResultEvent | LessonTutorErrorEvent

/** 解析 SSE data 行。 */
function parseSseBlock(block: string): LessonTutorSseEvent | null {
  const data = block
    .split(/\r?\n/)
    .filter(line => line.startsWith('data:'))
    .map(line => line.slice(5).trimStart())
    .join('\n')
    .trim()
  if (!data) return null
  let payload: Record<string, unknown>
  try {
    payload = JSON.parse(data) as Record<string, unknown>
  } catch {
    return null
  }
  const event = payload.event
  if (event === 'stage') {
    return { event: 'stage', stage: 'thinking' }
  }
  if (event === 'result') {
    const state = payload.state as LessonTutorState | undefined
    if (!state) return null
    return { event: 'result', state }
  }
  if (event === 'error') {
    const message = typeof payload.message === 'string' ? payload.message : tr('教练暂时没接上，请稍后再试')
    return { event: 'error', message }
  }
  return null
}

/**
 * 拉取当前章节的教练状态（GET）。
 */
export async function getLessonTutor(chapterId: number): Promise<LessonTutorState> {
  return await apiFetch<LessonTutorState>(`/api/lessons/chapters/${chapterId}/tutor`)
}

/**
 * 发起一次教练动作（POST SSE）：start / answer / hint。
 * 通过 handlers 回调 stage / result / error。
 */
export interface AskLessonTutorHandlers {
  onStage?: (stage: 'thinking') => void
  onResult?: (state: LessonTutorState) => void
  onError?: (message: string) => void
}

export async function postLessonTutorAction(
  chapterId: number,
  body: LessonTutorActionIn,
  handlers: AskLessonTutorHandlers = {},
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
    response = await fetch(`/api/lessons/chapters/${chapterId}/tutor`, {
      method: 'POST',
      credentials: 'same-origin',
      headers,
      body: JSON.stringify(body),
      signal: mergedSignal,
      redirect: 'follow',
    })
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') throw error
    throw new Error(tr('暂时连不上服务器，请稍后重试'))
  }
  session.assertActive()

  if (!response.ok) {
    const text = await response.text().catch(() => '')
    let message = ''
    if (text) {
      try {
        const parsed = JSON.parse(text) as Record<string, unknown>
        const detail = parsed.detail ?? parsed.message ?? parsed.error
        if (typeof detail === 'string') message = detail
        else if (detail && typeof detail === 'object' && typeof (detail as { message?: unknown }).message === 'string') {
          message = (detail as { message: string }).message
        }
      } catch {
        if (!/^\s*</.test(text)) message = text.slice(0, 200)
      }
    }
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
    const event = parseSseBlock(data)
    if (!event) return false
    if (event.event === 'stage') {
      handlers.onStage?.(event.stage)
      return false
    }
    if (event.event === 'result') {
      handlers.onResult?.(event.state)
      return true
    }
    if (event.event === 'error') {
      handlers.onError?.(event.message)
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
      const blocks = buffer.split(/\r?\n\r?\n/)
      buffer = blocks.pop() ?? ''
      for (const block of blocks) {
        if (processData(block)) {
          settled = true
          break
        }
      }
      if (settled) break
      if (done) {
        if (buffer) {
          if (processData(buffer)) settled = true
          buffer = ''
        }
        break
      }
    }
  } catch (error) {
    await reader.cancel().catch(() => undefined)
    if (error instanceof Error && error.name === 'AbortError') throw error
    throw new Error(tr('连接在回复完成前中断，请再试一次'))
  }

  await reader.cancel().catch(() => undefined)
  if (!settled) {
    throw new Error(tr('连接在回复完成前中断，请再试一次'))
  }
}

/** 便捷：带 session scope 的 GET（用于测试或需要固定 session 的场景）。 */
export function getScopedLessonTutor(): (chapterId: number) => Promise<LessonTutorState> {
  const fetch = scopedApiFetch()
  return (chapterId: number) => fetch<LessonTutorState>(`/api/lessons/chapters/${chapterId}/tutor`)
}

/** 便捷：带 session scope 的 POST SSE。 */
export function postScopedLessonTutorAction(): (
  chapterId: number,
  body: LessonTutorActionIn,
  handlers: AskLessonTutorHandlers,
  signal?: AbortSignal,
) => Promise<void> {
  return postLessonTutorAction
}