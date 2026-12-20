import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Bug, Compass, Eye, RefreshCw } from 'lucide-react'
import { Badge, Button, Confirm, Notice, Page, PageHeader, ProgressBar, Skeleton, Switch, toast } from '../../ui'
import {
  cancelAgentJob,
  confirmAgentKernelAction,
  confirmAgentMemoryCandidate,
  controlAgentProfileItem,
  executeAgentAction,
  getAgentActionDraft,
  getAgentBrief,
  getAgentCoreProfile,
  getAgentGoalContext,
  getAgentGoalContextActionDraft,
  getAgentProactiveRuntimeStatus,
  getAgentStatus,
  getWeeklyLearningReport,
  ignoreAgentMemoryCandidate,
  listAgentMemoryCandidates,
  prepareAgentKernel,
  prepareAgentKernelAction,
  recordAgentActionFeedback,
  runAgentMemoryLearning,
  runPreparedAgentKernel,
  streamAgentJobEvents,
  triggerAgentTask,
  type AgentAction,
  type AgentActionDraftResponse,
  type AgentKernelActionDraftResponse,
  type AgentMemoryCandidate,
  type AgentNegativeReasonCode,
  type AgentPersonalizationItem,
  type AgentRuntimeInfo,
} from '../../services/agentApi'
import {
  getCoachNudgeReplay,
  isSilentPrepNudge,
  listCoachNudges,
  markCoachNudgeShown,
  recordCoachNudgeFeedback,
  startCoachNudgeAction,
  updateCoachPreferences,
  type CoachFeedbackOutcome,
  type CoachNudge,
  type CoachNudgeReplay,
} from '../../services/coachApi'
import { findConceptAssociations, type AssociationRecallResponse } from '../../services/associationApi'
import { getCoachExperimentReport, getNorthStarMetrics } from '../../services/analyticsApi'
import { syncEngine } from '../../sync/SyncEngine'
import { usePageChrome } from '../../app/shell/shellStore'
import { qk } from '../../app/queryClient'
import { coachNudgeRoute, routeWithCoachAttempt } from '../../app/coachRoutes'
import { AssociationRecall, DraftDialog, GoalPanel, NextActions } from './Actions'
import { CoachNudges, ReplayDialog } from './CoachNudges'
import { BehaviourMetrics, ProactiveChecks, WeeklyReport } from './Insights'
import { MemoryReview, Personalization } from './Understanding'
import { AgentRuntime } from './Runtime'
import {
  FEEDBACK_EFFECTIVENESS,
  RISK,
  activeKernelJobId,
  autonomyLabel,
  feedbackNotes,
  localTimeZone,
  type FeedbackOutcome,
  type ProfileOperation,
} from './agentModel'
import s from './agent.module.css'

const agentKey = {
  runtime: ['agent', 'runtime'] as const,
  proactive: ['agent', 'proactive-status'] as const,
  nudges: [...qk.coachNudges, 'agent-panel'] as const,
  weekly: (tz: string) => ['agent', 'weekly-report', tz] as const,
  north: (tz: string) => ['analytics', 'north-star', tz] as const,
  experiment: ['analytics', 'coach-experiment'] as const,
}

type Draft = AgentActionDraftResponse | AgentKernelActionDraftResponse
type Job = Record<string, unknown>

const NUDGE_FEEDBACK_COPY: Partial<Record<CoachFeedbackOutcome, string>> = {
  accepted: '已采纳建议；准备好后再开始行动',
  started: '已开始行动；完成后记得回来确认',
  completed: '已记录完成，Coach 会据此调整后续建议',
  abandoned: '已记录本次未继续，Coach 会避免重复施压',
}

