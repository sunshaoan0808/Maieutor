import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { modelRequestError } from '../../services/modelFailure'
import { tr } from '../../i18n'
import { toast } from '../../ui'
import {
  sendMessageStream,
  steerActiveTurn,
  convertMessageToQuestionCard,
  type ChatBlockRef,
  type ChatMessage,
  type ChatStreamErrorMeta,
  type ConsultedSources,
  type DetectedMaterial,
  type MemoryIndicator,
  type NoteContextIndicator,
  type WebSearchResult,
  type ToolProcessEntry,
  type TurnTimelineItem,
  type ChatActionDraft,
  type AgentExecutionEvent,
} from '../../services/chatApi'
import {
  appendConversationMessages,
  createConversation,
  forkConversation,
  getConversation,
  selectMessageVariant,
  type ConversationMessage,
  type ConversationStudyMode,
} from '../../services/conversationApi'
import { getConversationPath } from '../../services/conversationRoute'
import { executeAgentWrite, type AgentWriteDraftResponse } from '../../services/agentApi'
import { detectCoachChatEvent, evaluateCoach, recordOpeningProbeAnswer, type OpeningProbeAnswerPayload } from '../../services/coachApi'
import { getStoredWebSearchMode, getStoredWebSearchProviderName, type AIProvider } from '../../services/aiSettingsApi'
import { apiFetch, getApiErrorMessage } from '../../services/apiClient'
import { syncEngine } from '../../sync/SyncEngine'
import { captureApiSession } from '../../services/sessionScope'
import { qk } from '../../app/queryClient'
import { recordCoachActivity } from './coachActivity'
import {
  getStoredChatModelSelection,
  hasStoredChatModelOverride,
  readStoredChatWebSearch,
  readStoredReasoningEffort,
  type ReasoningEffort,
} from './chatModelOptions'
import { applyExecutionEvent, interruptExecutionRun, mergeToolExecutionStep, type ExecutionRunState } from './executionRun'
import { createStreamTextSmoother } from './streamSmoother'
import {
  getBackgroundStream,
  notifyBackgroundStream,
  registerBackgroundStream,
  removeBackgroundStream,
  type BackgroundStreamEntry,
} from './backgroundStreamStore'
import { getCurrentStudySession } from '../../services/studySessionApi'
import { usePomodoroStore } from '../../stores/pomodoroStore'
import { readQuestionSets } from './QuestionSetCard'
import { readMindmapBlocks } from './MindmapBlockCard'
import { readTeachingDemo } from './teachingDemo'

/*
 * Chat controller: one conversation's messages, streaming, branching and the
 * "draft before write" agent flow. Keeps the legacy behaviour contract.
 */

