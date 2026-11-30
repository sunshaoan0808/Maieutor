import type { Tone } from '../../ui'
import type {
  AgentAction,
  AgentBrief,
  AgentCoreProfile,
  AgentMemoryCandidate,
  AgentNegativeReasonCode,
  AgentRuntimeInfo,
} from '../../services/agentApi'
import type { CoachActionAttempt, CoachNudge } from '../../services/coachApi'

/*
 * Pure helpers for the Agent workbench: labels, kernel job readers and the
 * parsing of loosely-typed evidence / profile payloads.
 */

export const NEGATIVE_REASONS: Array<{ key: AgentNegativeReasonCode; label: string }> = [
  { key: 'too_long', label: '太长' },
  { key: 'too_late', label: '太晚' },
  { key: 'too_easy', label: '太简单' },
  { key: 'too_hard', label: '太难' },
  { key: 'too_disruptive', label: '太打扰' },
  { key: 'irrelevant_to_goal', label: '和当前目标无关' },
  { key: 'already_known', label: '已经掌握' },
  { key: 'other', label: '其他原因' },
]

export type NegativeOutcome = 'later' | 'useless' | 'dismissed'
export type FeedbackOutcome = 'helpful' | NegativeOutcome

export const FEEDBACK_NOTES: Record<FeedbackOutcome, string> = {
  helpful: '用户认为该建议有帮助',
  later: '用户选择稍后再处理该建议',
  useless: '用户认为该建议无用',
  dismissed: '用户拒绝该建议',
}

export const FEEDBACK_EFFECTIVENESS: Record<FeedbackOutcome, number> = { helpful: 0.9, later: 0.45, useless: 0.1, dismissed: 0.1 }

export function feedbackNotes(outcome: FeedbackOutcome, reason?: AgentNegativeReasonCode): string {
  if (!reason) return FEEDBACK_NOTES[outcome]
  return `${FEEDBACK_NOTES[outcome]}：${NEGATIVE_REASONS.find(r => r.key === reason)?.label ?? reason}`
}

export type ProfileOperation = 'ignore' | 'inaccurate' | 'lock' | 'unlock' | 'restore'

export const PROFILE_OPERATIONS: Record<ProfileOperation, { label: string; title: string }> = {
  ignore: { label: '不再使用这条', title: '之后不再让这条画像影响建议？' },
  inaccurate: { label: '这不准确', title: '把这条画像标记为不准确？' },
  lock: { label: '锁定', title: '锁定这条画像理解？' },
  unlock: { label: '取消锁定', title: '取消锁定后允许 Agent 继续更新这条理解？' },
  restore: { label: '恢复', title: '恢复这条画像理解？' },
}

export const PRIORITY: Record<AgentAction['priority'], { label: string; tone: Tone }> = {
  high: { label: '优先', tone: 'danger' },
  medium: { label: '其次', tone: 'warning' },
  low: { label: '可缓', tone: 'success' },
}

export const RISK: Record<AgentBrief['risk_level'], { label: string; tone: Tone }> = {
  high: { label: '高', tone: 'danger' },
  medium: { label: '中', tone: 'warning' },
  low: { label: '低', tone: 'success' },
}

export function autonomyLabel(level?: string): string {
  if (level === 'copilot+') return 'Copilot+ · 深度协同'
  if (level === 'copilot') return 'Copilot · 主动协同'
  if (level === 'coach') return 'Coach · 教练引导'
  return 'Observe · 观察学习'
}

/* ---------------- Coach nudges ---------------- */

export const NUDGE_STATUS: Record<CoachNudge['status'], { label: string; tone: Tone }> = {
  pending: { label: '待展示', tone: 'neutral' },
  shown: { label: '已展示', tone: 'neutral' },
  accepted: { label: '已采纳', tone: 'ink' },
  started: { label: '进行中', tone: 'ink' },
  snoozed: { label: '稍后提醒', tone: 'warning' },
  dismissed: { label: '已忽略', tone: 'neutral' },
  completed: { label: '已完成', tone: 'success' },
  abandoned: { label: '未继续', tone: 'neutral' },
  expired: { label: '已过期', tone: 'neutral' },
}

export function attemptLabel(status?: CoachActionAttempt['status'] | null): string {
  const labels: Record<string, string> = {
    started: '等待真实学习行为',
    completed: '已由学习行为完成',
    abandoned: '行动已中止',
    expired: '行动窗口已结束',
  }
  return labels[String(status || '')] || '行动待确认'
}

export const attemptTone = (status?: string | null): Tone => (status === 'completed' ? 'success' : status === 'started' ? 'ink' : 'neutral')

const TIMELINE: Record<string, string> = {
  'coach.nudge.created': '建议已生成',
  'coach.nudge.shown': '建议已展示',
  'coach.nudge.accepted': '用户已采纳',
  'coach.nudge.started': '开始行动',
  'coach.nudge.completed': '行动已完成',
  'coach.nudge.abandoned': '行动未继续',
  'coach.nudge.expired': '行动窗口已结束',
  'pomodoro.started': '番茄钟已开始',
  'pomodoro.completed': '番茄钟已完成',
  'pomodoro.interrupted': '番茄钟已中断',
  'review.completed': '复习已完成',
}
export const timelineLabel = (eventType: string) => TIMELINE[eventType] ?? eventType

