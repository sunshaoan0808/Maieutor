// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { afterEach, expect, it, vi } from 'vitest'
import { BREAK_PERIOD_MS as PERIOD, CONTINUOUS_GAP_MS as GAP, recordCoachActivity, claimBreakNotice, breakNoticePending, acknowledgeBreakNotice } from './coachActivity'
import { CoachBreakNotice } from './CoachBreakNotice'

afterEach(() => { vi.useRealTimers(); sessionStorage.clear() })
function chatFor(id: number, start: number, duration: number) {
  for (let elapsed = 0; elapsed <= duration; elapsed += GAP) recordCoachActivity(id, start + elapsed)
}
it('requires a continuous two hours and repeats once per further two hours', () => {
  const id = 9101
  chatFor(id, 0, PERIOD - GAP)
  expect(breakNoticePending(id)).toBe(false)
  recordCoachActivity(id, PERIOD)
  expect(breakNoticePending(id)).toBe(true)
  acknowledgeBreakNotice(id)
  claimBreakNotice(id, PERIOD)
  expect(breakNoticePending(id)).toBe(false)
  chatFor(id, PERIOD + GAP, PERIOD - GAP)
  expect(breakNoticePending(id)).toBe(true)
})
it('resets after a gap greater than 15 minutes and never counts an idle open page', () => {
  const id = 9102
  chatFor(id, 0, PERIOD - GAP)
  recordCoachActivity(id, PERIOD + 1)
  expect(breakNoticePending(id)).toBe(false)
  claimBreakNotice(id, PERIOD * 3)
  expect(breakNoticePending(id)).toBe(false)
})
it('shares full/quick chat state, survives remount, and keeps accounts separate', () => {
  chatFor(9103, 0, PERIOD)
  expect(breakNoticePending(9103)).toBe(true)
  expect(breakNoticePending(9104)).toBe(false)
  acknowledgeBreakNotice(9104)
  expect(breakNoticePending(9103)).toBe(true)
  acknowledgeBreakNotice(9103)
  expect(breakNoticePending(9103)).toBe(false)
})
it('handles corrupt storage and a clock going backwards', () => {
  sessionStorage.setItem('mx_coach_activity:9105','broken')
  expect(breakNoticePending(9105)).toBe(false)
  recordCoachActivity(9105,1000); recordCoachActivity(9105,0)
  expect(breakNoticePending(9105)).toBe(false)
})
it('renders an AI notice that dismisses persistently', async () => {
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true})
  const id = 9106
  const now = Date.now()
  chatFor(id,now-PERIOD,PERIOD)
  const host=document.createElement('div'); document.body.append(host)
  const root=createRoot(host)
  await act(async () => root.render(<CoachBreakNotice userId={id} />))
  expect(host.textContent).toContain('AI')
  expect(host.textContent).toContain('2 小时')
  await act(async () => host.querySelector('button')!.click())
  expect(host.textContent).toBe('')
  await act(async () => root.unmount()); host.remove()
  expect(breakNoticePending(id)).toBe(false)
})
it('timer crosses the threshold only while recent sends are still active', async () => {
  vi.useFakeTimers()
  Object.assign(globalThis,{IS_REACT_ACT_ENVIRONMENT:true})
  const id=9107;const now=Date.now()
  chatFor(id,now-PERIOD+30_000,PERIOD-GAP)
  const host=document.createElement('div');const root=createRoot(host)
  await act(async () => root.render(<CoachBreakNotice userId={id} />))
  expect(host.textContent).toBe('')
  await act(async () => { vi.advanceTimersByTime(30_000) })
  expect(host.textContent).toContain('AI')
  await act(async () => root.unmount())
})
