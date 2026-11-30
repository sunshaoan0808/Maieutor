import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { JournalStrip } from './JournalStrip'

const api = vi.hoisted(() => ({
  getYesterdayJournal: vi.fn(), undoSleepMemory: vi.fn(), restoreSleepMemory: vi.fn(),
}))
vi.mock('../../services/coachJournalApi', () => api)
vi.mock('../../stores/authStore', () => ({ useAuthStore: (select: (value: {user: {id: number}}) => unknown) => select({user: {id: 777}}) }))

let root: Root
let element: HTMLDivElement
let qc: QueryClient
const journal = {
  id: 8, local_date: '2026-11-12', body: '今天完成两次复习。', mode: 'template',
  evidence_refs: [{source: 'review:2', version: 'abc', label: '复习'}],
  remembered: [{ id: 9, value: '复习内容已经掌握' }], pending_count: 1,
}

beforeEach(() => {
  localStorage.clear()
  api.getYesterdayJournal.mockReset().mockResolvedValue(journal)
  api.undoSleepMemory.mockReset().mockResolvedValue({id: 9, status: 'ignored'})
  api.restoreSleepMemory.mockReset().mockResolvedValue({id: 9, status: 'active'})
  element = document.createElement('div'); document.body.appendChild(element)
  root = createRoot(element)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})
afterEach(async () => { await act(async () => root.unmount()); qc.clear(); element.remove() })

async function render() {
  await act(async () => { root.render(<MemoryRouter><QueryClientProvider client={qc}><JournalStrip /></QueryClientProvider></MemoryRouter>) })
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
}

it('starts collapsed as a single-line memory audit strip and expands to allow undo', async () => {
  await render()
  expect(element.textContent).toContain('昨晚记住了 1 条')
  expect(element.textContent).toContain('1 条待确认')
  expect(element.textContent).not.toContain('今天完成两次复习')
  const toggle = element.querySelector<HTMLButtonElement>('[aria-expanded="false"]')!
  expect(toggle).not.toBeNull()
  await act(async () => { toggle.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(element.textContent).toContain('复习内容已经掌握')
  const undoBtn = element.querySelector<HTMLButtonElement>('[aria-label="不记这条"]')!
  await act(async () => { undoBtn.click(); await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(api.undoSleepMemory).toHaveBeenCalledWith(9)
})

it('does not display when no yesterday journal exists or when no memory changed', async () => {
  api.getYesterdayJournal.mockResolvedValue(null)
  await render()
  expect(element.textContent).toBe('')

  qc.clear()
  api.getYesterdayJournal.mockResolvedValue({ ...journal, remembered: [], pending_count: 0 })
  await render()
  expect(element.textContent).toBe('')
})
