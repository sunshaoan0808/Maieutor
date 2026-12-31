import 'fake-indexeddb/auto'
import Dexie from 'dexie'
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { CardsPage } from './CardsPage'
import { TooltipProvider } from '../../ui'
import { db, openStudyDatabase, closeStudyDatabase, type LocalAnkiCard } from '../../db/studyDb'
import { syncEngine } from '../../sync/SyncEngine'
import { registerSyncEngine } from '../../sync/syncBridge'
import { createLocalAnkiCard } from '../../services/offlineAnki'
import { localStudyCard, offlineSessionQueue } from './cardModel'

let host: HTMLDivElement
let root: Root
let client: QueryClient
const user = { id: 12345, created_at: '2026-09-29T00:00:00Z' }
function due(id: number, overrides: Partial<LocalAnkiCard> = {}): LocalAnkiCard {
  return {
    _localId: `local-${id}`, _serverId: id, _syncStatus: 'synced', _updatedAt: '2020-01-01T00:00:00Z',
    _lastSyncedAt: null, _conflictAt: null, _conflictServerData: null,
    front: `卡片${id}`, back: `答案${id}`, source: 'manual', tags: null, note: null, category: '复习',
    due_at: '2020-01-01T00:00:00Z', interval_days: 1, ease_factor: 250, repetitions: 1, last_quality: 3,
    created_at: null, ...overrides,
  }
}
async function settle() { await act(async () => { await new Promise(r => setTimeout(r, 30)) }) }
async function render() {
  act(() => root.render(<QueryClientProvider client={client}><MemoryRouter><TooltipProvider><CardsPage /></TooltipProvider></MemoryRouter></QueryClientProvider>))
  await settle()
}
async function click(text: string) {
  const button = [...document.querySelectorAll('button')].find(b => b.textContent?.trim() === text)
  expect(button, text).toBeTruthy()
  await act(async () => button!.click())
  await settle()
}
function fill(id: string, value: string) {
  const element = document.getElementById(id) as HTMLTextAreaElement
  act(() => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(element, value)
    element.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
beforeEach(async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  await openStudyDatabase(user)
  vi.spyOn(syncEngine, 'syncAll').mockResolvedValue()
  const offline = { status: 'offline' as const, online: false, failedCount: 0, conflictCount: 0 }
  vi.spyOn(syncEngine, 'getSnapshot').mockReturnValue(offline)
  registerSyncEngine(syncEngine)
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  vi.stubGlobal('matchMedia', () => ({ matches: true }))
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
})
afterEach(async () => {
  act(() => root.unmount()); host.remove(); client.clear()
  closeStudyDatabase()
  for (const name of await Dexie.getDatabaseNames()) await Dexie.delete(name)
  vi.restoreAllMocks(); vi.unstubAllGlobals()
})
it('creates and reviews offline through the routed page, then excludes the pending review after reopening', async () => {
  await render()
  expect(host.textContent).toContain('离线模式')
  await click('写一张卡')
  fill('card-front', '离线问题')
  fill('card-back', '离线答案')
  await click('保存')
  expect(await db.ankiCards.count()).toBe(1)
  expect(host.textContent).toContain('离线问题')
  await click('开始复习')
  await act(async () => window.dispatchEvent(new KeyboardEvent('keydown', { key: ' ' })))
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '3' }))
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '1' }))
  })
  await settle()
  expect(host.textContent).toContain('等待同步后更新')
  expect(host.querySelector('[role="status"]')?.textContent).toContain('本机已保存')
  expect(host.querySelector('[role="status"]')?.textContent).toContain('下次：等待同步后更新')
   expect(host.textContent).toContain('这一轮做完了')
  await act(async () => {
    window.dispatchEvent(new KeyboardEvent('keydown', { key: '3' }))
  })
  expect((await db.opQueue.toArray()).map(o => o.opType)).toEqual(['create', 'review'])
  const review = (await db.opQueue.toArray()).find(o => o.opType === 'review')!
  expect(JSON.parse(review.payload).quality).toBe(4)
  await click('回到卡组')
  expect(host.textContent).toContain('1 张卡的复习结果等待确认')
  expect([...host.querySelectorAll('button')].some(b => b.textContent === '开始复习')).toBe(false)
  act(() => root.unmount())
  closeStudyDatabase(); await openStudyDatabase(user)
  root = createRoot(host); await render()
  expect(host.textContent).toContain('离线问题')
  expect(host.textContent).toContain('1 张卡的复习结果等待确认')
  expect((await db.opQueue.toArray()).find(o => o.opType === 'review')!.operationId).toBe(review.operationId)
})
it('excludes cards with unsynced edits, failures or conflicts and keeps local IDs distinct', async () => {
  const first = await createLocalAnkiCard({ front: '甲', back: '答' })
  const second = await createLocalAnkiCard({ front: '乙', back: '答' })
  const available = [first, second].map(c => localStudyCard(c, new Set()))
  expect(offlineSessionQueue(available)).toHaveLength(2)
  expect(offlineSessionQueue(available.map(c => ({ ...c, syncStatus: 'pending_update' })))).toEqual([])
  expect(offlineSessionQueue(available.map(c => ({ ...c, syncStatus: 'conflicted' })))).toEqual([])
  await render()
  expect(host.textContent).toContain('甲')
  act(() => root.unmount())
  closeStudyDatabase(); await openStudyDatabase({ ...user, id: 12346 })
  root = createRoot(host); await render()
  expect(host.textContent).not.toContain('甲')
  expect(host.textContent).toContain('还没有记忆卡')
})

