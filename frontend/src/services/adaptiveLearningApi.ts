import { apiFetch } from './apiClient'

export interface LearningAvailability {
  id: number | null
  goal_id: number
  time_zone: string
  default_minutes: number
  weekday_minutes: Record<string, number>
  auto_shift_unlocked: boolean
  planning_mode: 'legacy' | 'adaptive'
  revision: number
  persisted: boolean
  last_auto_shift_at: string | null
  date_overrides?: Array<{
    id: number
    local_date: string
    available_minutes: number
    revision: number
  }>
}

export interface AdaptivePlanBlock {
  kind: 'fixed_task' | 'roadmap_task' | 'due_review'
  task_id: number | null
  virtual_key?: string | null
  roadmap_node_key: string | null
  title: string
  block_minutes: number | null
  estimated_remaining_minutes: number | null
  estimate_status: string
  estimate_source?: string | null
  planner_origin: string | null
  review_schedule_id?: number | null
  scheduled_date?: string | null
  date_locked: boolean
  movable: boolean
}

export interface AdaptivePlanDay {
  local_date: string
  capacity_minutes: number
  actual_minutes: number
  available_after_actual_minutes: number
  remaining_capacity_minutes: number
  planned_minutes: number
  blocks: AdaptivePlanBlock[]
}

export interface AdaptivePlan {
  goal: { id: number; title: string; deadline: string | null }
  roadmap_version: { id: number; version: number; direction_key: string }
  availability: LearningAvailability
  from: string
  days: number
  preview_hash: string
  daily: AdaptivePlanDay[]
  time_summary: {
    daily: Array<{
      local_date: string
      recorded_minutes: number
      manual_minutes: number
      actual_minutes: number
      unknown_actual_records: number
      interrupted_minutes: number
      distracted_minutes: number
    }>
    unknown_actual_records: number
    unassigned_minutes: number
  }
  review_due_count: number
  goal_review_due_count: number
  goal_due_reviews: Array<{
    review_schedule_id: number
    item_type: string
    item_id: number
    scheduled_date: string | null
    title: string
  }>
  review_time_estimated: boolean
  estimate_model: Record<string, {
    sample_count: number
    median_minutes: number | null
    estimate_minutes: number
    estimate_source: string
  }>
  next_action: {
    kind: 'due_review' | 'roadmap_task'
    local_date: string
    title: string
    roadmap_node_key: string | null
    block_minutes: number | null
    task_id: number | null
    review_schedule_id?: number | null
  } | null
  eta: {
    estimated_finish_date: string | null
    reason: string | null
    deadline_risk: boolean
    deadline: string | null
    basis: string
  }
  changes: {
    create_tasks: Array<Record<string, unknown>>
    move_tasks: Array<{ task_id: number; from_date: string | null; to_date: string }>
    unknown_estimate_tasks: Array<Record<string, unknown>>
    unscheduled_after_horizon: Array<Record<string, unknown>>
    external_tasks_not_moved: Array<Record<string, unknown>>
    route_blocked_by?: Record<string, unknown> | null
  }
  today: {
    local_date: string
    budget_minutes: number | null
    actual_minutes: number
    remaining_capacity_minutes: number | null
    unallocated_after_plan_minutes: number | null
  }
  limitations: string[]
}

export interface AdaptivePlanConfirmResult {
  status: 'confirmed'
  goal_id: number
  roadmap_version_id: number
  availability_revision: number
  planning_mode: 'adaptive'
  auto_shift_unlocked: boolean
  created_tasks: Array<{
    id: number
    title: string
    planned_date: string
    roadmap_node_key: string
    estimated_minutes: number
  }>
  moved_tasks: Array<{ id: number; from_date: string | null; to_date: string }>
  preview_hash: string
}

export async function getLearningAvailability(goalId: number): Promise<LearningAvailability> {
  return apiFetch<LearningAvailability>(`/api/goals/${goalId}/availability`)
}

export async function updateLearningAvailability(
  goalId: number,
  payload: {
    time_zone?: string
    default_minutes?: number
    weekday_minutes?: Record<string, number>
    auto_shift_unlocked?: boolean
    expected_revision?: number
  },
): Promise<LearningAvailability> {
  return apiFetch<LearningAvailability>(`/api/goals/${goalId}/availability`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export async function setLearningDayOverride(
  goalId: number,
  localDate: string,
  payload: { available_minutes: number | null; expected_revision?: number },
) {
  return apiFetch<{
    goal_id: number
    local_date: string
    available_minutes: number | null
    revision: number
    deleted?: boolean
  }>(`/api/goals/${goalId}/availability/dates/${localDate}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export async function getAdaptivePlan(
  goalId: number,
  options: { from?: string; days?: number } = {},
): Promise<AdaptivePlan> {
  const params = new URLSearchParams()
  if (options.from) params.set('from', options.from)
  params.set('days', String(options.days ?? 7))
  return apiFetch<AdaptivePlan>(`/api/goals/${goalId}/adaptive-plan?${params.toString()}`)
}

export async function confirmAdaptivePlan(
  goalId: number,
  payload: {
    from: string
    days: number
    preview_hash: string
    auto_shift_unlocked: boolean
  },
): Promise<AdaptivePlanConfirmResult> {
  return apiFetch<AdaptivePlanConfirmResult>(`/api/goals/${goalId}/adaptive-plan/confirm`, {
    method: 'POST',
    headers: { 'Idempotency-Key': crypto.randomUUID() },
    body: JSON.stringify(payload),
  })
}

export async function addManualStudyTime(payload: {
  goal_id: number
  task_id?: number | null
  roadmap_node_key?: string | null
  local_date?: string | null
  started_at?: string | null
  ended_at?: string | null
  minutes?: number | null
  note?: string | null
}) {
  return apiFetch<{ created: boolean; entry: Record<string, unknown> }>('/api/study-time/manual', {
    method: 'POST',
    body: JSON.stringify({ ...payload, client_record_id: crypto.randomUUID() }),
  })
}

export async function voidManualStudyTime(entryId: number) {
  return apiFetch<Record<string, unknown>>(`/api/study-time/manual/${entryId}`, {
    method: 'DELETE',
  })
}
