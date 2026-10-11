import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { createMemoryRouter, RouterProvider, useParams } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useChatController } from './useChatController'
import { CoachTurn } from './Turns'
import { TooltipProvider } from '../../ui'
import { setApiSessionUser } from '../../services/sessionScope'
import type { sendMessageStream } from '../../services/chatApi'

const api = vi.hoisted(() => ({ stream: vi.fn(), get: vi.fn(), create: vi.fn(), navigate: vi.fn() }))
vi.mock('../../services/chatApi', () => ({ sendMessageStream: api.stream }))
vi.mock('../../services/conversationApi', async original => ({ ...await original<object>(), getConversation: api.get, createConversation: api.create }))
let root: Root
let host: HTMLDivElement
let client: QueryClient
let router: ReturnType<typeof createMemoryRouter>
let chat: ReturnType<typeof useChatController>
let callbacks: Parameters<typeof sendMessageStream>
function Harness() {
  const params = useParams()
  chat = useChatController(params.id ? Number(params.id) : null)
  return <>{chat.messages.map((m, i) => m.role === 'assistant' ? <CoachTurn key={i} content={m.content} status={m.status} onRegenerate={() => {}} /> : <p key={i}>{m.content}</p>)}</>
}
async function render(path = '/conversations/1') {
  router = createMemoryRouter([{ path: '/', element: <Harness /> }, { path: '/conversations/:id', element: <Harness /> }], { initialEntries: [path] })
  await act(async () => root.render(<QueryClientProvider client={client}><TooltipProvider><RouterProvider router={router} /></TooltipProvider></QueryClientProvider>))
}
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  setApiSessionUser(1)
  api.get.mockResolvedValue({ messages: [] })
  api.create.mockResolvedValue({ id: 2 })
  api.stream.mockImplementation((...args: Parameters<typeof sendMessageStream>) => {
    callbacks = args
    return new Promise<void>(resolve => args[7]?.addEventListener('abort', () => { args[4]('已停止生成'); resolve() }))
  })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
})
afterEach(() => {
  act(() => root.unmount()); router?.dispose(); host.remove(); client.clear()
  vi.clearAllMocks(); setApiSessionUser(null)
})
it('keeps streamed text after stop and marks it incomplete in the actual turn UI', async () => {
  await render()
  await act(async () => { await chat.send('解释一下极限') })
  act(() => callbacks[2]('先看定义，再'))
  act(() => chat.stop())
  expect(chat.messages[chat.messages.length - 1]).toMatchObject({ content: '先看定义，再', status: 'interrupted' })
  expect(chat.busy).toBe(false)
  expect(host.textContent).toContain('未完成的回复')
  expect(host.querySelector('[aria-label="重新生成"]')).not.toBeNull()
  act(() => callbacks[2]('过期的数据'))
  expect(chat.messages[chat.messages.length - 1]?.content).toBe('先看定义，再')
})
it('retains a partial reply on connection loss and preserves status when reloading history', async () => {
  await render()
  await act(async () => { await chat.send('解释一下极限') })
  act(() => { callbacks[2]('部分回复'); callbacks[4]('连接中断') })
  expect(chat.messages[chat.messages.length - 1]).toMatchObject({ content: '部分回复', status: 'interrupted' })
  api.get.mockResolvedValue({ messages: [{ role: 'assistant', content: '上次的半截回复', status: 'interrupted', turn_id: 't1' }] })
  await act(async () => { await router.navigate('/conversations/3') })
  expect(chat.messages[0]).toMatchObject({ status: 'interrupted', turn_id: 't1' })
  expect(host.textContent).toContain('上次的半截回复')
  expect(host.textContent).toContain('未完成的回复')
})
it('serializes sends and ignores callbacks from a conversation after navigating away', async () => {
  await render()
  await act(async () => {
    const first = chat.send('第一个问题')
    expect(await chat.send('重复点击')).toBe(false)
    await first
  })
  expect(api.stream).toHaveBeenCalledTimes(1)
  const previous = callbacks
  api.get.mockResolvedValue({ messages: [{ role: 'user', content: '新会话' }] })
  await act(async () => { await router.navigate('/conversations/3') })
  act(() => { previous[2]('旧会话数据'); previous[3]() })
  expect(chat.messages).toEqual([{ role: 'user', content: '新会话' }])
})
it('does not navigate back when stopping while a new conversation is still being created', async () => {
  let resolve!: (value: { id: number }) => void
  api.create.mockImplementation(() => new Promise(r => { resolve = r }))
  await render('/')
  await act(async () => { await chat.send('新问题') })
  act(() => chat.stop())
  expect(chat.busy).toBe(false)
  await act(async () => { resolve({ id: 9 }) })
  expect(api.stream).not.toHaveBeenCalled()
  expect(router.state.location.pathname).toBe('/')
  expect(chat.messages[0].content).toBe('新问题')
})

it('sends only the latest non-empty turns as model history', async () => {
  const loaded = Array.from({ length: 130 }, (_, i) => ({ role: i % 2 ? 'assistant' : 'user', content: `m${i}` }))
  loaded[129] = { role: 'assistant', content: '', status: 'interrupted' } as (typeof loaded)[number]
  api.get.mockResolvedValue({ messages: loaded })
  await render()
  await act(async () => { await chat.send('新问题') })
  const history = callbacks[1]
  // A failed (empty) reply is never resent, and the newest turns win over the oldest.
  expect(history).toHaveLength(100)
  expect(history.every(m => m.content.trim())).toBe(true)
  expect(history[0].content).toBe('m29')
  expect(history[history.length - 1].content).toBe('m128')
  expect(chat.messages).toHaveLength(131)
})

it('keeps the active stream when creating and routing to a new conversation', async () => {
  await render('/')
  await act(async () => { await chat.send('新的问题') })
  expect(router.state.location.pathname).toBe('/conversations/2')
  expect(api.get).not.toHaveBeenCalled()
  act(() => { callbacks[2]('完整回答'); callbacks[3]() })
  expect(chat.messages.map(m => m.content)).toEqual(['新的问题', '完整回答'])
  expect(chat.messages[1].status).toBe('completed')
})

it('embedded (the orb quick chat): creates its conversation in place, never navigating', async () => {
  const created = vi.fn()
  const missing = vi.fn()
  let embedded!: ReturnType<typeof useChatController>
  function Embedded({ id }: { id: number | null }) {
    embedded = useChatController(id, { embedded: true, newTitle: '随手问 · 10月7日', onConversationCreated: created, onConversationMissing: missing })
    return null
  }
  router = createMemoryRouter([{ path: '/today', element: <Embedded id={null} /> }, { path: '/missing', element: <Embedded id={9} /> }],
    { initialEntries: ['/today'] })
  await act(async () => root.render(<QueryClientProvider client={client}><RouterProvider router={router} /></QueryClientProvider>))
  await act(async () => { await embedded.send('什么是导数？') })
  expect(api.create).toHaveBeenCalledWith(expect.objectContaining({ title: '随手问 · 10月7日' }))
  expect(created).toHaveBeenCalledWith(2)
  expect(router.state.location.pathname).toBe('/today')

  api.get.mockRejectedValueOnce(new Error('对话不存在'))
  await act(async () => { await router.navigate('/missing') })
  expect(missing).toHaveBeenCalledTimes(1)
  expect(router.state.location.pathname).toBe('/missing')
})
