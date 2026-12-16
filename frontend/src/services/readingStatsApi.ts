import { apiFetch } from './apiClient'

/* ---------------------------------------------------------------------------
   Reading statistics — active reading time reported by the reader and the
   aggregated view used by the progress page.
   ------------------------------------------------------------------------- */

export type ReadingMode = 'text' | 'pdf' | 'epub'

export interface ReadingHeartbeatPayload {
  material_id: number
  seconds: number
  mode?: ReadingMode
}

export interface ReadingHeartbeatResult {
  material_id: number
  duration_seconds: number
  started_at: string
  ended_at: string
}

export interface ReadingDailyStat {
  date: string
  seconds: number
}

export interface ReadingStats {
  days: number
  time_zone: string
  today_seconds: number
  window_seconds: number
  streak_days: number
  peak_hour: number | null
  hourly: number[]
  daily: ReadingDailyStat[]
}

export async function sendReadingHeartbeat(
  materialId: number,
  seconds: number,
  mode?: ReadingMode,
): Promise<ReadingHeartbeatResult> {
  const payload: ReadingHeartbeatPayload = { material_id: materialId, seconds }
  if (mode) payload.mode = mode
  return await apiFetch<ReadingHeartbeatResult>('/api/reading/heartbeat', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export async function fetchReadingStats(days = 30): Promise<ReadingStats> {
  return await apiFetch<ReadingStats>(`/api/reading/stats?days=${days}`)
}