export const SOURCE_KIND: Record<string, string> = {
  note: '笔记',
  wrong_question: '错题',
  review: '复习',
  concept: '知识点',
  goal: '目标',
  evaluation: '评估',
  chapter_quiz: '小测',
  memory: '记忆',
  hypothesis: '经验',
}
export const sourceKind = (type?: string) => SOURCE_KIND[type ?? ''] ?? '依据'

/* ---------------- Kernel jobs ---------------- */

type Job = Record<string, unknown>
const ACTIVE = ['pending', 'running', 'cancelling']

const obj = (v: unknown): Record<string, unknown> => (v && typeof v === 'object' ? (v as Record<string, unknown>) : {})

export const jobId = (job: Job) => String(job.id || '')
export const jobStatus = (job: Job) => String(job.status || '')
export const isActiveJob = (job: Job) => ACTIVE.includes(jobStatus(job))

export function activeKernelJobId(runtime: AgentRuntimeInfo | null | undefined): string | null {
  const active = (runtime?.task_queue ?? []).find(job => job.agent === 'kernel' && isActiveJob(job))
  return active?.id ? String(active.id) : null
}

export function kernelActions(job: Job): AgentAction[] {
  const actions = obj(job.result).next_actions
  if (!Array.isArray(actions)) return []
  return actions.filter((item): item is AgentAction => {
    const r = obj(item)
    return typeof r.id === 'string' && typeof r.title === 'string'
  })
}

export function kernelUsesRulesFallback(job: Job): boolean {
  const result = obj(job.result)
  return result.status === 'fallback' && obj(result.fallback).source === 'rules'
}

export function kernelActionExecution(job: Job, actionId: string): Record<string, unknown> | null {
  const execution = obj(obj(job.result).action_executions)[actionId]
  return execution && typeof execution === 'object' ? (execution as Record<string, unknown>) : null
}

export function logTone(status: unknown): Tone {
  const s = String(status || '')
  if (s === 'failed') return 'danger'
  if (s === 'finish' || s === 'completed') return 'success'
  if (s === 'cancelled' || s === 'interrupted') return 'warning'
  return 'ink'
}

/* ---------------- Evidence / profile parsing ---------------- */

export function compactValue(value: unknown): string {
  if (value === null || value === undefined) return ''
  if (Array.isArray(value)) return value.map(compactValue).filter(Boolean).join('；')
  if (typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>)
      .map(([k, v]) => `${k}: ${compactValue(v)}`)
      .filter(item => !item.endsWith(': '))
      .join('，')
  }
  return String(value)
}

export function parseEvidence(evidence: AgentMemoryCandidate['evidence'] | AgentCoreProfile['evidence']): string[] {
  if (!evidence) return []
  if (Array.isArray(evidence)) return evidence.map(compactValue).filter(Boolean)
  if (typeof evidence !== 'string') return [compactValue(evidence)].filter(Boolean)
  const trimmed = evidence.trim()
  if (!trimmed) return []
  try {
    const parsed: unknown = JSON.parse(trimmed)
    if (Array.isArray(parsed)) return parsed.map(compactValue).filter(Boolean)
    if (parsed && typeof parsed === 'object') {
      return Object.entries(parsed).map(([k, v]) => `${k}: ${compactValue(v)}`).filter(Boolean)
    }
  } catch {
    // Evidence may already be a plain human-readable sentence.
  }
  return [trimmed]
}

export function coreProfileLines(profile: AgentCoreProfile | null | undefined): string[] {
  const raw = profile?.memory_value?.trim()
  if (!raw) return []
  try {
    const parsed: unknown = JSON.parse(raw)
    if (Array.isArray(parsed)) return parsed.map(item => String(item)).filter(Boolean)
    if (parsed && typeof parsed === 'object') {
      const summary = (parsed as { summary?: unknown }).summary
      if (Array.isArray(summary)) {
        const lines = summary
          .flatMap(group => {
            if (!group || typeof group !== 'object') return [compactValue(group)]
            const category = String((group as { category?: unknown }).category || 'profile')
            const items = (group as { items?: unknown }).items
            if (Array.isArray(items)) return items.slice(0, 4).map(item => `${category}: ${compactValue(item)}`)
            return [`${category}: ${compactValue(group)}`]
          })
          .filter(Boolean)
        if (lines.length > 0) return lines
      }
      return Object.entries(parsed)
        .filter(([k]) => k !== 'summary')
        .map(([k, v]) => `${k}: ${compactValue(v)}`)
        .filter(Boolean)
    }
  } catch {
    // Core profile may be a curated plain-text summary.
  }
  return raw
    .split('\n')
    .map(line => line.trim())
    .filter(Boolean)
}

export function percent(value?: number | null): string {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return '—'
  return `${Math.round(Number(value) * 100)}%`
}

export const localTimeZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC'