export interface TurnContext {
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

function finalizeRunningThinking(items: TurnTimelineItem[]): TurnTimelineItem[] {
  if (!items.some(item => item.type === 'thinking' && item.status === 'running')) return items
  return items.map(item => (item.type === 'thinking' && item.status === 'running' ? { ...item, status: 'done' as const } : item))
}

function appendTimelineThinking(items: TurnTimelineItem[], text: string): TurnTimelineItem[] {
  if (!text) return items
  const last = items[items.length - 1]
  if (last?.type === 'thinking') {
    const next = [...items]
    next[next.length - 1] = { ...last, text: last.text + text, status: 'running' }
    return next
  }
  return [...finalizeRunningThinking(items), { type: 'thinking', id: `thinking-${items.length}`, text, status: 'running' }]
}

function appendTimelineText(items: TurnTimelineItem[], chunk: string): TurnTimelineItem[] {
  if (!chunk) return items
  const settled = finalizeRunningThinking(items)
  const last = settled[settled.length - 1]
  if (last?.type === 'text') {
    const next = [...settled]
    next[next.length - 1] = { ...last, text: last.text + chunk }
    return next
  }
  return [...settled, { type: 'text', id: `text-${settled.length}`, text: chunk }]
}

function upsertTimelineTool(
  items: TurnTimelineItem[],
  event: ToolProcessEntry & { type: string },
): TurnTimelineItem[] {
  if (!['tool_call_started', 'tool_call_finished', 'tool_call_failed'].includes(event.type) || !event.call_id) {
    return items
  }
  const settled = finalizeRunningThinking(items)
  const existingBlockIdx = settled.findIndex(
    item => item.type === 'tools' && item.steps.some(step => step.call_id === event.call_id),
  )
  if (existingBlockIdx >= 0) {
    const block = settled[existingBlockIdx]
    if (block.type === 'tools') {
      const next = [...settled]
      next[existingBlockIdx] = { ...block, steps: mergeToolExecutionStep(block.steps, event) }
      return next
    }
  }
  const last = settled[settled.length - 1]
  if (last?.type === 'tools') {
    const next = [...settled]
    next[next.length - 1] = { ...last, steps: mergeToolExecutionStep(last.steps, event) }
    return next
  }
  return [
    ...settled,
    { type: 'tools', id: `tools-${settled.length}`, steps: mergeToolExecutionStep([], event) },
  ]
}

function appendTimelineStep(items: TurnTimelineItem[], step: ToolProcessEntry): TurnTimelineItem[] {
  const settled = finalizeRunningThinking(items)
  const last = settled[settled.length - 1]
  if (last?.type === 'tools') {
    const next = [...settled]
    next[next.length - 1] = { ...last, steps: [...last.steps, step] }
    return next
  }
  return [...settled, { type: 'tools', id: `tools-${settled.length}`, steps: [step] }]
}

export interface QueuedMessage {
  id: string
  text: string
  opts: SendOptions
  createdAt: number
}

const EMPTY_CTX: TurnContext = {
  memories: [],
  notes: [],
  web: [],
  materials: [],
  process: [],
  timeline: [],
  drafts: [],
  pendingSteers: [],
  appliedSteers: [],
}

const convKey = (id: number | null) => (id !== null ? String(id) : 'new')

function roadmapPreview(path?: string): string | undefined {
  return path && /^\/roadmap\?goal_id=\d+&draft=\d+$/.test(path) ? path : undefined
}

function fromHistory(m: ConversationMessage): ChatMessage {
  return {
    id: m.id, ui_blocks: m.ui_blocks, role: m.role, content: m.content, image_data: m.image_data || undefined,
    status: m.status, turn_id: m.turn_id, process: m.process, timeline: m.timeline, consulted: m.consulted,
    stop_reason: m.stop_reason, memory_events: m.memory_events, drafts: m.drafts,
    question_card_available: m.turn_id && !m.stop_reason ? m.question_card_available : undefined,
    roadmap_preview_path: roadmapPreview(m.roadmap_preview_path),
    variant_group_id: m.variant_group_id,
    variant_index: m.variant_index,
    variants: m.variants,
  }
}

export type OpeningProbeAttribution = Omit<OpeningProbeAnswerPayload, 'conversation_id' | 'turn_id'>

export interface ConversationBinding {
  materialId: number | null
  chapterId: number | null
  studyMode: ConversationStudyMode | null
}

/** The server is the source of truth for an active learning session. */
export interface SendOptions {
  excludeStudySession?: boolean
  images?: string[]
  materialIds?: number[]
  providerName?: string
  model?: string
  reasoningEffort?: ReasoningEffort
  webSearch?: boolean
  projectId?: number | null
  materialId?: number | null
  chapterId?: number | null
  studyMode?: ConversationStudyMode | null
  conversationTitle?: string
  skillId?: string
  action?: 'mindmap'
  steerRedirect?: boolean
  openingProbe?: OpeningProbeAttribution
}

/** Embedded use (the orb's quick chat): never navigates; reports the conversation it creates instead. */
export interface ChatControllerOptions {
  embedded?: boolean
  /** Title for a conversation created on the first message. */
  newTitle?: string
  onConversationCreated?: (id: number) => void
  /** The conversation could not be loaded (e.g. it was deleted). */
  onConversationMissing?: () => void
}

const PLACEHOLDER_BRANCH_TITLES = new Set(['', '新对话', 'New chat', '对话分支', 'Conversation branch'])

function buildBranchTitle(baseTitle: string | null | undefined, prompt: string): string {
  const snippet = prompt.replace(/\s+/g, ' ').trim().slice(0, 28)
  const base = (baseTitle ?? '').trim()
  if (base && !PLACEHOLDER_BRANCH_TITLES.has(base)) {
    const suffix = snippet || tr('分支')
    return `${base} · ${suffix}`.slice(0, 180)
  }
  if (snippet) return snippet.slice(0, 180)
  return tr('对话分支')
}

function hasSubmittedQuestionSet(message?: ChatMessage): boolean {
  const blocks = Array.isArray(message?.ui_blocks) ? message.ui_blocks : []
  return blocks.some((item: unknown) => {
    if (!item || typeof item !== 'object') return false
    const record = item as Record<string, unknown>
    return record.kind === 'question_set' && Array.isArray(record.saved_practice) && record.saved_practice.length > 0
  })
}

function failedPromptStorageKey(userId: number | null | undefined, key: string): string {
  return `mx_failed_prompt:${userId ?? 'anon'}:${key}`
}

function readStoredFailedPrompt(userId: number | null | undefined, key: string): string | null {
  try {
    const raw = sessionStorage.getItem(failedPromptStorageKey(userId, key))
    return raw && raw.trim() ? raw : null
  } catch {
    return null
  }
}

function writeStoredFailedPrompt(userId: number | null | undefined, key: string, text: string | null): void {
  try {
    const storageKey = failedPromptStorageKey(userId, key)
    if (text && text.trim()) sessionStorage.setItem(storageKey, text)
    else sessionStorage.removeItem(storageKey)
  } catch {
    // Ignore restricted storage environments.
  }
}

export function useChatController(conversationId: number | null, options: ChatControllerOptions = {}) {
  const navigate = useNavigate()
  const navigateRef = useRef(navigate)
  navigateRef.current = navigate
  const optionsRef = useRef(options)
  optionsRef.current = options
  const qc = useQueryClient()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [conversationTitle, setConversationTitle] = useState<string | null>(null)
  const [conversationBinding, setConversationBinding] = useState<ConversationBinding>({
    materialId: null,
    chapterId: null,
    studyMode: null,
  })
  const [loadingConversation, setLoadingConversation] = useState(false)
  const [streaming, setStreaming] = useState('')
  const [busy, setBusy] = useState(false)
  const [turn, setTurn] = useState<TurnContext>(EMPTY_CTX)
  const [writeDraft, setWriteDraft] = useState<(AgentWriteDraftResponse & { source?: string }) | null>(null)
  const [writeBusy, setWriteBusy] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const streamPromiseRef = useRef<Promise<boolean> | null>(null)
  const skipNextLoadIdRef = useRef<number | null>(null)
  const writeOpRef = useRef(0)
  const variantSwitchSeqRef = useRef(0)
  const sendingRef = useRef(false)
  const busyRef = useRef(false)
  const loadingRef = useRef(false)
  const writeBusyRef = useRef(false)
  const activeTurnIdRef = useRef<string | null>(null)
  const softSteerAbortRef = useRef(false)
  busyRef.current = busy
  loadingRef.current = loadingConversation
  const [queuesByKey, setQueuesByKey] = useState<Record<string, QueuedMessage[]>>({})
  const [pausedByKey, setPausedByKey] = useState<Record<string, boolean>>({})
  const queuesRef = useRef<Record<string, QueuedMessage[]>>({})
  const pausedRef = useRef<Record<string, boolean>>({})
  const drainNextRef = useRef<() => void>(() => {})
  const [questionSetConversationId, setQuestionSetConversationId] = useState<number | null>(null)
  const [recoverablePrompt, setRecoverablePrompt] = useState<string | null>(() =>
    readStoredFailedPrompt(captureApiSession().userId, convKey(conversationId)),
  )
  const [failedEdit, setFailedEdit] = useState<{ index: number; text: string } | null>(null)
  const mounted = useRef(true)
  const convRef = useRef<number | null>(conversationId)
  const bgSubCleanupRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    setRecoverablePrompt(readStoredFailedPrompt(captureApiSession().userId, convKey(conversationId)))
    setFailedEdit(null)
  }, [conversationId])

  const dismissRecoverablePrompt = useCallback(() => {
    const owner = captureApiSession().userId
    writeStoredFailedPrompt(owner, convKey(convRef.current), null)
    writeStoredFailedPrompt(owner, convKey(null), null)
    setRecoverablePrompt(null)
  }, [])

  useEffect(() => {
    const onRenamed = (event: Event) => {
      const detail = (event as CustomEvent<{ id?: number; title?: string }>).detail
      if (!detail || typeof detail.id !== 'number' || typeof detail.title !== 'string') return
      if (convRef.current === detail.id) setConversationTitle(detail.title)
    }
    window.addEventListener('mx:conversation-renamed', onRenamed)
    return () => window.removeEventListener('mx:conversation-renamed', onRenamed)
  }, [])
  const messagesRef = useRef<ChatMessage[]>([])
  const processRef = useRef<ToolProcessEntry[]>([])
  const timelineRef = useRef<TurnTimelineItem[]>([])
  const executionRef = useRef<ExecutionRunState | undefined>()
  const stopReasonRef = useRef<string | undefined>()
  const draftsRef = useRef<ChatActionDraft[]>([])
  const consultedRef = useRef<ConsultedSources>({ materials: [], notes: [], memories: [], web: [] })
  messagesRef.current = messages

  // A read can outlive a send, an edit or even a round trip through another route.
  // Only patch the message we started with, including the next stream's history snapshot.
  const patchReply = useCallback((original: ChatMessage, patch: Partial<ChatMessage>) => {
    const current = messagesRef.current
    const index = current.indexOf(original)
    if (index < 0) return
    const next = [...current]
    next[index] = { ...original, ...patch }
    const bg = getBackgroundStream(convRef.current)
    if (bg && bg.outgoing === current) bg.outgoing = next
    messagesRef.current = next
    setMessages(next)
  }, [])

  const readingBlocks = useRef(new Set<ChatMessage>())
  const readBlocks = useCallback(async (targets: ChatMessage[]) => {
    const id = convRef.current
    const pending = targets.filter(m => m.turn_id && !readingBlocks.current.has(m))
    if (!id || !pending.length) return
    const scope = captureApiSession()
    pending.forEach(m => readingBlocks.current.add(m))
    try {
      const detail = await getConversation(id).catch(() => null)
      if (!mounted.current || scope.signal.aborted || convRef.current !== id) return
      const replies = detail && (detail.id == null || detail.id === id) ? detail.messages : []
      for (const message of pending) {
        const saved = replies.find(m =>
          m.role === 'assistant' && m.turn_id === message.turn_id && m.id && (!message.id || message.id === m.id))
        const blocks = saved?.ui_blocks
        const questions = readQuestionSets(blocks)
        const maps = readMindmapBlocks(blocks)
        const demo = readTeachingDemo(blocks)
        const check = message.block_sync
        const preview = roadmapPreview(saved?.roadmap_preview_path) ?? message.roadmap_preview_path
        const missing = check?.expected.some(ref => ref.kind === 'teaching_demo' ? demo?.block_id !== ref.block_id
          : (ref.kind === 'question_set' ? questions : maps).every(block => block.block_id !== ref.block_id))
        const variantPatch = saved && (saved.variants?.length || saved.variant_group_id != null)
          ? {
            id: saved.id,
            variant_group_id: saved.variant_group_id,
            variant_index: saved.variant_index,
            variants: saved.variants,
          }
          : {}
        if (saved && (questions.length || maps.length || demo || preview)) {
          patchReply(message, {
            id: saved.id, ui_blocks: blocks, question_card_available: false,
            roadmap_preview_path: preview,
            block_sync: missing && check ? { ...check, state: 'missing' } : undefined,
            ...variantPatch,
          })
        } else if (saved?.question_card_available && !check?.error && !missing && saved.status === 'completed'
          && message.status === 'completed' && saved.content === message.content && !message.stop_reason) {
          patchReply(message, { id: saved.id, question_card_available: true, block_sync: undefined, ...variantPatch })
        } else if (check?.state === 'pending') {
          const required = missing || check.error || (!message.content.trim() && message.status === 'completed'
            && !message.roadmap_preview_path && !message.drafts?.length)
          patchReply(message, {
            ...(saved?.status === 'interrupted' ? { id: saved.id } : {}),
            ...variantPatch,
            block_sync: required ? { ...check, state: 'missing' } : undefined,
          })
        }
      }
    } finally {
      pending.forEach(m => readingBlocks.current.delete(m))
    }
  }, [patchReply])

  useEffect(() => {
    void readBlocks(messagesRef.current.filter(m => m.block_sync?.state === 'pending'))
  }, [messages, readBlocks])

  useEffect(() => {
    const recover = () => {
      if (document.visibilityState === 'hidden') return
      const bg = getBackgroundStream(convRef.current)
      if (bg) bg.checkBlocksOnFinish = true
      void readBlocks(messagesRef.current.filter(m => {
        const incomplete = m.status === 'streaming' || (m.status === 'interrupted' && !m.id)
        const hasBlocks = Array.isArray(m.ui_blocks) && m.ui_blocks.length
        return m.role === 'assistant' && (m.block_sync || (incomplete && !hasBlocks))
      }))
    }
    document.addEventListener('visibilitychange', recover)
    window.addEventListener('online', recover)
    return () => {
      document.removeEventListener('visibilitychange', recover)
      window.removeEventListener('online', recover)
    }
  }, [readBlocks])

  const convertQuestionCard = useCallback(async (message: ChatMessage) => {
    const id = convRef.current
    if (!id || !message.id || !message.turn_id || !message.question_card_available || !messagesRef.current.includes(message)) return
    const scope = captureApiSession()
    const check: NonNullable<ChatMessage['block_sync']> = { state: 'pending', expected: [] }
    try {
      const receipt = await convertMessageToQuestionCard(message.id)
      if (receipt?.status !== 'presented' || !receipt.block_id) throw new Error(tr('题卡加载失败，请重试'))
      check.expected.push({ kind: 'question_set', block_id: receipt.block_id })
    } catch (error) {
      // The write may have committed despite a lost response. Retry the read only.
      check.error = getApiErrorMessage(error, tr('题卡加载失败，请重试'))
    }
    if (!mounted.current || scope.signal.aborted || convRef.current !== id) return
    patchReply(message, { question_card_available: false, block_sync: check })
  }, [patchReply])

  const updateQueues = useCallback((updater: (prev: Record<string, QueuedMessage[]>) => Record<string, QueuedMessage[]>) => {
    const next = updater(queuesRef.current)
    queuesRef.current = next
    setQueuesByKey(next)
  }, [])

  const updatePaused = useCallback((updater: (prev: Record<string, boolean>) => Record<string, boolean>) => {
    const next = updater(pausedRef.current)
    pausedRef.current = next
    setPausedByKey(next)
  }, [])

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      bgSubCleanupRef.current?.()
      bgSubCleanupRef.current = null
      // Detach view without aborting an established background conversation stream,
      // so navigating to Focus/Materials/etc. lets the AI finish generating.
      const activeConv = convRef.current
      const controller = abortRef.current
      abortRef.current = null
      if (controller && !(activeConv != null && getBackgroundStream(activeConv)?.controller === controller)) {
        controller.abort()
      }
    }
  }, [])

  // Load the routed conversation (or reattach to an in-flight background stream).
  useEffect(() => {
    if (abortRef.current && convRef.current === conversationId) return
    if (skipNextLoadIdRef.current !== null && skipNextLoadIdRef.current === conversationId) {
      skipNextLoadIdRef.current = null
      convRef.current = conversationId
      if (!optionsRef.current.embedded && conversationId !== null) {
        try {
          localStorage.setItem('chat_activeConversationId', String(conversationId))
        } catch {
          /* ignore */
        }
      }
      return
    }
    skipNextLoadIdRef.current = null
    bgSubCleanupRef.current?.()
    bgSubCleanupRef.current = null
    const previous = abortRef.current
    const prevConv = convRef.current
    abortRef.current = null
    streamPromiseRef.current = null
    if (previous && !(prevConv != null && getBackgroundStream(prevConv)?.controller === previous)) {
      previous.abort()
    }
    sendingRef.current = false
    busyRef.current = false
    writeBusyRef.current = false
    writeOpRef.current += 1
    activeTurnIdRef.current = null
    softSteerAbortRef.current = false
    setBusy(false)
    setStreaming('')
    setTurn(EMPTY_CTX)
    processRef.current = []
    timelineRef.current = []
    stopReasonRef.current = undefined
    draftsRef.current = []
    consultedRef.current = { materials: [], notes: [], memories: [], web: [] }
    messagesRef.current = []
    setMessages([])
    setLoadingConversation(false)
    setWriteDraft(null)
    setWriteBusy(false)
    convRef.current = conversationId
    if (conversationId === null) {
      setMessages([])
      setConversationTitle(null)
      setConversationBinding({ materialId: null, chapterId: null, studyMode: null })
      setTurn(EMPTY_CTX)
      return
    }

    // Reattach seamlessly if this conversation is still streaming in the background.
    const existingBg = getBackgroundStream(conversationId)
    if (existingBg && !existingBg.finished) {
      existingBg.checkBlocksOnFinish = true
      abortRef.current = existingBg.controller
      streamPromiseRef.current = existingBg.promise
      activeTurnIdRef.current = existingBg.turnId ?? null
      softSteerAbortRef.current = existingBg.softSteerAbort
      busyRef.current = true
      sendingRef.current = true
      setBusy(true)
      const syncFromBg = () => {
        if (!mounted.current || convRef.current !== conversationId) return
        activeTurnIdRef.current = existingBg.turnId ?? null
        processRef.current = [...existingBg.process]
        timelineRef.current = [...existingBg.timeline]
        executionRef.current = existingBg.execution
        stopReasonRef.current = existingBg.stopReason
        draftsRef.current = [...existingBg.drafts]
        consultedRef.current = { ...existingBg.consulted }
        if (existingBg.finished) {
          bgSubCleanupRef.current?.()
          bgSubCleanupRef.current = null
          if (abortRef.current === existingBg.controller) abortRef.current = null
          busyRef.current = false
          sendingRef.current = false
          setBusy(false)
          setStreaming('')
          if (existingBg.finalMessages) {
            messagesRef.current = existingBg.finalMessages
            setMessages(existingBg.finalMessages)
          }
          setTurn({ ...existingBg.turn })
          return
        }
        messagesRef.current = existingBg.outgoing
        setMessages(existingBg.outgoing)
        setStreaming(existingBg.streaming)
        setTurn({ ...existingBg.turn })
      }
      existingBg.listeners.add(syncFromBg)
      bgSubCleanupRef.current = () => {
        existingBg.listeners.delete(syncFromBg)
      }
      syncFromBg()
      if (!optionsRef.current.embedded) {
        try {
          localStorage.setItem('chat_activeConversationId', String(conversationId))
        } catch {
          /* ignore */
        }
      }
      return
    }

    let cancelled = false
    setLoadingConversation(true)
    getConversation(conversationId)
      .then(detail => {
        if (cancelled || (abortRef.current && convRef.current === conversationId)) return
        setConversationTitle(detail.title?.trim() || null)
        setConversationBinding({
          materialId: detail.material_id ?? null,
          chapterId: detail.chapter_id ?? null,
          studyMode: (detail.study_mode as ConversationStudyMode | null) ?? null,
        })
        setQuestionSetConversationId(detail.question_sets_available ? conversationId : null)
        messagesRef.current = detail.messages.map(fromHistory)
        setMessages(messagesRef.current)
        if (optionsRef.current.embedded) return
        try {
          localStorage.setItem('chat_activeConversationId', String(conversationId))
        } catch {
          /* ignore */
        }
      })
      .catch(err => {
        if (cancelled) return
        if (optionsRef.current.embedded) {
          optionsRef.current.onConversationMissing?.()
          return
        }
        toast.error(err instanceof Error ? err.message : '加载历史对话失败')
        navigateRef.current('/', { replace: true })
      })
      .finally(() => !cancelled && setLoadingConversation(false))
    return () => {
      cancelled = true
    }
  }, [conversationId])

  const refreshLists = useCallback(() => {
    void qc.invalidateQueries({ queryKey: ['conversations'] })
    void qc.invalidateQueries({ queryKey: qk.reviewDue })
  }, [qc])

  const ensureConversation = useCallback(async (
    projectId?: number | null,
    controller?: AbortController,
    deferNavigate = false,
    binding?: { materialId?: number | null; chapterId?: number | null; studyMode?: ConversationStudyMode | null; title?: string },
  ): Promise<number> => {
    if (convRef.current) return convRef.current
    const scope = captureApiSession()
    const before = convRef.current
    const resolvedTitle = binding?.title || optionsRef.current.newTitle
    const conv = await createConversation({
      ...(resolvedTitle ? { title: resolvedTitle } : {}),
      project_id: projectId ?? undefined,
      ...(binding?.materialId ? { material_id: binding.materialId } : {}),
      ...(binding?.chapterId ? { chapter_id: binding.chapterId } : {}),
      ...(binding?.studyMode ? { study_mode: binding.studyMode } : {}),
    })
    scope.assertActive()
    if (!mounted.current || convRef.current !== before || (controller && (abortRef.current !== controller || controller.signal.aborted))) throw new DOMException('会话已切换或生成已停止', 'AbortError')
    convRef.current = conv.id
    setConversationTitle(conv.title?.trim() || null)
    setConversationBinding({
      materialId: conv.material_id ?? binding?.materialId ?? null,
      chapterId: conv.chapter_id ?? binding?.chapterId ?? null,
      studyMode: (conv.study_mode as ConversationStudyMode | null) ?? binding?.studyMode ?? null,
    })
    if (before === null) {
      const targetKey = convKey(conv.id)
      const pendingNew = queuesRef.current['new']
      if (pendingNew?.length) {
        updateQueues(prev => {
          const rest = { ...prev }
          delete rest['new']
          rest[targetKey] = [...(rest[targetKey] ?? []), ...pendingNew]
          return rest
        })
      }
      if (pausedRef.current['new']) {
        updatePaused(prev => {
          const rest = { ...prev }
          delete rest['new']
          rest[targetKey] = true
          return rest
        })
      }
    }
    if (!deferNavigate) {
      if (optionsRef.current.embedded) optionsRef.current.onConversationCreated?.(conv.id)
      else navigate(getConversationPath(conv.id), { replace: true })
    }
    void qc.invalidateQueries({ queryKey: ['conversations'] })
    if (projectId) void qc.invalidateQueries({ queryKey: qk.projects })
    return conv.id
  }, [navigate, qc, updatePaused, updateQueues])

  const stream = useCallback((
    text: string,
    opts: SendOptions & {
      replace?: ChatMessage[]
      conversationId?: number
      replaceReplyId?: number
      editedIndex?: number
    } = {},
  ): Promise<boolean> => {
    const run = (async (): Promise<boolean> => {
      const controller = new AbortController()
      const scope = captureApiSession()
      const turnStartedAt = Date.now()
      let serverElapsedMs: number | undefined
      abortRef.current = controller
      sendingRef.current = true
      busyRef.current = true
      setBusy(true)
      setStreaming('')
      setTurn({ ...EMPTY_CTX, startedAt: turnStartedAt })
      processRef.current = []
      timelineRef.current = []
      executionRef.current = undefined
      stopReasonRef.current = undefined
      draftsRef.current = []
      consultedRef.current = { materials: [], notes: [], memories: [], web: [] }
      let acc = ''
      let delivered = false
      let explicitActionFailed = false
      let serverAccepted = false
      let receivedStreamProgress = false
      let verifyReplacementNeeded = false
      let activeConvId: number | undefined = opts.conversationId ?? convRef.current ?? undefined
      const initialPromptKey = convKey(activeConvId ?? null)
      const trackPromptRecovery = !opts.replaceReplyId && opts.editedIndex === undefined
      if (trackPromptRecovery) {
        writeStoredFailedPrompt(scope.userId, initialPromptKey, text)
      }
      const markServerAccepted = () => {
        if (serverAccepted) return
        serverAccepted = true
        if (trackPromptRecovery) {
          writeStoredFailedPrompt(scope.userId, initialPromptKey, null)
          if (activeConvId !== undefined) writeStoredFailedPrompt(scope.userId, convKey(activeConvId), null)
          if (mounted.current && convRef.current === (activeConvId ?? convRef.current)) {
            setRecoverablePrompt(null)
          }
        }
      }
      let turnId: string | undefined
      const createdBlocks = new Map<string, ChatBlockRef>()
      let blockMessageId: number | undefined
      let questionMessageId: number | undefined
      let roadmapPath: string | undefined
      let lastErrorMeta: ChatStreamErrorMeta | undefined
      let bgEntry: BackgroundStreamEntry | null = null
      let settled = false
      const user: ChatMessage = { role: 'user', content: text, image_data: opts.images?.length ? opts.images : undefined }
      if (opts.action || opts.skillId === 'quiz') {
        user.retry_action = { action: opts.action, skillId: opts.skillId, materialIds: opts.materialIds }
      }
      const original = opts.replaceReplyId ? messagesRef.current : undefined
      const outgoing = [...(opts.replace ?? messagesRef.current), user]
      messagesRef.current = outgoing
      setMessages(outgoing)
      // `attached` means this hook instance is currently displaying this stream's conversation.
      const attached = () => mounted.current && abortRef.current === controller && !scope.signal.aborted
      // `alive` means the stream is still valid (session intact and not yet finalized), even if user navigated away.
      const alive = () => !settled && !scope.signal.aborted
      const syncBg = () => {
        if (!bgEntry) return
        bgEntry.acc = acc
        bgEntry.streaming = acc
        bgEntry.turnId = turnId
        notifyBackgroundStream(bgEntry)
      }
      const applyChunk = (delta: string) => {
        if (!alive()) return
        if (bgEntry) {
          const lastItem = bgEntry.timeline[bgEntry.timeline.length - 1]
          if (lastItem?.type === 'tools' && acc && !acc.endsWith('\n') && !delta.startsWith('\n')) {
            acc += '\n\n'
          }
          acc += delta
          bgEntry.timeline = appendTimelineText(bgEntry.timeline, delta)
          bgEntry.turn = { ...bgEntry.turn, actionProgress: undefined, timeline: [...bgEntry.timeline] }
          bgEntry.acc = acc
          bgEntry.streaming = acc
          if (attached()) {
            timelineRef.current = bgEntry.timeline
            setStreaming(acc)
            setTurn(t => ({ ...t, actionProgress: undefined, timeline: [...bgEntry!.timeline] }))
          } else {
            notifyBackgroundStream(bgEntry)
          }
          return
        }
        if (!attached()) return
        const lastItem = timelineRef.current[timelineRef.current.length - 1]
        if (lastItem?.type === 'tools' && acc && !acc.endsWith('\n') && !delta.startsWith('\n')) {
          acc += '\n\n'
        }
        acc += delta
        timelineRef.current = appendTimelineText(timelineRef.current, delta)
        setStreaming(acc)
        setTurn(t => ({ ...t, actionProgress: undefined, timeline: [...timelineRef.current] }))
      }
      const textSmoother = createStreamTextSmoother({ onEmit: applyChunk })
      const releaseIfSessionAborted = () => {
        if (scope.signal.aborted) {
          textSmoother.reset()
          if (bgEntry) removeBackgroundStream(bgEntry.conversationId, bgEntry)
        }
        if (scope.signal.aborted && abortRef.current === controller) {
          abortRef.current = null
          activeTurnIdRef.current = null
          softSteerAbortRef.current = false
          busyRef.current = false
          sendingRef.current = false
          if (mounted.current) {
            setBusy(false)
            setStreaming('')
          }
        }
      }
    const finish = (status: 'completed' | 'interrupted', error?: string, errorMeta?: ChatStreamErrorMeta) => {
      if (settled || scope.signal.aborted) {
        textSmoother.reset()
        return
      }
      if (!bgEntry && !attached()) {
        textSmoother.reset()
        return
      }
      // Flush pending smoother text before setting `settled = true` so `applyChunk` still accepts the tail.
      textSmoother.flush()
      settled = true
      const wasSoftSteer = bgEntry ? bgEntry.softSteerAbort : softSteerAbortRef.current
      if (bgEntry) bgEntry.softSteerAbort = false
      if (attached()) {
        softSteerAbortRef.current = false
        activeTurnIdRef.current = null
      }
      const needsAI = error === '__AI_NOT_CONFIGURED__'
      const replyStatus = needsAI ? 'needs_ai' as const : status
      const rawExecution = bgEntry ? bgEntry.execution : executionRef.current
      const rawProcess = bgEntry ? bgEntry.process : processRef.current
      const rawTimeline = bgEntry ? bgEntry.timeline : timelineRef.current
      const rawConsulted = bgEntry ? bgEntry.consulted : consultedRef.current
      const rawDrafts = bgEntry ? bgEntry.drafts : draftsRef.current
      const rawStopReason = bgEntry ? bgEntry.stopReason : stopReasonRef.current
      const execution = status === 'interrupted' ? interruptExecutionRun(rawExecution) : rawExecution
      const process = rawProcess.map(step => status === 'interrupted' && step.status === 'running'
        ? { ...step, status: 'interrupted' } : step)
      const timeline = finalizeRunningThinking(rawTimeline).map(item =>
        item.type === 'tools'
          ? {
            ...item,
            steps: item.steps.map(step => status === 'interrupted' && step.status === 'running'
              ? { ...step, status: 'interrupted' } : step),
          }
          : item,
      )
      const hasRichTimeline = timeline.some(item => item.type === 'tools' || item.type === 'thinking')
      const consultedSnapshot: ConsultedSources = {
        materials: [...(rawConsulted.materials ?? [])],
        notes: [...(rawConsulted.notes ?? [])],
        memories: [...(rawConsulted.memories ?? [])],
        web: [...(rawConsulted.web ?? [])],
        ...(rawConsulted.notice ? { notice: rawConsulted.notice } : {}),
      }
      const hasConsulted = Boolean(
        consultedSnapshot.materials?.length
        || consultedSnapshot.notes?.length
        || consultedSnapshot.memories?.length
        || consultedSnapshot.web?.length
        || consultedSnapshot.notice,
      )
      const failure = !needsAI && !controller.signal.aborted && !wasSoftSteer ? error : undefined
      const failureProvider = errorMeta?.providerName || opts.providerName
      const failureModel = errorMeta?.model || opts.model
      const history = bgEntry?.outgoing ?? messagesRef.current
      const expected = [...createdBlocks.values()]
      const empty = !acc.trim() && !roadmapPath && !rawDrafts.length
      const checkBlocks = turnId && !needsAI && (expected.length || status === 'interrupted' || empty
        || bgEntry?.checkBlocksOnFinish || opts.action || opts.skillId === 'quiz'
        || process.some(step => step.tool === 'present_question_set' || step.tool === 'present_mindmap'))
      const canConvert = questionMessageId && !expected.length && !roadmapPath && !rawStopReason && acc.trim() && status === 'completed'
      const restore = original && (status === 'interrupted' || explicitActionFailed)
      const deferVerifyReplacement = Boolean(
        restore
        && opts.replaceReplyId
        && activeConvId != null
        && !needsAI
        && !controller.signal.aborted
        && !wasSoftSteer
        && !explicitActionFailed
        && !errorMeta?.code
        && !errorMeta?.upstreamStatus
        && receivedStreamProgress,
      )
      if (deferVerifyReplacement) {
        verifyReplacementNeeded = true
        if (attached()) {
          setTurn(t => ({ ...t, actionProgress: tr('正在核对保存结果…') }))
        }
        return
      }
      if (restore && attached()) {
        if (opts.editedIndex !== undefined) {
          setFailedEdit({ index: opts.editedIndex, text })
        }
        toast.warning(tr('未能替换回答，已保留原对话'), {
          description: needsAI ? tr('请先连接 AI 模型') : failure,
        })
      }
      if (status === 'completed') {
        markServerAccepted()
        if (attached()) setFailedEdit(null)
      } else if (status === 'interrupted' && !serverAccepted && !controller.signal.aborted && !wasSoftSteer) {
        const keyForPrompt = convKey(bgEntry ? bgEntry.conversationId : (activeConvId ?? convRef.current))
        if (trackPromptRecovery) {
          writeStoredFailedPrompt(scope.userId, keyForPrompt, text)
          if (attached()) setRecoverablePrompt(text)
        } else if (opts.editedIndex !== undefined && attached()) {
          setFailedEdit({ index: opts.editedIndex, text })
        }
      } else if (controller.signal.aborted && trackPromptRecovery) {
        writeStoredFailedPrompt(scope.userId, initialPromptKey, null)
        if (activeConvId !== undefined) writeStoredFailedPrompt(scope.userId, convKey(activeConvId), null)
        if (attached()) setRecoverablePrompt(null)
      }
      const elapsedMs = serverElapsedMs !== undefined
        ? serverElapsedMs
        : Math.max(0, Date.now() - turnStartedAt)
      const next: ChatMessage[] = restore ? original : acc || !wasSoftSteer || expected.length || roadmapPath ? [...history, {
        role: 'assistant' as const,
        content: acc,
        turn_id: turnId,
        status: replyStatus,
        ...(blockMessageId ? { id: blockMessageId } : {}),
        ...(canConvert ? { id: questionMessageId, question_card_available: true } : {}),
        ...(roadmapPath ? { roadmap_preview_path: roadmapPath } : {}),
        ...(checkBlocks ? { block_sync: { state: 'pending' as const, expected } } : {}),
        failure,
        ...(failure ? { failure_provider: failureProvider, failure_model: failureModel } : {}),
        process,
        ...(hasRichTimeline ? { timeline } : {}),
        ...(hasConsulted ? { consulted: consultedSnapshot } : {}),
        execution,
        ...(elapsedMs > 0 ? { elapsed_ms: elapsedMs } : {}),
        stop_reason: rawStopReason,
        drafts: [...rawDrafts],
      }] : history
      const wasAttached = attached()
      if (bgEntry) {
        bgEntry.finished = true
        bgEntry.finalMessages = next
        bgEntry.streaming = ''
        bgEntry.process = process
        bgEntry.timeline = timeline
        bgEntry.execution = execution
        bgEntry.stopReason = rawStopReason
        bgEntry.turn = restore ? EMPTY_CTX : {
          ...bgEntry.turn,
          actionProgress: undefined,
          elapsedMs,
          process,
          timeline,
          execution,
          stopReason: rawStopReason,
        }
        removeBackgroundStream(bgEntry.conversationId, bgEntry)
      }
      if (wasAttached) {
        messagesRef.current = next
        setMessages(next)
        setStreaming('')
        setTurn(t => restore ? EMPTY_CTX : t.actionProgress ? { ...t, actionProgress: undefined } : t)
        busyRef.current = false
        setBusy(false)
        sendingRef.current = false
        abortRef.current = null
      }
      refreshLists()
      const completedConvId = bgEntry ? bgEntry.conversationId : (activeConvId ?? convRef.current)
      if (opts.replaceReplyId && status === 'completed' && !restore && !checkBlocks && completedConvId != null && !scope.signal.aborted) {
        const refreshConvId = completedConvId
        const refreshTurnId = turnId
        void getConversation(refreshConvId)
          .then(detail => {
            if (!mounted.current || scope.signal.aborted || convRef.current !== refreshConvId || busyRef.current) return
            if (!detail || (detail.id != null && detail.id !== refreshConvId) || !detail.messages?.length) return
            const saved = (refreshTurnId
              ? detail.messages.find(m => m.role === 'assistant' && m.turn_id === refreshTurnId)
              : undefined)
              ?? [...detail.messages].reverse().find(m => m.role === 'assistant' && (m.variants?.length ?? 0) > 1)
            if (!saved) return
            const current = messagesRef.current
            const targetIndex = refreshTurnId
              ? current.findIndex(m => m.role === 'assistant' && m.turn_id === refreshTurnId)
              : current.length - 1
            if (targetIndex < 0 || current[targetIndex]?.role !== 'assistant') return
            const target = current[targetIndex]
            const updated = [...current]
            updated[targetIndex] = {
              ...target,
              id: saved.id ?? target.id,
              variant_group_id: saved.variant_group_id ?? target.variant_group_id,
              variant_index: saved.variant_index ?? target.variant_index,
              variants: saved.variants ?? target.variants,
            }
            messagesRef.current = updated
            setMessages(updated)
          })
          .catch(() => {})
      }
      if (status === 'completed' && !scope.signal.aborted) {
        void qc.invalidateQueries({ queryKey: ['auto-daily-handoff'] })
        void qc.invalidateQueries({ queryKey: ['today', 'primary-action'] })
        if (completedConvId && turnId && opts.openingProbe?.hook_id.startsWith('chk:note_diag:')) {
          // The server verifies the persisted learner turn, which may not yet
          // exist when the stream announces its ID.
          void recordOpeningProbeAnswer({ ...opts.openingProbe, conversation_id: completedConvId, turn_id: turnId })
            .then(res => {
              if (!res?.ok || scope.signal.aborted) return
              void qc.invalidateQueries({ queryKey: ['today', 'note-diagnosis-probes'] })
              void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
            })
        }
      }
      if (failure && (
        errorMeta?.upstreamStatus === 404
        || ['model_not_found', 'empty_response', 'provider_forbidden'].includes(errorMeta?.code ?? '')
      )) {
        void qc.invalidateQueries({ queryKey: qk.providers })
      } else if (status === 'completed') {
        const cachedProviders = qc.getQueryData<AIProvider[]>(qk.providers)
        const hadUnavailable = cachedProviders?.some(p =>
          Object.values(p.model_statuses ?? {}).some(st => st.status === 'unavailable'),
        )
        if (hadUnavailable) void qc.invalidateQueries({ queryKey: qk.providers })
      }
      void qc.invalidateQueries({ queryKey: ['coach', 'practice-feedback'] })
      void qc.invalidateQueries({ queryKey: ['learning'] })
      void qc.invalidateQueries({ queryKey: ['day-progress'] })
      void qc.invalidateQueries({ queryKey: ['learner'] })
      const key = convKey(bgEntry ? bgEntry.conversationId : convRef.current)
      if (wasSoftSteer) return
      if (controller.signal.aborted && wasAttached && !restore) {
        toast.info('已停止生成', { description: acc ? '已保留收到的内容。' : undefined })
      }
      if (status === 'interrupted') {
        if ((queuesRef.current[key]?.length ?? 0) > 0) {
          updatePaused(prev => ({ ...prev, [key]: true }))
        }
      } else if (status === 'completed' && wasAttached) {
        if ((queuesRef.current[key]?.length ?? 0) > 0 && !pausedRef.current[key]) {
          window.setTimeout(() => drainNextRef.current(), 0)
        }
      }
    }
    controller.signal.addEventListener('abort', () => finish('interrupted', '生成已停止'), { once: true })
    try {
      const convId = opts.conversationId ?? (await ensureConversation(
        opts.projectId,
        controller,
        false,
        {
          materialId: opts.materialId,
          chapterId: opts.chapterId,
          studyMode: opts.studyMode,
          title: opts.conversationTitle,
        },
      ))
      activeConvId = convId
      if (trackPromptRecovery && !serverAccepted) {
        writeStoredFailedPrompt(scope.userId, convKey(convId), text)
      }
      if (!attached()) return false
      bgEntry = {
        conversationId: convId,
        userId: scope.userId,
        scope,
        controller,
        turnId,
        softSteerAbort: false,
        outgoing: messagesRef.current,
        acc: '',
        streaming: '',
        turn: { ...EMPTY_CTX, startedAt: turnStartedAt },
        process: [],
        timeline: [],
        execution: undefined,
        stopReason: undefined,
        drafts: [],
        consulted: { materials: [], notes: [], memories: [], web: [] },
        memoryEvents: [],
        promise: null,
        finished: false,
        listeners: new Set(),
      }
      registerBackgroundStream(bgEntry)
      const coachEvent = !opts.replace ? detectCoachChatEvent(text) : null
      if (coachEvent) {
        void evaluateCoach({
          event: { event_type: coachEvent, source: 'chat', payload: { text, conversation_id: convId },
            severity: coachEvent === 'chat.frustration_detected' ? 'warning' : 'info',
            dedupe_key: `${coachEvent}:${convId}:${text.slice(0, 80)}` },
          include_memories: true,
        }).then(() => { if (!scope.signal.aborted) void qc.invalidateQueries({ queryKey: qk.coachNudges }) })
      }
      let activeSessionId: number | undefined
      {
        try {
          const currentSession = await qc.fetchQuery({
            queryKey: qk.currentStudySession,
            queryFn: getCurrentStudySession,
            staleTime: 0,
          })
          if (currentSession.session?.id) {
            const userId = captureApiSession().userId
            const detachKey = `mnemox.study-detach:${userId}:${currentSession.session.id}:${convId}`
            // Persist a first-message opt-out against the newly created conversation.
            if (opts.excludeStudySession) sessionStorage.setItem(detachKey, '1')
            if (!opts.excludeStudySession && sessionStorage.getItem(detachKey) !== '1') {
              activeSessionId = currentSession.session.id
            }
          }
        } catch {
          // Do not block chat when the learning-session status is unavailable.
        }
      }
      if (!alive()) return false
      await sendMessageStream({
        message: text,
        replaceReplyId: opts.replaceReplyId,
        conversationId: convId,
        materialIds: opts.materialIds,
        imageData: opts.images?.length ? opts.images : undefined,
        studySessionId: activeSessionId,
        chatMode: 'normal',
        skillId: opts.skillId,
        action: opts.action,
        providerName: opts.providerName,
        model: opts.model,
        reasoningEffort: opts.reasoningEffort,
        webSearchEnabled: opts.webSearch ?? true,
        webSearchMode: getStoredWebSearchMode(),
        webSearchProviderName: getStoredWebSearchProviderName(),
        signal: controller.signal,
        steerRedirect: opts.steerRedirect,
        callbacks: {
          onChunk: chunk => {
            if (alive()) {
              receivedStreamProgress = true
              markServerAccepted()
              textSmoother.push(chunk)
            }
          },
          onTitleUpdated: (nextTitle, updatedConvId) => {
            if (!alive()) return
            markServerAccepted()
            if (attached() && (!updatedConvId || convRef.current === updatedConvId)) {
              setConversationTitle(nextTitle)
            }
            void qc.invalidateQueries({ queryKey: ['conversations'] })
          },
          onTurnMetrics: metrics => {
            if (alive() && metrics.elapsed_ms > 0) {
              serverElapsedMs = metrics.elapsed_ms
            }
          },
          onDone: () => {
            if (!alive()) return
            const run = bgEntry?.execution?.status
            delivered = run !== 'interrupted' && (run !== 'failed' || explicitActionFailed)
            finish(delivered ? 'completed' : 'interrupted')
          },
          onActionResult: result => {
            if (alive()) explicitActionFailed = result.status === 'not_delivered'
          },
          onErrorDetail: meta => {
            if (alive()) lastErrorMeta = meta
          },
          onError: error => finish('interrupted', error, lastErrorMeta),
          onUiBlockCreated: event => {
            if (!alive() || event.conversation_id !== convId || event.turn_id !== turnId) return
            receivedStreamProgress = true
            markServerAccepted()
            if (event.message_id && Number.isSafeInteger(event.message_id)) blockMessageId ??= event.message_id
            createdBlocks.set(event.block_id, { kind: event.kind, block_id: event.block_id })
          },
          onQuestionCardAvailable: event => {
            if (!alive() || event.conversation_id !== convId || event.turn_id !== turnId) return
            questionMessageId ??= event.message_id
          },
          onRoadmapDraftReady: event => {
            if (!alive() || event.turn_id !== turnId) return
            roadmapPath = roadmapPreview(event.preview_path) ?? roadmapPath
          },
          onActionProgress: actionProgress => {
            if (!alive()) return
            receivedStreamProgress = true
            if (bgEntry) {
              bgEntry.turn = { ...bgEntry.turn, actionProgress }
            }
            if (attached()) setTurn(t => ({ ...t, actionProgress }))
            else syncBg()
          },
          onMaterialsDetected: materials => {
            if (!alive()) return
            if (bgEntry) {
              bgEntry.consulted = { ...bgEntry.consulted, materials }
              bgEntry.turn = { ...bgEntry.turn, materials }
            }
            if (attached()) {
              consultedRef.current = { ...consultedRef.current, materials }
              setTurn(t => ({ ...t, materials }))
            } else {
              syncBg()
            }
          },
          onMemoryIndicators: memories => {
            if (!alive()) return
            if (bgEntry) {
              bgEntry.consulted = { ...bgEntry.consulted, memories }
              bgEntry.turn = { ...bgEntry.turn, memories }
            }
            if (attached()) {
              consultedRef.current = { ...consultedRef.current, memories }
              setTurn(t => ({ ...t, memories }))
            } else {
              syncBg()
            }
          },
          onNoteContextIndicators: notes => {
            if (!alive()) return
            if (bgEntry) {
              bgEntry.consulted = { ...bgEntry.consulted, notes }
              bgEntry.turn = { ...bgEntry.turn, notes }
            }
            if (attached()) {
              consultedRef.current = { ...consultedRef.current, notes }
              setTurn(t => ({ ...t, notes }))
            } else {
              syncBg()
            }
          },
          onWebSearchResults: web => {
            if (!alive()) return
            if (bgEntry) {
              bgEntry.consulted = { ...bgEntry.consulted, web }
              bgEntry.turn = { ...bgEntry.turn, web }
            }
            if (attached()) {
              consultedRef.current = { ...consultedRef.current, web }
              setTurn(t => ({ ...t, web }))
            } else {
              syncBg()
            }
          },
          onWebSearchNotice: notice => {
            if (!alive()) return
            if (bgEntry) {
              bgEntry.consulted = { ...bgEntry.consulted, notice }
              bgEntry.turn = { ...bgEntry.turn, notice }
            }
            if (attached()) {
              consultedRef.current = { ...consultedRef.current, notice }
              setTurn(t => ({ ...t, notice }))
            } else {
              syncBg()
            }
          },
          onToolProcess: event => {
            if (!alive()) return
            textSmoother.flush()
            if (bgEntry) {
              if (event.type === 'loop_stopped') {
                bgEntry.stopReason = event.reason
              } else if (['tool_call_started', 'tool_call_finished', 'tool_call_failed'].includes(event.type)) {
                bgEntry.process = mergeToolExecutionStep(bgEntry.process, event)
                bgEntry.timeline = upsertTimelineTool(bgEntry.timeline, event)
              }
              bgEntry.turn = {
                ...bgEntry.turn,
                actionProgress: undefined,
                process: [...bgEntry.process],
                timeline: [...bgEntry.timeline],
                stopReason: bgEntry.stopReason,
              }
            }
            if (attached()) {
              if (bgEntry) {
                processRef.current = [...bgEntry.process]
                timelineRef.current = [...bgEntry.timeline]
                stopReasonRef.current = bgEntry.stopReason
              }
              setTurn(t => ({
                ...t,
                actionProgress: undefined,
                process: [...processRef.current],
                timeline: [...timelineRef.current],
                stopReason: stopReasonRef.current,
              }))
            } else {
              syncBg()
            }
          },
          onDraftCreated: draft => {
            if (!alive()) return
            if (bgEntry) {
              bgEntry.drafts = [...bgEntry.drafts.filter(d => d.id !== draft.id), draft]
              bgEntry.turn = { ...bgEntry.turn, drafts: [...bgEntry.drafts] }
            }
            if (attached()) {
              draftsRef.current = bgEntry ? [...bgEntry.drafts] : [...draftsRef.current.filter(d => d.id !== draft.id), draft]
              setTurn(t => ({ ...t, drafts: [...draftsRef.current] }))
            } else {
              syncBg()
            }
          },
          onMemoryCreated: memory => {
            if (!alive()) return
            void qc.invalidateQueries({ queryKey: ['memories'] })
            if (attached()) {
              if (memory.status === 'auto_remembered') {
                toast.success(`已记住：${memory.value}`)
              } else if (memory.status === 'needs_confirmation') {
                toast.info(`记忆待确认：${memory.value}`)
              }
            }
          },
          onStudySession: linked => {
            if (!alive()) return
            if (!linked || linked.id !== activeSessionId) {
              void qc.invalidateQueries({ queryKey: qk.currentStudySession })
            }
          },
          onTurnId: id => {
            turnId = id
            receivedStreamProgress = true
            markServerAccepted()
            if (bgEntry) bgEntry.turnId = id
            if (attached()) activeTurnIdRef.current = id
            if (opts.openingProbe && convId && opts.openingProbe.hook_id && !opts.openingProbe.hook_id.startsWith('chk:note_diag:') && opts.openingProbe.user_answer.trim()) {
              void recordOpeningProbeAnswer({
                ...opts.openingProbe,
                conversation_id: convId,
                turn_id: id,
              }).then(res => {
                if (res?.ok && !scope.signal.aborted) {
                  void qc.invalidateQueries({ queryKey: ['coach', 'focus'] })
                  void qc.invalidateQueries({ queryKey: qk.coachNudges })
                }
              })
            }
          },
          onExecutionEvent: (event: AgentExecutionEvent) => {
            if (!alive()) return
            receivedStreamProgress = true
            const nextExec = applyExecutionEvent(bgEntry ? bgEntry.execution : executionRef.current, event)
            if (bgEntry) {
              bgEntry.execution = nextExec
              bgEntry.turn = { ...bgEntry.turn, execution: nextExec }
            }
            if (attached()) {
              executionRef.current = nextExec
              setTurn(t => ({ ...t, execution: executionRef.current }))
            } else {
              syncBg()
            }
          },
          onSteerApplied: event => {
            if (!alive()) return
            textSmoother.flush()
            const msg = event.message.trim()
            if (!msg) return
            const step: ToolProcessEntry = {
              call_id: `steer-${event.round ?? Date.now()}-${(bgEntry ? bgEntry.process : processRef.current).length}`,
              tool: 'user_steer',
              label: '实时插队纠偏',
              status: 'ok',
              summary: msg,
              round: event.round,
            }
            if (bgEntry) {
              bgEntry.process = [...bgEntry.process, step]
              bgEntry.timeline = appendTimelineStep(bgEntry.timeline, step)
              bgEntry.turn = {
                ...bgEntry.turn,
                process: [...bgEntry.process],
                timeline: [...bgEntry.timeline],
                pendingSteers: (bgEntry.turn.pendingSteers ?? []).filter(item => item !== msg),
                appliedSteers: [...(bgEntry.turn.appliedSteers ?? []), msg],
              }
            }
            if (attached()) {
              if (bgEntry) {
                processRef.current = [...bgEntry.process]
                timelineRef.current = [...bgEntry.timeline]
              }
              setTurn(t => ({
                ...t,
                process: [...processRef.current],
                timeline: [...timelineRef.current],
                pendingSteers: (t.pendingSteers ?? []).filter(item => item !== msg),
                appliedSteers: [...(t.appliedSteers ?? []), msg],
              }))
            } else {
              syncBg()
            }
          },
          onThinkingDelta: thinkingText => {
            if (!alive()) return
            textSmoother.flush()
            if (bgEntry) {
              bgEntry.timeline = appendTimelineThinking(bgEntry.timeline, thinkingText)
              bgEntry.turn = { ...bgEntry.turn, actionProgress: undefined, timeline: [...bgEntry.timeline] }
            }
            if (attached()) {
              timelineRef.current = bgEntry ? [...bgEntry.timeline] : appendTimelineThinking(timelineRef.current, thinkingText)
              setTurn(t => ({ ...t, actionProgress: undefined, timeline: [...timelineRef.current] }))
            } else {
              syncBg()
            }
          },
          onPomodoroStarted: pomodoro => {
            if (!alive()) return
            usePomodoroStore.getState().syncStartedFromCoach(pomodoro)
            if (attached()) {
              const mins = Math.max(1, Math.round(Number(pomodoro.duration) || 25))
              toast.success(`已开启 ${mins} 分钟专注：${pomodoro.task_name}`)
            }
          },
        },
      })
    } catch (error) {
      finish('interrupted', modelRequestError(error))
    } finally {
      if (verifyReplacementNeeded && activeConvId != null && original && !scope.signal.aborted) {
        try {
          const saved = await getConversation(activeConvId)
          if (!scope.signal.aborted) {
            const mapped = saved.messages.map(fromHistory)
            const originalIds = new Set(original.map(m => m.id).filter((id): id is number => id != null))
            const committed = mapped.some(
              m => m.role === 'assistant'
                && ((turnId && m.turn_id === turnId)
                  || (m.id != null && m.id !== opts.replaceReplyId && !originalIds.has(m.id))),
            )
            if (committed) {
              delivered = true
              if (bgEntry) {
                bgEntry.finished = true
                bgEntry.finalMessages = mapped
                bgEntry.streaming = ''
                bgEntry.turn = EMPTY_CTX
                notifyBackgroundStream(bgEntry)
              }
              if (attached()) {
                messagesRef.current = mapped
                setMessages(mapped)
                setStreaming('')
                setTurn(EMPTY_CTX)
                setFailedEdit(null)
              }
              refreshLists()
            } else {
              if (bgEntry) {
                bgEntry.finished = true
                bgEntry.finalMessages = original
                bgEntry.streaming = ''
                bgEntry.turn = EMPTY_CTX
                notifyBackgroundStream(bgEntry)
              }
              if (attached()) {
                messagesRef.current = original
                setMessages(original)
                setStreaming('')
                setTurn(EMPTY_CTX)
                if (opts.editedIndex !== undefined) setFailedEdit({ index: opts.editedIndex, text })
                toast.warning(tr('未能替换回答，已保留原对话'))
              }
            }
          }
        } catch {
          const uncertain: ChatMessage[] = [...(bgEntry?.outgoing ?? messagesRef.current), {
            role: 'assistant',
            content: acc,
            turn_id: turnId,
            status: 'interrupted',
            failure: tr('连接中断，暂无法确认替换是否已保存，请联网后刷新核对'),
          }]
          if (bgEntry) {
            bgEntry.finished = true
            bgEntry.finalMessages = uncertain
            bgEntry.streaming = ''
            bgEntry.turn = EMPTY_CTX
            notifyBackgroundStream(bgEntry)
          }
          if (attached()) {
            messagesRef.current = uncertain
            setMessages(uncertain)
            setStreaming('')
            setTurn(EMPTY_CTX)
            toast.warning(tr('连接中断，暂无法确认替换是否已保存，请联网后刷新核对'))
          }
        } finally {
          if (bgEntry) removeBackgroundStream(bgEntry.conversationId, bgEntry)
          if (attached()) {
            busyRef.current = false
            setBusy(false)
            sendingRef.current = false
            abortRef.current = null
          }
        }
      }
      releaseIfSessionAborted()
    }
    return delivered
    })()
    streamPromiseRef.current = run
    if (opts.conversationId != null) {
      const existing = getBackgroundStream(opts.conversationId)
      if (existing) existing.promise = run
    }
    void run.finally(() => {
      if (streamPromiseRef.current === run) streamPromiseRef.current = null
    })
    return run
  }, [ensureConversation, navigate, qc, refreshLists, updatePaused])

  /** Every composer turn goes to chat. Only its server receipts can offer a draft. */
  const send = useCallback(async (text: string, opts: SendOptions = {}, waitForDelivery = false): Promise<boolean> => {
    const clean = text.trim()
    if (!clean || loadingRef.current || busyRef.current || writeBusyRef.current || sendingRef.current) return false
    sendingRef.current = true
    let handedOff = false
    const scope = captureApiSession()
    const requestedConversation = convRef.current
    try {
      recordCoachActivity(scope.userId)
      if (!mounted.current || scope.signal.aborted || convRef.current !== requestedConversation) return false
      handedOff = true
      const delivery = stream(clean, opts)
      if (waitForDelivery) return await delivery
      void delivery
      return true
    } finally {
      if (!handedOff && (convRef.current === requestedConversation || scope.signal.aborted)) {
        sendingRef.current = false
      }
    }
  }, [stream])

  const sendDraft = useCallback((text: string, opts: SendOptions) => send(text, opts, false), [send])

  const drainNextQueued = useCallback(() => {
    if (!mounted.current || loadingRef.current || busyRef.current || writeBusyRef.current || sendingRef.current) return
    const key = convKey(convRef.current)
    if (pausedRef.current[key]) return
    const list = queuesRef.current[key]
    if (!list?.length) return
    const [next, ...rest] = list
    updateQueues(prev => ({ ...prev, [key]: rest }))
    const resolvedOpts = hasStoredChatModelOverride()
      ? { ...next.opts, ...getStoredChatModelSelection() }
      : next.opts
    void send(next.text, resolvedOpts, false)
  }, [send, updateQueues])

  drainNextRef.current = drainNextQueued

  const enqueue = useCallback((text: string, opts: SendOptions = {}): boolean => {
    const clean = text.trim()
    if (!clean) return false
    const key = convKey(convRef.current)
    const canSendNow =
      !loadingConversation &&
      !busy &&
      !writeBusy &&
      !sendingRef.current &&
      !pausedRef.current[key] &&
      (queuesRef.current[key]?.length ?? 0) === 0
    if (canSendNow) {
      void send(clean, opts, false)
      return true
    }
    const item: QueuedMessage = {
      id: typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      text: clean,
      opts,
      createdAt: Date.now(),
    }
    updateQueues(prev => ({ ...prev, [key]: [...(prev[key] ?? []), item] }))
    return true
  }, [busy, loadingConversation, send, updateQueues, writeBusy])

  const removeQueued = useCallback((id: string) => {
    const key = convKey(convRef.current)
    updateQueues(prev => {
      const nextList = (prev[key] ?? []).filter(item => item.id !== id)
      if (nextList.length === 0 && pausedRef.current[key]) {
        updatePaused(p => ({ ...p, [key]: false }))
      }
      return { ...prev, [key]: nextList }
    })
  }, [updatePaused, updateQueues])

  const promoteQueued = useCallback((id: string) => {
    const key = convKey(convRef.current)
    updateQueues(prev => {
      const list = prev[key] ?? []
      const idx = list.findIndex(item => item.id === id)
      if (idx <= 0) return prev
      const nextList = [list[idx], ...list.slice(0, idx), ...list.slice(idx + 1)]
      return { ...prev, [key]: nextList }
    })
  }, [updateQueues])

  const clearQueue = useCallback(() => {
    const key = convKey(convRef.current)
    updateQueues(prev => ({ ...prev, [key]: [] }))
    updatePaused(prev => ({ ...prev, [key]: false }))
  }, [updatePaused, updateQueues])

  const resumeQueue = useCallback(() => {
    const key = convKey(convRef.current)
    updatePaused(prev => ({ ...prev, [key]: false }))
    window.setTimeout(() => drainNextRef.current(), 0)
  }, [updatePaused])

  const steer = useCallback(async (text: string, opts: SendOptions = {}): Promise<boolean> => {
    const clean = text.trim()
    if (!clean) return false
    const targetConvId = convRef.current
    const key = convKey(targetConvId)
    if (!busyRef.current && !sendingRef.current && !writeBusyRef.current) {
      updatePaused(prev => ({ ...prev, [key]: false }))
      return send(clean, opts, false)
    }
    // Phase A: try true mid-loop steering while backend tool loop is active (preserves all tool results).
    const activeTurnId = activeTurnIdRef.current
    if (activeTurnId && !opts.images?.length && !opts.skillId && !opts.action) {
      try {
        const result = await steerActiveTurn(activeTurnId, clean, targetConvId)
        if (!mounted.current || convRef.current !== targetConvId) return false
        if (result.accepted && result.mode === 'mid_loop') {
          setTurn(t => ({ ...t, pendingSteers: [...(t.pendingSteers ?? []), clean] }))
          return true
        }
      } catch {
        if (!mounted.current || convRef.current !== targetConvId) return false
      }
    }
    // Re-check after Phase A: if the stream naturally finished while awaiting steerActiveTurn, send directly.
    if (!busyRef.current && !sendingRef.current && !abortRef.current) {
      if (!writeBusyRef.current) {
        updatePaused(prev => ({ ...prev, [key]: false }))
        return send(clean, opts, false)
      }
    }
    // Phase B: model is already streaming visible text (or non-tool stream) -> soft-interrupt & redirect.
    if (abortRef.current) {
      const inflight = streamPromiseRef.current
      softSteerAbortRef.current = true
      const bg = getBackgroundStream(targetConvId)
      if (bg && bg.controller === abortRef.current) bg.softSteerAbort = true
      abortRef.current.abort()
      // Wait for the aborted stream to settle (with a bounded timeout) so server history commits cleanly.
      if (inflight) {
        let timer = 0
        await Promise.race([
          inflight.catch(() => undefined),
          new Promise<void>(resolve => { timer = window.setTimeout(resolve, 2000) }),
        ]).finally(() => window.clearTimeout(timer))
      }
      if (!mounted.current || convRef.current !== targetConvId) return false
      updatePaused(prev => ({ ...prev, [key]: false }))
      return send(clean, { ...opts, steerRedirect: true }, false)
    }
    // Pre-stream setup still in flight: place at very front of queue so it runs immediately next.
    const urgentItem: QueuedMessage = {
      id: typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
        ? crypto.randomUUID()
        : `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      text: clean,
      opts: { ...opts, steerRedirect: true },
      createdAt: Date.now(),
    }
    updatePaused(prev => ({ ...prev, [key]: false }))
    updateQueues(prev => ({ ...prev, [key]: [urgentItem, ...(prev[key] ?? [])] }))
    return true
  }, [send, updatePaused, updateQueues])

  const steerQueued = useCallback(async (id: string): Promise<boolean> => {
    const key = convKey(convRef.current)
    const target = (queuesRef.current[key] ?? []).find(item => item.id === id)
    if (!target) return false
    updateQueues(prev => ({ ...prev, [key]: (prev[key] ?? []).filter(item => item.id !== id) }))
    updatePaused(prev => ({ ...prev, [key]: false }))
    const resolvedOpts = hasStoredChatModelOverride()
      ? { ...target.opts, ...getStoredChatModelSelection() }
      : target.opts
    return steer(target.text, resolvedOpts)
  }, [steer, updatePaused, updateQueues])

  const stop = useCallback(() => {
    softSteerAbortRef.current = false
    const bg = getBackgroundStream(convRef.current)
    if (bg && bg.controller === abortRef.current) bg.softSteerAbort = false
    abortRef.current?.abort()
  }, [])

  const fork = useCallback(async (upToIndex: number, title: string) => {
    const id = convRef.current
    if (!id) {
      toast.warning('先发送一轮消息，再从这里创建分支')
      return null
    }
    const f = await forkConversation(id, { title, up_to_index: upToIndex })
    convRef.current = f.id
    navigate(getConversationPath(f.id))
    void qc.invalidateQueries({ queryKey: ['conversations'] })
    return f
  }, [navigate, qc])

  const branchAt = useCallback(async (index: number) => {
    try {
      const f = await fork(index, buildBranchTitle(conversationTitle, messagesRef.current[index]?.content ?? ''))
      if (f) toast.success('已创建对话分支', { description: '新的分支从这条回答之后继续。' })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '创建对话分支失败')
    }
  }, [fork, conversationTitle])

  const resend = useCallback(async (
    index: number,
    edited: string | undefined,
    overrideOpts?: Pick<SendOptions, 'providerName' | 'model' | 'webSearch' | 'materialIds' | 'excludeStudySession'>,
  ) => {
    if (loadingRef.current || busyRef.current || writeBusyRef.current || sendingRef.current) return
    const list = messagesRef.current
    const user = list[index]
    const prompt = edited?.trim() ?? user?.content
    if (!prompt || user?.role !== 'user') return
    const reply = list[index + 1]
    const scope = captureApiSession()
    const requestedConvId = convRef.current
    const prevTitle = conversationTitle
    const prevBinding = conversationBinding
    sendingRef.current = true
    let handedOff = false
    try {
      let targetConvId = requestedConvId ?? undefined
      let replaceReplyId: number | undefined
      let prefix = list.slice(0, index)
      let createdEmptyBranchId: number | undefined
      const current = () => mounted.current && !scope.signal.aborted && convRef.current === requestedConvId
      const shouldBranch = Boolean(
        targetConvId && (index + 2 !== list.length || reply?.role !== 'assistant' || hasSubmittedQuestionSet(reply)),
      )
      if (targetConvId && shouldBranch) {
        const branchTitle = buildBranchTitle(prevTitle, prompt)
        const branch = await forkConversation(targetConvId, { title: branchTitle, up_to_index: index - 1 })
        if (!current()) return
        // The fork has its own block/message IDs. Never act on the parent's IDs.
        if (prefix.length) prefix = (await getConversation(branch.id)).messages.map(fromHistory)
        else createdEmptyBranchId = branch.id
        if (!current()) return
        targetConvId = branch.id
        convRef.current = branch.id
        skipNextLoadIdRef.current = branch.id
        setConversationTitle(branch.title)
        setConversationBinding({ materialId: branch.material_id ?? null, chapterId: branch.chapter_id ?? null,
          studyMode: branch.study_mode ?? null })
        if (optionsRef.current.embedded) optionsRef.current.onConversationCreated?.(branch.id)
        else navigate(getConversationPath(branch.id))
        refreshLists()
        toast.info(tr('已保留原对话，从这里新开分支'))
      } else if (targetConvId && reply) {
        replaceReplyId = reply.id
        if (!replaceReplyId) {
          // A rejected preflight can exist only in the browser; never guess a
          // database row by its position or remove an unrelated newer turn.
          const saved = (await getConversation(targetConvId)).messages
          if (!current()) return
          const last = saved.at(-1)
          if (reply.turn_id && last?.role === 'assistant' && reply.turn_id === last.turn_id) {
            replaceReplyId = last.id
          } else if (saved.length !== index || reply.status === 'completed') {
            throw new Error(tr('对话记录已修改，请重新发送。'))
          }
        }
      }
      handedOff = true
      const currentModel = getStoredChatModelSelection()
      const ok = await stream(prompt, {
        conversationId: targetConvId,
        replaceReplyId,
        replace: prefix,
        editedIndex: edited !== undefined ? index : undefined,
        images: user.image_data,
        webSearch: readStoredChatWebSearch(),
        reasoningEffort: readStoredReasoningEffort(),
        providerName: currentModel.providerName,
        model: currentModel.model,
        ...overrideOpts,
        ...(edited === undefined ? user.retry_action : {}),
      })
      // Clean up a brand-new empty branch created for this turn if the first send never persisted.
      if (!ok && createdEmptyBranchId && requestedConvId != null && !scope.signal.aborted) {
        try {
          const check = await getConversation(createdEmptyBranchId)
          if (check.messages.length === 0) {
            await apiFetch(`/api/conversations/${createdEmptyBranchId}`, { method: 'DELETE', quiet: true })
            if (mounted.current && convRef.current === createdEmptyBranchId) {
              convRef.current = requestedConvId
              skipNextLoadIdRef.current = requestedConvId
              messagesRef.current = list
              setMessages(list)
              setConversationTitle(prevTitle)
              setConversationBinding(prevBinding)
              if (edited !== undefined) setFailedEdit({ index, text: prompt })
              if (optionsRef.current.embedded) optionsRef.current.onConversationCreated?.(requestedConvId)
              else navigate(getConversationPath(requestedConvId), { replace: true })
            }
            refreshLists()
          }
        } catch {
          // Keep the branch visible if verification or cleanup fails.
        }
      }
    } catch (err) {
      if (mounted.current && !scope.signal.aborted) {
        toast.error(err instanceof Error ? err.message : '重新生成失败，请稍后重试')
      }
    } finally {
      if (!handedOff && (convRef.current === requestedConvId || scope.signal.aborted)) {
        sendingRef.current = false
      }
    }
  }, [stream, navigate, refreshLists, conversationTitle, conversationBinding])

  const regenerate = useCallback(async (
    assistantIndex: number,
    overrideOpts?: Pick<SendOptions, 'providerName' | 'model' | 'webSearch' | 'materialIds' | 'excludeStudySession'>,
  ) => {
    const list = messagesRef.current
    if (list[assistantIndex]?.role !== 'assistant') return
    for (let i = assistantIndex - 1; i >= 0; i--) {
      if (list[i].role === 'user') return resend(i, undefined, overrideOpts)
    }
  }, [resend])

  const editAndResend = useCallback(async (
    index: number,
    next: string,
    overrideOpts?: Pick<SendOptions, 'providerName' | 'model' | 'webSearch' | 'materialIds' | 'excludeStudySession'>,
  ) => {
    return resend(index, next, overrideOpts)
  }, [resend])

  /** Confirm the agent write draft: only now is anything written. */
  const confirmWrite = useCallback(async (draft: AgentWriteDraftResponse, projectId?: number | null) => {
    if (writeBusyRef.current) return
    const opId = ++writeOpRef.current
    writeBusyRef.current = true
    setWriteBusy(true)
    const scope = captureApiSession()
    const requestedConvId = convRef.current
    const active = () => mounted.current && !scope.signal.aborted
    try {
      const result = await executeAgentWrite(draft.intent, draft.draft)
      if (!active()) return
      void syncEngine.syncAll()
      void qc.invalidateQueries({ queryKey: qk.dashboard })
      toast.success(result.message || '已写入', {
        actions: result.route ? [{ label: '查看', onClick: () => navigate(result.route!) }] : undefined,
      })
      if (convRef.current !== requestedConvId) {
        refreshLists()
        return
      }
      const userEntry: ChatMessage = { role: 'user', content: writeDraft?.source || draft.summary || '' }
      const assistantEntry: ChatMessage = {
        role: 'assistant',
        content: result.message || (draft.intent === 'create_note' ? '已创建笔记。' : '已创建任务。'),
      }
      const isNew = convRef.current === null
      const convId = await ensureConversation(projectId, undefined, true)
      try {
        await appendConversationMessages(convId, [userEntry, assistantEntry])
      } catch (appendErr) {
        if (isNew && convRef.current === convId) convRef.current = null
        throw appendErr
      }
      if (!active() || convRef.current !== convId) return
      const nextMessages = [...messagesRef.current, userEntry, assistantEntry]
      messagesRef.current = nextMessages
      setMessages(nextMessages)
      setWriteDraft(null)
      if (isNew) {
        skipNextLoadIdRef.current = convId
        if (optionsRef.current.embedded) {
          optionsRef.current.onConversationCreated?.(convId)
        } else {
          navigate(getConversationPath(convId), { replace: true })
        }
      }
      refreshLists()
    } catch (err) {
      if (active()) {
        toast.error(err instanceof Error ? err.message : '写入失败，请检查草案后重试')
      }
    } finally {
      if (writeOpRef.current === opId) {
        writeBusyRef.current = false
        if (mounted.current) setWriteBusy(false)
      }
    }
  }, [ensureConversation, navigate, qc, refreshLists, writeDraft])

  const cancelWrite = useCallback(() => {
    setWriteDraft(null)
  }, [])

  const refreshConversation = useCallback(async () => {
    const id = convRef.current
    if (!id || busyRef.current) return
    const before = messagesRef.current
    const scope = captureApiSession()
    const detail = await getConversation(id)
    if (!mounted.current || scope.signal.aborted || convRef.current !== id || busyRef.current || messagesRef.current !== before) return
    setConversationTitle(detail.title?.trim() || null)
    setQuestionSetConversationId(detail.question_sets_available ? id : null)
    messagesRef.current = detail.messages.map(fromHistory)
    setMessages(messagesRef.current)
    refreshLists()
  }, [refreshLists])

  const selectVariant = useCallback(async (messageIndex: number, targetMessageId: number) => {
    const convId = convRef.current
    if (!convId || busyRef.current || loadingRef.current) return
    const prevMessages = messagesRef.current
    const msg = prevMessages[messageIndex]
    const chosen = msg?.variants?.find(v => v.id === targetMessageId)
    if (!msg || !chosen || msg.id === targetMessageId) return

    const opId = ++variantSwitchSeqRef.current
    const scope = captureApiSession()
    const merged: ChatMessage = {
      ...msg,
      id: chosen.id,
      content: chosen.content,
      status: chosen.status,
      turn_id: chosen.turn_id,
      ui_blocks: chosen.ui_blocks,
      process: chosen.process,
      timeline: chosen.timeline,
      consulted: chosen.consulted,
      stop_reason: chosen.stop_reason,
      memory_events: chosen.memory_events,
      drafts: chosen.drafts,
      roadmap_preview_path: roadmapPreview(chosen.roadmap_preview_path),
      failure: undefined,
      failure_provider: undefined,
      failure_model: undefined,
      execution: undefined,
      elapsed_ms: undefined,
      block_sync: undefined,
      question_card_available: undefined,
      variant_index: chosen.variant_index,
      variants: msg.variants?.map(v => ({ ...v, is_active: v.id === chosen.id })),
    }
    const nextMessages = [...prevMessages]
    nextMessages[messageIndex] = merged
    messagesRef.current = nextMessages
    setMessages(nextMessages)

    try {
      await selectMessageVariant(convId, targetMessageId)
    } catch {
      if (
        mounted.current
        && !scope.signal.aborted
        && convRef.current === convId
        && variantSwitchSeqRef.current === opId
      ) {
        messagesRef.current = prevMessages
        setMessages(prevMessages)
        toast.error(tr('切换回答版本失败，请稍后重试'))
      }
    }
  }, [])

  const activeKey = convKey(conversationId)
  const queue = queuesByKey[activeKey] ?? []
  const queuePaused = Boolean(pausedByKey[activeKey])

  return {
    messages,
    conversationTitle,
    conversationBinding,
    loadingConversation,
    streaming,
    busy,
    turn,
    queue,
    queuePaused,
    send,
    sendDraft,
    enqueue,
    steer,
    steerQueued,
    removeQueued,
    promoteQueued,
    clearQueue,
    resumeQueue,
    stop,
    branchAt,
    regenerate,
    selectVariant,
    editAndResend,
    writeDraft,
    setWriteDraft,
    writeBusy,
    confirmWrite,
    cancelWrite,
    refreshConversation,
    convertQuestionCard,
    readBlocks,
    recoverablePrompt,
    dismissRecoverablePrompt,
    failedEdit,
    questionSetsAvailable: conversationId != null && questionSetConversationId === conversationId,
  }
}
