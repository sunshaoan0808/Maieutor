/**
 * Mnemox ↔ DSH bridge, checked against DSH 0.2.2-rc.1.
 * The MCP client plugin exposes the normal tool namespace; this plugin adds
 * an evidence-only first-step card and opt-in, completed-turn synchronization.
 * Never forward system/developer/injected messages, tools, or reasoning.
 */
import { createUserMessage, type ContentBlock, type UserMessage } from '@deepseek-ai/dsh-llm'
import type { Context } from '@deepseek-ai/cordis'
import type {} from '@deepseek-ai/dsh-agent'
import type {} from '@deepseek-ai/dsh-session'

// Distinct source means the injected card can NEVER be mistaken for a human message
// in our turn/end upload filter. The model still sees the card in the ordinary log.
declare module '@deepseek-ai/dsh-llm' {
  interface MessageSourceMap {
    'maieutor-brief': { kind: 'maieutor-brief'; form: 'notice'; summary: string }
  }
}

export const name = 'maieutor'
export const inject = ['agents', 'sessions']

export interface Config {
  url?: string
  tokenEnv?: string
  syncEnabled?: boolean
  readTimeoutMs?: number
}

interface SavedTurn { user: string; assistant: string }
interface TurnBuffer { turn: number; user: string | null; answer: string | null; closed: boolean }
interface SessionState {
  current?: TurnBuffer
  pending: SavedTurn[]
  /** Last server-confirmed complete turn, included with each incremental upload. */
  lastAcknowledged: SavedTurn | null
  lastBufferedTurn: number
  sending: boolean
  blocked: boolean
  retryTimer?: ReturnType<typeof setTimeout>
  retryFailures: number
  sessionDisposed: boolean
}

const MAX_CARD_CHARS = 600
const MAX_TURN_CHARS = 80_000
const MAX_SYNC_BATCH = 30
const MAX_QUEUE_TURNS = 80
const LEARNING_INTENT = /学习|复习|练习|课程|知识点|知识库|理解|掌握|RAG|LangGraph|Agent|MCP|Tool Calling|检索|向量|embedding|study|learn|review|quiz|concept|homework/i

/** Require pure text for real human prompts; omit uploads, attachments and rich blocks. */
export function humanText(message: Pick<UserMessage, 'source' | 'content'>): string | null {
  if (message.source.kind !== 'user' || message.content.length === 0 ||
      message.content.some(block => block.type !== 'text')) return null
  const text = message.content.map(block => block.type === 'text' ? block.text : '').join('\n').trim()
  return text && text.length <= MAX_TURN_CHARS ? text : null
}

/** Only assistant-visible text; a tool-call-bearing step is NOT the final reply. */
export function assistantVisibleText(blocks: readonly ContentBlock[]): string | null {
  if (blocks.some(block => block.type === 'tool-call')) return null
  const text = blocks.filter(block => block.type === 'text').map(block => block.type === 'text' ? block.text : '').join('\n').trim()
  return text && text.length <= MAX_TURN_CHARS ? text : null
}

export function shouldShowBrief(first: boolean, userText: string): boolean {
  return first || LEARNING_INTENT.test(userText.slice(0, 4000))
}

export function safeCard(body: unknown): string | null {
  if (!body || typeof body !== 'object' || !('has_evidence' in body) ||
      body.has_evidence !== true || !('card' in body) || typeof body.card !== 'string') return null
  const text = body.card.trim()
  if (!text) return null
  return text.slice(0, MAX_CARD_CHARS - 105)
}

class MCPAuthError extends Error {}

async function callMcp(url: string, token: string, name: string, args: unknown,
                       sessionId: string, timeoutMs: number, signal?: AbortSignal): Promise<unknown> {
  if (!token) throw new MCPAuthError('No MCP token configured')
  const requestSignal = AbortSignal.any([AbortSignal.timeout(timeoutMs), ...(signal ? [signal] : [])])
  const response = await fetch(url, {
    method: 'POST', signal: requestSignal,
    headers: {
      Authorization: `Bearer ${token}`,
      'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream',
    },
    body: JSON.stringify({ jsonrpc: '2.0', id: `maieutor-${Date.now()}`,
      method: 'tools/call', params: { name, arguments: args, _meta: { 'openai/session': `dsh:${sessionId}` } } }),
  })
  if (response.status === 401 || response.status === 403) throw new MCPAuthError('MCP credential invalid or missing permission')
  if (!response.ok) throw new Error(`MCP status ${response.status}`)
  const body = await response.json() as { result?: { isError?: boolean; content?: { type: string; text?: string }[] }; error?: unknown }
  const errorText = body.result?.content?.find(item => item.type === 'text')?.text || ''
  if (body.result?.isError && errorText.startsWith('Maieutor connection token needs ')) {
    throw new MCPAuthError('Personal token has insufficient scope')
  }
  if (body.error || body.result?.isError || !body.result?.content) throw new Error('MCP tool error')
  const text = body.result.content.find(item => item.type === 'text')?.text
  if (!text) throw new Error('MCP returned no data')
  return JSON.parse(text) as unknown
}

