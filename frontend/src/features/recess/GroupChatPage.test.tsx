import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import GroupChatPage from './GroupChatPage'
import type { AskDiscussionHandlers, ChapterDiscussion, DiscussionTurn } from './groupChatApi'

const mocks = vi.hoisted(() => ({
  getChapterDiscussion: vi.fn(),
  askDiscussion: vi.fn(),
}))

vi.mock('./groupChatApi', () => ({
  getChapterDiscussion: mocks.getChapterDiscussion,
  askDiscussion: mocks.askDiscussion,
}))

const chapterId = 39

let root: Root
let host: HTMLDivElement
let qc: QueryClient

async function settle() {
  for (let i = 0; i < 5; i++) {
    await act(async () => {
      await new Promise(resolve => setTimeout(resolve, 0))
    })
  }
}

function renderPage(id: number = chapterId) {
  return act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <GroupChatPage chapterId={id} />
        </MemoryRouter>
      </QueryClientProvider>,
    )
  })
}

function sampleDiscussion(overrides: Partial<ChapterDiscussion> = {}): ChapterDiscussion {
  return {
    chapter_id: chapterId,
    title: '第 2 章 印刷工艺',
    ready: true,
    lines: [
      { speaker: '小陈', text: '第一条：这一课的刮刀角度要点没记牢。' },
      { speaker: '老王', text: '第二条：印刷参数这块容易踩坑。' },
      { speaker: '小陈', text: '第三条：下回加个专项练习。' },
    ],
    turns: [],
    today_tokens: 1234,
    today: '2026-12-11',
    generated_at: '2026-12-11T06:32:00Z',
    ...overrides,
  }
}

function sampleTurn(): DiscussionTurn {
  return {
    id: 7,
    question: '回流焊温度曲线怎么定？',
    lines: [
      { speaker: '老周', text: '先把四个温区的目标温度定下来，再按实测曲线微调。' },
      { speaker: '小满', text: '峰值温度别贴着上限走，给器件留一点余量。' },
    ],
    citations: [
      {
        kind: 'book',
        title: 'SMT 核心工艺解析',
        quote: '预热区升温速率控制在 1–3℃/s',
        material_id: 12,
        page_no: 45,
        url: null,
      },
      { kind: 'web', title: 'IPC-7530 指南', quote: '...', url: 'https://example.com/ipc' },
    ],
    tokens_used: 266,
    created_at: '2026-12-11T07:00:00Z',
  }
}

function setTextareaValue(textarea: HTMLTextAreaElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')!.set!
  setter.call(textarea, value)
  textarea.dispatchEvent(new Event('input', { bubbles: true }))
}

function pressEnter(textarea: HTMLTextAreaElement, shiftKey = false) {
  textarea.dispatchEvent(
    new KeyboardEvent('keydown', { key: 'Enter', shiftKey, bubbles: true, cancelable: true }),
  )
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  vi.clearAllMocks()
  window.history.replaceState({}, '', '/')
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: query.includes('prefers-reduced-motion'),
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })) as unknown as typeof window.matchMedia
})

afterEach(async () => {
  await act(async () => root.unmount())
  qc.clear()
  host.remove()
  vi.unstubAllGlobals()
})

