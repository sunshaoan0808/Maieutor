import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { modelRequestError } from '../../services/modelFailure'
import { toast } from '../../ui'
import {
  sendMessageStream,
  steerActiveTurn,
  type ChatMessage,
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
} from '../../services/conversationApi'
import { getConversationPath } from '../../services/conversationRoute'
import { draftAgentWrite, executeAgentWrite, type AgentWriteDraftResponse } from '../../services/agentApi'
import { detectCoachChatEvent, evaluateCoach } from '../../services/coachApi'
import { getStoredWebSearchMode, getStoredWebSearchProviderName } from '../../services/aiSettingsApi'
import { apiFetch } from '../../services/apiClient'
import { syncEngine } from '../../sync/SyncEngine'
import { captureApiSession } from '../../services/sessionScope'
import { qk } from '../../app/queryClient'
import { recordCoachActivity } from './coachActivity'
import { applyExecutionEvent, interruptExecutionRun, mergeToolExecutionStep, type ExecutionRunState } from './executionRun'
import { getCurrentStudySession } from '../../services/studySessionApi'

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

const WRITE_TRIGGERS = [
  '记个笔记', '记一条笔记', '记一个笔记', '记个灵感', '记一个灵感', '记录一下', '写入笔记', '存到笔记', '保存到笔记', '记到笔记', '记进笔记', '突然有个想法', '临时有个想法', '有个想法', '有一个想法', '我想到',
  '今天的任务', '今天任务', '今日任务', '今天的计划', '今天计划', '今日计划', '今天待办', '今日待办', '加入今天计划', '加到今天计划', '写到今天计划', '安排到今天',
  '创建任务', '添加任务', '加入任务', '安排任务', '制定任务', '拆成任务', '拆成子任务', '拆解任务', '生成任务', '做成任务', '目标是', '我的目标', '接下来我要', '接下来我的目标',
  'create a note', 'make a note', 'save as a note', 'add to my notes', 'remember this',
  'add to today', 'add to tomorrow', 'plan for', 'make a plan', 'create a task', 'add a task', 'create a goal', 'my goal is', 'remind me',
]
export const shouldCheckAgentWrite = (text: string) => WRITE_TRIGGERS.some(t => text.toLocaleLowerCase().includes(t))

