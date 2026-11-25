import { apiFetch } from './apiClient'

export interface CoachNextActionView {
  kind: string
  reason: string
  label: string
  route: string
}

export function getCoachNextAction(goalId?: number): Promise<CoachNextActionView> {
  const query = goalId === undefined ? '' : `?goal_id=${encodeURIComponent(goalId)}`
  return apiFetch(`/api/coach/context/next-action${query}`)
}
import type { ConceptAssociation } from './associationApi'

export type CoachEventType =
  | 'chat.low_motivation_detected'
  | 'chat.frustration_detected'
  | 'chat.overload_detected'
  | 'pomodoro.interrupted'
  | 'pomodoro.distracted'
  | 'pomodoro.completed'
  | 'review.debt_high'
  | 'learning.priority_detected'
  | 'app.inactive_returned'
  | 'app.evaluate'

export type CoachNudgeStatus = 'pending' | 'shown' | 'accepted' | 'started' | 'snoozed' | 'dismissed' | 'completed' | 'abandoned' | 'expired'
export type CoachChannel = 'chat_inline' | 'in_app_nudge' | 'agent_panel' | 'desktop_notification'

export type CoachFeedbackOutcome =
  | 'helpful'
  | 'accepted'
  | 'started'
  | 'completed'
  | 'abandoned'
  | 'later'
  | 'snoozed'
  | 'dismissed'
  | 'too_disruptive'
  | 'too_hard'
  | 'too_easy'
  | 'irrelevant'
  | 'not_my_style'

export type CoachActionAttemptStatus = 'started' | 'completed' | 'abandoned' | 'expired'

export interface CoachActionAttempt {
  id: string
  nudge_id: string
  action_type: string
  route?: string | null
  action_payload: Record<string, any>
  status: CoachActionAttemptStatus
  started_at?: string | null
  observed_at?: string | null
  completed_at?: string | null
  abandoned_at?: string | null
  linked_event_id?: number | null
  linked_event_type?: string | null
  outcome_source?: string | null
}

export interface CoachEvent {
  id: string
  user_id: number
  event_type: string
  source: string
  severity: string
  payload: Record<string, any>
  dedupe_key?: string | null
  occurred_at?: string | null
  created_at?: string | null
}

export interface CoachNudge {
  id: string
  event_id?: string | null
  skill_id: string
  channel: CoachChannel
  priority: 'high' | 'medium' | 'low'
  title: string
  body: string
  suggested_action: {
    type?: string
    label?: string
    route?: string
    [key: string]: any
  }
  route?: string | null
  requires_confirmation: boolean
  draft?: Record<string, any> | null
  explainability?: {
    reason?: string
    signals?: string[]
    sources?: Array<{
      type?: string
      id?: number | string
      title?: string
      route?: string
      snippet?: string
      category?: string
    }>
    context_terms?: string[]
    policy?: {
      reason?: string
      evidence?: string[]
    }
    source?: {
      type?: string
      endpoint?: string
      event_id?: string
    }
    associations?: ConceptAssociation[]
  } | null
  status: CoachNudgeStatus
  expires_at?: string | null
  created_at?: string | null
  updated_at?: string | null
  action_attempt?: CoachActionAttempt | null
}

export interface CoachNudgeStartResponse {
  ok: boolean
  idempotent: boolean
  nudge: Pick<CoachNudge, 'id' | 'status' | 'route' | 'requires_confirmation'>
  attempt: CoachActionAttempt
}

export type CoachAssessment = {
  version: number; status: string; review_status?: string
  support_groups: number; counter_groups: number; unknown_groups: number
  reason?: string; verified: false
}
export type CoachUnderstanding = {
  backend: 'sql'; snapshot_at?: string; outcome_known: boolean
  hypotheses: Array<{ id: string; generated_version: number; redacted: boolean; statement?: string
    generated?: CoachAssessment; current?: CoachAssessment
    evidence?: Array<{ id: string; version: string }> }>
  reassessments: Array<{ event_id: number; at: string; state: string; outcome: string; source: string
    hypotheses: Array<{ id: string; before: CoachAssessment; after: CoachAssessment; changed: boolean }> }>
}

export interface CoachNudgeReplay {
  understanding?: CoachUnderstanding
  nudge: Pick<CoachNudge, 'id' | 'skill_id' | 'status' | 'title' | 'route' | 'suggested_action' | 'requires_confirmation' | 'explainability'>
  trigger_event_id?: string | null
  attempts: CoachActionAttempt[]
  timeline: Array<{ id: number; event_type: string; timestamp?: string | null; payload?: Record<string, any> }>
}

export interface CoachNudgeDraft {
  nudge: CoachNudge
  draft: {
    intent?: string
    date?: string
    items?: Array<{ title?: string; task_type?: string }>
    [key: string]: any
  }
}

export interface CoachNudgeDraftConfirmation {
  ok: boolean
  result: {
    route?: string | null
    created?: Record<string, any>
    message?: string
  }
  attribution?: {
    attempt?: CoachActionAttempt
  }
}