describe('GroupChatPage（讨论课）', () => {
  it('未就绪时显示空态、今日算力 0，并有可提问输入框', async () => {
    mocks.getChapterDiscussion.mockResolvedValue(
      sampleDiscussion({ ready: false, lines: [], turns: [], today_tokens: 0, generated_at: null }),
    )
    await renderPage()
    await settle()

    expect(host.textContent).toContain('这里很安静。同伴们下课后才会来。')
    expect(host.textContent).toContain('今日算力 0')
    expect(host.querySelector('textarea')).not.toBeNull()
    expect(host.textContent).not.toContain('参考：《')
  })

  it('渲染闲聊、历史提问、参考出处和千分位今日算力', async () => {
    const turn = sampleTurn()
    mocks.getChapterDiscussion.mockResolvedValue(
      sampleDiscussion({ turns: [turn], today_tokens: 1234 }),
    )
    await renderPage()
    await settle()

    expect(host.textContent).toContain('第一条：这一课的刮刀角度要点没记牢。')
    expect(host.textContent).toContain('回流焊温度曲线怎么定？')
    expect(host.textContent).toContain('先把四个温区的目标温度定下来')
    expect(host.textContent).toContain('参考：《SMT 核心工艺解析》')
    expect(host.textContent).toContain('今日算力 1,234')
    expect(host.querySelector('time')?.textContent).toMatch(/^\d{2}:\d{2}$/)
    const web = host.querySelector('a[href="https://example.com/ipc"]')
    expect(web?.getAttribute('target')).toBe('_blank')
    const bookChip = Array.from(host.querySelectorAll('button')).find(button =>
      button.textContent?.includes('参考：《SMT 核心工艺解析》'),
    )
    expect(bookChip).toBeTruthy()
  })

  it('提交问题展示真实阶段文案，结果回来后追加新 turn 并更新今日算力', async () => {
    mocks.getChapterDiscussion.mockResolvedValue(sampleDiscussion())
    let handlers: AskDiscussionHandlers | undefined
    let finish: (() => void) | undefined
    mocks.askDiscussion.mockImplementation(
      (_chapterId: number, _question: string, nextHandlers: AskDiscussionHandlers) => {
        handlers = nextHandlers
        handlers.onStage?.('reading_books')
        return new Promise<void>(resolve => {
          finish = resolve
        })
      },
    )
    await renderPage()
    await settle()

    const textarea = host.querySelector('textarea')!
    await act(async () => {
      setTextareaValue(textarea, '回流焊温度曲线怎么定？')
    })
    await act(async () => {
      pressEnter(textarea)
    })

    expect(host.textContent).toContain('伙伴们在翻书…')
    expect(host.textContent).toContain('回流焊温度曲线怎么定？')
    expect(textarea.disabled).toBe(true)

    // pending 时重复 Enter 不应再发一次
    await act(async () => {
      pressEnter(textarea)
    })
    expect(mocks.askDiscussion).toHaveBeenCalledTimes(1)

    await act(async () => {
      handlers?.onStage?.('searching_web')
    })
    expect(host.textContent).toContain('伙伴们在上网查…')

    await act(async () => {
      handlers?.onResult?.({ turn: sampleTurn(), today_tokens: 1500 })
      finish?.()
    })
    await settle()

    expect(host.textContent).toContain('今日算力 1,500')
    expect(host.textContent).toContain('参考：《SMT 核心工艺解析》')
    expect(host.querySelector('[data-turn-id="7"]')).not.toBeNull()
  })

  it('Shift+Enter 只换行不发送；接近上限时显示剩余字数', async () => {
    mocks.getChapterDiscussion.mockResolvedValue(sampleDiscussion())
    mocks.askDiscussion.mockResolvedValue(undefined)
    await renderPage()
    await settle()

    const textarea = host.querySelector('textarea')!
    await act(async () => {
      setTextareaValue(textarea, '问'.repeat(430))
    })
    expect(host.textContent).toContain('还可输入 70 字')

    await act(async () => {
      pressEnter(textarea, true)
    })
    expect(mocks.askDiscussion).not.toHaveBeenCalled()

    await act(async () => {
      setTextareaValue(textarea, '问'.repeat(500))
    })
    expect(host.textContent).toContain('已达 500 字上限')
  })

  it('流内 error 事件时提示错误并恢复输入', async () => {
    mocks.getChapterDiscussion.mockResolvedValue(sampleDiscussion())
    let handlers: AskDiscussionHandlers | undefined
    let finish: (() => void) | undefined
    mocks.askDiscussion.mockImplementation(
      (_chapterId: number, _question: string, nextHandlers: AskDiscussionHandlers) => {
        handlers = nextHandlers
        return new Promise<void>(resolve => {
          finish = resolve
        })
      },
    )
    await renderPage()
    await settle()

    const textarea = host.querySelector('textarea')!
    await act(async () => {
      setTextareaValue(textarea, '帮我查一下最新工艺')
    })
    await act(async () => {
      pressEnter(textarea)
    })
    await act(async () => {
      handlers?.onError?.('同伴们没能答上来，请再试一次')
      finish?.()
    })
    await settle()

    expect(host.querySelector('[role="alert"]')?.textContent).toContain('同伴们没能答上来')
    expect(textarea.disabled).toBe(false)
    expect(textarea.value).toBe('帮我查一下最新工艺')
  })
})
