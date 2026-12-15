import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { parseServerTime } from '../../lib/dates'
import GroupChatPage from './GroupChatPage'

const mocks = vi.hoisted(() => ({
  apiFetch: vi.fn(),
}))

vi.mock('../../services/apiClient', () => ({
  apiFetch: mocks.apiFetch,
  getApiErrorMessage: (_error: unknown, fallback: string) => fallback,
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

async function wait(ms: number) {
  await act(async () => {
    await new Promise(resolve => setTimeout(resolve, ms))
  })
}

function renderPage(id: number = chapterId) {
  return act(async () => {
    root.render(
      <QueryClientProvider client={qc}>
        <GroupChatPage chapterId={id} />
      </QueryClientProvider>,
    )
  })
}

function sampleChat(overrides: Record<string, unknown> = {}) {
  return {
    chapter_id: chapterId,
    title: '第 2 章 印刷工艺',
    ready: true,
    lines: [
      { speaker: '小陈', text: '第一条：这一课的刮刀角度要点没记牢。' },
      { speaker: '老王', text: '第二条：印刷参数这块容易踩坑。' },
      { speaker: '小陈', text: '第三条：下回加个专项练习。' },
    ],
    generated_at: '2026-12-11T06:32:00Z',
    ...overrides,
  }
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
  vi.clearAllMocks()
  window.history.replaceState({}, '', '/')
})

afterEach(async () => {
  await act(async () => root.unmount())
  qc.clear()
  host.remove()
  vi.unstubAllGlobals()
})

describe('GroupChatPage', () => {
  it('未就绪时显示空态，顶栏有「群聊」且只读无输入框', async () => {
    mocks.apiFetch.mockResolvedValue(sampleChat({ ready: false, lines: [], generated_at: null }))

    await renderPage()
    await settle()

    expect(mocks.apiFetch).toHaveBeenCalledWith(`/api/lessons/chapters/${chapterId}/groupchat`)
    expect(host.textContent).toContain('群聊')
    expect(host.textContent).toContain('这里很安静。同伴们下课后才会来。')
    expect(host.querySelector('input, textarea, [contenteditable="true"]')).toBeNull()
    expect(host.querySelector('time')).toBeNull()
  })

  it('加载中先显示「同伴们正在回话…」，随后逐条浮现', async () => {
    let resolveFetch!: (value: unknown) => void
    mocks.apiFetch.mockImplementation(
      () =>
        new Promise(resolve => {
          resolveFetch = resolve
        }),
    )

    await renderPage()
    await act(async () => {
      await Promise.resolve()
    })

    expect(host.textContent).toContain('同伴们正在回话…')
    expect(host.querySelectorAll('li')).toHaveLength(0)

    await act(async () => {
      resolveFetch(sampleChat())
    })
    await settle()

    // 第一条出现，后两条还没出现
    expect(host.textContent).toContain('第一条：这一课的刮刀角度要点没记牢。')
    expect(host.querySelectorAll('li')).toHaveLength(1)
    expect(host.textContent).not.toContain('第三条：下回加个专项练习。')

    await wait(170)
    expect(host.textContent).toContain('第二条：印刷参数这块容易踩坑。')

    await wait(170)
    expect(host.textContent).toContain('第三条：下回加个专项练习。')
    expect(host.querySelectorAll('li')).toHaveLength(3)
    expect(host.textContent).not.toContain('同伴们正在回话…')
  })

  it('action 行渲染成斜体 span，头像取名字首字，时间取 generated_at 的 HH:MM', async () => {
    mocks.apiFetch.mockResolvedValue(
      sampleChat({
        lines: [
          { speaker: '小陈', text: '推了推眼镜，看着错题本。', kind: 'action' },
          { speaker: '老王', text: '这段参数下回再讲一遍。' },
        ],
      }),
    )

    await renderPage()
    await settle()
    await wait(170)

    const action = host.querySelector('[data-kind="action"]')
    expect(action).toBeTruthy()
    expect(action?.tagName).toBe('SPAN')
    expect(action?.textContent).toBe('推了推眼镜，看着错题本。')
    expect(host.querySelectorAll('li')).toHaveLength(2)

    const avatars = host.querySelectorAll('[data-tone]')
    expect(avatars).toHaveLength(2)
    expect(avatars[0].textContent).toBe('小')

    const expected = parseServerTime('2026-12-11T06:32:00Z')!
    const expectedTime = `${String(expected.getHours()).padStart(2, '0')}:${String(
      expected.getMinutes(),
    ).padStart(2, '0')}`
    expect(host.querySelector('time')?.textContent).toBe(expectedTime)
    expect(host.querySelector('input, textarea, [contenteditable="true"]')).toBeNull()
  })

  it('prefers-reduced-motion 时直接全部显示，不逐条等待', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: true,
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    }))
    mocks.apiFetch.mockResolvedValue(sampleChat())

    await renderPage()
    await settle()

    expect(host.querySelectorAll('li')).toHaveLength(3)
    expect(host.textContent).not.toContain('同伴们正在回话…')
  })

  it('props 无效时用 URL query ?chapter= 兜底', async () => {
    window.history.replaceState({}, '', '/recess/group?chapter=39')
    mocks.apiFetch.mockResolvedValue(sampleChat())

    await renderPage(Number.NaN)
    await settle()

    expect(mocks.apiFetch).toHaveBeenCalledWith(`/api/lessons/chapters/${chapterId}/groupchat`)
  })
})
