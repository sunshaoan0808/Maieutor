import { useEffect, useRef, useState } from 'react'
import { CheckCircle2, ChevronRight, CircleAlert, Clock3, History, LoaderCircle, RotateCcw, Sparkles } from 'lucide-react'
import { continueExecutionFromCheckpoint, getExecutionEventJournal, getExecutionSnapshot, type ExecutionSnapshot, type ExecutionEventJournal, type ToolProcessEntry, type TurnTimelineItem, type ChatMessage } from '../../services/chatApi'
import type { ExecutionRunState } from './executionRun'
import { getStoredChatModelSelection } from './chatModelOptions'
import { useLocaleStore } from '../../i18n'
import s from './executionTimeline.module.css'

function formatElapsedDuration(ms: number): string {
  const sec = Math.max(1, Math.round(ms / 1000))
  if (sec < 60) return `${sec}s`
  const min = Math.floor(sec / 60)
  const rem = sec % 60
  if (rem === 0) return `${min}m`
  return `${min}m ${rem}s`
}

export function ThinkingStep({ text, active = false }: { text: string; active?: boolean }) {
  const [expanded, setExpanded] = useState(false)
  const bodyRef = useRef<HTMLDivElement | null>(null)
  const en = useLocaleStore(value => value.locale) === 'en-US'
  const clean = text.trim()

  useEffect(() => {
    if (!active || !expanded || !bodyRef.current) return
    const el = bodyRef.current
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 48
    if (nearBottom) el.scrollTop = el.scrollHeight
  }, [clean, active, expanded])

  if (!clean) return null
  const preview = clean.replace(/\s+/g, ' ')
  return (
    <div className={s.thinkingBlock} data-active={active || undefined}>
      <button
        type="button"
        className={s.thinkingToggle}
        aria-expanded={expanded}
        onClick={() => setExpanded(v => !v)}
      >
        {active ? <LoaderCircle className={s.spinner} size={13} aria-hidden /> : <Sparkles className={s.thinkingIcon} size={13} aria-hidden />}
        <span className={s.thinkingLabel}>{en ? 'Thinking' : '思考'}</span>
        {!expanded && <span className={s.thinkingPreview}>{preview}</span>}
        <ChevronRight className={s.chevron} data-expanded={expanded || undefined} size={13} aria-hidden />
      </button>
      {expanded && <div ref={bodyRef} className={s.thinkingBody}>{clean}</div>}
    </div>
  )
}

const toolNamesEn: Record<string, string> = {
  search_notes: 'Notes', search_materials: 'Materials', read_material: 'Material text',
  list_material_images: 'Material images', inspect_material_image: 'Inspect image',
  present_question_set: 'Question card', present_mindmap: 'Mindmap',
  search_wrong_questions: 'Mistakes', search_memories: 'Memories',
  search_concepts: 'Concepts', search_learner_state: 'Mastery',
  get_profile: 'Learning profile', get_today_tasks: 'Today tasks',
  get_recent_feedback: 'Feedback', search_conversations: 'Past conversations',
  read_conversation: 'Conversation', get_tool_result: 'Previous result',
  get_review_queue: 'Reviews', get_goals_and_plans: 'Goals and plans',
  get_study_stats: 'Study statistics', fetch_url: 'Web page',
  web_search: 'Web search', create_note: 'Note draft',
  create_goal_tasks: 'Goal draft', propose_study_plan: 'Study plan draft',
  add_daily_plan_items: 'Plan draft', create_review_cards: 'Review cards',
  add_wrong_question: 'Mistake draft', user_steer: 'Live steer',
  load_tools: 'Load tools', load_skill: 'Load skill',
}

const stops: Record<string, [string, string]> = {
  max_rounds: ['已到工具步数上限，使用已有结果回答', 'Tool step limit reached; answering from available results'],
  context_full: ['上下文容量不足，使用已有结果回答', 'Context is full; answering from available results'],
  time_budget: ['工具执行时间上限，使用已有结果回答', 'Tool time limit reached; answering from available results'],
  tool_failure_loop: ['工具连续异常已中止重试，使用已有结果回答', 'Stopped retrying failing tool; answering from available results'],
}

function stepOutcome(step: ToolProcessEntry, en: boolean) {
  if (step.status === 'error' || step.status === 'failed') return en ? 'Failed' : '失败'
  if (step.status === 'interrupted') return en ? 'Interrupted' : '已中断'
  if (!step.status || step.status === 'running' || step.status === 'started') return en ? 'In progress' : '执行中'
  return en ? 'Completed' : '已完成'
}

