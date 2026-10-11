import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { usePlanDoc } from './usePlanDoc'
import { readPlanDraft, writePlanDraft, type PlanItem } from '../../services/planApi'
import { setApiSessionUser } from '../../services/sessionScope'

let root: Root
let host: HTMLDivElement
let client: QueryClient
let doc: ReturnType<typeof usePlanDoc>
const day = '2026-09-29'
const key = ['plans', 'test']
function Harness({ date = day, plan = { date: day, content: '原文', version: 3 } }: { date?: string; plan?: PlanItem }) {
  doc = usePlanDoc(date, plan, true, key)
  return <p>{doc.content}</p>
}
function render(date = day, plan: PlanItem = { date, content: '原文', version: 3 }) {
  act(() => root.render(<QueryClientProvider client={client}><Harness date={date} plan={plan} /></QueryClientProvider>))
}
const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { 'Content-Type': 'application/json' } })
beforeEach(() => {
  localStorage.clear()
  setApiSessionUser(11)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.appendChild(host)
  root = createRoot(host)
})
afterEach(() => {
  setApiSessionUser(null)
  act(() => root.unmount())
  host.remove()
  client.clear()
  vi.unstubAllGlobals()
})

it('restores a draft with its base version and keeps the acknowledged version in cache', async () => {
  writePlanDraft(day, { content: '未保存草稿', version: 3 })
  const fetch = vi.fn(async (_url: RequestInfo | URL, _init?: RequestInit) => json({ date: day, content: '未保存草稿', version: 4 }))
  vi.stubGlobal('fetch', fetch)
  render()
  expect(doc.content).toBe('未保存草稿')
  expect(doc.restored).toBe(true)
  await act(async () => { expect(await doc.flush()).toBe(true) })
  expect(JSON.parse(String(fetch.mock.calls[0][1]!.body))).toMatchObject({ content: '未保存草稿', expected_version: 3 })
  expect(client.getQueryData<PlanItem[]>(key)?.[0].version).toBe(4)
  expect(readPlanDraft(day)).toBeNull()
})

it('keeps the draft on 409, reads the server copy and merges without stale task associations', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(json({ detail: '计划已更新' }, 409))
    .mockResolvedValueOnce(json({ date: day, content: '- [x] 服务器 <!-- task:2:v9 -->', version: 9 }))
    .mockImplementation(async (_url, init) => json({ date: day, content: JSON.parse(init.body).content, version: 10 }))
  vi.stubGlobal('fetch', fetch)
  render()
  act(() => doc.setContent('- [ ] 本机 <!-- task:2:v3 -->'))
  await act(async () => { expect(await doc.flush()).toBe(false) })
  expect(doc.state).toBe('conflict')
  expect(readPlanDraft(day)?.content).toContain('本机')
  await act(async () => { expect(await doc.flush()).toBe(false) })
  expect(fetch).toHaveBeenCalledTimes(2)
  act(() => doc.keepBoth())
  expect(doc.content).toContain('服务器 <!-- task:2:v9 -->')
  expect(doc.content).toContain('本机')
  expect(doc.content).not.toContain('task:2:v3')
  await act(async () => { await doc.flush() })
  expect(JSON.parse(fetch.mock.calls[2][1].body).expected_version).toBe(9)
})

it('serializes saves and preserves edits typed while the first request is pending', async () => {
  let resolve!: (r: Response) => void
  const fetch = vi.fn().mockImplementationOnce(() => new Promise(r => { resolve = r }))
    .mockImplementation(async (_url, init) => json({ date: day, content: JSON.parse(init.body).content, version: 5 }))
  vi.stubGlobal('fetch', fetch)
  render()
  act(() => doc.setContent('第一版'))
  let flight!: Promise<boolean>
  act(() => { flight = doc.flush(); void doc.flush() })
  expect(fetch).toHaveBeenCalledTimes(1)
  act(() => doc.setContent('继续输入后的第二版'))
  expect(readPlanDraft(day)?.content).toBe('继续输入后的第二版')
  await act(async () => { resolve(json({ date: day, content: '第一版', version: 4 })); await flight })
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toMatchObject({ expected_version: 4, content: '继续输入后的第二版' })
  expect(doc.content).toBe('继续输入后的第二版')
  expect(doc.state).toBe('saved')
})

it('does not overwrite another day when an earlier save finishes', async () => {
  let resolve!: (r: Response) => void
  vi.stubGlobal('fetch', vi.fn(() => new Promise(r => { resolve = r })))
  render()
  act(() => doc.setContent('旧日期的修改'))
  let flight!: Promise<boolean>
  act(() => { flight = doc.flush() })
  render('2026-09-30', { date: '2026-09-30', content: '新日期内容', version: 1 })
  await act(async () => { resolve(json({ date: day, content: '旧日期的修改', version: 4 })); await flight })
  expect(doc.content).toBe('新日期内容')
  expect(doc.state).toBe('saved')
})

it('keeps failed saves durable and isolates drafts across accounts', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => json({ detail: '离线' }, 503)))
  render()
  act(() => doc.setContent('账号一的草稿'))
  await act(async () => { await doc.flush() })
  expect(doc.state).toBe('error')
  expect(readPlanDraft(day)?.content).toBe('账号一的草稿')
  setApiSessionUser(22)
  render()
  expect(doc.content).toBe('原文')
  expect(readPlanDraft(day)).toBeNull()
  setApiSessionUser(11)
  expect(readPlanDraft(day)?.content).toBe('账号一的草稿')
})