/** The server is the source of truth for an active learning session. */
export interface SendOptions {
  excludeStudySession?: boolean
  images?: string[]
  materialIds?: number[]
  providerName?: string
  model?: string
  webSearch?: boolean
  projectId?: number | null
  skillId?: string
  steerRedirect?: boolean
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

export function useChatController(conversationId: number | null, options: ChatControllerOptions = {}) {
  const navigate = useNavigate()
  const navigateRef = useRef(navigate)
  navigateRef.current = navigate
  const optionsRef = useRef(options)
  optionsRef.current = options
  const qc = useQueryClient()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [conversationTitle, setConversationTitle] = useState<string | null>(null)
  const [loadingConversation, setLoadingConversation] = useState(false)
  const [streaming, setStreaming] = useState('')
  const [busy, setBusy] = useState(false)
  const [turn, setTurn] = useState<TurnContext>(EMPTY_CTX)
  const [writeDraft, setWriteDraft] = useState<AgentWriteDraftResponse | null>(null)
  const [writeSource, setWriteSource] = useState('')
  const [writeBusy, setWriteBusy] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const streamPromiseRef = useRef<Promise<boolean> | null>(null)
  const skipNextLoadIdRef = useRef<number | null>(null)
  const writeOpRef = useRef(0)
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
  const mounted = useRef(true)
  const convRef = useRef<number | null>(conversationId)
  const messagesRef = useRef<ChatMessage[]>([])
  const processRef = useRef<ToolProcessEntry[]>([])
  const timelineRef = useRef<TurnTimelineItem[]>([])
  const executionRef = useRef<ExecutionRunState | undefined>()
  const stopReasonRef = useRef<string | undefined>()
  const draftsRef = useRef<ChatActionDraft[]>([])
  const consultedRef = useRef<ConsultedSources>({ materials: [], notes: [], memories: [], web: [] })
  messagesRef.current = messages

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
      const controller = abortRef.current
      abortRef.current = null
      controller?.abort()
    }
  }, [])

  // Load the routed conversation.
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
    const previous = abortRef.current
    abortRef.current = null
    streamPromiseRef.current = null
    previous?.abort()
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
    setWriteSource('')
    setWriteBusy(false)
    convRef.current = conversationId
    if (conversationId === null) {
      setMessages([])
      setConversationTitle(null)
      setTurn(EMPTY_CTX)
      return
    }
    let cancelled = false
    setLoadingConversation(true)
    getConversation(conversationId)
      .then(detail => {
        if (cancelled || (abortRef.current && convRef.current === conversationId)) return
        setConversationTitle(detail.title?.trim() || null)
        setQuestionSetConversationId(detail.question_sets_available ? conversationId : null)
        setMessages(detail.messages.map(m => ({ id: m.id, ui_blocks: m.ui_blocks, role: m.role, content: m.content, image_data: m.image_data || undefined, status: m.status, turn_id: m.turn_id, process: m.process, timeline: m.timeline, consulted: m.consulted, stop_reason: m.stop_reason, memory_events: m.memory_events, drafts: m.drafts })))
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
  ): Promise<number> => {
    if (convRef.current) return convRef.current
    const scope = captureApiSession()
    const before = convRef.current
    const conv = await createConversation({ ...(optionsRef.current.newTitle ? { title: optionsRef.current.newTitle } : {}), project_id: projectId ?? undefined })
    scope.assertActive()
    if (!mounted.current || convRef.current !== before || (controller && (abortRef.current !== controller || controller.signal.aborted))) throw new DOMException('会话已切换或生成已停止', 'AbortError')
    convRef.current = conv.id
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
    opts: SendOptions & { history?: ChatMessage[]; replace?: ChatMessage[]; conversationId?: number } = {},
  ): Promise<boolean> => {
    const run = (async (): Promise<boolean> => {
      const controller = new AbortController()
      const scope = captureApiSession()
      abortRef.current = controller
      sendingRef.current = true
      busyRef.current = true
      setBusy(true)
      setStreaming('')
      setTurn(EMPTY_CTX)
      processRef.current = []
      timelineRef.current = []
      executionRef.current = undefined
      stopReasonRef.current = undefined
      draftsRef.current = []
      consultedRef.current = { materials: [], notes: [], memories: [], web: [] }
      let acc = ''
      let delivered = false
      let turnId: string | undefined
      const user: ChatMessage = { role: 'user', content: text, image_data: opts.images?.length ? opts.images : undefined }
      const outgoing = [...(opts.replace ?? messagesRef.current), user]
      messagesRef.current = outgoing
      setMessages(outgoing)
      const current = () => mounted.current && abortRef.current === controller && !scope.signal.aborted
      const releaseIfSessionAborted = () => {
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
    const finish = (status: 'completed' | 'interrupted', error?: string) => {
      if (!current()) return
      const wasSoftSteer = softSteerAbortRef.current
      softSteerAbortRef.current = false
      activeTurnIdRef.current = null
      const needsAI = error === '__AI_NOT_CONFIGURED__'
      const replyStatus = needsAI ? 'needs_ai' as const : status
      const execution = status === 'interrupted' ? interruptExecutionRun(executionRef.current) : executionRef.current
      const process = processRef.current.map(step => status === 'interrupted' && step.status === 'running'
        ? { ...step, status: 'interrupted' } : step)
      const timeline = finalizeRunningThinking(timelineRef.current).map(item =>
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
        materials: [...(consultedRef.current.materials ?? [])],
        notes: [...(consultedRef.current.notes ?? [])],
        memories: [...(consultedRef.current.memories ?? [])],
        web: [...(consultedRef.current.web ?? [])],
        ...(consultedRef.current.notice ? { notice: consultedRef.current.notice } : {}),
      }
      const hasConsulted = Boolean(
        consultedSnapshot.materials?.length
        || consultedSnapshot.notes?.length
        || consultedSnapshot.memories?.length
        || consultedSnapshot.web?.length
        || consultedSnapshot.notice,
      )
      const failure = !needsAI && !controller.signal.aborted && !wasSoftSteer ? error : undefined
      const next = acc || (status === 'interrupted' && !wasSoftSteer) ? [...outgoing, {
        role: 'assistant' as const,
        content: acc,
        turn_id: turnId,
        status: replyStatus,
        failure,
        ...(failure ? { failure_provider: opts.providerName, failure_model: opts.model } : {}),
        process,
        ...(hasRichTimeline ? { timeline } : {}),
        ...(hasConsulted ? { consulted: consultedSnapshot } : {}),
        execution,
        stop_reason: stopReasonRef.current,
        drafts: [...draftsRef.current],
      }] : outgoing
      messagesRef.current = next
      setMessages(next)
      setStreaming('')
      busyRef.current = false
      setBusy(false)
      sendingRef.current = false
      abortRef.current = null
      refreshLists()
      void qc.invalidateQueries({ queryKey: ['coach', 'practice-feedback'] })
      void qc.invalidateQueries({ queryKey: ['learning'] })
      void qc.invalidateQueries({ queryKey: ['day-progress'] })
      void qc.invalidateQueries({ queryKey: ['learner'] })
      const key = convKey(convRef.current)
      if (wasSoftSteer) return
      if (controller.signal.aborted) {
        toast.info('已停止生成', { description: acc ? '已保留收到的内容。' : undefined })
      }
      if (status === 'interrupted') {
        if ((queuesRef.current[key]?.length ?? 0) > 0) {
          updatePaused(prev => ({ ...prev, [key]: true }))
        }
      } else if (status === 'completed') {
        if ((queuesRef.current[key]?.length ?? 0) > 0 && !pausedRef.current[key]) {
          window.setTimeout(() => drainNextRef.current(), 0)
        }
      }
    }
    controller.signal.addEventListener('abort', () => finish('interrupted', '生成已停止'), { once: true })
    try {
      const convId = opts.conversationId ?? (await ensureConversation(opts.projectId, controller))
      if (!current()) return false
      const coachEvent = !opts.replace ? detectCoachChatEvent(text) : null
      if (coachEvent) {
        void evaluateCoach({
          event: { event_type: coachEvent, source: 'chat', payload: { text, conversation_id: convId },
            severity: coachEvent === 'chat.frustration_detected' ? 'warning' : 'info',
            dedupe_key: `${coachEvent}:${convId}:${text.slice(0, 80)}` },
          include_memories: true,
        }).then(() => { if (current()) void qc.invalidateQueries({ queryKey: qk.coachNudges }) })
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
      if (!current()) return false
      await sendMessageStream({
        message: text,
        conversationId: convId,
        materialIds: opts.materialIds,
        imageData: opts.images?.length ? opts.images : undefined,
        studySessionId: activeSessionId,
        chatMode: 'normal',
        skillId: opts.skillId,
        providerName: opts.providerName,
        model: opts.model,
        webSearchEnabled: opts.webSearch ?? true,
        webSearchMode: getStoredWebSearchMode(),
        webSearchProviderName: getStoredWebSearchProviderName(),
        signal: controller.signal,
        steerRedirect: opts.steerRedirect,
        callbacks: {
          onChunk: chunk => {
            if (current()) {
              const lastItem = timelineRef.current[timelineRef.current.length - 1]
              if (lastItem?.type === 'tools' && acc && !acc.endsWith('\n') && !chunk.startsWith('\n')) {
                acc += '\n\n'
              }
              acc += chunk
              timelineRef.current = appendTimelineText(timelineRef.current, chunk)
              setStreaming(acc)
              setTurn(t => ({ ...t, timeline: [...timelineRef.current] }))
            }
          },
          onDone: () => {
            if (current()) delivered = true
            finish('completed')
          },
          onError: error => finish('interrupted', error),
          onMaterialsDetected: materials => {
            if (!current()) return
            consultedRef.current = { ...consultedRef.current, materials }
            setTurn(t => ({ ...t, materials }))
          },
          onMemoryIndicators: memories => {
            if (!current()) return
            consultedRef.current = { ...consultedRef.current, memories }
            setTurn(t => ({ ...t, memories }))
          },
          onNoteContextIndicators: notes => {
            if (!current()) return
            consultedRef.current = { ...consultedRef.current, notes }
            setTurn(t => ({ ...t, notes }))
          },
          onProgressFeedback: feedback => {
            if (current()) toast.evidence(`${feedback.emoji} 进度提醒`, {
              description: feedback.message, actions: [{ label: '查看', onClick: () => navigate('/roadmap?tab=materials') }],
            })
          },
          onWebSearchResults: web => {
            if (!current()) return
            consultedRef.current = { ...consultedRef.current, web }
            setTurn(t => ({ ...t, web }))
          },
          onWebSearchNotice: notice => {
            if (!current()) return
            consultedRef.current = { ...consultedRef.current, notice }
            setTurn(t => ({ ...t, notice }))
          },
          onToolProcess: event => {
            if (!current()) return
            if (event.type === 'loop_stopped') {
              stopReasonRef.current = event.reason
            } else if (['tool_call_started', 'tool_call_finished', 'tool_call_failed'].includes(event.type)) {
              processRef.current = mergeToolExecutionStep(processRef.current, event)
              timelineRef.current = upsertTimelineTool(timelineRef.current, event)
            }
            setTurn(t => ({
              ...t,
              process: [...processRef.current],
              timeline: [...timelineRef.current],
              stopReason: stopReasonRef.current,
            }))
          },
          onDraftCreated: draft => {
            if (!current()) return
            draftsRef.current = [...draftsRef.current.filter(d => d.id !== draft.id), draft]
            setTurn(t => ({ ...t, drafts: [...draftsRef.current] }))
          },
          onMemoryCreated: memory => {
            if (!current()) return
            void qc.invalidateQueries({ queryKey: ['memories'] })
            if (memory.status === 'auto_remembered') {
              toast.success(`已记住：${memory.value}`)
            } else if (memory.status === 'needs_confirmation') {
              toast.info(`记忆待确认：${memory.value}`)
            }
          },
          onStudySession: linked => {
            if (!current()) return
            if (!linked || linked.id !== activeSessionId) {
              void qc.invalidateQueries({ queryKey: qk.currentStudySession })
            }
          },
          onTurnId: id => { turnId = id; activeTurnIdRef.current = id },
          onExecutionEvent: (event: AgentExecutionEvent) => {
            if (!current()) return
            executionRef.current = applyExecutionEvent(executionRef.current, event)
            setTurn(t => ({ ...t, execution: executionRef.current }))
          },
          onSteerApplied: event => {
            if (!current()) return
            const msg = event.message.trim()
            if (!msg) return
            const step: ToolProcessEntry = {
              call_id: `steer-${event.round ?? Date.now()}-${processRef.current.length}`,
              tool: 'user_steer',
              label: '实时插队纠偏',
              status: 'ok',
              summary: msg,
              round: event.round,
            }
            processRef.current = [...processRef.current, step]
            timelineRef.current = appendTimelineStep(timelineRef.current, step)
            setTurn(t => ({
              ...t,
              process: [...processRef.current],
              timeline: [...timelineRef.current],
              pendingSteers: (t.pendingSteers ?? []).filter(item => item !== msg),
              appliedSteers: [...(t.appliedSteers ?? []), msg],
            }))
          },
          onThinkingDelta: thinkingText => {
            if (!current()) return
            timelineRef.current = appendTimelineThinking(timelineRef.current, thinkingText)
            setTurn(t => ({ ...t, timeline: [...timelineRef.current] }))
          },
        },
      })
    } catch (error) {
      finish('interrupted', modelRequestError(error))
    } finally {
      releaseIfSessionAborted()
    }
    return delivered
    })()
    streamPromiseRef.current = run
    void run.finally(() => {
      if (streamPromiseRef.current === run) streamPromiseRef.current = null
    })
    return run
  }, [ensureConversation, navigate, qc, refreshLists, updatePaused])

  /** Entry point for the composer: may route through the agent write draft. */
  const send = useCallback(async (text: string, opts: SendOptions = {}, waitForDelivery = false): Promise<boolean> => {
    const clean = text.trim()
    if (!clean || loadingRef.current || busyRef.current || writeBusyRef.current || sendingRef.current) return false
    sendingRef.current = true
    let handedOff = false
    const scope = captureApiSession()
    const requestedConversation = convRef.current
    const inSameConversation = () => mounted.current && !scope.signal.aborted && convRef.current === requestedConversation
    try {
      recordCoachActivity(scope.userId)
      let supportsTools = false
      if (!opts.skillId && !opts.images?.length && shouldCheckAgentWrite(clean)) {
        try {
          const params = new URLSearchParams()
          if (opts.providerName) params.set('provider_name', opts.providerName)
          if (opts.model) params.set('model', opts.model)
          const support = await apiFetch<{ supports_tools: boolean }>(
            '/api/chat/tool-support' + (params.toString() ? '?' + params.toString() : ''))
          supportsTools = support.supports_tools
        } catch {
          // Older deployments cannot expose a tool model: keep safe draft fallback.
        }
      }
      if (!inSameConversation()) return false
      if (!opts.skillId && !opts.images?.length && shouldCheckAgentWrite(clean) && !supportsTools) {
        const opId = ++writeOpRef.current
        writeBusyRef.current = true
        setWriteBusy(true)
        try {
          const draft = await draftAgentWrite(clean)
          if (!inSameConversation()) return false
          if (draft.requires_confirmation && draft.intent !== 'none') {
            setWriteDraft(draft)
            setWriteSource(clean)
            return true
          }
        } catch (err) {
          if (inSameConversation()) toast.error(err instanceof Error ? err.message : '草案生成失败，已按普通提问处理')
        } finally {
          if (writeOpRef.current === opId) {
            writeBusyRef.current = false
            if (mounted.current) setWriteBusy(false)
          }
        }
      }
      if (!inSameConversation()) return false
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
    void send(next.text, next.opts, false)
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
    if (activeTurnId && !opts.images?.length && !opts.skillId) {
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
    return steer(target.text, target.opts)
  }, [steer, updatePaused, updateQueues])

  const stop = useCallback(() => {
    softSteerAbortRef.current = false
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
      const f = await fork(index, '对话分支')
      if (f) toast.success('已创建对话分支', { description: '新的分支从这条回答之后继续。' })
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '创建对话分支失败')
    }
  }, [fork])

  const regenerate = useCallback(async (assistantIndex: number) => {
    if (loadingRef.current || busyRef.current || writeBusyRef.current || sendingRef.current) return
    const list = messagesRef.current
    let userIndex = -1
    for (let i = assistantIndex - 1; i >= 0; i--) if (list[i].role === 'user') { userIndex = i; break }
    if (userIndex < 0) return
    const prefix = list.slice(0, userIndex)
    const prompt = list[userIndex].content
    const scope = captureApiSession()
    const requestedConvId = convRef.current
    sendingRef.current = true
    let handedOff = false
    try {
      const f = await fork(userIndex - 1, '重新生成')
      if (!f || !mounted.current || scope.signal.aborted) return
      handedOff = true
      await stream(prompt, { conversationId: f.id, history: prefix, replace: prefix })
    } catch (err) {
      if (mounted.current && !scope.signal.aborted) {
        toast.error(err instanceof Error ? err.message : '重新生成失败，请稍后重试')
      }
    } finally {
      if (!handedOff && (convRef.current === requestedConvId || scope.signal.aborted)) {
        sendingRef.current = false
      }
    }
  }, [fork, stream])

  const editAndResend = useCallback(async (index: number, next: string) => {
    const clean = next.trim()
    if (!clean || loadingRef.current || busyRef.current || writeBusyRef.current || sendingRef.current) return
    const prefix = messagesRef.current.slice(0, index)
    const scope = captureApiSession()
    const requestedConvId = convRef.current
    sendingRef.current = true
    let handedOff = false
    try {
      const f = await fork(index - 1, '编辑后重新提问')
      if (!f || !mounted.current || scope.signal.aborted) return
      handedOff = true
      await stream(clean, { conversationId: f.id, history: prefix, replace: prefix })
    } catch (err) {
      if (mounted.current && !scope.signal.aborted) {
        toast.error(err instanceof Error ? err.message : '重新提问失败，请稍后重试')
      }
    } finally {
      if (!handedOff && (convRef.current === requestedConvId || scope.signal.aborted)) {
        sendingRef.current = false
      }
    }
  }, [fork, stream])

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
      const userEntry: ChatMessage = { role: 'user', content: writeSource }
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
      setWriteSource('')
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
  }, [ensureConversation, navigate, qc, refreshLists, writeSource])

  const cancelWrite = useCallback(() => {
    setWriteDraft(null)
    setWriteSource('')
  }, [])

  const refreshConversation = useCallback(async () => {
    const id = convRef.current
    if (!id) return
    const detail = await getConversation(id)
    if (!mounted.current || convRef.current !== id) return
    setConversationTitle(detail.title?.trim() || null)
    setQuestionSetConversationId(detail.question_sets_available ? id : null)
    setMessages(detail.messages.map(m => ({
      id: m.id, ui_blocks: m.ui_blocks, role: m.role, content: m.content, image_data: m.image_data || undefined,
      status: m.status, turn_id: m.turn_id, process: m.process, timeline: m.timeline, consulted: m.consulted,
      stop_reason: m.stop_reason, memory_events: m.memory_events, drafts: m.drafts,
    })))
    refreshLists()
  }, [refreshLists])

  const activeKey = convKey(conversationId)
  const queue = queuesByKey[activeKey] ?? []
  const queuePaused = Boolean(pausedByKey[activeKey])

  return {
    messages,
    conversationTitle,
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
    editAndResend,
    writeDraft,
    setWriteDraft,
    writeBusy,
    confirmWrite,
    cancelWrite,
    refreshConversation,
    questionSetsAvailable: conversationId != null && questionSetConversationId === conversationId,
  }
}