export function TurnProcess({
  steps, stopReason, active = false, execution, status, runId, conversationId, onResumed, compact = false,
  hasQuestionSet, hasMindmap, hasReplyStarted = false,
}: {
  steps: ToolProcessEntry[]
  stopReason?: string
  active?: boolean
  execution?: ExecutionRunState
  status?: ChatMessage['status']
  runId?: string
  conversationId?: number | null
  onResumed?: () => void | Promise<void>
  compact?: boolean
  hasQuestionSet?: boolean
  hasMindmap?: boolean
  hasReplyStarted?: boolean
}) {
  const [expanded, setExpanded] = useState(compact ? false : active)
  const [userToggled, setUserToggled] = useState(false)
  const [snapshot, setSnapshot] = useState<ExecutionSnapshot | null>(null)
  const [recovering, setRecovering] = useState(false)
  const [recoverError, setRecoverError] = useState('')
  const [journal, setJournal] = useState<ExecutionEventJournal | null>(null)
  const [journalLoading, setJournalLoading] = useState(false)
  const [journalError, setJournalError] = useState('')
  const [resumeConsent, setResumeConsent] = useState(false)
  const [resuming, setResuming] = useState(false)
  const [resumeText, setResumeText] = useState('')
  const [resumed, setResumed] = useState(false)
  const en = useLocaleStore(value => value.locale) === 'en-US'
  const prevConvIdRef = useRef(conversationId)
  const prevRunIdRef = useRef(runId)
  const stepsCollapseRef = useRef<HTMLDivElement | null>(null)

  useEffect(() => {
    const prevConv = prevConvIdRef.current
    const prevRun = prevRunIdRef.current
    prevConvIdRef.current = conversationId
    prevRunIdRef.current = runId

    const switchedConversation = prevConv != null && prevConv !== conversationId
    const switchedRun = Boolean(prevRun) && Boolean(runId) && prevRun !== runId
    if (!switchedConversation && !switchedRun) return

    setSnapshot(null)
    setRecoverError('')
    setJournal(null)
    setJournalError('')
    setResumeConsent(false)
    setResumeText('')
    setResumed(false)
    setUserToggled(false)
  }, [runId, conversationId])

  useEffect(() => {
    const el = stepsCollapseRef.current
    if (!el) return
    if (expanded) {
      el.removeAttribute('inert')
    } else {
      el.setAttribute('inert', '')
    }
  }, [expanded])

  const displaySteps = snapshot?.steps?.length ? snapshot.steps : steps
  // A tool can return normally without producing a usable block (e.g. disabled).
  const unverified = (step: ToolProcessEntry) => Boolean(step.status && !['running', 'started', 'interrupted', 'error', 'failed'].includes(step.status)
    && ((step.tool === 'present_question_set' && !hasQuestionSet) || (step.tool === 'present_mindmap' && !hasMindmap)))
  const unchecked = displaySteps.some(unverified)
  const failed = displaySteps.filter(step => step.status === 'error' || step.status === 'failed').length
  const inProgress = displaySteps.filter(step => !step.status || ['running', 'started', 'interrupted'].includes(step.status)).length
  const done = displaySteps.length - failed - inProgress
  const stepsAllSettled = displaySteps.length > 0 && inProgress === 0
  const runStatus = active
    ? (stepsAllSettled ? (failed > 0 && done === 0 ? 'failed' : 'completed') : (execution?.status ?? 'running'))
    : execution?.status === 'failed' ? 'failed'
      : snapshot?.status === 'streaming' ? 'interrupted'
        : snapshot?.status ?? (status === 'interrupted' || status === 'streaming' ? 'interrupted' : 'completed')

  // Compact inline tool rows stay collapsed by default unless manually expanded.
  useEffect(() => {
    if (userToggled) return
    if (compact) return
    if (active && (!stepsAllSettled || !hasReplyStarted)) {
      setExpanded(true)
      return
    }
  }, [active, compact, hasReplyStarted, stepsAllSettled, userToggled])

  const hasProgress = displaySteps.length > 0 || !!stopReason || !!execution?.needsConfirmation
  if (!hasProgress && !active) return null
  if (!hasProgress && active && execution?.phase !== 'tool_execution') return null

  const isIncomplete = runStatus === 'interrupted' || runStatus === 'failed'
  const canRecover = !active && isIncomplete && !!runId && !!conversationId
  const liveStep = [...displaySteps].reverse().find(step =>
    !step.status || step.status === 'running' || step.status === 'started')
  const liveName = liveStep ? (en ? toolNamesEn[liveStep.tool] || liveStep.tool : liveStep.label || liveStep.tool) : ''
  const searching = !!liveStep && /^(search_|read_|get_|fetch_|web_search)/.test(liveStep.tool)

  const recover = async () => {
    if (!runId || !conversationId) return
    setRecovering(true)
    setRecoverError('')
    try {
      const persisted = await getExecutionSnapshot(runId, conversationId)
      setSnapshot(persisted)
      setExpanded(true)
    } catch {
      setRecoverError(en ? 'Saved run state is unavailable. No tools were re-executed.' : '暂时无法读取保存的执行记录，没有重新执行任何工具。')
    } finally {
      setRecovering(false)
    }
  }

  const readEventJournal = async () => {
    if (!runId || !conversationId || journalLoading) return
    setJournalLoading(true)
    setJournalError('')
    try {
      const response = await getExecutionEventJournal(
        runId, conversationId, journal?.next_after_seq ?? 0,
      )
      setJournal(current => current
        ? { ...response, events: [...current.events, ...response.events] }
        : response)
    } catch {
      setJournalError(en ? 'Unable to read the saved execution events.' : '暂时无法读取持久化执行事件。')
    } finally {
      setJournalLoading(false)
    }
  }

  const resumeFromCheckpoint = async () => {
    if (!runId || !conversationId || !snapshot?.can_continue_from_checkpoint || !resumeConsent) return
    setResuming(true)
    setRecoverError('')
    setResumeText('')
    let completed = false
    try {
      await continueExecutionFromCheckpoint(runId, conversationId,
        text => setResumeText(prev => prev + text),
        () => { completed = true; setResumed(true); void onResumed?.() },
        message => setRecoverError(message),
        undefined,
        getStoredChatModelSelection())
      if (!completed) setRecoverError(en ? 'The continuation was interrupted. Check saved history.' : '恢复过程未完成，请检查已保存记录。')
    } catch {
      setRecoverError(en ? 'Continuation failed; no write tools were replayed.' : '恢复请求失败，未重放任何写入工具。')
    } finally {
      setResuming(false)
    }
  }

  const heading = en
    ? runStatus === 'running' ? 'Agent tools running' : runStatus === 'failed' ? 'Agent run failed'
      : runStatus === 'interrupted' ? 'Run interrupted' : 'Agent tool execution'
    : runStatus === 'running' ? 'Agent 工具执行中' : runStatus === 'failed' ? '执行失败'
      : runStatus === 'interrupted' ? '执行已中断' : 'Agent 执行记录'

  return (
    <section
      className={s.timeline}
      data-compact={compact || undefined}
      data-running={runStatus === 'running' || undefined}
      aria-label={en ? 'Agent execution timeline' : 'Agent 执行时间线'}
    >
      <button type="button" className={s.toggle} aria-expanded={expanded} onClick={() => { setUserToggled(true); setExpanded(v => !v) }}>
        <ChevronRight className={s.chevron} data-expanded={expanded || undefined} size={15} aria-hidden />
        <span className={s.heading}>{heading}</span>
        <span className={s.count}>{unchecked ? (en ? `${displaySteps.length} steps` : `${displaySteps.length} 步`)
          : en ? `${done}/${displaySteps.length} steps` : `${done}/${displaySteps.length} 步完成`}</span>
        {runStatus === 'running' ? <LoaderCircle className={s.spinner} size={14} aria-hidden />
          : failed || isIncomplete ? <CircleAlert className={s.alertIcon} size={14} aria-hidden />
            : unchecked ? null : <CheckCircle2 className={s.doneIcon} size={14} aria-hidden />}
      </button>
      {(runStatus === 'running' || (!active && isIncomplete)) && (
        <p className={s.status} role="status">
          {runStatus === 'running'
            ? liveStep
              ? en ? `${searching ? 'Searching' : 'Running'} ${liveName}`
                : `${searching ? '正在查询' : '正在执行'}：${liveName}`
              : en ? 'Preparing tool call…' : '正在准备调用工具…'
            : en ? 'The response did not finish. Refreshing history does not rerun tools.'
              : '本次回复未正常完成。查看历史不会重新调用工具。'}
        </p>
      )}
      <div
        ref={stepsCollapseRef}
        className={s.stepsCollapse}
        data-expanded={expanded || undefined}
        aria-hidden={!expanded || undefined}
      >
        <div className={s.stepsInner}>
          <ol className={s.steps}>
            {displaySteps.map((step, index) => {
              const bad = step.status === 'error' || step.status === 'failed'
              const pending = !step.status || step.status === 'running' || step.status === 'started'
              const toolLabel = en ? toolNamesEn[step.tool] || step.tool : step.label || step.tool
              return (
                <li className={s.step} data-state={bad ? 'failed' : pending ? 'running' : 'done'}
                  key={step.call_id || `step-${index}`}>
                  <span className={s.marker} aria-hidden>{index + 1}</span>
                  <div className={s.stepBody}>
                    <div className={s.stepHeading}>
                      <strong>{toolLabel}</strong>
                      <span className={s.stepStatus}>{unverified(step) ? (en ? 'Result unconfirmed' : '结果未确认') : stepOutcome(step, en)}</span>
                      {Number.isFinite(step.duration_ms) && (
                        <span className={s.duration}><Clock3 size={12} aria-hidden /> {step.duration_ms} ms</span>
                      )}
                    </div>
                    {step.preview && <p className={s.context}>{step.preview}</p>}
                    {step.summary && <p className={s.context}>{step.summary}</p>}
                    {step.sources?.filter(source => /^https?:\/\//i.test(source.url || '')).map(source => {
                      const meta = [source.source_domain?.trim(), source.source_provider?.trim()].filter(Boolean).join(' · ')
                      return (
                        <a
                          key={source.url}
                          href={source.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className={s.source}
                          title={source.snippet || source.title || source.url}
                        >
                          {source.title || (en ? 'Source' : '来源')}
                          {meta && (
                            <span
                              style={{
                                marginLeft: 5,
                                fontSize: '0.88em',
                                opacity: 0.72,
                                textDecoration: 'none',
                                display: 'inline-block',
                              }}
                            >
                              ({meta})
                            </span>
                          )}
                        </a>
                      )
                    })}
                  </div>
                </li>
              )
            })}
          </ol>
        </div>
      </div>
      {(execution?.needsConfirmation || stopReason || canRecover || snapshot) && (
        <div className={s.footer}>
          {execution?.needsConfirmation && <span>{en ? 'Draft pending your confirmation; no write has been executed' : '存在待确认草案，尚未执行写入'}</span>}
          {stopReason && <span>{stops[stopReason]?.[en ? 1 : 0] || (en ? 'Tool execution stopped' : '工具调用已停止')}</span>}
          {canRecover && <button type="button" disabled={recovering} onClick={() => void recover()} className={s.recover}>
            <RotateCcw size={13} aria-hidden />
            {recovering ? en ? 'Checking…' : '查询中…' : en ? 'View saved steps' : '查看已保存步骤'}
          </button>}
          {snapshot && <span><History size={12} aria-hidden />{en ? 'Loaded from saved session records' : '根据已保存调用记录恢复，非完整流式回放'}</span>}
          {snapshot && (
            <div className={s.eventJournal}>
              {journal?.events?.length ? (
                <ol className={s.journalList} aria-label={en ? 'Saved execution events' : '持久化执行事件'}>
                  {journal.events.map(event => (
                    <li key={event.event_id}>
                      <span className={s.journalSeq}>#{event.seq}</span>
                      <strong>{event.type.replace(/_/g, ' ')}</strong>
                      {event.tool && <span> · {event.tool}</span>}
                      {event.status && <span> · {event.status}</span>}
                      {event.duration_ms != null && <span> · {event.duration_ms} ms</span>}
                    </li>
                  ))}
                </ol>
              ) : journal && <p className={s.context}>
                {en ? 'No persisted events for this run yet.' : '当前执行还没有可读取的持久化事件。'}
              </p>}
              {(!journal || journal.has_more) && (
                <button type="button" className={s.recover}
                  disabled={journalLoading} onClick={() => void readEventJournal()}>
                  <History size={13} aria-hidden />
                  {journalLoading ? en ? 'Loading events…' : '正在读取事件…'
                    : journal ? en ? 'Load more events' : '加载更多事件'
                      : en ? 'View durable events' : '查看持久化事件'}
                </button>
              )}
              {journal && <span className={s.journalHint}>
                {en ? 'Metadata replay only; no model tokens or tools are re-executed.'
                  : '仅回放执行元数据，不恢复原模型输出，也不会重新执行工具。'}
              </span>}
              {journalError && <span role="alert">{journalError}</span>}
            </div>
          )}
          {snapshot?.can_continue_from_checkpoint && !resumed && (
            <div className={s.resumeConfirm}>
              <label><input type="checkbox" checked={resumeConsent} disabled={resuming}
                onChange={event => setResumeConsent(event.target.checked)} />
                {en ? 'I understand this starts a new billable model call. Only read-only tools are allowed.'
                  : '我确认：恢复会发起新的模型调用，可能产生费用，且只允许读取工具。'}
              </label>
              <button type="button" className={s.recover} disabled={resuming || !resumeConsent}
                onClick={() => void resumeFromCheckpoint()}>
                <RotateCcw size={13} aria-hidden />
                {resuming ? en ? 'Continuing…' : '正在继续执行…' : en ? 'Continue from checkpoint' : '从检查点继续执行'}
              </button>
            </div>
          )}
          {resumeText && <p role="status" className={s.context}>{resumeText}</p>}
          {resumed && <span role="status">{en ? 'Continuation saved in the conversation.' : '恢复执行已保存到对话。'}</span>}
          {recoverError && <span role="alert">{recoverError}</span>}
        </div>
      )}
    </section>
  )
}

