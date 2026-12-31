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
  state: {
    messages: [] as Array<any>,
    busy: false,
    streaming: '',
    turn: undefined as any,
  },
}))
const stuckHints = vi.hoisted(() => ({
  fetchStuckHints: vi.fn(),
}))
vi.mock('../../services/stuckHintsApi', () => stuckHints)
const conversations = vi.hoisted(() => ({
  listConversations: vi.fn(async () => [] as any[]),
}))
vi.mock('../../services/studySessionApi', () => ({ getCurrentStudySession: vi.fn(async () => ({ session: null })) }))
vi.mock('../../services/conversationApi', () => ({ listConversations: conversations.listConversations }))
vi.mock('../coach/useChatController', () => ({
  useChatController: (id: number | null, options: ChatControllerOptions) => {
    chat.calls.push({ id, options })
    return {
      ...chat.state, loadingConversation: false,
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
  chat.state = { messages: [], busy: false, streaming: '', turn: undefined }
  conversations.listConversations.mockReset()
  conversations.listConversations.mockResolvedValue([])
  onClose.mockClear()
  useCompanion.setState({ context: null, chapterId: null, autoPrompt: null, open: false })
  stuckHints.fetchStuckHints.mockReset()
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
  expect(chat.send).toHaveBeenCalledWith('关于「先创建一个当前学习目标」：从哪开始？', { excludeStudySession: false, reasoningEffort: 'medium' })
  expect(useCompanion.getState().context).toBeNull()

  await act(async () => useCompanion.setState({ context: '复习 3 项到期内容' }))
  await act(async () => button('不带上这一条').click())
  await type('随便问问')
  await act(async () => button('发送').click())
  expect(chat.send).toHaveBeenLastCalledWith('随便问问', { excludeStudySession: false, reasoningEffort: 'medium' })
})

it('resets the auto-grown textarea after a successful send', async () => {
  await render()
  await type('一段比较长的问题')
  const input = host.querySelector<HTMLTextAreaElement>('textarea')!
  input.style.height = '88px'
  await act(async () => button('发送').click())
  expect(chat.send).toHaveBeenCalledWith('一段比较长的问题', { excludeStudySession: false, reasoningEffort: 'medium' })
  expect(input.style.height).toBe('auto')
})

it('auto-sends a one-click starter prompt once and clears it afterwards', async () => {
  useCompanion.setState({
    context: '挑战第 1 题 · 选择',
    autoPrompt: '题目：Pick the right one\n先别直接告诉我答案。',
  })
  await render()
  await settle()
  expect(chat.send).toHaveBeenCalledTimes(1)
  expect(chat.send).toHaveBeenCalledWith(
    '关于「挑战第 1 题 · 选择」：题目：Pick the right one\n先别直接告诉我答案。',
    { excludeStudySession: false, reasoningEffort: 'medium' },
  )
  expect(useCompanion.getState().autoPrompt).toBeNull()
  expect(useCompanion.getState().context).toBeNull()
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

it('does not yank scrollTop back to bottom during streaming when the user scrolled up', async () => {
  chat.state = {
    messages: [{ id: 1, role: 'user', content: '解释一下事件循环' }],
    busy: true,
    streaming: '第一段内容',
    turn: { memories: [], notes: [], web: [], materials: [], process: [], drafts: [] },
  }
  await render()
  const panelBody = host.querySelector<HTMLDivElement>('[aria-live="polite"]')!
  Object.defineProperty(panelBody, 'scrollHeight', { value: 1000, configurable: true })
  Object.defineProperty(panelBody, 'clientHeight', { value: 300, configurable: true })
  panelBody.scrollTop = 120
  await act(async () => {
    panelBody.dispatchEvent(new Event('scroll'))
  })

  chat.state = { ...chat.state, streaming: '第一段内容\n第二段新 token 到达' }
  await render()
  expect(panelBody.scrollTop).toBe(120)

  // Scrolling back near bottom re-enables auto-scroll
  panelBody.scrollTop = 650
  await act(async () => {
    panelBody.dispatchEvent(new Event('scroll'))
  })
  chat.state = { ...chat.state, streaming: '第一段内容\n第二段新 token 到达\n第三段' }
  await render()
  expect(panelBody.scrollTop).toBe(1000)
})

it('forwards historical drafts, streaming drafts, and turn context to CoachTurn', async () => {
  chat.state = {
    messages: [
      {
        id: 10,
        role: 'assistant',
        content: '这是历史回复',
        drafts: [
          {
            id: 101,
            conversation_id: 5,
            tool_call_id: 'tc-hist-1',
            intent: 'create_note',
            status: 'pending',
            payload: { title: '历史笔记草案', content: '来自第一轮对话' },
          },
        ],
      },
      {
        id: 11,
        role: 'assistant',
        content: '这是最新回复',
        process: [{ id: 'p1', label: '检索资料', status: 'done' }],
      },
    ],
    busy: false,
    streaming: '',
    turn: {
      memories: [{ id: 1, value: '偏好先看例子', type: 'preference' }],
      notes: [{ id: 2, title: '事件循环笔记', excerpt: '宏任务与微任务' }],
      web: [],
      materials: [],
      process: [],
      drafts: [],
    },
  }
  await render()
  expect(host.textContent).toContain('历史笔记草案')
  expect(host.textContent).toContain('事件循环笔记')
  expect(host.textContent).toContain('偏好先看例子')

  chat.state = {
    ...chat.state,
    busy: true,
    streaming: '正在生成中…',
    turn: {
      memories: [],
      notes: [],
      web: [],
      materials: [],
      process: [],
      drafts: [
        {
          id: 102,
          conversation_id: 5,
          tool_call_id: 'tc-stream-1',
          intent: 'create_note',
          status: 'pending',
          payload: { title: '流式笔记草案', content: '流式内容' },
        },
      ],
    },
  }
  await render()
  expect(host.textContent).toContain('流式笔记草案')
})


it('课时上下文里给三条主意，点一条只把半句填进输入框、不替他发送', async () => {
  stuckHints.fetchStuckHints.mockResolvedValue({
    chapter_id: 39,
    hints: [
      { title: '理解偏了', why: '把评价和检查混成一件事了。', starter: '我理解是：' },
      { title: '还缺一块', why: '课里没讲回温时间。', starter: '这里是不是还缺：' },
      { title: '考考它', why: '试着讲清印刷压力。', starter: '如果让我讲印刷压力，我会说：' },
    ],
  })
  useCompanion.setState({ chapterId: 39 })
  await render()

  const toggle = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('卡住了'))
  expect(toggle).toBeTruthy()
  await act(async () => { toggle!.click(); await new Promise(r => setTimeout(r, 20)) })
  expect(stuckHints.fetchStuckHints).toHaveBeenCalledWith(39)
  expect(host.textContent).toContain('理解偏了')
  expect(host.textContent).toContain('把评价和检查混成一件事了。')

  const card = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('考考它'))
  await act(async () => { card!.click(); await new Promise(r => setTimeout(r, 30)) })
  expect(host.querySelector('textarea')!.value).toBe('如果让我讲印刷压力，我会说：')
  expect(chat.send).not.toHaveBeenCalled()
})

it('没有章节上下文时不出现卡住了的入口', async () => {
  await render()
  expect([...host.querySelectorAll('button')].some(b => b.textContent?.includes('卡住了'))).toBe(false)
})