export function AgentPage() {
  const navigate = useNavigate()
  const qc = useQueryClient()
  const tz = localTimeZone()
  const [useLlm, setUseLlm] = useState(false)
  const [showDebug, setShowDebug] = useState(false)
  const [profileHistoryOpen, setProfileHistoryOpen] = useState(false)
  const [memoryOpen, setMemoryOpen] = useState(false)
  const [metricsOpen, setMetricsOpen] = useState(false)
  const [refreshing, setRefreshing] = useState(false)
  const [activeJob, setActiveJob] = useState<string | null>(null)

  usePageChrome({ title: '教练工作台' })

  const runtimeEnabled = showDebug || profileHistoryOpen || Boolean(activeJob)

  // Eager queries (4): brief, goal context, nudges, proactive checks.
  const brief = useQuery({ queryKey: qk.brief(useLlm), queryFn: () => getAgentBrief(useLlm) })
  const goal = useQuery({ queryKey: qk.goalContext(), queryFn: () => getAgentGoalContext() })
  const proactive = useQuery({ queryKey: agentKey.proactive, queryFn: getAgentProactiveRuntimeStatus })
  const nudges = useQuery({ queryKey: agentKey.nudges, queryFn: () => listCoachNudges(undefined, 8) })

  // Lazy queries (5): only fetched once their real disclosure/panel opens (or active kernel job exists).
  const runtime = useQuery({ queryKey: agentKey.runtime, queryFn: getAgentStatus, enabled: runtimeEnabled })
  const candidates = useQuery({ queryKey: qk.memoryCandidates, queryFn: listAgentMemoryCandidates, enabled: memoryOpen })
  const core = useQuery({ queryKey: qk.coreProfile, queryFn: getAgentCoreProfile, enabled: memoryOpen })
  const north = useQuery({ queryKey: agentKey.north(tz), queryFn: () => getNorthStarMetrics(28, tz), staleTime: 5 * 60_000, enabled: metricsOpen })
  const experiment = useQuery({ queryKey: agentKey.experiment, queryFn: () => getCoachExperimentReport(28), staleTime: 5 * 60_000, enabled: metricsOpen })
  // The weekly review is generated on request; a cached copy (e.g. from the report page) shows at once.
  const weekly = useQuery({ queryKey: agentKey.weekly(tz), queryFn: () => getWeeklyLearningReport(tz), enabled: false })

  const refreshAll = useCallback(async () => {
    setRefreshing(true)
    const activeKeys: ReadonlyArray<readonly unknown[]> = [
      ['agent', 'brief'],
      ['agent', 'goal-context'],
      agentKey.proactive,
      agentKey.nudges,
      ...(runtimeEnabled ? [agentKey.runtime] : []),
      ...(memoryOpen ? [qk.memoryCandidates, qk.coreProfile] : []),
      ...(metricsOpen ? [agentKey.north(tz), agentKey.experiment] : []),
    ]
    await Promise.all(activeKeys.map(queryKey => qc.invalidateQueries({ queryKey, refetchType: 'active' })))
    setRefreshing(false)
  }, [memoryOpen, metricsOpen, qc, runtimeEnabled, tz])

  const refreshRuntime = useCallback(
    () => qc.invalidateQueries({ queryKey: agentKey.runtime, refetchType: runtimeEnabled ? 'active' : 'none' }),
    [qc, runtimeEnabled],
  )

  /** A task may have been written: pull it into the offline store and today's lists. */
  const tasksWritten = useCallback(() => {
    void syncEngine.syncAll()
    void qc.invalidateQueries({ queryKey: qk.dashboard })
    void qc.invalidateQueries({ queryKey: qk.goals })
  }, [qc])

  /* ---------------- Coach nudges ---------------- */

  const patchNudges = useCallback(
    (fn: (list: CoachNudge[]) => CoachNudge[]) => qc.setQueryData<CoachNudge[] | null>(agentKey.nudges, prev => (prev ? fn(prev) : prev)),
    [qc],
  )

  // Mark a pending user-facing suggestion as shown only when its row is actually visible in a foreground tab.
  const shownInFlight = useRef(new Set<string>())
  const shownDone = useRef(new Set<string>())
  const markNudgeVisible = useCallback(
    async (nudge: CoachNudge) => {
      if (nudge.status !== 'pending' || isSilentPrepNudge(nudge)) return
      const id = nudge.id
      if (!id || shownInFlight.current.has(id) || shownDone.current.has(id)) return
      shownInFlight.current.add(id)
      try {
        const shown = await markCoachNudgeShown(id)
        if (!shown) return
        shownDone.current.add(id)
        patchNudges(list => list.map(n => (n.id === shown.id && n.status === 'pending' ? { ...n, ...shown } : n)))
      } catch {
        // Exposure tracking is best-effort and must never block learner actions.
      } finally {
        shownInFlight.current.delete(id)
      }
    },
    [patchNudges],
  )

  const [association, setAssociation] = useState<AssociationRecallResponse | null>(null)
  const [expanded, setExpanded] = useState<Set<number>>(new Set())
  const setAssociationStatus = (nudgeId: string, status: string) =>
    setAssociation(cur => (cur?.nudge?.id === nudgeId ? { ...cur, nudge: { ...cur.nudge, status } } : cur))

  const nudgeFeedback = async (nudge: CoachNudge, outcome: CoachFeedbackOutcome) => {
    const result = await recordCoachNudgeFeedback(nudge.id, { outcome })
    if (!result) {
      toast.error('Coach 反馈记录失败')
      return false
    }
    toast.success(NUDGE_FEEDBACK_COPY[outcome] || '已记录 Coach 反馈')
    patchNudges(list => list.map(n => (n.id === nudge.id ? { ...n, status: result.status as CoachNudge['status'] } : n)))
    setAssociationStatus(nudge.id, result.status)
    void qc.invalidateQueries({ queryKey: qk.coachNudges })
    return true
  }

  const restoreAssociation = (nudge: CoachNudge) => {
    const associations = nudge.explainability?.associations
    if (!Array.isArray(associations) || associations.length === 0) return false
    setAssociation({
      associations,
      event: nudge.event_id ? { id: nudge.event_id, event_type: 'association.recalled' } : null,
      nudge: {
        id: nudge.id,
        skill_id: nudge.skill_id,
        title: nudge.title,
        body: nudge.body,
        status: nudge.status,
        suggested_action: nudge.suggested_action,
        explainability: nudge.explainability,
      },
    })
    setExpanded(new Set())
    return true
  }

  const startNudge = async (nudge: CoachNudge) => {
    const started = await startCoachNudgeAction(nudge.id)
    if (!started) {
      toast.error('无法开始这条 Coach 建议，请刷新后重试')
      return
    }
    const active = { ...nudge, ...started.nudge, action_attempt: started.attempt } as CoachNudge
    patchNudges(list => list.map(n => (n.id === nudge.id ? active : n)))
    setAssociationStatus(nudge.id, active.status)
    toast.success(started.idempotent ? '继续这条 Coach 行动' : '已开始行动；完成后会自动关联真实学习行为')
    if (active.skill_id === 'association_recall' && restoreAssociation(active)) return
    const route = coachNudgeRoute(active)
    if (route) navigate(routeWithCoachAttempt(route, started.attempt, nudge.id))
  }

  const [replay, setReplay] = useState<CoachNudgeReplay | null>(null)
  const [replayLoading, setReplayLoading] = useState(false)
  const showReplay = async (nudge: CoachNudge) => {
    setReplayLoading(true)
    const data = await getCoachNudgeReplay(nudge.id)
    setReplayLoading(false)
    if (!data) {
      toast.error('暂时无法读取这条 Coach 回放')
      return
    }
    setReplay(data)
  }

  /* ---------------- Association recall ---------------- */

  const [assocText, setAssocText] = useState('')
  const [assocLoading, setAssocLoading] = useState(false)
  const assocShown = useRef(new Set<string>())
  const assocFeedback = useRef(new Set<string>())

  const recall = async () => {
    const text = assocText.trim()
    if (!text) {
      toast.warning('请输入要联想的学习内容')
      return
    }
    setAssocLoading(true)
    try {
      const result = await findConceptAssociations(text)
      setAssociation(result)
      setExpanded(new Set())
      const nudge = result.nudge
      if (nudge) {
        patchNudges(list => (list.some(n => n.id === nudge.id) ? list : [nudge as CoachNudge, ...list]))
        if (!assocShown.current.has(nudge.id)) {
          assocShown.current.add(nudge.id)
          const shown = await markCoachNudgeShown(nudge.id)
          if (!shown) assocShown.current.delete(nudge.id)
          else {
            shownDone.current.add(shown.id)
            patchNudges(list => list.map(n => (n.id === shown.id && n.status === 'pending' ? { ...n, ...shown } : n)))
            setAssociation(cur =>
              cur?.nudge?.id === shown.id && cur.nudge.status === 'pending'
                ? { ...cur, nudge: { ...cur.nudge, status: shown.status } }
                : cur,
            )
          }
        }
      }
      if (result.associations.length === 0) toast.info('暂未找到有历史记录支持的关联')
    } catch {
      toast.error('联想请求失败，请稍后重试')
    } finally {
      setAssocLoading(false)
    }
  }

  const associationFeedback = async (outcome: CoachFeedbackOutcome) => {
    const nudgeId = association?.nudge?.id
    const key = `${nudgeId}:${outcome}`
    if (!nudgeId || assocFeedback.current.has(key)) return
    assocFeedback.current.add(key)
    const result = await recordCoachNudgeFeedback(nudgeId, { outcome })
    if (!result) {
      assocFeedback.current.delete(key)
      toast.error('Coach 反馈记录失败')
      return
    }
    patchNudges(list => list.map(n => (n.id === nudgeId ? { ...n, status: result.status as CoachNudge['status'] } : n)))
    if (outcome === 'completed') toast.success('已记录这次联想处理')
    setAssociationStatus(nudgeId, outcome === 'completed' ? 'completed' : result.status)
  }

  const toggleAssociation = (conceptId: number) => {
    const opening = !expanded.has(conceptId)
    setExpanded(prev => {
      const next = new Set(prev)
      if (next.has(conceptId)) next.delete(conceptId)
      else next.add(conceptId)
      return next
    })
    if (opening) void associationFeedback('accepted')
  }

  /* ---------------- Next actions & drafts ---------------- */

  const [draft, setDraft] = useState<Draft | null>(null)
  const [drafting, setDrafting] = useState<string | null>(null)
  const [executing, setExecuting] = useState(false)

  const openDraft = async (action: AgentAction) => {
    setDrafting(action.id)
    const data = await getAgentActionDraft(action.id, useLlm, action.preview_id)
    setDrafting(null)
    if (!data || (action.preview_id && data.preview_id !== action.preview_id)) {
      toast.error('生成行动草案失败，请刷新后重试')
      return
    }
    if (!data.requires_confirmation) {
      void recordAgentActionFeedback(action.id, { outcome: 'accepted', notes: '从 Agent 页面跳转执行' })
      navigate(data.draft.route || action.route)
      return
    }
    setDraft(data)
  }

  const openFocusDraft = async () => {
    const focus = goal.data?.today_focus
    if (!focus) return
    if (!focus.requires_confirmation) {
      navigate(focus.route || '/agent')
      return
    }
    setDrafting('focus')
    const data = await getAgentGoalContextActionDraft(focus.action_id)
    setDrafting(null)
    if (!data) {
      toast.error('生成目标行动草案失败，请刷新后重试')
      return
    }
    setDraft(data)
  }

  const executeKernelDraft = async (prepared: AgentKernelActionDraftResponse) => {
    setExecuting(true)
    const result = await confirmAgentKernelAction(prepared.job_id, prepared.action.id, prepared.draft_id)
    setExecuting(false)
    if (!result) {
      toast.error('行动确认失败；没有写入任务，请刷新后重试')
      return
    }
    setDraft(null)
    if (result.idempotent) toast.info('这条行动已经确认过，没有重复创建')
    else if (result.status === 'created') toast.success('已按确认草案创建任务')
    else if (result.status === 'skipped_duplicate') toast.info('同名今日任务已存在，没有重复创建')
    else toast.success('已记录行动，正在打开执行页面')
    if (result.status === 'created') tasksWritten()
    await refreshRuntime()
    if (result.route) navigate(result.route)
  }

  const confirmDraft = async () => {
    if (!draft) return
    if ('draft_id' in draft) {
      await executeKernelDraft(draft)
      return
    }
    if (!draft.preview_id) {
      toast.error('缺少行动预览凭据，请刷新后重新预览')
      return
    }
    setExecuting(true)
    const result = await executeAgentAction(draft.action.id, useLlm, draft.preview_id)
    setExecuting(false)
    if (!result || result.preview_id !== draft.preview_id) {
      toast.error('暂时无法确认结果，可重试原草案。若草案失效，请刷新后重新预览。')
      return
    }
    if (result.idempotent) toast.info('这条行动已经确认过，没有重复创建')
    else if (result.status === 'skipped_duplicate') toast.info('同名今日任务已存在，没有重复创建')
    else toast.success(result.status === 'created' ? '已创建今日任务' : '已记录行动')
    setDraft(null)
    if (result.status === 'created') tasksWritten()
    void qc.invalidateQueries({ queryKey: ['agent', 'goal-context'] })
    void qc.invalidateQueries({ queryKey: qk.brief(false) })
    void qc.invalidateQueries({ queryKey: qk.brief(true), refetchType: 'none' })
    if (result.route) navigate(result.route)
  }

  const sendFeedback = async (action: AgentAction, outcome: FeedbackOutcome, reason?: AgentNegativeReasonCode) => {
    const result = await recordAgentActionFeedback(action.id, {
      outcome,
      notes: feedbackNotes(outcome, reason),
      effectiveness: FEEDBACK_EFFECTIVENESS[outcome],
      reason_code: reason,
    })
    if (!result) {
      toast.error('反馈记录失败')
      return
    }
    toast.success('已记录反馈，Agent 下次会参考')
    void qc.invalidateQueries({ queryKey: ['agent', 'brief'] })
  }

  const operateProfile = async (item: AgentPersonalizationItem, op: ProfileOperation) => {
    const result = await controlAgentProfileItem(item.id, op)
    if (!result) {
      toast.error('画像操作失败，请刷新后重试')
      return
    }
    toast.success('已更新画像控制，Agent 下次会参考')
    void qc.invalidateQueries({ queryKey: ['agent', 'brief'] })
    void refreshRuntime()
  }

  /* ---------------- Long-term memory ---------------- */

  const [memoryBusy, setMemoryBusy] = useState<number | 'run' | null>(null)
  const refreshMemory = () =>
    Promise.all([qc.invalidateQueries({ queryKey: qk.memoryCandidates }), qc.invalidateQueries({ queryKey: qk.coreProfile })])

  const runMemory = async () => {
    setMemoryBusy('run')
    const result = await runAgentMemoryLearning()
    setMemoryBusy(null)
    if (!result) {
      toast.error('长期记忆学习失败，请稍后重试')
      return
    }
    toast.success(result.message || `已检查长期记忆：确认 ${result.confirmed ?? 0}，待确认 ${result.staged ?? 0}`)
    await refreshMemory()
  }

  const confirmMemory = async (c: AgentMemoryCandidate, lock: boolean) => {
    setMemoryBusy(c.id)
    const result = await confirmAgentMemoryCandidate(c.id, { lock })
    setMemoryBusy(null)
    if (!result) {
      toast.error('确认记忆失败，请稍后重试')
      return
    }
    toast.success(lock ? '已确认并锁定这条长期记忆' : '已确认这条长期记忆')
    await refreshMemory()
  }

  const ignoreMemory = async (c: AgentMemoryCandidate, reason: 'ignored' | 'inaccurate') => {
    setMemoryBusy(c.id)
    const result = await ignoreAgentMemoryCandidate(c.id, { reason })
    setMemoryBusy(null)
    if (!result) {
      toast.error('更新待确认记忆失败，请稍后重试')
      return
    }
    toast.success(reason === 'inaccurate' ? '已标记为不准确' : '已忽略这条记忆')
    await refreshMemory()
  }

  /* ---------------- Weekly review & proactive checks ---------------- */

  const [weeklyLoading, setWeeklyLoading] = useState(false)
  const generateWeekly = async () => {
    setWeeklyLoading(true)
    const report = await qc.fetchQuery({ queryKey: agentKey.weekly(tz), queryFn: () => getWeeklyLearningReport(tz), staleTime: 0 })
    setWeeklyLoading(false)
    if (!report) toast.error('本周复盘暂时无法生成，请稍后重试')
  }

  const [proactiveSaving, setProactiveSaving] = useState(false)
  const [confirmProactive, setConfirmProactive] = useState(false)
  const saveProactive = async (enabled: boolean) => {
    setProactiveSaving(true)
    const saved = await updateCoachPreferences({ enabled: enabled ? true : proactive.data?.preference.enabled, proactive_enabled: enabled })
    setProactiveSaving(false)
    if (!saved) {
      toast.error('主动检查设置保存失败，请稍后重试')
      return
    }
    await Promise.all([qc.invalidateQueries({ queryKey: agentKey.proactive }), qc.invalidateQueries({ queryKey: qk.coachPreferences })])
    toast.success(enabled ? '已开启低频复习检查；不会自动修改学习数据' : '已关闭后台复习检查')
  }

  /* ---------------- Runtime / kernel ---------------- */

  const [agentLoading, setAgentLoading] = useState<string | null>(null)
  const [kernelLoading, setKernelLoading] = useState<string | null>(null)
  const [kernelActionLoading, setKernelActionLoading] = useState<string | null>(null)
  const [trace, setTrace] = useState<{ jobId: string; logs: Job[] } | null>(null)
  const streamAbort = useRef<AbortController | null>(null)

  useEffect(() => {
    if (runtime.data) setActiveJob(activeKernelJobId(runtime.data))
  }, [runtime.data])
  useEffect(() => () => streamAbort.current?.abort(), [])

  const watchJob = async (jobId: string) => {
    streamAbort.current?.abort()
    const controller = new AbortController()
    streamAbort.current = controller
    setTrace({ jobId, logs: [] })
    const outcome = await streamAgentJobEvents(
      jobId,
      {
        onSnapshot: job => {
          if (['pending', 'running', 'cancelling'].includes(String(job.status || ''))) setActiveJob(jobId)
        },
        onLog: log => {
          const id = String(log.id || '')
          setTrace(cur =>
            !cur || cur.jobId !== jobId || (id && cur.logs.some(l => String(l.id || '') === id)) ? cur : { jobId, logs: [...cur.logs, log].slice(-40) },
          )
        },
        onTerminal: () => setActiveJob(cur => (cur === jobId ? null : cur)),
        onTimeout: () => toast.info('实时跟踪窗口已结束；任务仍会保留，可稍后重新打开回放'),
        onError: () => toast.warning('实时步骤暂时不可用；任务执行和持久化不受影响'),
      },
      controller.signal,
    )
    if (streamAbort.current === controller) streamAbort.current = null
    if (outcome === 'terminal') await refreshRuntime()
    return outcome
  }

  const runAgent = async (agent: 'study_plan' | 'review' | 'chat') => {
    setAgentLoading(agent)
    const payload = agent === 'chat' ? { tool: 'search_notes', query: '', limit: 5 } : {}
    const result = await triggerAgentTask(agent, agent === 'chat' ? 'search_notes' : 'run', payload)
    setAgentLoading(null)
    if (!result) {
      toast.error('Agent 任务执行失败')
      return
    }
    qc.setQueryData<AgentRuntimeInfo | null>(agentKey.runtime, result.runtime)
    toast.success(result.result.summary)
    await refreshRuntime()
    if (agent !== 'chat') await refreshAll()
  }

  const runKernel = async (resumeFromJobId?: string) => {
    setKernelLoading(resumeFromJobId || 'new')
    const prepared = await prepareAgentKernel(resumeFromJobId)
    const jobId = String(prepared?.job?.id || '')
    if (!jobId) {
      setKernelLoading(null)
      toast.error('AgentKernel 任务准备失败，请稍后重试')
      return
    }
    setActiveJob(jobId)
    await refreshRuntime()
    const streaming = watchJob(jobId)
    const result = await runPreparedAgentKernel(jobId)
    setKernelLoading(null)
    if (!result) {
      toast.error('AgentKernel 运行未完成；任务记录已保留，请刷新查看状态')
      await refreshRuntime()
      return
    }
    if (result.status === 'completed') toast.success(result.strategy || '已结合学习记录整理下一步建议')
    else if (result.status === 'fallback' && result.fallback?.source === 'rules')
      toast.info('暂时无法完成这次分析，已提供可执行的学习建议', { description: '你可以先执行其中一步，或稍后从记录继续。' })
    else if (result.status === 'unavailable') toast.warning('当前未配置可用的 Agent 模型；运行记录已保留，可稍后继续')
    else if (result.status === 'cancelled') toast.info('AgentKernel 已取消，没有执行写入')
    else if (result.error === 'daily_cost_budget_exceeded')
      toast.warning('今日 AgentKernel 预算已用完，没有继续调用模型', { description: '预算按 UTC 每日重置，现有运行记录仍可回放。' })
    else if (result.error === 'cost_budget_exceeded')
      toast.warning('本次 AgentKernel 运行已达到成本上限，没有继续调用模型', { description: 'checkpoint 和运行记录已保留。' })
    else toast.warning('AgentKernel 未完成；运行记录已保留，可沿用原目标安全重试')
    await streaming
    await refreshRuntime()
  }

  const cancelJob = async (jobId: string) => {
    const result = await cancelAgentJob(jobId)
    if (!result) {
      toast.error('取消请求失败')
      return
    }
    toast.info(result.changed ? '已请求取消，当前只读步骤结束后停止' : '该运行已在取消或已经结束')
    await refreshRuntime()
  }

  const prepareKernelAction = async (jobId: string, action: AgentAction) => {
    setKernelActionLoading(`${jobId}:${action.id}`)
    const prepared = await prepareAgentKernelAction(jobId, action.id)
    setKernelActionLoading(null)
    if (!prepared) {
      toast.error('Kernel 行动草案暂不可用；可继续使用上方的稳定行动建议')
      return
    }
    if (prepared.status === 'completed' && prepared.execution_result) {
      toast.info('这条行动已经确认过，没有重复执行')
      await refreshRuntime()
      if (prepared.execution_result.route) navigate(prepared.execution_result.route)
      return
    }
    if (!prepared.requires_confirmation) {
      await executeKernelDraft(prepared)
      return
    }
    setDraft(prepared)
  }

  /* ---------------- Render ---------------- */

  const b = brief.data
  const risk = b ? RISK[b.risk_level] : undefined
  const personalization = b?.context?.personalization

  return (
    <Page width="wide">
      <PageHeader
        kicker={
          <>
            <Compass aria-hidden />
            自主学习 Agent
          </>
        }
        title="教练工作台"
        lead="Agent 根据你的目标、任务、复习和反馈准备下一步。任何写入都先生成草案，由你确认后才执行。"
        actions={
          <>
            <label className={s.toggle}>
              <Switch checked={useLlm} onCheckedChange={setUseLlm} ariaLabel="高级规划" />
              高级规划
            </label>
            <Button variant="ghost" icon={<Bug />} aria-pressed={showDebug} onClick={() => setShowDebug(v => !v)}>
              {showDebug ? '隐藏调试' : '调试'}
            </Button>
            <Button icon={<RefreshCw />} loading={refreshing} onClick={() => void refreshAll()}>
              刷新感知
            </Button>
          </>
        }
      />

      {brief.isError && !b ? (
        <Notice
          tone="danger"
          title="加载 Agent 简报失败"
          className={s.block}
          actions={
            <Button size="sm" onClick={() => void brief.refetch()}>
              重试
            </Button>
          }
        />
      ) : (
        <section className={s.brief} data-risk={b?.risk_level} aria-label="Agent 简报">
          <div className={s.briefText}>
            {brief.isLoading ? (
              <>
                <Skeleton height={22} width="60%" />
                <Skeleton height={14} width="85%" style={{ marginTop: 10 }} />
              </>
            ) : (
              <>
                <p className={s.briefFocus}>
                  <Eye aria-hidden />
                  {b?.current_focus || 'Agent 正在观察你的学习状态'}
                </p>
                <p className={s.briefSummary}>{b?.state_summary || '暂无简报，请刷新后查看。'}</p>
                {b?.planner?.source === 'llm' && (
                  <p className={s.meta}>
                    LLM 规划：{b.planner.strategy || '已启用增强规划'}
                    {b.planner.fallback_plan && ` · 保底方案：${b.planner.fallback_plan}`}
                  </p>
                )}
              </>
            )}
          </div>
          <dl className={s.briefStats}>
            <div>
              <dt>自主等级</dt>
              <dd>{b ? autonomyLabel(b.autonomy_level) : '—'}</dd>
              <span className={s.meta}>按学习天数、长期记忆和行为数据判断</span>
            </div>
            <div>
              <dt>准备度</dt>
              <dd className={s.num}>{b ? Math.round(b.readiness_score || 0) : '—'}</dd>
              <ProgressBar value={(b?.readiness_score || 0) / 100} label="准备度" color={b?.risk_level === 'high' ? 'var(--mx-danger)' : undefined} />
            </div>
            <div>
              <dt>风险</dt>
              <dd>{risk ? <Badge tone={risk.tone}>{risk.label}</Badge> : '—'}</dd>
              <span className={s.meta}>由复习积压、过期任务、今日启动和走神率综合判断</span>
            </div>
          </dl>
        </section>
      )}

      <div className={s.layout}>
        <div className={s.main}>
          <GoalPanel ctx={goal.data} loading={goal.isLoading} focusLoading={drafting === 'focus'} onFocus={() => void openFocusDraft()} onNavigate={navigate} />
          <NextActions
            actions={b?.next_actions ?? []}
            loading={brief.isLoading}
            draftingId={drafting}
            onDraft={a => void openDraft(a)}
            onHelpful={a => void sendFeedback(a, 'helpful')}
            onNegative={(a, outcome, reason) => void sendFeedback(a, outcome, reason)}
          />
          <CoachNudges
            nudges={nudges.data ?? []}
            loading={nudges.isLoading}
            onRefresh={() => void qc.invalidateQueries({ queryKey: agentKey.nudges })}
            onFeedback={nudgeFeedback}
            onStart={startNudge}
            onReplay={n => void showReplay(n)}
            onVisible={markNudgeVisible}
          />
          <AssociationRecall
            text={assocText}
            onTextChange={setAssocText}
            loading={assocLoading}
            result={association}
            expanded={expanded}
            onRecall={() => void recall()}
            onToggle={toggleAssociation}
            onDone={() => void associationFeedback('completed')}
            onNavigate={navigate}
          />
          <WeeklyReport report={weekly.data} loading={weeklyLoading} onGenerate={() => void generateWeekly()} onNavigate={navigate} />
          <Personalization
            data={personalization}
            runtimeLogs={runtime.data?.profile_control_logs}
            runtimeLogsLoading={personalization?.profile_control_logs === undefined && profileHistoryOpen && (runtime.isPending || (runtime.isFetching && !runtime.data))}
            runtimeLogsLoaded={personalization?.profile_control_logs !== undefined || runtime.isFetched}
            loading={brief.isLoading}
            onHistoryToggle={setProfileHistoryOpen}
            onOperate={operateProfile}
          />
          <MemoryReview
            candidates={candidates.data ?? []}
            coreProfile={core.data}
            open={memoryOpen}
            onToggle={setMemoryOpen}
            loaded={candidates.isFetched && core.isFetched}
            loading={memoryOpen && (candidates.isPending || core.isPending)}
            busy={memoryBusy}
            onRun={() => void runMemory()}
            onConfirm={(c, lock) => void confirmMemory(c, lock)}
            onIgnore={ignoreMemory}
          />
        </div>

        <aside className={s.side} aria-label="状态与反馈">
          <section className={s.panel} aria-labelledby="agent-signals">
            <div className={s.panelHead}>
              <h2 id="agent-signals" className={s.panelTitle}>
                关注信号
              </h2>
            </div>
            {brief.isLoading ? (
              <div className={s.panelBody}>
                <Skeleton height={48} radius={8} />
              </div>
            ) : (b?.watch_signals ?? []).length === 0 ? (
              <p className={s.panelLead}>暂时没有需要特别留意的信号。</p>
            ) : (
              <ul className={`${s.bullets} ${s.panelBody}`}>
                {b?.watch_signals.map(sig => (
                  <li key={sig}>{sig}</li>
                ))}
              </ul>
            )}
          </section>
          <ProactiveChecks status={proactive.data} saving={proactiveSaving} onChange={on => (on ? setConfirmProactive(true) : void saveProactive(false))} />
          <BehaviourMetrics
            report={north.data}
            experiment={experiment.data}
            open={metricsOpen}
            onToggle={setMetricsOpen}
            loading={metricsOpen && (north.isPending || experiment.isPending)}
            onRefresh={() => {
              void qc.invalidateQueries({ queryKey: agentKey.north(tz), refetchType: 'active' })
              void qc.invalidateQueries({ queryKey: agentKey.experiment, refetchType: 'active' })
            }}
          />
        </aside>
      </div>

      {showDebug && (
        <AgentRuntime
          context={b?.context}
          runtime={runtime.data}
          loading={runtime.isPending || (runtime.isFetching && !runtime.data)}
          agentLoading={agentLoading}
          kernelLoading={kernelLoading}
          activeKernelJobId={activeJob}
          trace={trace}
          kernelActionLoading={kernelActionLoading}
          onRunAgent={name => void runAgent(name)}
          onRunKernel={id => void runKernel(id)}
          onCancel={id => void cancelJob(id)}
          onWatch={id => void watchJob(id)}
          onPrepareAction={(id, action) => void prepareKernelAction(id, action)}
        />
      )}

      <DraftDialog draft={draft} loading={executing} onCancel={() => setDraft(null)} onConfirm={() => void confirmDraft()} />
      <ReplayDialog replay={replay} loading={replayLoading} onClose={() => setReplay(null)} />
      <Confirm
        open={confirmProactive}
        onOpenChange={setConfirmProactive}
        title="开启后台复习检查？"
        description="系统会低频检查是否有复习积压，只在 Agent 面板准备一条可选建议。它不会自动创建任务、修改计划或开始番茄钟。"
        confirmLabel="开启检查"
        cancelLabel="暂不开启"
        onConfirm={() => saveProactive(true)}
      />
    </Page>
  )
}
