import { act } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { useLocaleStore } from '../../i18n'
import { apiFetch } from '../../services/apiClient'
import { PracticeFeedback, type CoachPracticeFeedback } from './PracticeFeedback'

vi.mock('../../services/apiClient', () => ({ apiFetch: vi.fn() }))
let root: Root
let host: HTMLDivElement
let client: QueryClient
const record: CoachPracticeFeedback = {
  recorded: true, event_id: 7, evidence_id: 21, verdict: 'partial', concept_name: 'Dot product',
  mastery_before: null, mastery_after: null, mastery_reason: 'evidence_insufficient',
}
const render = async (records: CoachPracticeFeedback[] = [record]) => {
  await act(async () => {
    root.render(<QueryClientProvider client={client}><PracticeFeedback records={records} /></QueryClientProvider>)
  })
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(() => {
  act(() => root.unmount())
  host.remove()
  client.clear()
  useLocaleStore.getState().setLocale('zh-CN')
})

it('puts an explicit verdict before the recorded label and never fabricates a percentage', async () => {
  await render()
  expect(host.textContent!.indexOf('部分正确')).toBeLessThan(host.textContent!.indexOf('已记录一次练习'))
  expect(host.textContent).toContain('掌握情况待更多练习验证')
  expect(host.textContent).not.toMatch(/%|证据|投影|归因|outbox/)
})
it('renders bilingual feedback and a genuine complete delta only', async () => {
  act(() => useLocaleStore.getState().setLocale('en-US'))
  await render()
  expect(host.textContent).toContain('Partly correct')
  expect(host.textContent).toContain('More practice')
  expect(host.textContent).not.toMatch(/[\u3400-\u9fff]/)
  await render([{ ...record, mastery_before: 40, mastery_after: 46, mastery_reason: null,
                  mastery_model_version: 'calibrated-v1' }])
  expect(host.textContent).toContain('Estimated chapter mastery 40% → 46%')
  await render([{ ...record, mastery_before: 40, mastery_after: 46 }])
  expect(host.textContent).not.toContain('%')
})
it('undoes owned evidence and refreshes progress and mastery queries', async () => {
  vi.mocked(apiFetch).mockResolvedValue({ ...record, revoked: true })
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  await render()
  await act(async () => { host.querySelector('button')!.click() })
  expect(apiFetch).toHaveBeenCalledWith('/api/learner-model/evidence/21', { method: 'DELETE' })
  expect(host.textContent).toContain('已撤销这次练习记录')
  expect(host.querySelector('button')).toBeNull()
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ['learner'] })
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ['learning'] })
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ['day-progress'] })
  expect(invalidate).toHaveBeenCalledWith({ queryKey: ['coach', 'practice-feedback'] })
})
it('also supports undo for event-only practice and preserves server tombstones', async () => {
  vi.mocked(apiFetch).mockResolvedValue({ ...record, evidence_id: null, revoked: true })
  await render([{ ...record, evidence_id: null }])
  await act(async () => { host.querySelector('button')!.click() })
  expect(apiFetch).toHaveBeenCalledWith('/api/learner-model/practice-events/7', { method: 'DELETE' })
  await render([{ ...record, event_id: 9, revoked: true }])
  expect(host.textContent).toContain('已撤销这次练习记录')
  expect(host.querySelector('button')).toBeNull()
})
it('keeps retry available after a failed undo instead of claiming success', async () => {
  vi.mocked(apiFetch).mockRejectedValue(new Error('offline'))
  await render()
  await act(async () => { host.querySelector('button')!.click() })
  expect(host.querySelector('[role="alert"]')?.textContent).toContain('请重试')
  expect(host.querySelector('button')?.disabled).toBe(false)
  expect(host.textContent).not.toContain('已撤销')
})
it('lights the practised concept and plays the undo backwards from the server snapshot', async () => {
  const dot = (ways: string[]) => ({ id: 3, name: 'Dot product', ways, attention: null, last_evidence_at: null })
  const snap = (ways: string[]) => ({ chapter_id: 1, observed_concepts: ways.length ? 1 : 0, total_concepts: 2,
    reason: 'evidence_insufficient', source_counts: { explanation: 0, quiz: 0, review: 0, application: 0 },
    concepts: [dot(ways), { ...dot([]), id: 4, name: 'Cross product' }] })
  const practised = { ...record, progress_before: snap([]), progress_after: snap(['quiz']) } as CoachPracticeFeedback
  vi.mocked(apiFetch).mockResolvedValue({ ...practised, revoked: true, progress_before: snap(['quiz']), progress_after: snap([]) })
  await render([practised])
  expect(host.textContent).toContain('本章已练过 0 → 1 个知识点')
  expect(host.querySelectorAll('[data-glow]')).toHaveLength(2)
  expect(host.textContent).not.toContain('%')
  await act(async () => { host.querySelector('button')!.click() })
  expect(host.textContent).toContain('已撤销这次练习记录')
  expect(host.querySelector('[data-change="unlit"]')).not.toBeNull()
})