export interface CoachPolicyResult {
  should_intervene: boolean
  intervention_type?: string | null
  priority: 'high' | 'medium' | 'low'
  skill_id?: string | null
  channel?: string | null
  cooldown_until?: string | null
  reason: string
  evidence: string[]
  requires_confirmation: boolean
}

export interface CoachEvaluateResponse {
  nudge: CoachNudge | null
  policy: CoachPolicyResult
  event: CoachEvent | Record<string, any>
}

export interface CoachPersona {
  id: string
  name: string
  source: 'preset' | 'imported' | 'custom'
  intro: string
  sample: string
  greeting: string
  active: boolean
  is_default: boolean
}

export async function getCoachPersonas(): Promise<CoachPersona[]> {
  return await apiFetch<CoachPersona[]>('/api/coach/personas')
}

export interface PersonaCheck {
  name: string
  fields: Record<string, string>
  removed: Array<{ text: string; reason: 'distress' | 'emotional_pressure' | 'human_impersonation' | 'policy_override'; field: string }>
  retained_sentences: number
  character_count: number
  usable_characters: number
  valid: boolean
  first_mes: string
}
export interface PersonaPreview {
  status: 'ready' | 'skipped' | 'rejected'
  first_mes: string
  examples: { greeting: string; review: string } | null
  preview_token: string | null
}
export interface PersonaDetail {
  id: string
  name: string
  fields: Record<string, string>
  check_report: Pick<PersonaCheck, 'removed' | 'retained_sentences'>
  created_at: string
}
export const checkPersonaCard = (name: string, text: string) =>
  apiFetch<PersonaCheck>('/api/coach/personas/check', { method: 'POST', body: JSON.stringify({ name, text }) })
export const previewPersonaCard = (name: string, text: string, use_ai: boolean, signal?: AbortSignal) =>
  apiFetch<PersonaPreview>('/api/coach/personas/preview', { method: 'POST', body: JSON.stringify({ name, text, use_ai }), signal })
export const savePersonaCard = (name: string, text: string, activate: boolean, preview_token: string | null) =>
  apiFetch<{ id: string; name: string; active: boolean }>('/api/coach/personas', { method: 'POST', body: JSON.stringify({ name, text, activate, preview_token }) })
export const getPersonaDetail = (id: string) => apiFetch<PersonaDetail>('/api/coach/personas/' + encodeURIComponent(id))
export const renamePersona = (id: string, name: string) =>
  apiFetch('/api/coach/personas/' + encodeURIComponent(id), { method: 'PATCH', body: JSON.stringify({ name }) })
export const deletePersona = (id: string) => apiFetch('/api/coach/personas/' + encodeURIComponent(id), { method: 'DELETE' })
export const regeneratePersona = (id: string) =>
  apiFetch<PersonaPreview>('/api/coach/personas/' + encodeURIComponent(id) + '/preview', { method: 'POST' })

export const completeProactivityOnboarding = () =>
  apiFetch<CoachPreferences>('/api/coach/preferences/onboarding-complete', { method: 'POST' })

export const acknowledgeDependencyNotice = () =>
  apiFetch<{ show: boolean }>('/api/coach/notices/dependency/ack', { method: 'POST' })

export interface CoachPreferences {
  proactivity_level?: 'quiet' | 'medium' | 'active'
  ai_judgement_enabled?: boolean
  sleep_consolidation_enabled?: boolean
  proactivity_onboarded?: boolean
  today_nudges_sent?: number
  today_nudge_cap?: number
  ai_model_call_cap?: number
  next_window_at?: string | null
  windows?: Array<{ id: string; time: string; kinds: string[]; scheduled_at: string }>
  study_window_time?: string
  study_window_default?: boolean
  dependency_notice_due?: boolean
  persona_id?: string | null
  review_reminder_enabled: boolean
  review_reminder_time: string
  enabled: boolean
  proactive_enabled: boolean
  desktop_notifications_enabled: boolean
  time_zone: string
  time_zone_auto: boolean
  quiet_hours_start?: string | null
  quiet_hours_end?: string | null
  max_nudges_per_day: number
  min_minutes_between_nudges: number
  allowed_channels: string[]
  disabled_skill_ids: string[]
  proactive_last_evaluated_at?: string | null
  proactive_next_evaluate_at?: string | null
  proactive_failure_count?: number
  updated_at?: string | null
}

export async function recordCoachEvent(body: {
  event_type: CoachEventType | string
  source?: string
  payload?: Record<string, any>
  severity?: string
  dedupe_key?: string
}): Promise<CoachEvent> {
  return await apiFetch<CoachEvent>('/api/coach/events', {
    method: 'POST',
    body: JSON.stringify({
      source: 'frontend',
      payload: {},
      severity: 'info',
      ...body,
    }),
  })
}

