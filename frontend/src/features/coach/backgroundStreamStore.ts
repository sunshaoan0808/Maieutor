import type {
  AgentExecutionEvent,
  ChatActionDraft,
  ChatMessage,
  ChatStreamErrorMeta,
  ConsultedSources,
  DetectedMaterial,
  MemoryEvent,
  MemoryIndicator,
  NoteContextIndicator,
  ToolProcessEntry,
  TurnTimelineItem,
  WebSearchResult,
} from '../../services/chatApi'
import type { ExecutionRunState } from './executionRun'
import { SESSION_INVALIDATED_EVENT, type ApiSessionScope } from '../../services/sessionScope'

export interface BackgroundTurnState {
  memories: MemoryIndicator[]
  notes: NoteContextIndicator[]
  web: WebSearchResult[]
  materials: DetectedMaterial[]
  notice?: string
  actionProgress?: string
  startedAt?: number
  elapsedMs?: number
  process: ToolProcessEntry[]
  timeline?: TurnTimelineItem[]
  execution?: ExecutionRunState
  stopReason?: string
  drafts: ChatActionDraft[]
  pendingSteers?: string[]
  appliedSteers?: string[]
}

export interface BackgroundStreamEntry {
  conversationId: number
  userId: number | null
  scope: ApiSessionScope
  controller: AbortController
  turnId?: string
  softSteerAbort: boolean
  checkBlocksOnFinish?: boolean
  outgoing: ChatMessage[]
  acc: string
  streaming: string
  turn: BackgroundTurnState
  process: ToolProcessEntry[]
  timeline: TurnTimelineItem[]
  execution?: ExecutionRunState
  stopReason?: string
  drafts: ChatActionDraft[]
  consulted: ConsultedSources
  memoryEvents: MemoryEvent[]
  /** Resolves once the underlying SSE promise settles. */
  promise: Promise<boolean> | null
  /** True once finish() has run. */
  finished: boolean
  /** Finalized message list if finished while detached (for instant rehydration). */
  finalMessages?: ChatMessage[]
  listeners: Set<() => void>
}

const activeStreams = new Map<number, BackgroundStreamEntry>()

export function getBackgroundStream(conversationId: number | null): BackgroundStreamEntry | undefined {
  if (conversationId == null) return undefined
  const entry = activeStreams.get(conversationId)
  if (!entry) return undefined
  if (entry.scope.signal.aborted) {
    activeStreams.delete(conversationId)
    return undefined
  }
  return entry
}

export function registerBackgroundStream(entry: BackgroundStreamEntry): void {
  const existing = activeStreams.get(entry.conversationId)
  if (existing && existing !== entry) {
    existing.controller.abort()
  }
  activeStreams.set(entry.conversationId, entry)
  notifyBackgroundStream(entry)
}

export function notifyBackgroundStream(entry: BackgroundStreamEntry): void {
  for (const listener of entry.listeners) {
    try {
      listener()
    } catch {
      /* ignore subscriber errors */
    }
  }
}

export function removeBackgroundStream(conversationId: number, expected?: BackgroundStreamEntry): void {
  const current = activeStreams.get(conversationId)
  if (!current) return
  if (expected && current !== expected) return
  activeStreams.delete(conversationId)
  notifyBackgroundStream(current)
}

export function abortAllBackgroundStreams(): void {
  const entries = Array.from(activeStreams.values())
  activeStreams.clear()
  for (const entry of entries) {
    entry.controller.abort()
    notifyBackgroundStream(entry)
  }
}

export function clearBackgroundStreamsForTest(): void {
  abortAllBackgroundStreams()
}

if (typeof window !== 'undefined') {
  window.addEventListener(SESSION_INVALIDATED_EVENT, () => {
    abortAllBackgroundStreams()
  })
}

export type { ChatStreamErrorMeta, AgentExecutionEvent }