function LiveThoughtBlock({ text, active }: { text: string; active: boolean }) {
  const bodyRef = useRef<HTMLDivElement | null>(null)
  const en = useLocaleStore(value => value.locale) === 'en-US'
  const clean = text.trim()

  useEffect(() => {
    if (!active || !bodyRef.current) return
    const el = bodyRef.current
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 56
    if (nearBottom) el.scrollTop = el.scrollHeight
  }, [clean, active])

  if (!clean) return null
  return (
    <div className={s.workThought} data-active={active || undefined}>
      <div className={s.workThoughtHead}>
        {active ? <LoaderCircle className={s.spinner} size={12} aria-hidden /> : <Sparkles className={s.thinkingIcon} size={12} aria-hidden />}
        <span>{en ? 'Thinking' : '思考'}</span>
      </div>
      <div ref={bodyRef} className={s.workThoughtBody}>{clean}</div>
    </div>
  )
}

/**
 * Unified Antigravity-style live working tray:
 * - Expands automatically while thinking / running tools / preparing large tool payloads,
 *   showing interleaved thoughts and tool steps + results in exact chronological order.
 * - Automatically collapses into a clean single-line summary bar once final reply text
 *   starts streaming or the turn settles, while remaining one-click expandable anytime.
 */
export function AgentWorkTray({
  items,
  streaming = false,
  hasFinalAnswer = false,
  startedAt,
  elapsedMs,
  actionProgress,
  hasQuestionSet = false,
  hasMindmap = false,
  stopReason,
  execution,
  status,
  runId,
  conversationId,
  onResumed,
}: {
  items: TurnTimelineItem[]
  streaming?: boolean
  hasFinalAnswer?: boolean
  startedAt?: number
  elapsedMs?: number
  actionProgress?: string
  hasQuestionSet?: boolean
  hasMindmap?: boolean
  stopReason?: string
  execution?: ExecutionRunState
  status?: ChatMessage['status']
  runId?: string
  conversationId?: number | null
  onResumed?: () => void | Promise<void>
}) {
  const working = Boolean(streaming && !hasFinalAnswer)
  const [expanded, setExpanded] = useState(false)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [snapshot, setSnapshot] = useState<ExecutionSnapshot | null>(null)
  const [recovering, setRecovering] = useState(false)
  const [recoverError, setRecoverError] = useState('')
  const [journal, setJournal] = useState<ExecutionEventJournal | null>(null)
  const [journalLoading, setJournalLoading] = useState(false)
  const [journalError, setJournalError] = useState('')
  const [resumeConsent, setResumeConsent] = useState(false)
  const [resuming, setResuming] = useState(false)
  const [resumeText, setResumeText] = useState('')
  const [resumed, setResumed] = useState(false)
  const collapseRef = useRef<HTMLDivElement | null>(null)
  const prevConvIdRef = useRef(conversationId)
  const prevRunIdRef = useRef(runId)
  const en = useLocaleStore(value => value.locale) === 'en-US'

  useEffect(() => {
    const prevConv = prevConvIdRef.current
    const prevRun = prevRunIdRef.current
    prevConvIdRef.current = conversationId
    prevRunIdRef.current = runId
    const switchedConversation = prevConv != null && prevConv !== conversationId
    const switchedRun = Boolean(prevRun) && Boolean(runId) && prevRun !== runId
    if (!switchedConversation && !switchedRun) return
    setSnapshot(null)
    setRecoverError('')
    setJournal(null)
    setJournalError('')
    setResumeConsent(false)
    setResumeText('')
    setResumed(false)
    setExpanded(false)
  }, [runId, conversationId])

  useEffect(() => {
    if (!working || !startedAt) return
    setNowMs(Date.now())
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [working, startedAt])

  useEffect(() => {
    const el = collapseRef.current
    if (!el) return
    if (expanded) el.removeAttribute('inert')
    else el.setAttribute('inert', '')
  }, [expanded])

  const allSteps: ToolProcessEntry[] = snapshot?.steps?.length
    ? snapshot.steps
    : items.flatMap(item => (item.type === 'tools' ? item.steps : []))
  const thinkingItems = items.filter((item): item is Extract<TurnTimelineItem, { type: 'thinking' }> =>
    item.type === 'thinking' && item.text.trim().length > 0)

  const unverified = (step: ToolProcessEntry) => Boolean(
    step.status
    && !['running', 'started', 'interrupted', 'error', 'failed'].includes(step.status)
    && ((step.tool === 'present_question_set' && !hasQuestionSet)
      || (step.tool === 'present_mindmap' && !hasMindmap)),
  )
  const failedCount = allSteps.filter(step => step.status === 'error' || step.status === 'failed').length
  const inProgressCount = allSteps.filter(step => !step.status || ['running', 'started', 'interrupted'].includes(step.status)).length
  const doneCount = allSteps.length - failedCount - inProgressCount
  const stepsAllSettled = allSteps.length > 0 && inProgressCount === 0
  const hasActiveThinking = working && thinkingItems.some(item => item.status === 'running')
  const hasRunningTool = working && inProgressCount > 0

  const effectiveElapsedMs = working && startedAt
    ? Math.max(1000, nowMs - startedAt)
    : elapsedMs && elapsedMs >= 1000
      ? elapsedMs
      : (() => {
          const sum = allSteps.reduce((acc, step) => acc + (Number.isFinite(step.duration_ms) ? (step.duration_ms ?? 0) : 0), 0)
          return sum >= 1000 ? sum : 0
        })()
  const elapsedLabel = effectiveElapsedMs >= 1000 ? formatElapsedDuration(effectiveElapsedMs) : ''

  const runStatus = working
    ? 'running'
    : streaming
      ? (failedCount > 0 && doneCount === 0 ? 'failed' : 'completed')
      : execution?.status === 'failed' ? 'failed'
        : snapshot?.status === 'streaming' ? 'interrupted'
          : snapshot?.status ?? (status === 'interrupted' || status === 'streaming' ? 'interrupted' : 'completed')

  const isIncomplete = runStatus === 'interrupted' || runStatus === 'failed'
  const canRecover = !streaming && isIncomplete && !!runId && !!conversationId
  const unchecked = allSteps.some(unverified)
  const liveStep = [...allSteps].reverse().find(step =>
    !step.status || step.status === 'running' || step.status === 'started')
  const liveStepLabel = liveStep ? (en ? toolNamesEn[liveStep.tool] || liveStep.tool : liveStep.label || liveStep.tool) : ''
  const latestThinkingSnippet = thinkingItems.length > 0
    ? thinkingItems[thinkingItems.length - 1].text.replace(/\*\*/g, '').replace(/\s+/g, ' ').trim().slice(0, 36)
    : ''

  const recover = async () => {
    if (!runId || !conversationId) return
    setRecovering(true)
    setRecoverError('')
    try {
      const persisted = await getExecutionSnapshot(runId, conversationId)
      setSnapshot(persisted)
      setExpanded(true)
    } catch {
      setRecoverError(en ? 'Saved run state is unavailable. No tools were re-executed.' : '暂时无法读取保存的执行记录，没有重新执行任何工具。')
    } finally {
      setRecovering(false)
    }
  }

  const readEventJournal = async () => {
    if (!runId || !conversationId || journalLoading) return
    setJournalLoading(true)
    setJournalError('')
    try {
      const response = await getExecutionEventJournal(runId, conversationId, journal?.next_after_seq ?? 0)
      setJournal(current => current ? { ...response, events: [...current.events, ...response.events] } : response)
    } catch {
      setJournalError(en ? 'Unable to read the saved execution events.' : '暂时无法读取持久化执行事件。')
    } finally {
      setJournalLoading(false)
    }
  }

  const resumeFromCheckpoint = async () => {
    if (!runId || !conversationId || !snapshot?.can_continue_from_checkpoint || !resumeConsent) return
    setResuming(true)
    setRecoverError('')
    setResumeText('')
    let completed = false
    try {
      await continueExecutionFromCheckpoint(runId, conversationId,
        text => setResumeText(prev => prev + text),
        () => { completed = true; setResumed(true); void onResumed?.() },
        message => setRecoverError(message),
        undefined,
        getStoredChatModelSelection())
      if (!completed) setRecoverError(en ? 'The continuation was interrupted. Check saved history.' : '恢复过程未完成，请检查已保存记录。')
    } catch {
      setRecoverError(en ? 'Continuation failed; no write tools were replayed.' : '恢复请求失败，未重放任何写入工具。')
    } finally {
      setResuming(false)
    }
  }

  const hasTools = allSteps.length > 0
  const heading = working
    ? actionProgress
      ? actionProgress
      : hasRunningTool && liveStepLabel
        ? (en ? `Running ${liveStepLabel}` : `正在执行：${liveStepLabel}`)
        : hasActiveThinking
          ? (latestThinkingSnippet
              ? (en ? `Thinking: ${latestThinkingSnippet}` : `正在思考：${latestThinkingSnippet}`)
              : (en ? 'Thinking…' : '正在思考…'))
          : (en ? 'Working…' : '正在思考与整理…')
    : hasTools
      ? (en
          ? (elapsedLabel ? `Worked ${elapsedLabel} · Agent execution` : 'Agent execution')
          : (elapsedLabel ? `已工作 ${elapsedLabel} · Agent 执行记录` : 'Agent 执行记录'))
      : (en
          ? (elapsedLabel ? `Thought for ${elapsedLabel}` : 'Thinking')
          : (elapsedLabel ? `已思考 ${elapsedLabel}` : '思考过程'))

  const stepPillText = hasTools
    ? unchecked
      ? (en ? `${allSteps.length} steps` : `${allSteps.length} 步`)
      : (en
          ? `${doneCount}/${allSteps.length} steps`
          : (stepsAllSettled ? `${doneCount}/${allSteps.length} 步完成` : `${doneCount}/${allSteps.length} 步`))
    : thinkingItems.length > 0
      ? (en ? 'Thought process' : '含思考过程')
      : ''

  let stepCursor = 0

  return (
    <section
      className={s.workTray}
      data-working={working || undefined}
      aria-label={en ? 'Agent thinking and execution process' : '思考与工具执行过程'}
    >
      <button
        type="button"
        className={s.workHeader}
        aria-expanded={expanded}
        onClick={() => setExpanded(v => !v)}
      >
        {working ? (
          <LoaderCircle className={s.spinner} size={14} aria-hidden />
        ) : isIncomplete || unchecked || (failedCount > 0 && doneCount === 0) ? (
          <CircleAlert className={s.alertIcon} size={14} aria-hidden />
        ) : (
          <CheckCircle2 className={s.doneIcon} size={14} aria-hidden />
        )}
        <span className={s.workHeading}>
          {heading}
          {working && elapsedLabel ? ` · ${elapsedLabel}` : ''}
        </span>
        {stepPillText && (
          <span className={s.workStepPill}>
            <span className={s.workStepRing} aria-hidden />
            {stepPillText}
          </span>
        )}
        <ChevronRight className={s.chevron} data-expanded={expanded || undefined} size={13} aria-hidden />
      </button>

      <div
        ref={collapseRef}
        className={s.workCollapse}
        data-expanded={expanded || undefined}
        aria-hidden={!expanded || undefined}
      >
        <div className={s.workCollapseInner}>
          <div className={s.workCard}>
            {items.map(item => {
              if (item.type === 'thinking') {
                return (
                  <LiveThoughtBlock
                    key={item.id}
                    text={item.text}
                    active={working && item.status === 'running'}
                  />
                )
              }
              if (item.type === 'tools') {
                const stepsToShow = snapshot?.steps?.length ? snapshot.steps : item.steps
                return (
                  <ol key={item.id} className={s.workSteps}>
                    {stepsToShow.map((step, idx) => {
                      stepCursor += 1
                      const bad = step.status === 'error' || step.status === 'failed'
                      const pending = !step.status || step.status === 'running' || step.status === 'started'
                      const toolLabel = en ? toolNamesEn[step.tool] || step.tool : step.label || step.tool
                      return (
                        <li
                          key={step.call_id || `work-step-${stepCursor}-${idx}`}
                          className={s.workStepRow}
                          data-state={bad ? 'failed' : pending ? 'running' : 'done'}
                        >
                          <span className={s.workStepIcon} aria-hidden>
                            {pending ? (
                              <LoaderCircle className={s.spinner} size={13} />
                            ) : bad ? (
                              <CircleAlert className={s.alertIcon} size={13} />
                            ) : (
                              <CheckCircle2 className={s.doneIcon} size={13} />
                            )}
                          </span>
                          <div className={s.stepBody}>
                            <div className={s.stepHeading}>
                              <strong>{toolLabel}</strong>
                              <span className={s.stepStatus}>
                                {unverified(step) ? (en ? 'Result unconfirmed' : '结果未确认') : stepOutcome(step, en)}
                              </span>
                              {Number.isFinite(step.duration_ms) && (
                                <span className={s.duration}>
                                  <Clock3 size={12} aria-hidden /> {step.duration_ms} ms
                                </span>
                              )}
                            </div>
                            {step.preview && <p className={s.context}>{step.preview}</p>}
                            {step.summary && <p className={s.context}>{step.summary}</p>}
                            {step.sources?.filter(source => /^https?:\/\//i.test(source.url || '')).map(source => {
                              const meta = [source.source_domain?.trim(), source.source_provider?.trim()].filter(Boolean).join(' · ')
                              return (
                                <a
                                  key={source.url}
                                  href={source.url}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className={s.source}
                                  title={source.snippet || source.title || source.url}
                                >
                                  {source.title || (en ? 'Source' : '来源')}
                                  {meta && (
                                    <span style={{ marginLeft: 5, fontSize: '0.88em', opacity: 0.72, textDecoration: 'none', display: 'inline-block' }}>
                                      ({meta})
                                    </span>
                                  )}
                                </a>
                              )
                            })}
                          </div>
                        </li>
                      )
                    })}
                  </ol>
                )
              }
              return null
            })}

            {working && (actionProgress || (!hasRunningTool && !hasActiveThinking)) && (
              <div className={s.workLiveFooter} role="status">
                <LoaderCircle className={s.spinner} size={13} aria-hidden />
                <span>
                  {actionProgress || (hasTools
                    ? (en ? `Synthesizing answer from ${allSteps.length} steps…` : `正在综合 ${allSteps.length} 步结果并生成回复…`)
                    : (en ? 'Thinking…' : '正在思考…'))}
                </span>
              </div>
            )}

            {(stopReason || canRecover || execution?.needsConfirmation || isIncomplete || recoverError) && (
              <div className={s.workCardFooter}>
                {stopReason && (
                  <span>{stops[stopReason]?.[en ? 1 : 0] || (en ? 'Tool loop stopped' : '工具流程已结束')}</span>
                )}
                {execution?.needsConfirmation && (
                  <span>{en ? 'Waiting for your confirmation before writing.' : '已生成草案，等待你的确认后才写入。'}</span>
                )}
                {canRecover && (
                  <button type="button" className={s.recover} disabled={recovering} onClick={() => void recover()}>
                    <RotateCcw size={13} aria-hidden />
                    {recovering ? (en ? 'Loading…' : '正在读取…') : (en ? 'View saved steps' : '查看已保存步骤')}
                  </button>
                )}
                {canRecover && (
                  <button type="button" className={s.recover} disabled={journalLoading} onClick={() => void readEventJournal()}>
                    <History size={13} aria-hidden />
                    {journalLoading ? (en ? 'Loading events…' : '正在读取事件…')
                      : journal ? (en ? 'Load more events' : '加载更多事件')
                        : (en ? 'View durable events' : '查看持久化事件')}
                  </button>
                )}
                {journal && (
                  <div className={s.eventJournal}>
                    <ol className={s.journalList}>
                      {journal.events.map(event => (
                        <li key={event.event_id}>
                          <span className={s.journalSeq}>#{event.seq}</span>
                          <strong>{event.type.replace(/_/g, ' ')}</strong>
                          {event.tool && <> · {en ? toolNamesEn[event.tool] || event.tool : event.tool}</>}
                          {event.status && <> · {event.status}</>}
                          {Number.isFinite(event.duration_ms) && <> · {event.duration_ms} ms</>}
                        </li>
                      ))}
                    </ol>
                    <span className={s.journalHint}>
                      {en ? 'Metadata replay only; no model tokens or tools are re-executed.'
                        : '仅回放执行元数据，不恢复原模型输出，也不会重新执行工具。'}
                    </span>
                  </div>
                )}
                {journalError && <span role="alert">{journalError}</span>}
                {snapshot?.can_continue_from_checkpoint && !resumed && (
                  <div className={s.resumeConfirm}>
                    <label>
                      <input type="checkbox" checked={resumeConsent} disabled={resuming}
                        onChange={event => setResumeConsent(event.target.checked)} />
                      {en ? 'I understand this starts a new billable model call. Only read-only tools are allowed.'
                        : '我确认：恢复会发起新的模型调用，可能产生费用，且只允许读取工具。'}
                    </label>
                    <button type="button" className={s.recover} disabled={resuming || !resumeConsent}
                      onClick={() => void resumeFromCheckpoint()}>
                      <RotateCcw size={13} aria-hidden />
                      {resuming ? (en ? 'Continuing…' : '正在继续执行…') : (en ? 'Continue from checkpoint' : '从检查点继续执行')}
                    </button>
                  </div>
                )}
                {resumeText && <p role="status" className={s.context}>{resumeText}</p>}
                {resumed && <span role="status">{en ? 'Continuation saved in the conversation.' : '恢复执行已保存到对话。'}</span>}
                {recoverError && <span role="alert">{recoverError}</span>}
              </div>
            )}
          </div>
        </div>
      </div>
    </section>
  )
}
