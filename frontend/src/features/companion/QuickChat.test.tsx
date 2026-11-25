import { act } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter, useLocation } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { TooltipProvider } from '../../ui'
import type { ChatControllerOptions } from '../coach/useChatController'
import { localDay } from '../today/useTodayData'
import { useCompanion } from './companionStore'
import { QuickChat, quickChatTitle } from './QuickChat'

const chat = vi.hoisted(() => ({
  calls: [] as Array<{ id: number | null; options: ChatControllerOptions }>,
  send: vi.fn(async () => true),
  state: { messages: [] as Array<{ role: 'user' | 'assistant'; content: string }>, busy: false },
}))
const conversations = vi.hoisted(() => ({
  listConversations: vi.fn(async () => [] as any[]),
}))
vi.mock('../../services/studySessionApi', () => ({ getCurrentStudySession: vi.fn(async () => ({ session: null })) }))
vi.mock('../../services/conversationApi', () => ({ listConversations: conversations.listConversations }))
vi.mock('../coach/useChatController', () => ({
  useChatController: (id: number | null, options: ChatControllerOptions) => {
    chat.calls.push({ id, options })
    return {
      ...chat.state, streaming: '', loadingConversation: false, turn: undefined,
      send: chat.send, sendDraft: chat.send, stop: vi.fn(), writeDraft: null, setWriteDraft: vi.fn(), writeBusy: false,
      confirmWrite: vi.fn(), cancelWrite: vi.fn(),
    }
  },
}))

let root: Root
let host: HTMLDivElement
const onClose = vi.fn()
const key = `mx_quickchat:5:${localDay()}`
const last = () => chat.calls[chat.calls.length - 1]
const settle = () => act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })

function Where() {
  const location = useLocation()
  return <output data-location>{location.pathname}</output>
}
async function render() {
  await act(async () => root.render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MemoryRouter initialEntries={['/today']}><TooltipProvider>
      <QuickChat userId={5} style={{}} onBusy={() => {}} onClose={onClose} /><Where />
    </TooltipProvider></MemoryRouter></QueryClientProvider>,
  ))
  await settle()
}
async function type(text: string) {
  const input = host.querySelector('textarea')!
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!.call(input, text)
    input.dispatchEvent(new Event('input', { bubbles: true }))
  })
}
const button = (label: string) => host.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)!

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  localStorage.clear()
  chat.calls = []
  chat.send.mockClear()
  chat.state = { messages: [], busy: false }
  conversations.listConversations.mockReset()
  conversations.listConversations.mockResolvedValue([])
  onClose.mockClear()
  useCompanion.setState({ context: null })
  host = document.createElement('div'); document.body.append(host); root = createRoot(host)
})
afterEach(() => { act(() => root.unmount()); host.remove() })

it('starts today’s quick chat as an embedded, titled coach conversation and resumes it later', async () => {
  await render()
  expect(last()).toMatchObject({ id: null, options: { embedded: true, newTitle: quickChatTitle() } })
  await act(async () => last().options.onConversationCreated?.(42))
  expect(localStorage.getItem(key)).toBe('42')
  expect(last().id).toBe(42)

  act(() => root.unmount())
  root = createRoot(host)
  await render()
  expect(last().id).toBe(42)
})

it('recovers today’s quick chat created on another device before the first send', async () => {
  conversations.listConversations.mockResolvedValue([
    { id: 77, title: quickChatTitle(), updated_at: '2026-10-07T12:00:00Z' },
    { id: 66, title: quickChatTitle(), updated_at: '2026-10-07T11:00:00Z' },
  ])
  await render()
  expect(last().id).toBe(77)
  expect(localStorage.getItem(key)).toBe('77')
  expect(host.textContent).not.toContain('正在查找今天的随手问')
})

it('shows recovery state and blocks sending until the same-day lookup finishes', async () => {
  let resolveLookup!: (value: any[]) => void
  conversations.listConversations.mockReturnValue(new Promise(resolve => { resolveLookup = resolve }))
  await render()
  expect(host.textContent).toContain('正在查找今天的随手问')
  await type('先别发')
  expect(button('发送').disabled).toBe(true)
  expect(chat.send).not.toHaveBeenCalled()
  await act(async () => resolveLookup([]))
  await settle()
  expect(button('发送').disabled).toBe(false)
})

it('forgets a conversation that no longer exists', async () => {
  localStorage.setItem(key, '13')
  await render()
  expect(last().id).toBe(13)
  await act(async () => last().options.onConversationMissing?.())
  expect(localStorage.getItem(key)).toBeNull()
  expect(last().id).toBeNull()
})

it('attaches the page context to the next question only, and the chip can be removed', async () => {
  useCompanion.setState({ context: '先创建一个当前学习目标' })
  await render()
  expect(host.textContent).toContain('@先创建一个当前学习目标')
  await type('从哪开始？')
  await act(async () => button('发送').click())
  expect(chat.send).toHaveBeenCalledWith('关于「先创建一个当前学习目标」：从哪开始？', { excludeStudySession: false })
  expect(useCompanion.getState().context).toBeNull()

  await act(async () => useCompanion.setState({ context: '复习 3 项到期内容' }))
  await act(async () => button('不带上这一条').click())
  await type('随便问问')
  await act(async () => button('发送').click())
  expect(chat.send).toHaveBeenLastCalledWith('随便问问', { excludeStudySession: false })
})

it('resets the auto-grown textarea after a successful send', async () => {
  await render()
  await type('一段比较长的问题')
  const input = host.querySelector<HTMLTextAreaElement>('textarea')!
  input.style.height = '88px'
  await act(async () => button('发送').click())
  expect(chat.send).toHaveBeenCalledWith('一段比较长的问题', { excludeStudySession: false })
  expect(input.style.height).toBe('auto')
})

it('opens the conversation in the full coach page', async () => {
  localStorage.setItem(key, '42')
  await render()
  await act(async () => button('在完整页面打开').click())
  expect(onClose).toHaveBeenCalled()
  expect(host.querySelector('[data-location]')?.textContent).toBe('/conversations/42')
})

it('closes on Escape', async () => {
  await render()
  await act(async () => {
    host.querySelector('textarea')!.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }))
  })
  expect(onClose).toHaveBeenCalled()
})
