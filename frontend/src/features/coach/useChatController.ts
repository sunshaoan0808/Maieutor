import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { modelRequestError } from '../../services/modelFailure'
import { toast } from '../../ui'
import {
  sendMessageStream,
  type ChatMessage,
  type DetectedMaterial,
  type MemoryIndicator,
  type NoteContextIndicator,
  type WebSearchResult,
  type ToolProcessEntry,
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
  execution?: ExecutionRunState
  stopReason?: string
  drafts: ChatActionDraft[]
}

const EMPTY_CTX: TurnContext = { memories: [], notes: [], web: [], materials: [], process: [], drafts: [] }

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
  const optionsRef = useRef(options)
  optionsRef.current = options
  const qc = useQueryClient()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [loadingConversation, setLoadingConversation] = useState(false)
  const [streaming, setStreaming] = useState('')
  const [busy, setBusy] = useState(false)
  const [turn, setTurn] = useState<TurnContext>(EMPTY_CTX)
  const [writeDraft, setWriteDraft] = useState<AgentWriteDraftResponse | null>(null)
  const [writeSource, setWriteSource] = useState('')
  const [writeBusy, setWriteBusy] = useState(false)
  const abortRef = useRef<AbortController | null>(null)
  const sendingRef = useRef(false)
  const [questionSetConversationId, setQuestionSetConversationId] = useState<number | null>(null)
  const mounted = useRef(true)
  const convRef = useRef<number | null>(conversationId)
  const messagesRef = useRef<ChatMessage[]>([])
  const processRef = useRef<ToolProcessEntry[]>([])
  const executionRef = useRef<ExecutionRunState | undefined>()
  const stopReasonRef = useRef<string | undefined>()
  const draftsRef = useRef<ChatActionDraft[]>([])
  messagesRef.current = messages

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
    const previous = abortRef.current
    abortRef.current = null
    previous?.abort()
    sendingRef.current = false
    setBusy(false)
    setStreaming('')
    setTurn(EMPTY_CTX)
    processRef.current = []
    stopReasonRef.current = undefined
    draftsRef.current = []
    setMessages([])
    setLoadingConversation(false)
    setWriteDraft(null)
    setWriteSource('')
    setWriteBusy(false)
    convRef.current = conversationId
    if (conversationId === null) {
      setMessages([])
      setTurn(EMPTY_CTX)
      return
    }
    let cancelled = false
    setLoadingConversation(true)
    getConversation(conversationId)
      .then(detail => {
        if (cancelled || (abortRef.current && convRef.current === conversationId)) return
        setQuestionSetConversationId(detail.question_sets_available ? conversationId : null)
        setMessages(detail.messages.map(m => ({ id: m.id, ui_blocks: m.ui_blocks, role: m.role, content: m.content, image_data: m.image_data || undefined, status: m.status, turn_id: m.turn_id, process: m.process, stop_reason: m.stop_reason, memory_events: m.memory_events, drafts: m.drafts })))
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
        navigate('/', { replace: true })
      })
      .finally(() => !cancelled && setLoadingConversation(false))
    return () => {
      cancelled = true
    }
  }, [conversationId, navigate])

  const refreshLists = useCallback(() => {
    void qc.invalidateQueries({ queryKey: ['conversations'] })
    void qc.invalidateQueries({ queryKey: qk.reviewDue })
  }, [qc])

  const ensureConversation = useCallback(async (projectId?: number | null, controller?: AbortController): Promise<number> => {
    if (convRef.current) return convRef.current
    const scope = captureApiSession()
    const before = convRef.current
    const conv = await createConversation({ ...(optionsRef.current.newTitle ? { title: optionsRef.current.newTitle } : {}), project_id: projectId ?? undefined })
    scope.assertActive()
    if (!mounted.current || convRef.current !== before || (controller && (abortRef.current !== controller || controller.signal.aborted))) throw new DOMException('会话已切换或生成已停止', 'AbortError')
    convRef.current = conv.id
    if (optionsRef.current.embedded) optionsRef.current.onConversationCreated?.(conv.id)
    else navigate(getConversationPath(conv.id), { replace: true })
    void qc.invalidateQueries({ queryKey: ['conversations'] })
    return conv.id
  }, [navigate, qc])

  const stream = useCallback(async (
    text: string,
    opts: SendOptions & { history?: ChatMessage[]; replace?: ChatMessage[]; conversationId?: number } = {},
  ) => {
    const controller = new AbortController()
    const scope = captureApiSession()
    abortRef.current = controller
    sendingRef.current = true
    setBusy(true)
    setStreaming('')
    setTurn(EMPTY_CTX)
    processRef.current = []
    executionRef.current = undefined
    stopReasonRef.current = undefined
    draftsRef.current = []
    let acc = ''
    let delivered = false
    let turnId: string | undefined
    const user: ChatMessage = { role: 'user', content: text, image_data: opts.images?.length ? opts.images : undefined }
    const outgoing = [...(opts.replace ?? messagesRef.current), user]
    messagesRef.current = outgoing
    setMessages(outgoing)
    const current = () => mounted.current && abortRef.current === controller && !scope.signal.aborted
    const finish = (status: 'completed' | 'interrupted', error?: string) => {
      if (!current()) return
      const needsAI = error === '__AI_NOT_CONFIGURED__'
      const replyStatus = needsAI ? 'needs_ai' as const : status
      const execution = status === 'interrupted' ? interruptExecutionRun(executionRef.current) : executionRef.current
      const process = processRef.current.map(step => status === 'interrupted' && step.status === 'running'
        ? { ...step, status: 'interrupted' } : step)
      const failure = !needsAI && !controller.signal.aborted ? error : undefined
      const next = acc || status === 'interrupted' ? [...outgoing, { role: 'assistant' as const, content: acc, turn_id: turnId, status: replyStatus, failure, process, execution, stop_reason: stopReasonRef.current, drafts: [...draftsRef.current] }] : outgoing
      messagesRef.current = next
      setMessages(next)
      setStreaming('')
      setBusy(false)
      sendingRef.current = false
      abortRef.current = null
      refreshLists()
      void qc.invalidateQueries({ queryKey: ['coach', 'practice-feedback'] })
      void qc.invalidateQueries({ queryKey: ['learning'] })
      void qc.invalidateQueries({ queryKey: ['day-progress'] })
      void qc.invalidateQueries({ queryKey: ['learner'] })
      if (controller.signal.aborted) toast.info('已停止生成', { description: acc ? '已保留收到的内容。' : undefined })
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
      await sendMessageStream(
        text, [],
        chunk => { if (current()) { acc += chunk; setStreaming(acc) } },
        () => {
          if (current()) delivered = true
          finish('completed')
        },
        error => finish('interrupted', error),
        opts.materialIds,
        materials => { if (current()) setTurn(t => ({ ...t, materials })) },
        controller.signal, convId, opts.images?.length ? opts.images : undefined,
        activeSessionId, 'normal',
        memories => { if (current()) setTurn(t => ({ ...t, memories })) },
        notes => { if (current()) setTurn(t => ({ ...t, notes })) },
        feedback => { if (current()) toast.evidence(`${feedback.emoji} 进度提醒`, {
          description: feedback.message, actions: [{ label: '查看', onClick: () => navigate('/progress') }],
        }) },
        opts.providerName, opts.model, opts.webSearch ?? true,
        getStoredWebSearchMode(), getStoredWebSearchProviderName(),
        web => { if (current()) setTurn(t => ({ ...t, web })) },
        notice => { if (current()) setTurn(t => ({ ...t, notice })) },
        event => {
          if (!current()) return
          if (event.type === 'loop_stopped') {
            stopReasonRef.current = event.reason
          } else if (['tool_call_started', 'tool_call_finished', 'tool_call_failed'].includes(event.type)) {
            processRef.current = mergeToolExecutionStep(processRef.current, event)
          }
          setTurn(t => ({ ...t, process: [...processRef.current], stopReason: stopReasonRef.current }))
        },
        draft => {
          if (!current()) return
          draftsRef.current = [...draftsRef.current.filter(d => d.id !== draft.id), draft]
          setTurn(t => ({ ...t, drafts: [...draftsRef.current] }))
        },
        memory => {
          if (!current()) return
          void qc.invalidateQueries({ queryKey: ['memories'] })
          if (memory.status === 'auto_remembered') {
            toast.success(`已记住：${memory.value}`)
          } else if (memory.status === 'needs_confirmation') {
            toast.info(`记忆待确认：${memory.value}`)
          }
        },
        linked => {
          if (!current()) return
          if (!linked || linked.id !== activeSessionId) {
            void qc.invalidateQueries({ queryKey: qk.currentStudySession })
          }
        },
        id => { turnId = id },
        opts.skillId,
        (event: AgentExecutionEvent) => {
          if (!current()) return
          executionRef.current = applyExecutionEvent(executionRef.current, event)
          setTurn(t => ({ ...t, execution: executionRef.current }))
        },
      )
    } catch (error) {
      finish('interrupted', modelRequestError(error))
    }
    return delivered
  }, [ensureConversation, navigate, qc, refreshLists])

  /** Entry point for the composer: may route through the agent write draft. */
  const send = useCallback(async (text: string, opts: SendOptions = {}, waitForDelivery = false): Promise<boolean> => {
    const clean = text.trim()
    if (!clean || loadingConversation || busy || writeBusy || sendingRef.current) return false
    sendingRef.current = true
    const scope = captureApiSession()
    const requestedConversation = convRef.current
    const inSameConversation = () => mounted.current && !scope.signal.aborted && convRef.current === requestedConversation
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
      setWriteBusy(true)
      try {
        const draft = await draftAgentWrite(clean)
        if (!inSameConversation()) return false
        if (draft.requires_confirmation && draft.intent !== 'none') {
          setWriteDraft(draft)
          setWriteSource(clean)
          sendingRef.current = false
          return true
        }
      } catch (err) {
        if (inSameConversation()) toast.error(err instanceof Error ? err.message : '草案生成失败，已按普通提问处理')
      } finally {
        if (inSameConversation()) setWriteBusy(false)
      }
    }
    if (!inSameConversation()) return false
    const delivery = stream(clean, opts)
    if (waitForDelivery) return delivery
    void delivery
    return true
  }, [busy, loadingConversation, stream, writeBusy])

  const sendDraft = useCallback((text: string, opts: SendOptions) => send(text, opts, true), [send])

  const stop = useCallback(() => abortRef.current?.abort(), [])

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
    const f = await fork(index, '对话分支')
    if (f) toast.success('已创建对话分支', { description: '新的分支从这条回答之后继续。' })
  }, [fork])

  const regenerate = useCallback(async (assistantIndex: number) => {
    if (busy) return
    const list = messagesRef.current
    let userIndex = -1
    for (let i = assistantIndex - 1; i >= 0; i--) if (list[i].role === 'user') { userIndex = i; break }
    if (userIndex < 0) return
    const prefix = list.slice(0, userIndex)
    const f = await fork(userIndex - 1, '重新生成')
    if (!f) return
    await stream(list[userIndex].content, { conversationId: f.id, history: prefix, replace: prefix })
  }, [busy, fork, stream])

  const editAndResend = useCallback(async (index: number, next: string) => {
    if (busy) return
    const prefix = messagesRef.current.slice(0, index)
    const f = await fork(index - 1, '编辑后重新提问')
    if (!f) return
    await stream(next, { conversationId: f.id, history: prefix, replace: prefix })
  }, [busy, fork, stream])

  /** Confirm the agent write draft: only now is anything written. */
  const confirmWrite = useCallback(async (draft: AgentWriteDraftResponse, projectId?: number | null) => {
    setWriteBusy(true)
    try {
      const result = await executeAgentWrite(draft.intent, draft.draft)
      toast.success(result.message || '已写入', {
        actions: result.route ? [{ label: '查看', onClick: () => navigate(result.route!) }] : undefined,
      })
      const userEntry: ChatMessage = { role: 'user', content: writeSource }
      const assistantEntry: ChatMessage = {
        role: 'assistant',
        content: result.message || (draft.intent === 'create_note' ? '已创建笔记。' : '已创建任务。'),
      }
      const convId = await ensureConversation(projectId)
      setMessages(prev => [...prev, userEntry, assistantEntry])
      await appendConversationMessages(convId, [userEntry, assistantEntry])
      setWriteDraft(null)
      setWriteSource('')
      void syncEngine.syncAll()
      void qc.invalidateQueries({ queryKey: qk.dashboard })
      refreshLists()
    } catch (err) {
      toast.error(err instanceof Error ? err.message : '写入失败，请检查草案后重试')
    } finally {
      setWriteBusy(false)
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
    setQuestionSetConversationId(detail.question_sets_available ? id : null)
    setMessages(detail.messages.map(m => ({
      id: m.id, ui_blocks: m.ui_blocks, role: m.role, content: m.content, image_data: m.image_data || undefined,
      status: m.status, turn_id: m.turn_id, process: m.process,
      stop_reason: m.stop_reason, memory_events: m.memory_events, drafts: m.drafts,
    })))
    refreshLists()
  }, [refreshLists])

  return {
    messages,
    loadingConversation,
    streaming,
    busy,
    turn,
    send,
    sendDraft,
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