it('hides deck answers by default without leaking them via title, and toggles individual rows on click', async () => {
  await db.ankiCards.bulkAdd([
    due(1, { front: '牛顿第二定律', back: 'F = ma' }),
    due(2, { front: '欧姆定律', back: 'U = IR' }),
  ])
  await render()

  expect(host.textContent).toContain('牛顿第二定律')
  expect(host.textContent).toContain('欧姆定律')
  expect(host.textContent).not.toContain('F = ma')
  expect(host.textContent).not.toContain('U = IR')
  expect(host.innerHTML).not.toContain('F = ma')
  expect(host.innerHTML).not.toContain('U = IR')

  const titledValues = [...host.querySelectorAll('[title]')].map(el => el.getAttribute('title'))
  expect(titledValues).not.toContain('F = ma')
  expect(titledValues).not.toContain('U = IR')

  const toolbarToggle = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '显示答案')
  expect(toolbarToggle).toBeTruthy()
  expect(toolbarToggle?.getAttribute('aria-pressed')).toBe('false')

  const rowToggles = [...host.querySelectorAll<HTMLButtonElement>('button[data-revealed]')]
  expect(rowToggles).toHaveLength(2)
  for (const btn of rowToggles) {
    expect(btn.getAttribute('data-revealed')).toBe('false')
    expect(btn.getAttribute('aria-expanded')).toBe('false')
    expect(btn.getAttribute('aria-label')).toBe('点击显示答案')
    expect(btn.textContent?.trim()).toBe('点击显示答案')
  }

  await act(async () => rowToggles[0].click())
  await settle()

  const afterRevealFirst = [...host.querySelectorAll<HTMLButtonElement>('button[data-revealed]')]
  expect(afterRevealFirst[0].getAttribute('data-revealed')).toBe('true')
  expect(afterRevealFirst[0].getAttribute('aria-expanded')).toBe('true')
  expect(afterRevealFirst[0].getAttribute('aria-label')).toBe('隐藏答案')
  expect(afterRevealFirst[0].querySelector('[title]')?.getAttribute('title')).toBe('F = ma')
  expect(host.textContent).toContain('F = ma')
  expect(afterRevealFirst[1].getAttribute('data-revealed')).toBe('false')
  expect(host.textContent).not.toContain('U = IR')

  await act(async () => afterRevealFirst[0].click())
  await settle()

  const afterHideFirst = [...host.querySelectorAll<HTMLButtonElement>('button[data-revealed]')]
  expect(afterHideFirst[0].getAttribute('data-revealed')).toBe('false')
  expect(afterHideFirst[0].getAttribute('aria-expanded')).toBe('false')
  expect(host.textContent).not.toContain('F = ma')
  expect(host.innerHTML).not.toContain('F = ma')
})

it('reveals and hides all deck answers via toolbar toggle and lets individual rows toggle off while all-shown', async () => {
  await db.ankiCards.bulkAdd([
    due(1, { front: '问题一', back: '秘密答案一' }),
    due(2, { front: '问题二', back: '秘密答案二' }),
  ])
  await render()

  expect(host.textContent).not.toContain('秘密答案一')
  expect(host.textContent).not.toContain('秘密答案二')

  await click('显示答案')
  const hideAllBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '隐藏答案')
  expect(hideAllBtn).toBeTruthy()
  expect(hideAllBtn?.getAttribute('aria-pressed')).toBe('true')
  expect(host.textContent).toContain('秘密答案一')
  expect(host.textContent).toContain('秘密答案二')

  const rowToggles = [...host.querySelectorAll<HTMLButtonElement>('button[data-revealed]')]
  expect(rowToggles.every(b => b.getAttribute('data-revealed') === 'true')).toBe(true)

  // Clicking a single card while all answers are shown hides only that card.
  await act(async () => rowToggles[0].click())
  await settle()

  expect(host.textContent).not.toContain('秘密答案一')
  expect(host.textContent).toContain('秘密答案二')
  const showAllBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '显示答案')
  expect(showAllBtn?.getAttribute('aria-pressed')).toBe('false')

  // Reveal all again, then hide all cleanly (including previously revealed rows).
  await click('显示答案')
  expect(host.textContent).toContain('秘密答案一')
  expect(host.textContent).toContain('秘密答案二')

  await click('隐藏答案')
  expect(host.textContent).not.toContain('秘密答案一')
  expect(host.textContent).not.toContain('秘密答案二')
  expect([...host.querySelectorAll('button[data-revealed]')].every(b => b.getAttribute('data-revealed') === 'false')).toBe(true)
  const resetToolbarBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '显示答案')
  expect(resetToolbarBtn?.getAttribute('aria-pressed')).toBe('false')
})
