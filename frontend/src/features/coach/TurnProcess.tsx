import { useEffect, useState } from 'react'
import { CheckCircle2, ChevronDown, ChevronRight, CircleAlert, Clock3, History, LoaderCircle, RotateCcw } from 'lucide-react'
import { continueExecutionFromCheckpoint, getExecutionEventJournal, getExecutionSnapshot, type ExecutionSnapshot, type ExecutionEventJournal, type ToolProcessEntry, type ChatMessage } from '../../services/chatApi'
import type { ExecutionRunState } from './executionRun'
import { useLocaleStore } from '../../i18n'
import s from './executionTimeline.module.css'

const toolNamesEn: Record<string, string> = {
  search_notes: 'Notes', search_materials: 'Materials', read_material: 'Material text',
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
  add_wrong_question: 'Mistake draft',
}

const stops: Record<string, [string, string]> = {
  max_rounds: ['已到工具步数上限，使用已有结果回答', 'Tool step limit reached; answering from available results'],
  context_full: ['上下文容量不足，使用已有结果回答', 'Context is full; answering from available results'],
  time_budget: ['工具执行时间上限，使用已有结果回答', 'Tool time limit reached; answering from available results'],
}

function stepOutcome(step: ToolProcessEntry, en: boolean) {
  if (step.status === 'error' || step.status === 'failed') return en ? 'Failed' : '失败'
  if (step.status === 'interrupted') return en ? 'Interrupted' : '已中断'
  if (!step.status || step.status === 'running' || step.status === 'started') return en ? 'In progress' : '执行中'
  return en ? 'Completed' : '已完成'
}

export function TurnProcess({
  steps, stopReason, active = false, execution, status, runId, conversationId, onResumed,
}: {
  steps: ToolProcessEntry[]
  stopReason?: string
  active?: boolean
  execution?: ExecutionRunState
  status?: ChatMessage['status']
  runId?: string
  conversationId?: number | null
  onResumed?: () => void | Promise<void>
}) {
  const [expanded, setExpanded] = useState(active)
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

  useEffect(() => {
    setSnapshot(null)
    setRecoverError('')
    setJournal(null)
    setJournalError('')
    setResumeConsent(false)
    setResumeText('')
    setResumed(false)
  }, [runId, conversationId])

  const displaySteps = snapshot?.steps?.length ? snapshot.steps : steps
  const runStatus = active ? execution?.status ?? 'running'
    : execution?.status === 'failed' ? 'failed'
      : snapshot?.status === 'streaming' ? 'interrupted'
        : snapshot?.status ?? (status === 'interrupted' || status === 'streaming' ? 'interrupted' : 'completed')
  const hasProgress = displaySteps.length > 0 || !!stopReason || !!execution?.needsConfirmation
  if (!hasProgress && !active) return null
  if (!hasProgress && active && execution?.phase !== 'tool_execution') return null

  const failed = displaySteps.filter(step => step.status === 'error' || step.status === 'failed').length
  const inProgress = displaySteps.filter(step => !step.status || ['running', 'started', 'interrupted'].includes(step.status)).length
  const done = displaySteps.length - failed - inProgress
  const isIncomplete = runStatus === 'interrupted' || runStatus === 'failed'
  const canRecover = isIncomplete && !!runId && !!conversationId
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
        message => setRecoverError(message))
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
    <section className={s.timeline} aria-label={en ? 'Agent execution timeline' : 'Agent 执行时间线'}>
      <button type="button" className={s.toggle} aria-expanded={expanded} onClick={() => setExpanded(v => !v)}>
        {expanded ? <ChevronDown size={15} aria-hidden /> : <ChevronRight size={15} aria-hidden />}
        <span className={s.heading}>{heading}</span>
        <span className={s.count}>{en ? `${done}/${displaySteps.length} steps` : `${done}/${displaySteps.length} 步完成`}</span>
        {runStatus === 'running' ? <LoaderCircle className={s.spinner} size={14} aria-hidden />
          : failed || isIncomplete ? <CircleAlert size={14} aria-hidden />
            : <CheckCircle2 size={14} aria-hidden />}
      </button>
      {(runStatus === 'running' || isIncomplete) && (
        <p className={s.status} role="status">
          {runStatus === 'running'
            ? liveStep
              ? en ? `${searching ? 'Searching' : 'Running'} ${liveName}`
                : `${searching ? '正在查询' : '正在执行'}：${liveName}`
              : en ? 'Waiting for real tool events' : '等待真实工具事件'
            : en ? 'The response did not finish. Refreshing history does not rerun tools.'
              : '本次回复未正常完成。查看历史不会重新调用工具。'}
        </p>
      )}
      {expanded && (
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
                    <span className={s.stepStatus}>{stepOutcome(step, en)}</span>
                    {Number.isFinite(step.duration_ms) && (
                      <span className={s.duration}><Clock3 size={12} aria-hidden /> {step.duration_ms} ms</span>
                    )}
                  </div>
                  {step.preview && <p className={s.context}>{step.preview}</p>}
                  {step.summary && <p className={s.context}>{step.summary}</p>}
                  {step.sources?.filter(source => /^https?:\/\//i.test(source.url || '')).map(source => (
                    <a key={source.url} href={source.url} target="_blank" rel="noopener noreferrer" className={s.source}>
                      {source.title || (en ? 'Source' : '来源')}
                    </a>
                  ))}
                </div>
              </li>
            )
          })}
        </ol>
      )}
      {(execution?.needsConfirmation || stopReason || canRecover || snapshot) && (
        <div className={s.footer}>
          {execution?.needsConfirmation && <span>{en ? 'Draft pending your confirmation; no write has been executed' : '存在待确认草案，尚未执行写入'}</span>}
          {stopReason && <span>{stops[stopReason]?.[en ? 1 : 0] || (en ? 'Tool execution stopped' : '工具调用已停止')}</span>}
          {canRecover && <button type="button" disabled={recovering} onClick={() => void recover()} className={s.recover}>
            <RotateCcw size={13} aria-hidden />
            {recovering ? en ? 'Checking…' : '查询中…' : en ? 'View saved steps' : '查看已保存步骤'}
          </button>}
          {snapshot && <span><History size={12} aria-hidden />{en ? 'Reconstructed from stored receipts, not an exact SSE replay' : '根据已保存调用记录恢复，非完整流式回放'}</span>}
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
