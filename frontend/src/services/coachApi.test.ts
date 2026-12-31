import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  confirmCoachNudgeDraft,
  detectCoachChatEvent,
  getProactiveCalibration,
  markPendingCoachNudgesShown,
  recordFrictionAction,
  recordOpeningProbeAnswer,
  startCoachNudgeAction,
  type CoachNudge,
} from './coachApi'

describe('coachApi emotional event classifier', () => {
  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('detects low motivation text', () => {
    expect(detectCoachChatEvent('我学不进去了')).toBe('chat.low_motivation_detected')
    expect(detectCoachChatEvent("I can't study today")).toBe('chat.low_motivation_detected')
  })

  it('detects frustration before generic low motivation', () => {
    expect(detectCoachChatEvent('我感觉自己很差，什么都做不到')).toBe('chat.frustration_detected')
    expect(detectCoachChatEvent('I feel hopeless')).toBe('chat.frustration_detected')
  })

  it('detects overload as a minimum-next-step event', () => {
    expect(detectCoachChatEvent('任务太多了，我不知道先做什么')).toBe('chat.overload_detected')
    expect(detectCoachChatEvent('too much homework, where to start?')).toBe('chat.overload_detected')
  })

  it('returns null for neutral text', () => {
    expect(detectCoachChatEvent('请解释一下这段材料')).toBeNull()
  })

  it('marks each visible pending nudge once and leaves existing lifecycle states alone', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      id: 'nudge-1',
      status: 'shown',
    }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)
    const nudges = [
      { id: 'nudge-1', status: 'pending', channel: 'agent_panel' },
      { id: 'nudge-1', status: 'pending', channel: 'agent_panel' },
      { id: 'nudge-2', status: 'accepted', channel: 'agent_panel' },
      { id: 'nudge-silent', status: 'pending', channel: 'silent_prep' },
    ] as CoachNudge[]

    const marked = await markPendingCoachNudgesShown(nudges)

    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/coach/nudges/nudge-1/shown',
      expect.objectContaining({ method: 'POST' }),
    )
    expect(marked).toEqual([{ id: 'nudge-1', status: 'shown' }])
  })

  it('starts a Coach action before handing it to a real learning surface', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      ok: true,
      idempotent: false,
      nudge: { id: 'nudge-1', status: 'started', route: '/pomodoro', requires_confirmation: false },
      attempt: { id: 'ca-1', nudge_id: 'nudge-1', action_type: 'start_focus', action_payload: {}, status: 'started' },
    }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)

    const started = await startCoachNudgeAction('nudge-1')

    expect(started?.attempt.id).toBe('ca-1')
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/coach/nudges/nudge-1/start',
      expect.objectContaining({ method: 'POST' }),
    )
  })

  it('confirms a Coach plan draft explicitly instead of writing on navigation', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ ok: true, result: { route: '/plans' } }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)

    await confirmCoachNudgeDraft('nudge-1', 'ca-1')

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/coach/nudges/nudge-1/draft/confirm',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ attempt_id: 'ca-1' }) }),
    )
  })

  it('records an original opening-probe answer without closing learning commitments', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({
      ok: true,
      idempotent: false,
      event_id: 42,
      hook_id: 'chk:brief-1',
      hint_exposure: 'no_system_hint_shown',
      external_aid: 'unknown',
      commitment_closed: false,
    }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)

    const payload = {
      hook_id: 'chk:brief-1',
      conversation_id: 9,
      turn_id: 'turn-1',
      user_answer: '我觉得二级索引只存主键是为了减少写入维护成本',
      role: 'check' as const,
      concept_id: 7,
      commitment_id: 'retest:3',
    }
    const res = await recordOpeningProbeAnswer(payload)

    expect(res?.ok).toBe(true)
    expect(res?.commitment_closed).toBe(false)
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/coach/probes/answer',
      expect.objectContaining({ method: 'POST', body: JSON.stringify(payload) }),
    )
  })

  it('persists friction opt-out / escape actions and reads two-layer calibration report', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.includes('/friction/action')) {
        return new Response(JSON.stringify({
          ok: true,
          commitment_id: 'task:12',
          action: 'opt_out',
          opted_out: true,
        }), { status: 200, headers: { 'Content-Type': 'application/json' } })
      }
      return new Response(JSON.stringify({
        window_days: 30,
        generated_at: '2026-12-01T00:00:00Z',
        proximal_behavior: {
          probe_answers_total: 4,
          probe_answers_check: 3,
          probe_answers_explore: 1,
          avg_answer_chars: 42,
          friction_escapes_used: 1,
          friction_opt_outs: 0,
          shown_ignored: 0,
          too_disruptive: 0,
        },
        delayed_transfer: {
          retest_completed: 3,
          retest_passed: 1,
          retest_failed: 2,
          independent_passed: 1,
          delayed_pass_rate: 0.3333,
          sample_sufficient: true,
        },
        calibration: {
          status: 'false_prosperity_warning',
          prefer_check_over_explore: true,
          reason: 'Delayed independent transfer is below threshold.',
        },
      }), { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    vi.stubGlobal('fetch', fetchMock)

    const action = await recordFrictionAction({ commitment_id: 'task:12', action: 'opt_out', goal_id: 2 })
    expect(action?.opted_out).toBe(true)

    const report = await getProactiveCalibration(30)
    expect(report?.calibration.status).toBe('false_prosperity_warning')
    expect(report?.delayed_transfer.sample_sufficient).toBe(true)
  })
})