export async function evaluateCoach(body: {
  event_id?: string
  event?: {
    event_type: CoachEventType | string
    source?: string
    channel?: CoachChannel | string
    payload?: Record<string, any>
    severity?: string
    dedupe_key?: string
  }
  include_recent_notes?: boolean
  include_memories?: boolean
} = {}): Promise<CoachEvaluateResponse | null> {
  try {
    return await apiFetch<CoachEvaluateResponse>('/api/coach/evaluate', {
      method: 'POST',
      body: JSON.stringify(body),
    })
  } catch {
    return null
  }
}

export async function listCoachNudges(status?: CoachNudgeStatus, limit = 20): Promise<CoachNudge[] | null> {
  try {
    const qs = new URLSearchParams()
    if (status) qs.set('status', status)
    qs.set('limit', String(limit))
    return await apiFetch<CoachNudge[]>(`/api/coach/nudges?${qs.toString()}`)
  } catch {
    return null
  }
}

export async function markCoachNudgeShown(nudgeId: string): Promise<CoachNudge | null> {
  try {
    return await apiFetch<CoachNudge>(`/api/coach/nudges/${encodeURIComponent(nudgeId)}/shown`, {
      method: 'POST',
    })
  } catch {
    return null
  }
}

export async function markPendingCoachNudgesShown(nudges: CoachNudge[]): Promise<CoachNudge[]> {
  const pendingIds = Array.from(new Set(
    nudges
      .filter((nudge) => nudge.status === 'pending')
      .map((nudge) => nudge.id)
      .filter(Boolean),
  ))
  const results = await Promise.all(pendingIds.map((nudgeId) => markCoachNudgeShown(nudgeId)))
  return results.filter((nudge): nudge is CoachNudge => nudge !== null)
}

export async function recordCoachNudgeFeedback(
  nudgeId: string,
  body: { outcome: CoachFeedbackOutcome; notes?: string },
): Promise<{ ok: boolean; nudge_id: string; status: string } | null> {
  try {
    return await apiFetch<{ ok: boolean; nudge_id: string; status: string }>(`/api/coach/nudges/${encodeURIComponent(nudgeId)}/feedback`, {
      method: 'POST',
      body: JSON.stringify(body),
    })
  } catch {
    return null
  }
}

export async function startCoachNudgeAction(nudgeId: string): Promise<CoachNudgeStartResponse | null> {
  try {
    return await apiFetch<CoachNudgeStartResponse>(`/api/coach/nudges/${encodeURIComponent(nudgeId)}/start`, {
      method: 'POST',
    })
  } catch {
    return null
  }
}

export async function getCoachNudgeReplay(nudgeId: string): Promise<CoachNudgeReplay | null> {
  try {
    return await apiFetch<CoachNudgeReplay>(`/api/coach/nudges/${encodeURIComponent(nudgeId)}/replay`)
  } catch {
    return null
  }
}

export async function getCoachNudgeDraft(nudgeId: string): Promise<CoachNudgeDraft | null> {
  try {
    return await apiFetch<CoachNudgeDraft>(`/api/coach/nudges/${encodeURIComponent(nudgeId)}/draft`)
  } catch {
    return null
  }
}

export async function confirmCoachNudgeDraft(
  nudgeId: string,
  attemptId: string,
): Promise<CoachNudgeDraftConfirmation | null> {
  try {
    return await apiFetch<CoachNudgeDraftConfirmation>(`/api/coach/nudges/${encodeURIComponent(nudgeId)}/draft/confirm`, {
      method: 'POST',
      body: JSON.stringify({ attempt_id: attemptId }),
    })
  } catch {
    return null
  }
}

export async function getCoachSkills(): Promise<Array<Record<string, any>> | null> {
  try {
    return await apiFetch<Array<Record<string, any>>>('/api/coach/skills')
  } catch {
    return null
  }
}

export async function getCoachPreferences(): Promise<CoachPreferences | null> {
  try {
    return await apiFetch<CoachPreferences>('/api/coach/preferences')
  } catch {
    return null
  }
}

export async function updateCoachPreferences(patch: Partial<CoachPreferences>): Promise<CoachPreferences | null> {
  try {
    return await apiFetch<CoachPreferences>('/api/coach/preferences', {
      method: 'PATCH',
      body: JSON.stringify(patch),
    })
  } catch {
    return null
  }
}

export function detectCoachChatEvent(text: string): CoachEventType | null {
  const normalized = text.trim().toLowerCase()
  if (!normalized) return null
  if (/(自杀|不想活|伤害自己|结束生命|suicide|self-harm)/i.test(normalized)) {
    return 'chat.frustration_detected'
  }
  if (/(太多了|不知道先做什么|无从下手|来不及|任务太多|压得喘不过气|overwhelmed|too much|where to start)/i.test(normalized)) {
    return 'chat.overload_detected'
  }
  if (/(很差|我太差|废物|崩溃|烦死|气死|失败|做不到|讨厌学习|frustrated|angry|hopeless|i suck|i'm bad)/i.test(normalized)) {
    return 'chat.frustration_detected'
  }
  if (/(学不进去|不想学|没动力|坚持不下去|不想继续|太累了|cannot study|can't study|no motivation)/i.test(normalized)) {
    return 'chat.low_motivation_detected'
  }
  return null
}
