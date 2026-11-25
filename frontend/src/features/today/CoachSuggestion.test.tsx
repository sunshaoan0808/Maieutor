import { describe, expect, it } from 'vitest'
import type { CoachNudge } from '../../services/coachApi'
import { localDay } from '../../lib/dates'
import { todayCoachSuggestion } from './CoachSuggestion'

const NOW = new Date(2026, 10, 13, 14, 30)
const today = localDay(NOW)

function nudge(overrides: Partial<CoachNudge> = {}): CoachNudge {
  return {
    id: 'cn_1', skill_id: 'learning_priority', status: 'pending',
    title: '学习建议', body: '今天先做两道练习题。',
    suggested_action: { type: 'open_route', route: '/review' },
    priority: 'medium', channel: 'agent_panel', requires_confirmation: false,
    explainability: { proactive: { window_key: 'midday' } },
    created_at: NOW.toISOString(),
    expires_at: new Date(NOW.valueOf() + 60_000).toISOString(),
    ...overrides,
  } as CoachNudge
}

describe('Today proactive coach suggestion', () => {
  it('selects the first still actionable proactive nudge from today', () => {
    const good = nudge()
    expect(todayCoachSuggestion([nudge({ status: 'dismissed' }), good], today, NOW)?.id).toBe(good.id)
    expect(todayCoachSuggestion([nudge({ status: 'shown' })], today, NOW)?.status).toBe('shown')
  })

  it('excludes ordinary reactive suggestions, dismissed and expired messages', () => {
    expect(todayCoachSuggestion([nudge({ explainability: {} })], today, NOW)).toBeNull()
    expect(todayCoachSuggestion([nudge({ status: 'completed' })], today, NOW)).toBeNull()
    expect(todayCoachSuggestion([nudge({ expires_at: new Date(NOW.valueOf() - 1).toISOString() })], today, NOW)).toBeNull()
  })

  it('never leaks yesterday\'s or next-day suggestions into today', () => {
    const yesterday = new Date(NOW.valueOf() - 86_400_000)
    expect(todayCoachSuggestion([nudge({ created_at: yesterday.toISOString() })], today, NOW)).toBeNull()
    const tomorrow = new Date(NOW.valueOf() + 86_400_000)
    expect(todayCoachSuggestion([nudge({ created_at: tomorrow.toISOString() })], today, NOW)).toBeNull()
  })

  it('fails closed on invalid server timestamps', () => {
    expect(todayCoachSuggestion([nudge({ created_at: 'not-a-date' })], today, NOW)).toBeNull()
    expect(todayCoachSuggestion([nudge({ expires_at: 'not-a-date' })], today, NOW)).toBeNull()
  })
})