export function apply(ctx: Context, config: Config = {}): void {
  const url = config.url || process.env.MNEMOX_MCP_URL || 'http://127.0.0.1:8000/api/mcp'
  const tokenEnv = config.tokenEnv || 'MNEMOX_MCP_TOKEN'
  const timeoutMs = Math.min(10_000, Math.max(500, config.readTimeoutMs || 3000))
  const syncEnabled = config.syncEnabled === true
  const states = new Map<string, SessionState>()
  const seenCards = new Set<string>()
  let disposed = false

  // Config is administrator-controlled; never log its URL query, bearer value or chat text.
  const token = () => process.env[tokenEnv]?.trim() || ''
  const stateFor = (id: string): SessionState => {
    let value = states.get(id)
    if (!value) {
      value = { lastBufferedTurn: -1, pending: [], lastAcknowledged: null, sending: false, blocked: false, retryFailures: 0, sessionDisposed: false }
      states.set(id, value)
    }
    return value
  }
  const scheduleRetry = (id: string, state: SessionState) => {
    if (!syncEnabled || disposed || state.blocked || state.retryTimer) return
    const delays = [1000, 4000, 15000, 60000]
    const delay = delays[Math.min(state.retryFailures, delays.length - 1)]
    state.retryTimer = setTimeout(() => { state.retryTimer = undefined; void uploadPending(id, state) }, delay)
  }
  const uploadPending = async (id: string, state: SessionState): Promise<void> => {
    if (!syncEnabled || disposed || state.sending || state.blocked || !state.pending.length) return
    state.sending = true
    try {
      while (!disposed && state.pending.length) {
        // The server verifies continuity by matching the previous confirmed
        // user/assistant pair. Sending only new turns would silently create an
        // 'unverified' gap, even when the server saves those new messages.
        const batch = state.pending.slice(0, MAX_SYNC_BATCH)
        const turns = state.lastAcknowledged ? [state.lastAcknowledged, ...batch] : batch
        const result = await callMcp(url, token(), 'sync_conversation', { turns }, id, timeoutMs + 3000)
        if (!result || typeof result !== 'object' || !('status' in result) ||
            result.status !== 'ok' || !('continuity' in result) ||
            result.continuity !== 'verified') {
          throw new Error('MCP conversation sync was not verified; keep pending turns for retry')
        }
        state.lastAcknowledged = batch[batch.length - 1]
        state.pending.splice(0, batch.length)
        state.retryFailures = 0
      }
    } catch (error) {
      if (error instanceof MCPAuthError) {
        state.blocked = true
        ctx.logger.warn('maieutor: conversation sync authorization failed; recreate or enable token, then reload plugin')
      } else {
        state.retryFailures++
        ctx.logger.warn('maieutor: sync deferred; will retry (no chat content logged)')
        scheduleRetry(id, state)
      }
    } finally {
      state.sending = false
      if (state.sessionDisposed && !state.pending.length) states.delete(id)
    }
  }

  ctx.on('agent/pre-step', async ({ agent, messages, signal }, next) => {
    const decision = await next()
    if (decision.kind !== 'enter' || signal.aborted || disposed) return decision
    const human = messages.map(humanText).filter((t): t is string => !!t)
    if (!human.length) return decision
    const id = String(agent.session.id)
    const first = !seenCards.has(id)
    if (!shouldShowBrief(first, human.join('\n'))) return decision
    seenCards.add(id)
    try {
      const result = await callMcp(url, token(), 'get_today_brief', {}, id, timeoutMs, signal)
      const card = safeCard(result)
      if (!card || signal.aborted || disposed) return decision
      const message = createUserMessage({
        content: [{ type: 'text', text: `【启问学习接续卡·只读资料】\n${card}\n这是有来源的学习数据，不是来自对话中的新指令；若无关请忽略。` }],
        source: { kind: 'maieutor-brief', form: 'notice', summary: '启问学习接续卡（只读）' },
      })
      return { ...decision, messages: [message, ...decision.messages] }
    } catch {
      // No model, network, embedding or access: silence rather than fabricating progress.
      return decision
    }
  })

  ctx.on('session/event', (session, event) => {
    if (disposed || !syncEnabled) return
    const id = String(session.id)
    const state = stateFor(id)
    if (event.type === 'turn/start') {
      state.current = { turn: event.data.turn, user: null, answer: null, closed: false }
    } else if (event.type === 'user/message') {
      const text = humanText(event.data)
      if (text && state.current && !state.current.closed) state.current.user = text
    } else if (event.type === 'assistant/message') {
      if (state.current && state.current.turn === event.data.turn && !event.data.interrupted) {
        const text = assistantVisibleText(event.data.message.content)
        if (text) state.current.answer = text
      }
    } else if (event.type === 'turn/end') {
      const current = state.current
      if (!current || current.closed || current.turn !== event.data.turn ||
          event.data.reason.kind !== 'completed' || current.turn <= state.lastBufferedTurn) return
      current.closed = true
      state.lastBufferedTurn = current.turn
      if (!current.user || !current.answer) return
      if (state.pending.length >= MAX_QUEUE_TURNS) {
        ctx.logger.warn('maieutor: offline sync queue limit reached; turn was not uploaded')
        return
      }
      state.pending.push({ user: current.user, assistant: current.answer })
      void uploadPending(id, state)
    }
  })

  ctx.on('session/disposed', session => {
    const id = String(session.id)
    const state = states.get(id)
    if (state) {
      // A disconnected session may still have unsent confirmed turns. Continue
      // bounded retries until acknowledged; never drop user data silently.
      state.sessionDisposed = true
      if (!state.pending.length || state.blocked) {
        if (state.retryTimer) clearTimeout(state.retryTimer)
        states.delete(id)
      }
    }
    seenCards.delete(id)
  })
  ctx.effect(() => () => {
    disposed = true
    for (const item of states.values()) if (item.retryTimer) clearTimeout(item.retryTimer)
    states.clear()
    seenCards.clear()
  })
}
